"""The screen: the face, text and picture size, brightness, lists and the help center: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import os
import re
import threading
import time
from loguru import logger
from pathlib import Path
from systems import calibration
from systems.quiet_failures import noted
from systems.spoken_match import closest as closest_spoken
from systems.supervisor import SupervisorError
from systems.chat import State


class ScreenPart:
    def _begin_model_switch_visual(self, from_label: str, to_label: str):
        with self._visual_lock:
            self._model_switch_generation += 1
            self._model_switch_active = True
            self._model_switch_from = str(from_label or "Bemo")
            self._model_switch_to = str(to_label or "specialist")
            self._model_switch_started_monotonic = time.monotonic()
            self._model_switch_finished_monotonic = 0.0
            self._model_switch_success = None

    def _finish_model_switch_visual(self, success: bool):
        with self._visual_lock:
            self._model_switch_active = False
            self._model_switch_finished_monotonic = time.monotonic()
            self._model_switch_success = bool(success)
            # Finishing a handoff is activity from Bemo's perspective; start the
            # CRT idle countdown after the work is actually back at the bench.
            self._last_user_activity_monotonic = time.monotonic()

    def visual_status(self):
        """Thread-safe renderer snapshot using real desktop-wide idle time."""
        with self._visual_lock:
            now = time.monotonic()
            internal_idle = max(0.0, now - self._last_user_activity_monotonic)
            status = {
                "model_switch_generation": self._model_switch_generation,
                "model_switch_active": self._model_switch_active,
                "model_switch_from": self._model_switch_from,
                "model_switch_to": self._model_switch_to,
                "model_switch_started": self._model_switch_started_monotonic,
                "model_switch_finished": self._model_switch_finished_monotonic,
                "model_switch_success": self._model_switch_success,
                "display_mode": self.interface_settings.display_mode,
                "tts_enabled": self.interface_settings.tts_enabled,
                "calibrating": bool(self._calibrating),
                "calibration_text": getattr(self, "_calibration_line", ""),
                "parts_menu": now < float(getattr(self, "_parts_menu_until", 0.0)),
                "parts_menu_busy": bool(self._parts_menu_busy),
            }
        update_view = getattr(self, "update_view", None)
        setup_view = update_view if update_view is not None and update_view.active else self.setup_view
        status["setup"] = setup_view.snapshot() if setup_view.active else None
        library_view = getattr(self, "library_view", None)
        status["library"] = library_view.snapshot() if library_view is not None else None
        status["indicator"] = self._indicator()
        status["music"] = self._music_on_screen()
        status["radio"] = getattr(self, "_music_station", None) if status["music"] else None
        status["caption"] = (getattr(self, "_caption_text", "") if self.interface_settings.captions else "")
        status["caption_started"] = self._caption_started
        status["falling_asleep"] = getattr(self, "_falling_asleep_since", None)
        status["idle_seconds"] = self.desktop_idle_monitor.idle_seconds(internal_idle)
        if (status["library"] or {}).get("kind") == "projects":
            status["project_mode"] = self._project_mode_status(status, now)
        return status

    def _indicator(self):
        """The corner symbol on BMO's face (2026-10-31): 'ready'; 'listening' once he's been woken by "Hey BMO"
        (waiting for the command, or taking in what you say after it, or waiting for your yes/no); 'thinking';
        None while he talks (his microphone is paused then). 'testing' during the speed test."""
        if self._speed_testing:
            return "testing"
        if self.state is State.THINKING:
            return "thinking"
        if self.state is State.TALKING:
            return None
        if self.state is State.RESPONDING:  # about to talk: the symbol stays until the sound starts
            return "listening" if self._woken else "thinking"
        if self._woken or self._armed():
            return "listening"
        return "ready"

    def managed_display_active(self):
        """Return True while Supervisor-managed fullscreen media/games own the CRT.

        Gamepad activity is not visible to Bemo's pygame window, so without this
        guard the normal idle timer could launch a Wine screensaver on top of a
        running game. The status socket is polled at most once every two seconds.
        """
        now = time.monotonic()
        if now < self._managed_display_cache_until:
            return self._managed_display_active
        active = False
        if self.supervisor is not None:
            try:
                status = self.supervisor.status()
                running = set((status.get("apps") or {}).keys())
                active = bool(running & {"games", "game-session", "media"})
            except SupervisorError:
                active = self._managed_display_active
        self._managed_display_active = active
        self._managed_display_cache_until = now + 2.0
        return active

    def set_display_mode(self, mode: str) -> str:
        selected = self.interface_settings.set_display_mode(mode)
        self.note_user_activity()
        return selected

    def toggle_display_mode(self) -> str:
        selected = self.interface_settings.toggle_display_mode()
        self.note_user_activity()
        return selected

    def text_display_snapshot(self) -> dict:
        with self._visual_lock:
            messages = [dict(item) for item in self._display_log[-10:]]
            live_user = self._live_user_text
            live_assistant = self._live_assistant_text
        if live_user and (not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != live_user):
            messages.append({"role": "user", "content": live_user})
        if live_assistant and (not messages or messages[-1].get("role") != "assistant" or messages[-1].get("content") != live_assistant):
            messages.append({"role": "assistant", "content": live_assistant})
        settings = self.interface_settings.status()
        return {
            "messages": messages[-10:],
            "display_mode": settings["display_mode"],
            "tts_enabled": settings["tts_enabled"],
            "state": self.state.name.lower(),
            "profile": self.active_profile_name,
        }

    def _handle_library_command(self, command):
        """'show my movies' / 'show my games'; while one is on the screen: scroll, 'play number 3', close."""
        from systems import library
        kind = library.open_request(command)
        if kind == "projects":
            return self._open_project_list(command)
        if kind == "games" and self._open_game_library(command):
            return True  # ES-DE, rather than his own row of games (the owner's choice, 2026-12-24)
        if kind:
            return self._open_library(command, kind)
        view = getattr(self, "library_view", None)
        asked = library.delete_request(command)
        if asked and view is not None and view.active and view.kind == "projects":
            return self._delete_from_list(command, asked)
        if asked:  # deleted from the list, by number or name. Never "number 1" with a stray word in front: that plays it.
            if not asked["says_project"]:
                return False
            if "this" in asked:
                return self._open_project_list(command, to_delete=True)
            # Named from the face (live 2026-12-12): the list comes up and he asks about it straight away, then it
            # goes again. It only opened the list, so it had to be said twice, and it stayed in project mode.
            self._show_projects()
            self._delete_asked = False
            answered = self._delete_from_list(command, asked)
            if self._delete_asked and self.library_view.active and not self.project_manager.active_slug:
                self.library_view.close()  # back to his face; a name he couldn't find leaves the list up to pick from
            return answered
        if view is not None and view.kind == "projects" and (self._screen_back(view, command)
                                                             or self._handle_project_switch(command)):
            return True
        if self._closes_carousel(command):
            self._close_screen(view)
            self.state = State.READY
            return True
        if view is None or not view.active:
            if library.command(command) and library.command(command)[0] == "play":
                return self._say_local(command, "Say, show my movies, or show my games, and then the number.")
            if self._ALREADY_CLOSED.match(self._plain_words(command)):
                if re.search(r"\bgames? library$", self._plain_words(command)) and self._game_library_open():
                    return False  # ES-DE's, the game library app: closed by the Supervisor (the Windows test, 2026-12-24)
                # The screen closed by itself (live 2026-12-18: "close the weather" then went to Main, which could say it
                # closed something). Only screens: "close the game" and "close Firefox" are others'.
                return self._say_local(command, "That's already closed.")
            return False
        action = None
        if re.fullmatch(r"(?:(?:play|watch|open|start|pick|choose|select|put on) )?(?:the )?(?:last|final|bottom) "
                        r"(?:one|item|movie|show|song|game|project)\W*", self._normalize_command_text(command)):
            # "play the last one" (2026-12-15: it went to the game launcher); before the list's own commands, which
            # took "the last one" as back a page (hunt 2026-12-16: "That's the top of the list.")
            action = ("play", len(view.items))
        said = self._normalize_command_text(command).strip(" .!?")
        if view.kind in ("movies", "music", "games") and view.items and self._PICK_FOR_ME.fullmatch(said):
            # "Play a random one", "pick one for me", "surprise me" with a list up (hunt 2026-12-22: the game launcher was
            # asked for "a random one", and "pick one for me" played number one); the music's are shuffled.
            import random
            action = ("shuffle", 0) if view.kind == "music" else ("play", random.randint(1, len(view.items)))
        elif view.kind == "music" and view.items and self._PLAY_THEM_ALL.fullmatch(said):
            action = ("play", 1)  # "play all" (it went to the game launcher): from the first song on through the rest
        action = action or library.command(command)
        if not action:
            # A list command after something misheard ("40 episodes in the season two four. Scroll down." went to Main,
            # live 2026-12-14): the last sentence, when it's one on its own.
            last = re.split(r"(?<=[.!?])\s+", str(command).strip())[-1]
            if last != str(command).strip() and len(last.split()) <= 4:
                action = library.command(last)
                command = last if action else command
        return self._library_action(command, *action) if action and self._screen_takes(view, action) else False

    @staticmethod
    def _screen_takes(view, action):
        """The weather screens have no numbers to pick, and the radar only closes (a heard "three" isn't for them).
        "Play this one" only means the game in the middle of the carousel."""
        if action[0] == "here":
            return bool(getattr(view, "carousel", False))
        if action[0] == "shuffle":
            return view.kind == "music"
        if view.kind == "radar":
            return action[0] == "close"
        if view.kind == "help":  # numbers pick a subject; a subject's own commands have none
            return action[0] != "play" or view.extra.get("page") == "home"
        if view.kind == "sky":
            return action[0] == "close" or (action[0] != "play" and len(view.items) > view.per_page)
        return not (view.kind == "weather" and action[0] == "play")

    def _back_to_face(self, closing=()):
        """His face in front again after a USB job, and the file windows of an ejected stick closed (2026-11-01:
        plugging a stick in makes the desktop open one over his face, and it stayed there). Never stops the job."""
        try:
            from systems.adapters import desktop
            desk = desktop()
            titles = {f"{Path(root).name} - Thunar" for root in closing}
            for window_id, window in desk.windows().items():
                if window.title in titles:
                    desk.close(window_id)
            for window_id in desk.window_ids(os.getpid()):
                desk.activate(window_id)
        except Exception:
            logger.exception("Could not bring the face back")

    def _handle_show_face(self, command):
        """'Hey BMO, show your face' (2026-11-01): his window in front, from anywhere. Nothing else closes. A
        movie or game keeps the screen: those have their own stop."""
        from systems.media_phrases import clean
        if not self._SHOW_FACE.match(clean(command)):
            return False
        if self.managed_display_active():
            return self._say_local(command, "I'm behind the movie or game right now. Stop it and I'll be back.")
        if self.interface_settings.display_mode != "face":
            self.set_display_mode("face")
        self.note_user_activity()
        self._back_to_face()
        return self._say_local(command, "Here I am!")

    def library_pad(self, action):
        """A controller on a list or a carousel (systems/pad_input.py): move, A plays the one in the middle, B closes,
        Y shuffles the music. From the window's own thread, so starting a game goes to a thread of its own."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active:
            return False
        self.note_user_activity()
        if action in ("next", "previous"):
            view.scroll(1 if action == "next" else -1)
            return True
        if action == "back":
            if view.kind == "projects":
                return self.leave_project_mode()  # queue the close on the chat thread, as Esc does
            self._close_screen(view)
            return True
        if action == "shuffle" and view.kind == "music":
            threading.Thread(target=self._library_action, args=("controller", "shuffle"), name="bemo-pad-shuffle",
                             daemon=True).start()
            return True
        if action == "select" and getattr(view, "carousel", False):
            threading.Thread(target=self._library_action, args=("controller", "here"), name="bemo-pad-pick",
                             daemon=True).start()
            return True
        return False

    def _bare_library_command(self, heard):
        """Scroll, 'play number 3' and close without Hey BMO while a library is on the screen."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or len(str(heard).split()) > 5:
            return False
        if view.kind == "projects":
            # Live 2026-12-10: a phone in the room was taken as a request. In the workbench speech always needs
            # "Hey BMO" (the owner's call); typing never does.
            return False
        if self._music_playing():
            return False  # a song's words could scroll, play or close it: "Hey BMO" first, as with a movie
        from systems import library
        if view.kind == "help" and self._help_screen_command(heard):
            return True
        asked = library.delete_request(heard)
        if asked:
            return self._delete_from_list(heard, asked) if view.kind == "projects" else False  # it still takes "Hey BMO, yes"
        if view.kind == "projects" and (self._screen_back(view, heard) or self._handle_project_switch(heard)):
            return True
        if self._closes_carousel(heard):
            self._close_screen(view)
            return True
        action = library.command(heard)
        if action is None or not self._screen_takes(view, action):
            return False
        if (view.kind == "projects" and action[0] == "close"
                and not re.search(r"^\W*(?:close|hide|exit|quit|leave|dismiss)\b"
                                  r"|\b(?:projects?|work ?bench|work mode|productivity|chat|screen)\b", str(heard).lower())):
            return False  # project mode stays until it's closed: a stray "never mind" in the room doesn't (2026-12-09)
        logger.info("LIBRARY {} without Hey BMO", action[0])
        try:
            return self._library_action(heard, *action)
        except Exception:
            logger.exception("Library command failed")
            return False

    def _open_game_library(self, command):
        """"Show my games" opens the game library, ES-DE, where it's installed; False shows his own row of games
        instead (no ES-DE here, or no Supervisor to start it)."""
        if not self.supervisor or not getattr(config, "ENABLE_GAME_SUBSYSTEM", True):
            return False
        try:
            from systems.games import GameLibrary
            if not GameLibrary(config.GAME_ROOT, config.APP_ROOT).frontend_binary():
                return False
            result = self.supervisor.launch_app("games")
        except SupervisorError:
            return False
        if not result.get("ok"):
            logger.warning("The game library didn't start: {}", result.get("error"))
            return False
        return self._say_local(command, "games is already open." if result.get("already_running") else "Launching games.")

    def _open_library(self, command, kind):
        from systems import library
        stills = getattr(config, "LIBRARY_STILLS_DIR", config.DATA_ROOT / "library-stills")
        if kind == "movies":
            items = library.with_stills(library.movie_items(config.MEDIA_DIRS), stills)
        elif kind == "music":
            items = library.music_items(getattr(config, "MUSIC_DIRS", []), covers=config.DATA_ROOT / "music-covers")
        else:
            from systems.games import GameLibrary
            items = library.game_items(GameLibrary(config.GAME_ROOT, config.APP_ROOT))
        view = self.library_view
        if view.kind == "projects" and not self._close_screen(view):
            return True
        # Games and music scroll side to side, one in the middle (2026-11-15; music 2026-11-17).
        view.open(kind, items, carousel=kind in ("games", "music"))
        self.note_user_activity()
        name = {"movies": "movies and shows", "music": "music"}.get(kind, "games")
        if not items and kind == "music":
            line = "I don't have any music yet. It goes in the Music folder."
        elif kind == "music":
            line = (f"Here's your music, {len(items)} song{'s' if len(items) != 1 else ''}, A to Z. Say next or back to "
                    "look, play this one, or shuffle.")
        elif not items:
            where = ("They go in the Videos folder" if kind == "movies" else "They go in my games folder")
            line = f"I don't have any {name} yet. {where}, or say, Hey BMO, sort my downloads."
        elif kind == "games":
            line = f"Here are your games, {len(items)} in all. Say next or back to look, and play this one to start it."
        else:
            line = f"Here are your {name}, {len(items)} in all. Say play and a number"
            line += ", or scroll down." if len(items) > view.per_page else "."
        if kind == "movies" and any(i.picture is None and i.still_from for i in items):
            generation = view.generation
            threading.Thread(target=library.make_stills, args=(view, items, stills), daemon=True,
                             name="library-stills", kwargs={"stop": lambda: view.generation != generation}).start()
        logger.info("LIBRARY {} open: {} items", kind, len(items))
        return self._say_local(command, line)

    def _open_project_list(self, command, to_delete=False):
        """'Hey BMO, show my projects' (2026-11-02): the projects screen, a sidebar with the open one's conversation
        beside it (2026-12-08)."""
        if config.LITE:  # no project mode in Lite (2026-12-23)
            return self._say_local(command, self.NO_PROJECTS_IN_LITE)
        items = self._show_projects()
        view = self.library_view
        slug = self.project_manager.active_slug
        if not items:
            line = "Project mode. You don't have any projects yet. Click new project, or say create project, and a name."
        elif to_delete:
            line = "Here are your projects. Say delete and its number."
        elif slug:
            name = next((str(item.title).removesuffix(" (open)") for item in items if item.key == slug), slug)
            line = f"Project mode, on {name}."
        else:
            line = "Project mode. Click a project, or say open and its number"
            line += ", or scroll down." if len(items) > view.per_page else "."
        logger.info("LIBRARY projects open: {} items", len(items))
        return self._say_local(command, line)

    def _delete_from_list(self, command, asked):
        """'Delete number 2' with the project list up (2026-11-03). He names it and it takes "Hey BMO, yes"; silence, or
        anything he can't hear, keeps it. It goes to the Trash, so it can be restored."""
        view, manager = self.library_view, self.project_manager
        self.note_user_activity()
        if "number" in asked:
            item = view.item(asked["number"])
            if item is None:
                return self._say_local(command, f"There's no number {asked['number']}. The list goes up to {len(view.items)}.")
        elif "this" in asked:
            if len(view.items) != 1:
                return self._say_local(command, "Which one? Say delete and its number.")
            item = view.items[0]
        else:
            slug = manager.resolve_project(asked["name"])  # exact only: a close name is never enough to delete
            item = next((row for row in view.items if row.key == slug), None) if slug else None
            if item is None:
                return self._say_local(command, f"I don't see a project called {asked['name']}. Say delete and its number.")
        name = item.title.removesuffix(" (open)")
        count = manager.file_count(item.key)
        files = f" It has {count} file{'' if count == 1 else 's'}." if count else ""
        self._delete_asked = True
        approved = self._confirm_by_voice(f"Delete the project {name}?{files} It goes to the Trash. Say Hey BMO, yes, or no.",
                                          tag="PROJECT_DELETE", target=item.key,
                                          extra_yes={"delete it", "yes delete it"},
                                          extra_no={"keep it", "keep", "no keep it", "know", "now", "no no", "don t", "dont", "no don t", "no dont",
                                                    "don t delete it", "dont delete it", "do not delete it", "no don t delete it", "no dont delete it"})
        self.note_user_activity()
        if not approved:
            return self._say_local(command, f"Okay, I kept {name}.")
        try:
            manager.trash_project(item.key)
        except OSError:
            logger.exception("Could not move the project to the Trash")
            return self._say_local(command, f"I couldn't move {name} to the Trash, so it's still here.")
        logger.info("PROJECT moved to the Trash: {}", item.key)
        self._follow_project()  # the open one was closed on the way to the Trash
        return self._say_local(command, f"{name} is in the Trash, if you change your mind.")

    def _library_action(self, command, action, number=0):
        view = self.library_view
        self.note_user_activity()
        logger.info("LIBRARY {}{}", action, f" {number}" if number else "")
        if view.kind == "projects" and action in ("down", "up", "top", "bottom"):
            # The project list is one list now, scrolled on the screen (2026-12-12), not pages of ten.
            from systems import project_screen
            project_screen.request_side_scroll({"down": 1, "up": -1, "top": -10**6, "bottom": 10**6}[action])
            self.state = State.READY
            return True
        if action in ("down", "up"):
            if view.scroll(1 if action == "down" else -1):
                self.state = State.READY  # the page turning is the answer
                return True
            return self._say_local(command, "That's the end of the list." if action == "down"
                                   else "That's the top of the list.")
        if action in ("top", "bottom"):
            view.to_top() if action == "top" else view.to_bottom()
            self.state = State.READY
            return True
        if action == "close":
            self._close_screen(view)
            self.state = State.READY
            return True
        if action == "shuffle":  # all of them, in any order (2026-11-17)
            paths = [row.key for row in view.items if row.kind == "song"]
            if not paths:
                return self._say_local(command, "I don't have any music yet. It goes in the Music folder.")
            view.close()
            reply = self._music("play", paths=paths, shuffle=True)
            return self._say_local(command, f"Shuffling your music. First up, {reply.get('song')}." if reply.get("ok")
                                   else self._MUSIC_DOWN)
        if action == "here":
            number = view.top + 1
        item = view.item(number)
        if item is None:
            return self._say_local(command, f"There's no number {number}. The list goes up to "
                                            f"{len(view.items)}.")
        if item.kind == "project":
            return self._switch_project(command, item.key)
        if item.kind == "song":  # that song, then the ones after it (2026-11-15)
            paths = [row.key for row in view.items if row.kind == "song"]
            view.close()
            reply = self._music("play", paths=paths, start=paths.index(item.key))
            return self._say_local(command, f"Playing {item.title}." if reply.get("ok") else self._MUSIC_DOWN)
        if item.kind == "help":
            return self._open_help(command, item.key)
        if item.kind == "game":
            view.close()
            try:
                result = self.supervisor.launch_game(Path(item.key).stem)
            except SupervisorError:
                return self._say_local(command, "The supervisor is not responding.")
            if result.get("ok"):
                self._watch_started_at = time.monotonic()
                self._game_title = item.title  # for "what game is this?"
                self._quiet_music_for_watching()
                return self._say_local(command, f"Launching {item.title}.")
            return self._say_local(command, str(result.get("error") or f"I couldn't start {item.title}."))
        if item.kind == "show":
            played = self._play_video(command, show=item.key)
        else:
            played = self._play_video(command, path=item.key)
        return played or self._say_local(command, f"I couldn't find {item.title} any more.")

    def _show_parts_menu(self, seconds, busy=False):
        with self._visual_lock:
            self._parts_menu_until = time.monotonic() + float(seconds)
            self._parts_menu_busy = bool(busy)

    def _handle_help(self, command):
        """'Hey BMO, help' and 'weather commands' (2026-11-03): the help center on his screen. When the screen isn't
        free, "help" still gets the spoken summary further on."""
        from systems import help_center
        view = getattr(self, "library_view", None)
        if view is None or self.managed_display_active():
            return False
        if view.active and view.kind == "help" and self._help_screen_command(command):
            return True
        asked = help_center.request(command)
        if asked and getattr(self, "_current_turn_followup", False) and help_center.needs_hey_bmo(command):
            return False  # part of the conversation (2026-11-03): "My sink's leaking." "What can you do?"
        return self._open_help(command, asked) if asked else False

    def _help_screen_command(self, heard):
        """With the help center up: a subject's name opens it, and back goes to the subjects, then closes."""
        from systems import help_center
        view = self.library_view
        subject = help_center.subject_named(heard)
        if subject:
            return self._open_help(heard, subject)
        if not help_center.asks_back(heard):
            return False
        if view.extra.get("page") == "home":
            view.close()
            self.state = State.READY
            return True
        return self._open_help(heard, help_center.HOME)

    def _show_help_page(self, subject, pick=0):
        """The help center's page for `subject` on the screen; the line to say with it."""
        from systems import help_center, library
        cards, line, per_page = help_center.items(subject)
        items = [library.Item(card.get("subject") or card["say"], "help", card.get("subject", ""), data=card) for card in cards]
        extra = ({"page": "home", "pick": pick} if subject == help_center.HOME
                 else {"page": "subject", "subject": subject, "per_page": per_page})
        self.library_view.open("help", items, grid=False, per_page=per_page, extra=extra, idle_close=300.0)
        self.note_user_activity()
        logger.info("HELP screen: {}", subject)
        return line

    def _open_help(self, command, subject):
        if self.library_view.kind == "projects" and not self._close_screen(self.library_view):
            return True
        return self._say_local(command, self._show_help_page(subject))

    def help_key(self, key):
        """The arrows, Enter and the mouse wheel on the help center, from the window's thread (the owner, 2026-12-17):
        on the subjects, the arrows move the highlight and Enter opens it; on a subject, up and down turn the page and
        left goes back. Nothing said: the screen is the answer. False when the help center isn't up."""
        from systems import help_center
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "help":
            return False
        if view.extra.get("page") == "home":
            count = len(view.items)
            pick = min(max(0, int(view.extra.get("pick") or 0)), max(0, count - 1))
            moves = {"up": -2, "down": 2, "left": -1, "right": 1}
            if key in moves:
                view.update_extra(view.generation, pick=min(max(0, pick + moves[key]), max(0, count - 1)))
                view.scroll(0)
            elif key == "enter" and count:
                self.help_pick(view.items[pick].key)
            else:
                return False
        elif key in ("up", "pageup"):
            view.scroll(-1)
        elif key in ("down", "pagedown"):
            view.scroll(1)
        elif key == "left":
            self.help_pick(help_center.HOME)
        else:
            return False
        self.note_user_activity()
        return True

    def help_pick(self, subject):
        """A subject clicked or picked with Enter, or the subjects again ("home"), with the one just left highlighted."""
        from systems import help_center
        view = self.library_view
        left = view.extra.get("subject") if view.kind == "help" else None
        pick = next((n for n, item in enumerate(help_center.items(help_center.HOME)[0])
                     if item.get("subject") == left), 0) if subject == help_center.HOME else 0
        self._show_help_page(subject, pick)
        return True

    @staticmethod
    def _said_list(labels):
        return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + ", then " + labels[-1]

    def _screen_only_windows(self, listing):
        """Windows of apps that are not on the accessibility bus (e.g. Firefox), from the window manager."""
        _catalog, probe = self._app_tools()
        if probe is None:
            return []
        a11y_pids = {w["pid"] for w in listing.get("windows", [])} if listing.get("ok") else set()
        found, seen = [], set()
        try:
            import psutil
            for w in probe.windows().values():
                if w.pid in a11y_pids or not w.title or w.pid in seen or w.pid <= 0:
                    continue
                seen.add(w.pid)
                try:
                    process = psutil.Process(w.pid).name().lower()
                except psutil.Error:
                    process = (w.wm_class.split(".")[-1] or "").lower()
                found.append({"app": process, "pid": w.pid, "title": w.title, "screen_only": True})
        except Exception:
            logger.exception("Could not list windows for the vision fallback")
        return found

    def _calibration_text(self, state=None):
        manager = self.display_manager
        state = state or manager.current_state()
        rate = manager.current_rate
        hz = f" at {rate:g} hertz" if rate else ""
        return (f"{state.width} x {state.height}{hz}   left {state.crop_left}  right {state.crop_right}  "
                f"top {state.crop_top}  bottom {state.crop_bottom}")

    def _calibration_session(self, command):
        """Settings plan S2 (approved): guided whole-desktop screen calibration.

        The calibration pattern replaces the face while this runs. Short phrases
        work without "Hey BMO" here ("smaller", "move left", "keep it"). Every
        change is a preview: silence for DISPLAY_PREVIEW_TIMEOUT_SECONDS after
        the last thing said puts the screen back, so a black or unreadable
        picture always recovers on its own.
        """
        manager = self.display_manager
        source = self._active_microphone
        if manager is None or source is None:
            return self._say_local(command, "I can't calibrate the screen right now.")
        start = manager.current_state()
        borders = {"left": start.crop_left, "right": start.crop_right, "top": start.crop_top, "bottom": start.crop_bottom}
        result = manager.test_fit(**borders)
        if not result.get("ok"):
            return self._say_local(command, "I couldn't start the screen calibration.")
        desktop = result.get("desktop_fit", True)
        history, last = [], None
        self._calibration_line = self._calibration_text()
        self._calibrating = True
        logger.info("CALIBRATION started at {} (desktop fit={})", self._calibration_line, desktop)
        try:
            self.state = State.RESPONDING
            self.speak("Screen calibration. Make the white frame just visible on all four sides. Say smaller, "
                       "bigger, or move left, right, up or down. When it looks right, say keep it. Or say cancel."
                       + ("" if desktop else " This screen can only adjust my own window, not the whole desktop."))
            misses = 0
            while not self.stop_event.is_set():
                if not manager.pending:
                    logger.info("CALIBRATION preview timed out; screen restored")
                    self.speak("I didn't hear anything for a while, so I put the screen back the way it was.")
                    return True
                utterance = self.listen(source)
                if not utterance:
                    continue
                manager.extend_preview()
                _woke, spoken = self.voice_gate.clipped_wake(utterance)
                action = calibration.parse_calibration(spoken)
                if action is None:
                    guess = closest_spoken(spoken, ("smaller", "bigger", "keep it", "cancel", "undo", "reset",
                                                    "more", "wider", "taller", "narrower", "shorter"))
                    action = calibration.parse_calibration(guess) if guess else None
                    if action is not None:
                        logger.info("CALIBRATION heard {!r} as {!r}", spoken, guess)
                if action is None:
                    misses += 1
                    if misses in (2, 5):
                        self.speak("Say smaller, bigger, move left, right, up or down, keep it, or cancel.")
                    continue
                misses = 0
                do = action["do"]
                if do == "keep":
                    saved = manager.approve()
                    logger.info("CALIBRATION kept: {}", self._calibration_text())
                    self.speak("Saved. The screen will look like this every time I start." if saved.get("ok")
                               else "There was nothing new to save.")
                    return True
                if do == "cancel":
                    manager.reject()
                    logger.info("CALIBRATION cancelled; restored")
                    self.speak("Okay, I put the screen back the way it was.")
                    return True
                if do == "help":
                    self.speak("Say smaller or bigger, move left, right, up or down, or tell me which side is "
                               "cut off. Lower resolution changes the mode. Keep it saves; cancel puts it back.")
                    continue
                if do == "numbers":
                    self.speak(self._calibration_text().replace("   ", ". ").replace("  ", ", ") + " pixels.")
                    continue
                if do == "list_modes":
                    modes, _rates = manager.modes_and_rates()
                    listed = ", ".join(f"{w} by {h}" for w, h in sorted(set(modes), key=lambda m: -m[0] * m[1])[:8])
                    self.speak(f"This screen offers {listed}.")
                    continue
                if do in ("resolution", "mode", "rate"):
                    state = manager.current_state()
                    modes, rates = manager.modes_and_rates()
                    if do == "resolution":
                        target = calibration.next_mode(modes, (state.width, state.height), action["direction"])
                        if target is None:
                            self.speak("That's already the " + ("lowest" if action["direction"] < 0 else "highest")
                                       + " resolution this screen offers.")
                            continue
                    elif do == "mode":
                        target = (action["width"], action["height"])
                    else:
                        target = (state.width, state.height)
                    want = action.get("rate") or manager.current_rate
                    rate = calibration.pick_rate(rates.get(tuple(target), ()), float(want or 0))
                    if do == "rate" and rate and abs(rate - action["rate"]) > 0.6:
                        self.speak(f"This mode doesn't offer {action['rate']} hertz.")
                        continue
                    changed = manager.test_resolution(target[0], target[1], rate)
                    if not changed.get("ok"):
                        self.speak(f"This screen doesn't offer {target[0]} by {target[1]}." if
                                   changed.get("reason") == "unsupported-mode" else "I couldn't change the resolution.")
                        continue
                    history.append(("mode", state))
                    self._calibration_line = self._calibration_text()
                    hz = f" at {rate:g} hertz" if rate else ""
                    self.speak(f"Now {target[0]} by {target[1]}{hz}. If the screen goes dark, just wait; "
                               "it comes back by itself.")
                    continue
                state = manager.current_state()
                current = {"left": state.crop_left, "right": state.crop_right, "top": state.crop_top,
                           "bottom": state.crop_bottom}
                if do == "undo":
                    if not history:
                        self.speak("There's nothing to undo.")
                        continue
                    kind, previous = history.pop()
                    if kind == "mode":
                        manager.test_resolution(previous.width, previous.height, previous.rate)
                    manager.test_fit(previous.crop_left, previous.crop_right, previous.crop_top, previous.crop_bottom)
                    self._calibration_line = self._calibration_text()
                    self.speak("Undone.")
                    continue
                if do == "reset":
                    new, echo = {edge: 0 for edge in calibration.EDGES}, "Full size."
                else:
                    if do == "again":
                        if last is None:
                            self.speak("More of what? Say smaller, bigger, or move left.")
                            continue
                        action = dict(last, size=action["size"])
                    new, echo = calibration.nudge(current, action, state.width, state.height)
                    last = action
                if new == current:
                    self.speak(echo if echo.startswith("It's") else "That's as far as it goes.")
                    continue
                applied = manager.test_fit(**new)
                if not applied.get("ok"):
                    self.speak("That would leave too little screen. Try bigger.")
                    continue
                history.append(("fit", state))
                self._calibration_line = self._calibration_text()
                logger.info("CALIBRATION {} -> {}", do, self._calibration_line)
                self.speak(echo)
        finally:
            self._calibrating = False
            if manager.pending and self.stop_event.is_set():
                manager.reject()
            self.state = State.DONE
        return True

    def _handle_brightness(self, command):
        """"Turn down the screen brightness", "dim the screen", "brightness 70 percent" (2026-12-22, systems/brightness.py)."""
        from systems import brightness
        asked = brightness.parse(command)
        if asked is None or (asked.get("vague") and self._project_mode()):
            return False  # "it's too dark" in project mode may be about the project's own colors
        screen = brightness.Brightness(config.SCREEN_BRIGHTNESS_PATH)
        now = screen.saved()
        if asked["kind"] == "query":
            return self._say_local(command, brightness.spoken(now))
        target = asked["level"] if asked["kind"] == "set" else now + asked["delta"]
        done = screen.apply(target)
        logger.info("BRIGHTNESS {:.2f} -> {}", now, done)
        if done is None:
            return self._say_local(command, "I can't change the screen brightness here.")
        if asked["kind"] == "change" and done == round(now, 2):
            return self._say_local(command, "That's as dim as I go." if asked["delta"] < 0 else "That's as bright as it goes.")
        return self._say_local(command, brightness.spoken(done))

    def _handle_display_command(self, command):
        normalized = self._normalize_command_text(command)
        manager = self.display_manager
        if manager is None:
            return False
        if calibration.should_start(normalized):
            return self._calibration_session(command)

        # During a pending preview, conversational yes/no is intentionally local
        # and only means display approval/rejection. Outside a pending preview it
        # falls through normally, so random "yes" never becomes a system action.
        approve_phrases = {
            "approve display changes", "approve screen changes", "keep display changes",
            "keep screen changes", "save display changes", "save screen changes",
            "yes", "yes approve", "approved", "keep it", "save it", "looks good",
        }
        reject_phrases = {
            "reject display changes", "reject screen changes", "revert display changes",
            "revert screen changes", "undo display changes", "undo screen changes",
            "no", "no revert", "reject", "revert it", "go back", "change it back",
        }
        if manager.pending and normalized in approve_phrases:
            result = manager.approve()
            state = result.get("state") or {}
            response = (
                f"Saved the display settings at {state.get('width')} by {state.get('height')}."
                if result.get("ok") else "There isn't a display test waiting for approval."
            )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True
        if manager.pending and normalized in reject_phrases:
            result = manager.reject()
            response = "Reverted to the previous display settings." if result.get("ok") else "There isn't a display test to revert."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "display status", "screen status", "screen settings", "display settings",
            "what resolution am i using", "current resolution", "current screen resolution",
        }:
            status = manager.status()
            state = status.get("current") or {}
            crop = (
                f"left {state.get('crop_left', 0)}, right {state.get('crop_right', 0)}, "
                f"top {state.get('crop_top', 0)}, bottom {state.get('crop_bottom', 0)} pixels"
            )
            response = f"The display is {state.get('width')} by {state.get('height')}, with crop {crop}."
            if status.get("pending"):
                response += " Those changes are only a test and are waiting for approval."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "list screen resolutions", "list display resolutions", "available resolutions",
            "what screen resolutions are available", "what resolutions are available",
        }:
            modes = manager.refresh_modes()
            if not modes:
                response = "I can't read the available X11 display modes right now."
            else:
                # Avoid reading a giant mode table aloud.
                shown = modes[:10]
                response = "Available resolutions include " + ", ".join(f"{w} by {h}" for w, h in shown) + "."
                if len(modes) > len(shown):
                    response += f" There are {len(modes)} total modes."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # "Set" is deliberately still a preview. Nothing is persisted until the
        # separate approval turn succeeds.
        resolution = re.match(
            r"^(?:(?:test|try|set|change)(?:\s+the)?\s+)?(?:screen|display)?\s*"
            r"(?:resolution|size)(?:\s+to)?\s+(\d{3,4})\s*(?:x|by)\s*(\d{3,4})$",
            normalized,
        )
        if resolution:
            width, height = int(resolution.group(1)), int(resolution.group(2))
            result = manager.test_resolution(width, height)
            if result.get("ok"):
                timeout = int(round(float(result.get("timeout") or config.DISPLAY_PREVIEW_TIMEOUT_SECONDS)))
                response = (
                    f"Testing {width} by {height}. Is this approved? Say yes to save it or no to revert. "
                    f"If I don't hear you within {timeout} seconds, I'll revert automatically."
                )
            elif result.get("reason") == "unsupported-mode":
                response = f"That monitor does not advertise {width} by {height}. Say list screen resolutions for the available modes."
            elif result.get("reason") == "xrandr-unavailable":
                response = "I can't change the X11 resolution right now."
            else:
                response = "I couldn't test that display resolution."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"reset screen crop", "reset display crop", "zero screen crop", "zero display crop"}:
            result = manager.test_crop("all", 0)
            timeout = int(round(float(result.get("timeout") or config.DISPLAY_PREVIEW_TIMEOUT_SECONDS)))
            response = (
                f"Testing zero crop. Is this approved? Say yes to save it or no to revert. "
                f"I'll revert automatically in {timeout} seconds if you don't answer."
            )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        relative = re.match(
            r"^(increase|decrease)\s+(?:(left|right|top|bottom|horizontal|vertical)\s+)?"
            r"(?:screen\s+|display\s+)?crop(?:\s+by)?\s+(\d+)\s*(?:pixels?|px)?$",
            normalized,
        )
        if relative:
            direction, target, amount = relative.group(1), relative.group(2) or "all", int(relative.group(3))
            delta = amount if direction == "increase" else -amount
            result = manager.test_crop(target, delta, relative=True)
            if result.get("ok"):
                state = result.get("state") or {}
                timeout = int(round(float(result.get("timeout") or config.DISPLAY_PREVIEW_TIMEOUT_SECONDS)))
                response = (
                    f"Testing crop left {state.get('crop_left')}, right {state.get('crop_right')}, "
                    f"top {state.get('crop_top')}, bottom {state.get('crop_bottom')} pixels. "
                    f"Is this approved? Say yes to save it or no to revert. I'll revert in {timeout} seconds if you don't answer."
                )
            else:
                response = "That crop would leave too little visible screen area."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        crop = re.match(
            r"^(?:(?:test|try|set|change)(?:\s+the)?\s+)?(?:(left|right|top|bottom|horizontal|vertical)\s+)?"
            r"(?:screen\s+|display\s+)?crop(?:\s+to)?\s+(\d+)\s*(?:pixels?|px)?$",
            normalized,
        )
        if crop:
            target, amount = crop.group(1) or "all", int(crop.group(2))
            result = manager.test_crop(target, amount)
            if result.get("ok"):
                state = result.get("state") or {}
                timeout = int(round(float(result.get("timeout") or config.DISPLAY_PREVIEW_TIMEOUT_SECONDS)))
                response = (
                    f"Testing crop left {state.get('crop_left')}, right {state.get('crop_right')}, "
                    f"top {state.get('crop_top')}, bottom {state.get('crop_bottom')} pixels. "
                    f"Is this approved? Say yes to save it or no to revert. I'll revert in {timeout} seconds if you don't answer."
                )
            else:
                response = "That crop would leave too little visible screen area."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # Approval/rejection phrases that name the display still get a useful answer when no preview is
        # active. A bare "yes"/"no" doesn't: it answers whatever Main just asked (live 2026-10-20, "Did you
        # mean ~/BMO-code/trash-test.txt?" -> "yes" -> "There isn't a display test waiting for approval.").
        if normalized in approve_phrases | reject_phrases and re.search(r"\b(?:display|screen)\b", normalized):
            response = "There isn't a display test waiting for approval."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        return False

    def _handle_interface_command(self, command):
        normalized = self._normalize_command_text(command)

        response = self._handle_captions_command(normalized)
        if response:
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "text mode", "text only mode", "switch to text mode", "switch to text only mode",
            "show text mode", "show text only",
            # "Switch to text" asked the app switcher for an app called "text" (hunt 2026-12-22)
            "switch to text", "switch to the text", "show the text", "text only",
        }:
            self.set_display_mode("text")
            response = "Text mode enabled."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "face mode", "switch to face mode", "show face", "show the face",
            "switch back to face", "switch back to face mode", "switch to face", "switch to your face", "hide the text",
        }:
            self.set_display_mode("face")
            response = "Face mode enabled."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"toggle display mode", "toggle screen mode", "toggle face mode"}:
            mode = self.toggle_display_mode()
            response = f"{mode.capitalize()} mode enabled."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "turn off tts", "tts off", "disable tts", "disable speech",
            "turn off speech", "mute voice", "mute yourself",
        }:
            self.state = State.RESPONDING
            if self.interface_settings.display_mode == "face":
                response = "TTS can only be turned off in text mode. Switch to text mode first."
                self.speak(response)
            else:
                response = "TTS disabled."
                # Speak the acknowledgement while TTS is still enabled, then
                # enter silent Text mode. If TTS was already off, speak() is a no-op.
                self.speak(response)
                self.set_tts_enabled(False)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "turn on tts", "tts on", "enable tts", "enable speech",
            "turn on speech", "enable voice", "unmute voice", "unmute yourself",
        }:
            self.set_tts_enabled(True)
            response = "TTS enabled."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "interface status", "screen mode status", "display mode status",
            "tts status", "speech status",
        }:
            info = self.interface_settings.status()
            response = (
                f"Display mode is {info['display_mode']}. "
                f"TTS is {'on' if info['tts_enabled'] else 'off'}. "
                f"Captions are {'on' if info.get('captions') else 'off'}."
            )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        return False

    def _starts_a_window(self, relative):
        """A Python file that runs itself and opens a desktop window (Tkinter, Qt, pygame): the app to package."""
        try:
            text = self.project_manager._safe_workspace_path(relative).read_text(encoding="utf-8", errors="replace")
        except Exception:
            noted("chat._starts_a_window")
            return False
        if "tests" in Path(relative).parts or Path(relative).name.startswith("test_"):
            return False
        return (bool(re.search(r"\bif __name__ == ['\"]__main__['\"]", text))
                and bool(re.search(r"\b(?:mainloop\(|QApplication\(|pygame\.display\.set_mode\b|exec\(\))", text)))

    def _attach_screenshot_for_vision(self, user_input):
        """A vision brain asked about the screen gets a screenshot taken by BMO.

        Live 2026-10-19: Deep Vision (no tools: Ollama refuses tools for it) answered "I can't take
        screenshots" three times. BMO takes it through the Supervisor (a free, logged action).
        """
        if (not self.active_profile.get("vision") or self._selected_image_paths
                or not self._SCREEN_REQUEST.search(str(user_input or "")) or not self.supervisor):
            return None
        try:
            result = self.supervisor.computer_action(
                "screenshot", {}, requester_role=str(self.active_profile.get("route_label") or self.active_profile_name),
                task_id=str(self._active_task_id or ""), timeout=30.0)
        except SupervisorError as exc:
            logger.warning("VISION screenshot failed: {}", exc)
            return None
        path = str(result.get("path") or "") if isinstance(result, dict) and result.get("ok") else ""
        if not path:
            logger.warning("VISION screenshot not taken: {}", (result or {}).get("error") if isinstance(result, dict) else result)
            return None
        self._prune_screenshots(Path(path).parent)
        if self._scan_kind(user_input) == "quick":
            path = self._scan_copy(path, int(config.VISION_QUICK_SCAN_MAX_WIDTH), "quick")
            self._offer_detailed_scan = True
        else:
            path = self._scan_copy(path, int(config.VISION_DETAILED_SCAN_MAX_WIDTH), "detailed")
        self._selected_image_paths.append(path)
        if config.ENABLE_TASK_LEDGER and self._active_task_id:
            try:
                self.task_ledger.add_asset(path, kind="image")
            except Exception:
                logger.exception("Could not record the screenshot on the task")
        logger.info("VISION took a screenshot for {}: {}", self.active_profile_name, path)
        return path

    @staticmethod
    def _prune_screenshots(folder, keep=20):
        """Screens are private: only the newest few of BMO's own screenshots are kept (review 2026-10-19)."""
        try:
            shots = sorted(Path(folder).glob("bemo-screen-*.png"), key=lambda f: f.stat().st_mtime, reverse=True)
            for old in shots[keep:]:
                old.unlink()
        except OSError:
            logger.warning("Could not tidy old screenshots in {}", folder)

    def typing_suggestion(self, text, history):
        """A completion for the typing box (systems/autocomplete.py): from the window's thread, files only read."""
        from systems import autocomplete
        if getattr(self, "_command_phrases", None) is None:
            self._command_phrases = autocomplete.command_phrases()
        pm = self.project_manager
        names = {"projects": [str(p.get("name") or p["slug"]) for p in pm.list_projects()], "facts": [], "files": []}
        slug = pm.active_slug
        if slug:
            names["facts"] = sorted({str(f.get("key", "")) for f in pm.project_facts(slug, include_superseded=True)})
            names["files"] = sorted(p.name for p in pm._workspace(slug).glob("*") if p.is_file())
        return autocomplete.suggest(text, commands=self._command_phrases, history=history, names=names)

    def _show_projects(self, mode="talk", touch=True):
        """The projects screen, with the open project picked (none picked when none is open). Its items. `touch`: it
        was asked for, so the face's idle clock starts again."""
        from systems import library
        pm = self.project_manager
        items = library.project_items(pm.list_projects())
        view = self.library_view
        if view.active and view.kind == "projects":
            # While it's up the rows stay put, so a click or "number 2" means what's on the screen; a new project goes on
            # top. They're put newest first again the next time it opens.
            was = {item.key: n for n, item in enumerate(view.items)}
            items.sort(key=lambda item: was.get(item.key, -1))
        slug = pm.active_slug
        page = None
        if slug:
            try:
                page = self._project_page(slug)
            except Exception:
                logger.exception("Could not put the project's side of the screen together")  # the sidebar still shows
        # Project mode stays until it's closed (2026-12-09: it closed itself 5 minutes after opening, mid-chat). Left idle,
        # the screensaver comes on over it, and it's still there after.
        # All of them on one list the sidebar scrolls (2026-12-12): the open one is scrolled into sight as it draws.
        view.open("projects", items, grid=False, per_page=max(1, len(items)),
                  extra={"slug": slug, "mode": mode, "page": page}, idle_close=float("inf"))
        if touch:
            try:
                self._brain_choice_cache = self._brain_choices()  # a brain installed since shows up in the menu
            except Exception:
                logger.exception("Could not list the brains for the brain menu")  # the screen still opens
            self.note_user_activity()
        return items

    def _project_screen_follows(self):
        """Another project, or none, opened, or one renamed, put on hold or deleted: the screen, if it's up, shows so."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "projects":
            return
        same = view.extra.get("slug") == self.project_manager.active_slug
        self._show_projects(view.extra.get("mode", "talk") if same else "talk", touch=False)

    def typing_locked(self):
        """Keep the typing box closed during compaction or an update."""
        return self._update_input_locked() or bool(self._compacting_required)

    def _close_screen(self, view):
        """Closes the screen that's up. Leaving project mode tidies up a big project chat first and closes the project
        (2026-12-10, the owner's call: the workbench can't close without its tidy-up; the face is chat mode)."""
        projects = view.active and view.kind == "projects"
        if projects:
            if self.active_profile_name != config.MAIN_MODEL_PROFILE:
                # The face is Main's (live 2026-12-10: a brain picked in the project stayed on, slow, in chat mode).
                # Main first, quietly: its saved reading of the chat comes back, so it tidies up quickly too.
                ok, reason = self._switch_profile(config.MAIN_MODEL_PROFILE, ask=False, quiet=True, chosen=True, warm=False)
                if not ok:
                    self.state = State.RESPONDING
                    self.speak(reason)
                    self.state = State.READY
                    return False
            self._compact_before_closing()
        view.close()
        if projects and self.project_manager.active_slug:
            self.project_manager.close_project()
            self._follow_project()
        return True

    def escape_screen(self):
        """Esc with a screen up (help, weather, the sky, movies, music, games), from the window's thread: that screen
        closes, as "close" does, and BMO stays (hunt 2026-12-16: Esc closed BMO). The projects screen is
        leave_project_mode's."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind == "projects":
            return False
        if view.kind == "help" and view.extra.get("page") != "home":
            from systems import help_center
            return self.help_pick(help_center.HOME)  # a subject: back to the subjects first (2026-12-17)
        kind = view.kind
        view.close()
        self.note_user_activity()
        logger.info("SCREEN {} closed with Esc", kind)
        return True

    def show_notes(self):
        """A click on the compact wall, from the window's thread: the project's running notes in place of the chat."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "projects":
            return False
        view.update_extra(view.generation, mode="notes")
        self.note_user_activity()
        return True

    def _handle_show_notes(self, command):
        """"Show the notes" in project mode: the running notes auto-compact keeps (2026-12-09)."""
        said = self._normalize_command_text(command).strip(" .?!")
        if not self._SHOW_NOTES.match(said) or not self._project_mode():
            return False
        if not self._running_notes():
            return self._say_local(command, "There are no notes yet. They start when the chat first gets compacted.")
        self.show_notes()
        return self._say_local(command, "Here are the project's running notes. Say go back for the chat.")

    def _screen_back(self, view, said):
        """"Go back" with the plan up on the projects screen: the conversation again."""
        if view is None or not view.active or view.kind != "projects" or view.extra.get("mode") not in ("plan", "notes"):
            return False
        if not self._PAGE_BACK.match(self._normalize_command_text(said).strip(" .?!")):
            return False
        view.update_extra(view.generation, mode="talk")
        self.note_user_activity()
        return True
