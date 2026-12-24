"""Project mode: projects, plans, steps, coding jobs and their checks: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import json
import ollama
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from loguru import logger
from pathlib import Path
from systems.context_policy import PROJECT
from systems.context_policy import PROJECT_FILE_QUESTION
from systems.projects import _sha256
from systems.quiet_failures import noted
from systems.sound_alikes import put_right
from systems.supervisor import SupervisorError
from systems.turn_speech import complete_sentences
from systems.turn_speech import strip_emoji
from systems.typing_box import ProjectAction
from urllib.parse import urlparse
from systems.chat import State


class ProjectsPart:
    def _project_mode_status(self, status, now):
        """For the projects screen (2026-12-09): the status line above the input (what BMO is doing, with seconds while
        he thinks or loads a brain), the brain toggle and menu, and what's been said this turn but isn't saved yet."""
        state = self.state
        busy = state in (State.THINKING, State.RESPONDING, State.TALKING)
        if busy and getattr(self, "_turn_seen_at", None) is None:
            self._turn_seen_at = now
        elif not busy:
            self._turn_seen_at = None
        with self._visual_lock:
            live_user, live_assistant = self._live_user_text, self._live_assistant_text
        since = None
        if status.get("model_switch_active"):
            to = str(status.get("model_switch_to") or "")
            profile = (config.MAIN_MODEL_PROFILE if to == "HANDLE_YOURSELF"
                       else config.MODEL_ROUTE_TO_PROFILE.get(to, to))
            line, since = f"Loading the {self._brain_menu_name(profile)} brain...", status.get("model_switch_started")
        elif getattr(self, "_compacting_since", None) and (not busy or self.typing_locked()):
            line, since = "Tidying up the chat...", self._compacting_since
        elif state is State.TALKING:
            line = "BMO is talking"
        elif state in (State.THINKING, State.RESPONDING):
            line, since = ("BMO is writing..." if live_assistant else "BMO is thinking..."), self._turn_seen_at
        elif status.get("indicator") == "listening":
            line = "Listening..."
        else:
            line = "Ready"
        settings = getattr(self, "interface_settings", None)
        return {"line": line, "since": since, "talking": state is State.TALKING, "indicator": status.get("indicator"),
                "busy": busy or bool(status.get("model_switch_active")),
                "brains": getattr(settings, "project_brains", "auto") if settings is not None else "auto",
                "brain": self.active_profile_name, "brain_name": self._brain_menu_name(self.active_profile_name),
                "choices": list(self._brain_choice_cache or []),
                "attached": [path.name for path in self._attachments()], "copying": int(self._copying),
                "chat_full": self._chat_fullness_percent(), "typing_locked": self.typing_locked(),
                "tokens": self._live_tokens(busy),
                "voice": bool(getattr(settings, "project_voice", True)) if settings is not None else True,
                "live_user": live_user, "live_assistant": live_assistant}

    @classmethod
    def _describe_files(cls, names):
        """Up to three short names read out; otherwise how many of each kind ("2 pictures and a PDF")."""
        bases = [Path(n).name for n in names]
        if len(bases) <= 3 and all(len(b) <= 30 and not re.search(r"[0-9a-f]{12}", b.lower()) for b in bases):
            return bases[0] if len(bases) == 1 else ", ".join(bases[:-1]) + " and " + bases[-1]
        counts = {}
        for b in bases:
            kind = cls._FILE_KINDS.get(Path(b).suffix.lower().lstrip("."), "other file")
            counts[kind] = counts.get(kind, 0) + 1
        def one(kind):
            return "another file" if kind == "other file" else ("an " if kind[0] in "aeiouAEIOU" else "a ") + kind
        words = [one(k) if n == 1 else f"{n} {k}s" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])]
        return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]

    def _classify_project_for_request(self, user_input: str) -> str | None:
        """Choose a project for this task without forcing unrelated chat into one.

        Explicit project commands are handled locally before this method runs.
        Strong deterministic matches avoid an extra model call. Ambiguous cases
        may use the qualified Main Brain as a tiny classifier.
        """
        if not config.AUTO_PROJECT_CLASSIFICATION:
            return self.project_manager.active_slug
        catalog = self.project_manager.classification_catalog(
            memory_chars=config.PROJECT_CLASSIFIER_MEMORY_CHARS
        )
        if not catalog:
            return None

        active = self.project_manager.active_slug
        best, score, margin = self.project_manager.heuristic_project_match(user_input)
        if best and score >= 5.0 and margin >= 1.25:
            return best

        if config.AUTO_PROJECT_CLASSIFICATION_USE_LLM and self.active_profile_name == config.MAIN_MODEL_PROFILE:
            model = config.MODEL_PROFILES[config.MAIN_MODEL_PROFILE]["model"]
            project_rows = []
            for item in catalog:
                project_rows.append(
                    f"slug={item['slug']} | name={item['name']} | active={item['active']} | "
                    f"context={item['description']}"
                )
            prompt = (
                "Classify the user's new request into an existing project only when the connection is clear. "
                "Return exactly one line: PROJECT: <slug>, PROJECT: KEEP, or PROJECT: NONE. "
                "KEEP means continue the currently active project. NONE means this is general/unrelated. "
                "If ambiguous, prefer KEEP when the request plainly continues the current work; otherwise NONE. "
                "Do not invent a project.\n\n"
                f"Active project: {active or 'none'}\n"
                "Projects:\n" + "\n".join(project_rows) + "\n\n"
                f"User request: {user_input}"
            )
            try:
                response = ollama.chat(
                    model=model,
                    stream=False,
                    messages=[
                        {"role": "system", "content": "You are a strict project classifier. Output one PROJECT line only."},
                        {"role": "user", "content": prompt},
                    ],
                    # The main brain's own settings: a smaller context made Ollama reload it, twice (2026-11-01:
                    # 21 s to 4096 and 24 s back to 8192).
                    options=dict(self._ollama_options(),
                                 num_predict=int(config.PROJECT_CLASSIFIER_NUM_PREDICT), temperature=0.0),
                    keep_alive=config.MODEL_PROFILES[config.MAIN_MODEL_PROFILE].get("keep_alive", -1),
                    **self._think_switch(config.MODEL_PROFILES[config.MAIN_MODEL_PROFILE]),
                )
                text = self._response_content(response).strip()
                match = re.fullmatch(r"PROJECT:\s*([A-Za-z0-9_-]+)", text, flags=re.I)
                if match:
                    value = match.group(1).lower()
                    if value == "keep":
                        return active
                    if value == "none":
                        return None
                    valid = {str(item["slug"]).lower(): str(item["slug"]) for item in catalog}
                    if value in valid:
                        return valid[value]
            except Exception:
                logger.exception("Automatic project classification failed")

        # Conservative offline fallback: a clear match to another project switches to it.
        if best and score >= 3.0 and margin >= 1.5:
            return best
        # Otherwise the open project stays open until the owner closes it (project test, 2026-10-23:
        # "what is the cup for?" didn't sound like the project, it was closed, and "current project" said none).
        return active

    def _apply_project_classification(self, user_input: str) -> str | None:
        classification_started = time.monotonic()
        selected = self._classify_project_for_request(user_input)
        logger.info("LATENCY pre-turn project classification {:.3f}s", time.monotonic()-classification_started)
        if selected != self.project_manager.active_slug:
            try:
                self.project_manager.activate_slug(selected)
                logger.info("Auto project classification selected: {}", selected or "general")
            except Exception:
                logger.exception("Could not activate automatically classified project")
                return self.project_manager.active_slug
        return selected

    def _finish_heavy_switch(self, target, supervised, pin):
        """Heavy Coding loads only with room to spare; when it's short, BMO asks to close the biggest other apps
        (systems/coding_memory.py) and tries once more."""
        from systems.coding_memory import make_room
        model = target["model"]
        for attempt in range(2):
            if supervised is None:
                try:
                    ollama.generate(model=model, prompt="", keep_alive=target["keep_alive"],
                                    options={"num_ctx": target["num_ctx"], "num_predict": 1})
                    supervised = True
                except Exception as exc:
                    self._last_model_switch_error = str(exc)
                    supervised = False
            if supervised:
                return True, ""
            error = self._heavy_short_line(self._last_model_switch_error)
            if not error:
                return False, "I couldn't load Heavy Coding."
            required = float(config.ENGINE_MODELS[model]["min_available_gib"])
            if attempt or not pin or "reading is unavailable" in self._last_model_switch_error:
                return False, error
            enough, said, _closed = make_room(required, lambda question: self._confirm_by_voice(
                question, tag="HEAVY_MEMORY_APPROVAL", target="close apps for Heavy Coding",
                timeout=float(config.GUI_APPROVAL_TIMEOUT_SECONDS)))
            if not enough:
                return False, said or error
            self._last_model_switch_error = ""
            supervised = self._supervisor_switch_model(model, preload=True, keep_alive=target["keep_alive"])

    def _heavy_short_line(self, error):
        """Explain the RAM reading taken by the engine after unloading the previous brain."""
        lite = re.search(r"Lite's brain needs ([\d.]+) GiB available before loading; ([\d.]+) GiB", str(error))
        if lite:  # BMO Lite, short of the 8 GB free his one brain needs to load (2026-12-23)
            return (f"Only {lite.group(2)} gigabytes of memory are free right now, and my brain needs "
                    f"{float(lite.group(1)):g}. Close something big and try again.")
        match = re.search(r"Heavy Coding needs ([\d.]+) GiB available before loading; ([\d.]+) GiB", str(error))
        if not match:
            if "Heavy Coding needs " in str(error) and "reading is unavailable" in str(error):
                return "I couldn't read the available memory to check whether Heavy Coding fits."
            return ""
        required, available = map(float, match.groups())
        short = required - available
        gap = (f" That's about {short:.1f} gigabytes short." if short >= 0.05 else
               " That's less than 0.1 gigabytes short.")
        return (f"Heavy Coding needs about {required:g} gigabytes free to load, and {match.group(2)} "
                f"were available after unloading the previous brain.{gap}")

    def _reload_after_heavy_refused(self, model, profile):
        """The brain that was loaded comes back, in the background, while BMO says why Heavy Coding didn't load: the
        Supervisor unloads it before trying Heavy Coding, so a refusal left no brain at all, and the next question
        waited for one to load (voice test log 2026-12-13, 13:33)."""
        if not model or not self.supervisor:
            return
        keep = config.MODEL_PROFILES.get(profile, {}).get("keep_alive", config.OLLAMA_KEEP_ALIVE)
        started = getattr(self, "_switches_started", 0)

        def reload():
            # Not once another switch has begun (2026-12-13: "switch to heavy coding" again within the reload's 20
            # seconds could load Heavy Coding first, and this reload then pushed it out).
            if getattr(self, "_switches_started", 0) == started:
                self._supervisor_switch_model(model, preload=True, keep_alive=keep)
        threading.Thread(target=reload, name="bemo-reload-after-refusal", daemon=True).start()

    def _project_for_message(self, role, content):
        """Only turns about the open project are filed under it (2026-11-01): plain chat isn't project history,
        and it stays findable after the project closes. An answer goes with its question."""
        if not self.project_manager.active_slug:
            return None
        if role == "user":
            # In project mode everything said or typed goes in the open project's chat (live 2026-12-09: "what are you
            # talking about?" said on the projects screen never showed there). Its notes still go only when wanted.
            wanted = self._project_context_wanted(content)
            self._turn_about_project = wanted or self._project_mode()
        return self.project_manager.active_slug if self._turn_about_project else None

    def _project_mode(self):
        """The projects screen is up with a project open: it's that project's chat."""
        view = getattr(self, "library_view", None)
        return bool(view is not None and view.active and view.kind == "projects" and self.project_manager.active_slug)

    def _project_brains(self):
        """'auto' or 'manual' in project mode (the toggle on the projects screen), None outside it."""
        if not self._project_mode():
            return None
        settings = getattr(self, "interface_settings", None)
        return getattr(settings, "project_brains", "auto") if settings is not None else "auto"

    def _project_mode_brief(self, brains):
        """What a brain is told in project mode: it's one of BMO's brains working on the owner's project, which brains
        there are and what each is for, and how switching works on Auto or Manual (2026-12-09)."""
        slug = self.project_manager.active_slug
        name = (self.project_manager._read_metadata(slug) or {}).get("name") or slug
        me = self.active_profile_name
        lines = []
        for choice in self._cached_brain_choices():
            profile = config.MODEL_PROFILES.get(choice["key"]) or {}
            if profile.get("qualification") == "fallback" and choice["key"] != me:
                continue  # Emergency: picked by hand only
            label = "MAIN" if choice["key"] == config.MAIN_MODEL_PROFILE else profile.get("route_label")
            does = profile.get("does") or str(label).replace("_", " ").lower()
            choice_hint = "select in brain menu" if profile.get("manual_selection_only") else f"ROUTE: {label}"
            lines.append(f"- {choice['name']} ({choice_hint}): {does}." + (" That's you." if choice["key"] == me else ""))
        brief = (f"PROJECT MODE. You are the {self._brain_menu_name(me)} brain, one of BMO's brains, working with the "
                 f"owner on their project \"{name}\". Everything said here is part of this project's chat.\n"
                 "BMO's brains (one is loaded at a time, and loading another takes the owner about half a minute):\n"
                 + "\n".join(lines) + "\n")
        if brains == "auto":
            return brief + (
                "Brains are on Auto: BMO switches without asking the owner, and the brain that answers stays loaded "
                "for the next message. Do the work yourself when you can do it well. When another brain would clearly "
                "do this request better, reply only with its ROUTE line from the list; it gets the same request, "
                "with the project's notes and plan. Don't switch for a short question "
                "you can answer, and never route to yourself.")
        return brief + (
            "Brains are on Manual: the owner picks the brain, so never reply with a ROUTE line. Do the work yourself as "
            "well as you can. Suggest a different brain only if its specific capability would help. "
            "Never recommend the brain that is already loaded.")

    def set_project_brains(self, mode):
        """The Auto / Manual toggle, from the window's thread. The brains hear it from their next turn."""
        mode = self.interface_settings.set_project_brains(mode)
        logger.info("PROJECT brains set to {}", mode)
        self.note_user_activity()
        return mode

    def set_project_voice(self, on):
        """The voice toggle on the projects screen, from the window's thread: answers said out loud as well, or only
        shown in the chat (2026-12-09)."""
        on = self.interface_settings.set_project_voice(bool(on))
        logger.info("PROJECT voice {}", "on" if on else "off")
        self.note_user_activity()
        return on

    def _copy_project_attachments(self, paths, slug, *, background=True):
        from systems import project_files
        workspace = self.project_manager._workspace(slug)
        with self._visual_lock:
            self._copying = self._copying + 1

        def copy():
            try:
                placed, failed = [], []
                for path in paths:
                    try:
                        placed.extend(project_files.copy_in([path], workspace))
                    except (OSError, ValueError):
                        failed.append(path.name)
                        logger.exception("Could not copy {} into project {}", path.name, slug)
                if placed:
                    self._attach(placed, slug)
                    logger.info("FILES attached to {}: {}", slug, len(placed))
                    self._refresh_project_page()
                if failed:
                    self.speak("I couldn't attach " + ", ".join(failed) + ".")
            finally:
                with self._visual_lock:
                    self._copying -= 1
        if background:
            threading.Thread(target=copy, name="bemo-drop", daemon=True).start()
        else:
            copy()

    def _files_brief(self, room=None):
        """What the brain is told about this message's files, their words cut (and marked) to fit `room`."""
        from systems import project_files
        if self._turn_files_project != self.project_manager.active_slug:
            return ""
        files = [path for path in self._turn_files or [] if path.exists()]
        if not files:
            return ""
        words = project_files.SHOWN_CHARS if room is None else max(0, min(project_files.SHOWN_CHARS, room - 400))
        return project_files.brief(files, self.project_manager.active_workspace or files[0].parent,
                                   sees_pictures=bool(self.active_profile.get("vision")), room=words)

    def _handle_bring_files(self, command):
        """"Bring in bracket.stl from downloads", "add the newest download to the project", "import my notes from
        documents": copied into the open project, and they go with the next message. Always a copy."""
        from systems import project_files
        asked = project_files.request(command)
        if asked is None:
            return False
        home = self._files_home or Path.home()
        named = asked["folder"]
        folder = project_files.folder_for(named, home) if named else None
        if named and folder is None and not asked["to_project"]:
            return False  # "add milk in the morning", "get the news from reddit": not about files
        if not self.project_manager.active_slug:
            return self._say_local(command, "Open a project first, and then I'll bring it in.")
        if named and folder is None:
            return self._say_local(command, f"I couldn't find a folder called {named}.")
        places = [folder] if folder else [home / "Downloads", home / "Desktop", home / "Documents"]
        found, where = [], places[0]
        for place in places:
            found = project_files.find(asked, place) if place.is_dir() else []
            if found:
                where = place
                break
        label = "your home folder" if where == home else where.name
        if not found:
            what = (f"anything called {asked['name']}" if asked["name"] else "any pictures" if asked["pictures"]
                    else "any files")
            return self._say_local(command, f"I couldn't find {what} in {label}.")
        count, total = project_files.size_of(found)
        if count > project_files.MANY_FILES or total > project_files.MANY_BYTES:
            size = f"{total / (1 << 30):.1f} gigabytes" if total >= 1 << 30 else f"{total // (1 << 20)} megabytes"
            if not self._confirm_by_voice(f"That's {count} files, {size}. Copy them all into the project? Say Hey BMO, "
                                          "yes, or no.", tag="FILES", target=label):
                return self._say_local(command, "Okay, I left them where they are.")
        slug = self.project_manager.active_slug
        try:
            placed = project_files.copy_in(found, self.project_manager._workspace(slug))
        except Exception:
            logger.exception("Could not copy files into the project")
            return self._say_local(command, "I couldn't copy that into the project.")
        try:
            self.project_manager.index_project(slug, now=True)
        except Exception:
            logger.exception("Could not index the project's new files")
        self._attach(placed, slug)
        self._refresh_project_page()
        logger.info("FILES brought into {}: {}", slug, len(placed))
        one = len(placed) == 1
        line = (f"Got {placed[0].name} from {label}. It goes with your next message." if one
                else f"Got {len(placed)} files from {label}. They go with your next message.")
        if asked["move"]:
            line += (f" I copied it, so the original is still in {label}." if one
                     else f" I copied them, so the originals are still in {label}.")
        return self._say_local(command, line)

    def _handle_project_voice(self, command):
        """The voice toggle by voice, on the projects screen only (the face always talks)."""
        found = self._PROJECT_VOICE.match(self._normalize_command_text(command).strip(" .?!"))
        view = getattr(self, "library_view", None)
        if not found or view is None or not view.active or view.kind != "projects":
            return False
        on = self.set_project_voice(bool(found.group("on")))
        line = ("Voice on. I'll say my answers out loud too." if on
                else "Voice off. My answers will just be text in the chat.")
        return self._say_local(command, line)

    def _code_saved_check(self):
        """saved(name, code): whether the open project holds that file with exactly that code, for the brain's copy of an
        answer to say "it's saved in the project" only when it is (2026-12-13)."""
        from systems.code_blocks import same_file_content
        pm = getattr(self, "project_manager", None)

        def saved(name, code):
            try:
                return bool(getattr(pm, "active_slug", None)) and same_file_content(
                    pm._safe_workspace_path(name), code if code.endswith("\n") else code + "\n")
            except (OSError, ValueError, RuntimeError):
                return False
        return saved

    def _project_target(self, target):
        """(slug, name) for "this project", a project's name, or "number 2" on the project list; "" when it's this
        project and none is open; None when it isn't a project at all."""
        pm = self.project_manager
        target = re.sub(r"^(?:the|my|our) (?=.+ project$)", "", target.strip())
        if re.fullmatch(self._THIS_PROJECT, target):
            slug = pm.active_slug
        else:
            view = getattr(self, "library_view", None)
            number = re.fullmatch(r"(?:project )?(?:number )?(\d+|[a-z]+)", target)
            if (number and view is not None and view.active and view.kind == "projects"
                    and (target.startswith(("number", "project")) or number.group(1).isdigit())):
                from systems import library
                item = view.item(library.spoken_number(number.group(1)) or 0)
                slug = item.key if item is not None else None
            else:
                slug = pm.find_project(re.sub(r" project$", "", target)) or pm.find_project(target)
            if not slug:
                return None
        if not slug:
            return ""
        return slug, (pm._read_metadata(slug) or {}).get("name") or slug

    def _handle_project_status(self, command):
        said = self._normalize_command_text(command).strip(" .?!")
        found = self._PROJECT_STATUS.match(said)
        if not found:
            return False
        groups = {k: v for k, v in found.groupdict().items() if v}
        key = next(k for k in groups if not k.startswith("to"))
        target = self._project_target(groups[key])
        if target is None:
            return False  # "put the movie on hold", "mark step 2 done": not about a project
        if target == "":
            return self._say_local(command, "No project is open. Say open project, and its name.")
        slug, name = target
        pm = self.project_manager
        action = key.rstrip("23")
        if action == "rename":
            heard = next(v for k, v in groups.items() if k.startswith("to"))
            # As written, not as lowered for matching: "Bike Rack", or capitals added when Whisper gave none.
            spelled = re.search(r"\b" + r"\W+".join(map(re.escape, heard.split())) + r"\b", str(command), re.I)
            new = spelled.group(0) if spelled else heard
            if new == new.lower():
                new = " ".join(word[:1].upper() + word[1:] for word in new.split())
            try:
                renamed = pm.rename_project(slug, new)
            except (ValueError, FileNotFoundError) as exc:
                return self._say_local(command, str(exc))
            reply = f"Okay, {name} is called {renamed['name']} now."
        else:
            status = {"hold": "on hold", "done": "done", "active": "active"}[action]
            pm.set_project_status(slug, status)
            reply = {"on hold": f"Okay, {name} is on hold.", "done": f"Okay, {name} is marked done.",
                     "active": f"Okay, {name} is active again."}[status]
        logger.info("PROJECT {} {}", slug, action)
        self._follow_project()
        return self._say_local(command, reply)

    def _handle_project_command(self, command):
        normalized = self._normalize_command_text(command)
        build = re.fullmatch(r"(?:please\s+)?build (?:an? )?executable (?:from |for )?(.+\.py)[.!]?",
                             str(command).strip(), re.I)
        if build:
            self._project_package_results = {}
            self._project_package_declined = False
            result = self._build_project_executable(build[1].strip(" \"'`"))
            full = result.removeprefix("exit=0\n")
            self.state = State.RESPONDING
            self.speak(self._package_spoken(result), display_text=full)  # the path and any log on screen, not aloud
            self._archive_local_exchange(command, full)
            return True

        if normalized in {
            "list projects",
            "what projects do you have",
            "show projects",
            # 2026-12-15: "what are my projects" went to Main
            "what are my projects", "what projects do i have", "which projects do i have", "what projects are there",
            "what are the projects", "name my projects", "tell me my projects",
        }:
            projects = self.project_manager.list_projects()
            if not projects:
                response = "I don't have any projects yet."
            else:
                names = ", ".join(str(item.get("name", item["slug"])) for item in projects[:6])
                response = f"My projects are {names}."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "what project is active",
            "what project are we using",
            "current project",
            "active project",
            # Live 2026-10-24 "What's the current project?" went to Engineering and took 1 min 40 s.
            "what s the current project", "whats the current project", "what is the current project",
            "what project is open", "which project is open", "what project are we in", "which project are we in",
            "what project am i in", "which project am i in", "what project are we working on",
            "what am i working on", "what are we working on",
        }:
            metadata = self.project_manager.active_metadata()
            response = (
                f"The active project is {metadata.get('name', self.project_manager.active_slug)}."
                if metadata
                else "No project is active."
            )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # Verified project import is deterministic and Supervisor-owned. The
        # removable source is never moved or modified. If more than one candidate
        # exists Bemo names them and the user can select one with a second Hey Bemo
        # command such as "import project Motor Controller from USB".
        project_import = normalized in {
            "import project from usb", "import project from drive", "import project from removable drive",
            "import this project", "add the project from this usb", "add project from this usb",
            "copy the project from this usb", "copy project from usb", "make this folder a project",
            "make this folder into a project",
        }
        project_selection = None
        if not project_import:
            match = re.match(
                r"^(?:import|add|copy)\s+(?:the\s+|this\s+)?project\s+(.+?)\s+"
                r"(?:from|off)\s+(?:this\s+|the\s+)?(?:usb|usb drive|drive|removable drive)$",
                normalized,
            )
            if match:
                project_import = True
                project_selection = match.group(1).strip()
        if not project_import:
            match = re.match(
                r"^(?:import|add|copy)\s+(.+?)\s+project\s+"
                r"(?:from|off)\s+(?:this\s+|the\s+)?(?:usb|usb drive|drive|removable drive)$",
                normalized,
            )
            if match:
                project_import = True
                project_selection = match.group(1).strip()

        if project_import:
            if not self.supervisor:
                response = "The supervisor is not responding."
            else:
                self.state = State.RESPONDING
                self.speak("Okay. I'll check the removable drive for a project.")
                self.state = State.THINKING
                try:
                    result = self.supervisor.import_project_from_removable(
                        project_selection,
                        timeout=float(config.PROJECT_IMPORT_REQUEST_TIMEOUT_SECONDS),
                    )
                    reason = str(result.get("reason") or "")
                    if result.get("ok"):
                        slug = str(result.get("slug") or "")
                        name = str(result.get("name") or slug or "the project")
                        try:
                            metadata = self.project_manager.open_project(slug)
                            name = str(metadata.get("name") or name)
                            opened = " The project is open."
                        except Exception:
                            logger.exception("Imported project copied but local project activation failed")
                            opened = " I couldn't open the copied project."
                        count = int(result.get("file_count") or 0)
                        response = f"I copied and verified {count} files for {name}.{opened}"
                        if result.get("preserved_git"):
                            response += " I preserved its existing Git repository and history."
                        if result.get("bemo_bundle"):
                            response += " I restored its Bemo project memory and facts too."
                        try:
                            self._import_project_talk(slug)
                        except (OSError, ValueError, sqlite3.DatabaseError):
                            logger.exception("Project files imported, but its conversation is still pending")
                            response += " I couldn't restore the chat yet. Reopen the project to retry the chat import."
                    elif reason == "no-removable-drive":
                        response = "I can't find a readable removable drive."
                    elif reason == "no-project-candidates":
                        response = "I found the removable drive, but I couldn't find a project folder on it."
                    elif reason == "source-manifest-invalid":
                        response = "That Bemo project export failed its checksum verification, so I did not import it."
                    elif reason == "import-busy":
                        response = "A project import is already running."
                    elif reason in {"multiple-candidates", "selection-not-found"}:
                        candidates = result.get("candidates") or []
                        names = [str(item.get("name") or item.get("source_name") or "project") for item in candidates[:5]]
                        if reason == "selection-not-found" and not names:
                            response = "I couldn't find that project on the removable drive."
                        elif names:
                            response = (
                                "I found " + ", ".join(names) + ". "
                                f"Say Hey Bemo, import project {names[0]} from USB, or use the other project name."
                            )
                        else:
                            response = "I found more than one project. Tell me which project name to import from USB."
                    else:
                        response = str(result.get("error") or "I couldn't import that project.")
                except SupervisorError:
                    response = "The supervisor is not responding."
                except Exception:
                    logger.exception("Project import command failed")
                    response = "I couldn't import that project."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        project_file_import = normalized in {
            "import files into current project", "import files into this project",
            "import files from usb into current project", "import files from usb into this project",
            "add files from usb to this project", "add the files from this usb to this project",
            "copy files from usb into project", "copy files from usb into this project",
            "bring files from usb into this project", "add these files to this project",
        }
        if not project_file_import:
            project_file_import = re.match(
                r"^(?:import|add|copy|bring)\s+(?:the\s+|these\s+)?files"
                r"(?:\s+(?:from|off)\s+(?:this\s+|the\s+)?(?:usb|usb drive|drive|removable drive))?"
                r"\s+(?:into|to)\s+(?:the\s+|this\s+|current\s+)?project$",
                normalized,
            ) is not None

        if project_file_import:
            slug = self.project_manager.active_slug
            if not slug:
                response = "No project is active."
            elif not self.supervisor:
                response = "The supervisor is not responding."
            else:
                self.state = State.RESPONDING
                self.speak("Okay. I'll copy and verify the removable-drive files into this project.")
                self.state = State.THINKING
                try:
                    result = self.supervisor.import_files_into_project_from_removable(
                        slug,
                        timeout=float(config.PROJECT_IMPORT_REQUEST_TIMEOUT_SECONDS),
                    )
                    reason = str(result.get("reason") or "")
                    if reason == "no-removable-drive":
                        response = "I can't find a readable removable drive."
                    elif reason == "import-busy":
                        response = "A project import is already running."
                    elif reason == "no-active-project":
                        response = "I couldn't match the active project."
                    else:
                        imported = int(result.get("imported_count") or 0)
                        duplicates = int(result.get("duplicate_count") or 0)
                        collisions = int(result.get("collision_count") or 0)
                        errors = int(result.get("error_count") or 0)
                        try:
                            self.project_manager.index_project(now=True)  # the import already re-read everything
                        except Exception:
                            logger.exception("Could not refresh local project index after USB file import")
                        parts = [f"imported {imported} file{'s' if imported != 1 else ''}"]
                        if duplicates:
                            parts.append(f"skipped {duplicates} duplicate{'s' if duplicates != 1 else ''}")
                        if collisions:
                            parts.append(f"kept {collisions} name collision{'s' if collisions != 1 else ''} without overwriting")
                        if errors:
                            parts.append(f"{errors} failed")
                        response = "Project file import finished: " + ", ".join(parts) + "."
                        names = [str(n) for n in result.get("imported_files") or []]
                        if names:
                            # Said by BMO, and kept word for word in the conversation for "what were they?"
                            # (live 2026-10-23 the brain answered that with a file that wasn't imported).
                            spoken = response.rstrip(".") + ": " + self._describe_files(names) + "."
                            listed = (f"{response} The files: {', '.join(names[:40])}"
                                      + (f" and {len(names) - 40} more." if len(names) > 40 else "."))
                            self.state = State.RESPONDING
                            self.speak(spoken)
                            self._archive_local_exchange(command, listed)
                            return True
                except SupervisorError:
                    response = "The supervisor is not responding."
                except Exception:
                    logger.exception("Project file import command failed")
                    response = "I couldn't import the project files."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # From a template (2026-12-12): "new firmware project called Kiln Timer".
        templated = re.match(r"^(?:create|new|make|start)(?: a| an)?(?: new)? (?P<kind>[a-z0-9 ]+?) project[\s,:]+"
                             r"(?:(?:called|named|titled)[\s,:]+)?(?P<name>.+)$", put_right(command), re.I)
        if templated:
            from systems import project_templates
            root = Path(config.DATA_ROOT) / "templates"
            template = project_templates.which(templated.group("kind"), root)
            name = re.sub(r"[\s.!?,]+$", "", templated.group("name")).strip()
            if template and name and not self.project_manager.resolve_project(name):
                self._compact_before_closing()
                metadata = self.project_manager.create_project(name)
                written = project_templates.apply(template, self.project_manager.active_workspace, metadata["name"], root)
                self.project_manager.index_project(metadata["slug"], now=True)
                self._follow_project()
                response = (f"Created and opened {metadata['name']}, from the {template} template: "
                            f"{len(written)} starter file{'s' if len(written) != 1 else ''}.")
                self.state = State.RESPONDING
                self.speak(response)
                self._archive_local_exchange(command, response)
                return True
        if re.fullmatch(r"(?:create|new|make|start)(?: me)?(?: a| an)?(?: new)? project\W*", command.strip(), re.I):
            # No name said (hunt 2026-12-16: "start a new project" went to Main).
            return self._say_local(command, "What should I call it? Say, create project, and then its name.")
        # "New project called Bench Scratch" was named "called Bench Scratch" (live 2026-12-10 and 12-12).
        create_match = re.match(r"^(?:create|new|make|start)(?: a| an)?(?: new)? project[\s,:]+(?:(?:called|named|"
                                r"titled)[\s,:]+)?(.+)$", command, re.I)
        if create_match:
            name = re.sub(r"[\s.!?,]+$", "", create_match.group(1)).strip()  # live 2026-10-23: "Garden."
            try:
                if (self.project_manager.resolve_project(name) or "") != self.project_manager.active_slug:
                    self._compact_before_closing()  # the project being left, if its chat is big (2026-12-10)
                if self.project_manager.resolve_project(name):
                    # Said twice (live 2026-10-23 that made "garden-2"): the one there is opened instead.
                    metadata = self.project_manager.open_project(name)
                    response = f"{metadata['name']} is already a project, so I opened it."
                else:
                    metadata = self.project_manager.create_project(name)
                    response = f"Created and opened {metadata['name']}."
                self._follow_project()
                self._show_projects()  # project mode, always (the owner, voice test 2026-12-13)
            except Exception:
                logger.exception("Could not create project")
                response = "I couldn't create that project."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        open_match = re.match(
            r"^(?:open|load|switch to|switch project to) project\s+(.+)$",
            command,
            re.I,
        )
        if not open_match:
            open_match = re.match(r"^(?:open|load)\s+(.+?)\s+project$", command, re.I)
        if open_match:
            target = open_match.group(1).strip()
            target = self.project_manager.find_project(target) or target  # Whisper's version of its name
            try:
                if (self.project_manager.resolve_project(target) or "") != self.project_manager.active_slug:
                    self._compact_before_closing()  # the project being left, if its chat is big (2026-12-10)
                metadata = self.project_manager.open_project(target)
                response = f"Opened {metadata['name']}."
                self._follow_project()
                # Project mode, always: from his face it opened the project and left the face up (voice test 2026-12-13).
                self._show_projects()
            except KeyError:
                response = "I couldn't find that project."
            except Exception:
                logger.exception("Could not open project")
                response = "I couldn't open that project."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"close project", "unload project", "close the project", "close this project", "close my project",
                          "close the current project", "exit the project", "leave the project", "leave this project"}:
            self._compact_before_closing()  # a big project chat is tidied up first (2026-12-10)
            self.project_manager.close_project()
            self._follow_project()
            response = "Project closed."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"reindex project", "refresh project index"}:
            if not self.project_manager.active_slug:
                response = "No project is active."
            else:
                try:
                    result = self.project_manager.index_project(force=True)
                    response = f"Project index refreshed. {result.get('files', 0)} files checked."
                except Exception:
                    logger.exception("Project reindex failed")
                    response = "I couldn't refresh the project index."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "snapshot project",
            "save project snapshot",
            "save a project snapshot",
            "take a snapshot", "save a snapshot", "make a snapshot", "take a project snapshot", "snapshot the project",
            "take a snapshot of the project", "save the project", "save this project", "save project",
        }:
            if not self.project_manager.active_slug:
                response = "No project is active."
            else:
                result = self.project_manager.snapshot("Manual Bemo snapshot")
                if result.get("ok") and result.get("committed"):
                    response = "Project snapshot saved."
                elif result.get("ok"):
                    response = "Project is already safely snapshotted."
                else:
                    response = "I couldn't save the Git snapshot."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # "Undo last BMO change", as BMO says it and Whisper writes it, and plainer ways (2026-12-15: only "bemo" worked).
        if re.fullmatch(r"(?:please )?undo(?: (?:that|it|this|what you did|the change|(?:the |your )?last change|"
                        r"(?:the )?last (?:bemo|bmo|beemo|b m o|project) change|your last (?:bemo|bmo) change))?(?: please)?",
                        normalized):
            if not self.project_manager.active_slug:
                response = "No project is active."
            else:
                result = self.project_manager.undo_last_bemo_change()
                response = (
                    "I reverted my last project change."
                    if result.get("ok")
                    else "I couldn't safely identify a Bemo change to undo."
                )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # Deterministic selected-file/folder export. Explicit names are resolved
        # only inside the active project workspace. Generic forms such as
        # "export files to USB" use task-selected project assets when available;
        # otherwise Bemo asks for a file/folder name instead of guessing.
        export_selector = None
        generic_project_file_export = normalized in {
            "export files to usb", "export files to the usb", "export files to usb drive",
            "copy these files to usb", "copy these files to the usb", "copy these files to usb drive",
            "put this file on usb", "put this file on the usb", "put this file on usb drive",
            "put this file on removable drive", "put this file on the removable drive",
            "export current file to usb", "export the current file to usb",
            "export current file to removable drive", "export the current file to removable drive",
            "copy this folder to usb", "copy this folder to the usb", "copy this folder to usb drive",
            "copy this folder to removable drive", "copy this folder to the removable drive",
        }
        if not generic_project_file_export:
            export_match = re.match(
                r"^(?:export|copy)\s+(.+?)\s+to\s+(?:the\s+)?(?:usb|usb drive|removable drive|drive)$",
                normalized,
                re.I,
            )
            if export_match and re.fullmatch(r"(?:the |this |my |the current |the active )?project", export_match.group(1)):
                export_match = None  # the whole project: the project export below (2026-12-15)
            if not export_match:
                export_match = re.match(
                    r"^put\s+(.+?)\s+on\s+(?:the\s+)?(?:usb|usb drive|removable drive|drive)$",
                    normalized,
                    re.I,
                )
            if export_match:
                export_selector = export_match.group(1).strip()
                # Whole-project export has its own richer bundle workflow below.
                if export_selector in {"project", "active project", "current project", "the project"}:
                    export_selector = None
                else:
                    export_selector = re.sub(r"^(?:the\s+)?(?:file|folder)\s+", "", export_selector, flags=re.I).strip()

        if generic_project_file_export or export_selector:
            slug = self.project_manager.active_slug
            if not slug:
                response = "No project is active."
            elif not self.supervisor:
                response = "The supervisor is not responding."
            else:
                selectors = []
                if export_selector:
                    selectors = [export_selector]
                else:
                    workspace = self.project_manager.active_workspace
                    task = self.task_ledger.active_task() if config.ENABLE_TASK_LEDGER else None
                    for item in (task or {}).get("selected_assets", []) or []:
                        if not isinstance(item, dict) or not item.get("path") or not workspace:
                            continue
                        try:
                            path = Path(str(item["path"])).expanduser().resolve()
                            rel = path.relative_to(workspace.resolve())
                        except (OSError, ValueError):
                            continue
                        if ".git" not in rel.parts:
                            selectors.append(rel.as_posix())
                    # Preserve order while removing duplicates.
                    selectors = list(dict.fromkeys(selectors))

                if not selectors:
                    response = "Tell me the project file or folder name to export, for example: Hey Bemo, export FinalEyeCup.step to USB."
                else:
                    self.state = State.RESPONDING
                    self.speak("Okay. I'll copy and verify that on the removable drive.")
                    self.state = State.THINKING
                    try:
                        result = self.supervisor.export_project_items_to_removable(
                            slug,
                            selectors,
                            timeout=float(config.PROJECT_FILE_EXPORT_REQUEST_TIMEOUT_SECONDS),
                        )
                        reason = str(result.get("reason") or "")
                        if result.get("ok"):
                            new_count = int(result.get("new_export_count") or 0)
                            duplicates = int(result.get("duplicate_count") or 0)
                            collisions = int(result.get("collision_count") or 0)
                            parts = [f"exported and verified {new_count} item{'s' if new_count != 1 else ''}"]
                            if duplicates:
                                parts.append(f"{duplicates} already matched the USB copy")
                            if collisions:
                                parts.append(f"kept {collisions} name collision{'s' if collisions != 1 else ''} without overwriting")
                            response = "USB file export finished: " + ", ".join(parts) + "."
                        elif reason == "no-removable-drive":
                            response = "I can't find a writable removable drive."
                        elif reason == "no-active-project":
                            response = "No project is active."
                        elif reason == "export-busy":
                            response = "A project import or export is already running."
                        elif reason == "symlink-not-supported":
                            response = "That selection contains a symbolic link, so I did not export it automatically."
                        elif reason == "selection-error":
                            unresolved = result.get("unresolved") or []
                            first = unresolved[0] if unresolved else {}
                            why = str(first.get("reason") or "")
                            matches = first.get("matches") or []
                            if why == "multiple-matches" and matches:
                                response = "That name matches more than one project item: " + ", ".join(str(x) for x in matches[:5]) + ". Say the project-relative path you want."
                            elif why == "outside-project":
                                response = "That deterministic export command only exports files from the active project workspace."
                            else:
                                response = "I couldn't find that file or folder in the active project."
                        elif reason == "verification-failed":
                            response = "The copy failed verification, so I did not call the export complete."
                        else:
                            response = str(result.get("error") or "I couldn't export those project files.")
                    except SupervisorError:
                        response = "The supervisor is not responding."
                    except Exception:
                        logger.exception("Project file export command failed")
                        response = "I couldn't export those project files."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # "Save project" isn't an export (re-check 2026-12-15): copy and save only with the drive named.
        export_project = (re.fullmatch(r"export (?:the |this |my |the current |the active )?project"
                                       r"(?: to (?:the |a |my )?(?:usb|usb drive|usb stick|drive|removable drive))?", normalized)
                          or re.fullmatch(r"(?:copy|save) (?:the |this |my |the current )?project to (?:the |a |my )?"
                                          r"(?:usb|usb drive|usb stick|drive|removable drive)", normalized))
        if export_project or normalized == "export active project":
            if not self.project_manager.active_slug:
                response = "No project is active."
            else:
                self.state = State.THINKING
                try:
                    result = self.project_manager.export_active_project(self._project_talk_for_export())
                    if result.get("ok"):
                        response = "Project exported and verified on the removable drive."
                    elif result.get("reason") == "no-removable-drive":
                        response = "I can't find a writable removable drive."
                    else:
                        response = "The project export failed verification."
                except Exception:
                    logger.exception("Project export failed")
                    response = "I couldn't export the project."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        remember_match = re.match(
            r"^(?:remember for (?:this|the) project|project note)\s+(.+)$",
            command,
            re.I,
        )
        if remember_match:
            if not self.project_manager.active_slug:
                response = "No project is active."
            else:
                try:
                    self.project_manager.append_project_note(remember_match.group(1).strip())
                    response = "I saved that in the project memory."
                except Exception:
                    logger.exception("Could not save project note")
                    response = "I couldn't save that project note."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "what do you remember about this project",
            "what do you remember about the project",
            "what do you remember for this project",
            "what did i ask you to remember",
            "what did i tell you to remember",
            "read the project notes",
            "read me the project notes",
            "project notes",
            "project memory",
        }:
            # BMO reads the notes himself, word for word (2026-10-23: a brain answered with a guess).
            pm = self.project_manager
            if not pm.active_slug:
                response = "No project is open. Say Hey BMO, open project, and its name."
            else:
                name = pm._read_metadata(pm.active_slug).get("name") or pm.active_slug
                notes = [n.rstrip(".") for n in pm.remembered_notes()]
                if not notes:
                    response = (f"I don't have any notes for {name} yet. Say Hey BMO, remember for this project, "
                                "and then the note.")
                else:
                    shown = notes[:8]
                    more = f" And {len(notes) - 8} more." if len(notes) > 8 else ""
                    response = f"For {name}, I remember: " + "; ".join(shown) + "." + more
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        return False

    def _resumable_task(self):
        slug = self.project_manager.active_slug
        task = self.task_ledger.active_task()
        if task and (not slug or task.get("project_slug") == slug):
            return task
        return self.task_ledger.latest_incomplete(project_slug=slug) or task

    def _project_context_wanted(self, user_input):
        """The open project's notes go to the main brain only when the request is about the project, or carries on
        from a turn that was (live 2026-11-01: "what's the capital of Australia?" got the cup's wall thickness, and
        every plain question spent seconds re-reading the notes). The specialists always get them: it's their work."""
        if self.active_profile_name != config.MAIN_MODEL_PROFILE or getattr(self, "_plan_step", None):
            return True
        text = str(user_input or "")
        wanted = bool(PROJECT.search(text) or PROJECT_FILE_QUESTION.search(text)
                      or self.project_manager.about_project(text)
                      or (self._last_turn_project and self._CARRIES_ON.search(text)))
        self._last_turn_project = wanted
        return wanted

    @staticmethod
    def _project_tool_schemas():
        return [
            {
                "type": "function",
                "function": {
                    "name": "list_project_files",
                    "description": "List files inside the active project workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "subpath": {"type": "string", "description": "Optional relative subdirectory."}
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_project_file",
                    "description": ("Read a line range in the active project. For an absolute path outside it, "
                                    "use computer_control read_text with start_line and max_lines."),
                    "parameters": {
                        "type": "object",
                        "required": ["path"],
                        "properties": {
                            "path": {"type": "string"},
                            "start_line": {"type": "integer", "minimum": 1},
                            "end_line": {"type": "integer", "minimum": 1},
                            "start_column": {"type": "integer", "minimum": 1,
                                             "description": "One-based character offset within the first line."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_project",
                    "description": "Search indexed active-project source text for relevant code or notes.",
                    "parameters": {
                        "type": "object",
                        "required": ["query"],
                        "properties": {"query": {"type": "string"}},
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_project_file",
                    "description": "Atomically create or replace a UTF-8 text file inside the active project.",
                    "parameters": {
                        "type": "object",
                        "required": ["path", "content"],
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "replace_project_text",
                    "description": "Replace exact text in an existing project file after reading it.",
                    "parameters": {
                        "type": "object",
                        "required": ["path", "old_text", "new_text"],
                        "properties": {
                            "path": {"type": "string"},
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"},
                            "count": {"type": "integer", "minimum": 1, "maximum": 20},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "replace_project_lines",
                    "description": ("Replace lines start_line to end_line of a project file (numbered as read_project_file "
                                    "shows them) with new_text, so old code isn't typed out again. first_line is the "
                                    "current text of start_line, as a check. Use it for large changes; empty new_text "
                                    "deletes the lines."),
                    "parameters": {
                        "type": "object",
                        "required": ["path", "start_line", "end_line", "first_line", "new_text"],
                        "properties": {
                            "path": {"type": "string"},
                            "start_line": {"type": "integer", "minimum": 1},
                            "end_line": {"type": "integer", "minimum": 1},
                            "first_line": {"type": "string"},
                            "new_text": {"type": "string"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "show_project_diff",
                    "description": "Show the current uncommitted Git diff for the active project.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_project_check",
                    "description": ("Run a predefined project check or build, never an arbitrary shell command. "
                                    "python-gui-smoke starts each Tkinter or Qt app on a hidden screen and presses every "
                                    "button once. python-unittest discovers and runs standard-library Python tests; "
                                    "pattern runs one test file, such as test_protocol.py. python-import imports each of "
                                    "the project's own modules inside the project. python-libraries lists the libraries "
                                    "installed in the Python the checks use. "
                                    "java-test runs a Maven project's tests when it has a pom.xml; otherwise it compiles every "
                                    ".java file and runs each class whose name ends in Test or Tests through its main method, "
                                    "so JUnit needs a pom.xml. "
                                    "python-package builds the saved Python entry point into a standalone "
                                    "Linux executable named name, starts it on a hidden screen for 10 seconds, and returns "
                                    "its path. Include any dynamic asset files in data."),
                    "parameters": {
                        "type": "object",
                        "required": ["kind"],
                        "properties": {
                            "kind": {
                                "type": "string",
                                "enum": ["python-compile", "python-unittest", "python-import", "python-libraries",
                                         "python-gui-smoke", "python-package", "pytest", "npm-test", "cargo-test",
                                         "go-test", "java-test"],
                            },
                            "pattern": {"type": "string", "description": "One test file for python-unittest."},
                            "name": {"type": "string", "description": "The executable's name for python-package."},
                            "path": {"type": "string", "description": "Saved Python entry point for python-package."},
                            "data": {"type": "array", "items": {"type": "string"},
                                     "description": "Extra files to bundle for python-package, relative to the entry point."},
                        },
                    },
                },
            },
        ]

    def _execute_project_tool(self, name, arguments):
        pm = self.project_manager
        try:
            if name == "list_project_files":
                return pm.list_workspace_files(arguments.get("subpath", ""))
            if name == "read_project_file":
                path = self._moved_name(arguments["path"])
                if pm.outside_workspace(path):
                    return ("Tool error: that file is outside the active project. Read its absolute path with "
                            "computer_control(action='read_text', args={path, start_line, max_lines}).")
                start = int(arguments.get("start_line", 1))
                return pm.read_workspace_file(
                    path,
                    start,
                    int(arguments.get("end_line", start + 239)),
                    max_chars=int(config.MODEL_TOOL_RESULT_CHAR_BUDGET),
                    start_column=int(arguments.get("start_column", 1)),
                )
            if name == "search_project":
                return pm.search_workspace_text(arguments["query"])
            if name == "write_project_file":
                raw = arguments["path"]
                path, moved = self._into_project(raw)
                if moved:
                    from systems.code_blocks import versioned_destination
                    path, _ = versioned_destination(path, arguments["content"], pm._safe_workspace_path)
                result = pm.write_workspace_file(path, arguments["content"])
                self._project_tool_wrote = True
                return result + (self._record_moved_file(raw, path) if moved else "")
            if name == "replace_project_text":
                raw = arguments["path"]
                path = self._moved_name(raw)
                moved = False
                if path == raw and pm.outside_workspace(raw):
                    if arguments["old_text"]:
                        raise ValueError("Use the project-relative path of the file to edit.")
                    path, moved = self._into_project(raw)
                if not arguments["old_text"] and not pm._safe_workspace_path(path, writing=True).exists():
                    result = pm.write_workspace_file(path, arguments["new_text"])
                elif not arguments["old_text"]:
                    raise ValueError(f"That file already exists: to replace all of it, use {self._whole_file_tool()} "
                                     "with its path; to change part, use replace_project_lines or give the exact "
                                     "old_text.")
                else:
                    result = pm.replace_workspace_text(path, arguments["old_text"], arguments["new_text"],
                                                       int(arguments.get("count", 1)))
                self._project_tool_wrote = True
                return result + (self._record_moved_file(raw, path) if moved else "")
            if name == "replace_project_lines":
                path = self._moved_name(arguments["path"])
                if pm.outside_workspace(path):
                    raise ValueError("Use the project-relative path of the file to edit.")
                result = pm.replace_workspace_lines(path, int(arguments["start_line"]), int(arguments["end_line"]),
                                                    str(arguments.get("first_line", "")), str(arguments.get("new_text", "")))
                self._project_tool_wrote = True
                return result
            if name == "show_project_diff":
                return pm.git_diff()
            if name == "run_project_check":
                kind = str(arguments.get("kind", ""))
                if kind == "python-package":
                    return self._build_project_executable(arguments.get("path", ""), arguments.get("data", ()),
                                                          name=str(arguments.get("name") or ""))
                if not self._project_check_approved(kind):
                    return ("Not run: the owner didn't approve running the project's code this time. The files are "
                            "saved; the check runs when they ask for it.")
                timeout = config.PROJECT_TOOL_CHECK_TIMEOUT_SECONDS
                if re.sub(r"[^a-z0-9]+", "-", kind.lower()).strip("-") in {"python-unittest", "pytest"}:
                    timeout = int(getattr(config, "PROJECT_TEST_TIMEOUT_SECONDS", timeout))  # integration tests need longer
                if re.sub(r"[^a-z0-9]+", "-", kind.lower()).strip("-") == "python-gui-smoke":
                    apps = pm.gui_smoke_apps(pm.active_slug)
                    report = pm.run_project_check(kind, timeout, apps=apps)
                    if report.startswith("exit="):
                        self._gui_checked = {**getattr(self, "_gui_checked", {}), **apps}
                    return report + self._missing_module_note(report, pm.active_workspace)
                one = str(arguments.get("pattern") or "")
                report = pm.run_project_check(kind, timeout, **({"pattern": one} if one else {}))
                return report + self._missing_module_note(report, pm.active_workspace)
            return f"Unknown project tool: {name}"
        except FileNotFoundError as exc:
            # "Tool error: FileNotFoundError: tests" left Heavy guessing (live 2026-12-14): say what it means.
            logger.info("Project tool {}: {} isn't in the project", name, exc)
            return (f"Not found: there's no {exc} in the project. list_project_files shows what's there; "
                    f"{self._whole_file_tool()} makes a new file (its folders too).")
        except ValueError as exc:  # an edit that didn't match, a line that isn't there: the brain's to fix, not a crash
            logger.info("Project tool {} refused: {}", name, type(exc).__name__)
            return f"Tool error: {type(exc).__name__}: {exc}"
        except Exception as exc:
            logger.exception("Project tool {} failed", name)
            return f"Tool error: {type(exc).__name__}: {exc}"

    @staticmethod
    def _missing_module_note(report, workspace=None):
        """A check that failed on a library BMO's own Python doesn't have says so plainly (2026-12-15: checks run on BMO's
        Python, which has no websockets or pytest, so a WebSocket relay's tests can only fail that way)."""
        missing = sorted(set(re.findall(r"\bNo module named '?([A-Za-z0-9_]+)\b", str(report))))
        missing = [m for m in missing if m not in {"__main__"}]
        if workspace is not None:
            # His own module (protocol.py, a package folder): an import path problem, not a library to install.
            ours = [m for m in missing if any(Path(workspace).rglob(f"{m}.py")) or any(
                p.is_dir() for p in Path(workspace).rglob(m) if ".git" not in p.parts)]
            missing = [m for m in missing if m not in ours]
            if ours and not missing:
                names = ", ".join(ours)
                return (f"\n[{names} is your own module in this project, not a library: the check couldn't import it "
                        "from where the tests run. Fix the import path (or the test's location) and run the check again.]")
        if not missing:
            return ""
        names = ", ".join(missing)
        return (f"\n[{names} isn't installed in the Python the checks run on, and you can't install it yourself. Don't "
                f"retry or rewrite for it: list it in requirements.txt, say in your summary that the owner must install "
                f"it (pip install {' '.join(missing)}), and test everything you can with the standard library.]")

    def _build_project_executable(self, path, data=(), *, name=""):
        pm = self.project_manager
        if not pm.active_slug:
            return "Open the project containing the Python file first."
        if not str(path or "").strip().lower().endswith(".py"):
            return "Choose a saved .py file in the open project."
        if not isinstance(data, (list, tuple)) or not all(isinstance(item, str) for item in data):
            return "List the extra resource files as paths relative to the Python script."
        try:
            path = pm._safe_workspace_path(self._moved_name(path), must_exist=True, writing=True)
        except (OSError, ValueError) as exc:
            return f"I couldn't find that Python file in this project. {exc}"
        if not path.is_file():
            return "Choose a saved .py file in the open project."
        if self._project_package_declined or not self._project_check_approved("python-package"):
            self._project_package_declined = True
            return "Not run: the executable build was not approved. The Python source is saved."
        try:
            digest = _sha256(path)
        except OSError as exc:
            return f"I couldn't read the Python source. {exc}"
        try:
            options = {"data": data} if data else {}
            name = name or getattr(self, "_project_package_names", {}).get(str(path), "")
            if name:
                options["name"] = name
                self.__dict__.setdefault("_project_package_names", {})[str(path)] = name
            # Ten minutes (2026-12-15): a PySide6 app takes several to collect and pack; three cut it off.
            report = pm.run_project_check("python-package", int(getattr(config, "PROJECT_PACKAGE_TIMEOUT_SECONDS", 600)),
                                          path=str(path), **options)
        except (OSError, ValueError) as exc:
            report = f"Executable build failed. {exc}"
        self._project_package_results = {**getattr(self, "_project_package_results", {}),
                                         str(path): (report, digest, tuple(data))}
        return report

    @staticmethod
    def _wants_project_executable(request):
        for line in re.split(r"[.!?](?:\s+|$)|\n", str(request)):
            asked = (re.search(r"\b(?:build|building|built|package|packaged|packaging|bundle|turn|make|compile|create)\b.{0,90}\bexecutable\b",
                               line, re.I)
                     or re.search(r"\bexecutable\b.{0,60}\b(?:python-package|pyinstaller)\b", line, re.I)
                     or re.search(r"\bpython-package\b", line, re.I))
            if asked and not re.search(r"\b(?:don't|do not|never|without)\b", line, re.I):
                return True
        return False

    def _into_project(self, path):
        """A file a brain names by a path outside the open project goes in the project under its own name, where
        undo covers it, instead of being refused (coding benchmark 2026-12-12: both brains lost work to a path slip).
        (path to use, a note for the brain)."""
        text = str(path or "").strip()
        if not self.project_manager.outside_workspace(text) or self._owner_named_place(Path(text).expanduser()):
            # In the project (or refused there, like its .git folder), or a place the owner asked for (a computer action
            # writes there, with its own checks and OK): as it is.
            return text, ""
        name = self._place_in_project(Path(text).expanduser())
        if not name:
            return text, ""
        return name, self._moved_tool_note(name)

    def _record_moved_file(self, raw, destination):
        self._note_owner_wall()
        if not hasattr(self, "_moved_paths"):
            self._moved_paths = {}
        self._moved_paths[str(Path(raw).expanduser())] = destination
        if not hasattr(self, "_moved_into_project"):
            self._moved_into_project = []
        if destination not in self._moved_into_project:
            self._moved_into_project.append(destination)
        return self._moved_tool_note(destination)

    def _place_in_project(self, path):
        """Where a file a brain named outside the project goes in it: its folders kept when the project has them
        ("/elsewhere/src/app.py" -> "src/app.py" beside the project's src/), or from the project's own name on
        ("/old/Garden/notes/a.txt" -> "notes/a.txt"); else just its name. '' when it has none."""
        from systems.code_blocks import safe_relative
        pm = self.project_manager
        parts = [p for p in Path(path).parts if p != "/"]
        if not parts:
            return ""
        names = {pm.active_slug.lower(), str(pm._read_metadata(pm.active_slug).get("name") or "").strip().lower()}
        for i in range(len(parts) - 2, -1, -1):  # the project's own folder in the path
            if parts[i].lower() in names:
                kept = safe_relative("/".join(parts[i + 1:]))
                if kept:
                    return kept
        workspace = pm._workspace(pm.active_slug)
        for i in range(max(0, len(parts) - 4), len(parts) - 1):  # the deepest folders the project already has
            folder = "/".join(parts[i:-1])
            if safe_relative(folder) and (workspace / folder).is_dir():
                return safe_relative("/".join(parts[i:])) or ""
        return safe_relative(parts[-1]) or ""

    def _queue_job_continuation(self, unfinished):
        if not (getattr(self, "active_profile_name", None) and self.active_profile.get("project_tools")
                and self._project_mode()) or self._turn_cancelled() or getattr(self, "_turn_abort_reason", None):
            return
        pm = self.project_manager
        # This turn's own work: both lists start empty each turn (the work log takes the written files).
        progress = len(getattr(pm, "written", ()) or ()) + len(getattr(self, "_project_check_evidence", []) or [])
        state = getattr(self, "_keep_going", None) or {"count": 0, "progress": None}
        stopped = ""
        if state["count"] and not progress:
            stopped = "the last turn saved nothing and ran no checks"
        elif state["count"] >= int(getattr(config, "KEEP_GOING_TURNS", 6)):
            stopped = f"{state['count']} turns in a row already"
        if stopped:
            logger.info("JOB not continued: {}", stopped)
            # Said, not only logged (2026-12-15), and "keep going" carries the same job on (_handle_one_request).
            self._job_waiting = unfinished
            try:
                self.speak(self.JOB_PAUSED)
            except Exception:  # the job's end isn't held up by the voice
                logger.warning("JOB paused, but saying so failed")
            return
        self._keep_going = {"count": state["count"] + 1, "progress": progress}
        from systems.typing_box import Typed
        self._typed_inbox().append(Typed(self._keep_going_message(unfinished)))
        logger.info("JOB continues by itself ({} of {})", self._keep_going["count"], getattr(config, "KEEP_GOING_TURNS", 6))

    def _drop_queued_keep_going(self):
        """BMO's own "keep going" queued for the last job, dropped when the owner asks something new (2026-12-16: it
        would have run after the owner's new request, carrying the old job's "still open")."""
        inbox = self._typed_inbox()
        for queued in [x for x in list(inbox) if str(x).startswith(self.KEEP_GOING_MARK)]:
            inbox.remove(queued)

    def _keep_going_message(self, unfinished):
        """BMO's own message that carries a coding job on into its next turn."""
        standing = self._job_standing()
        return (f"{self.KEEP_GOING_MARK}Keep going on the job you were given; it isn't finished. Still open: {unfinished} "
                "Don't start over and don't stop at a plan: finish the remaining files, run the checks with "
                "run_project_check, fix what fails, then give the final summary." + (f"\n\n{standing}" if standing else ""))

    def _job_wants_tests(self, user_input):
        """The job asked for its tests to run (2026-12-16: the question after unchecked code added a round to every one
        of Fast Coding's quick edits). A turn the job carried on into is judged on the owner's request."""
        request = str(user_input or "")
        if request.startswith(getattr(self, "KEEP_GOING_MARK", "\0")):
            request = getattr(self, "_job_request", "") or ""
        return bool(self._PROJECT_VERIFICATION.search(request))

    def _named_files_missing(self, request, workspace):
        """The files the request names that aren't in the project (2026-12-16: the client's tests and requirements.txt
        never existed, and the job was called done; ui.py was deleted along the way). "store.py" is found as
        habit_tracker/store.py, and so is a file moved into a folder. The README has its own sentence."""
        wanted = []
        for found in self._NAMED_FILE.finditer(request):
            named = found.group(1)
            if (named in wanted or Path(named).name.lower().startswith("readme")
                    or self._NOT_WANTED.search(request[max(0, found.start() - 40):found.start()])):
                continue
            wanted.append(named)
        if not wanted:
            return []
        have = set()
        for folder, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if d not in self._GAP_SKIP_DIRS and not d.startswith(".")]
            relative = Path(folder).relative_to(workspace).as_posix()
            have.update(f if relative == "." else f"{relative}/{f}" for f in files)
        return [n for n in wanted if not any(h == n or h.endswith("/" + n) for h in have)]

    def _job_gaps(self, user_input, answer, verification=""):
        """What still keeps a coding job from being done, from BMO's own look at it (2026-12-16: a job was called done
        while main.py held a placeholder and didn't compile, the app check had crashed, the network tests were skipped,
        and his last words were "Let me try a different approach"). '' when nothing does."""
        try:
            if not (self.active_profile.get("project_tools") and self._project_mode()):
                return ""
            pm = self.project_manager
            workspace = pm._workspace(pm.active_slug)
        except Exception:
            noted("chat._job_gaps")
            return ""
        request = str(user_input or "")
        carried_on = request.startswith(getattr(self, "KEEP_GOING_MARK", "\0"))
        if carried_on:
            request = getattr(self, "_job_request", "") or ""
        elif not getattr(pm, "written", None):
            return ""  # nothing made this turn: a question about the project, not a job to carry on
        gaps = []
        names = list(dict.fromkeys(list(getattr(self, "_job_files", []) or []) + list(getattr(pm, "written", ()) or ())))
        broken, notes = [], []
        for name in names:
            path = workspace / name
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if self._BMO_NOTE.search(text.strip()):
                notes.append(name)
            elif name.endswith(".py"):
                try:
                    compile(text, name, "exec")
                except SyntaxError:
                    broken.append(name)
        if notes:
            gaps.append(f"{', '.join(notes[:4])} holds BMO's note instead of real content.")
        if broken:
            gaps.append(f"{', '.join(broken[:4])} doesn't compile.")
        tests = str(verification or "") + "\n" + str(self._last_test_output or "")
        skipped = re.search(r"skipped=(\d+)", tests)
        if skipped and self._PROJECT_VERIFICATION.search(request):
            gaps.append(f"{skipped.group(1)} tests were skipped, so what they cover isn't tested.")
        missing = self._named_files_missing(request, workspace)
        if missing:
            gaps.append(f"{', '.join(missing[:4])} {'isn' if len(missing) == 1 else 'aren'}'t written yet.")
        if (re.search(r"\bREADME\b", request, re.I) and not self._NOT_WANTED.search(request.split("README")[0][-40:])
                and not any((workspace / n).is_file() and (workspace / n).stat().st_size > 0
                            for n in ("README.md", "README.txt", "README"))):
            gaps.append("The README isn't written yet.")
        checks = getattr(self, "_job_checks", None) or {}
        if checks.get("python-gui-smoke", (True, ""))[0] is False:
            gaps.append("The app check found a crash.")
        tail = str(answer or "").strip()[-300:]
        # Not a step only the owner can do (2026-12-16: "I need to write the desktop file to the correct system location"
        # carried the job on for 27 minutes of refused actions): what it needs from them, or a turn that ran into such a
        # wall and checked nothing.
        walled = self._turn_owner_walls and not (getattr(self, "_project_check_evidence", None) or [])
        if self._ANNOUNCES_MORE.search(tail):
            if not (walled or self._NEEDS_OWNER.search(tail)):
                gaps.append("The last answer said there was more to do.")
            elif not self._owner_steps_asked:
                self._owner_steps_asked = True  # once a job: a second time, his answer stands
                gaps.append(self.OWNER_GAP)
        return " ".join(gaps)

    def _code_unchecked(self):
        """Code was saved this turn and no check has passed on the files as they are now."""
        revision = self._code_revision()
        if not revision or not self._project_mode():
            return False
        evidence = getattr(self, "_project_check_evidence", None) or []
        return not any(passed and rev == revision for _kind, passed, rev in evidence)

    def _job_standing(self, at_trim=False):
        """Where the job stands, from BMO's own record, for the turn it carries on into (2026-12-15: that turn started
        with an empty checkpoint and none of the last turn's steps, so Heavy spent 9 minutes reading his files again
        and didn't know which check had failed or why). Files with their length and whether they compile, each check's
        last result with the end of a failure, and the edits that failed. '' when there's nothing to say."""
        pm = self.project_manager
        lines = []
        try:
            workspace = pm._workspace(pm.active_slug)
            names = list(dict.fromkeys(list(getattr(self, "_job_files", []) or []) + list(getattr(pm, "written", ()) or ())))
            files = []
            for name in names[-15:]:
                path = workspace / name
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                count = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
                note = f"{name} ({count} lines"
                if name.endswith(".py"):
                    try:
                        compile(text, name, "exec")
                        note += ", compiles"
                    except SyntaxError as exc:
                        note += f", does NOT compile: {exc.msg} at line {exc.lineno}"
                files.append(note + ")")
            if files:
                lines.append("- Files: " + "; ".join(files))
        except Exception:
            noted("chat._job_standing")
            pass
        checks = getattr(self, "_job_checks", None) or {}
        if checks:
            lines.append("- Last checks: " + "; ".join(
                f"{kind} passed" if passed else f"{kind} FAILED: ...{tail}" for kind, (passed, tail) in checks.items()))
        failed = (getattr(self, "_turn_failed_edits", None) or [])[-4:]
        if failed:
            when = "so far this turn" if at_trim else "last turn"
            lines.append(f"- Edits that failed {when} (nothing changed): " + "; ".join(failed))
        return (self._STANDING + "\n" + "\n".join(lines))[:2400] if lines else ""

    def _saved_python_note(self, name, arguments, reply=""):
        """After a Python file is saved in the project: its length, and whether it compiles, or the exact syntax error.
        Compiling runs none of its code. Live 2026-12-14: Heavy rewrote a 25,000-character file whole three times,
        hearing back only "wrote draw_chat.py"; with the error and its line he can fix that line instead."""
        if not self.active_profile.get("project_tools") or not getattr(self.project_manager, "active_slug", None):
            return ""
        nested = arguments.get("args") if isinstance(arguments.get("args"), dict) else arguments
        saved = re.match(r"wrote (\S+?\.py)\b", str(reply).strip())  # the file really written (a draft can be renamed)
        raw = saved.group(1) if saved else (nested or {}).get("path") or arguments.get("path")
        if not raw or not str(raw).lower().endswith(".py"):
            return ""
        try:
            path = self.project_manager._safe_workspace_path(self._project_write_path(raw) or str(raw))
            text = path.read_text(encoding="utf-8")
            relative = path.relative_to(self.project_manager._workspace(self.project_manager.active_slug)).as_posix()
        except Exception:
            noted("chat._saved_python_note")
            return ""
        lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
        try:
            compile(text, relative, "exec")
        except SyntaxError as exc:
            where = f"line {exc.lineno}" + (f": {exc.text.strip()[:120]}" if exc.text else "")
            # A big file: fixed where it broke, not written out again (2026-12-16: one edit left a 380-line test file
            # not compiling, and he spent 6 minutes writing all 15,000 characters again to change 10).
            fix = (" Fix it there with replace_project_lines; the rest of the file is saved, so there's no need to write "
                   "it all again." if lines >= 100 else "")
            return f"\n[{relative}: {lines} lines. It does NOT compile: {exc.msg} at {where}.{fix}]"
        except Exception:
            noted("chat._saved_python_note")
            return ""
        return f"\n[{relative}: {lines} lines; compiles.]"

    def _project_check_approved(self, kind):
        """Tests and npm scripts run the project's code, including files the brain just wrote without asking
        (new files are saved freely), so a check asks first, like any other program (review 2026-11-24).
        One spoken yes covers the project's checks for PROJECT_CHECK_OK_SECONDS; compiling runs no code."""
        if re.sub(r"[^a-z0-9]+", "-", kind.strip().lower()).strip("-") in {"python-compile", "python-libraries"}:
            return True  # neither runs any of the project's code
        coding = bool(getattr(self, "active_profile_name", None) and self.active_profile.get("project_tools"))
        if coding and self._project_mode():
            # The owner's call (2026-12-15): a coding brain given a job in a project does all of it on his own, checks
            # and builds included, with no spoken OK ("this has been a nightmare"). The checks run in the project.
            return True
        slug = self.project_manager.active_slug
        approved = getattr(self, "_project_check_ok", None)
        if approved and approved["slug"] == slug and time.monotonic() < approved["until"]:
            return True
        name = self.project_manager._read_metadata(slug).get("name") or slug
        if kind == "python-package":
            question = (f"Build the Linux executable in {name}? Building can run project code. "
                        "Type yes, say Hey BMO, yes, or say no.")
        else:
            question = f"I'd like to run the tests in the {name} project. That runs its code. Say Hey BMO, yes, or just say no."
        if not self._confirm_by_voice(question, tag="PROJECT_CHECK_APPROVAL", target=f"{slug}:{kind}",
                                      timeout=float(config.GUI_APPROVAL_TIMEOUT_SECONDS)):
            return False
        self._project_check_ok = {"slug": slug, "until": time.monotonic() + float(config.PROJECT_CHECK_OK_SECONDS)}
        return True

    def _code_revision(self):
        """How many code saves this turn: a check counts for the files as they are until one changes. Notes don't
        (2026-12-15: a README written after the tests, as a last step usually is, made the passing tests not count)."""
        written = getattr(getattr(self, "project_manager", None), "written", ()) or ()
        return sum(1 for path in written if not str(path).lower().endswith(self._NOT_CODE)
                   and Path(str(path)).name not in {"LICENSE", ".gitignore"})

    def _finish_coding_verification(self, request):
        """Use results for this revision only. Run one discoverable Python test suite after saving if needed."""
        pm = self.project_manager
        if str(request).startswith(getattr(self, "KEEP_GOING_MARK", "\0")):
            # BMO's own keep-going message says "run the checks", which read as the owner asking for tests (2026-12-15):
            # a project without tests could never finish. The owner's request decides.
            request = getattr(self, "_job_request", "") or ""
        if not pm.active_slug or not self._PROJECT_VERIFICATION.search(request):
            return "", ""
        writes = self._code_revision()
        checks = {kind: passed for kind, passed, revision in getattr(self, "_project_check_evidence", [])
                  if revision == writes and kind in self._FUNCTIONAL_CHECKS}
        report = ""
        workspace = pm.active_workspace
        if not checks and workspace and any((workspace / pm.unittest_start_directory()).glob("test_*.py")):
            kind = "pytest" if re.search(r"\bpytest\b", request, re.I) else "python-unittest"
            arguments = {"kind": kind}
            output = self._execute_project_tool("run_project_check", arguments)
            self._note_tool_for_work_log("run_project_check", arguments, output)
            from systems.worklog import check_result
            result = check_result(output)
            report = f"[{kind}]\n{output[-3000:]}"
            if result is not None:
                checks[kind] = result
        if not checks:
            return report, "The requested functional checks still need to run on the saved project files."
        if not all(checks.values()):
            return report, "A functional check failed on the current files. The failure still needs to be fixed and retested."
        return report, ""

    def _save_code_blocks(self, request, response):
        """Save the files Coding wrote as code blocks; return a sentence saying where ('' if none).

        Into the open project (with its usual snapshot) or CODE_OUTPUT_DIR.
        Replacing an existing file asks first; without a yes, the new version
        is saved beside it (snake_game_2.py), so nothing is ever lost.
        """
        if not getattr(config, "CODE_SAVE_BLOCKS", True):
            return ""
        from systems.code_blocks import (
            changes_existing, extract_files, platformio_bundle_paths, safe_relative, same_file_content,
            versioned_destination, wants_files,
        )
        offer = self._offer_just_accepted(request)
        if offer:
            request = offer  # "yes" to "Want me to write a snake game?": name and save as that request
        wanted = wants_files(request)
        files = extract_files(response, request)[:10] if wanted else []
        pm = self.project_manager
        if not files:
            # Code asked for and written, with nothing to save it as and no tool that wrote it: said, not left
            # sounding done (2026-12-13).
            from systems.code_blocks import _blocks
            if (wanted and not (getattr(pm, "written", None) or [])
                    and any(block.body.count("\n") >= 3 for block in _blocks(response))):
                return "I couldn't save the code as a file." + self._details_hint()
            return ""
        in_project = bool(getattr(pm, "active_slug", None))
        base = Path(config.CODE_OUTPUT_DIR)

        def target(rel):
            if in_project:
                return pm._safe_workspace_path(rel, must_exist=False, writing=True)
            path = (base / Path(rel).expanduser()).resolve()
            if not path.is_relative_to(base.resolve()):
                raise ValueError("outside the code folder")
            return path

        editing_existing = changes_existing(request)
        if not editing_existing:
            try:
                files = platformio_bundle_paths(files, target)
            except (OSError, ValueError) as exc:
                logger.warning("CODE could not select a firmware directory: {}", type(exc).__name__)
                return "I couldn't save the code as a file." + self._details_hint()
        saved, written, unsaved, moved, outside = [], [], [], [], []
        for item in files:
            rel = item.path
            was_moved = False
            try:
                if rel.startswith(("/", "~")):  # a full path
                    home = pm._workspace(pm.active_slug) if in_project else base
                    try:
                        rel = target(rel).relative_to(home.resolve()).as_posix()
                    except ValueError:
                        # Meant for outside: saved here, where undo covers it (benchmark 2026-12-12: "File:
                        # /home/bemo/task_manager.py" lost a whole program), unless the owner asked for that place.
                        # One refused inside the project (its .git folder) stays refused.
                        full = Path(rel).expanduser()
                        if in_project and not pm.outside_workspace(rel):
                            raise
                        if in_project and self._owner_named_place(full) and self._write_outside(full, item.content):
                            outside.append(full)
                            continue
                        mapped = self._moved_name(item.path) if in_project else item.path
                        if mapped != item.path and mapped in (getattr(pm, "written", None) or []):
                            saved.append(mapped)
                            moved.append(mapped)
                            continue
                        name = self._place_in_project(full) if in_project else safe_relative(full.name)
                        if not name:
                            raise
                        rel = name
                        was_moved = in_project
                path = target(rel)
                if editing_existing and same_file_content(path, item.content):
                    saved.append(rel)
                    if was_moved:
                        moved.append(rel)
                        self._record_moved_file(item.path, rel)
                    continue
                # A coding brain on a job in project mode replaces it without a spoken OK (2026-12-15: it stopped to ask,
                # and with nobody there saved app_2.py beside it); the turn's snapshot keeps the old one for undo.
                on_job = (in_project and getattr(self, "_project_mode", lambda: False)()
                          and bool(self.active_profile.get("project_tools")))
                replace = path.exists() and editing_existing and (on_job or self._confirm_by_voice(
                    f"{rel} already exists. Replace it? Say Hey BMO, yes, or just say no.",
                    tag="CODE_OVERWRITE", target=rel))
                if not replace:
                    named = rel
                    rel, existing = versioned_destination(rel, item.content, target)
                    if existing:
                        saved.append(rel)
                        if was_moved:
                            moved.append(rel)
                            self._record_moved_file(item.path, rel)
                        continue
                    if in_project and named in (getattr(pm, "written", None) or []):
                        # The brain wrote this file with a tool this turn, and its answer shows a different copy: the
                        # tool's stays, with no second copy beside it (voice test 2026-12-13).
                        logger.info("CODE {} was written by a tool this turn; its answer's copy isn't saved", named)
                        saved.append(named)
                        continue
                if in_project:
                    pm.write_workspace_file(rel, item.content)
                else:
                    from systems.projects import _atomic_write_text
                    _atomic_write_text(target(rel), item.content)
                saved.append(rel)
                written.append(rel)
                if was_moved:
                    moved.append(rel)
                    self._record_moved_file(item.path, rel)
                logger.info("CODE saved {} ({} lines) to {}", rel, item.content.count("\n"),
                            "project " + str(pm.active_slug) if in_project else base)
            except (OSError, ValueError) as exc:
                logger.warning("CODE could not save {}: {}", rel, exc)
                unsaved.append(Path(rel).name)
        there = " ".join(self.CODE_SAVED_OUTSIDE.format(name=p.name, folder=str(p.parent).replace(str(Path.home()), "~"))
                         for p in outside)
        if not saved:
            return there or "I couldn't save the code as a file." + self._details_hint()
        if in_project and written:
            try:
                pm.index_project(now=True)  # only what changed (2026-10-31)
                pm.snapshot(f"Bemo: saved {', '.join(written)}")
            except Exception:
                logger.exception("Could not snapshot the project after saving code")
        names = saved[0] if len(saved) == 1 else ", ".join(saved[:-1]) + " and " + saved[-1]
        where = "in the project" if in_project else f"in the {base.name} folder in your home folder"
        paths = []
        for rel in saved:
            try:
                paths.append(str(target(rel)))
            except ValueError:
                pass
        self._remember_saved_code(saved, where, paths)
        note = f"I saved {names} {where}."
        if unsaved:  # some saved, some not: say which weren't
            note = f"I saved {names} {where}, but I couldn't save {' and '.join(unsaved[:3])}."
        if there:
            note = f"{note} {there}"
        moved = [name for name in moved if name in saved]
        if moved:
            rest = [name for name in saved if name not in moved]
            if not rest and not unsaved:
                return f"{self._moved_sentence(moved)} {there}".strip()
            return note + " " + self._moved_sentence(moved)
        return note

    def _code_file_destination(self, payload):
        """Coding's whole-file writes to a temporary, unnamed or top-of-home place go to the code folder.

        Headless bench 2026-10-19: Coding wrote the snake game to /tmp/snake_game.py (gone
        after a reboot, and not where "where's the file?" looks). Paths the owner named
        (home, Desktop, a project) are left alone; the Supervisor still asks before replacing.
        """
        raw = str(payload.get("path") or "").strip()
        if not raw or not getattr(config, "CODE_SAVE_BLOCKS", True):
            return payload
        path = Path(raw).expanduser()
        redirects = getattr(self, "_code_path_redirects", None) or {}
        if raw in redirects or str(path) in redirects:
            # Written before in this turn (write, then correct): the same file again (review 2026-10-19:
            # the correction became snake_game_5.py beside snake_game_4.py).
            moved = dict(payload)
            moved["path"] = redirects.get(raw) or redirects[str(path)]
            return moved
        temporary = (not path.is_absolute() or any(
            path == root or root in path.parents for root in (Path("/tmp"), Path("/var/tmp"), Path("/dev/shm"))))
        # Live 2026-10-19: Coding aimed the game at ~/snake_game.py, where an older test's file was,
        # and the owner was asked to overwrite it. Loose files at the top of home go to the code folder.
        temporary = temporary or (path.is_absolute() and path.parent == Path.home())
        from systems.code_blocks import safe_relative
        name = safe_relative(path.name)
        if not temporary or not name:
            return payload
        moved = dict(payload)
        moved["path"] = str(Path(config.CODE_OUTPUT_DIR).expanduser() / name)
        logger.info("CODE write to {} goes to {} instead", raw, moved["path"])
        redirects = getattr(self, "_code_path_redirects", None)
        if redirects is None:
            redirects = self._code_path_redirects = {}
        redirects[str(path)] = moved["path"]
        redirects[raw] = moved["path"]
        return moved

    def _follow_code_redirects(self, payload):
        """Later actions this turn on a redirected file use where it really went (live 2026-10-19:
        Coding opened its old path, ~/snake_game.py, after the write went to ~/BMO-code)."""
        redirects = getattr(self, "_code_path_redirects", None) or {}
        if not redirects:
            return payload
        moved = dict(payload)
        for key in ("path", "destination", "cwd"):
            if str(moved.get(key, "")) in redirects:
                moved[key] = redirects[str(moved[key])]
        if isinstance(moved.get("argv"), list):
            moved["argv"] = [redirects.get(str(arg), arg) for arg in moved["argv"]]
        return moved

    def _note_written_file(self, result):
        """A finished write_text (straight away or after the owner's OK): remember it and say where.

        Live 2026-10-19: the write needed an OK ("Overwrite existing file"), the confirmed write
        wasn't remembered, and "where's the file?" sent Coding on a 3-minute search.
        """
        if not (isinstance(result, dict) and result.get("ok") and result.get("path") and "bytes" in result):
            return ""
        written = Path(str(result["path"])).expanduser()
        if written.parent == Path(config.CODE_OUTPUT_DIR).expanduser():
            folder = f"in the {written.parent.name} folder in your home folder"
        elif written.parent == Path.home():
            folder = "in your home folder"
        else:
            folder = f"in the {written.parent.name} folder"
        self._remember_saved_code([written.name], folder, [str(written)])
        self._turn_written_note = f"I saved {written.name} {folder}."
        return f"Done. I saved {written.name} {folder}."

    def _remember_saved_code(self, names, where, paths):
        """What BMO saved last, so "where's the file?" is answered from fact, not by the model."""
        self._turn_saved_code_paths = list(paths)
        self._last_saved_code = {"names": list(names), "where": where, "paths": self._turn_saved_code_paths,
                                 "at": time.monotonic()}

    def _strip_coding_self_recommendation(self, text):
        """Remove a trailing referral to the current Coding brain without changing the code."""
        if sum(line.lstrip().startswith("```") for line in text.splitlines()) % 2:
            return text
        return re.sub(
            r"(?:^|(?<=[.!?\n]))\s*(?:[-*]\s+)?\*{0,2}(?:the\s+)?coding brain\s+"
            r"(?:would|will)\s+(?:be (?:best|better)(?: at this)?|do (?:this|it) better)"
            r"\s*[.!?]?\*{0,2}\s*$",
            "", text, flags=re.IGNORECASE,
        ).rstrip()

    def _coding_spoken_text(self, text):
        """Speak a short summary of finished work in whole sentences only."""
        cleaned = re.sub(r"```.*?```", " ", text, flags=re.S)
        cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
        # Drop list items/headings and "File: x.py" lines; they are for the screen, not for speech.
        cleaned = re.sub(r"(?m)^\s*(?:[-*#>]+|\d+[.)])\s.*$", " ", cleaned)
        cleaned = re.sub(r"(?mi)^\s*\W*(?:file(?:name)?|path)\s*:.*$", " ", cleaned)
        cleaned = re.sub(r"(?m)^.*:\s*$", " ", cleaned)  # "This game includes:" introduced a list
        cleaned = self._normalize_spaces(cleaned.replace("**", ""))
        spoken, used = [], 0
        for sentence in complete_sentences(cleaned)[0]:
            if self._UNSPOKEN_SENTENCE.search(sentence.strip()):
                continue
            count = len(sentence.split())
            if spoken and used + count > config.CODING_SPOKEN_MAX_WORDS:
                break
            spoken.append(sentence)
            used += count
        if spoken and used <= config.CODING_SPOKEN_MAX_WORDS * 2:
            return " ".join(spoken)
        return "All done." + self._details_hint()

    def _project_write_path(self, raw):
        """While a project is open, where a new whole file belongs inside it (a path relative to the project), or
        None for a place the owner named outside it. Live 2026-10-23 (project test): Coding wrote the
        garden notes to ~/BMO-code/Garden/notes.txt, outside the project."""
        pm = self.project_manager
        workspace = pm.active_workspace
        raw = str(raw or "").strip()
        if not workspace or not raw:
            return None
        path = Path(raw).expanduser()
        if path.is_absolute():
            path = path.resolve()
            code = Path(config.CODE_OUTPUT_DIR).expanduser().resolve()
            workspace = workspace.resolve()
            if path == workspace or workspace in path.parents:
                path = path.relative_to(workspace)
            elif code in path.parents:
                path = path.relative_to(code)
            elif self._owner_named_place(path):
                return None  # the owner asked for that place: a computer action, with its own checks and OK
            else:
                path = Path(self._place_in_project(path))
        parts = path.parts
        name = str(pm._read_metadata(pm.active_slug).get("name") or "").strip().lower()
        if len(parts) > 1 and parts[0].lower() in {pm.active_slug.lower(), name}:
            path = Path(*parts[1:])  # "Garden/notes.txt" in the Garden project
        return path.as_posix() if path.parts else None

    def _write_into_project(self, relative, content):
        """A new file into the open project; one already there is kept and the new one saved beside it."""
        from systems.code_blocks import versioned_destination
        pm = self.project_manager
        content = str(content)
        relative, existing = versioned_destination(relative, content, lambda rel: pm._safe_workspace_path(rel, writing=True))
        if existing:
            return self._already_saved(relative, content)
        result = pm.write_workspace_file(relative, content)
        self._project_tool_wrote = True
        name = pm._read_metadata(pm.active_slug).get("name") or pm.active_slug
        logger.info("PROJECT file written into the open project: {}", relative)
        return f"{result} in the {name} project (the open project, where its files belong)"

    def _write_project_draft(self, relative, content):
        """Update a draft written this turn, keeping pre-turn files protected."""
        pm = self.project_manager
        drafts = self._turn_drafts
        if drafts is None:
            return self._write_into_project(relative, content)
        target = drafts.get(relative, relative)
        if relative not in drafts and relative in (getattr(self, "_job_files", None) or ()):
            # Written earlier in this job, in a turn it carried on into by itself: still the job's own draft, so it's
            # replaced, not kept with the new one beside it as client_2.py (2026-12-15). The turn's snapshot keeps it.
            drafts[relative] = relative
            if pm._safe_workspace_path(relative, writing=True).exists():
                from systems.code_blocks import same_file_content
                if same_file_content(pm._safe_workspace_path(relative, writing=True), str(content)):
                    return self._already_saved(relative, content)
                self._project_tool_wrote = True
                return pm.write_workspace_file(relative, str(content))
        existing = pm._safe_workspace_path(relative, writing=True)
        if (relative not in drafts and self._turn_snapshot_ok and existing.is_file()
                and self.active_profile.get("project_tools")):
            # Rewritten in a new job (2026-12-15): "fix the client" saved client_2.py beside client.py, and the app and
            # its tests went on using the broken one. The turn's snapshot holds the old version; undo brings it back.
            from systems.code_blocks import same_file_content
            drafts[relative] = relative
            if same_file_content(existing, str(content)):
                return self._already_saved(relative, content)
            self._project_tool_wrote = True
            return (pm.write_workspace_file(relative, str(content))
                    + " (replaced; its earlier version is in the project's history)")
        if relative in drafts and target in pm.written:
            from systems.code_blocks import same_file_content
            if same_file_content(pm._safe_workspace_path(target, writing=True), str(content)):
                return self._already_saved(target, content)
            self._project_tool_wrote = True
            return pm.write_workspace_file(target, str(content))
        previous = len(pm.written)
        result = self._write_into_project(relative, content)
        if len(pm.written) > previous:
            drafts[relative] = pm.written[-1]
        return result

    def _project_file_action(self, action, payload, *, writable=True):
        """A computer action on a file inside the open project, done with the project's own file tools: saved in its
        history and undoable, so no spoken OK (2026-12-12: Coding deleted his first draft with the computer tool and
        waited an hour for a confirm). None for anything else, which goes to the Supervisor as before."""
        pm = self.project_manager
        if action not in self._PROJECT_FILE_ACTIONS or not getattr(pm, "active_slug", None) or not payload.get("path"):
            return None
        try:
            workspace = pm._workspace(pm.active_slug).resolve()
            raw = Path(str(payload["path"])).expanduser()
            if not raw.is_absolute():  # in a project a bare name is the project's: not BMO's own folder, where he runs
                raw = workspace / raw
            relative = raw.resolve().relative_to(workspace).as_posix()
        except (ValueError, OSError):
            return None  # outside the project: the computer's, with its own rules
        if not writable and action != "read_text":
            return "Not done: this brain can only list and read project files."
        if action in ("copy", "move"):
            # Inside the project, with its own tools (2026-12-16): BMO's data folder is guarded, so a move there asked for
            # an OK a job turns down. The turn's snapshot keeps what was there.
            try:
                dest = Path(str(payload.get("destination") or "")).expanduser()
                if not dest.is_absolute():
                    dest = workspace / dest
                if not dest.resolve().is_relative_to(workspace):
                    # 2026-12-16: the reply was Python's own "is not in the subpath of", and he tried other ways.
                    self._note_owner_wall()
                    return (f"Not done: {payload.get('destination')} is outside the project, so nothing was "
                            f"{'copied' if action == 'copy' else 'moved'}. {self.OWNER_STEP}")
                dest_rel = dest.resolve().relative_to(workspace).as_posix()
                source = pm._safe_workspace_path(relative, must_exist=True, writing=action == "move")
                target = pm._safe_workspace_path(dest_rel, writing=True)
                target.parent.mkdir(parents=True, exist_ok=True)
                if action == "copy":
                    shutil.copy2(source, target)
                else:
                    os.replace(source, target)
                pm.written.append(dest_rel)
                pm._last_index_time[pm.active_slug] = 0.0
                self._project_tool_wrote = True
                return f"{'copied' if action == 'copy' else 'moved'} {relative} to {dest_rel}"
            except (ValueError, OSError) as exc:
                return f"Not done: {exc}"
        try:
            if action in ("write_text", "append_text"):
                self._project_tool_wrote = True
                content = str(payload.get("content", ""))
                if action == "append_text" and (workspace / relative).is_file():
                    content = (workspace / relative).read_text(encoding="utf-8") + content
                return pm.write_workspace_file(relative, content)
            if action == "read_text":
                start = int(payload.get("start_line", 1) or 1)
                return pm.read_workspace_file(relative, start, start + int(payload.get("max_lines", 240) or 240) - 1,
                                              max_chars=int(config.MODEL_TOOL_RESULT_CHAR_BUDGET),
                                              start_column=int(payload.get("start_column", 1) or 1))
            if action == "mkdir":
                pm._safe_workspace_path(relative, writing=True).mkdir(parents=True, exist_ok=True)
                return f"made the folder {relative}"
            self._project_tool_wrote = True
            return pm.delete_workspace_file(relative)
        except Exception as exc:
            return f"Not done: {exc}"

    @staticmethod
    def _removed_note(lines, kind):
        """What stands in a step of the chat for text BMO took out of it (2026-12-16: "[36 lines, saved in the file: read
        it back if you need them]" read like content, and Heavy saved it as files' content 71 times one night). Said
        plainly to be BMO's, not the file's; and a save of it is refused (_bmo_note)."""
        what = {"saved": "the file has them", "replaced": "they were replaced in the file",
                "failed": "this call failed, so nothing in the file changed"}[kind]
        return f"(BMO removed these {lines} lines from this step to save room; {what}. This note is not file content.)"

    def _writes_whole_files(self):
        """Whether this brain saves a whole file with write_project_file: on BMO's engine (2026-12-15). The tool was
        taken away when a whole program in one call broke Ollama's parser (2026-10-18); on the engine a file's text goes
        as it is (Qwen's format writes text fields raw, no escaping), where computer_control's fields are escaped as one
        long string, and an 18-minute save of client.py was lost that way in run 4."""
        model = str((getattr(self, "active_profile", None) or {}).get("model") or "")
        return bool(getattr(config, "ENGINE_READY", False) and model in getattr(config, "ENGINE_MODELS", {}))

    def _outside_import_note(self, action, result):
        """A Python import check that failed on the project's own module (2026-12-15): the free check runs outside the
        project, isolated, and only sees installed libraries, so "import draw_chat.client" could never work there."""
        if action != "run" or not isinstance(result, dict) or result.get("ok"):
            return ""
        argv = [str(a) for a in (result.get("argv") or [])]
        missing = re.findall(r"\bNo module named '?([A-Za-z0-9_]+)", str(result.get("stderr") or ""))
        workspace = getattr(getattr(self, "project_manager", None), "active_workspace", None)
        if not (argv and Path(argv[0]).name.startswith("python") and "-c" in argv and missing and workspace):
            return ""
        ours = [m for m in missing if (Path(workspace) / f"{m}.py").exists() or (Path(workspace) / m).is_dir()
                or any(Path(workspace).glob(f"*/{m}.py"))]
        if not ours:
            return ""
        return ("\n[That check runs outside the project and only sees installed libraries, so the project's own "
                f"{ours[0]} can't import there. Use run_project_check with kind python-import instead.]")

    def _whole_file_tool(self):
        """The tool this brain saves a whole file with, as BMO's messages to it name it."""
        return "write_project_file" if self._writes_whole_files() else "computer_control write_text"

    def _note_failed_edit(self, name, arguments, output_text):
        """A save or edit that failed this turn, for the next turn's picture of the job (2026-12-15)."""
        nested = arguments.get("args") if isinstance(arguments.get("args"), dict) else arguments
        path = str((nested or {}).get("path") or arguments.get("path") or "a file")
        reason = re.sub(r"\s+", " ", str(output_text)).strip()[:160]
        self.__dict__.setdefault("_turn_failed_edits", []).append(f"{name} on {path}: {reason}")

    def _run_project_agent(self, user_input):
        """Compatibility wrapper for older code/tests."""
        return self._run_model_agent(user_input)

    def _handle_task_command(self, command):
        """"What's due?", "add a task to order filament by Friday", "list my tasks", "mark the filament task done"."""
        from datetime import date, datetime
        from systems import name_match, reminders, tasks_md
        said = self._heard(command)
        pm = self.project_manager
        names = {str(p["slug"]): str(p.get("name") or p["slug"]) for p in pm.list_projects()}
        today = date.today()
        due = self._TASKS_DUE.match(said)
        if due:
            when = due.group("when") or due.group("when2") or due.group("when3") or due.group("when4") or ""
            days = 0 if when == "today" else 7
            from datetime import timedelta
            return self._say_local(command, tasks_md.due_report(
                tasks_md.scan(pm), today, days=days, names=names, overdue_only=bool(re.search(r"\b(?:overdue|late)\b",
                                                                                              said)),
                on_day=today + timedelta(days=1) if when == "tomorrow" else None))
        add = self._TASK_ADD.match(said)
        if add:
            slug = pm.active_slug
            if not slug:
                return self._say_local(command, "Open a project first, and I'll add it there.")
            text, day = add.group("text"), None
            padded = " " + re.sub(r"\b(?:by|due|before)\b", "on", text) + " "
            when, spans = reminders._day_and_time(padded, datetime.now())
            if re.search(r"\b(?:by|due|on|before) (?:today|tonight)$", text):
                day, text = today, re.sub(r" (?:by|due|on|before) (?:today|tonight)$", "", text)
            elif when:
                day = when.date()
                for start, end in reversed(spans):
                    padded = padded[:start] + " " + padded[end:]
                text = re.sub(r"\s+", " ", padded).strip()
                text = re.sub(r" (?:on|at)$", "", text)
            tasks_md.add(pm._workspace(slug), text, day)
            due_words = f", due {tasks_md._spoken(day, today)}" if day else ""
            return self._say_local(command, f"Okay, I added {text} to {names.get(slug, slug)}'s tasks{due_words}.")
        if self._TASK_LIST.match(said):
            slug = pm.active_slug
            open_tasks = [t for t in tasks_md.scan(pm) if not t.done and (slug is None or t.project == slug)]
            if not open_tasks:
                return self._say_local(command, "No open tasks.")
            shown = "; ".join(t.text + (f", due {tasks_md._spoken(t.due, today)}" if t.due else "") for t in open_tasks[:6])
            more = f"; and {len(open_tasks) - 6} more" if len(open_tasks) > 6 else ""
            return self._say_local(command, f"{len(open_tasks)} open task{'s' if len(open_tasks) != 1 else ''}: {shown}{more}.")
        tick = self._TASK_TICK.match(said)
        if tick:
            what = tick.group("what") or tick.group("what2") or tick.group("what3")
            open_tasks = [t for t in tasks_md.scan(pm) if not t.done]
            # In a project, only its own tasks (review 2026-12-12: an empty project's "mark the redraw panel task
            # done" ticked another project's, unnamed); on BMO's face, any project's, said with its name.
            in_project = self._project_mode() and pm.active_slug
            mine = [t for t in open_tasks if t.project == pm.active_slug] if in_project else open_tasks
            picked = name_match.best(what, {n: t.text for n, t in enumerate(mine)}, cutoff=0.75)
            if picked is None:
                if not re.search(r"\btask\b", said):
                    return False  # "mark the bench test done": not a task of his, so the brain's
                return self._say_local(command, "I couldn't find that task.")
            task = mine[picked]
            following = tasks_md.tick(task, today)
            after = f" The next one's due {tasks_md._spoken(following.due, today)}." if following else ""
            where = "" if task.project == pm.active_slug else f" on {names.get(task.project, task.project)}"
            return self._say_local(command, f"Ticked off {task.text}{where}.{after}")
        return False

    def _handle_trend_question(self, command):
        """"How has the intake fan changed?", "chart the intake fan" (2026-12-12)."""
        if not self._project_mode() or not self.project_manager.active_slug:
            return False
        said = self._heard(command)
        found = self._TREND.match(said)
        if not found:
            return False
        from systems import fact_chart
        pm, slug = self.project_manager, self.project_manager.active_slug
        name = found.group("a") or found.group("b") or found.group("c") or found.group("d") or found.group("e")
        key, points = fact_chart.readings(pm.project_facts(slug, include_superseded=True), name)
        if not key:
            return False  # not a fact here: "how has the weather changed?" is the brain's
        chart = fact_chart.draw(key, points, pm.project_dir(slug))
        if chart and re.match(r"^(?:chart|graph|plot|show|give|draw|make)\b", said):
            self._open_project_path(chart)
        return self._say_local(command, fact_chart.trend(key, points))

    def _handle_file_history(self, command):
        """"What changed in plan.md today?", "show the history of notes.md", "put back yesterday's plan.md"."""
        if not self._project_mode() or not self.project_manager.active_slug:
            return False
        said = self._heard(command)
        from datetime import date, datetime, timedelta
        from systems import file_history
        pm, slug = self.project_manager, self.project_manager.active_slug
        changes, history, restore = (self._FILE_CHANGES.match(said), self._FILE_HISTORY.match(said),
                                     self._FILE_RESTORE.match(said))
        found = changes or history or restore
        if not found:
            return False
        named = found.groupdict().get("file") or found.groupdict().get("file2")
        relative = file_history.find_file(pm, slug, named)
        if not relative:
            return False  # not one of the project's files: the brain's
        today = date.today()
        if history:
            return self._say_local(command, file_history.spoken_history(  # all of them: the count is said
                relative, file_history.versions(pm, slug, relative, limit=None), datetime.now()))
        if changes:
            when = changes.group("when")
            since = {"today": today, "yesterday": today - timedelta(days=1),
                     "this week": today - timedelta(days=today.weekday())}[when]
            until = today if when == "yesterday" else None
            return self._say_local(command, file_history.spoken_changes(
                relative, when, file_history.changes_since(pm, slug, relative, since, until)))
        when = (restore.group("when") or restore.group("when2") or "").removesuffix(" s") or "yesterday"
        day = file_history.restore_day(when, today)
        approved = self._confirm_by_voice(f"Put back {Path(relative).name} as it was {when}? I'll save it as it is now "
                                          "first. Say Hey BMO, yes, or no.",
                                          tag="FILE_RESTORE", target=relative)
        if not approved:
            return self._say_local(command, f"Okay, I left {Path(relative).name} as it is.")
        result = file_history.restore(pm, slug, relative, day)
        if not result["ok"] and result.get("reason") == "snapshot":
            return self._say_local(command, f"I couldn't save {Path(relative).name} as it is now, so I left it alone.")
        if not result["ok"]:
            return self._say_local(command, f"I don't have an older {Path(relative).name} from before then.")
        return self._say_local(command, f"Put back {Path(relative).name}. Say undo last BMO change to switch back.")

    def _sync_file_fields(self, slug):
        """The owner's own "key:: value" lines and front matter as facts (systems/inline_fields.py, 2026-12-12): when a
        project opens, and before a fact question. About 25 ms once read."""
        if not slug:
            return
        try:
            from systems import inline_fields
            changed = inline_fields.sync(self.project_manager, slug)
            if changed:
                logger.info("FACTS from the project's files: {} saved or changed", len(changed))
        except Exception:
            logger.exception("Could not read the facts in the project's files")

    def _handle_work_log_question(self, command):
        said = self._normalize_command_text(command).strip(" .?!")
        said = re.sub(r"\b(project|work) (?:blog|lock|lug)\b", r"\1 log", said)  # Whisper's "log"
        found = self._WORK_LOG_QUESTION.match(said)
        if not found:
            return False
        pm = self.project_manager
        name = next((found.group(g) for g in ("name", "name2", "name3", "name4") if found.group(g)), None)
        if name:
            slug = pm.find_project(name)
            if not slug:
                return False  # not a project he knows: the brain can answer that
        else:
            slug = pm.active_slug
            if not slug:
                return False  # no project in mind: conversation, for the brain
        from systems import worklog
        meta = pm._read_metadata(slug) if hasattr(pm, "_read_metadata") else {}
        title = (meta or {}).get("name") or slug
        entries = worklog.WorkLog(pm.project_dir(slug)).recent(3)
        return self._say_local(command, worklog.spoken(entries, title))

    def _work_log_for_brain(self, count=3, cap=900):
        pm = getattr(self, "project_manager", None)
        slug = getattr(pm, "active_slug", None) if pm is not None else None
        if not slug or not hasattr(pm, "project_dir"):
            return ""
        from systems import worklog
        return worklog.for_brain(worklog.WorkLog(pm.project_dir(slug)).recent(count), count)[:cap]

    def _project_page(self, slug):
        """What the right side shows for `slug`, read from its files and its conversation now."""
        from systems import plan, project_screen, worklog
        pm = self.project_manager
        meta = pm._read_metadata(slug) or {}
        workspace = pm._workspace(slug)
        files = []
        for path in pm._iter_all_project_files(slug):
            try:
                files.append((path.stat().st_mtime, path.relative_to(workspace).as_posix()))
            except (OSError, ValueError):
                continue
        worked = pm.last_worked_on(slug, meta)
        store = getattr(self, "memory_store", None)
        from systems import compaction
        folder = pm.project_dir(slug)
        wall = compaction.load_wall(folder)
        notes, _through = compaction.load_notes(folder)
        # The chat scrolls back to the newest compact wall; before it, the running notes (2026-12-09).
        talk = (store.load_project_recent(slug, project_screen.TALK_KEPT,
                                          after_id=(wall or {}).get("through", 0), **self._project_chat_scope(slug, meta))
                if store is not None else [])
        return project_screen.page(meta.get("name") or slug, meta.get("status") or "active",
                                   worked.isoformat() if worked else None, plan.load(workspace),
                                   worklog.WorkLog(pm.project_dir(slug)).recent(project_screen.WORK_SHOWN),
                                   [name for _, name in sorted(files, reverse=True)], talk, wall=wall, notes=notes)

    def _refresh_project_page(self):
        """A new message, or a plan or log change, shows on the screen while it's up."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "projects" or not view.extra.get("slug"):
            return
        try:
            view.update_extra(view.generation, page=self._project_page(view.extra["slug"]))
        except Exception:
            logger.exception("Could not bring the projects screen up to date")

    def _project_changed(self):
        """Another project, or none, is open: the brain gets that project's own last few messages back, as when going
        back to a chat (2026-12-08); none with no project open."""
        history, ids = [], []
        slug = self.project_manager.active_slug
        store = getattr(self, "memory_store", None)
        self._last_prompt_tokens = (0, 0)  # counted for another chat
        self._prompt_ratios = {}
        self._project_read_tools = {}
        self._chat_notes = ""  # chat mode's notes belong to its chat, which starts again here
        if slug and store is not None:
            try:
                self._import_project_talk(slug)
            except (OSError, ValueError, sqlite3.DatabaseError):
                logger.exception("Could not restore the project's pending chat import")
        self._load_running_notes(slug)
        self._sync_file_fields(slug)
        if slug and store is not None:
            try:
                rows = store.load_project_recent(slug, int(config.PROJECT_TALK_RESTORE_MESSAGES),
                                                 after_id=self._notes.get("through", 0), **self._project_chat_scope(slug))
            except Exception:
                logger.exception("Could not read the project's earlier conversation")
                rows = []
            room = int(config.PROJECT_TALK_RESTORE_CHARS)
            from systems import compaction
            for row in reversed(rows):  # the newest first, while there's room
                role, content = str(row["role"]), str(row["content"])
                if role == "assistant":
                    content = compaction.tidy_text(content, named_only=True, saved=self._code_saved_check())
                content = content[:int(config.PROJECT_MESSAGE_CHAR_LIMIT)]
                if len(content) > room:
                    break
                room -= len(content)
                history.insert(0, {"role": role, "content": content})
                ids.insert(0, int(row["id"]))
            while history and history[0]["role"] != "user":  # it starts with something said, not an answer
                history.pop(0)
                ids.pop(0)
        self.chat_history, self.chat_history_ids = history, ids
        self._history_slug = slug
        self._last_turn_project = False
        self._open_tidy_slug = None
        if history:
            logger.info("PROJECT {}: {} earlier messages back for the brain", slug, len(history))
            close_state = self._handoff_data()
            closed = int(close_state.get("closed_through") or 0)
            if (len(history) > int(config.CLOSE_KEEP_MESSAGES)
                    and (close_state.get("close_tidy_pending")
                         or (ids[-1] > closed and self._estimated_project_tokens() >= self._close_compact_tokens()))):
                self._open_tidy_slug = slug  # left big without its tidy-up (2026-12-10): done before anything else
                logger.info("PROJECT {}: left big without its tidy-up; tidying up before anything else", slug)

    def _mark_project_read(self):
        """The loaded brain has read this project's chat, as its view is: the engine keeps that reading for it."""
        if not self._project_mode():
            return
        data, through = self._handoff_data(), self._notes_through()
        if (data.get("read") or {}).get(self.active_profile_name) != through:
            data.setdefault("read", {})[self.active_profile_name] = through
            self._save_handoff_data()

    def _task_still_open(self):
        """The project's task isn't finished: a turn ended with work left, a check failed, or it was stopped. A turn
        marks it complete only when nothing is left open (systems/tasks.py)."""
        if not getattr(config, "ENABLE_TASK_LEDGER", True) or getattr(self, "task_ledger", None) is None:
            return False
        try:
            task = self.task_ledger.active_task()
        except Exception:
            noted("chat._task_still_open")
            return False
        return bool(task) and task.get("status") not in {"completed", "cancelled"}

    def _estimated_project_tokens(self):
        """The open project's prompt, guessed from its characters (cautiously), for before the brain has counted it."""
        from systems import compaction
        notes = self._running_notes() if self.project_manager.active_slug else ""
        return int(config.COMPACT_FRESH_TOKENS
                   + (len(notes) + compaction.size(self.chat_history)) / float(config.CHARS_PER_TOKEN_ROOM))

    @staticmethod
    def _project_name_from(answer):
        """The name in "call it Garage Shelf", "Garage Shelf", "let's name the project bird house"."""
        name = re.sub(r"^(?:(?:um|uh|okay|ok|well|so)\s+)*(?:let'?s\s+|how about\s+|maybe\s+|just\s+)?"
                      r"(?:(?:call|name)\s+(?:it|the project|this|that)\s+|(?:the\s+)?project(?:'s)?\s+(?:name\s+)?"
                      r"(?:is\s+)?(?:called\s+|named\s+)?|it'?s\s+(?:called\s+|named\s+)?|it is\s+(?:called\s+)?"
                      r"|call it\s+|called\s+|named\s+)?", "", str(answer or "").strip(), flags=re.I)
        name = name.strip(" .!?\"'")
        if not name or re.fullmatch(r"(?:never ?mind|cancel|stop|no|nothing|forget it)", name, flags=re.I):
            return ""
        return name[:60]

    def _project_chat_scope(self, slug, metadata=None, *, since=None):
        metadata = self.project_manager._read_metadata(slug) if metadata is None else metadata
        # Old local rows have no ID and retain their date cutoff. Imported projects start with identified rows.
        return {"project_id": metadata.get("chat_import_key") or metadata.get("project_id"),
                "since": None if metadata.get("chat_import_key") else since or metadata.get("created_at")}

    def _project_talk_for_export(self):
        """The open project's talk since its running notes, from BMO's own database: it goes along with an export."""
        from systems import compaction
        pm, store = self.project_manager, getattr(self, "memory_store", None)
        if store is None or not pm.active_slug:
            return []
        try:
            _, through = compaction.load_notes(pm.project_dir(pm.active_slug))
            return store.load_project_recent(pm.active_slug, 100000, after_id=through,
                                             **self._project_chat_scope(pm.active_slug))
        except Exception:
            logger.exception("Could not read the project's talk for the export")
            return []

    def _import_project_talk(self, slug):
        """An imported project's talk (conversation.jsonl from the export) into this BMO's database, once; its running
        notes then count from there (their old message numbers were the other BMO's)."""
        from systems import compaction
        pm, store = self.project_manager, getattr(self, "memory_store", None)
        path = pm.project_dir(slug) / "conversation.jsonl" if slug else None
        if store is None or path is None or not path.is_file():
            return 0
        try:
            messages = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except FileNotFoundError:
            return 0  # a concurrent open may just have finished the import
        if any(not isinstance(row, dict) or row.get("role") not in ("user", "assistant")
               or not isinstance(row.get("content"), str) or not row["content"].strip() for row in messages):
            raise ValueError("Invalid message in imported conversation")
        metadata = pm._read_metadata(slug)
        key = metadata.get("chat_import_key") or f"{slug}:{metadata.get('project_id')}:{metadata.get('imported_at')}"
        count = store.import_project_messages(import_key=key, session_id=self.session_id, project_slug=slug,
                                              project_id=self._project_chat_scope(slug, metadata)["project_id"],
                                              model_profile=self.active_profile_name, model_name=self.active_model,
                                              messages=messages)
        # Older imports can still have a pending file and a foreign cutoff. A new import resets it before publication.
        if not metadata.get("chat_import_key"):
            notes, through = compaction.load_notes(pm.project_dir(slug))
            if through:
                wall = compaction.load_wall(pm.project_dir(slug))
                compaction.save_notes(pm.project_dir(slug), notes, 0, {**wall, "through": 0} if wall else None)
        try:
            path.rename(path.with_name("conversation.imported.jsonl"))
        except FileNotFoundError:
            pass
        logger.info("PROJECT import brought {} messages of its talk", count)
        return count

    def _move_chat_to_project(self, name, *, fold_first=False):
        """A new project named `name` with this chat in it (and its notes), opened in project mode, the conversation
        carrying on. fold_first (a full chat): compacted here first, which is cheap (the brain reads only the request),
        so project mode starts with a short chat instead of reading all of it again; every message still goes into the
        project. False if the project couldn't be made."""
        from systems import compaction
        pm = self.project_manager
        with self._history_guard():
            full = getattr(self, "_session_full", {})
            ids = list(self.chat_history_ids)
            everything = [dict(message) for message in self.chat_history]
            if len(ids) == len(everything):  # the whole of each shortened reply, by its id
                everything = [dict(message, content=full.get(int(message_id), message.get("content", "")))
                              for message_id, message in zip(ids, everything)]
        if fold_first:
            self._compact_locked("", work=self._compact_chat)  # while it's still chat mode's: the reading is reused
        try:
            metadata = pm.create_project(name)
        except Exception:
            logger.exception("Could not make a project for the chat")
            return False
        slug = metadata["slug"]
        with self._history_guard():
            ids = [int(self.memory_store.add_message(
                session_id=self.session_id, role=message.get("role", "user"), content=message.get("content", ""),
                project_slug=slug, project_id=metadata.get("project_id"), model_profile=self.active_profile_name,
                model_name=self.active_model) or 0)
                for message in everything]
            kept = len(self.chat_history)
            folded = len(everything) - kept
            self.chat_history_ids = ids[folded:]
            notes = str(getattr(self, "_chat_notes", "") or "")
            if notes:
                compaction.save_notes(pm.project_dir(slug), notes, ids[folded - 1] if folded else 0)
            self._chat_notes = ""
            self._history_slug = slug  # this conversation is the project's now: it isn't read back from the store
            self._load_running_notes(slug)
        self._compact_warned = slug  # he's said it's long: if it's still full, the project's tidy-up comes next
        self._show_projects("talk")
        logger.info("CHAT moved {} messages into a new project ({} in its notes)", len(ids), folded)
        self.state = State.RESPONDING
        self.speak(self.CHAT_MOVED.format(name=metadata.get("name") or name))
        self.state = State.DONE
        return True

    def _restore_task_project(self, slug):
        """A resumed task brings its project and its corresponding conversation into view."""
        if slug == self.project_manager.active_slug:
            self._follow_project()
            return
        if not self.project_manager.project_dir(slug).is_dir():
            raise KeyError(slug)
        self._compact_before_closing()
        self.project_manager.activate_slug(slug)
        self._follow_project()

    def _follow_project(self):
        """After anything that may open, close or rename a project: the brain's talk for it, and the screen."""
        if self.project_manager.active_slug != self._history_slug:
            self._project_changed()
        self._project_screen_follows()

    def _switch_project(self, command, slug, mode="talk"):
        """Open `slug` with the projects screen up and it picked. `command` None: a click, said but not kept."""
        pm = self.project_manager
        before = pm.active_slug
        if slug != before:
            self._compact_before_closing()  # the project being left, if its chat is big (2026-12-10)
        try:
            metadata = pm.open_project(slug)
        except Exception:
            logger.exception("Could not open project")
            line = "I couldn't open that project."
        else:
            if pm.active_slug != before or (pm.project_dir(slug) / "conversation.jsonl").is_file():
                self._project_changed()
            self._show_projects(mode)
            name = metadata.get("name") or slug
            line = f"Opened {name}." if pm.active_slug != before else f"Here's {name}."
        if command is None:
            self.state = State.RESPONDING
            self.speak(line)
            return True
        return self._say_local(command, line)

    def submit_project_action(self, action, slug):
        if self.typing_locked():
            return
        picked = ProjectAction(action, slug)
        if not any(isinstance(item, ProjectAction) and item.action == action and item.slug == slug
                   for item in list(self._typed_inbox())):
            self._typed_inbox().append(picked)
        self.note_user_activity()

    def _project_dialog(self, *args):
        zenity = shutil.which("zenity")
        if zenity is None:
            raise OSError("The desktop dialog program, Zenity, is unavailable.")
        return self._run_dialog([zenity, *args])

    def _run_project_action(self, picked):
        view = self.library_view
        pm = self.project_manager
        slug = picked.slug
        if not (slug and view.active and view.kind == "projects" and pm._metadata_path(slug).is_file()):
            return
        try:
            if picked.action == "open_file" and pm.active_slug == slug:
                # From Downloads, where they usually are; Ctrl-click picks more than one (live 2026-12-12).
                start = Path.home() / "Downloads"
                selected = self._pick_files(start if start.is_dir() else pm._workspace(slug),
                                            "Attach files (Ctrl-click to pick more than one)")
                if selected and pm.active_slug == slug:
                    paths = [Path(path) for path in selected.split("\x1f")]
                    if not all(path.is_absolute() for path in paths):
                        raise ValueError("The file chooser returned an invalid path.")
                    self._copy_project_attachments(paths, slug, background=False)
            elif picked.action == "rename":
                name = pm._read_metadata(slug).get("name") or slug
                while True:
                    name = self._project_dialog("--entry", "--title=Rename project", "--text=Project name",
                                                f"--entry-text={name}")
                    if name is None:
                        return
                    try:
                        pm.rename_project(slug, name)
                    except ValueError as exc:
                        self._project_dialog("--error", "--title=Rename project", f"--text={exc}")
                    else:
                        self._follow_project()
                        return
            elif picked.action == "delete":
                self._delete_clicked(slug)
            elif picked.action == "open_folder":
                self._open_project_path(pm._workspace(slug))
            elif picked.action == "export_information":
                from systems.project_information import export_markdown
                destination = self._project_dialog("--file-selection", "--save", "--confirm-overwrite",
                                                   "--title=Export project information as Markdown",
                                                   f"--filename={pm.project_dir(slug) / (slug + '.md')}")
                if destination:
                    saved = export_markdown(pm, getattr(self, "memory_store", None), slug, destination)
                    self._project_dialog("--info", "--no-markup", "--title=Project information exported",
                                         f"--text={saved}")
            elif picked.action == "facts":
                self._browse_project_facts(slug)
            elif picked.action == "references":
                self._project_references(slug)
            elif picked.action == "models":
                self._project_model_settings()
            elif picked.action in ("save_fact", "log_test"):
                self._capture_project_fact(slug, measurement=picked.action == "log_test")
        except (OSError, ValueError, ollama.ResponseError) as exc:
            logger.warning("Project control {} failed: {}", picked.action, exc)
            self.state = State.RESPONDING
            self.speak(str(exc))

    @staticmethod
    def _open_project_path(path):
        from systems.adapters.linux_system import LinuxSystem
        command = LinuxSystem().open_command()
        if not command:
            raise OSError("The desktop file opener, xdg-open, is unavailable.")
        subprocess.Popen([*command, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    def _capture_project_fact(self, slug, *, measurement=False):
        from systems.project_information import project_links, source_file
        store = getattr(self, "memory_store", None)
        pm = self.project_manager
        previous = None
        if store is not None and not measurement:
            rows = store.load_project_recent(slug, 8, **self._project_chat_scope(slug))
            previous = next((row for row in reversed(rows) if row["role"] == "assistant"), None)
        title = "Log a bench test" if measurement else "Save a project fact"
        names = ["Name", "Measured value" if measurement else "Value", "Units", "File or reference: TITLE (optional)"]
        if measurement:
            names.extend(("Setup", "Conditions"))
        detail = "Enter the exact value. Leave unknown details blank."
        if previous:
            excerpt = " ".join(str(previous["content"]).split())[:260]
            detail += f"\nWith no file, the source is the most recent reply: {excerpt}"
        args = ["--forms", "--no-markup", f"--title={title}", f"--text={detail}", "--separator=\x1f"]
        args.extend(f"--add-entry={name}" for name in names)
        while True:
            result = self._project_dialog(*args)
            if result is None:
                return
            fields = result.split("\x1f")
            if len(fields) != len(names):
                self._project_dialog("--error", "--text=Could not read the record fields.")
                continue
            key, value, units, file_name = fields[:4]
            setup, conditions = fields[4:] if measurement else ("", "")
            try:
                evidence = None
                if file_name.strip().casefold().startswith("reference:"):
                    title = file_name.strip().partition(":")[2].strip().casefold()
                    selected = [item for item in project_links(pm, slug)
                                if item["kind"] != "search" and item["title"].casefold() == title]
                    if len(selected) != 1:
                        raise ValueError("Enter the exact title of one saved reference.")
                    evidence = {"reference_id": selected[0]["id"]}
                elif file_name.strip():
                    path = source_file(pm, slug, file_name.strip())
                    evidence = {"path": path.relative_to(pm._workspace(slug).resolve()).as_posix()}
                elif previous:
                    evidence = {"message_id": int(previous["id"])}
                pm.set_project_fact(key, value, slug=slug, source="owner", units=units, evidence=evidence,
                                    category="measurement" if measurement else "decision", setup=setup,
                                    conditions=conditions)
            except ValueError as exc:
                self._project_dialog("--error", "--no-markup", f"--text={exc}")
            else:
                self._project_dialog("--info", "--no-markup", "--text=Saved in the project facts.")
                return

    def _browse_project_facts(self, slug, query=None):
        from systems.project_information import backlinks, project_links, source_file, source_message
        pm = self.project_manager
        # Straight to the table (live 2026-12-12: a search box first looked like nothing was there); typing in the
        # list searches it.
        facts = pm.project_facts(slug, include_superseded=True, query=query or "")
        if not facts:
            self._project_dialog("--info", "--text=" + ("No matching facts." if query else "No facts yet."))
            return
        args = ["--list", "--title=Project facts and history",
                "--text=All the project's facts, measurements and old values. Select a row to see where it came from.",
                "--width=740", "--height=440", "--hide-column=1", "--print-column=1"]
        args.extend(f"--column={name}" for name in ("ID", "Name", "Value", "Units", "Status", "Source"))
        args.append("--")
        for fact in reversed(facts):
            evidence = fact.get("evidence") or {}
            source = evidence.get("path") or evidence.get("message_id") or fact.get("source", "")
            args.extend(str(value) for value in (fact.get("id", ""), fact.get("key", ""), fact.get("value", ""),
                                                 fact.get("units", ""), fact.get("status", ""), source))
        selected = self._project_dialog(*args)
        fact = next((item for item in facts if str(item.get("id")) == selected), None)
        if fact is None:
            return
        lines = [f"{fact.get('key')}: {fact.get('value')} {fact.get('units', '')}".rstrip()]
        for field in ("setup", "conditions", "source"):
            if fact.get(field):
                lines.append(f"{field.capitalize()}: {fact[field]}")
        history = set(fact.get("supersedes") or ()) | {fact.get("superseded_by")}
        for item in pm.project_facts(slug, include_superseded=True):
            if item.get("id") in history:
                lines.append(f"{item['status'].capitalize()} value: {item['value']} {item.get('units', '')}".rstrip())
        uses = backlinks(pm, slug, fact_id=fact["id"])
        if uses:
            lines.append("Where this is used: " + ", ".join(
                use["project"] + (" / " + use["link"]["mentioned_in"] if use["link"].get("mentioned_in") else "")
                for use in uses))
        evidence = fact.get("evidence") or {}
        if evidence.get("message_id"):
            row = source_message(pm, getattr(self, "memory_store", None), slug, int(evidence["message_id"]))
            if row:
                lines.extend(("", str(row["content"])[:6000]))
        extra = ["--extra-button=Review suggested links"]
        if evidence.get("path"):
            lines.append(f"File: {evidence['path']}")
            extra.append("--extra-button=Open source file")
        reference = next((item for item in project_links(pm, slug)
                          if item["id"] == evidence.get("reference_id")), None)
        if reference:
            lines.append(f"Reference: {reference['title']}")
            extra.append("--extra-button=Open reference")
        action = self._project_dialog("--info", "--no-markup", "--title=Fact evidence", "--width=680",
                                      *extra, "--text=" + "\n".join(lines))
        if action == "Open source file":
            try:
                self._open_project_path(source_file(pm, slug, evidence["path"]))
            except ValueError as exc:
                self._project_dialog("--error", "--no-markup", f"--text={exc}")
        elif action == "Open reference" and reference:
            self._view_project_reference(slug, reference)
        elif action == "Review suggested links":
            from systems.project_information import link_fact, suggested_mentions
            alias = self._project_dialog("--entry", "--title=Find mentions of this fact",
                                         "--text=Optional alternate part name, or leave blank")
            if alias is not None:
                paths = suggested_mentions(pm, slug, fact["key"], alias)
                found = self._reference_choice("Choose a workspace note to link", [(path, path) for path in paths])
                if found in paths:
                    link_fact(pm, slug, slug, fact["id"], mentioned_in=found)

    def _project_references(self, slug):
        from systems import project_information as info
        pm = self.project_manager
        choice = self._reference_choice("Project references and bookmarks", (
            ("view", "Open a reference or bookmark"), ("file", "Link a project file or passage"),
            ("fact", "Link or bookmark a project fact"), ("search", "Bookmark a fact search"),
            ("capture", "Capture an excerpt from a manual or web page"),
            ("related", "Find related facts and references by meaning"),
            ("handoff", "Choose a bookmark to include or exclude in handoffs"),
        ))
        if choice == "view":
            records = info.project_links(pm, slug)
            selected = self._reference_choice("Open a reference", [(row["id"], row["title"]) for row in records])
            record = next((row for row in records if row["id"] == selected), None)
            if record is None:
                return
            self._view_project_reference(slug, record)
        elif choice in ("file", "fact"):
            target = self._reference_choice("Choose the source project", [(item["slug"], item["name"])
                                                                           for item in pm.list_projects()])
            if not target:
                return
            if choice == "fact":
                facts = pm.project_facts(target)
                fact_id = self._reference_choice("Choose the fact to link", [(fact["id"], fact["key"]) for fact in facts])
                if fact_id:
                    info.link_fact(pm, slug, target, fact_id)
            else:
                filename = self._project_dialog("--file-selection", "--title=Choose the source file",
                                                f"--filename={pm._workspace(target)}/")
                if not filename:
                    return
                fields = self._project_dialog("--forms", "--title=Reference a specific passage", "--separator=\x1f",
                                              "--text=Leave both fields blank for a live file link.",
                                              "--add-entry=Markdown heading (optional)",
                                              "--add-entry=Type pin to keep this revision")
                if fields is not None:
                    heading, _, pin = fields.partition("\x1f")
                    info.link_file(pm, slug, target, filename, heading=heading, pin=pin.strip().lower() == "pin")
        elif choice == "search":
            query = self._project_dialog("--entry", "--title=Bookmark a fact search", "--text=Search terms")
            if query:
                info.bookmark_search(pm, slug, query)
        elif choice == "capture":
            fields = self._project_dialog("--forms", "--title=Capture evidence", "--separator=\x1f",
                                          "--add-entry=Source title", "--add-entry=URL or project file",
                                          "--add-entry=Page or section")
            if fields is not None:
                title, location, section = (fields.split("\x1f", 2) + ["", ""])[:3]
                # Its own big box (2026-12-12): in the form's one-line field only the end of a paste showed.
                excerpt = self._project_dialog("--text-info", "--editable", "--title=Paste the excerpt",
                                               "--width=640", "--height=420")
                if excerpt and excerpt.strip():
                    info.capture_reference(pm, slug, title, excerpt, location=location, section=section)
        elif choice == "related":
            self._search_project_knowledge(slug)
        elif choice == "handoff":
            choices = [row for row in info.project_links(pm, slug) if row["kind"] != "search"]
            selection = self._reference_choice("Toggle handoff bookmark", [
                (row["id"], row["title"] + (" (included)" if row.get("handoff") else "")) for row in choices])
            selected = next((row for row in choices if row["id"] == selection), None)
            if selected:
                info.set_handoff_bookmark(pm, slug, selected["id"], not selected.get("handoff"))

    def _view_project_reference(self, slug, record):
        from systems import project_information as info
        if record["kind"] == "search":
            self._browse_project_facts(slug, query=record["query"])
            return
        try:
            excerpt = info.reference_content(self.project_manager, record)
        except (OSError, ValueError):
            excerpt = "The source is no longer there."
        details = [record["title"]]
        if record.get("target") and record["target"] != slug:
            details.append(f"From project: {info._source_label(self.project_manager, record)}")
        for key in ("url", "path", "section", "saved_at"):
            if record.get(key):
                details.append(f"{key.replace('_', ' ').capitalize()}: {record[key]}")
        if record.get("revision"):
            details.append(f"Pinned revision: {record['revision'][:12]}")
        details.extend(("", excerpt or "No text preview for this source."))
        try:  # only the file it was linked to: not a later project's under the same name (2026-12-12)
            openable = bool(record.get("path")) and info._same_source(self.project_manager, record) and bool(
                info.source_file(self.project_manager, record["target"], record["path"]))
        except (OSError, ValueError):
            openable = False
        buttons = ["--extra-button=Open source file"] if openable else []
        action = self._project_dialog("--info", "--no-markup", "--width=690", "--title=Project reference", *buttons,
                                      "--text=" + "\n".join(details))
        if action == "Open source file":
            self._open_project_path(info.source_file(self.project_manager, record["target"], record["path"]))

    def _search_project_knowledge(self, slug):
        from systems import project_information as info, semantic_memory
        query = self._project_dialog("--entry", "--title=Find related project knowledge",
                                     "--text=Search current facts and saved references")
        if not query or not query.strip():
            return
        pm = self.project_manager
        records = [(fact, f"{fact['key']}: {fact['value']} {fact.get('units', '')}")
                   for fact in pm.project_facts(slug)]
        for record in info.project_links(pm, slug):
            if record.get("kind") == "search":
                continue
            try:
                text = info.reference_content(pm, record)
            except (OSError, ValueError):
                continue
            records.append((record, record["title"] + "\n" + text))
        ordered = semantic_memory.rank(config.DATA_ROOT / "models" / "knowledge-embedding", query,
                                       [text for _, text in records])
        selected = self._reference_choice("Related project knowledge", [
            (index, " ".join(records[index][1].split())[:180]) for index in ordered])
        if selected is not None:
            record = records[int(selected)][0]
            if "kind" in record:
                self._view_project_reference(slug, record)
            else:
                self._browse_project_facts(slug, query=record["key"])

    def _project_model_settings(self):
        from systems import model_profiles
        path = config.LOCAL_MODEL_PROFILE_DIR
        choice = self._reference_choice("Local models", (("add", "Add an installed model"),
                                         ("bench", "Benchmark a model's context and generation speed"),
                                         ("settings", "Open the editable model profiles folder")))
        if choice == "settings":
            path.mkdir(parents=True, exist_ok=True)
            self._open_project_path(path)
            return
        if choice is None:
            return
        for url in (config.OLLAMA_URL, os.environ.get("OLLAMA_HOST") or config.OLLAMA_URL):
            host = urlparse(url if "://" in url else "http://" + url).hostname
            if host not in {"127.0.0.1", "::1", "localhost"}:
                raise ValueError("Model setup and project benchmarks require the local model service.")
        if choice == "add":
            names = self._installed_ollama_models()
            model = self._reference_choice("Choose an installed model", [(name, name) for name in names])
            if not model or model not in names:
                return
            role = self._reference_choice("Choose the model's role", (("normal", "Main"), ("coding", "Coding"),
                                                                     ("engineering", "Engineering")))
            if not role:
                return
            name = self._project_dialog("--entry", "--title=Name the model profile", "--text=Profile name")
            if name is None:
                return
            base = config.MODEL_PROFILES[role]
            context = min(int(base.get("num_ctx") or config.OLLAMA_NUM_CTX), 16384)
            reply = min(context // 3, int(base.get("num_predict") or 1536))
            key, settings = model_profiles.normalize({"name": name, "model": model, "role": role,
                                                      "context_tokens": context, "reply_reserve": reply})
            if key in config.MODEL_PROFILES or (path / f"{key}.json").exists():
                raise ValueError("There is already a model profile with that name.")
            try:
                check = ollama.chat(model=model, messages=[{"role": "user", "content": "Write READY."}],
                                    stream=False, keep_alive=0,
                                    options={"num_ctx": context, "num_predict": 32, "temperature": 0})
                if not int(check.eval_count or 0):
                    raise ValueError("The selected model loaded but returned no measurable generation.")
            finally:
                if model != self.active_model:
                    self._supervisor_switch_model(self.active_model, preload=True)
            key, saved, settings = model_profiles.save(path, settings)
            config.MODEL_PROFILES[key] = model_profiles.profile(settings, config.MODEL_PROFILES)
            self._brain_choice_cache = self._brain_choices()
            self._project_dialog("--info", "--no-markup", "--title=Local model ready", f"--text={saved}")
        elif choice == "bench":
            key = self._reference_choice("Choose a model to benchmark", [(item["key"], item["name"])
                                                                          for item in self._brain_choices()])
            if not key or key not in config.MODEL_PROFILES:
                return
            selected = config.MODEL_PROFILES[key]
            context = int(selected.get("num_ctx") or config.OLLAMA_NUM_CTX)
            reserve = int(selected.get("reply_reserve") or min(context // 3, config.ANSWER_RESERVE_TOKENS))
            transcript = "\n\n".join(str(row.get("content") or "") for row in self.chat_history)
            try:
                result = model_profiles.benchmark(ollama.chat, selected["model"], selected.get("system_prompt", ""),
                                                  transcript, context, reserve)
                saved = model_profiles.save_benchmark(path, key, result)
            finally:
                if selected["model"] != self.active_model:
                    self._supervisor_switch_model(self.active_model, preload=True)
            samples = [f"{sample['prompt_tokens']:,} prompt tokens, {sample['prefill_seconds']:.2f} s prefill, "
                       f"{sample['generation_tps']:.2f} generated tokens/s" for sample in result["samples"]]
            status = ("Answers a third slower from" if result["threshold_observed"]
                      else f"No one-third slowdown up to {result.get('largest_measured', 0):,} tokens, so the ceiling"
                           " (the context minus the reply room)")
            text = "\n".join([*samples, "", f"{status}: {result['suggested_trigger']:,} tokens.", str(saved)])
            chart = saved.with_suffix(".png")
            buttons = ["--extra-button=Open chart"] if chart.is_file() else []
            settings_file = path / f"{key}.json"
            if key.startswith("local-") and settings_file.is_file():
                buttons.append("--extra-button=Apply suggested trigger")
            action = self._project_dialog("--info", "--no-markup", "--width=680", "--title=Model benchmark", *buttons,
                                          f"--text={text}")
            if action == "Open chart":
                self._open_project_path(chart)
            elif action == "Apply suggested trigger" and settings_file.is_file():
                settings = json.loads(settings_file.read_text(encoding="utf-8"))
                settings["trigger_tokens"] = result["suggested_trigger"]
                _, _, settings = model_profiles.save(path, settings)
                config.MODEL_PROFILES[key] = model_profiles.profile(settings, config.MODEL_PROFILES)

    def _handle_project_fact_capture(self, command):
        if not self._project_mode():
            return False
        # Said, Whisper writes it with stops and commas: "Log a bench test. Name, intake fan. Value, 23.8." (2026-12-12)
        structured = re.fullmatch(r"\s*(?:log|record|lock|add)(?: a| an| the)? bench[ -]?tests?\s*[.:,;-]*\s*"
                                  r"(names?\b.+)", str(command), re.I | re.S)
        if structured:
            tail = structured.group(1)
            labels = list(re.finditer(r"\b(names?|values?|units?|setup|set up(?=\s*[:=,.;-])|conditions?)\b"
                                      r"\s*[:=,.;-]?\s+", tail, re.I))
            fields = {}
            for index, label in enumerate(labels):
                end = labels[index + 1].start() if index + 1 < len(labels) else len(tail)
                key = label[1].lower().replace(" ", "")
                key = {"names": "name", "values": "value", "unit": "units", "condition": "conditions"}.get(key, key)
                # ".75" keeps its point (review 2026-12-12: it was saved as 75 mm): only trailing stops go, and a
                # leading one only when no digit follows.
                value = re.sub(r"^\.(?!\d)", "", tail[label.end():end].strip(" ;,").rstrip("."))
                fields[key] = re.sub(r"^([-+]?)\.(?=\d)", r"\g<1>0.", value.strip())
            if fields.get("name") and fields.get("value"):
                self.project_manager.set_project_fact(fields["name"], fields["value"], category="measurement",
                                                      source="owner", units=fields.get("units", ""),
                                                      setup=fields.get("setup", ""), conditions=fields.get("conditions", ""))
                return self._say_local(command, "Logged the bench measurement.")
            return self._say_local(command, "Give a measurement name and value, or say log a bench test to use the form.")
        said = self._normalize_command_text(command).strip(" .?!")
        # And Whisper's "lock" for "log".
        said = re.sub(r"\b(?:lock|record|add)( an?| the)? bench(?=(?:-| )?tests?$)", r"log\1 bench", said)
        said = re.sub(r"\bbench(?:-| )?tests?$", "bench test", re.sub(r"^log (?:an|the) ", "log a ", said))
        capture = {"save that as a project fact": "save_fact", "save a project fact": "save_fact",
                   "save that as a fact": "save_fact", "save this as a project fact": "save_fact",
                   "log a bench test": "log_test", "log bench test": "log_test", "show project facts": "facts",
                   "show the project facts": "facts", "show project references": "references",
                   "show the project references": "references"}.get(said)
        if capture:
            self._run_project_action(ProjectAction(capture, self.project_manager.active_slug))
        return bool(capture)

    def leave_project_mode(self):
        """Esc on the projects screen, from the window's thread: the plan goes back to the conversation, and the
        conversation back to BMO's face. False when the screen isn't up, so Esc keeps its old job of closing BMO."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "projects":
            return False
        if view.extra.get("mode") in ("plan", "notes"):
            view.update_extra(view.generation, mode="talk")
        elif self._compacting_required:
            pass  # tidying up: everything waits, Esc too
        elif not any(str(waiting) == "chat mode" for waiting in list(self._typed_inbox())):  # Esc twice: once
            # On BMO's own thread, as if "chat mode" (2026-12-10): the project closes too, and a big project chat is
            # tidied up first; this thread mustn't wait or change the chat.
            self.submit_typed("chat mode")
            logger.info("PROJECT mode closing with Esc")
        self.note_user_activity()
        return True

    def _handle_project_switch(self, command):
        """With the projects screen up: "switch to Bike Rack", "number 2", "next project"."""
        view = getattr(self, "library_view", None)
        if view is None or not view.active or view.kind != "projects":
            return False
        found = self._SWITCH_PROJECT.match(self._heard(command))  # "twitch to the bench fan" too (heard 12-12)
        if not found:
            return False
        if found.group("step"):
            keys = [item.key for item in view.items]
            if not keys:
                return False
            active = self.project_manager.active_slug
            at = keys.index(active) if active in keys else -1
            to = at + (-1 if found.group("step") == "previous" else 1)
            if active in keys and not 0 <= to < len(keys):
                return self._say_local(command, "That's the last one." if to >= len(keys) else "That's the first one.")
            return self._switch_project(command, keys[max(0, to)])
        target = self._project_target(found.group("target"))
        if not target:
            return False  # "switch to coding" is a brain; "open the door" isn't a project
        return self._switch_project(command, target[0])

    def _handle_project_page(self, command):
        """'Show this project', 'show the plan', 'show the conversation', 'show project Garage Shelf': the projects
        screen with that one open."""
        said = self._normalize_command_text(command).strip(" .?!")
        found = self._PROJECT_PAGE.match(said)
        if not found:
            return False
        mode = "plan" if found.group("plan") else "talk"
        if found.group("name") or found.group("name2"):
            target = self._project_target(found.group("name") or f"{found.group('name2')} project")
            if not target:
                return False  # not a project's name: "show the project files" is the brain's
            if target[0] != self.project_manager.active_slug:
                return self._switch_project(command, target[0], mode)
        else:
            target = self._project_target("this project")
            if not target:
                return self._say_local(command, "No project is open. Say open project, and its name, or show my projects.")
        slug, name = target
        self._show_projects(mode)
        from systems import plan
        current = plan.load(self.project_manager._workspace(slug))
        line = f"Here's {name}. " + (plan.spoken_next(current, name) if current else "It has no plan yet.")
        logger.info("PROJECT screen: {} ({})", slug, mode)
        return self._say_local(command, line)

    @staticmethod
    def _plan_step_number(words):
        from systems import library
        words = {"to": "two", "too": "two", "for": "four", "won": "one"}.get(words, words)
        digits = re.match(r"\d+", words)
        return int(digits.group()) if digits else library.spoken_number(words)

    def _open_plan(self):
        """(project name, slug, the plan or None), or None with no project open."""
        pm = self.project_manager
        slug = pm.active_slug
        if not slug:
            return None
        from systems import plan
        meta = pm._read_metadata(slug) if hasattr(pm, "_read_metadata") else {}
        return (meta or {}).get("name") or slug, slug, plan.load(pm._workspace(slug))

    def _plan_changed(self, message):
        pm = self.project_manager
        try:
            if pm.git_available():
                pm.snapshot(f"Bemo: {message}")
        except Exception:
            logger.exception("Could not snapshot the plan change")
        self._refresh_project_page()

    def _plan_for_brain(self):
        pm = getattr(self, "project_manager", None)
        slug = getattr(pm, "active_slug", None) if pm is not None else None
        if not slug or not hasattr(pm, "_workspace"):
            return ""
        from systems import plan
        current = plan.load(pm._workspace(slug))
        return plan.for_brain(current, cap=int(getattr(config, "PLAN_CONTEXT_CHARS", 600))) if current else ""

    def _handle_plan_command(self, command):
        """'What's next?', 'where are we?', 'read the plan', 'mark step 2 done', 'skip step 3', 'undo step 2',
        'add a step ...' (workbench W2). BMO reads and changes PLAN.md himself; no brain."""
        from systems import plan
        said = self._normalize_command_text(command).strip(" .?!")
        said = re.sub(r"\bplanned\b", "plan", said)
        ask, change, add = self._PLAN_ASK.match(said), self._PLAN_CHANGE.match(said), self._PLAN_ADD.match(said)
        if not (ask or change or add):
            return False
        opened = self._open_plan()
        if opened is None:
            if ask:
                return False  # "what's next?" with no project in mind is conversation
            return self._say_local(command, "No project is open. Say open project, and its name.")
        name, slug, current = opened
        if current is None:
            return self._say_local(command, f"There's no plan for {name} yet. Say make a plan for, and what you want "
                                            "to get done.")
        if ask:
            if ask.group("next"):
                return self._say_local(command, plan.spoken_next(current, name))
            if ask.group("status"):
                return self._say_local(command, plan.spoken_status(current, name))
            return self._say_local(command, f"The plan for {name}: {plan.spoken_steps(current)}")
        if add:
            text = add.group("text") or add.group("text2")
            brain = (add.group("brain") or add.group("brain2") or "main").title()
            number = plan.add_step(current, text, brain)
            self._plan_changed(f"plan step {number} added")
            who = "" if brain == "Main" else f", for {brain}"
            return self._say_local(command, f"Added step {number}: {text.rstrip('.')}{who}.")
        words = next(change.group(g) for g in change.groupdict() if g.startswith("n") and change.group(g))
        number = self._plan_step_number(words)
        step = current.step(number) if number else None
        if step is None:
            return self._say_local(command, f"There's no step {words}. The plan has {len(current.steps)} steps.")
        status = "skipped" if change.group("skip") else "todo" if change.group("reopen") else "done"
        if plan.set_status(current, step.number, status) is None:
            return self._say_local(command, plan.spoken_next(plan.load(current.path.parent) or current, name))
        self._plan_changed(f"plan step {step.number} {status}")
        after = plan.load(self.project_manager._workspace(slug))
        if status == "todo":
            return self._say_local(command, f"Step {step.number} is open again.")
        what = "skipped" if status == "skipped" else "done"
        return self._say_local(command, f"Step {step.number} {what}. {plan.spoken_next(after, name)}")

    def _handle_make_plan(self, command):
        """'Make a plan for building a garage shelf' (workbench W2): the brain drafts steps, BMO reads them out, and
        "Hey BMO, yes" keeps them as PLAN.md. An earlier plan is kept beside it."""
        said = self._normalize_command_text(command).strip(" .?!")
        found = self._MAKE_PLAN.match(said)
        if not found:
            return False
        goal = (found.group("goal") or found.group("goal2")).strip()
        opened = self._open_plan()
        if opened is None:
            return False  # "let's plan my weekend" with no project open is conversation, for the brain
        name, slug, current = opened
        from datetime import datetime
        from systems import plan, worklog
        self._say_local(command, "Let me think about the steps.")
        pm = self.project_manager
        known = (pm.current_facts_text(slug) + "\n" + pm.project_memory(slug)).strip()[:800]
        recent = self._work_log_for_brain(count=3, cap=500)
        ask = f"Project: {name}\nGoal: {goal}"
        if known:
            ask += f"\nWhat's known about the project:\n{known}"
        if recent:
            ask += f"\nRecent work:\n{recent}"
        try:
            response = ollama.chat(model=self.active_model, stream=False,
                                   messages=[{"role": "system", "content": self.PLAN_DRAFT_SYSTEM},
                                             {"role": "user", "content": ask}],
                                   options=self._ollama_options(summary=True), keep_alive=self._keep_alive(),
                                   **self._think_switch())
            steps = plan.parse_draft(strip_emoji(str(self._response_content(response) or "")))  # no emoji (2026-12-16)
        except Exception:
            logger.exception("Could not draft a plan")
            steps = []
        if len(steps) < 2:
            return self._say_local(command, "I couldn't come up with clear steps for that. Try saying the goal a "
                                            "little differently.")
        draft = plan.Plan(Path("draft"), goal=goal,
                          steps=[plan.Step(n, text, brain, "todo", 0) for n, (text, brain) in enumerate(steps, 1)])
        replacing = " It replaces the current plan, which I'll keep beside it." if current is not None else ""
        # Keeping it is the plan's one yes for its brain switches (workbench W3), so the question says so.
        keep = ("Should I keep it, and switch brains for its steps without asking each time?"
                if plan.specialists(draft) else "Should I keep it?")
        if not self._confirm_by_voice(f"Here's a plan with {len(steps)} steps. {plan.spoken_steps(draft)}{replacing} "
                                      f"{keep} Say Hey BMO, yes, or just say no.",
                                      tag="PLAN", target=slug, timeout=float(config.GUI_APPROVAL_TIMEOUT_SECONDS)):
            return self._say_local(command, "Okay, I didn't save it.")
        plan.write_new(pm._workspace(slug), goal[:1].upper() + goal[1:], steps)
        if plan.specialists(draft):
            plan.approve(pm.project_dir(slug), plan.load(pm._workspace(slug)))
        self._plan_changed("new plan")
        try:
            worklog.WorkLog(pm.project_dir(slug)).add(worklog.entry(
                at=datetime.now(), brains=[self.active_profile_name], asked=f"Make a plan for {goal}.",
                answer=f"A plan with {len(steps)} steps, kept.", tools=[], files=[plan.FILE_NAME], checks=[],
                outcome="done"))
        except Exception:
            logger.exception("Could not log the new plan")
        return self._say_local(command, f"Saved. It's in the {name} project as PLAN.md. Say what's next to start.")

    def _plan_switches_ok(self, slug, current):
        """Whether the plan's one "Hey BMO, yes" covers its brain switches: given when the plan was kept, or asked for
        once here. True: switch without asking. False: the owner said no, so each switch asks, as before. None: no
        answer, so no switch this time."""
        from systems import plan
        folder = self.project_manager.project_dir(slug)
        if plan.approved(folder, current):
            return True
        declined = self._plan_switches_declined
        if declined is None:
            declined = self._plan_switches_declined = set()
        brains = plan.specialists(current)
        if (slug, current.goal) in declined or not brains:
            return False
        names = brains[0] if len(brains) == 1 else ", ".join(brains[:-1]) + " and " + brains[-1]
        if self._confirm_by_voice(f"This plan's steps use {names}. Can I switch brains for them without asking each "
                                  "time? Say Hey BMO, yes, or just say no.", tag="PLAN_SWITCHES", target=slug,
                                  timeout=float(config.GUI_APPROVAL_TIMEOUT_SECONDS)):
            plan.approve(folder, current)
            return True
        if getattr(self, "_last_confirm_outcome", "") != "declined":
            return None
        declined.add((slug, current.goal))
        return False

    def _handle_work_on_step(self, command):
        """'Work on the next step', 'do step 3' (workbench W3): BMO loads the brain the step needs (the plan's one yes
        covers the switch), gives it the step with the plan and the project's recent work, logs what it did, and goes
        back to Main unless the next step needs the same brain. BMO doesn't tick the step off: the owner does, until
        steps are checked (W4)."""
        from systems import plan, worklog
        said = self._normalize_command_text(command).strip(" .?!")
        found = self._WORK_ON_STEP.match(said)
        if not found:
            return False
        opened = self._open_plan()
        if opened is None:
            return False  # "let's do the next one" with no project open is conversation
        name, slug, current = opened
        if current is None:
            return self._say_local(command, f"There's no plan for {name} yet. Say make a plan for, and what you want "
                                            "to get done.")
        words = found.group("n")
        if words:
            number = self._plan_step_number(words)
            step = current.step(number) if number else None
            if step is None:
                return self._say_local(command, f"There's no step {words}. The plan has {len(current.steps)} steps.")
        else:
            step = current.next_step
            if step is None:
                return self._say_local(command, plan.spoken_next(current, name))
        main = config.MAIN_MODEL_PROFILE
        profile = plan.BRAIN_PROFILES.get(step.brain, main)
        if profile not in config.MODEL_PROFILES:
            profile = main
        what = step.text.rstrip(".")
        covered = None
        brains = self._project_brains()
        if profile != self.active_profile_name and brains == "manual":
            # Project mode, brains on Manual (2026-12-09): the owner's brain does the step.
            self._say_local(command, f"Step {step.number}, {what}, is for {step.brain}. Brains are on Manual, so the "
                                     f"{self._brain_menu_name(self.active_profile_name)} brain will do it.")
        elif profile != self.active_profile_name:
            # On Auto in project mode a step's brain needs no yes (2026-12-09); elsewhere the plan's one yes covers it.
            covered = True if brains == "auto" else self._plan_switches_ok(slug, current)
            if covered is None:
                return self._say_local(command, f"Okay, I didn't switch. Step {step.number} is still next.")
            self._say_local(command, f"Step {step.number}, {what}, is for {step.brain}. Loading it now.")
            ok, message = self._switch_profile(profile, plan_approved=covered, warm=False)
            if not ok:
                return self._say_local(command, "Okay, I'll stay on this brain." if message == "USER_DECLINED_MODEL_SWITCH"
                                       else message)
        else:
            self._say_local(command, f"Working on step {step.number}, {what}.")
        if plan.set_status(current, step.number, "working") is None:
            return self._say_local(command, plan.spoken_next(plan.load(current.path.parent) or current, name))
        pm = self.project_manager
        self._plan_step = {"number": step.number, "text": what, "step_text": step.text, "goal": current.goal,
                           "files": worklog.step_files(worklog.WorkLog(pm.project_dir(slug)).recent(50), step.number,
                                                       current.goal, step.text)}
        self._last_work_outcome = None
        try:
            self.respond(f"Work on step {step.number} of the plan: {what}.", preserve_project=True)
        finally:
            self._plan_step = None
        if self._last_work_outcome != "done" or self.stop_event.is_set():
            return True  # stopped or failed: the step stays marked as being worked on, and the brain stays loaded
        self._plan_changed(f"plan step {step.number} worked on")
        said = self._check_step(slug, name, step)
        self.state = State.RESPONDING
        self.speak(said)
        after = plan.load(pm._workspace(slug)) or current
        upcoming = next((s for s in after.steps if s.number != step.number and s.status in ("todo", "working")), None)
        stay = upcoming is not None and plan.BRAIN_PROFILES.get(upcoming.brain, main) == self.active_profile_name
        stay = stay or self._project_mode()  # project mode: the next step, or the next message, loads what it needs
        if self.active_profile_name != main and not stay and not getattr(self, "_manual_profile_pin", False):
            if covered is None:  # this step's brain was already loaded: the plan's yes still covers going back
                covered = plan.approved(pm.project_dir(slug), current)
            if covered:
                self._switch_profile(main, preload=True, plan_approved=True)
            else:
                self._return_to_main_after_specialist(self.active_profile_name)
        return True

    def _check_step(self, slug, name, step):
        """A step is ticked off only once it's checked (workbench W4), and the plan says how: the tests the brain ran,
        or ones BMO runs (asking first, as always, when they run code), or the checks a saved 3D part has already
        passed. A step with nothing to check, like an answer, waits for the owner's tick. What BMO says after."""
        from datetime import datetime
        from systems import plan, worklog
        pm = self.project_manager
        turn = self._last_work_turn or {}
        files = list(turn.get("files") or [])
        n = step.number
        if turn.get("checks"):
            kind, passed = turn["checks"][-1]["kind"], turn["checks"][-1]["passed"]
        elif (any(f.lower().endswith(".stl") for f in files)
              and any(t.get("name") in ("make_cad_part", "make_cad_model") and t.get("ok") for t in turn.get("tools") or [])):
            kind, passed = "part", True  # make_cad_* saves a part only once its size, hole and one-piece checks pass
        else:
            kind = self._check_kind_for(files)
            if kind is None:
                return f"Say mark step {n} done when it's finished."
            if not self._project_check_approved(kind):
                return f"Okay, I didn't run them. Say mark step {n} done if it's finished."
            output = pm.run_project_check(kind, config.PROJECT_TOOL_CHECK_TIMEOUT_SECONDS)
            passed = worklog.check_result(output)
            if passed is None:
                return f"I couldn't run the {kind} check. Say mark step {n} done if it's finished."
            current = plan.load(pm._workspace(slug))
            try:
                worklog.WorkLog(pm.project_dir(slug)).add(worklog.entry(
                    at=datetime.now(), brains=[self.active_profile_name], asked=f"Check step {n}.",
                    answer=f"The {kind} check {'passed' if passed else 'failed'}.", tools=[], files=[],
                    checks=[{"kind": kind, "passed": passed}], outcome="done", step=n,
                    goal=current.goal if current else "", step_text=step.text))
            except Exception:
                logger.exception("Could not log the step's check")
        words = "the part checks" if kind == "part" else f"the {kind} check"
        logger.info("PLAN step {} checked: {} {}", n, kind, "passed" if passed else "failed")
        if not passed:
            return f"{words[0].upper()}{words[1:]} failed, so step {n} stays open. Say work on the next step to try again."
        current = plan.load(pm._workspace(slug))
        target = current.step(n) if current else None
        if (target is None or target.status != "working" or target.text != step.text or target.brain != step.brain
                or plan.set_status(current, n, "done", f"checked: {'part checks' if kind == 'part' else kind} passed") is None):
            return f"Step {n} checked: {words} passed."
        self._plan_changed(f"plan step {n} checked and done")
        return f"Step {n} is done, and {words} passed. {plan.spoken_next(plan.load(pm._workspace(slug)), name)}"

    def _start_work_log(self):
        """A brain turn begins: start noting what happens in it, if a project is open."""
        pm = getattr(self, "project_manager", None)
        slug = getattr(pm, "active_slug", None) if pm is not None else None
        if pm is not None and hasattr(pm, "take_written"):
            pm.take_written()  # only what this turn writes
        self._turn_log = ({"project": slug, "brains": [self.active_profile_name], "tools": [], "checks": [], "files": []}
                          if slug else None)

    def _note_tool_for_work_log(self, name, arguments, output_text):
        record = getattr(self, "_turn_log", None)
        if not record:
            return
        from systems import worklog
        record["tools"].append({"name": str(name), "ok": worklog.tool_worked(output_text)})
        if name == "run_project_check":
            passed = worklog.check_result(output_text)
            if passed is not None:
                kind = str((arguments or {}).get("kind", "check")) if isinstance(arguments, dict) else "check"
                record["checks"].append({"kind": kind, "passed": passed})
                self.__dict__.setdefault("_project_check_evidence", []).append((kind, passed, self._code_revision()))
                tail = re.sub(r"\s+", " ", str(output_text)).strip()[-300:]
                self.__dict__.setdefault("_job_checks", {})[kind] = (passed, "" if passed else tail)
                if kind in self._FUNCTIONAL_CHECKS:
                    self._last_test_output = str(output_text)[-2000:]
        if name in ("make_cad_part", "make_cad_model"):
            try:
                stl = Path(json.loads(output_text).get("stl_path", ""))
                workspace = self.project_manager.active_workspace
                if workspace and stl.is_relative_to(workspace):
                    record["files"].append(stl.relative_to(workspace).as_posix())
            except (ValueError, TypeError, AttributeError):
                pass

    def _finish_work_log(self, user_input, full_response, *, failed=False, incomplete=False):
        """The turn is over and BMO has finished talking: write its entry, off the answer's path."""
        record, self._turn_log = getattr(self, "_turn_log", None), None
        if not record:
            return
        pm = self.project_manager
        files = record["files"] + (pm.take_written() if hasattr(pm, "take_written") else [])
        self.__dict__.setdefault("_job_files", []).extend(files)  # the whole job's, for its executable
        outcome = "done"
        if failed:
            outcome = "error"
        elif self._turn_cancelled():
            outcome = "stopped"
        elif incomplete:
            outcome = "incomplete"
        self._last_work_outcome = outcome
        self._last_work_turn = {"files": list(files), "checks": list(record["checks"]), "tools": list(record["tools"])}
        if not (full_response or files or record["tools"]) and outcome == "done":
            return
        from datetime import datetime
        from systems import worklog
        step = getattr(self, "_plan_step", None) or {}
        item = worklog.entry(at=datetime.now(), brains=record["brains"], asked=user_input, answer=full_response,
                             tools=record["tools"], files=files, checks=record["checks"], outcome=outcome,
                             step=step.get("number"), goal=step.get("goal", ""), step_text=step.get("step_text", ""))
        folder = pm.project_dir(record["project"])

        def write():
            try:
                worklog.WorkLog(folder).add(item)
                logger.info("WORKLOG {}: {} tools, {} files, {} checks, {}", record["project"], len(item["tools"]),
                            len(item["files"]), len(item["checks"]), outcome)
                self._refresh_project_page()
            except Exception:
                logger.exception("Could not write the project's work log")
        threading.Thread(target=write, name="bemo-worklog", daemon=True).start()
