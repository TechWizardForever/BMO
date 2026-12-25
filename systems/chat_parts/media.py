"""Music, the radio, movies and shows: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import re
import threading
import time
from loguru import logger
from pathlib import Path
from systems.quiet_failures import noted
from systems.supervisor import SupervisorError
from systems.chat import State


class MediaPart:
    def _music_on_screen(self):
        """Whether music is playing, for the screen (systems/music_screen.py): asked of the Supervisor at most every
        two seconds and never in the frame; a music command's own answer says sooner."""
        now = time.monotonic()
        if now >= float(self._music_status_due) and not self._music_status_busy:
            self._music_status_due, self._music_status_busy = now + 2.0, True

            def ask():
                try:
                    self._music_now = self._music_playing()
                finally:
                    self._music_status_busy = False
            threading.Thread(target=ask, name="bemo-music-status", daemon=True).start()
        return bool(self._music_now)

    def _movie_running(self):
        try:
            return bool(self._player().running())
        except Exception:
            noted("chat._movie_running")
            return False

    def _music(self, op, **payload):
        """The Supervisor's music player (systems/music.py); {} when it can't be reached."""
        supervisor = getattr(self, "supervisor", None)
        if supervisor is None:
            return {}
        try:
            reply = supervisor.request("music", op=op, **payload)
        except SupervisorError:
            return {}
        if isinstance(reply, dict) and "playing" in reply:
            self._music_now = bool(reply["playing"])  # the screen knows straight away
            self._music_station = reply.get("station") if reply.get("radio") else None  # the radio's screen
        return reply if isinstance(reply, dict) else {}

    def _music_playing(self):
        """Music is on and not paused by the user (held for "Hey BMO" still counts). False if no one can say."""
        try:
            return self._music("status").get("playing") is True
        except Exception:
            noted("chat._music_playing")
            return False

    def _music_quiet(self, op, seconds=None):
        """Hold the music while he listens and answers, and let it go after. Never in the way of hearing."""
        def send():
            self._music(op, **({"seconds": seconds} if seconds else {}))
        threading.Thread(target=send, name="bemo-music-hold", daemon=True).start()

    def _handle_music_command(self, command):
        """'Play music', 'shuffle my music', 'next song', 'pause the music', 'what song is this?' (2026-11-15). With
        music on and no video, a plain "pause", "stop" or "next" is the music's."""
        from systems import music
        asked = music.request(command)
        # Only with no video or game on (hunt 2026-12-22: with the music paused for a movie, "pause" and "stop" went to
        # the music and the movie carried on; the movie's own handler comes after this one).
        if asked is None and music.request(command, playing=True) and not self._game_or_video_open():
            state = self._music("status")
            if state.get("playing") or state.get("paused"):
                asked = music.request(command, playing=True)
        if asked is None:
            # "Put on Queen", "listen to Bohemian Rhapsody", "I want to hear Queen" (hunt 2026-12-22: Main): a song or an
            # artist by its whole name, as "play" finds them; anything else carries on to the movies and the rest.
            named = re.match(r"^(?:put on|listen to|i want to hear|i wanna hear|let me hear|can i hear)\s+(?P<what>.+)$",
                             self._plain_words(command).replace("'", ""))
            if named and not self._game_or_video_open() and self._play_by_name(command, named["what"], True):
                return True
            return self._music_cant(command) or self._seek_in_song(command)
        if asked in ("play all", "shuffle"):
            paths = [str(p) for p in music.songs(getattr(config, "MUSIC_DIRS", []))]
            if not paths:
                return self._say_local(command, "I don't have any music yet. It goes in the Music folder.")
            reply = self._music("play", paths=paths, shuffle=asked == "shuffle")
            if not reply.get("ok"):
                return self._say_local(command, self._MUSIC_DOWN)
            return self._say_local(command, f"Shuffling your music. First up, {reply.get('song')}." if asked == "shuffle"
                                   else f"Playing your music, starting with {reply.get('song')}.")
        if asked == "what":
            state = self._music("status")
            if (not state.get("song") or state.get("paused")) and self._player().running():
                return False  # a movie's on: "what's playing" is the movie's (_handle_media_command), paused music too
            if not state.get("ok"):
                return self._say_local(command, self._MUSIC_DOWN)
            return self._say_local(command, f"This is {state['song']}." if state.get("song") else "No music is playing.")
        radio_on = asked == "stop" and bool(self._music("status").get("radio"))  # "stop" said over the radio
        reply = self._music(asked)
        if not reply:
            return self._say_local(command, self._MUSIC_DOWN)
        if asked in ("next", "previous"):
            return self._say_local(command, f"{reply.get('song')}." if reply.get("ok") else "No music is playing.")
        if asked == "stop":
            view = getattr(self, "library_view", None)
            if view is not None and view.active and view.kind == "music":
                view.close()  # "close the music" with the songs on the screen
            return self._say_local(command, "Radio off." if radio_on else "Music off.")
        self.state = State.READY  # the music pausing or carrying on is the answer
        return True

    def _play_by_name(self, command, what, sure):
        """"Play a movie", "play something", "play it again", "play Bohemian Rhapsody", "play songs by Queen" (hunt
        2026-12-16: each was "I couldn't find X in your movies, music or games", or went to Main). True when taken."""
        from systems import music
        what = re.sub(r"\s+", " ", str(what or "").lower()).strip(" .!?")
        if self._VAGUE_WATCH.match(what):
            return self._open_library(command, "movies")
        if self._VAGUE_LISTEN.match(what):
            return self._handle_music_command("shuffle my music")
        if self._AGAIN.match(what):
            state = self._music("status")
            if state.get("song"):
                reply = self._music("again")
                if not reply.get("ok"):  # a Supervisor from before 1.40: back one and on one is the same song again
                    self._music("previous")
                    reply = self._music("next")
                return self._say_local(command, f"{reply.get('song') or state['song']}, again.")
            return self._say_local(command, "Play what again? Say play music, or continue watching.")
        if not sure or self._game_named(what):
            return False  # a game by that very name comes before a song (2026-12-22)
        try:
            found, by = music.find(what, getattr(config, "MUSIC_DIRS", []))
            if not found and what.startswith("me "):  # "play me Bohemian Rhapsody" (hunt 2026-12-22)
                found, by = music.find(what[3:], getattr(config, "MUSIC_DIRS", []))
        except OSError:
            found, by = [], ""
        if not found:
            return False
        reply = self._music("play", paths=[str(path) for path in found])
        if not reply.get("ok"):
            return self._say_local(command, self._MUSIC_DOWN)
        logger.info("MUSIC by {}: {} song(s)", by, len(found))
        if by == "song" or len(found) == 1:
            return self._say_local(command, f"Playing {reply.get('song')}.")
        return self._say_local(command, f"Playing {len(found)} songs, starting with {reply.get('song')}.")

    def _music_cant(self, command):
        """"Turn off shuffle" and "repeat this song" with music on (hunt 2026-12-22): Main could say it did; the player
        can do neither yet."""
        said = self._plain_words(command).replace("'", "")
        if not (self._NO_SHUFFLE.match(said) or self._ON_REPEAT.match(said)):
            return False
        state = self._music("status")
        if not state.get("song") or state.get("radio"):
            return False
        if self._NO_SHUFFLE.match(said):
            return self._say_local(command, "I can't turn shuffle off in the middle. Say play music to hear them in order.")
        return self._say_local(command, "I can't repeat a song yet. Say play it again when it's done.")

    def _seek_in_song(self, command):
        """"Rewind", "fast forward", "skip ahead 30 seconds", "go to 2 minutes" while music plays and no video is on (live
        2026-12-18: "fast forward one minute" went to Main). False when no music is on."""
        from systems import media
        plain = self._plain_words(command).replace("'", "")
        # "Rewind the song two minutes", "skip the song ahead 30 seconds" (hunt follow-up 2026-12-22: Main took them):
        # the song named between the verb and how far goes, as the movie's does. "Skip the song" is still the next one.
        heard = self._SONG_NAMED.sub(lambda m: m.group(1) or m.group(2), plain)
        control = media.control_command(heard)
        position = media.position_command(heard)
        # A jump, a place or a restart that names a video is the movie's, music on or not (hunt follow-up 2026-12-22:
        # "rewind the movie two minutes" rewound the song).
        if self._NAMES_A_VIDEO.search(plain):
            return False
        restart = self._SONG_RESTART.match(plain) or (control and control[0] == "Restart")
        if not ((control and control[0] == "Seek") or (position is not None and position != media.END) or restart):
            return False
        if self._game_or_video_open():
            return False  # the movie's
        state = self._music("status")
        if not state.get("song"):
            return False
        if state.get("radio"):
            return self._say_local(command, "I can't skip around in a radio station. Say next station for another one.")
        if restart:  # "restart the song", "start over", "go to the beginning" (hunt 2026-12-22: Main took them)
            reply = self._music("again")
            if not reply.get("ok"):  # a Supervisor from before 1.40: back one and on one is the same song again
                self._music("previous")
                self._music("next")
            self.state = State.READY
            return True
        reply = self._music("seek", **({"to": position} if position is not None else {"seconds": control[1]}))
        if not reply.get("ok"):  # a Supervisor from before this (it's restarted at the next login)
            return self._say_local(command, "I can't skip within a song yet. Say next song to skip it.")
        self.state = State.READY  # the music jumping is the answer
        return True

    def _radio_play(self, command, stations, said):
        """Hand the stations to the music player (the first one plays); `said` is what BMO says, with {name}."""
        from systems import radio
        reply = self._music("play", paths=[s["url"] for s in stations], stations=stations)
        # Station names only (2026-12-16: "play the radio" went wrong in a voice test and the log said nothing).
        logger.info("RADIO play {} ({} stations): {}", stations[0].get("name"), len(stations),
                    "ok" if reply.get("ok") else reply.get("error") or "the music player didn't answer")
        if not reply.get("ok"):
            return self._say_local(command, self._MUSIC_DOWN)
        radio.Stations(config.RADIO_STATE_PATH).played(stations)
        return self._say_local(command, said.format(name=stations[0]["name"]))

    def _handle_radio_command(self, command):
        """Internet radio (2026-11-24, systems/radio.py): 'play jazz radio', 'put on NPR', 'play the radio' (the last
        station), 'next station', 'what station is this?', 'save this station', 'play my stations', 'radio off'.
        The music player plays it, so "Hey BMO" quiets it and going to sleep turns it off, as with music."""
        if not getattr(config, "ENABLE_RADIO", True):
            return False
        from systems import radio
        asked = radio.request(command)
        if asked is None:
            return False
        what, about = asked
        stations = radio.Stations(config.RADIO_STATE_PATH)
        state = self._music("status") if what in ("next", "previous", "what", "save", "off", "pause", "resume") else {}
        on_radio = bool(state.get("radio"))
        if what == "play":
            self._say_local(command, f"Tuning in {about}.")
            try:
                found = radio.search(about)
            except Exception as exc:
                logger.warning("Radio search failed: {}", type(exc).__name__)
                return self._say_local(command, "I couldn't reach the station list. Is the internet on?")
            if not found:
                return self._say_local(command, f"I couldn't find a {about} station.")
            return self._radio_play(command, found, "This is {name}.")
        if what == "last":
            last = stations.last()
            if not last:
                # Nothing played yet (the owner, 2026-12-16): the most popular stations, not a question.
                self._say_local(command, "Tuning in popular stations.")
                try:
                    found = radio.popular()
                except Exception as exc:
                    logger.warning("Radio search failed: {}", type(exc).__name__)
                    return self._say_local(command, "I couldn't reach the station list. Is the internet on?")
                if not found:
                    return self._say_local(command, "What kind of radio? Say a style or a station, like play jazz "
                                                    "radio, or play NPR.")
                return self._radio_play(command, found, "This is {name}.")
            return self._radio_play(command, last, "Here's {name}.")
        if what == "saved":
            saved = stations.saved()
            if not saved:
                return self._say_local(command, "You haven't saved any stations yet. While one plays, say save this "
                                                "station.")
            return self._radio_play(command, saved, "Your stations. First, {name}.")
        if what == "list":
            names = [s.get("name", "a station") for s in stations.saved()]
            if not names:
                return self._say_local(command, "You haven't saved any stations yet. While one plays, say save this "
                                                "station.")
            listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            return self._say_local(command, f"Your saved stations are {listed}. Say play my stations to hear them.")
        if not state:
            return self._say_local(command, self._MUSIC_DOWN)
        if not on_radio:
            return self._say_local(command, "The radio isn't on. Say play the radio, or a style like jazz radio.")
        if what == "what":
            station = state.get("station") or {}
            about_it = f", {station['about'].lower()}" if station.get("about") else ""
            return self._say_local(command, f"This is {station.get('name', 'a station')}{about_it}.")
        if what == "save":
            station = state.get("station") or {}
            fresh = stations.save(station)
            return self._say_local(command, f"Saved {station.get('name')}. Say play my stations to hear your saved ones."
                                   if fresh else f"{station.get('name')} is already saved.")
        if what == "off":
            self._music("stop")
            return self._say_local(command, "Radio off.")
        reply = self._music(what)
        if what in ("next", "previous"):
            return self._say_local(command, f"{reply.get('song')}." if reply.get("ok") else "There's no other station.")
        self.state = State.READY  # pausing or carrying on is the answer
        return True

    def _handle_media_command(self, command):
        """'play Spirited Away', 'play Jimmy Neutron season 2 episode 3', and while a video plays: 'pause',
        'resume', 'next episode', 'skip ahead 30 seconds', 'stop the movie' (systems/media.py)."""
        if not getattr(config, "ENABLE_MEDIA_COMMANDS", True):
            return False
        from systems import media
        player = self._player()
        running = player.running()
        titles = ()
        if running:
            videos = media.library(config.MEDIA_DIRS)
            titles = {media.short_show(v.show) for v in videos if v.show} | {v.title for v in videos}
        if running and media.what_on_request(command):
            now = player.now_playing()
            spoken = media.describe(now[0]).spoken if now else None
            return self._say_local(command, f"This is {spoken}." if spoken else "I can't tell what's on right now.")
        position = media.position_command(command) if running else None
        if position is not None:
            now = player.now_playing()
            if not now:
                return self._say_local(command, "The player didn't answer.")
            if position == media.END:  # "go to the end": its last minute (hunt 2026-12-16)
                if not now[2]:
                    return self._say_local(command, "I can't tell how long it is.")
                position = max(0.0, now[2] - 60)
            if now[2] and position > now[2]:
                return self._say_local(command, f"It's only {media.spoken_time(now[2])} long.")
            ok = player.seek(position - now[1])
            return self._say_local(command, "Okay." if ok else "The player didn't answer.")
        if running and media.time_left_request(command):
            now = player.now_playing()
            if not now or not now[2]:
                return self._say_local(command, "I can't tell how long it is.")
            return self._say_local(command, f"About {media.spoken_time(max(0.0, now[2] - now[1]))} left.")
        if running and re.fullmatch(r"(?:play it again|replay it|play (?:it|that) back)", media._plain(command)):
            # Over a movie, the last bit again as "play that again" (hunt 2026-12-22: "Play what again? Say play music");
            # with only music on, "play it again" is still the song from its start.
            ok = player.seek(-media.BACK_SECONDS)
            return self._say_local(command, "Okay." if ok else "The player didn't answer.")
        if running and media.where_in_request(command):
            now = player.now_playing()
            if not now:
                return self._say_local(command, "I can't tell what's on right now.")
            left = f", with about {media.spoken_time(max(0.0, now[2] - now[1]))} left" if now[2] else ""
            return self._say_local(command, f"We're {media.spoken_time(now[1])} in{left}.")
        if running and media.length_request(command):
            now = player.now_playing()
            if not now or not now[2]:
                return self._say_local(command, "I can't tell how long it is.")
            return self._say_local(command, f"It's {media.spoken_time(now[2])} long.")
        if running and media.subtitles_request(command):
            # The player's subtitles aren't something BMO can reach (2026-12-15: it went to Main, who can't either).
            return self._say_local(command, "I can't change the movie's subtitles. Press V on the keyboard to turn "
                                            "them on or off.")
        control = media.control_command(command, titles) if running else None
        if control:
            method, seconds = control
            if method == "Restart":
                ok = player.restart()
                return self._say_local(command, "Back to the start." if ok else "The player didn't answer.")
            if method == "Stop":
                self._restore_movie_volume()  # before closing, or the player keeps the turned-down level
                ok = player.quit()
                self._watch_started_at = None
                return self._say_local(command, "Okay, I stopped it." if ok else "I couldn't stop the player.")
            if method == "Play":
                self._say_local(command, "Okay.")
                player.control("Play")
                return True
            ok = player.seek(seconds) if method == "Seek" else player.control(method)
            spoken = {"Pause": "Paused.", "Next": "Next episode.", "Previous": "Previous episode.",
                      "Seek": "Okay."}.get(method, "Okay.")
            return self._say_local(command, spoken if ok else "The player didn't answer.")
        if re.search(r"\bhow many (?:episodes|seasons|eps)\b", command, re.I):
            # Counted from the files (live 2026-12-14: Main guessed 29 episodes of Twin Peaks; there are 48).
            counted = media.count_question(command, media.library(config.MEDIA_DIRS))
            if counted:
                return self._say_local(command, counted)
        if re.search(r"\bhow many (?:movies|films|shows|tv shows|series|videos|songs|tracks)\b", command, re.I):
            from systems import music
            asked_songs = re.search(r"\b(?:songs|tracks)\b", command, re.I)
            counted = media.library_count(command, [] if asked_songs else media.library(config.MEDIA_DIRS),
                                          len(music.songs(config.MUSIC_DIRS)) if asked_songs else None)
            if counted:
                return self._say_local(command, counted)
        from systems import media_phrases
        if not running and media_phrases.continue_watching(command):
            return self._continue_watching(command)
        if not running and not self._game_or_video_open() and re.search(
                r"\b(?:movie|video|show|episode|film|cartoon)\b", self._plain_words(command)):
            # "Rewind the movie two minutes", "pause the show", "stop the movie" with none on (hunt follow-up
            # 2026-12-22): Main, which can't see the player, could say it did.
            control = media.control_command(command)
            if (control and control[0] in ("Pause", "Stop", "Restart", "Seek")) or media.position_command(command) is not None:
                return self._say_local(command, "There's no movie or show on.")
        if not running and self._LAST_WATCHED.match(media._plain(command)):
            # "What was I watching?" (hunt 2026-12-22: Main, which can't know): the last thing on, from his own memory
            last = media.LastPlayed(config.MEDIA_STATE_PATH).last()
            if not last:
                return self._say_local(command, "I don't know what you were watching yet. Say play, and its name.")
            return self._say_local(command, f"The last thing you watched was {media.describe(Path(last)).spoken}. Say continue "
                                            "watching to pick it up.")
        wanted = media.play_request(command)
        if not wanted:
            return False
        return self._play_video(command, wanted, from_start=media.from_start(command))

    def _continue_watching(self, command):
        """'continue watching' / 'pick up where I left off' / 'resume my show': the last thing that was on."""
        from systems import media
        last = media.LastPlayed(config.MEDIA_STATE_PATH).last()
        if not last or not Path(last).exists():
            return self._say_local(command, "I don't know what you were watching yet. Say play, and its name.")
        video = media.describe(Path(last))
        return self._play_video(command, show=video.show) if video.show else self._play_video(command, path=last)

    def _player(self):
        """BMO's movie player (systems/media.Player); it saves its place in ~/.bemo/watch-later on closing."""
        player = getattr(self, "_media_player", None)
        if player is None:
            from systems import media
            # Celluloid, or plain mpv where there's no Celluloid (2026-12-23)
            player = self._media_player = media.make_player(watch_later=getattr(config, "MEDIA_WATCH_LATER_DIR", None))
        return player

    def _play_video(self, command, wanted=None, *, show=None, path=None, from_start=False):
        """Play what was asked for (a title, or a movie or whole show from the library), from where it was stopped
        unless from_start. False when there's no such movie or show (then "play <game>" and others carry on)."""
        from systems import media
        player = self._player()
        videos = media.library(config.MEDIA_DIRS)
        memory = media.LastPlayed(config.MEDIA_STATE_PATH)
        folder = getattr(config, "MEDIA_WATCH_LATER_DIR", None)

        def resumable(path):
            at = media.saved_position(path, folder)
            return at is not None and not media.near_end(at, memory.length(path))

        if show:
            episodes = media.episodes_of(show, videos)
            video = media.show_episode(episodes, memory.load(), resumable) if episodes else None
        elif path:
            video = next((v for v in videos if str(v.path) == str(path)), None)
        else:
            video = media.find(wanted, videos, memory.load(), resumable)
        if video is None:
            return False
        if not media.player_installed():  # not "Playing" with nothing to play it (2026-12-22, other Linux)
            return self._say_local(command, "I can't play movies here yet: the Celluloid video player isn't installed.")
        at = None if from_start else media.saved_position(video.path, folder)
        if from_start or (at is not None and media.near_end(at, memory.length(video.path))):
            media.forget_position(video.path, folder)  # into the credits last time: from the top
            at = None
        if getattr(self, "library_view", None) is not None and not self._close_screen(self.library_view):
            return True
        where = f", from {media.spoken_time(at)} in" if at and at >= 60 else ""
        self._say_local(command, f"Playing {video.spoken}{where}." if not from_start
                        else f"Playing {video.spoken} from the beginning.")
        self._watch_started_at = time.monotonic()
        queue = media.queue_for(video, videos)
        player.play_files(queue, from_start=from_start)
        self._quiet_music_for_watching()
        memory.remember(video)
        self._start_media_watch(player, memory)
        logger.info("MEDIA playing {} ({} queued{})", video.path.name, len(queue),
                    ", from the start" if from_start else f", resuming at {int(at)} s" if at else "")
        return True

    def _quiet_music_for_watching(self):
        """A movie or game starting: the music pauses and the radio stops (hunt 2026-12-22: both played at once, with
        nothing on the screen to stop the music). "Resume the music" carries it on after."""
        try:
            state = self._music("status")
            if state.get("radio"):
                self._music("stop")
            elif state.get("playing"):
                self._music("pause")
        except Exception:
            logger.exception("Could not quiet the music for a movie or game")

    def _start_media_watch(self, player, memory):
        """While the player is open, note which episode is on (systems/media.watch); a new play replaces it."""
        from systems import media
        self._media_watch_generation = generation = getattr(self, "_media_watch_generation", 0) + 1
        threading.Thread(target=media.watch, args=(player, memory), daemon=True, name="media-watch",
                         kwargs={"stop": lambda: self._media_watch_generation != generation}).start()

    def _restore_movie_volume(self):
        """The movie's own volume back now, if "Hey BMO" turned it down (live 2026-10-28: "stop" closed the player
        at 25 %, and Celluloid and the saved place both kept it)."""
        ducker = getattr(self, "_ducker", None)
        if ducker:
            try:
                ducker.restore()
            except Exception:
                logger.exception("Could not restore the movie's volume")

    def _movie_false_alarm(self):
        """The movie was turned down for "Hey BMO" but the phrase had none: it was the movie talking. Back up at
        once; without the owner's voice check, no more ducking for two minutes (live 2026-10-30: it pumped every
        10 to 15 seconds until the microphone was unplugged)."""
        ducker = getattr(self, "_ducker", None)
        if not ducker or not ducker.ducked:
            return
        if getattr(ducker, "personal", False):
            ducker.restore()
        else:
            ducker.hold_off(120)
            logger.info("MEDIA that duck was the movie's own sound; no ducking for 2 minutes")

    def _movie_ducker(self):
        """While a video plays, a Ducker that turns it down on "Hey BMO" (systems/media.Ducker); restores the
        volume from the previous turn first. None when nothing plays."""
        ducker = getattr(self, "_ducker", None)
        keep = getattr(self, "_keep_movie_ducked", False)
        self._keep_movie_ducked = False
        if ducker and keep and ducker.ducked:
            return ducker  # stays down for the command after a bare "Hey BMO"
        if ducker:
            try:
                ducker.restore()
            except Exception:
                logger.exception("Could not restore the movie's volume")
        if not getattr(config, "ENABLE_MEDIA_COMMANDS", True):
            return None
        now = time.monotonic()
        cached = getattr(self, "_movie_status", None)
        if cached is None or now - cached[0] > 3.0:
            status = None
            try:
                from systems import media
                player = self._player()
                status = player.status()
            except Exception:
                logger.exception("Could not ask the player for its status")
            cached = self._movie_status = (now, status)
        if cached[1] != "Playing":
            return None
        stamp = self._voice_check_stamp()
        if ducker and getattr(ducker, "voice_stamp", None) != stamp:
            ducker = self._ducker = None  # "learn my voice" was done (again): use the new voice check
        if ducker is None:
            try:
                from openwakeword.model import Model
                from systems import media
                from systems.wake_enrollment import load_personal
                # The owner's voice check from "learn my voice", like the standby wake (systems/wakeword.py):
                # 2026-10-31 the plain detector took movie dialogue for "Hey BMO" 4 times in 15 minutes.
                directory = Path(config.WAKEWORD_MODEL_PATH).parent
                personal = load_personal(directory)
                verifier = directory / personal["verifier"] if personal.get("verifier") else None
                extra = {}
                if verifier is not None and verifier.is_file():
                    extra = {"custom_verifier_models": {Path(config.WAKEWORD_MODEL_PATH).stem: str(verifier)},
                             "custom_verifier_threshold": float(personal.get("verifier_gate", 0.2))}
                model = Model(wakeword_models=[str(config.WAKEWORD_MODEL_PATH)], inference_framework="onnx",
                              melspec_model_path=str(config.WAKEWORD_MELSPEC_PATH),
                              embedding_model_path=str(config.WAKEWORD_EMBEDDING_PATH), **extra)
                ducker = self._ducker = media.Ducker(
                    self._media_player, lambda frame: float(next(iter(model.predict(frame).values()))))
                ducker.model = model
                ducker.personal = bool(extra)
                ducker.voice_stamp = stamp
                ducker.log = logger.info
                logger.info("MEDIA ducking {}", "with the owner's voice check" if extra
                            else "without a voice check (say 'learn my voice')")
            except Exception:
                logger.exception("Movie ducking unavailable")
                self._ducker = False
                return None
        if ducker is False:
            return None
        ducker.model.reset()
        return ducker

    def _watching_command(self, request):
        """A game, movie, sound or sleep command, said any of the ways BMO knows (2026-10-28)."""
        if self._WATCHING_COMMAND.search(self._plain_words(request)):
            return True
        said = self._normalize_command_text(str(request)).strip(" .!?")
        if self._PET_HIDE.match(said) or self._PET_SHOW.match(said):
            return True  # the desktop pet too (live test 2026-12-24: "hide the desktop pet" over the game library)
        from systems import media, media_phrases, reminders, sound
        # "Go to 10 minutes", "how much time is left?", "turn on subtitles" too (voice test 2026-12-16: dropped as "not a
        # game or video command" while the episode played).
        if (media.control_command(request) or media.position_command(request) is not None
                or media.time_left_request(request) or media.length_request(request) or media.subtitles_request(request)
                or media.where_in_request(request)
                or media_phrases.close_game(request, game_on=True)):
            return True
        # And what's on, the sound said any way, good night, timers, reminders and alarms, and the time (hunt
        # 2026-12-16: "what am I watching?", "it's too loud" and "set a timer" got "I'll answer that once the movie is
        # off" or "I didn't catch that"). None of them goes to a brain.
        from systems import brightness
        from systems.grounding import CLOCK_TOPICS, live_data_topic
        plain = reminders.plain(request)
        waiting = getattr(self, "_reminder_waiting", None)
        # The screen's brightness too (hunt 2026-12-22: "dim the screen" over a movie was "Sorry, I didn't catch that").
        return bool(media.what_on_request(request) or sound.parse_sound_command(request) is not None
                    or brightness.parse(request) is not None
                    or self._EMERGENCY_CALL.match(re.sub(r"[,.!?]+", " ", str(request)).strip())  # over a movie too
                    or self._is_good_night(request) or self._is_sleep_command(self._normalize_command_text(request))
                    or reminders.parse(request) is not None
                    or self._REMINDER_LIKE.match(plain) or live_data_topic(str(request)) in CLOCK_TOPICS
                    or (waiting and time.monotonic() < waiting["until"]))

    def _game_or_video_open(self):
        """A game or a video is on. The player can take a few seconds to show up after BMO starts it."""
        started = getattr(self, "_watch_started_at", None)
        if started is not None and time.monotonic() - started < self._JUST_STARTED_SECONDS:
            return True
        self._managed_display_cache_until = 0.0
        if self.managed_display_active():
            return True
        if not getattr(config, "ENABLE_MEDIA_COMMANDS", True):
            return False
        try:
            player = self._player()
            return player.bmo_player_open()
        except Exception:
            logger.exception("Could not check for an open video")
            return False

    def _station_just_came_up(self):
        from systems import sky
        view = getattr(self, "library_view", None)
        if view is not None and view.active and view.kind == "sky" and view.extra.get("mode") == "iss":
            return True
        talked = self._station_talk_at
        return talked is not None and time.monotonic() - talked < sky.STATION_TALK_SECONDS

    def _media_holds_keep_going(self):
        """"Keep going" resumes a movie, a game's video or music first (the pause / resume command), paused music too
        (2026-12-16)."""
        for check in ("_game_or_video_open", "_music_playing", "_music_paused"):
            try:
                if getattr(self, check)():
                    return True
            except Exception:
                noted("chat._media_holds_keep_going")
                continue
        return False

    def _music_paused(self):
        """Music is on but paused, so "keep going" is for it."""
        try:
            status = self._music("status")
            return bool(status.get("paused")) and bool(status.get("song") or status.get("station"))
        except Exception:
            noted("chat._music_paused")
            return False
