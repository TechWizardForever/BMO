"""Timers, alarms and reminders, the weather and the sky: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import re
import threading
import time
from loguru import logger
from systems import radar
from systems.grounding import HONEST_REPLIES
from systems.grounding import clock_reply
from systems.grounding import live_data_topic
from systems.quiet_failures import noted
from systems.sound_alikes import put_right
from systems.supervisor import SupervisorError
from systems.weather import WeatherError
from systems.weather import WeatherService
from systems.weather import WeatherSettings
from systems.weather import geocode
from systems.weather import without_when_words
from systems.chat import State


class TimeWeatherPart:
    def _reminder_answer(self, waiting, said):
        """The request his question was waiting for, with the answer in it; "" for a no; None when what was said is a
        command or a question of its own, which is then taken as said (hunt 2026-12-16: within 30 seconds of "what
        should I remind you about?", "turn the volume up" became a reminder, and "set an alarm" then "play the radio"
        got "I didn't catch the time")."""
        from systems import media, music, radio, reminders, sound
        said = re.sub(r"[.!?,]+$", "", said).strip()
        if self._NO_REMINDER.match(said):
            return ""
        if (self._QUESTION.match(said) or len(said.split()) > 14 or reminders.parse(said) is not None
                or sound.parse_sound_command(said) is not None or music.request(said) or radio.request(said)
                or media.control_command(said) or self._is_sleep_command(said) or self._is_good_night(said)):
            if not re.match(r"^(?:remind me|set (?:a|an) reminder|at|in|on|for|tomorrow|tonight|next)\b", said):
                return None
        kind, base = waiting["kind"], waiting["said"]
        if kind in ("need_task", "need_both"):
            answer = re.sub(r"^(?:remind me|set (?:a|an) reminder)\b\s*", "", said)  # "Remind me to stretch" as the answer
            if not answer:
                return None
            lead = r"(?:to|that|about)\b" if kind == "need_task" else r"(?:to|that|about|in|at|on|tomorrow|tonight|next|this)\b"
            answer = answer if re.match(lead, answer) else f"to {answer}"
            return f"{base} {answer}" if kind == "need_task" else f"remind me {answer}"
        answer = re.sub(r"^(?:at|for) ", "", said)
        clock = bool(re.match(r"(?:\d|noon\b|midnight\b)", answer))
        if waiting.get("what") == "alarm":
            return f"set an alarm for {answer}"
        if base.startswith("wake me"):
            return f"{base} at {answer}" if clock else f"{base} {answer}"
        return f"{base} at {answer}" if clock else f"{base} {answer}"

    def _handle_reminder_command(self, command):
        """Timers, reminders and alarms (2026-10-24), read by BMO and kept by the Supervisor so they go off asleep too."""
        from systems import reminders
        waiting, self._reminder_waiting = getattr(self, "_reminder_waiting", None), None
        said = reminders.plain(command)
        if waiting and time.monotonic() < waiting["until"] and said:
            # The answer to his question (voice test 2026-12-16: "to stretch" went to Main, and "set an alarm" never
            # got its time): the request as asked, with it.
            joined = self._reminder_answer(waiting, said)
            if joined == "":
                return self._say_local(command, "Okay, no alarm." if waiting.get("what") in ("alarm", "wake up")
                                       else "Okay, no reminder.")
            if joined:
                command = joined
        asked = reminders.parse(command)
        if asked is None:
            if self._REMINDER_LIKE.match(reminders.plain(command)):
                return self._say_local(command, "I didn't catch the time. Say it like: set a timer for 10 minutes, "
                                                "or remind me at 5 PM to water the basil.")
            return False
        if (asked.get("action") == "list" and not re.search(r"\b(?:timers?|reminders?|alarms?)\b", command, re.I)
                and self._movie_running()):
            return False  # "how long is left" over a movie is the movie's (2026-12-15)
        if asked.get("action") == "passed":
            return self._say_local(command, "That time has already passed today. Say it again with another time.")
        if asked.get("action") == "repeating":
            return self._say_local(command, "I can only do one-time reminders for now. Say it for one time, like: "
                                            "remind me at 8 to water the plants.")
        if asked.get("action") in ("need_time", "need_task", "need_both"):
            # The next thing said answers it, without "Hey BMO" for 20 seconds, as with his other questions.
            what = asked.get("what") or asked["action"]
            self._reminder_waiting = {"kind": asked["action"], "what": asked.get("what"),
                                      "said": reminders.plain(command), "until": time.monotonic() + 30.0}
            self._say_local(command, self.REMINDER_ASKS.get(what, self.REMINDER_ASKS["reminder"]))
            try:
                self.voice_gate.wake()
                self.voice_gate.followup_armed_until = time.monotonic() + 20.0
            except Exception:
                noted("chat._handle_reminder_command")
                pass
            return True
        payload = {"op": asked.pop("action"), **asked}
        try:
            reply = self.supervisor.request("reminders", **payload) if self.supervisor is not None else {}
            if (payload.get("kind") == reminders.ALARM and payload["op"] == "add" and not reply.get("ok")
                    and "didn't understand" in str(reply.get("say") or "")):
                # A Supervisor from before 1.40 (it's restarted at the next login): an alarm is a reminder there.
                reply = self.supervisor.request("reminders", **dict(
                    payload, kind=reminders.REMINDER, task="your alarm", connector="about"))
        except SupervisorError:
            reply = {}
        if payload["op"] == "stop_ringing" and not (reply.get("ok") is True and reply.get("say")):
            return False  # no alarm going off: "stop", "turn it off" are the music's, the movie's or the brain's
        say = str(reply.get("say") or "I can't reach my timer keeper right now, so nothing was set.")
        logger.info("REMINDERS {} {} -> ok={}", payload["op"], payload.get("kind"), bool(reply.get("ok")))
        return self._say_local(command, say)

    def _handle_weather_memory(self, command):
        """'Do you remember the weather earlier?' (2026-10-20): the last report BMO gave, with when.
        After a restart Main didn't have it in view and said he had no live weather data."""
        if not self._WEATHER_MEMORY.search(str(command)):
            return False
        found = None
        try:
            found = self.memory_store.last_message_like("assistant", "Right now in % degrees%")
        except Exception:
            logger.exception("Could not look up the last weather report")
        if not found:
            return self._say_local(command, "I haven't told you the weather lately. Say, Hey BMO, how's the "
                                            "weather, and I'll check it now.")
        report = re.sub(r"^Right now in (.+?) it's", r"in \1 it was", found["content"].strip())
        report = re.sub(r"\s*That's from Open-Meteo.*$", "", report)
        return self._say_local(command, f"When I checked {self._spoken_when(found.get('created_at'))}: {report}")

    @staticmethod
    def _weather_words(text):
        text = re.sub(r"\bwether\b", "weather", str(text), flags=re.I)
        return re.sub(r"\bwhether(?=\s+(?:location|for|in)\b)", "weather", text, flags=re.I)

    def _weather_tools(self):
        if getattr(self, "_weather_service", None) is None:
            self._weather_settings = WeatherSettings(config.WEATHER_SETTINGS_PATH)
            self._weather_service = WeatherService(fahrenheit=bool(config.WEATHER_FAHRENHEIT))
        return self._weather_settings, self._weather_service

    def _handle_weather_setup(self, command):
        """Opt-in weather location: set (confirmed by voice), report, or forget.

        Anything about setting a weather location is answered here, never by
        a model: live, Main "saved" a ZIP it never saved and invented a town.
        """
        if not getattr(config, "ENABLE_WEATHER", True):
            return False
        text = self._weather_words(command).strip()
        settings, _service = self._weather_tools()
        if self._WEATHER_FORGET.search(text):
            removed = settings.forget()
            return self._say_local(command, "Okay, I forgot the weather location." if removed
                                   else "I didn't have a weather location saved.")
        place_text = next((m.group("place") for p in self._WEATHER_SET if (m := p.search(text))), None)
        if place_text is None:
            if self._WEATHER_ASK_SAVED.search(text):
                place = settings.load()
                return self._say_local(command, f"My weather location is {place.spoken}." if place
                                       else "I don't have a weather location yet.")
            if self._WEATHER_SETUPISH.search(text) and live_data_topic(text) != "weather":
                return self._say_local(command, "To set it, say: Hey BMO, set my weather location to, "
                                                "and then your town and state, or your ZIP code.")
            return False
        query = re.sub(r"\s+(?:please|then|thanks|thank you|now)\W*$", "", place_text.strip(), flags=re.I).strip(" .,!?")
        try:
            place = geocode(query)
        except WeatherError as exc:
            return self._say_local(command, f"{exc}, so I couldn't look up {query}.")
        if place is None:
            return self._say_local(command, f"I couldn't find a place called {query}. Try a town and state, or a ZIP code.")
        approved = self._confirm_by_voice(
            f"I found {place.spoken}. Should I use that for the weather? Say yes or no.",   # a bare yes does (2026-12-25)
            tag="WEATHER_LOCATION", target=place.spoken,
        )
        if not approved:
            return self._say_local(command, "Okay, I didn't save it.")
        settings.save(place)
        logger.info("WEATHER location saved: {} ({:.2f}, {:.2f})", place.spoken, place.latitude, place.longitude)
        return self._say_local(command, f"Saved. I'll use {place.name} for the weather.")

    def _time_in_reply(self, command):
        """"What time is it in Tokyo" (2026-12-15: it got the time here): the place's time zone from the weather service's
        place finder."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from systems.grounding import time_in_place
        named = time_in_place(command)
        if not named:
            return clock_reply("time")
        try:
            place = geocode(named)
        except WeatherError as exc:
            return f"{exc}, so I couldn't look up {named}."
        if place is None or not place.timezone or place.timezone == "auto":
            return f"I couldn't find a place called {named}."
        try:
            there = datetime.now(ZoneInfo(place.timezone))
        except Exception:
            noted("chat._time_in_reply")
            return f"I couldn't find a place called {named}."
        here = datetime.now().astimezone()
        hour = there.hour % 12 or 12
        day = "" if there.date() == here.date() else f" on {there.strftime('%A')}"
        return f"In {place.name}, it's {hour}:{there.minute:02d} {'AM' if there.hour < 12 else 'PM'}{day}."

    def _weather_reply(self, topic, command):
        settings, service = self._weather_tools()
        place = settings.load() if getattr(config, "ENABLE_WEATHER", True) else None
        if topic == "location":
            if place:
                return f"I don't have GPS, but your saved weather location is {place.spoken}."
            return HONEST_REPLIES["location"]
        command = put_right(command)  # "the whether in Paris" is still Paris, not home
        home = place
        # "weather in Paris": one-off report for that place; the saved one stays.
        elsewhere = re.search(r"\b(?:weather|forecast|radar)\b.*?\b(?:in|for|at)\s+(?P<place>[a-z][\w\s,.'-]*?)\W*$",
                              command, re.I)
        if not elsewhere:
            # The one-thing questions name a place too (re-check 2026-12-15: "when is sunset in Paris" answered for home).
            elsewhere = (re.search(r"\b(?:humidity|humid|u ?v index|wind(?: speed)?|windy|sunrise|sunset|sun (?:rise|set|come up|"
                                   r"go down)|rain|snow|freeze|frost|freezing|nice|raining|snowing|sunny|cloudy|foggy|stormy|"
                                   r"cold|hot|warm|chilly)\b.*?\b(?:in|at|near)\s+"
                                   r"(?P<place>[a-z][\w\s,.'-]*?)\W*$", command, re.I)
                         or re.search(r"\bhow much (?:rain|snow) will (?!we\b|it\b|there\b)(?P<place>[a-z][\w\s,.'-]*?) get\b", command, re.I))
        named = without_when_words(elsewhere.group("place")) if elsewhere else ""  # "for Friday" isn't a town
        from systems.weather import is_time_words
        if named and named.lower() not in {"here", "my area", "my town", "town"} and not is_time_words(named):
            try:
                other = geocode(named)
            except WeatherError as exc:
                return f"{exc}, so I can't tell you the weather right now."
            if other is None:
                return f"I couldn't find a place called {named}."
            place = other
        if place is None:
            return ("I don't have a weather location yet. "
                    "Say Hey BMO, set my weather location to, and then your town.")
        self._weather_place = place  # for the screen that goes with the answer
        if radar.asked_for(command):
            return self._open_radar(place)
        try:
            report = service.report(place, command)
            warning = self._serious_weather_alert() if place is home else None
            return f"{warning} in effect here. {report}" if warning else report
        except WeatherError as exc:
            logger.warning("WEATHER fetch failed: {}", exc.__cause__ or exc)
            return f"{exc}, so I can't tell you the weather right now."

    def _weather_follow_up(self, command):
        """With the weather on the screen, a day on its own is that day's weather, for the place shown."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "weather" or not getattr(config, "ENABLE_WEATHER", True):
            return False
        found = self._WEATHER_MORE.match(self._plain_words(command).replace("'", ""))
        if not found:
            return False
        shown = str(view.extra.get("place") or "")
        home = self._weather_tools()[0].load()
        where = f" in {shown.title()}" if shown and (home is None or shown != str(home.name).upper()) else ""
        asked = f"what's the weather {found.group('when')}{where}"
        response = self._weather_reply("weather", asked)
        if not response:
            return True
        self._show_weather(asked)
        self.state = State.RESPONDING
        self.speak(response)
        self._archive_local_exchange(command, response)
        return True

    def _show_weather(self, command):
        """The window that goes with a weather answer (2026-11-02), even for just today: one day as a mini
        weather station, several as little boxes. Never stands in the way of the spoken answer."""
        place = self._weather_place
        self._weather_place = None
        view = getattr(self, "library_view", None)
        if place is None or view is None or radar.asked_for(command) or self.managed_display_active():
            return
        from systems import library, weather as weather_data
        try:
            settings_place = self._weather_tools()[0].load()
            data = self._weather_tools()[1].forecast(place)  # the same answer, from the cache
            if weather_data.date_problem(command, data["daily"].get("time", [])):
                return  # he's saying the forecast doesn't reach it: not today's weather on the screen
            days = weather_data.days_asked(command, data["daily"].get("time", []))
            cards = [weather_data.day_card(data, day) for day in days]
            current = weather_data.station(data, bool(config.WEATHER_FAHRENHEIT))
            source = f"{weather_data.SOURCE_NAME} {current['updated']}".strip()
            extra = {"place": place.name.upper(), "source": source, "all_days": cards}
            if place == settings_place:
                extra["warning"] = self._serious_weather_alert()
            if len(days) == 1:
                extra.update(station=True, hours=weather_data.hours(data, days[0]),
                             current=current if days[0] == 0 else None)
            items = [library.Item(card["name"], "weather", str(day), data=card) for day, card in zip(days, cards)]
            if not view.open("weather", items, grid=False, per_page=8, extra=extra, keep_workbench=True,
                             idle_close=60.0 if len(days) <= 4 else 180.0):
                return
            self.note_user_activity()
            logger.info("WEATHER screen open: {} days", len(days))
        except Exception:
            logger.exception("Could not show the weather screen")

    def _open_radar(self, place):
        """'Hey BMO, show me the radar' (2026-11-02): the last hour playing as a loop (systems/radar.py)."""
        if not radar.covers(place.latitude, place.longitude):
            return f"I only have radar for the lower 48 states, so I can't show {place.name}."
        view = getattr(self, "library_view", None)
        if view is None or self.managed_display_active():
            return "Close the movie or game first, then ask me for the radar."
        if view.kind == "projects" and not self._close_screen(view):
            return ""  # the failed switch already answered
        view.open("radar", [], grid=False, extra={"place": place.name.upper(), "loading": True}, idle_close=180.0)
        self.note_user_activity()
        generation = view.generation

        def load():
            try:
                loop = radar.build(place.latitude, place.longitude, config.DATA_ROOT / "cache" / "radar-map",
                                   stop=lambda: view.generation != generation)
                view.update_extra(generation, radar=loop, loading=False)
                logger.info("RADAR {} frames", len(loop["frames"]))
            except Exception:
                logger.exception("Could not get the radar")
                view.update_extra(generation, loading=False)

        threading.Thread(target=load, name="bemo-radar-load", daemon=True).start()
        return "Here's the radar for the last hour. It only shows what's already happened, not what comes next."

    def _handle_sky_command(self, command):
        """'What's in the sky tonight?', the moon, the space station, what's coming up, and the alerts (2026-11-03;
        systems/sky.py). Worked out here, never by a brain."""
        from systems import sky
        reply, kind = self._sky_offer_reply(command)
        for_weather = not reply and sky.weather_for_sight(command)
        asked = {"alerts": "alerts on", "both": "alerts on", "answer": kind, "no": "leave off"}.get(reply)
        asked = asked or ("weather" if for_weather else sky.request(command))
        if asked is None and sky.only_a_pass(command):
            if not self._station_just_came_up():
                return self._say_local(command, "Which pass do you mean? If it's the space station, say the space station.")
            asked = "iss"
        if asked is None or not getattr(config, "ENABLE_WEATHER", True):
            return False
        if asked == "leave off":
            return self._say_local(command, "Okay, I'll leave them off.")
        if asked in ("iss", "ask iss"):
            self._station_talk_at = time.monotonic()
        place = self._weather_tools()[0].load()
        if for_weather and sky.available():
            return self._say_local(command, self._sight_weather(command, place))
        if place is None:
            return self._say_local(command, "I need to know where you are first. Say, Hey BMO, set my weather location "
                                            "to, and then your town.")
        if not sky.available():
            return self._say_local(command, "I don't have my star charts installed yet.")
        note = "If you want alerts too, say turn on space alerts." if reply == "answer" else ""
        if reply == "both":
            self._set_sky_alerts(command, True)
            asked = kind
        elif asked.startswith("alerts"):
            return self._set_sky_alerts(command, asked == "alerts on")
        elif asked.startswith("ask "):
            kind = asked.split()[1]
            if not self._sky_alerts_on():
                self._sky_offer = {"kind": kind, "at": time.monotonic()}
                return self._say_local(command, sky.offer_question(kind))
            asked, note = kind, "Space alerts are already on."
        try:
            line, extra, items, per_page = self._sky_screen(asked, command, place)
        except Exception:
            logger.exception("Could not work out the sky")
            return self._say_local(command, "I couldn't work out the sky just now.")
        line = f"{line} {note}" if note else line
        view = getattr(self, "library_view", None)
        if view is not None and not self.managed_display_active():
            extra.update(mode=asked, place=place.name.upper(), per_page=per_page)
            if view.open("sky", items, grid=False, per_page=per_page, extra=extra, idle_close=180.0, keep_workbench=True):
                self.note_user_activity()
        logger.info("SKY screen: {}", asked)
        return self._say_local(command, line)

    def _sky_offer_reply(self, command):
        """What this says to "turn on space alerts, or did you just want to know the next pass?", and which it was about.
        Anything else, and the question is over."""
        from systems import sky
        offer, self._sky_offer = self._sky_offer, None
        if not offer or time.monotonic() - offer["at"] > sky.OFFER_SECONDS:
            return None, None
        return sky.offer_reply(command), offer["kind"]

    def _sky_alerts_on(self):
        try:
            return bool(self.supervisor.request("sky", op="get").get("on")) if self.supervisor is not None else False
        except SupervisorError:
            return False

    def _sight_weather(self, command, place):
        """'What's the weather for the Leonids?' (2026-11-03): the night it peaks, from the forecast if it reaches
        that far, and when to ask again if it doesn't."""
        from systems import sky, spoken_dates, weather as weather_data
        named = without_when_words(sky.place_for_sight(command))
        try:
            if named:
                place = geocode(named)
                if place is None:
                    return f"I couldn't find a place called {named}."
            if place is None:
                return ("I don't have a weather location yet. "
                        "Say Hey BMO, set my weather location to, and then your town.")
            here = sky.Sky(place.latitude, place.longitude, place.timezone)
            now = here.now()
            event = sky.chosen_sight(here, now, command)
            if event is None:
                return "I don't see one of those coming up from here."
            line, day = sky.sight_weather_words(event, self._weather_tools()[1].forecast(place), now, place.name,
                                                weather_data._day_phrase)
        except WeatherError as exc:
            logger.warning("WEATHER fetch failed: {}", exc.__cause__ or exc)
            return f"{exc}, so I can't tell you the weather right now."
        logger.info("SKY weather for {}", event["title"])
        if day:
            self._weather_place = place
            self._show_weather(f"the weather on {spoken_dates.spoken(day)}")
        return line

    def _handle_weather_alerts(self, command):
        """'Any weather alerts?', and turning the spoken ones on and off (2026-11-03; systems/weather_alerts.py)."""
        from datetime import datetime
        from systems import weather_alerts as alerts
        asked = alerts.request(command)
        if asked is None or not getattr(config, "ENABLE_WEATHER", True):
            return False
        if asked == "which":
            return self._say_local(command, "Which ones? Say space alerts or weather alerts.")
        place = self._weather_tools()[0].load()
        if asked == "alerts off":
            return self._set_weather_alerts(command, False)
        if place is None:
            return self._say_local(command, "I need to know where you are first. Say, Hey BMO, set my weather location "
                                            "to, and then your town.")
        if asked == "alerts on":
            try:
                alerts.fetch_alerts(place.latitude, place.longitude)
            except alerts.OutsideCoverage as exc:
                return self._say_local(command, f"I can't, because {exc}, and {place.name} is outside it.")
            except alerts.AlertError as exc:
                logger.warning("WEATHER alerts check failed while turning them on: {}", exc)
            return self._set_weather_alerts(command, True)
        target = place
        named = re.search(r"\b(?:alerts?|warnings?|watch|watches|advisory|advisories|weather)\b.*?\b(?:in|for|at)\s+"
                          r"(?P<place>[a-z][\w\s,.'-]*?)\W*$", command, re.I)
        named = without_when_words(named.group("place")) if named else ""
        if named and named.lower() not in {"here", "my area", "our area", "this area", "my town", "town"}:
            try:
                target = geocode(named)
            except WeatherError as exc:
                return self._say_local(command, f"{exc}, so I can't check for alerts in {named}.")
            if target is None:
                return self._say_local(command, f"I couldn't find a place called {named}.")
        try:
            found = alerts.fetch_alerts(target.latitude, target.longitude)
        except alerts.OutsideCoverage as exc:
            return self._say_local(command, f"I can't check {target.name}, because {exc}.")
        except alerts.AlertError as exc:
            logger.warning("WEATHER alerts: {}", exc)
            return self._say_local(command, f"{exc}, so I don't know if there are any alerts right now.")
        now = datetime.now().astimezone()
        cards = [alerts.screen_card(alert, target, now) for alert in found]
        self._show_alert_cards(cards, target.name.upper())
        logger.info("WEATHER alerts screen: {} active", len(found))
        return self._say_local(command, alerts.spoken_summary(found, target, now))

    def _show_alert_cards(self, cards, place_name=""):
        from systems import library
        view = getattr(self, "library_view", None)
        if view is None or self.managed_display_active():
            return
        items = [library.Item(card["event"], "alert", str(n), data=card) for n, card in enumerate(cards)]
        if view.open("weather", items, grid=False, per_page=3, idle_close=180.0, keep_workbench=True,
                     extra={"alerts": True, "place": place_name, "source": "National Weather Service"}):
            self.note_user_activity()

    def _set_weather_alerts(self, command, on):
        try:
            reply = self.supervisor.request("weather_alerts", op="set", on=on) if self.supervisor is not None else {}
        except SupervisorError:
            reply = {}
        if not reply.get("ok"):
            return self._say_local(command, "I can't reach my weather watcher right now, so nothing changed.")
        logger.info("WEATHER alerts {}", "on" if on else "off")
        return self._say_local(command, "Okay. I'll warn you about severe weather from the National Weather Service. Warnings "
                                        "that need action now come right away, day or night, even over a movie. The rest wait "
                                        "until morning or until the movie's off. It isn't a replacement for a weather radio."
                               if on else "Okay, no more weather alerts.")

    def _serious_weather_alert(self):
        """The serious alert in effect at home, if the owner has them on: nothing is contacted for this."""
        supervisor = getattr(self, "supervisor", None)
        try:
            reply = supervisor.request("weather_alerts", op="get") if supervisor is not None else {}
        except SupervisorError:
            return None
        serious = reply.get("serious") or []
        return serious[0] if reply.get("on") and serious else None

    def _set_sky_alerts(self, command, on):
        try:
            reply = self.supervisor.request("sky", op="set", on=on) if self.supervisor is not None else {}
        except SupervisorError:
            reply = {}
        if not reply.get("ok"):
            return self._say_local(command, "I can't reach my sky watcher right now, so nothing changed.")
        logger.info("SKY alerts {}", "on" if on else "off")
        start, end = config.SKY_ALERT_HOURS
        hours = f"{start % 12 or 12} {'AM' if start < 12 else 'PM'} and {end % 12 or 12} {'AM' if end < 12 else 'PM'}"
        return self._say_local(command, f"Okay. I'll say when the space station passes over and when something big is "
                                        f"happening in the sky, between {hours}, unless a movie or game is on." if on
                               else "Okay, no more sky alerts.")

    def _sky_screen(self, asked, command, place):
        """What he says, and what the screen shows."""
        from systems import library, sky
        here = sky.Sky(place.latitude, place.longitude, place.timezone)
        now = here.now()

        def moon_info():
            moon = here.moon(now)
            moon["rise_text"] = sky.clock(moon["rise"]) if moon.get("rise") else "--"
            moon["set_text"] = sky.clock(moon["set"]) if moon.get("set") else "--"
            moon["full_text"] = f"{moon['next_full'].strftime('%b')} {moon['next_full'].day}"
            moon["new_text"] = f"{moon['next_new'].strftime('%b')} {moon['next_new'].day}"
            return moon

        if asked == "moon":
            moon = moon_info()
            line = f"{sky.moon_words(moon)} The next full moon is {sky.event_when({'start': moon['next_full']}, now)}."
            return line, {"moon": moon}, [], None
        orbit = sky.OrbitStore(config.SKY_ORBIT_PATH).get()
        passes = here.iss_passes(orbit, now) if orbit else []
        if asked == "iss":
            rows = [f"{sky.day_and_clock(p['start'], now).upper()}  {p['from']} TO {p['to']}  {p['height']} UP  {p['minutes']} MIN"
                    for p in passes]
            if not orbit:
                line, note = "I can't get the space station's orbit right now, so I don't have any times.", "No orbit right now."
            elif not passes:
                line, note = "There's no pass you can see in the next five days.", "No passes you can see in the next five days."
            else:
                line, note = sky.pass_words(passes[0], now), ""
            return line, {"orbit": orbit, "passes": rows, "no_passes": note}, [], None
        if asked == "events":
            said = put_right(command).lower()
            if re.search(r"\beclipses?\b", said):
                chosen = sorted(here.lunar_eclipses(now, 1100) + here.solar_eclipses(now, 1100), key=lambda e: e["start"])
                kind = sky.eclipse_kind(said)
                chosen.sort(key=lambda e: 0 if kind and e["kind"].startswith(kind) else 1)  # the kind asked about, then the rest
                if chosen and (not kind or chosen[0]["kind"].startswith(kind)):
                    line = sky.event_words(chosen[0], now)
                else:
                    line = f"There's no {kind + ' ' if kind else ''}eclipse you can see from here in the next three years."
            elif sky.shower_named(said) or re.search(r"\b(?:meteors?|meteor showers?|shooting stars?|falling stars?)\b", said):
                chosen = here.meteor_showers(now)
                named = sky.shower_named(said)
                chosen.sort(key=lambda e: 0 if named and named in e["name"] else 1)  # the one asked about, then the rest in order
                line = sky.event_words(chosen[0], now) if chosen else "No meteor showers coming up."
            elif re.search(r"\b(?:aurora|northern lights)\b", said):
                level = sky.fetch_aurora(place.latitude, now)
                chosen = [{"kind": "aurora", "title": "Northern lights", "text": "Only a chance.", "important": True}] if level else []
                line = (f"There's a solar storm forecast, level {level:g}, so the northern lights might reach this far tonight. It's "
                        "only a chance." if level else "No solar storm strong enough to bring the northern lights this far.")
            else:
                chosen = here.events(now)
                big = next((e for e in chosen if e.get("important")), chosen[0] if chosen else None)
                line = f"Here's what's coming up. {sky.event_words(big, now)}" if big else "Nothing big coming up in the sky."
            items = [library.Item(e["title"], "sky", str(n), data={
                "kind": e["kind"], "title": e["title"], "important": e.get("important"),
                "text": e.get("text") or sky.event_words(e, now)}) for n, e in enumerate(chosen)]
            return line, {}, items, 4
        moon, planets, events = moon_info(), here.planets(now), here.events(now, 60)
        for planet in planets:
            planet["time_text"] = f"{planet['best'].hour % 12 or 12}{'A' if planet['best'].hour < 12 else 'P'}"
        try:
            clouds = sky.clouds_at(self._weather_tools()[1].forecast(place), here.night(now)[0])
        except WeatherError:
            clouds = None
        tonight = [p for p in passes if (p["start"] - now).total_seconds() < 24 * 3600]
        next_up = next((e for e in events if e.get("important")), events[0] if events else None)
        extra = {"moon": moon, "planets": planets, "clouds": f"SKY: {sky.sky_words(clouds).upper()}" if clouds is not None else "",
                 "pass_text": (f"SPACE STATION {sky.day_and_clock(tonight[0]['start'], now).upper()}, {tonight[0]['from']} TO "
                               f"{tonight[0]['to']}, {tonight[0]['height']} UP") if tonight else "",
                 "next_event": {"kind": next_up["kind"], "text": sky.event_words(next_up, now)} if next_up else None}
        return sky.tonight_words(moon, planets, passes, events, clouds, now), extra, [], None

    def _watch_sky_alerts(self):
        """An alert the Supervisor just said shows on his screen too, if he's awake and nothing else has the screen."""
        while not self.stop_event.wait(20.0):
            if getattr(self, "supervisor", None) is None:
                continue
            try:
                alert = self.supervisor.request("sky", op="alert").get("alert")
                if alert and time.time() - float(alert.get("at") or 0) < 120 and not self.managed_display_active():
                    if self.library_view.open("sky", [], grid=False, idle_close=150.0, keep_workbench=True, extra={
                            "mode": "alert", "event_kind": alert.get("kind"), "text": alert.get("text", "")}):
                        self.note_user_activity()
            except SupervisorError:
                pass
            except Exception:
                logger.exception("Could not show a sky alert")
            try:
                cards = self.supervisor.request("weather_alerts", op="alert").get("cards")
                if cards:
                    self._show_alert_cards(cards)
            except SupervisorError:
                pass
            except Exception:
                logger.exception("Could not show a weather alert")

    def _handle_day_question(self, command):
        """"What did we do yesterday?", "what did I work on this week?", "what did we do on Friday on the kiln?"."""
        from datetime import date
        from systems import daily_log
        said = self._heard(command)
        if not self._DAY_STEM.match(said):
            return False
        if not self._project_mode() and re.match(r"^(?:so |okay |ok )?(?:what|whats|what s)(?: did| have| has)? "
                                                 r"(?:you|bmo|bemo)\b", said):
            return False  # on his face, "what did you do today?" is about his day: the brain's
        asked = daily_log.days_asked(said, date.today())
        if not asked:
            return False
        pm = self.project_manager
        rest = re.sub(r"\b(?:today|yesterday|this week|last week|on (?:monday|tuesday|wednesday|thursday|friday|saturday|"
                      r"sunday)|in the (?:last|past) \d+ days)\b", " ", said[self._DAY_STEM.match(said).end():]).strip()
        named = re.search(r"\b(?:on|for|with|in) (?:the |my |our )?(?P<name>[a-z0-9 ]+?)(?: project)?$", rest)
        slug = None
        if named and named.group("name") in ("this", "this project", "project"):
            slug = pm.active_slug
        elif named:
            slug = pm.find_project(named.group("name"))
            if not slug:
                return False  # not a project he knows: the brain can answer that
        elif self._project_mode() and pm.active_slug and re.match(r"^(?:so |okay |ok )?(?:what|whats|what s)(?: did| have)? we\b", said):
            slug = pm.active_slug  # "what did we do yesterday" in a project: that project
        return self._say_local(command, daily_log.answer(pm, said, date.today(), slug=slug))
