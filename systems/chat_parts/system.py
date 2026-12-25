"""The computer itself: the Supervisor, updates, USB sticks, downloads and sound: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import os
import re
import threading
import time
from loguru import logger
from pathlib import Path
from systems.quiet_failures import noted
from systems.sound import host_sound
from systems.sound import needs_ok
from systems.sound import parse_sound_command
from systems.sound import plan_change
from systems.supervisor import SupervisorError
from systems.chat import State


class SystemPart:
    def _log_hardware_profile(self):
        logger.info(
            "Hardware: {} | {} | {}C/{}T | {:.1f} GiB RAM",
            config.HARDWARE.cpu_name,
            config.HARDWARE.profile_name,
            config.HARDWARE.physical_cores,
            config.HARDWARE.logical_cores,
            config.HARDWARE.ram_gb,
        )
        logger.info(
            "Auto tuning: Ollama={} threads, Whisper={} threads, TTS={} threads, context={} tokens",
            config.OLLAMA_NUM_THREAD,
            config.STT_CPU_THREADS,
            config.TORCH_NUM_THREADS,
            config.OLLAMA_NUM_CTX,
        )

    def _first_boot(self, phase=None):
        """The install screen (systems/first_boot.py), only while ~/.bemo/install/first-boot.json is open (the
        installer creates it; older installs never have one). No phase: just show it, with what's saved.
        A failure never stops BMO starting."""
        try:
            from systems.first_boot import ChatIO, FirstBootState, Setup
            state = FirstBootState.default()
            if state.active():
                setup = Setup(state, ChatIO(self), self.setup_view,
                              log=lambda msg, *args: logger.info(msg.replace("%s", "{}"), *args))
                if phase is None:
                    setup.show()
                    return
                logger.info("First boot: running the {} steps", phase)
                setup.run(phase)
        except Exception:
            logger.exception("First-boot steps failed; starting normally")
            self.setup_view.active = False

    def _announce_downloads_finished(self):
        """Once, at the first start after the background downloads and benchmark finished (installer I4)."""
        try:
            from systems.downloads import DownloadState, report
            state = DownloadState()
            if state.finished() and not state.data.get("announced"):
                self.speak(report(state))
                state.data["announced"] = True
                state.save()
        except Exception:
            logger.exception("Could not read the download progress")

    def _update_started(self):
        """A just-installed version got this far: from here only a crash undoes it, however long the setup takes."""
        try:
            from systems.updates import STARTED, UPDATE_ROWS, default_updater, spoken_version
            updater = default_updater()
            updater.mark_started()
            record = updater.state()
            if record.get("status") == STARTED:
                rows = list(UPDATE_ROWS)
                system_checked = record.get("system_packages_checked")
                if not system_checked:
                    rows.insert(6, rows.pop(3))  # Earlier updaters already ran Python setup and the self-test.
                self.update_view.open_update(rows, spoken_version(tuple(record.get("to_version") or ())))
                for key in ("signature", "backup", "checkout", "python", "test"):
                    self.update_view.row(key, "done")
                if system_checked:
                    self.update_view.row("system", "done")
                self.update_view.row("restart", "running", "Starting the new version")
        except Exception:
            logger.exception("Could not read the update state")

    def _announce_update_result(self):
        """Installer plan I5: confirm a just-installed update now that BMO is ready, or say it was undone."""
        view = getattr(self, "update_view", None)
        try:
            from systems.updates import default_updater
            message = default_updater().mark_ready(view.row) if view is not None else default_updater().mark_ready()
            if message:
                if view is not None and view.active:
                    view.message(message)
                self.speak(message)
        except Exception:
            logger.exception("Could not read the update state")
        finally:
            if view is not None:
                view.active = False
        try:
            # Downloads left unfinished carry on each time he wakes, not only at login (2026-12-12: an engine build
            # waiting for cmake would otherwise wait for the next login after the owner installed it).
            from systems.downloads import resume_if_unfinished
            if resume_if_unfinished():
                logger.info("Carrying on with unfinished downloads in the background")
        except Exception:
            logger.exception("Could not check the downloads")

    def _handle_emergency_call(self, command):
        found = self._EMERGENCY_CALL.match(re.sub(r"[,.!?]+", " ", str(command)).strip())
        if not found:
            return False
        number = re.sub(r"\s", "", found.group("who")) if re.match(r"[0-9]", found.group("who")) else ""
        number = {"nineoneone": "911"}.get(number, number) or ("911" if "nine one one" in found.group("who").lower() else "")
        logger.warning("EMERGENCY call asked for; BMO can't call")
        return self._say_local(command, f"I can't make phone calls. Please call {number or 'for help'} from a phone right away.")

    def _handle_coding_tools(self, command):
        """"Install the coding tools" (2026-12-22): after an update they're added once, behind one administrator prompt;
        if that prompt was missed or refused, this asks again instead of waiting for the next update."""
        if not self._CODING_TOOLS.match(self._plain_words(command)):
            return False
        from systems.updates import default_updater
        try:
            line = default_updater().start_coding_packages().strip()
        except Exception:
            logger.exception("Could not start the coding tools")
            line = ""
        logger.info("CODING TOOLS {}", "started" if line else "already there")
        return self._say_local(command, line or "The coding tools are all installed.")

    def _handle_update_command(self, command):
        """'Hey BMO, check for updates' (installer plan I5): signed releases only; installing needs Hey BMO, yes."""
        from systems.updates import UPDATE_ROWS, default_updater, is_update_request, spoken_check, spoken_version
        if not is_update_request(self._normalize_command_text(command)):
            return False
        self.state = State.RESPONDING
        if not self._current_turn_explicit_wake:
            return self._say_local(command, "Say, Hey BMO, check for updates.")
        self.speak("Let me check.")
        updater = default_updater()
        found = updater.check()
        logger.info("UPDATE check: {} {}", found.status, found.update.tag if found.update else found.detail)
        if found.status != "available":
            return self._say_local(command, spoken_check(found))
        if not self._confirm_by_voice(spoken_check(found), tag="UPDATE", target=found.update.tag):
            return self._say_local(command, "Okay, I won't update.")
        self.update_view.open_update(UPDATE_ROWS, spoken_version(found.update.version))
        try:
            return self._install_approved_update(command, updater, found.update)
        finally:
            if not self._update_restart_requested:
                self.update_view.active = False

    def _install_approved_update(self, command, updater, update):
        # Windows has no administrator prompt for an update (2026-12-23)
        self.speak("Updating." if os.name == "nt" else
                   "Updating. If I need Linux packages, approve the administrator prompt on screen.")
        result = updater.install(update, self.update_view.row)
        logger.info("UPDATE install {}: {}", update.tag, result)
        if not result.get("ok"):
            reason = {"self-test": "the new version failed its self-test", "packages": "its packages didn't install",
                      "system-packages": result.get("detail"), "unsigned": "I could not verify the release signature",
                      "update-state": "I couldn't save the update's recovery or verification state",
                      "local_changes": "my folder has changes that aren't saved in Git",
                      "stalled": "a step of it stopped answering",
                      "backup": "I couldn't make a backup first"}.get(result.get("reason"),
                                                                                         "something went wrong")
            if result.get("rolled_back") is False:  # going back failed too: say so, never "I'm still on ..."
                return self._say_local(command, f"The update didn't work, because {reason}, and going back to the "
                                                "version before failed too. I may not work properly until that's "
                                                "sorted out.")
            return self._say_local(command, f"The update didn't work, because {reason}. I'm still on the version I had.")
        self._archive_local_exchange(command, f"Installed {update.tag}; restarting.")
        self.update_view.row("restart", "running", "Restarting BMO")
        if result.get("finish_at_start"):   # Windows: his packages and the self-test at the restart (2026-12-23)
            self.speak("I'll finish the update while I restart. It can take a few minutes.")
            try:
                if self.supervisor is not None and self.supervisor.restart_for_update().get("ok"):
                    self._update_restart_requested = True
                    return True
            except SupervisorError:
                pass
            self.speak("The supervisor is not responding. Say, Hey BMO, reload yourself.")
            return True
        self.speak("The new version passed its test. I'll restart now.")
        try:
            result = self.supervisor.restart_bemo() if self.supervisor is not None else {}
            if result.get("ok"):
                self._update_restart_requested = True
                return True
        except SupervisorError:
            pass
        self.speak("The supervisor is not responding. Say, Hey BMO, reload yourself.")
        return True

    def _handle_learn_voice(self, command):
        """'Hey BMO, learn my voice' (installer plan I7): the first-boot voice enrollment again, any time."""
        normalized = self._normalize_command_text(command)
        if not re.match(r"^(?:please\s+)?(?:learn|train on|teach yourself|get to know|re learn|relearn)\s+my voice\b|"
                        r"^(?:set up|redo|do) (?:the )?voice (?:setup|training|enrollment)\b", normalized):
            return False
        if not self._current_turn_explicit_wake:
            return self._say_local(command, "Say, Hey BMO, learn my voice.")
        from systems.first_boot import ChatIO, VoiceStep
        outcome = VoiceStep().run(ChatIO(self))
        logger.info("VOICE enrollment: {}", outcome.result)
        self._archive_local_exchange(command, "Voice enrollment: " + ("done" if outcome.result.get("enrolled")
                                                                    else "kept the usual settings"))
        return True

    @staticmethod
    def _game_named(what):
        """One of BMO's games has exactly this name (not the launcher's close-enough match)."""
        try:
            from systems.games import GameLibrary, _norm
            wanted = _norm(what)
            return bool(wanted) and any(_norm(g.title) == wanted or _norm(Path(g.filename).stem) == wanted
                                        for g in GameLibrary(config.GAME_ROOT, config.APP_ROOT).scan())
        except Exception:
            noted("chat._game_named")
            return False

    def _handle_sort_downloads(self, command):
        """'Hey BMO, sort my downloads' (2026-10-28): games and movies from Downloads to where they go, once the owner
        says yes (systems/sort_downloads.py)."""
        from systems import sort_downloads as sorter
        if not sorter.is_request(command):
            return False
        downloads = sorter.downloads_folder()
        plan = sorter.plan(downloads, Path(config.MEDIA_DIRS[0]), Path(config.GAME_GAMECUBE_ROM_DIR),
                           skip=[config.APP_ROOT, config.DATA_ROOT], music_dir=Path(config.MUSIC_DIRS[0]) if config.MUSIC_DIRS else None)
        waiting = sum(1 for _, why in plan.skipped if why == "downloading")
        note = "" if not waiting else (" One is still downloading, so I'll leave it." if waiting == 1 else
                                       f" {waiting} are still downloading, so I'll leave them.")
        logger.info("SORT {}: {} to move, skipped {}", downloads, len(plan.moves),
                    [why for _, why in plan.skipped])
        if not plan.moves and waiting:
            return self._say_local(command, ("The only thing I found is still downloading" if waiting == 1 else
                                             f"The {waiting} things I found are still downloading")
                                   + ". Ask me again once it's finished.")
        if not plan.moves:
            return self._say_local(command, "I didn't find any games, movies or music to sort in Downloads.")
        one = sum(len(m.members) or 1 for m in plan.moves) == 1
        them, they, go, are = ("it", "it", "goes", "is") if one else ("them", "they", "go", "are")
        question = (f"I found {plan.summary()} in Downloads.{note} Should I move {them} where {they} {go}? "
                    "Say, Hey BMO, yes.")
        if not self._confirm_by_voice(question, tag="SORT", target=str(downloads)):
            return self._say_local(command, f"Okay, I left {them} where {they} {are}.")
        self.speak(f"Moving {them} now.")
        result = sorter.run(plan)
        moved, failed = result["moved"], result["failed"]
        places = []
        if moved["movie"] or moved["episode"]:
            places.append("the movies and shows are in your Videos folder")
        if moved["game"]:
            places.append("the games are in my games folder")
            try:
                self.supervisor.refresh_games()
            except SupervisorError:
                logger.warning("SORT: the Supervisor didn't refresh the game list")
        if moved.get("song"):
            places.append("the music is in your Music folder")
        said = " and ".join(places)
        line = f"Done. {said[:1].upper()}{said[1:]}." if places else "I couldn't move them."
        if failed:
            names = ", ".join(path.name for path, _ in failed[:3])
            line += f" {len(failed)} didn't move: {names}."
            logger.warning("SORT failures: {}", failed)
        logger.info("SORT moved {}", moved)
        return self._say_local(command, line)

    def _handle_speed_test(self, command):
        """'Hey BMO, run the speed test' (2026-11-01): finds the best thread count for this PC, with a stopwatch
        on his face, and uses the winner. This holds the turn, so he hears nothing until it's done. Stopping BMO part
        way saves nothing; he keeps what he had."""
        import hardware_autotune
        if not hardware_autotune.is_request(command):
            return False
        if self.active_profile_name != config.MAIN_MODEL_PROFILE:
            return self._say_local(command, "Switch me back to my main brain first, then ask me again.")
        if self.managed_display_active():
            return self._say_local(command, "Close the movie or game first, then ask me again. "
                                            "They'd throw the test off.")
        # Asked first (2026-12-22): "do a speed test" can mean the internet's, and this leaves him deaf for ten minutes.
        if not self._confirm_by_voice("That's my own speed test. It takes about ten minutes, and I won't hear you until "
                                      "it's done. Start it? Say, Hey BMO, yes.", tag="SPEED_TEST", target="threads"):
            return self._say_local(command, "Okay, I won't run it.")
        self.speak("Okay. This takes about ten minutes, and I won't hear you until I'm done.")
        result = {}

        def run():
            try:
                result.update(hardware_autotune.run_benchmark(force=True))
            except Exception:
                logger.exception("The speed test failed")

        worker = threading.Thread(target=run, name="bemo-speed-test", daemon=True)
        self._speed_testing = True
        worker.start()
        try:
            while worker.is_alive() and not self.stop_event.is_set():
                self.note_user_activity()  # no screensaver over the test: it would skew it and hide the symbol
                worker.join(2.0)
        finally:
            self._speed_testing = False
        threads = (result.get("record") or {}).get("chosen_ollama_threads")
        logger.info("SPEED TEST ok={} threads={} (was {})", result.get("ok"), threads, config.OLLAMA_NUM_THREAD)
        if not result.get("ok") or not threads:
            return self._say_local(command, "The speed test didn't finish, so I'm keeping the settings I had.")
        config.refresh_ollama_threads()
        try:
            self._warm_runtime_prompt()  # the test left the brain on its last thread count
        except Exception:
            logger.exception("Warm-up after the speed test failed")
        return self._say_local(command, f"Done. {threads} threads came out fastest, so I'm using that from now on.")

    def _handle_eject_usb(self, command):
        """'Hey BMO, eject the USB' (2026-11-01): really unmounts it (systems/usb_eject.py) and says so only
        once it has let go."""
        from systems import usb_eject
        if not usb_eject.is_request(command):
            return False
        from systems.games import discover_removable_drives
        roots = discover_removable_drives()
        if not roots:
            return self._say_local(command, "I don't see a USB stick plugged in.")
        results = [usb_eject.eject(root) for root in roots]
        logger.info("USB EJECT {}: {}", [str(root) for root in roots], results)
        self._back_to_face(closing=[root for root, result in zip(roots, results) if result["ok"]])
        if all(result["ok"] for result in results):
            return self._say_local(command, "Okay, it's safe to pull out now." if len(roots) == 1
                                   else f"Okay, all {len(roots)} are safe to pull out now.")
        if any(result.get("why") == "busy" for result in results):
            return self._say_local(command, "I couldn't eject it, because something's still using it. "
                                            "Close whatever's open from it and ask me again. Don't pull it out yet.")
        return self._say_local(command, "I couldn't eject it. Don't pull it out yet.")

    def _handle_sort_usb(self, command):
        """'Hey BMO, sort my USB' (2026-10-31): games, movies and shows off a USB stick to where they go,
        copied, once the owner says yes (systems/sort_downloads.py)."""
        from systems import sort_downloads as sorter
        if not sorter.is_usb_request(command):
            return False
        self._back_to_face()
        from systems.games import discover_removable_drives
        roots = discover_removable_drives()
        if not roots:
            return self._say_local(command, "I can't find a USB stick. Plug it in, give it a moment to show up, "
                                            "and ask me again.")
        plan = sorter.Plan()
        for root in roots:
            found = sorter.plan(root, Path(config.MEDIA_DIRS[0]), Path(config.GAME_GAMECUBE_ROM_DIR),
                                skip=[config.APP_ROOT, config.DATA_ROOT], settle=0, music_dir=Path(config.MUSIC_DIRS[0]) if config.MUSIC_DIRS else None)
            plan.moves += found.moves
            plan.skipped += found.skipped
        logger.info("SORT USB {}: {} to copy, skipped {}", [str(r) for r in roots], len(plan.moves),
                    [why for _, why in plan.skipped])
        if not plan.moves:
            there = " Everything on it is already here." if plan.skipped else ""
            return self._say_local(command, "I didn't find any games, movies or music to copy on the USB stick." + there)
        one = sum(len(m.members) or 1 for m in plan.moves) == 1
        them, they, go = ("it", "it", "goes") if one else ("them", "they", "go")
        question = (f"I found {plan.summary()} on the USB stick. Should I copy {them} where {they} {go}? "
                    "The stick stays as it is. Say, Hey BMO, yes.")
        if not self._confirm_by_voice(question, tag="SORT", target="USB"):
            return self._say_local(command, f"Okay, I left {them} on the stick.")
        self.speak(f"Copying {them} now. Big ones take a while.")
        result = sorter.run(plan, copy=True)
        moved, failed = result["moved"], result["failed"]
        places = []
        if moved["movie"] or moved["episode"]:
            places.append("the movies and shows are in your Videos folder")
        if moved["game"]:
            places.append("the games are in my games folder")
            try:
                self.supervisor.refresh_games()
            except SupervisorError:
                logger.warning("SORT USB: the Supervisor didn't refresh the game list")
        if moved.get("song"):
            places.append("the music is in your Music folder")
        said = " and ".join(places)
        line = f"Done. {said[:1].upper()}{said[1:]}." if places else "I couldn't copy them."
        if failed:
            line += f" {len(failed)} didn't copy: {', '.join(path.name for path, _ in failed[:3])}."
            logger.warning("SORT USB failures: {}", failed)
        logger.info("SORT USB copied {}", moved)
        return self._say_local(command, line)

    def _game_running(self):
        try:
            return "game-session" in (self.supervisor.status().get("apps") or {})
        except (SupervisorError, AttributeError):
            return False

    def _game_library_open(self):
        """ES-DE, the game library, is open (the Windows test, 2026-12-24: "close the game library" and "close games"
        got "That's already closed." and "The game is already closed." while it was)."""
        try:
            return "games" in (self.supervisor.status().get("apps") or {})
        except (SupervisorError, AttributeError):
            return False

    def _handle_downloads_question(self, command):
        """'Hey BMO, how are the downloads?' (installer plan I4); answered from the saved progress."""
        from systems.downloads import DownloadState, is_progress_question, report
        if len(str(command).split()) > 12 or not is_progress_question(command):
            return False
        state = DownloadState()
        if not state.data:
            import model_installer
            records = model_installer._load_state().get("models", {})
            missing = [m for m in model_installer.MODELS if not (records.get(m.alias) or {}).get("complete")]
            response = ("All my brains are downloaded." if not missing else
                        f"{len(missing)} of my brains aren't downloaded, and no download is running.")
        else:
            response = report(state)
        return self._say_local(command, response)

    def _supervisor_switch_model(self, model_name, *, preload=None, keep_alive=None):
        """Ask the parent supervisor to make one Bemo brain resident.

        Returns True when the supervisor completed the transition, False when a
        reachable supervisor rejected/failed the transition, and None when no
        supervisor is available so callers may use the direct Ollama fallback.
        """
        if not self.supervisor or not model_name:
            return None
        if preload is None:
            preload = config.SUPERVISOR_PRELOAD_MODELS_ON_SWITCH
        if keep_alive is None:
            keep_alive = self._keep_alive()
        try:
            result = self.supervisor.switch_model(
                model_name,
                preload=bool(preload),
                keep_alive=keep_alive,
                timeout=config.SUPERVISOR_MODEL_SWITCH_TIMEOUT_SECONDS,
            )
            if result.get("ok"):
                logger.info(
                    "Supervisor selected model {} (preloaded={})",
                    model_name,
                    result.get("preloaded"),
                )
                for warning in result.get("unload_warnings", ()):
                    logger.warning("Supervisor model-unload warning: {}", warning)
                return True
            self._last_model_switch_error = str(result.get("error") or "")
            logger.warning("Supervisor model switch failed: {}", self._last_model_switch_error)
        except SupervisorError:
            logger.warning("Supervisor unavailable; using direct Ollama lifecycle")
            return None
        except Exception:
            logger.exception("Supervisor model switch failed unexpectedly")
            return False
        return False

    def _handle_supervisor_command(self, command):
        if not config.ENABLE_SUPERVISOR or not self.supervisor:
            return False
        normalized = self._normalize_command_text(command)

        # Full-program lifecycle commands are deterministic Supervisor actions,
        # never Linux reboot/shutdown actions. They require an explicit Hey Bemo
        # on that turn. Every accepted utterance is wake-prefixed.
        # Plain "reboot." went to Main, who play-acted a reboot (live 2026-12-14). Not plain "restart": that's the movie's.
        if normalized.strip(" .!?") in {"reboot yourself", "reload yourself", "restart yourself", "reboot", "reload",
                                        "re boot", "reboot bmo", "reboot bemo", "restart bmo", "restart bemo",
                                        "reload bmo", "reload bemo", "reboot now", "reboot please", "go reboot",
                                        "reboot your self", "reload your self", "restart your self"}:
            self.state = State.RESPONDING
            if not self._current_turn_explicit_wake:
                self.speak("Say Hey Bemo, reload yourself.")
                return True
            self.speak("Reloading.")
            try:
                self.supervisor.restart_bemo()
            except SupervisorError:
                self.speak("The supervisor is not responding.")
            return True

        if self._COMPUTER_POWER.match(normalized.strip(" .!?")):
            # "Restart the computer" went to Main, who could play-act it (hunt 2026-12-22); the computer's power is never
            # BMO's (only his own reload and standby, above and below).
            return self._say_local(command, "I can't control the computer's power. Use its own menu for that.")
        # Plain "shut down" went to Main, who could play-act it as it did "reboot" (hunt 2026-12-22). Standby, as with
        # "shutdown yourself" (Hey BMO starts him again); never the computer's.
        if normalized.strip(" .!?") in {"shutdown yourself", "shut down yourself", "shut yourself down", "turn yourself off",
                                        "shut down", "shutdown", "power off", "power down", "go offline", "shut down bmo",
                                        "shut down bemo", "turn off bmo", "turn off bemo", "turn bmo off", "turn bemo off",
                                        "shut yourself off"}:
            self.state = State.RESPONDING
            if not self._current_turn_explicit_wake:
                self.speak("Say Hey Bemo, shutdown yourself.")
                return True
            self.speak("Going offline.")
            try:
                self.supervisor.stop_bemo()
            except SupervisorError:
                self.speak("The supervisor is not responding.")
            return True

        if normalized in {"confirm computer action", "approve computer action", "yes confirm computer action"}:
            result = None
            try:
                result = self.supervisor.confirm_computer_action(require_critical=False, timeout=max(30.0, config.COMPUTER_ACTION_TIMEOUT_SECONDS + 10.0))
                response = (
                    (self._note_written_file(result) or "Confirmed. The computer action completed.")
                    if result.get("ok")
                    else str(result.get("error") or "The computer action did not complete.")
                )
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            if isinstance(locals().get("result"), dict) and result.get("ok"):
                self._computer_action_pending = False
                self._computer_execution_succeeded = True
                if self.active_profile_name != config.MAIN_MODEL_PROFILE:
                    self._return_to_main_after_specialist(self.active_profile_name)
            return True

        if normalized in {"confirm critical computer action", "approve critical computer action"}:
            result = None
            try:
                result = self.supervisor.confirm_computer_action(require_critical=True, timeout=max(120.0, config.COMPUTER_ACTION_TIMEOUT_SECONDS + 90.0))
                response = (
                    (self._note_written_file(result) or "Confirmed. The critical computer action completed.")
                    if result.get("ok")
                    else str(result.get("error") or "The critical computer action did not complete.")
                )
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            if isinstance(locals().get("result"), dict) and result.get("ok"):
                self._computer_action_pending = False
                self._computer_execution_succeeded = True
                if self.active_profile_name != config.MAIN_MODEL_PROFILE:
                    self._return_to_main_after_specialist(self.active_profile_name)
            return True

        if normalized in {"cancel computer action", "cancel pending computer action", "do not do that computer action"}:
            result = None
            try:
                result = self.supervisor.cancel_computer_action()
                response = "Cancelled the pending computer action." if result.get("ok") else str(result.get("error") or "There was no pending computer action.")
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            if isinstance(result, dict) and result.get("ok"):
                self._computer_action_pending = False
                self._computer_action_pending_summary = ""
            return True

        if normalized in {"disable computer control", "disable full computer control", "lock computer control"}:
            try:
                result = self.supervisor.set_computer_control(False)
                response = "Full computer control is disabled." if result.get("ok") else "I couldn't disable computer control."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"enable computer control", "enable full computer control", "unlock computer control"}:
            try:
                result = self.supervisor.set_computer_control(True)
                response = "Full logged-in-user computer control is enabled." if result.get("ok") else "I couldn't enable computer control."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"computer control status", "is computer control enabled", "full computer control status"}:
            try:
                result = self.supervisor.computer_status()
                if result.get("ok"):
                    response = "Full computer control is enabled." if result.get("enabled") else "Full computer control is disabled."
                    if result.get("pending_count"):
                        response += f" There are {result.get('pending_count')} pending actions."
                else:
                    response = "Computer control status is unavailable."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "supervisor status",
            "system status",
            "what is running",
            "whats running",
            "what app is running",
        }:
            try:
                status = self.supervisor.status()
                running = sorted(status.get("apps", {}))
                app_text = ", ".join(running) if running else "no managed apps"
                model = status.get("active_model") or self.active_model
                response = f"Main control is online. {app_text} running. Model is {model}."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        game_import = (
            normalized in {
                "import games from usb", "import gamecube games from usb", "import roms from usb",
                "import games", "import roms", "add games from usb", "add roms from usb",
                "add the games from this usb", "add the games from this drive",
                "copy gamecube games from usb", "copy the gamecube games off this drive",
                "copy the games from this usb", "copy the roms from this usb",
            }
            or re.match(
                r"^(?:import|add|copy)\s+(?:the\s+|these\s+)?(?:gamecube\s+|game cube\s+)?(?:games|roms)"
                r"(?:\s+(?:from|off)\s+(?:this\s+|the\s+)?(?:usb|usb drive|drive|removable drive))?$",
                normalized,
            )
            is not None
        )
        if game_import:
            self.state = State.RESPONDING
            self.speak("Okay. I'll import the GameCube games from the removable drive.")
            self.state = State.THINKING
            try:
                result = self.supervisor.import_games_from_removable(
                    timeout=float(config.GAME_IMPORT_REQUEST_TIMEOUT_SECONDS)
                )
                imported = int(result.get("imported_count") or 0)
                duplicates = int(result.get("duplicate_count") or 0)
                errors = int(result.get("error_count") or 0)
                discovered = int(result.get("discovered_count") or 0)
                reason = str(result.get("reason") or "")
                if reason == "no-removable-drive":
                    response = "I can't find a readable removable drive."
                elif reason == "import-busy":
                    response = "A game import is already running."
                elif discovered == 0:
                    response = "I found the removable drive, but there were no supported GameCube ROM files on it."
                elif imported == 0 and duplicates > 0 and errors == 0:
                    response = f"All {duplicates} GameCube games I found are already in the library."
                else:
                    parts = []
                    if imported:
                        parts.append(f"imported {imported} game{'s' if imported != 1 else ''}")
                    if duplicates:
                        parts.append(f"skipped {duplicates} duplicate{'s' if duplicates != 1 else ''}")
                    if errors:
                        parts.append(f"{errors} failed")
                    response = "Game import finished: " + ", ".join(parts) + "."
                    if result.get("frontend_refreshed"):
                        response += " I refreshed the game library screen too."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"rescan games", "refresh games", "refresh game library", "rescan game library"}:
            try:
                result = self.supervisor.refresh_games()
                if result.get("ok"):
                    response = f"I found {int(result.get('count') or 0)} GameCube games."
                    if result.get("frontend_refreshed"):
                        response += " I refreshed the game library screen too."
                else:
                    response = str(result.get("error") or "I couldn't rescan the game library.")
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"what games do i have", "what games are installed", "list games", "game library status",
                          # "How many games do I have?" (hunt 2026-12-22: Main, which can only guess)
                          "how many games do i have", "how many games are there", "how many games have i got",
                          "how many games do you have", "how many video games do i have"}:
            try:
                result = self.supervisor.list_games()
                if result.get("ok"):
                    games = result.get("games") or []
                    gamecube = sum(1 for item in games if item.get("system") == "gamecube")
                    response = f"I found {gamecube} GameCube games."
                else:
                    response = str(result.get("error") or "I couldn't scan the game library.")
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # Over the game's sound Whisper hears "close" as post/clothes/closed (live 2026-10-20: "post the game"); many
        # ways to say it, and while a game is on a plain "close" / "quit" / "close again" too (2026-10-28).
        from systems import media_phrases
        if media_phrases.close_game(command) or (media_phrases.close_game(command, game_on=True)
                                                 and self._game_running()):
            try:
                result = self.supervisor.close_game()
                self._watch_started_at = None
                response = "The game is already closed." if result.get("already_stopped") else "Closed the game."
                if result.get("already_stopped") and re.search(r"\bgames\b", self._plain_words(command)) \
                        and self._game_library_open():
                    # "close games" with no game of its own on: the game library, which BMO calls games
                    result = self.supervisor.close_app("games")
                    response = "Closed games." if result.get("ok") else "I couldn't close games."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # "What game is this?" while one is on (hunt 2026-12-22: "I'll answer that once the game is off").
        if self._WHAT_GAME.match(normalized.strip(" .!?")) and getattr(self, "_game_title", None) and self._game_running():
            return self._say_local(command, f"This is {self._game_title}.")

        # "play Zelda", "let's play Smash Bros", "fire up Custom Robo" (2026-10-28): with "play" / "launch" a game was
        # meant; with "start", "open", "boot", "load" only if it is one of BMO's games (so "open Firefox" stays an app).
        if re.fullmatch(r"replay (?:it|that|this|the song|that song|this song)", normalized.strip(" .!?")):
            return self._play_by_name(command, "it again", True)
        game = media_phrases.game_request(command)
        if game and self._play_by_name(command, game[0], game[1]):
            return True
        if game and not game[1]:
            try:
                from systems.games import GameLibrary
                found, _ = GameLibrary(config.GAME_ROOT, config.APP_ROOT).find(game[0])
            except Exception:
                logger.exception("Could not look through the games")
                found = None
            if found is None:
                game = None
        if game:
            query = re.sub(r"^me (?=\w)", "", game[0])  # "play me Zelda" (hunt 2026-12-22)
            try:
                result = self.supervisor.launch_game(query)
                if result.get("ok"):
                    self._watch_started_at = time.monotonic()
                    if getattr(self, "library_view", None) is not None:
                        self._close_screen(self.library_view)
                    title = (result.get("game") or {}).get("title") or query
                    self._game_title = title  # for "what game is this?"
                    self._quiet_music_for_watching()
                    response = f"Launching {title}."
                else:
                    candidates = result.get("candidates") or []
                    if candidates:
                        names = ", ".join(item.get("title", "") for item in candidates[:4])
                        response = f"I found more than one possible match: {names}. Say the more specific game name."
                    else:
                        response = f"I couldn't find {query} in your movies, music or games."
            except SupervisorError:
                response = "The supervisor is not responding."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"list apps", "list programs", "what apps can you launch"}:
            names = ", ".join(sorted(config.SUPERVISOR_APPS)) or "none"
            response = f"I can manage {names}."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        launch = re.match(r"^(?:launch|open|start|boot|boot up|run)\s+(.+)$", normalized)
        if launch:
            app = self._match_supervisor_app(launch.group(1))
            if app:
                try:
                    result = self.supervisor.launch_app(app)
                    if result.get("ok"):
                        response = f"{app} is already open." if result.get("already_running") else f"Launching {app}."
                    else:
                        response = f"I couldn't launch {app}."
                        logger.warning("Supervisor app launch failed: {}", result.get("error"))
                except SupervisorError:
                    response = "The supervisor is not responding."
                self.state = State.RESPONDING
                self.speak(response)
                self._archive_local_exchange(command, response)
                return True

        if self._handle_gui_command(command):
            return True

        if self._handle_app_launch(command, normalized):
            return True

        close = re.match(r"^(?:close|quit|stop|exit|shut down|shutdown)\s+(.+)$", normalized)
        if close:
            app = self._match_supervisor_app(close.group(1))
            if app:
                try:
                    result = self.supervisor.close_app(app)
                    if result.get("ok"):
                        response = f"{app} is already closed." if result.get("already_stopped") else f"Closed {app}."
                    else:
                        response = f"I couldn't close {app}."
                        logger.warning("Supervisor app close failed: {}", result.get("error"))
                except SupervisorError:
                    response = "The supervisor is not responding."
                self.state = State.RESPONDING
                self.speak(response)
                self._archive_local_exchange(command, response)
                return True

        if self._handle_app_window_command(command, normalized):
            return True

        return False

    def _handle_sound_command(self, command):
        """Settings plan S1: "volume up", "set the volume to 40", "mute", "use the TV for sound"."""
        if not getattr(config, "ENABLE_SOUND_COMMANDS", True):
            return False
        parsed = parse_sound_command(command)
        if not parsed:
            return False
        if getattr(self, "_sound", None) is None:
            self._sound = host_sound() or False
        sound = self._sound
        if not sound:
            return self._say_local(command, "I can't change the sound on this computer yet.")
        try:
            current = sound.current()
            if current is None:
                return self._say_local(command, "I can't find a sound output.")
            kind = parsed["kind"]
            if kind == "query":
                muted = " but muted" if current.muted else ""
                return self._say_local(command, f"The volume is {current.volume} percent{muted}, on {current.spoken}.")
            if kind == "list":
                names = [o.spoken for o in sound.outputs()]
                listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
                return self._say_local(command, f"Sound can play through {listed}. Right now it's {current.spoken}.")
            if kind == "mute":
                if current.muted:
                    return self._say_local(command, "The sound is already muted.")
                # Said first: once muted, BMO can't be heard either.
                self._say_local(command, "Muting. Say Hey BMO, unmute, to hear me again.")
                after = sound.set_mute(True)
                logger.info("SOUND muted={}", after.muted if after else None)
                return True
            if kind == "unmute":
                after = sound.set_mute(False)
                return self._say_local(command, f"Sound is back on, at {after.volume} percent." if after and not after.muted
                                       else "I tried to unmute, but it still reads as muted.")
            if kind == "output":
                outputs = sound.outputs()
                scored = sorted(((o.matches(parsed["target"]), o) for o in outputs), key=lambda x: -x[0])
                if not parsed.get("explicit", True) and (not scored or scored[0][0] < 1.0):
                    return False  # "switch back to coding": not about sound
                names = " and ".join(o.spoken for o in outputs)
                if not scored or scored[0][0] == 0:
                    return self._say_local(command, f"I don't have a sound output called {parsed['target']}. I have {names}.")
                if len(scored) > 1 and scored[1][0] == scored[0][0]:
                    return self._say_local(command, f"Which one: {names}?")
                best = scored[0][1]
                if best.default:
                    return self._say_local(command, f"Sound is already playing through {best.spoken}.")
                after = sound.use_output(best)
                if not after or after.name != best.name:
                    return self._say_local(command, f"I tried, but sound is still on {current.spoken}.")
                logger.info("SOUND output -> {}", best.name)
                return self._say_local(command, f"Sound now plays through {after.spoken}.")
            target = plan_change(current.volume, parsed)
            if target == current.volume and not (current.muted and target > 0):
                return self._say_local(command, f"The volume is already at {target} percent.")
            if needs_ok(current.volume, target):
                why = (f"That's a big jump, from {current.volume} to {target} percent." if target - current.volume > 30
                       else f"That's loud: {target} percent.")
                if not self._confirm_by_voice(f"{why} OK? Say Hey BMO, yes, or just say no.", tag="SOUND_APPROVAL",
                                              target=str(target)):
                    return self._say_local(command, f"Okay, I'll leave it at {current.volume} percent.")
            after = sound.set_volume(target)
            if current.muted and target > current.volume:
                after = sound.set_mute(False)  # turning it up means you want to hear it
            logger.info("SOUND volume {} -> {} (read back {})", current.volume, target, after.volume if after else None)
            if after is None or abs(after.volume - target) > 2:
                return self._say_local(command, f"I tried to set {target} percent, but it reads {after.volume if after else 'nothing'}.")
            muted = " It's still muted; say unmute to hear it." if after.muted else ""
            return self._say_local(command, f"Volume is {after.volume} percent.{muted}")
        except RuntimeError as exc:
            logger.warning("SOUND change failed: {}", exc)
            return self._say_local(command, "I couldn't change the sound just now.")

    def _handle_maintenance_command(self, command):
        normalized = self._normalize_command_text(command)
        # As Whisper writes it (2026-12-15: "back up BMO" and "backup BMO" weren't recognised, only "backup bemo").
        normalized = re.sub(r"\b(?:bmo|beemo|b m o)\b", "bemo", re.sub(r"\bback up\b", "backup", normalized))
        # Never a bare "back up": over a movie that means going back.
        normalized = re.sub(r"^(?:(?:make|do|run|start) a (?:full )?backup|(?:full )?backup(?: of)? (?:everything|all|my data|"
                            r"my stuff|bemo|yourself))$", "backup bemo", normalized)
        normalized = re.sub(r"^(?:make a |do a )?(?:full )?backup(?: of)?(?: (?:everything|bemo|yourself))? to "
                            r"(?:the )?(?:usb|usb drive|usb stick|drive)$", "backup bemo to usb", normalized)

        if normalized in {
            "backup bemo",
            "backup bemo to usb",
            "backup everything to usb",
            "backup everything to drive",
            "full bemo backup",
        }:
            self.state = State.THINKING
            try:
                result = self.backup_manager.create(
                    memory_store=self.memory_store,
                    create_zip=config.FULL_BACKUP_CREATE_ZIP,
                )
                if result.get("ok"):
                    response = "Full Bemo backup completed and verified on the removable drive."
                elif result.get("reason") == "no-removable-drive":
                    response = "I can't find a writable removable drive for the backup."
                else:
                    response = "The full Bemo backup failed verification."
            except Exception:
                logger.exception("Full Bemo backup failed")
                response = "I couldn't complete the full Bemo backup."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "enable bemo autostart",
            "enable bemo auto start",
            "start bemo on boot",
            "start on boot",
        }:
            result = self.autostart_manager.enable()
            response = (
                "My standby supervisor will start automatically when you log in."
                if result.get("ok")
                else "I couldn't enable Bemo autostart on this system."
            )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "disable bemo autostart",
            "disable bemo auto start",
            "do not start bemo on boot",
            "dont start bemo on boot",
        }:
            result = self.autostart_manager.disable()
            response = (
                "Bemo autostart is disabled."
                if result.get("ok")
                else "I couldn't disable Bemo autostart on this system."
            )
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "is bemo autostart enabled",
            "is bemo auto start enabled",
            "bemo autostart status",
        }:
            result = self.autostart_manager.status()
            if not result.get("ok"):
                response = "Bemo autostart status isn't available on this system."
            else:
                response = "Bemo autostart is enabled." if result.get("enabled") else "Bemo autostart is disabled."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "windows screensaver status",
            "screen saver status",
            "screensaver status",
        }:
            status = self.windows_screensaver.status()
            if status.get("running"):
                current = Path(str(status.get("current"))).name
                response = f"The Windows screensaver {current} is running."
            elif not status.get("wine_available"):
                response = "Windows screensavers are enabled, but Wine is not installed."
            elif int(status.get("discovered_count") or 0) <= 0:
                response = "Windows screensavers are enabled, but I have not found any SCR files yet."
            else:
                response = f"Windows screensavers are ready. I found {status.get('discovered_count')} SCR files."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "what task was i working on",
            "what task were we working on",
            "unfinished task",
            "active task",
        }:
            task = self._resumable_task()
            if task:
                request = self._normalize_spaces(str(task.get("original_request", "")))
                words = request.split()
                if len(words) > 20:
                    request = " ".join(words[:20]) + "..."
                response = f"The unfinished task is: {request}"
            else:
                response = "There isn't an unfinished task."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {"resume task", "continue task", "resume unfinished task"}:
            task = self._resumable_task()
            if not task:
                response = "There isn't an unfinished task to resume."
                self.state = State.RESPONDING
                self.speak(response)
                self._archive_local_exchange(command, response)
                return True
            self.respond(
                str(task.get("original_request", "")),
                resume_task_id=str(task.get("id")),
            )
            return True

        return False

    def _computer_control_description(self):
        """computer_control's description for a coding brain on a project job (2026-12-15): files and programs only,
        without the mouse, keyboard and desktop actions it never uses there (about 1,700 characters every turn). ''
        elsewhere, for the full one."""
        profile = getattr(self, "active_profile", None) or {}
        try:
            in_project = bool(profile.get("project_tools") and self._project_mode())
        except Exception:
            noted("chat._computer_control_description")
            in_project = False
        if not in_project:
            return ""
        return ("Use the computer through the Supervisor. Actions and args: status {}; list {path,limit}; read_text "
                "{path,start_line,start_column,max_lines,max_bytes}; write_text {path,content}; append_text "
                "{path,content} (adds to the end: big files in parts); mkdir {path,parents,exist_ok}; copy/move "
                "{path,destination}; delete {path,recursive}; processes {query,limit}. For files in the open project, "
                "use the project tools; they need no OK. Programs don't run during a project job: test with "
                "run_project_check. Never claim an action you didn't do.")

    def _update_input_locked(self):
        view = getattr(self, "update_view", None)
        return bool(view and view.active)
