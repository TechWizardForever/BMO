"""Apps and the desktop: opening, switching and using apps, GUI tasks: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import re
import time
from loguru import logger
from systems import desktop_settings
from systems.apps import AppMatch
from systems.apps import host_app_catalog
from systems.apps import host_window_probe
from systems.apps import launch_argv
from systems.apps import open_windows
from systems.apps import process_ancestors
from systems.apps import sounds_like_app
from systems.apps import spoken_app_name
from systems.apps import wait_for_window
from systems.apps import wait_for_windows_gone
from systems.apps import window_matches
from systems.gui_control import ROLE_HINTS
from systems.gui_control import display_name
from systems.gui_control import find_controls
from systems.gui_control import numbered_view
from systems.gui_control import open_dialog_text
from systems.gui_control import parse_gui_command
from systems.gui_control import resolve_window
from systems.gui_control import say_name
from systems.gui_control import say_text
from systems.gui_control import spoken_control_names
from systems.gui_control import view_changes
from systems.quiet_failures import noted
from systems.spoken_match import closest as closest_spoken
from systems.supervisor import SupervisorError
from systems.chat import State, _CLIPBOARD_CONTROL


class AppsPart:
    def _match_supervisor_app(self, phrase):
        normalized = self._normalize_command_text(phrase)
        # Whisper's full stop too: "Close the emulator." closed another window, and "Open the game library." asked
        # "Did you mean Library?" (2026-12-24)
        normalized = re.sub(r"^(?:the|my)\s+", "", normalized).strip(" .")
        for key, spec in config.SUPERVISOR_APPS.items():
            aliases = {key, *spec.get("aliases", ())}
            for alias in aliases:
                if normalized == self._normalize_command_text(str(alias)):
                    return key
        return None

    def _open_home_folder(self, command, which):
        from pathlib import Path
        which = which.rstrip("s") if which not in ("home",) else which
        path = Path.home() if which == "home" else Path.home() / self._FOLDER_NAMES.get(which, which.title())
        spoken = "home" if which == "home" else path.name
        if not path.is_dir():
            return self._say_local(command, f"There's no {spoken} folder here.")
        result = self._app_action("open", {"path": str(path)})
        logger.info("FOLDER open {}: {}", spoken, "ok" if result.get("ok") else result.get("error"))
        return self._say_local(command, f"Opening your {spoken} folder." if result.get("ok")
                               else f"I couldn't open your {spoken} folder.")

    def _handle_app_launch(self, command, normalized):
        """Open an installed app by name, without any model, and verify it.

        Lookup comes from the host's app catalog (XDG desktop entries on
        Linux); the launch goes through the Supervisor (audited, safety
        checked); success is only claimed after a matching window appears.
        """
        if not getattr(config, "ENABLE_APP_LAUNCHER", True):
            return False
        shown = self._SHOW_FOLDER.match(normalized.strip(" .!?"))
        if shown:  # "show my downloads" (the owner's own request, 2026-12: it went to Main)
            return self._open_home_folder(command, shown.group(1))
        found = self._APP_OPEN.match(normalized)
        if not found:
            return False
        verb, query = found.group(1), found.group(2).strip().rstrip(".!?,").strip()
        folder = self._HOME_FOLDER.fullmatch(query.lower())
        if folder:
            return self._open_home_folder(command, folder.group(1) or folder.group(2))
        if self._NOT_AN_APP.search(query) or len(query.split()) > 5:
            return False  # files, folders, websites: the model + computer_control path
        catalog, probe = self._app_tools()
        if catalog is None:
            return False
        # What people call them (2026-12-15: "files" asked between Catfish and another, "email" found nothing).
        query = getattr(self, "_APP_ALIASES", {}).get(re.sub(r"^(?:the|my|an?)\s+", "", query.lower()), query)
        match = catalog.find(query)
        if match.entry is None or (verb == "start" and match.score < 90):
            if verb == "start":
                return False  # "start a timer" is not an app request
            guess = sounds_like_app(query, catalog.entries(), float(config.APP_SOUNDS_LIKE_MIN))
            if guess is None:
                return self._say_local(command, f"I couldn't find an app called {query} on this computer.")
            # Whisper mishears brand names ("Thunar" -> "sooner"): ask, never guess.
            guessed = spoken_app_name(guess)
            if not self._confirm_by_voice(f"Did you mean {guessed}? Say Hey BMO, yes, or just say no.",
                                          tag="APP_SOUNDS_LIKE", target=guess.desktop_id):
                return self._say_local(command, "Okay. Try the app's name again, or say what it does, "
                                                "like the file manager.")
            match = AppMatch(guess, 100.0)
        name = spoken_app_name(match.entry)
        if match.ambiguous:
            options = [name] + [spoken_app_name(e) for e in match.alternatives]
            return self._say_local(command, f"I found {', '.join(options[:-1])} and {options[-1]}. Which one?")
        if match.entry.needs_admin:
            return self._say_local(command, f"{name} needs administrator rights, so I won't open it by voice.")
        if not self.supervisor:
            return self._say_local(command, "I can't open apps right now because my Supervisor isn't running.")

        before = probe.windows() if probe else {}
        existing = [w for w in before.values() if window_matches(match.entry, w)]
        if existing:
            target = existing[0].window_id
            self._app_action("window_focus", {"window_id": target})
            time.sleep(0.3)
            self._remember_gui_app(existing[0].pid)
            if probe.active_window_id() == target:
                return self._say_local(command, f"{name} is already open, so I brought it to the front.")
            return self._say_local(command, f"{name} is already open.")

        self.state = State.RESPONDING
        self.speak(f"Opening {name}.")
        started = time.monotonic()
        result = self._app_action("launch", {"argv": launch_argv(match.entry)})
        if result.get("confirmation_required"):
            response = (f"I need your OK first: {result.get('summary', 'launch ' + name)}. "
                        "Say Hey BMO, confirm computer action, or Hey BMO, cancel computer action.")
        elif not result.get("ok"):
            response = f"I couldn't start {name}: {result.get('error') or 'the launch failed'}."
        elif probe is None:
            response = (f"I started {name}. On this desktop I can't see app windows, so I can't confirm it "
                        "opened, or switch to it or close it later.")
        else:
            window = wait_for_window(probe, match.entry, before, timeout=float(config.APP_LAUNCH_VERIFY_SECONDS))
            logger.info("APP launch {} verified={} after {:.1f}s", match.entry.desktop_id, bool(window), time.monotonic() - started)
            if window:
                self._remember_gui_app(window.pid)
            response = (f"{name} is open." if window else
                        f"I started {name}, but I didn't see its window within {int(config.APP_LAUNCH_VERIFY_SECONDS)} seconds.")
        return self._say_local(command, response)

    # BMO's own two apps by voice (systems/own_apps.py; the owner, 2026-12-23: "it would be nice if someone can do it
    # within BMO"): the frame editor, and the desktop pet out or away. Whisper's ways of hearing them count too
    # ("frame edit her", "framed editor", "desk top pet", "desktop pat", "desktop pad": the owner's, 2026-12-23).
    # Closing the editor is left to its window, which
    # asks first when a drawing isn't saved.
    _BE_POLITE = r"(?:(?:can you|could you|would you|please|can i|i want to|i d like to|i wanna|let me|let s) )*"
    _EDITOR_NAME = (r"(?:(?:bmo s|bemo s|bmo|bemo|your|the|my|his) )*"
                    r"(?:frame|frames|framed|flame|fame|face|faith|phase|pixel|pixels|pixel art|character|characters|"
                    r"sprite|sprites|animation|face animation|facial animation|facial animation pixel art) ?"
                    r"(?:editor|editors|edit her|editer|edditor|studio|maker|creator)")
    _EDITOR_OPEN = re.compile(
        rf"^{_BE_POLITE}(?:(?:open|start|launch|run|load|use|show|bring up|pull up|fire up|boot up|go to|take me to|"
        rf"get|give me)(?: up)?(?: me)? )?{_EDITOR_NAME}(?: please| now| for me)?$"
        rf"|^{_BE_POLITE}(?:edit|change|redraw|draw|design|make|create|customize|customise) "
        rf"(?:(?:your|bmo s|bemo s|his|a new|my own|new) (?:own )?(?:face|character|characters|bmo|bemo)"
        rf"|(?:a|me a|my) (?:own )?(?:character|characters|bmo|bemo))"  # not "make a face": that's pulling one
        rf"(?: for (?:you|bmo|bemo))?(?: please)?$")
    _PET_NAME = (r"(?:(?:the|your|my|a|his|little|tiny|mini) )*"
                 r"(?:(?:desktop|desk top|desk|desktop s) (?:pet|pets|pat|pats|pad|pads|bet|pit)|desktop(?:pet|pets)|"
                 r"pet|pets|"
                 r"pet (?:bmo|bemo)|(?:little|tiny|mini) (?:bmo|bemo|you)|desktop (?:bmo|bemo))")
    # Whisper's stray word after the verb too ("hide at the desktop pet", the owner's, 2026-12-24)
    _PET_SHOW = re.compile(
        rf"^{_BE_POLITE}(?:show|open|start|launch|run|bring out|let out|bring up|bring back|put out|turn on|switch on|"
        rf"summon|call|get|give me|wake up)(?: me)?(?: at| uh| um)? {_PET_NAME}(?: out| back| on| please| now| for me)*$"
        r"|^(?:the |your |my )?(?:desktop|desk top) (?:pet|pets|pat|pad|bet)(?: please)?$"
        r"|^(?:(?:turn|switch|put) on )?(?:the |your )?(?:desktop )?pet mode(?: on| please)?$")
    _PET_HIDE = re.compile(
        rf"^{_BE_POLITE}(?:hide|close|stop|put away|dismiss|get rid of|turn off|switch off|take away|remove|send away|"
        rf"quit|exit|shut off|put|send)(?: away| back)?(?: at| uh| um)? {_PET_NAME}(?: away| back| off| please| now)*$"
        r"|^(?:(?:turn|switch) off )?(?:the |your )?(?:desktop )?pet mode(?: off)$"
        r"|^(?:turn|switch) off (?:the |your )?(?:desktop )?pet mode$"
        rf"|^no more {_PET_NAME}$")

    def _handle_own_app(self, command, normalized):
        said = normalized.strip(" .!?")
        if self._EDITOR_OPEN.match(said):
            return self._open_own_app(command, "editor")
        if self._PET_SHOW.match(said):
            return self._open_own_app(command, "pet")
        if not self._PET_HIDE.match(said):
            return False
        from systems import own_apps
        try:
            was_out = bool(own_apps.running(own_apps.PET, data_root=config.DATA_ROOT))
            watcher = getattr(self, "_face_watcher", None)
            if watcher is not None:
                watcher.stand_down()  # his face out of sight or not, the pet stays away until it's back (2026-12-23)
            closed = own_apps.stop(own_apps.PET, data_root=config.DATA_ROOT)
        except Exception:
            logger.exception("Could not put the desktop pet away")
            return self._say_local(command, "I couldn't put the desktop pet away.")
        logger.info("OWN APP desktop pet away ({} closed)", closed)
        return self._say_local(command, "I put the desktop pet away." if was_out or closed
                               else "The desktop pet isn't out.")

    def _open_own_app(self, command, which):
        from systems import own_apps
        app = own_apps.EDITOR if which == "editor" else own_apps.PET
        name = "the frame editor" if which == "editor" else "the desktop pet"
        said_name = name[0].upper() + name[1:]
        if which == "pet" and self._pet_stays_away():   # never over his own programs, even when asked (2026-12-24)
            return self._say_local(command, self.PET_NOT_OVER_PROGRAMS)
        try:
            if own_apps.running(app, data_root=config.DATA_ROOT):
                if which == "pet":
                    return self._say_local(command, "The desktop pet is already out.")
                from systems.adapters import pet_window
                return self._say_local(command, f"{said_name} is already open, so I brought it to the front."
                                       if pet_window.bring_up(app.title) else f"{said_name} is already open.")
            self.state = State.THINKING
            process = own_apps.start(app, log_dir=config.SUPERVISOR_LOG_DIR)
        except Exception:
            logger.exception("Could not start {}", app.key)
            return self._say_local(command, f"I couldn't open {name}.")
        seen = self._own_app_window(app, process) if which == "editor" else None
        if process.poll() not in (None, 0):
            logger.warning("OWN APP {} closed at once (exit {}); its log is app-{}.log", app.key, process.poll(), app.key)
            return self._say_local(command, f"I couldn't open {name}.")
        logger.info("OWN APP {} started (pid {}), window seen: {}", app.key, process.pid, seen)
        if which == "pet":
            return self._say_local(command, "The desktop pet is out.")
        if seen is False:
            return self._say_local(command, f"I started {name}, but I didn't see its window within "
                                            f"{int(config.APP_LAUNCH_VERIFY_SECONDS)} seconds.")
        return self._say_local(command, f"{said_name} is open.")

    def face_minimized(self, minimized):
        """His face's window minimized, or back (app.py, from the window's own thread)."""
        self._face_seen(minimized=bool(minimized))

    def face_focus(self, focused):
        """His face's window the one in use, or left for another (app.py): the desktop pet comes out while his face is
        out of sight, minimized or behind another window on its screen, and goes when it's back (the owner,
        2026-12-23). Never waited for: the face watcher and the pet keeper have their own threads. Sleeping, shutting
        down and waking put the pet away in the Supervisor."""
        self._face_seen(focused=bool(focused))

    def _face_seen(self, **state):
        if not getattr(config, "PET_WHEN_FACE_MINIMIZED", True):
            return
        from systems import own_apps
        watcher = getattr(self, "_face_watcher", None)
        if watcher is None:
            keeper = own_apps.PetKeeper(config.DATA_ROOT, log_dir=config.SUPERVISOR_LOG_DIR)
            watcher = self._face_watcher = own_apps.FaceWatcher(keeper, log=logger.info, busy=self._pet_stays_away)
        watcher.seen(**state)

    PET_NOT_OVER_PROGRAMS = "The desktop pet stays away while a game, a movie or one of my programs is on."

    def _pet_stays_away(self, clock=time.monotonic):
        """One of his programs on, a game, the game library, a movie, the frame editor or the drawing chat: the
        desktop pet never goes over it (the owner, 2026-12-24). The Supervisor is asked each time: an answer kept for
        2 s let the pet out over a library just opened. The movie player and his own apps' windows are looked at once
        every 2 s at most."""
        try:
            self._managed_display_cache_until = 0.0
            if self.managed_display_active():
                return True
            now = clock()
            if now >= getattr(self, "_pet_player_until", 0.0):
                self._pet_player = bool(self._player().bmo_player_open()) or self._own_app_window_up()
                self._pet_player_until = now + 2.0
            return self._pet_player
        except Exception:
            noted("apps._pet_stays_away")
            return False

    @staticmethod
    def _own_app_window_up(desktop=None):
        """The frame editor's or the drawing chat's window open, not minimized."""
        from systems import adapters, own_apps
        apps = [p for app in (own_apps.EDITOR, own_apps.DRAWING_CHAT)
                for p in own_apps.running(app, data_root=config.DATA_ROOT)]
        if not apps:
            return False
        desktop = desktop or adapters.desktop()
        if not desktop.available()[0]:
            return True   # can't be told: as on, so the pet doesn't go over it
        return any(not desktop.hidden(window) for process in apps for window in desktop.window_ids(process.pid))

    @staticmethod
    def _own_app_window(app, process, *, clock=time.monotonic, sleep=time.sleep):
        """Waits for the app's window, then brings it to the front (over BMO's face); True, False when it didn't come in
        time or the app closed, None where windows can't be seen (then a moment to see whether it stays open)."""
        from systems import adapters
        try:
            desktop = adapters.desktop()
            if not desktop.available()[0]:
                raise adapters.Unavailable("no window list")
        except Exception:
            noted("apps._own_app_window")
            sleep(2.0)
            return None
        deadline = clock() + float(config.APP_LAUNCH_VERIFY_SECONDS)
        while clock() < deadline and process.poll() is None:
            for window in desktop.windows().values():
                if window.title == app.title:
                    try:
                        desktop.activate(window.window_id)
                    except adapters.Unavailable:
                        noted("apps._own_app_window.activate")
                    return True
            sleep(0.25)
        return False

    def _handle_gui_command(self, command):
        """GUI commands: 'press 7 in Calculator', 'press 6, then equals', 'switch to the Recording tab'.

        Controls come from the accessibility tree; actions go through the
        Supervisor under the approved tiers (navigate free; ordinary changes:
        one spoken OK per app for a few minutes; critical: OK every time);
        only verified results are reported. Nothing here uses a model.
        """
        if not getattr(config, "ENABLE_GUI_COMMANDS", True) or not self.supervisor:
            return False
        parsed = parse_gui_command(command)
        if not parsed:
            return False
        listing = self._app_action("gui_windows", {})
        if not listing.get("ok"):
            if parsed["app"]:
                return self._say_local(command, "I can't read app controls on this computer yet.")
            return False
        windows = listing.get("windows", [])
        if not parsed["app"]:
            # The app used or opened in the last few minutes, else the window in
            # front, whichever really has that control; otherwise not for us
            # ("turn on computer control" right after Calculator).
            recent = getattr(self, "_gui_last_app", None)
            candidates = [w for w in windows if recent and time.monotonic() < recent["until"]
                          and w["pid"] == recent["pid"]]
            candidates += [w for w in windows if w.get("active") and w.get("title") and w not in candidates]
            for window in candidates[:2]:
                handled = self._run_gui_command(command, parsed, window, explicit=False)
                if handled is not None:
                    return handled
            return False
        window = self._resolve_app_window(windows, parsed["app"])
        if window is None:
            app_words = re.sub(r"\b(?:page|tab|window|app)\b", "", parsed["app"]).strip() or parsed["app"]
            screen_only = self._resolve_app_window(self._screen_only_windows(listing), app_words)
            if screen_only is not None and getattr(config, "ENABLE_GUI_TASKS", False):
                # Open, but not sharing its controls (Firefox): the Main Brain's gui
                # tool can find the button by looking. Live 2026-10-18 this said
                # "Firefox isn't open" while it was.
                logger.info("GUI {!r} has no accessible controls; handing to the Main Brain's gui tool", app_words)
                self._gui_escalation = {"app": app_words}
                return False
            catalog, _probe = self._app_tools()
            match = catalog.find(parsed["app"]) if catalog else None
            if match and match.entry and not match.ambiguous:
                # The owner's own words: the menu calls Volume Control "PulseAudio".
                name = parsed["app"].strip().title()
                return self._say_local(command, f"{name} isn't open. Say Hey BMO, open {name}, first.")
            return False  # not an open window or known app: probably not a GUI request
        return self._run_gui_command(command, parsed, window, explicit=True)

    def _run_gui_command(self, command, parsed, window, *, explicit):
        """Do a parsed GUI command in one window. Returns None (not explicit only)
        when that window has no such control, so the caller can look elsewhere."""
        app_name = window.get("title") or window.get("app")
        snap = self._app_action("gui_snapshot", {"pid": window["pid"]})
        if not snap.get("ok"):
            return self._say_local(command, f"I couldn't read the controls in {app_name}.") if explicit else None
        controls = snap.get("controls", [])

        if parsed["kind"] == "list":
            self._remember_gui_app(window["pid"])
            names = [say_name(display_name(c)) for c in controls
                     if display_name(c) and c.get("actions") and c.get("role") != "frame"]
            names = list(dict.fromkeys(names))
            if not names:
                return self._say_local(command, f"I can't see any controls I can press in {app_name}.")
            more = f", and {len(names) - 12} more" if len(names) > 12 else ""
            return self._say_local(command, f"In {app_name} I can press {', '.join(names[:12])}{more}.")

        if parsed["kind"] == "type":
            return self._gui_type(command, parsed, window, app_name, controls)

        roles = ROLE_HINTS.get(parsed["role"] or "", ())

        def lookup(spoken_control, controls):
            for name in spoken_control_names(spoken_control):
                hits = [c for c in find_controls(controls, name) if not roles or c.get("role") in roles]
                if hits:
                    return hits
            base, _, owner = spoken_control.rpartition(" for ")
            if base and owner:  # "mute audio for firefox" picks one of several
                return [c for c in lookup(base, controls) if owner in (c.get("context") or "").lower()]
            return []

        steps = [parsed["control"]]
        if parsed.get("steps") and not lookup(parsed["control"], controls):
            steps = parsed["steps"]  # "press 6, then equals"
        if not explicit and not lookup(steps[0], controls):
            return None
        self._remember_gui_app(window["pid"])
        done, result = [], {}
        for index, step in enumerate(steps):
            if index:
                snap = self._app_action("gui_snapshot", {"pid": window["pid"]})
                controls = snap.get("controls", []) if snap.get("ok") else []
            found = lookup(step, controls)
            spoken = say_name(step)
            prefix = f"I pressed {self._said_list(done)}, then stopped: " if done else ""
            if not found and not done and len(steps) == 1 and getattr(config, "ENABLE_GUI_TASKS", False):
                # Not on screen (e.g. inside a menu): the Main Brain does it in
                # steps with the gui tool, under one plan approval.
                logger.info("GUI '{}' not visible in {}; handing to the Main Brain's gui tool", step, app_name)
                self._gui_escalation = {"app": parsed["app"] or app_name}
                return False
            if not found:
                return self._say_local(command, f"{prefix}I can't find {spoken} in {app_name}.")
            if len(found) > 1:
                where = [c.get("context") for c in found if c.get("context")]
                hint = f" They're for {', '.join(dict.fromkeys(where))}." if where else ""
                example = f" Say, for example, {spoken} for {where[-1]}." if where else ""
                return self._say_local(command, f"{prefix}There are {len(found)} controls called {spoken} in "
                                                f"{app_name}.{hint} Which one?{example}")
            control = found[0]
            label = say_name(display_name(control))
            if parsed["kind"] in ("on", "off") and ("checked" in control.get("states", [])) == (parsed["kind"] == "on"):
                return self._say_local(command, f"{label} is already {parsed['kind']}.")
            result = self._gui_act(window, app_name, control, label)
            if result.get("declined"):
                return self._say_local(command, f"{prefix}Okay, I won't.")
            if not result.get("ok"):
                return self._say_local(command, f"{prefix}I couldn't press {label}: "
                                                f"{result.get('error') or 'the action failed'}.")
            if not result.get("verified"):
                return self._say_local(command, f"{prefix}I pressed {label}, but nothing visible changed in {app_name}.")
            done.append(label)

        control = result.get("control") or {}
        if len(done) == 1 and control.get("role") == "page tab":
            response = f"Switched to {done[0]}."
        elif len(done) == 1 and (parsed["kind"] in ("on", "off", "toggle")
                                 or control.get("role") in ("toggle button", "check box")):
            now_on = "checked" in set(control.get("states", []))
            response = f"Turned {done[0]} {'on' if now_on else 'off'}."
        else:
            response = f"Pressed {self._said_list(done)}."
        shown = [t for t in result.get("changed_texts", []) if t.strip()]
        if shown:
            response += f" It shows {say_text(shown[0])}."
        return self._say_local(command, response)

    def _remember_gui_app(self, pid):
        """'press equals' right after using or opening an app means that app."""
        self._gui_last_app = {"pid": int(pid), "until": time.monotonic() + float(config.GUI_TASK_OK_SECONDS)}

    def _gui_type(self, command, parsed, window, app_name, controls):
        """'in the text editor, type hello there': one step, no model (live 2026-10-19: through the Main
        Brain it took 30 s to choose a first step). Adds at the end of a document; never replaces it."""
        spoken = parsed["control"]
        found = re.search(rf"(?<!\w){re.escape(spoken)}(?!\w)", command, re.I)  # "hi" isn't the one in "this"
        text = found.group() if found else spoken  # the owner's capitals
        fields = [c for c in controls if "editable" in c.get("states", []) and c.get("role") != "password text"]
        # A document is anything not marked single-line: xed (Mint's text editor) doesn't say "multi line"
        # (live 2026-10-19, where its document was replaced instead of added to).
        documents = [c for c in fields if "single line" not in c.get("states", [])]
        pool = documents or fields
        focused = [c for c in pool if "focused" in c.get("states", [])]
        if not pool:
            return self._say_local(command, f"I can't find a place to type in {app_name}.")
        control = (focused or pool)[0]
        action = "set_text" if "single line" in control.get("states", []) else "append_text"
        if len(text) > int(getattr(self, "MAX_GUI_TEXT", 2000)):
            return self._say_local(command, "That's too much to type in one go.")
        self._remember_gui_app(window["pid"])
        result = self._gui_act(window, app_name, control, "the text", action=action, value=text, ask=True,
                               doing=f"type {text[:40]!r}")
        if result.get("declined"):
            return self._say_local(command, "Okay, I won't.")
        if not result.get("ok"):
            return self._say_local(command, f"I couldn't type that: {result.get('error') or 'the action failed'}.")
        return self._say_local(command, "I typed it." if result.get("verified")
                               else "I typed it, but I couldn't check that it's there.")

    def _gui_act(self, window, app_name, control, label, *, action=None, value=None, ask=True, doing=None):
        """One verified action, with the tier's spoken approval when the Supervisor asks."""
        offered = control.get("actions", [])
        if action is None:
            action = "select" if "select" in offered and control.get("role") in (
                "page tab", "table cell", "list item", "tree item", "icon") else "click"
        if action == "click" and "click" not in offered:
            # LibreOffice's toolbar buttons offer "press", not "click" (bench 2026-10-18).
            action = next((a for a in ("press", "activate", "jump", "toggle") if a in offered),
                          offered[0] if offered else "click")
        payload = {"pid": window["pid"], "path": control["path"], "action": action, "app": app_name,
                   "expect": {k: control.get(k) for k in ("role", "name", "label")}}
        if value is not None:
            payload["value"] = value
        result = self._gui_request("gui_act", payload, window, app_name, doing or f"press {label}", ask=ask)
        # Never log a field's contents (live 2026-10-18 the pasted clipboard was logged).
        logged = control.get("name") or control.get("label") or control.get("role", "control")
        logger.info("GUI {} '{}' in {} ok={} verified={} ({})", action, logged, app_name,
                    result.get("ok"), result.get("verified"), result.get("note") or result.get("error"))
        return result

    def _gui_request(self, computer_action, payload, window, app_name, doing, *, ask=True):
        """Send a GUI action; handle the Supervisor's confirmation by the approved tiers.

        Critical: a spoken OK every time. Ordinary change: covered by a recent
        OK for this app (one-step commands) or by the approved plan (gui tool);
        otherwise ask now, or with ask=False report that a plan is needed.
        """
        result = self._app_action(computer_action, payload)
        if not result.get("confirmation_required"):
            return result
        critical = bool(result.get("critical"))
        task_ok = getattr(self, "_gui_task_ok", None)
        covered = (not critical and task_ok and task_ok["pid"] == window["pid"]
                   and time.monotonic() < task_ok["until"])
        if not covered and not critical and not ask:
            self._cancel_gui_request(result)
            return {"ok": False, "needs_plan": True}
        if not covered:
            question = (f"This will {doing} in {app_name}, and it may not be undoable. "
                        if critical else f"I'll {doing} in {app_name}. ")
            approved = self._confirm_by_voice(question + "Say Hey BMO, yes, or just say no.",
                                              tag="GUI_APPROVAL", target=result.get("summary", ""),
                                              timeout=float(config.GUI_APPROVAL_TIMEOUT_SECONDS))
            if not approved:
                self._cancel_gui_request(result)
                return {"declined": True, "expired": getattr(self, "_last_confirm_outcome", "") == "expired"}
            if not critical:
                self._gui_task_ok = {"pid": window["pid"],
                                     "until": time.monotonic() + float(config.GUI_TASK_OK_SECONDS)}
        try:
            return self.supervisor.confirm_computer_action(result.get("confirmation_id"),
                                                           require_critical=critical, timeout=30.0)
        except SupervisorError as exc:
            return {"ok": False, "error": f"the Supervisor did not respond ({exc})"}

    def _cancel_gui_request(self, result):
        try:
            self.supervisor.cancel_computer_action(result.get("confirmation_id"))
        except SupervisorError:
            pass  # an unconfirmed request expires on its own

    def _gui_tool(self, arguments):
        """Milestone 3: the Main Brain's 'gui' tool (observe / plan / act / close).

        The model reads numbered controls as text and acts by number; BMO
        resolves, confirms by tier and verifies every step. One spoken OK for
        the whole plan covers ordinary changes; critical steps still ask each
        time.
        """
        task = getattr(self, "_gui_task", None)
        if task is None:
            task = self._gui_task = {"steps": 0}
        if not self.supervisor:
            return "GUI control is unavailable: the Supervisor is not connected."
        action = str(arguments.get("action") or "").strip().lower()
        if action not in {"observe", "plan", "act", "close", "click_seen"}:
            return "Unknown gui action. Use observe, plan, act, click_seen or close."
        if task.get("declined") and action != "observe":
            return "DECLINED: the owner said no to this task. Do nothing more; say briefly that you won't."
        listing = self._app_action("gui_windows", {})
        windows = (listing.get("windows", []) if listing.get("ok") else []) + self._screen_only_windows(listing)
        if not windows:
            return f"GUI control is unavailable on this computer: {listing.get('error') or 'no accessibility'}."
        spoken_app = str(arguments.get("app") or "").strip()
        if spoken_app:
            window = self._resolve_app_window(windows, spoken_app)
        else:
            pid = task.get("pid") or (getattr(self, "_gui_last_app", None) or {}).get("pid")
            window = next((w for w in windows if w["pid"] == pid), None)
        if window is None:
            if not spoken_app:
                return "Say which app: pass app, for example app='Thunar'."
            return (f"{spoken_app} has no open window. Do not pretend to use it; tell the owner to say "
                    f"'Hey BMO, open {spoken_app}' first.")
        app_name = window.get("title") or window.get("app")
        if task.get("pid") not in (None, window["pid"]) and action != "observe":
            task["approved"] = False  # a plan covers one app only
        task["pid"] = window["pid"]
        self._remember_gui_app(window["pid"])

        if action == "observe":
            if window.get("screen_only"):
                return (f"{spoken_app or app_name} does not share its controls with BMO (no accessibility). "
                        "Use click_seen {app, target} with a short description of what to click; "
                        "BMO looks at the screen (about 30 seconds each).")
            return self._gui_observe(window, app_name, task)
        if action == "plan":
            summary = re.sub(r"\s+", " ", str(arguments.get("summary") or "")).strip().rstrip(".")
            if not summary:
                return "plan needs summary: the whole task in a few plain words."
            recent_ok = getattr(self, "_gui_task_ok", None)
            if task.get("approved") or (recent_ok and recent_ok["pid"] == window["pid"]
                                         and time.monotonic() < recent_ok["until"] and task.get("done")):
                return "Already approved. Continue with act."
            summary = " ".join(summary.split()[:30])
            said_app = spoken_app or app_name  # "Thunar", not the window title "bemo - Thunar"
            preapproved = getattr(self, "_gui_preapproved", None)
            if preapproved and time.monotonic() < preapproved["until"]:
                self._gui_preapproved = None  # the owner's late "Hey BMO, yes" for this request
                approved = True
                logger.info("GUI plan covered by the owner's late yes")
            else:
                approved = self._confirm_by_voice(
                    f"I'll {summary[0].lower() + summary[1:]} in {said_app}. OK? Say Hey BMO, yes, or just say no.",
                    tag="GUI_PLAN_APPROVAL", target=summary, timeout=float(config.GUI_APPROVAL_TIMEOUT_SECONDS))
            if not approved:
                task["declined"] = True
                if getattr(self, "_last_confirm_outcome", "") == "expired":
                    # Not a refusal (live 2026-10-18 Main then refused the
                    # repeated request). A late "Hey BMO, yes" still works.
                    self._gui_late_yes = {"text": getattr(self, "_active_user_text", ""),
                                          "until": time.monotonic() + float(config.GUI_LATE_YES_SECONDS)}
                    task["final"] = ("I didn't hear a yes, so I didn't change anything. "
                                     "Say Hey BMO, yes, in the next minute and I'll do it.")
                else:
                    task["final"] = "Okay, I won't."
                return "STOPPED: the owner did not approve. Nothing was changed."
            task["approved"] = True
            self._gui_task_ok = {"pid": window["pid"], "until": time.monotonic() + float(config.GUI_TASK_OK_SECONDS)}
            logger.info("GUI plan approved for {}: {}", app_name, summary)
            waiting = task.pop("waiting", None)
            if waiting:
                # Live bench 2026-10-18: Main skipped the step that had been
                # waiting and then said it was done. Do it here instead.
                return "APPROVED by the owner. I did the step that was waiting: " + self._gui_tool(waiting)
            return "APPROVED by the owner. Now do the steps with act, one at a time, checking each result."

        if action == "click_seen":
            target = re.sub(r"\s+", " ", str(arguments.get("target") or "")).strip()[:120]
            if not target:
                return "click_seen needs target: what to click, e.g. 'the Say hello button'."
            task["steps"] += 1
            result = self._gui_click_seen(window, spoken_app or app_name, target, task)
            if isinstance(result, str):
                task["steps"] -= 1
                return result
            doing = f"click {target} (found by looking)"
        elif action == "close":
            task["steps"] += 1
            result = self._gui_request("gui_close", {"pid": window["pid"], "app": app_name}, window, spoken_app or app_name,
                                       "close the window", ask=True)
            doing = f"close {spoken_app or app_name}"
        else:
            ids = task.get("ids") if task.get("ids_pid") == window["pid"] else None
            try:
                control = (ids or {}).get(int(arguments.get("id")))
            except (TypeError, ValueError):
                control = None
            if control is None:
                return "Unknown control id. Call observe first and use an id from the latest list."
            kind = str(arguments.get("kind") or arguments.get("do") or "").strip().lower()
            text = arguments.get("text")
            if text is not None and kind in ("", "type"):
                # Typing into a document adds at the end; replacing it would wipe the owner's text.
                kind = "set_text" if "single line" in control.get("states", []) else "append_text"
            if kind not in ("", "click", "select", "set_text", "append_text"):
                return "act kind must be click, select, set_text or append_text."
            typing = kind in ("set_text", "append_text")
            if typing and "editable" not in control.get("states", []):
                return "That control is not a text field. Pick a field from the list."
            asked = str(getattr(self, "_active_user_text", "") or "")
            if (_CLIPBOARD_CONTROL.search(display_name(control) if "editable" not in control.get("states", []) else "")
                    and not _CLIPBOARD_CONTROL.search(asked)):
                # Live 2026-10-18 Main pressed "Paste the clipboard" in xed while
                # asked to type; the clipboard may hold anything (even passwords).
                return ("REFUSED: the owner did not ask to paste or use the clipboard. To enter text, use "
                        "set_text on the text field.")
            if typing and len(str(text or "")) > int(getattr(self, "MAX_GUI_TEXT", 2000)):
                return "That text is too long to type in one step."
            task["steps"] += 1
            label = say_name(control.get("name") or control.get("label") or "") or (
                "the text field" if "editable" in control.get("states", []) else control.get("role", "control"))
            result = self._gui_act(window, spoken_app or app_name, control, label, action=kind or None,
                                   value=str(text) if typing else None, ask=True,
                                   doing=(f"type {str(text)[:40]!r} into {label}" if typing
                                          else f"press {label}"))
            doing = (f"type {str(text)[:40]!r} into" if typing else "press") + f" {label}"
        if result.get("needs_plan"):
            task["steps"] -= 1
            task["waiting"] = dict(arguments)
            if action == "click_seen":
                return ("NEEDS APPROVAL: clicking what BMO found on screen changes something. Now call the gui "
                        "tool with action \"plan\" and a short summary of the whole task (a tool call, not text); "
                        "BMO will then do this click.")
            return ("NEEDS APPROVAL: this step changes something. Now call the gui tool with action \"plan\" and "
                    "a short summary of the whole task (a tool call, not text); BMO then does this step.")
        if result.get("declined"):
            task["declined"] = True
            done = "; ".join(task.get("done", [])) or "nothing"
            task["final"] = (f"I didn't hear a yes for that step, so I stopped. Done so far: {done}."
                             if result.get("expired") else f"Okay, I stopped there. Done so far: {done}.")
            return "STOPPED: the owner did not approve that step."
        if not result.get("ok"):
            return f"FAILED to {doing}: {result.get('error') or 'the action failed'}. Do not claim it happened."
        level = result.get("level") or ("goal" if result.get("verified") else "sent")
        if level == "goal":
            task.setdefault("done", []).append(doing)
            outcome = f"VERIFIED: {doing} ({result.get('note') or 'confirmed'}). Done so far: {'; '.join(task['done'])}."
        elif level == "changed":
            # Only the screen or the controls changed (2026-10-31): something happened, not proof that it
            # did what was asked. The brain looks again before saying it worked.
            task.setdefault("done", []).append(doing + " (the screen changed; not confirmed)")
            outcome = (f"CHANGED: {doing}, and {result.get('note') or 'the screen changed'}. That shows something "
                       "happened, not that it did what was wanted: look again to check before saying it worked. "
                       f"Done so far: {'; '.join(task['done'])}.")
        else:
            outcome = (f"NOT VERIFIED: I did {doing}, but {result.get('note') or 'nothing visible changed'}. "
                       "Do not say it worked.")
        logger.info("GUI task step {} in {}: {}", task["steps"], app_name, outcome)
        if action == "close" and result.get("verified"):
            return outcome + " The window is gone."
        if window.get("screen_only"):
            return outcome  # no accessible controls to list
        # Say what happened to the window itself: File > Close in xed closed the
        # document but left an empty "Xed" window, and Main said it closed (bench).
        listing = self._app_action("gui_windows", {})
        now = next((w for w in listing.get("windows", []) if w["pid"] == window["pid"] and w.get("title")), None) \
            if listing.get("ok") else window
        if listing.get("ok") and now is None:
            return outcome + " The app's window is gone."
        if now and re.search(r"\b(?:close|quit|exit|discard|don'?t save)\b", doing, re.I):
            outcome += (f" BUT THE APP WINDOW IS STILL OPEN (title {now.get('title')!r}); only part of it closed. "
                        "Do not say it closed. To close the app, call close.")
            window = now
        elif now and now.get("title") != window.get("title"):
            outcome += f" The window is still open; its title is now {now.get('title')!r}."
            window = now
        return outcome + "\n" + self._gui_observe(window, now.get("title") or app_name, task, changes_only=True)

    def _resolve_app_window(self, windows, spoken_app):
        """'text editor' -> the xed window titled 'Unsaved Document 1': by title or
        process first, then through the app menu's names for that program."""
        window = resolve_window(windows, spoken_app)
        if window is not None:
            return window
        catalog, _probe = self._app_tools()
        match = catalog.find(spoken_app) if catalog else None
        if not (match and match.entry) or match.ambiguous:
            return None
        program = (match.entry.program or "").lower()
        wanted = {program, match.entry.desktop_id.lower(), match.entry.desktop_id.rsplit(".", 1)[-1].lower()}
        return next((w for w in windows if w.get("title") and (w.get("app") or "").lower() in wanted), None)

    def _mentions_open_app(self, text, task):
        """Does the request name an app that has an open window? (cached per request)

        Each window is known by its title, its process, and the app menu's
        names for that program ("xed" is "Text Editor").
        """
        if "mentions_open_app" not in task:
            found = False
            listing = self._app_action("gui_windows", {}) if self.supervisor else {}
            words = " " + re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()) + " "
            catalog, _probe = self._app_tools()
            entries = catalog.entries() if catalog else []
            windows = (listing.get("windows", []) if listing.get("ok") else []) + self._screen_only_windows(listing)
            for w in windows:
                if not w.get("title"):
                    continue
                process = (w.get("app") or "").lower()
                title = w["title"].lower()
                names = {process, re.split(r" [-\u2014] ", title)[-1]}
                for entry in entries:
                    program = (entry.program or "").lower()
                    # "firefox-bin" with title "... — Mozilla Firefox" is Firefox
                    if program and (process in {program, entry.desktop_id.lower()} or process.startswith(program + "-")):
                        names |= {entry.name.lower(), entry.generic_name.lower(), spoken_app_name(entry).lower()}
                names = {re.sub(r"[^a-z0-9]+", " ", n).strip() for n in names}
                said = next((n for n in sorted(names, key=len, reverse=True) if len(n) >= 4 and f" {n} " in words), None)
                if said:
                    found = True
                    task.setdefault("target", said)
                    break
            task["mentions_open_app"] = found
        return task["mentions_open_app"]

    def _gui_vision(self):
        if getattr(self, "_gui_vision_locator", None) is None:
            from systems.gui_vision import VisionLocator
            self._gui_vision_locator = VisionLocator(
                model=config.GUI_VISION_MODEL, mmproj=config.GUI_VISION_MMPROJ, server=config.GUI_VISION_SERVER,
                threads=int(config.OLLAMA_NUM_THREAD), ctx=int(config.GUI_VISION_CTX),
                idle_seconds=float(config.GUI_VISION_IDLE_SECONDS),
                min_total_gib=float(config.GUI_VISION_MIN_TOTAL_GIB),
                min_available_gib=float(config.GUI_VISION_MIN_AVAILABLE_GIB), logger=logger)
        return self._gui_vision_locator

    def _gui_click_seen(self, window, said_app, target, task):
        """Find `target` by looking (MAI-UI), then a confirmed, verified click. Str = message for Main."""
        from systems.gui_vision import capture, raise_window, signature, to_screen, window_regions
        if not getattr(config, "ENABLE_GUI_VISION", False):
            return "VISION UNAVAILABLE: clicking by looking is turned off on this PC."
        vision = self._gui_vision()
        ok, why = vision.available()
        if not ok:
            return f"VISION UNAVAILABLE: {why}. Tell the owner that, briefly."
        regions = window_regions(window["pid"])
        if not regions:
            return f"I can't find {said_app}'s window on the screen."
        window_id, region, _title = max(regions, key=lambda r: (r[2] == window.get("title"), r[1][2] * r[1][3]))
        cached = task.setdefault("seen", {}).get((window["pid"], target.lower()))
        if cached and time.monotonic() - cached["at"] < 90:
            point, seen = cached["point"], cached["seen"]  # found a moment ago
        else:
            # Front first, so the picture is of this app (the Supervisor checks
            # again, and that it still looks the same, right before clicking).
            raise_window(window_id)
            time.sleep(0.4)
            if not task.get("look_cue"):
                task["look_cue"] = True
                self.speak("Let me look at the screen.")
            try:
                image = capture(region)
                seen = signature(image)
                instruction = target if re.match(r"(?i)^(click|press|tap|select)\b", target) else f"Click {target}."
                found, _reply = vision.locate(image, instruction)
            except Exception as exc:
                logger.exception("GUI vision failed")
                return f"VISION FAILED: {exc}. Do not claim anything was clicked."
            if found is None:
                return f"NOT FOUND: BMO looked but could not find {target}. Do not claim it was clicked."
            point = to_screen(found, region)
            task["seen"][(window["pid"], target.lower())] = {"point": point, "seen": seen, "at": time.monotonic()}
        logger.info("GUI vision point for {!r} in {}: {}", target, said_app, point)
        return self._gui_request("gui_click_point", {"pid": window["pid"], "x": point[0], "y": point[1],
                                                      "app": said_app, "target": target, "seen_signature": seen},
                                 window, said_app, f"click {target}", ask=True)

    def _gui_observe(self, window, app_name, task, *, changes_only=False):
        snap = self._app_action("gui_snapshot", {"pid": window["pid"]})
        if not snap.get("ok"):
            return f"Could not read {app_name}: {snap.get('error') or 'no reply'} (the window may have closed)."
        if task.get("ids_pid") != window["pid"]:
            task["paths"], task["view"] = {}, ""  # numbers belong to one app
        controls = snap.get("controls", [])
        text, ids = numbered_view(controls, known=task["paths"])
        previous, task["view"] = task.get("view") or "", text
        task["ids"], task["ids_pid"] = ids, window["pid"]
        dialog = open_dialog_text(controls)
        # Live 2026-10-18 Main took "pressed Close: something changed" as done
        # while xed was asking about saving.
        warning = (f"A DIALOG IS OPEN: {dialog!r}. The task is not done until it is answered; "
                   "its buttons are in the list.\n") if dialog else ""
        if changes_only and previous:
            return f"{warning}Changes in {app_name}:\n{view_changes(previous, text)}"
        return f"{warning}Controls in {app_name} (numbers stay the same):\n{text or '(no controls visible)'}"

    def _gui_preobserve(self, tools):
        """Show Main the app's controls with the request, saving a whole 'observe' round."""
        if not any(t.get("function", {}).get("name") == "gui" for t in tools):
            return None
        target = (getattr(self, "_gui_task", None) or {}).get("target")
        if not target:
            return None
        arguments = {"action": "observe", "app": target}
        view = self._gui_tool(arguments)
        if not (view.startswith("Controls in") or view.startswith("A DIALOG") or "does not share its controls" in view):
            return None  # e.g. no such window: Main gets the usual tools and answers
        # Shaped as a real observe call and its result: as a plain note, Main
        # wrote its steps out as text instead of calling the tool (bench 2026-10-18).
        return [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "gui", "arguments": arguments}}]},
                {"role": "tool", "content": view, "tool_name": "gui"}]

    def _app_tools(self):
        if getattr(self, "_app_catalog", None) is None:
            self._app_catalog = host_app_catalog()
            self._window_probe = host_window_probe()
        return self._app_catalog, self._window_probe

    def _handle_app_window_command(self, command, normalized):
        """'switch to X' / 'close X' for open app windows, verified by observation.

        Model names win ("switch to coding" switches brains). Closing is the
        same as clicking the window's X, so apps can still ask about unsaved
        work; Bemo never closes its own window or the terminal it runs in.
        """
        if not getattr(config, "ENABLE_APP_LAUNCHER", True):
            return False
        switch = self._APP_SWITCH.match(normalized)
        close = None if switch else self._APP_CLOSE.match(normalized)
        if not (switch or close):
            return False
        query = (switch or close).group(1).strip().rstrip(".!?,").strip()
        if not query or self._NOT_AN_APP.search(query) or len(query.split()) > 5:
            return False
        if self._match_profile_name(re.sub(r"\s+(?:model|brain|specialist)$", "", query)):
            return False
        catalog, probe = self._app_tools()
        if catalog is None or not self.supervisor:
            return False
        match = catalog.find(query)
        if match.entry is None:
            return False  # not an app; other commands or the model may handle it
        if probe is None:
            # Wayland (or no window manager tool): other apps' windows are invisible to BMO.
            # Say so instead of letting the Main Brain pretend (P4, 2026-10-19).
            name = spoken_app_name(match.entry)
            what = "switch to" if switch else "close"
            return self._say_local(command, f"I can't {what} {name} on this desktop: I can't see other apps' "
                                            "windows here. You can do it with the mouse or keyboard.")
        windows = probe.windows()
        candidates = [match.entry, *match.alternatives]
        running = [e for e in candidates if open_windows(e, windows)]
        if len(running) > 1:
            names = [spoken_app_name(e) for e in running]
            return self._say_local(command, f"{', '.join(names[:-1])} and {names[-1]} are both open. Which one?")
        entry = running[0] if running else match.entry
        name = spoken_app_name(entry)
        if not running:
            if match.ambiguous:
                names = [spoken_app_name(e) for e in candidates]
                return self._say_local(command, f"None of {', '.join(names)} is open.")
            hint = f" Say Hey BMO, open {name}, if you want it." if switch else ""
            return self._say_local(command, f"{name} isn't open.{hint}")
        mine = open_windows(entry, windows)

        if switch:
            target = mine[-1].window_id
            self._app_action("window_focus", {"window_id": target})
            time.sleep(0.3)
            self._remember_gui_app(mine[-1].pid)
            if probe.active_window_id() == target:
                return self._say_local(command, f"Here's {name}.")
            return self._say_local(command, f"I tried to bring {name} to the front, but it didn't take focus.")

        protected = process_ancestors()
        safe = [w for w in mine if w.pid not in protected]
        if not safe:
            return self._say_local(command, f"I won't close {name}, because I'm running inside it.")
        for window in safe:
            self._app_action("window_close", {"window_id": window.window_id})
        left = wait_for_windows_gone(probe, [w.window_id for w in safe],
                                     timeout=float(config.APP_CLOSE_VERIFY_SECONDS))
        logger.info("APP close {} windows={} still_open={}", entry.desktop_id, len(safe), len(left))
        if not left:
            response = f"Closed {name}." if len(safe) == 1 else f"Closed all {len(safe)} {name} windows."
        elif len(left) < len(safe):
            response = f"I closed some {name} windows, but {len(left)} is still open. It may be asking you to save something."
        else:
            response = f"{name} is still open. It may be asking you to save something, so I left it."
        if len(safe) < len(mine):
            response += " I left the window I'm running in."
        return self._say_local(command, response)

    def _app_action(self, action, payload):
        if action in ("launch", "open", "window_focus"):
            self._let_it_come_forward()
        try:
            return self.supervisor.computer_action(
                action, payload, requester_role="VOICE_COMMAND",
                task_id="", timeout=float(config.SUPERVISOR_REQUEST_TIMEOUT_SECONDS) + 10.0,
            )
        except SupervisorError as exc:
            return {"ok": False, "error": f"the Supervisor did not respond ({exc})"}

    @staticmethod
    def _let_it_come_forward():
        """On Windows his face, in front, lets what the Supervisor opens or switches to come to the front: Windows lets
        only the program in front do that (the Windows test, 2026-12-24: "open calculator" opened behind his face)."""
        from systems.adapters import windows_desktop
        try:
            windows_desktop.let_the_next_one_forward()
        except OSError:
            noted("chat._let_it_come_forward")

    def _desktop_settings(self):
        if getattr(self, "_desktop_settings_backend", None) is None:
            self._desktop_settings_backend = desktop_settings.host_desktop_settings() or False
        return self._desktop_settings_backend

    def _recover_desktop_setting(self):
        """A change that was never kept (crash, power cut) is put back at startup."""
        try:
            journal = desktop_settings.RevertJournal(config.DESKTOP_SETTINGS_JOURNAL)
            pending = journal.pending()
            settings = self._desktop_settings() if pending else None
            if pending and settings:
                desktop_settings.write(settings, pending["kind"], pending["previous"])
                logger.info("SETTINGS restored unconfirmed {} change to {}", pending["kind"], pending["previous"])
            journal.clear()
        except Exception:
            logger.exception("Could not restore an unconfirmed desktop setting")

    def _handle_desktop_setting(self, command):
        """Settings plan S3: "make the text bigger", "make the pointer bigger", "hide the panel".

        Each change is a preview: "keep it" keeps it, "cancel" or 30 s of silence
        puts it back. A journal holds the old value until then, so a crash is
        undone at the next start (like the screen calibration).
        """
        if not getattr(config, "ENABLE_DESKTOP_SETTINGS", True):
            return False
        parsed = desktop_settings.parse_setting(command)
        if not parsed:
            return False
        settings = self._desktop_settings()
        kind = parsed["kind"]
        if not settings or not settings.supports(kind):
            return self._say_local(command, "I can't change that on this desktop yet.")
        source = self._active_microphone
        journal = desktop_settings.RevertJournal(config.DESKTOP_SETTINGS_JOURNAL)
        try:
            original = desktop_settings.read(settings, kind)
            target = self._setting_target(kind, original, parsed)
            if target is None or target == original:
                limit = {"text": "Text", "pointer": "The pointer"}.get(kind)
                return self._say_local(command, (f"{self._describe_setting(kind, original)} already." if target == original
                                                 else f"{limit} is already as {'big' if parsed.get('dir', 0) > 0 else 'small'} "
                                                 "as I can make it."))
            if getattr(settings, "at_next_login", False):
                # KDE (2026-12-23, the owner's call): it takes these at the next login, so there's nothing on screen to
                # try; kept now, and "make the text normal" puts it back.
                desktop_settings.write(settings, kind, target)
                now_value = desktop_settings.read(settings, kind)
                logger.info("SETTINGS {} {} -> {} from the next login (read back {})", kind, original, target, now_value)
                what = (f"the text will be {now_value} percent" if kind == "text"
                        else f"the mouse pointer will be {now_value} pixels")
                return self._say_local(command, f"Done: {what} from your next login.")
            journal.record(kind, original)
            desktop_settings.write(settings, kind, target)
            now_value = desktop_settings.read(settings, kind)
            logger.info("SETTINGS {} {} -> {} (read back {})", kind, original, target, now_value)
            if source is None:  # no microphone to hear "keep it": nothing should stay unconfirmed
                desktop_settings.write(settings, kind, original)
                journal.clear()
                return self._say_local(command, "I can only preview that while I can hear you.")
            seconds = int(config.DESKTOP_SETTING_PREVIEW_SECONDS)
            self.state = State.RESPONDING
            self.speak(f"{self._describe_setting(kind, now_value)}. Say keep it, or cancel"
                       + (", bigger, or smaller" if kind != "panel" else "")
                       + ". If I don't hear you, I'll put it back in about half a minute.")
            deadline = time.monotonic() + seconds
            replies = ["keep it", "cancel"] + (["bigger", "smaller", "normal"] if kind != "panel" else [])
            misses = 0
            while not self.stop_event.is_set() and time.monotonic() < deadline:
                utterance = self.listen(source)
                if not utterance:
                    continue
                _woke, spoken = self.voice_gate.clipped_wake(utterance)
                said = self._normalize_command_text(spoken).strip(". !")
                known = (self._SETTING_KEEP.match(said) or self._SETTING_CANCEL.match(said)
                         or desktop_settings.parse_setting(said)
                         or (kind != "panel" and desktop_settings.parse_setting(f"{said} text")))
                if not known:
                    # Whisper hears a lone "bigger" as "Baker" (live 2026-10-18): match by sound.
                    guess = closest_spoken(said, replies)
                    if guess:
                        logger.info("SETTINGS heard {!r} as {!r}", said, guess)
                        said = guess
                    else:
                        misses += 1
                        if misses == 1 or misses % 3 == 0:
                            self.speak(", ".join(replies[:-1]) + ", or " + replies[-1] + "?")
                        continue
                if self._SETTING_KEEP.match(said):
                    journal.clear()
                    logger.info("SETTINGS {} kept at {}", kind, now_value)
                    return self._say_local(command, "Kept.")
                if self._SETTING_CANCEL.match(said):
                    break
                # A short follow-up names no setting: "bigger" means bigger text while text is previewed.
                noun = {"text": "text", "pointer": "pointer"}.get(kind, "panel")
                again = (desktop_settings.parse_setting(f"{said} {noun}")
                         if kind != "panel" and len(said.split()) <= 4 else None)
                follow = again or desktop_settings.parse_setting(said)
                if follow and follow["kind"] == kind:
                    nxt = self._setting_target(kind, now_value, follow)
                    if nxt is None or nxt == now_value:
                        self.speak("That's as far as it goes.")
                    else:
                        desktop_settings.write(settings, kind, nxt)
                        now_value = desktop_settings.read(settings, kind)
                        self.speak(f"{self._describe_setting(kind, now_value)}.")
                    deadline = time.monotonic() + seconds
            desktop_settings.write(settings, kind, original)
            journal.clear()
            logger.info("SETTINGS {} put back to {}", kind, original)
            return self._say_local(command, f"Okay, I put it back. {self._describe_setting(kind, original)}.")
        except RuntimeError as exc:
            logger.warning("SETTINGS change failed: {}", exc)
            pending = journal.pending()
            if pending:
                try:
                    desktop_settings.write(settings, kind, pending["previous"])
                except RuntimeError:
                    pass
                journal.clear()
            return self._say_local(command, "I couldn't change that just now.")

    def _try_new_app(self):
        """After a coding turn that saved a Tkinter app without trying it, BMO tries it himself (python-gui-smoke), with
        the owner's OK, as for any check that runs code (the owner, 2026-12-13: Heavy Coding's app crashed on its Add
        button, and the brain never ran the check it was asked to). What to keep in the chat, or ''."""
        pm = self.project_manager
        if not self._project_mode() or not getattr(pm, "active_slug", None):
            return ""
        checked = getattr(self, "_gui_checked", None) or {}
        apps = pm.gui_smoke_apps(pm.active_slug, (rel for rel, stamp in self._new_apps().items()
                                                   if checked.get(rel) != stamp))
        if not apps or not self._project_check_approved("python-gui-smoke"):
            return ""
        report = pm.run_project_check("python-gui-smoke", config.PROJECT_TOOL_CHECK_TIMEOUT_SECONDS, apps=apps)
        self._note_tool_for_work_log("run_project_check", {"kind": "python-gui-smoke"}, report)
        if report.startswith("exit="):
            self._gui_checked = {**checked, **apps}
        name = ", ".join(apps)
        # Which ones crashed, by the report's own part for each (2026-12-13: with two apps, both were named).
        parts = re.split(r"(?m)^(?=\S[^\n]*\.py:$)", report)
        crashed = [part.split(":\n", 1)[0] for part in parts if re.match(r"\S[^\n]*\.py:\n", part)
                   and re.search(r"\b(?:crashed|[1-9][0-9]* crash\(es\)|stopped answering|opened no window|exited "
                                 r"during startup|closed during startup|skipped)(?!\w)", part, re.I)]
        if crashed:
            name = ", ".join(crashed)
        if report.startswith("exit=0"):
            line = self.TRIED_APP_WORKS.format(name=", ".join(apps))
        elif report.startswith("Not run"):
            line = report.split(" Install them with:")[0]  # the install command is for the screen, not read aloud
        else:
            line = self.TRIED_APP_CRASHED.format(name=name)
        self.state = State.RESPONDING
        self.speak(line)
        self.state = State.THINKING
        return f"{line}\n[The app check, python-gui-smoke]\n{report[-3000:]}"

    def _new_apps(self):
        """The Tkinter apps written this turn, each with when it was last changed."""
        pm = self.project_manager
        if not getattr(pm, "active_slug", None):
            return {}
        return pm.gui_smoke_apps(pm.active_slug, getattr(pm, "written", ()), limit=None)

    def _open_clicked(self, clicked):
        """A click on a project in the sidebar (systems/typing_box.Clicked), taken when he's listening again."""
        logger.info("PROJECT clicked: {}", clicked.slug)
        self.note_user_activity()
        self._switch_project(None, clicked.slug)

    def submit_click(self, slug):
        """From the window's thread: a project clicked in the sidebar."""
        from systems.typing_box import Clicked
        self._typed_inbox().append(Clicked(slug))
        self.note_user_activity()

    def _delete_clicked(self, slug):
        """Delete on a project in the sidebar (the owner's call 2026-12-13: no typing or voice needed). A Delete or Keep
        box, Keep picked unless Delete is clicked; then the Trash, as "delete number 2" does."""
        pm = self.project_manager
        name = pm._read_metadata(slug).get("name") or slug
        count = pm.file_count(slug)
        files = f" It has {count} file{'' if count == 1 else 's'}." if count else ""
        if self._project_dialog("--question", "--no-markup", "--title=Delete project",
                                f"--text=Delete the project {name}?{files} It goes to the Trash.",
                                "--ok-label=Delete", "--cancel-label=Keep", "--default-cancel") is None:
            return
        self.state = State.RESPONDING
        try:
            pm.trash_project(slug)
        except OSError:
            logger.exception("Could not move the project to the Trash")
            return self.speak(f"I couldn't move {name} to the Trash, so it's still here.")
        logger.info("PROJECT moved to the Trash: {}", slug)
        self._follow_project()  # the open one was closed on the way to the Trash
        self.speak(f"{name} is in the Trash, if you change your mind.")
