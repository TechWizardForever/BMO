import re
from collections import deque
import functools
import inspect
import os
import queue
import socket
import subprocess
import threading
import time
from enum import Enum
from pathlib import Path

# Import config before NumPy/Torch-related packages so hardware.py can cap
# common math thread pools first even if this module is launched directly.
import config

import numpy as np
import http.client  # noqa: F401 (tests reach http.client through systems.chat)
import ollama
import pygame
import speech_recognition as sr
from loguru import logger

from systems.adapters.xrandr import XrandrBackend
from systems.persistence import MemoryStore
from systems.projects import ProjectManager, _sha256
from systems.tasks import TaskLedger
from systems.assets import FileLocator
from systems.backup import FullBackupManager
from systems.autostart import AutostartManager
from systems.supervisor import SupervisorClient, SupervisorError
from systems.context_policy import (
    READ_ONLY_PROJECT_TOOLS,
    tool_names_for_request, authorize_route, firmware_authoring_only, FIRMWARE_HOST_TOOLS,
)
from systems.windows_screensaver import WindowsScreensaverManager
from systems.first_boot import SetupView
from systems.desktop_idle import DesktopIdleMonitor
from systems.sound import host_sound
from systems import desktop_settings
from systems.typing_box import BrainPicked, Clicked, DropHint, ProjectAction, Typed
from systems.turn_speech import ends_in_sentence, completed_prefix, strip_emoji
from systems.grounding import CLOCK_TOPICS, HONEST_REPLIES, clock_reply, live_data_topic
from systems.sound_alikes import put_right
from systems.engineering import EngineeringToolkit, ENGINEERING_TOOL_NAMES, engineering_tool_schemas
from systems.vision_tools import VisionToolkit, vision_tool_schemas
from systems.diagnostics import HardwareDiagnostics, diagnostics_tool_schema
from systems.reference_library import TechnicalReferenceLibrary, reference_library_tool_schema
from systems.instruments import InstrumentManager, instrument_tool_schema
from systems.telemetry import TelemetryLogger, telemetry_tool_schema
from systems.display import DisplayManager
from systems.interface import InterfaceSettings
from systems.voice import prepare_spoken_text
from voice_commands import VoiceSessionGate, compact_spoken_summary
from systems.quiet_failures import noted


def _abort_ollama_request(client) -> int:
    """Shut down the sockets of a per-request ollama.Client from another thread.

    Closing the httpx client does not interrupt a blocked read; shutting the
    socket down does, and Ollama then stops generating (measured 2026-10-18:
    abort in <0.1 s, next request served in 0.6 s). Uses httpx/httpcore
    internals defensively; returns how many sockets were shut down. On Windows
    a shutdown doesn't end a read that's waiting, so the socket is closed too
    (found running the tests on Windows Python, 2026-12-23).
    """
    import os
    import socket
    pool = getattr(getattr(getattr(client, "_client", None), "_transport", None), "_pool", None)
    count = 0
    for conn in list(getattr(pool, "connections", []) or []):
        sock = getattr(getattr(getattr(conn, "_connection", None), "_network_stream", None), "_sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
                count += 1
                if os.name == "nt":
                    sock.close()
            except OSError:
                pass
    return count


def _shutdown_http_request(request):
    sock = (request or {}).get("sock")
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
            if os.name == "nt":  # a shutdown doesn't end a waiting read there (as _abort_ollama_request)
                sock.close()
        except OSError:
            pass


class State(Enum):
    READY = 0
    LISTENING = 1
    THINKING = 2
    RESPONDING = 3
    TALKING = 4
    DONE = 5




class _Caption:
    """Goes down the audio queue just before a sentence's sound, so captions change as that sentence starts playing."""

    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text


def _tools_as_sent(tools):
    """Tool definitions in the form the ollama library sends a turn's (its Tool model leaves out what it doesn't have,
    like a "minimum"), for a request BMO sends itself: the tools come first in what the brain reads, so any difference
    makes it read the whole chat again (2026-12-13: 10 minutes for Heavy Coding's tidy-up)."""
    from ollama._client import _copy_tools
    return [tool.model_dump(exclude_none=True) for tool in _copy_tools(tools)]


def _one_system_message(messages):
    """The same prompt for a brain whose chat format keeps only its first system message (Qwen3-Coder in Ollama 0.40.5,
    measured 2026-12-09): the system messages before the chat joined into one, and a later one put at the start of the
    user message right after it, or sent as a user message when nothing follows. The words are unchanged."""
    out, waiting = [], []
    for message in messages:
        if message.get("role") == "system":
            if out and all(m.get("role") == "system" for m in out):
                out[0] = {**out[0], "content": f"{out[0]['content']}\n\n{message.get('content', '')}"}
            elif not out:
                out.append(dict(message))
            else:
                waiting.append(str(message.get("content", "")))
            continue
        if waiting and message.get("role") == "user":
            message = {**message, "content": "\n\n".join(waiting + [str(message.get("content", ""))])}
            waiting = []
        elif waiting:
            out.append({"role": "user", "content": "\n\n".join(waiting)})
            waiting = []
        out.append(message)
    if waiting:
        out.append({"role": "user", "content": "\n\n".join(waiting)})
    return out


class _StreamingSpeechPipeline:
    """Ollama text -> persistent Piper voice -> bounded live PCM audio pipeline.

    Piper streams sentence-sized synthesis chunks without temporary WAVs.
    The existing PortAudio/lip-sync worker remains unchanged.
    """

    _STOP = object()

    def __init__(self, chat):
        self.chat = chat
        self.text_queue = queue.Queue()
        self.audio_queue = queue.Queue(maxsize=max(2, int(config.TTS_PCM_QUEUE_CHUNKS)))
        self.cancelled = threading.Event()
        self._started = False
        self._finished = False
        self._queued_any = False
        self._tts_thread = threading.Thread(
            target=self._tts_worker, name="bemo-stream-tts", daemon=True
        )
        self._audio_thread = threading.Thread(
            target=self._audio_worker, name="bemo-stream-audio", daemon=True
        )

    @property
    def queued_any(self):
        return self._queued_any

    def _stop_requested(self):
        return (
            self.cancelled.is_set()
            or self.chat.stop_event.is_set()
            or self.chat._turn_cancelled()
            or not self.chat._voice_on()
        )

    def _start(self):
        if self._started:
            return
        self._started = True
        self._audio_thread.start()
        self._tts_thread.start()

    def enqueue(self, text):
        chunk = str(text or "").strip()
        if not chunk or self._stop_requested():
            return False
        self._start()
        self._queued_any = True
        self.text_queue.put(chunk)
        spoken = getattr(self.chat, "_spoken_now", None)
        if isinstance(spoken, list):
            spoken.append(chunk)  # what he said this turn, for "repeat what you just said" (2026-12-22)
        return True

    def cancel_pending(self):
        self.cancelled.set()

    def finish(self):
        if self._finished:
            return
        self._finished = True
        if not self._started:
            return
        self.text_queue.put(self._STOP)
        self._tts_thread.join()
        self._audio_thread.join()

    def _put_audio(self, item):
        while not self.chat.stop_event.is_set():
            if not self._audio_thread.is_alive():
                return False
            try:
                self.audio_queue.put(item, timeout=0.10)
                return True
            except queue.Full:
                if self.cancelled.is_set() and item is not self._STOP:
                    return False
        return False

    def _tts_worker(self):
        try:
            tts = self.chat._ensure_tts_loaded()
            utterance_index = 0
            while not self.chat.stop_event.is_set():
                item = self.text_queue.get()
                if item is self._STOP:
                    break
                if self._stop_requested():
                    continue
                utterance_index += 1
                started = time.monotonic()
                first_pcm = True
                try:
                    spoken = prepare_spoken_text(str(item))
                    pcm_chunks = tts.stream(spoken, stop_requested=self._stop_requested)
                    for pcm_chunk in pcm_chunks:
                        if self._stop_requested():
                            break
                        if first_pcm:
                            self._put_audio(_Caption(str(item)))
                            self.chat._tracer().mark("first_audio")
                            logger.info(
                                "TTS utterance {} first PCM in {:.2f}s ({} words)",
                                utterance_index,
                                time.monotonic() - started,
                                len(str(item).split()),
                            )
                            first_pcm = False
                        if not self._put_audio(pcm_chunk):
                            break
                    if not first_pcm:
                        logger.info(
                            "TTS utterance {} token stream complete in {:.2f}s",
                            utterance_index,
                            time.monotonic() - started,
                        )
                except Exception:
                    logger.exception("Streaming Piper synthesis failed")
                    self.cancelled.set()
                    break
        finally:
            self._put_audio(self._STOP)

    def _audio_worker(self):
        played_any = False
        pa = None
        stream = None
        sample_rate = None
        last_write_end = None
        try:
            import pyaudio

            pa = pyaudio.PyAudio()
            while not self.chat.stop_event.is_set():
                try:
                    item = self.audio_queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                if item is self._STOP:
                    break
                if self.cancelled.is_set() or not self.chat._voice_on():
                    continue
                if isinstance(item, _Caption):
                    self.chat._set_caption(item.text)
                    continue

                if stream is None:
                    sample_rate = int(item.sample_rate)
                    stream = pa.open(
                        format=pyaudio.paInt16,
                        channels=1,
                        rate=sample_rate,
                        output=True,
                        frames_per_buffer=int(config.TTS_PCM_FRAMES_PER_BUFFER),
                    )
                    self.chat._reset_lip_sync_stream(sample_rate)
                    self.chat.count = 0.0
                    self.chat.state = State.TALKING
                    logger.info("Live PCM audio stream opened at {} Hz", sample_rate)
                elif int(item.sample_rate) != sample_rate:
                    raise RuntimeError(
                        f"TTS sample rate changed mid-stream: {item.sample_rate} != {sample_rate}"
                    )

                if last_write_end is not None:
                    gap = max(0.0, time.monotonic() - last_write_end)
                    if gap >= 0.05:
                        logger.info("Live PCM buffer starvation gap: {:.2f}s", gap)

                audio = np.asarray(item.audio, dtype=np.float32).reshape(-1)
                self.chat._append_lip_sync_pcm(audio, sample_rate)
                pcm16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2", copy=False)
                stream.write(
                    pcm16.tobytes(),
                    num_frames=len(pcm16),
                    exception_on_underflow=False,
                )
                played_any = True
                last_write_end = time.monotonic()
        except Exception:
            logger.exception("Live PCM audio playback failed")
            self.cancelled.set()
        finally:
            self.chat._set_caption("")
            if stream is not None:
                try:
                    stream.stop_stream()
                except Exception:
                    noted("chat._audio_worker")
                    pass
                try:
                    stream.close()
                except Exception:
                    noted("chat._audio_worker")
                    pass
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    noted("chat._audio_worker")
                    pass
            if played_any and not self.chat.stop_event.is_set():
                self.chat.state = State.RESPONDING
                self.chat.stop_event.wait(config.POST_SPEECH_COOLDOWN_SECONDS)

# Clipboard controls: only when the owner asked for pasting/copying.
# After about 3 s of quiet a memo asks "Are you done?" (the owner's design, 12-12); "end memo" ends it at once. This,
# plus the 1.1 s BMO already waits to know a phrase is over, is that 3 s (measured end to end: 3.2 s).
MEMO_QUIET_SECONDS = 2
MEMO_START_SECONDS = 10  # but waits this long for its first words after "Go ahead"
MEMO_ANSWER_SECONDS = 8  # "Are you done?": no answer in this long saves the memo (nobody's there)
MEMO_MOST_SECONDS = 600  # and is never longer than this
SYSTEM_PYTHON = "/usr/bin/python3"  # the desktop's own Python, with GTK, for BMO's file chooser (tools/pick_files.py)
_CLIPBOARD_CONTROL = re.compile(r"\b(?:paste|clipboard|copy|cut)\b", re.IGNORECASE)

# A promise to act with no tool call behind it ("I'll find and click it. One moment.").
_PROMISED_GUI_ACTION = re.compile(r"\b(?:I'?ll|I will|let me|one moment|just a moment|give me a (?:second|moment)|"
                                  r"on it|working on it)\b", re.IGNORECASE)

# Tool calls written out as words instead of made ("act Text Editor, id=19, kind=set_text").
_PSEUDO_TOOL_TEXT = re.compile(r"^\s*(?:plan|act|observe|close|click_seen)\b[^\n]{0,80}(?:\bid\s*[=:]\s*\d|"
                               r"\bkind\s*[=:]|\bsummary\s*[=:]|\btarget\s*[=:])|^\s*(?:plan|click_seen)\s*:|\bVERIFIED:",
                               re.IGNORECASE | re.MULTILINE)


# Chat is made of parts, each a class in systems/chat_parts it inherits (2026-12-22);
# they're imported here because they need the names above.
from systems.chat_parts.cad import CadPart  # noqa: E402
from systems.chat_parts.speaking import SpeakingPart  # noqa: E402
from systems.chat_parts.memory import MemoryPart  # noqa: E402
from systems.chat_parts.time_weather import TimeWeatherPart  # noqa: E402
from systems.chat_parts.hearing import HearingPart  # noqa: E402
from systems.chat_parts.media import MediaPart  # noqa: E402
from systems.chat_parts.system import SystemPart  # noqa: E402
from systems.chat_parts.apps import AppsPart  # noqa: E402
from systems.chat_parts.screen import ScreenPart  # noqa: E402
from systems.chat_parts.projects import ProjectsPart  # noqa: E402
from systems.chat_parts.brains import BrainsPart  # noqa: E402


class Chat(CadPart, SpeakingPart, MemoryPart, TimeWeatherPart, HearingPart, MediaPart, SystemPart, AppsPart,
           ScreenPart, ProjectsPart, BrainsPart):
    """Conversation, local STT, Ollama, TTS, and lip-sync audio analysis.

    The renderer still owns the visual animation. This class only prepares the
    same timing/frequency data that the original sprite renderer consumes.
    """
    # Set as he runs; a Chat made without __init__ (the tests make them) reads these until then. They were
    # getattr(self, name, default) calls all over this file (2026-12-22).
    _agent_request = _computer_action_pending_summary = _computer_execution_last_error = _last_spoken = ''
    _last_test_output = ''
    _context_cuts = _copying = _cut_off_saves = _last_prompt_chars = _live_last_reply = _routing_hops_in_turn = 0
    _thinking_notices_said = _turn_owner_walls = 0
    _chat_full_after = _compact_required_after = _idle_since = _music_status_due = _repeat_waiting = 0.0
    _unread_part_at = 0.0
    _brain_refused = _calibrating = _compacting_required = _computer_execution_attempted = False
    _computer_execution_succeeded = _last_turn_project = _music_now = _music_status_busy = False
    _offer_detailed_scan = _owner_steps_asked = _parts_menu_busy = _project_package_declined = _speed_testing = False
    _switch_tidy_running = _thinking_looped = _turn_snapshot_ok = _turn_was_handled = False
    _update_restart_requested = _woken = False
    _active_microphone = _attached_project = _brain_choice_cache = _caption_started = _compact_warned = None
    _compaction_cancel = _compaction_request = _compaction_thread = _files_home = _fit_ratio = _fit_sent = None
    _gui_late_yes = _handoff_cache = _handoff_request = _history_lock = _history_slug = _last_capture_started = None
    _last_saved_code = _last_work_outcome = _last_work_turn = _live_wake_watch = _plan_switches_declined = None
    _quick_scan_offered_at = _save_pending = _sky_offer = _station_talk_at = _turn_drafts = _turn_files = None
    _turn_files_project = _weather_place = None
    _turn_about_project = True


    # Per-turn control state (set per instance; class defaults keep partial
    # test harnesses and early-startup calls safe).
    cancel_turn_event = None
    _active_ollama_client = None
    _turn_abort_reason = None
    _manual_profile_pin = False
    _specialist_chat_turn = False

    def __init__(self, display_manager=None):
        self.rec = sr.Recognizer()
        self.rec.pause_threshold = config.PAUSE_THRESHOLD
        self.rec.energy_threshold = config.ENERGY_THRESHOLD
        self.rec.dynamic_energy_threshold = config.DYNAMIC_ENERGY_THRESHOLD
        self.rec.phrase_threshold = config.PHRASE_THRESHOLD
        self.rec.non_speaking_duration = config.NON_SPEAKING_DURATION

        self.state = State.READY
        self.display_manager = display_manager or DisplayManager(
            config.DISPLAY_SETTINGS_PATH,
            fallback_width=config.SCREEN_WIDTH,
            fallback_height=config.SCREEN_HEIGHT,
            preview_timeout_seconds=config.DISPLAY_PREVIEW_TIMEOUT_SECONDS,
        )
        self._recover_desktop_setting()
        self.interface_settings = InterfaceSettings(
            config.INTERFACE_SETTINGS_PATH,
            default_display_mode=config.DEFAULT_DISPLAY_MODE,
            default_tts_enabled=config.DEFAULT_TTS_ENABLED,
        )

        # Renderer-facing activity/model-switch state. The chat worker may block
        # for many seconds while a large model unloads/loads, but pygame remains
        # responsive on the main thread. Keep this tiny status record independent
        # of the LLM so the CRT saver and model-loading mini-game never depend on
        # inference being available.
        self._visual_lock = threading.Lock()
        self.setup_view = SetupView()  # the install screen while the first boot is open (systems/first_boot.py)
        self.update_view = SetupView()
        from systems.library import LibraryView
        self.library_view = LibraryView()  # "show my movies" / "show my games" (systems/library.py)
        from systems.turn_trace import TurnTrace
        trace_path = getattr(config, "TURN_TRACE_PATH", "")
        self.turn_trace = TurnTrace(trace_path) if trace_path else None  # where each turn's time goes
        self._last_user_activity_monotonic = time.monotonic()
        self._model_switch_generation = 0
        self._model_switch_active = False
        self._model_switch_from = ""
        self._model_switch_to = ""
        self._model_switch_started_monotonic = 0.0
        self._model_switch_finished_monotonic = 0.0
        self._model_switch_success = None
        self._managed_display_cache_until = 0.0
        self._managed_display_active = False
        self._display_log: list[dict[str, str]] = []
        self._live_user_text = ""
        self._live_assistant_text = ""
        self._caption_text = ""
        self._typed = deque()  # messages from the typing box (systems/typing_box.py), oldest first

        self.desktop_idle_monitor = DesktopIdleMonitor(query_interval_seconds=0.25)

        # Voice conversations are wake-gated. Background room speech may still
        # be locally transcribed by Whisper so Bemo can detect the wake phrase,
        # but it is discarded unless a "Hey Bemo" session is active. Nothing
        # ignored here reaches the LLM, task ledger, project memory, or history.
        self.voice_gate = VoiceSessionGate(
            wake_aliases=config.VOICE_WAKE_ALIASES,
            timeout_seconds=config.VOICE_SESSION_TIMEOUT_SECONDS,
            followup_seconds=config.VOICE_WAKE_FOLLOWUP_SECONDS,
        )
        self._booted_from_standby_wake = os.environ.get("BEMO_STANDBY_WAKE", "0") == "1"
        self._current_turn_explicit_wake = False
        self._current_turn_followup = False
        self._sky_offer = None  # "turn on space alerts, or did you just want to know the next pass?" is waiting for its answer
        self._station_talk_at = None  # when the space station last came up, so "the next pass" can mean it
        self._mic_capture_suspended = False
        self._manual_profile_pin = False

        self.active_profile_name = config.DEFAULT_MODEL_PROFILE
        if self.active_profile_name not in config.MODEL_PROFILES:
            raise ValueError(
                f"Unknown DEFAULT_MODEL_PROFILE: {self.active_profile_name!r}"
            )

        # Conversation and project state live independently of whichever Ollama
        # brain is active.  SQLite writes are transactional and project files
        # live outside the application source tree.
        self.memory_store = MemoryStore(
            config.MEMORY_DB_PATH, backup_dir=config.MEMORY_BACKUP_DIR
        )
        self.memory_store.maybe_backup(
            interval_hours=config.MEMORY_BACKUP_INTERVAL_HOURS,
            retain=config.MEMORY_BACKUP_RETAIN,
        )
        self.project_manager = ProjectManager(
            data_root=config.DATA_ROOT,
            projects_root=config.PROJECTS_ROOT,
            index_extensions=config.PROJECT_INDEX_EXTENSIONS,
            exclude_dirs=config.PROJECT_EXCLUDE_DIRS,
            max_file_bytes=config.PROJECT_FILE_MAX_BYTES,
            context_char_budget=config.PROJECT_CONTEXT_CHAR_BUDGET,
            retrieval_chunks=config.PROJECT_RETRIEVAL_CHUNKS,
            reindex_interval_seconds=config.PROJECT_REINDEX_INTERVAL_SECONDS,
            auto_git=config.AUTO_GIT_SNAPSHOTS,
            git_name=config.GIT_AUTHOR_NAME,
            git_email=config.GIT_AUTHOR_EMAIL,
            export_root_override=config.EXPORT_ROOT_OVERRIDE,
            export_include_git=config.EXPORT_INCLUDE_GIT_HISTORY,
            export_create_zip=config.EXPORT_CREATE_ZIP,
            memory_history_retain=config.PROJECT_MEMORY_HISTORY_RETAIN,
        )
        # A check or build stops when the owner stops the turn (2026-12-16: Esc waited for a build, up to ten minutes).
        self.project_manager.cancel_check = self._turn_cancelled
        self.task_ledger = TaskLedger(config.TASKS_ROOT)
        self.file_locator = FileLocator(
            home_root=Path.home(),
            removable_provider=self.project_manager.removable_drives,
            exclude_dirs=config.FILE_SEARCH_EXCLUDE_DIRS,
            system_roots=config.FILE_SEARCH_SYSTEM_ROOTS,
            enable_full_pc_search=config.ENABLE_FULL_PC_FILE_SEARCH,
            max_scan_files=config.FILE_SEARCH_MAX_SCAN_FILES,
            search_timeout_seconds=config.FILE_SEARCH_TIMEOUT_SECONDS,
            max_image_bytes=config.VISION_IMAGE_MAX_BYTES,
        )
        self.backup_manager = FullBackupManager(
            data_root=config.DATA_ROOT,
            app_root=config.APP_ROOT,
            removable_provider=self.project_manager.removable_drives,
        )
        self.autostart_manager = AutostartManager(config.APP_ROOT)
        self.windows_screensaver = WindowsScreensaverManager(
            config.WINDOWS_SCREENSAVER_DIR,
            removable_provider=self.project_manager.removable_drives,
            wine_binary=config.WINDOWS_SCREENSAVER_WINE_BINARY,
            wine_prefix=config.WINDOWS_SCREENSAVER_WINEPREFIX,
            rotate_seconds=config.WINDOWS_SCREENSAVER_ROTATE_SECONDS,
            startup_grace_seconds=config.WINDOWS_SCREENSAVER_STARTUP_GRACE_SECONDS,
            search_removable=config.WINDOWS_SCREENSAVER_SEARCH_REMOVABLE,
            max_discovered=config.WINDOWS_SCREENSAVER_MAX_DISCOVERED,
            enabled=config.ENABLE_WINDOWS_SCR_SCREENSAVERS,
            desktop_idle_provider=self.desktop_idle_monitor.query_idle_seconds,
            idle_threshold_seconds=config.CRT_SCREENSAVER_IDLE_SECONDS,
            display=XrandrBackend(),
        )
        self.engineering_toolkit = EngineeringToolkit(
            config.ENGINEERING_OUTPUT_ROOT,
            max_file_bytes=config.ENGINEERING_FILE_MAX_BYTES,
            max_text_chars=config.ENGINEERING_TEXT_MAX_CHARS,
            cad_output_dir=config.CAD_OUTPUT_DIR,
            openscad_binary=config.OPENSCAD_BINARY,
            openscad_timeout_seconds=config.OPENSCAD_TIMEOUT_SECONDS,
        )
        self.vision_toolkit = VisionToolkit(
            config.VISION_TOOL_OUTPUT_ROOT,
            max_file_bytes=config.VISION_IMAGE_MAX_BYTES,
        )
        self.hardware_diagnostics = HardwareDiagnostics()
        self.reference_library = TechnicalReferenceLibrary(
            config.REFERENCE_LIBRARY_ROOT,
            max_file_bytes=config.REFERENCE_LIBRARY_MAX_BYTES,
        )
        self.instrument_manager = InstrumentManager(config.INSTRUMENT_CONFIG_PATH)
        self.telemetry_logger = TelemetryLogger(config.TELEMETRY_LOG_ROOT, self.instrument_manager)
        self._requested_route_label: str | None = None
        self._selected_image_paths: list[str] = []
        self._active_task_id: str | None = None
        self.session_id = self.memory_store.start_session(
            cpu_name=config.HARDWARE.cpu_name, app_version=config.APP_VERSION
        )

        # Do not prefill every *new* chat session with stale tests and other
        # roles' exchanges. All historic messages stay in SQLite and are
        # retrieved on explicit recall or project tasks.
        recent = self.memory_store.load_recent(10)
        self.chat_history = []
        self.chat_history_ids = []
        with self._visual_lock:
            self._display_log = [
                {"role": str(item["role"]), "content": str(item["content"])}
                for item in recent[-10:]
            ]
        self.conversation_summary, self.conversation_summary_cursor = (
            self.memory_store.conversation_summary()
        )

        self.wave_samplerate = 0
        self.wave_data = np.array([], dtype=np.float32)
        self.wave_duration_in_sec = 0.0
        self.num_of_channels = 1
        self.xf_list = []
        self.yf_list = []
        self.rms_list = []
        self.count = 0.0

        self.tts = None
        self.stt = None
        self.thread = None
        self.stop_event = threading.Event()
        self.worker_failed = False  # the listening loop died: app.py exits so the Supervisor starts him again
        # Cancels only the current reply (Backspace in the UI), not the app.
        self.cancel_turn_event = threading.Event()
        self.models_ready = threading.Event()
        self.supervisor = None
        if config.ENABLE_SUPERVISOR:
            self.supervisor = SupervisorClient(
                config.SUPERVISOR_SOCKET_PATH,
                timeout=config.SUPERVISOR_REQUEST_TIMEOUT_SECONDS,
            )

    def note_user_activity(self):
        """Reset only the visual idle timer; this does not alter chat memory."""
        with self._visual_lock:
            self._last_user_activity_monotonic = time.monotonic()

    # --- Typing to BMO (2026-12-07, systems/typing_box.py) ------------------------------------------------------------

    def _typed_inbox(self):
        inbox = getattr(self, "_typed", None)
        if inbox is None:
            inbox = self._typed = deque()
        return inbox

    def submit_typed(self, text):
        """A message from the typing box, taken like "Hey BMO, <text>" as soon as he's listening again (after the turn
        under way). Called from the window's thread. Its words stay out of the log, like anything typed."""
        if self._update_input_locked():
            return
        text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        if not any(char in text for char in "\n\t"):
            text = " ".join(text.split())
        if text.strip():
            self._typed_inbox().append(Typed(text))
            self.note_user_activity()
            logger.info("TYPED message waiting ({} words)", len(text.split()))

    def typed_waiting(self) -> int:
        return len(self._typed_inbox())

    def _take_typed(self):
        inbox = self._typed_inbox()
        return inbox.popleft() if inbox else None

    def _armed(self):
        """Woken and waiting: after a bare "Hey BMO", in the follow-up window after an answer, or for a yes/no."""
        now = time.monotonic()
        gate = getattr(self, "voice_gate", None)
        return (now < float(getattr(self, "_awaiting_answer_until", 0.0) or 0.0)
                or (gate is not None and float(getattr(gate, "followup_armed_until", 0.0) or 0.0) > now))

    def _tracer(self):
        trace = getattr(self, "turn_trace", None)
        if trace is None:
            from systems.turn_trace import NoTrace
            return NoTrace()
        return trace

    def _set_live_user_text(self, text: str) -> None:
        with self._visual_lock:
            self._live_user_text = str(text or "").strip()
            self._live_assistant_text = ""

    def _set_live_assistant_text(self, text: str) -> None:
        with self._visual_lock:
            self._live_assistant_text = str(text or "").strip()

    def init(self):
        # Model loading happens on the chat worker so the pygame face can begin
        # rendering immediately instead of appearing frozen during startup.
        self.thread = threading.Thread(target=self.run, name="bemo-chat", daemon=True)
        self.thread.start()
        threading.Thread(target=self._watch_sky_alerts, name="bemo-sky-screen", daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self._close_handoff_connection()
        client = getattr(self, "_active_ollama_client", None)
        if client is not None:
            _abort_ollama_request(client)
        if getattr(self, "_ducker", None):
            try:
                self._ducker.restore()  # never leave the movie turned down when BMO closes
            except Exception:
                logger.exception("Could not restore the movie's volume")
        try:
            self.windows_screensaver.stop()
        except Exception:
            logger.exception("Could not stop Windows screensaver")
        try:
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
        except pygame.error:
            pass

        try:
            self.memory_store.end_session(self.session_id)
            self.memory_store.maybe_backup(
                interval_hours=config.MEMORY_BACKUP_INTERVAL_HOURS,
                retain=config.MEMORY_BACKUP_RETAIN,
            )
        except Exception:
            logger.exception("Could not finalize persistent memory session")

        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=2.0)
        if not self.thread or not self.thread.is_alive():
            try:
                self.memory_store.close()
            except Exception:
                logger.exception("Could not close persistent memory database")







    # "Remind me ..." or a timer BMO couldn't read: he says how to put it, never a brain's "I'll remind you".
    _REMINDER_LIKE = re.compile(r"^(?:(?:please|can you|could you) )*(?:remind me (?:to|that|about|in|at|on|tomorrow|"
                                r"tonight|next|this)\b|(?:set|start) (?:a |an |the |my )?(?:\w+ )?timer\b|timer\b|"
                                r"(?:set )?(?:an |my |the )?alarm (?:for|at)\b|wake me up\b|"
                                r"(?:set|make|create|add) (?:a |an |another )?reminder\b)")
    # A no to "what should I remind you about?" or "for what time?" (hunt 2026-12-16: "never mind" became a reminder).
    _NO_REMINDER = re.compile(r"^(?:no|nope|nah|never ?mind|cancel(?: that| it)?|forget (?:it|that|about it)|nothing|"
                              r"no thanks|no thank you|don ?t|not now|skip it|stop|that s all)$")
    _QUESTION = re.compile(r"^(?:what|whats|when|where|who|whos|why|how|is|are|can|could|do|does|will|would|should|did|"
                           r"tell me)\b")
    REMINDER_ASKS = {
        "need_task": "What should I remind you about? Say it like: remind me in 2 hours to stretch.",
        "need_both": "What should I remind you about, and when? Say it like: remind me in 2 hours to stretch.",
        "reminder": "When should I remind you? Say it like: in 20 minutes, or at 5 PM.",
        "alarm": "For what time? Say it like: set an alarm for 6:30.",
        "wake up": "For what time? Say it like: wake me up at 6:30.",
    }




    # "Repeat what you just said" and "repeat after me ..." (live 2026-12-19: tried about 25 times while filming; Main
    # reworded his answer every time, and added its own words to what it was asked to say): BMO's own, word for word.
    _REPEAT_LAST = re.compile(r"^(?:(?:can|could|would) you |please |hey |okay |ok |now |sorry )*(?:repeat (?:what you (?:just )?"
                              r"said|that|it|yourself|the last thing you said|your last answer)|say (?:that|it) (?:again|one more "
                              r"time)|what did you (?:just )?say|come again|pardon(?: me)?|one more time|repeat|sorry what|"
                              # More ways (hunt 2026-12-22): "I didn't catch that", "sorry, what?", "say that one more time"
                              r"i didn(?:'| )?t (?:catch|hear|get) (?:that|it|you|what you said)|i missed (?:that|what you said))"
                              r"(?: (?:please|exactly|again|word for word|one more time|for me))*$")
    _REPEAT_AFTER = re.compile(r"^\W*(?:(?:can|could|would) you |please |now |okay |ok )*(?:repeat[.,]? after me|repeat exactly what i "
                               r"say|repeat exactly(?: after me)?|repeat what i['’]?(?:m| am)? (?:about to )?say(?: exactly)?|"
                               r"say exactly what i say|say this exactly|say after me)\b(?P<rest>.*)$", re.I | re.S)
    _REPEAT_FILLER = re.compile(r"^(?:[\s,.:;!?-]+|exactly\b|word for word\b|with no (?:extra|added) words\b|no (?:extra|added) "
                                r"words\b|(?:and )?don['’]?t add anything\b|without adding anything\b|and nothing else\b|"
                                r"please\b)", re.I)

    # "Call 911" (hunt 2026-12-22): it went to Main like any request; BMO can't call anyone, and that has to be said
    # plainly and at once, never left to a brain's wording.
    _NOTHING_TO_STOP = re.compile(r"^(?:(?:please|ok|okay|hey|now|no|just|oh)\s+)*stop(?:\s+(?:it|that|now|please|bmo|bemo|"
                                  r"stop|already))*$")
    _QUIET_PLEASE = re.compile(r"^(?:(?:please|ok|okay|hey|now)\s+)*(?:be quiet|shut up|hush|quiet|shh+|stop talking|"
                               r"zip it|that s enough talking|thats enough talking|no more talking)(?:\s+(?:please|now|bmo|bemo))*$")

    # The Lite edition (roadmap #5, 2026-12-23): no project mode, so asking for it or for a project gets the owner's line
    # (approved 2026-12-22) instead of the projects screen. Most project commands need an open project, so they never
    # answer in Lite anyway.
    NO_PROJECTS_IN_LITE = "Project mode isn't in this BMO: he's the light one."
    _LITE_PROJECT_ASK = re.compile(
        r"^(?:(?:please|can you|could you|would you|i want to|i d like to|let s|lets)\s+)*(?:"
        r"(?:(?:open|show|start|enter|go to|go into|switch to|turn on|bring up)(?: me)?(?: the| my)? )?"
        r"(?:project mode|project area|projects screen|workbench|work bench)"
        r"|(?:create|new|make|start|open|load|close|unload|switch to|go to|show|list|import|rename|delete|remove)"
        r"(?: \w+){0,3} projects?(?: (?:called|named|for|about|from) .{1,60})?"
        r"|(?:move|save|put|turn|make) (?:this|the|our) (?:chat|conversation)(?: \w+){0,3} project(?: .{1,60})?"
        r"|make this (?:a|into a) project(?: .{1,60})?"
        r"|(?:what|which) (?:are|re) (?:my|the|our) projects|(?:list|name|tell me) (?:my|the|our) projects"
        r"|(?:what|which) projects? (?:do (?:i|we|you) have|are there|is (?:open|active)|are we (?:in|on|using))"
        r"|(?:what|which) (?:project|projects) (?:am i|are we) (?:in|on|working on))$")

    # BMO Lite's screensaver (2026-12-23, the owner): off until switched on, and then only while his face fills a second
    # monitor (systems/render.py). Wording waiting for the owner's OK.
    SCREENSAVER_ON_IN_LITE = "Screensaver on. It comes on when my face fills a second monitor."
    SCREENSAVER_OFF_IN_LITE = "Screensaver off."
    _SAVER = r"(?:screen ?savers?|screen savio(?:u)?rs?|screen sabers?)"  # and Whisper's "screen savior", "screen saber"
    _LITE_SCREENSAVER_SWITCH = re.compile(
        r"^(?:(?:please|can you|could you|would you)\s+)*(?:"
        rf"(?:turn|switch|put)\s+(?P<a>on|off)\s+(?:the\s+|your\s+|my\s+)?{_SAVER}"
        rf"|(?:turn|switch|put)\s+(?:the\s+|your\s+|my\s+)?{_SAVER}\s+(?P<b>on|off)"
        rf"|(?P<c>enable|disable|start using|stop using)\s+(?:the\s+|your\s+|my\s+)?{_SAVER}"
        rf"|(?:the\s+|your\s+|my\s+)?{_SAVER}\s+(?P<d>on|off))$")

    _EMERGENCY_CALL = re.compile(r"^(?:(?:please|hey|quick|quickly|now)\s+)*(?:call|dial|phone|ring|get|text)\s+(?P<who>9\s?1\s?1|nine one one|"
                                 r"1\s?1\s?2|9\s?9\s?9|the police|the cops|an ambulance|the fire department|the fire brigade|"
                                 r"emergency services|an emergency|for help)\b.*$", re.I)



    _CODING_TOOLS = re.compile(r"^(?:(?:please|can you|could you|hey|bmo|bemo) )*(?:install|add|set up|setup|get|download|finish installing|"
                               r"retry installing|reinstall|put in)(?: the| my| all the| all my)? (?:coding|programming|code|developer) "
                               r"(?:tools|languages|packages|extras|stuff|libraries)(?: again| now)?$")





    _PATH_ACTIONS = {"delete": "deleted", "read_text": "read", "open": "opened", "copy": "copied", "move": "moved"}

    def _missing_path_reply(self, action, payload):
        """A file action on a path that isn't there: say plainly that nothing was done, with the closest
        names. Live 2026-10-20: "delete trashtest.txt in the Bemo code folder" became
        /home/bemo/Bemo_code/trashtest.txt (really ~/BMO-code/trash-test.txt); the delete reported "already
        missing" and Main told the owner "it was already gone. Clean sweep!"."""
        done = self._PATH_ACTIONS.get(action)
        raw = str((payload or {}).get("path") or "").strip()
        if not done or not raw:
            return None
        path = Path(raw).expanduser()
        if path.exists() or path.is_symlink():
            return None
        similar = self._similar_paths(path)
        reply = f"NOT FOUND: {path} doesn't exist, so nothing was {done}. "
        if similar:
            reply += ("Closest matches: " + ", ".join(str(s) for s in similar) + ". Ask the owner whether they "
                      "meant one of these; don't act on it until they say so.")
        else:
            reply += "Ask the owner where the file is."
        logger.info("COMPUTER {} on a missing path; {} similar", action, len(similar))
        return reply + " Never say it was done or already gone."

    @staticmethod
    def _similar_paths(target, limit=3):
        """Files whose names match apart from case, dashes, spaces and dots, in the same or a similarly named
        folder in the home folder (shallow)."""
        import difflib

        def key(text):
            return re.sub(r"[^a-z0-9]", "", str(text).lower())

        want_name, want_dir = key(target.name), key(target.parent.name)
        if not want_name:
            return []
        home = Path.home()
        folders = {target.parent} if target.parent.is_dir() else set()
        try:
            for entry in [home, *sorted(home.iterdir())]:
                if entry == home or (entry.is_dir() and not entry.name.startswith(".") and want_dir
                                     and difflib.SequenceMatcher(None, key(entry.name), want_dir).ratio() >= 0.7):
                    folders.add(entry)
        except OSError:
            pass
        scored = []
        for folder in folders:
            try:
                entries = sorted(folder.iterdir())[:2000]
            except OSError:
                continue
            for entry in entries:
                ratio = difflib.SequenceMatcher(None, key(entry.name), want_name).ratio()
                if ratio >= 0.8:
                    scored.append((ratio, str(entry)))
        return [path for _ratio, path in sorted(scored, reverse=True)[:limit]]

    _WEATHER_MEMORY = re.compile(
        r"\b(?:remember|recall)\b.*\bweather\b|\bweather\b.*\b(?:earlier|before|last time|this morning|yesterday)\b"
        r"|\bwhat (?:was|did) the weather\b", re.I)



    _MUSIC_DOWN = "My music player isn't running yet. It will be after I restart."





    _VAGUE_WATCH = re.compile(r"^(?:a |an |some |something to |anything to )?(?:movie|movies|film|films|show|shows|cartoon|"
                              r"cartoons|tv|watch|something to watch)$")
    _VAGUE_LISTEN = re.compile(r"^(?:me )?(?:a |an |some |any )?(?:song|songs|tune|tunes|track|tracks|something|anything|"
                               r"something good|anything good)$")  # "play me a song" (hunt 2026-12-22) too
    _AGAIN = re.compile(r"^(?:it|that|this|the song|that song|this song|the last song) (?:again|over)$")


    _SONG_RESTART = re.compile(r"^(?:(?:please|can you|could you) )*(?:(?:restart|replay) (?:the|this|that|my) (?:song|track|tune)|"
                               r"start (?:the|this|that) (?:song|track|tune) (?:over|again)|(?:go |skip |jump )?(?:back )?to the "
                               r"(?:start|beginning|top) of (?:the|this|that) (?:song|track|tune)|(?:play )?(?:the|this|that) "
                               r"(?:song|track|tune) from the (?:start|beginning|top))(?: please)?$")

    _NO_SHUFFLE = re.compile(r"^(?:(?:please|can you|could you) )*(?:turn off (?:the )?shuffle|turn (?:the )?shuffle off|shuffle off|"
                             r"stop shuffling|unshuffle|no (?:more )?shuffle|no shuffling|play (?:them|it|the songs) in order)$")
    _ON_REPEAT = re.compile(r"^(?:(?:please|can you|could you) )*(?:(?:repeat|loop) (?:this|the|that) (?:song|track|tune)|put (?:this|the|"
                            r"that) (?:song|track|tune|it) on (?:repeat|loop)|turn on repeat|turn repeat on|repeat on|loop it|"
                            r"keep playing this song)$")


    _NAMES_A_VIDEO = re.compile(r"\b(?:movie|video|show|episode|film|cartoon|tv|player|playback|playing|thing)\b")
    # Followed by how far, or (only for the verbs that can't mean the next song) by nothing: "skip the song" stays next.
    _SONG_NAMED = re.compile(r"^((?:fast )?forward|skip(?: ahead| forward| back)?|jump(?: ahead| forward| back)?|rewind|"
                             r"go(?: back| ahead| forward)?|back up|move|seek) (?:the|this|my) (?:song|track|music)"
                             r"(?= (?:ahead|forward|back|backward|backwards|by|to|half|an?|\d+|[a-z]+ (?:seconds?|secs?|"
                             r"minutes?|mins?|hours?))\b)|^(rewind|fast forward|go back|back up) (?:the|this|my) (?:song|track|music)$")





    _LAST_WATCHED = re.compile(r"^(?:what was i watching|what were we watching|what did (?:i|we) (?:watch|see) last|what did (?:i|we) "
                               r"last watch|whats? (?:is |was )?the last (?:thing|movie|show|episode|video|cartoon) (?:i|we) (?:watched|saw)|"
                               r"what (?:movie|show|episode|cartoon) was i watching)$")

    _ALREADY_CLOSED = re.compile(r"^(?:(?:please|can you|could you) )*(?:close|clothes|hide|exit|dismiss|get rid of|take away|turn off|"
                                 r"shut off|put away) (?:the |this |that |my )?(?:weather(?: window| screen| station| forecast| map)?|"
                                 r"forecast|radar|weather radar|rain map|map|sky|night sky|moon|space station|events|space events|"
                                 r"planets|stars|help(?: screen| center| menu| page)?|commands|command list|library|movie library|"
                                 r"music library|game library|games library|movie list|song list)$")


    _PICK_FOR_ME = re.compile(r"^(?:(?:(?:play|watch|start|pick|choose|put on|select|open) )?(?:a |any )?random (?:one|movie|show|"
                              r"song|game|episode|thing)|(?:you )?(?:pick|choose)(?: one| something| any one)? for me|you (?:pick|"
                              r"choose)(?: one)?|surprise me|(?:play|watch|pick|choose) (?:any|anything|any one|something)"
                              r"(?: of them)?(?: at random)?|(?:play|watch) whatever(?: you want)?|whatever you want|anything you want)$")
    _PLAY_THEM_ALL = re.compile(r"^play (?:all|them all|all of them|everything|all the songs|all of it|the whole list|the lot)$")



    _SHOW_FACE = re.compile(r"^(?:(?:go|come) )?back to (?:your|the|bmos?|my) face$|^(?:show|bring up) (?:me )?(?:your|the|bmos?) face$"
                            r"|^bring (?:your|the|bmos?) face (?:back|up)(?: up)?$|^bring back (?:your|the|bmos?) face$"
                            r"|^come back$|^show yourself$|^(?:where is|wheres) your face$|^(?:i (?:want to|wanna) )?see your face$"
                            r"|^put your face (?:back )?(?:up|on)(?: the screen)?$")

    def _closes_carousel(self, said):
        """'Close my games' with the games carousel up: Whisper's tidying makes it "close the game", which otherwise
        quits a running game. With the carousel up and nothing running, it closes the carousel (2026-11-17)."""
        from systems import media_phrases
        view = getattr(self, "library_view", None)
        if view is None or not view.active or not getattr(view, "carousel", False):
            return False
        if not media_phrases.close_game(said):
            return False
        try:
            return not self._game_running()
        except Exception:
            noted("chat._closes_carousel")
            return True

    @staticmethod
    def _voice_check_stamp():
        try:
            return (Path(config.WAKEWORD_MODEL_PATH).parent / "personal.json").stat().st_mtime
        except OSError:
            return None

    def run(self):
        try:
            self.state = State.THINKING
            self._update_started()
            self._first_boot()  # the install screen goes up before anything loads
            self._load_models()

            try:
                from systems.desktop_settings import no_usb_popup
                no_usb_popup()
            except Exception:
                logger.exception("Could not turn off the USB file window")

            # Sleeping or restarting closes the project (2026-11-01): "open" means opened lately. Garden had
            # stayed open by itself for a week, and its notes were getting into plain questions.
            if self.project_manager.active_slug:
                logger.info("Closing the project left open: {}", self.project_manager.active_slug)
                self.project_manager.close_project()

            # Catch up summaries after a reboot if raw messages were safely
            # persisted before the previous session ended.
            if config.AUTO_LLM_MEMORY_MAINTENANCE:
                self._summarize_old_history_if_needed()
                self._update_project_memory_if_needed()
            logger.info("LATENCY startup memory maintenance enabled={}", config.AUTO_LLM_MEMORY_MAINTENANCE)

            # Both direct starts and standby wakes need a genuinely warm
            # Main Brain before the user hears the ready announcement (live
            # 2026-10-19: "ready" came 12 s before the warm-up finished, and the
            # first question waited 17 s).
            try:
                self._warm_runtime_prompt()
            except Exception:
                logger.exception("Startup prompt warm-up failed; announcing ready anyway")

            with sr.Microphone(device_index=config.DEVICE_INDEX) as source:
                # Keep the calibrated, already-open microphone available for
                # synchronous user approval of model switches. Do not open a
                # second microphone or invoke the LLM for consent.
                self._active_microphone = source
                # The microphone's level is checked while listening warms up, which only feeds silence to Whisper and
                # the wake watcher, never this microphone (2026-12-22: 1.1 s off every start); a failure still stops
                # him here, after the warm-up, as before.
                level = {}

                def check_level():
                    try:
                        self._calibrate_microphone(source)
                    except BaseException as exc:
                        level["failed"] = exc
                checking = threading.Thread(target=check_level, name="bemo-mic-level", daemon=True)
                checking.start()
                self._warm_listening()
                checking.join()
                if "failed" in level:
                    raise level["failed"]
                self._suspend_microphone_capture(source)
                self._first_boot("listening")
                self._announce_downloads_finished()
                self._announce_update_result()
                self.state = State.READY

                # Announce ready on *both* supervisor standby wake and direct
                # full-start (BEMO_START_FULL_ON_LOGIN=1).  We only say this
                # after STT, Ollama prompt warmup, and mic calibration.
                # The "Hey Bemo" prefix remains required for EVERY turn.
                self._booted_from_standby_wake = False
                self.note_user_activity()
                if self.interface_settings.tts_enabled:
                    self.state = State.RESPONDING
                    self.speak(config.VOICE_QUICK_WAKE_READY_ANNOUNCEMENT if getattr(self, "_quick_wake", False)
                               else config.VOICE_STARTUP_READY_ANNOUNCEMENT)
                    self.state = State.DONE
                if not config.RUNTIME_WARM_ACTIVE_PROMPT_ON_START and getattr(config, "WARM_PROMPT_AFTER_SWITCH", True):
                    self._warm_runtime_prompt(background=True)

                while not self.stop_event.is_set():
                    if self._update_input_locked():
                        self.stop_event.wait(0.1)
                        continue
                    # DONE remains visible long enough for the original renderer
                    # to perform its DONE -> READY transition without busy-waiting.
                    if self.state is State.DONE:
                        self.stop_event.wait(0.03)
                        continue

                    self._awaiting_answer_until = 0.0
                    self._tracer().finish()  # the last turn is over: its stopwatch line is written
                    if self._turn_was_handled:  # idle from here on, until something else comes
                        self._turn_was_handled = False
                        self._idle_since = time.monotonic()
                    if self._chat_mode_full() and self._idle_for_tidy_up():  # chat mode as full as a project chat gets: move it, or compact it
                        self._offer_move_or_compact(source)
                        continue
                    if self._open_tidy_due():  # a project left big without its tidy-up (2026-12-10)
                        self._tidy_up_on_open()
                        continue
                    if self._compaction_required():  # nearly full: tidied up before he listens again (2026-12-09)
                        self._compact_before_talking()
                        continue
                    if self._compaction_heads_up_due():  # getting full: said once, after his answer (2026-12-09)
                        self._compaction_heads_up()
                        continue
                    prompt = self.listen(source, take_typed=True)
                    if not prompt:
                        self.state = State.READY
                        continue
                    if type(prompt) is str and self._heard_announcement(prompt):
                        self.state = State.READY
                        continue
                    self._turn_was_handled = True

                    if isinstance(prompt, (Clicked, BrainPicked, DropHint, ProjectAction)):
                        self.state = State.THINKING
                        if isinstance(prompt, Clicked):
                            self._open_clicked(prompt)
                        elif isinstance(prompt, BrainPicked):
                            self._pick_brain(prompt)
                        elif isinstance(prompt, ProjectAction):
                            self._run_project_action(prompt)
                        else:
                            self.state = State.RESPONDING
                            self.speak("Files go into a project. Say project mode, open a project, and drop it on my "
                                       "screen again.")
                        self.state = State.DONE
                        continue
                    # Typed in the typing box: meant for BMO, so no "Hey BMO" needed (2026-12-07).
                    typed = isinstance(prompt, Typed)
                    self._current_turn_explicit_wake = typed or self.voice_gate.has_wake_prefix(prompt)
                    multiline = typed and (prompt.count("\n") > 0 or prompt.count("\t") > 0)
                    if multiline:
                        gated_prompt = self.voice_gate.parse(prompt, preserve_lines=True)[1]
                    else:
                        gated_prompt = self.voice_gate.parse(prompt)[1] if typed else self._apply_command_gate(prompt)
                    # Without "Hey BMO" only the library's scroll / pick / close (nothing plays while it's open).
                    # Movie and game commands always need it: the movie's or game's own sound talks too
                    # (2026-10-31; plain "pause" / "play" during a video, 2026-10-20 to 10-31, went).
                    if gated_prompt is None and self._bare_library_command(prompt):
                        self._current_turn_explicit_wake = False
                        self.state = State.READY
                        continue
                    if gated_prompt is None:
                        self._current_turn_explicit_wake = False
                        self._movie_false_alarm()
                        logger.trace("Ignored speech without Hey Bemo prefix: {!r}", prompt)
                        self.state = State.READY
                        continue
                    self._current_turn_followup = (not self._current_turn_explicit_wake
                                                   and getattr(self, "_answer_followup_open", False))
                    if self._current_turn_followup and len(gated_prompt.split()) > int(config.VOICE_FOLLOWUP_MAX_WORDS):
                        # A follow-up after an answer is a question, not a long stretch of TV talk.
                        self._answer_followup_open = False
                        logger.info("VOICE follow-up ignored: {} words (TV or room talk?)", len(gated_prompt.split()))
                        self.state = State.READY
                        continue
                    self._answer_followup_open = False

                    # A bare "Hey Bemo" acknowledges the user and arms one
                    # immediate unprefixed follow-up as a recognition fallback.
                    if gated_prompt == "":
                        logger.info("Wake phrase acknowledged; one immediate follow-up command armed")
                        # The command comes next: a movie turned down on "Hey BMO" stays down until then
                        # (live 2026-10-20 it came back up just as the owner said the command).
                        self._keep_movie_ducked = True
                        self.note_user_activity()
                        self.state = State.RESPONDING
                        if self._game_or_video_open():
                            # No "Yeah?" over a movie or game: the sound dipping says he heard, and talking turns his
                            # microphone off just as the command comes (live 2026-11-28: "pause" lost that way).
                            logger.info("Wake phrase heard during a movie or game: listening without answering")
                        else:
                            self.speak(config.VOICE_WAKE_ACKNOWLEDGEMENT)
                        # The owner's time starts when "Yeah?" ends, not while he's still saying it.
                        self.voice_gate.followup_armed_until = (time.monotonic()
                                                                + float(config.VOICE_WAKE_FOLLOWUP_SECONDS))
                        self.state = State.DONE
                        continue

                    weak = (not typed and self.voice_gate.weak_wake(
                        prompt, tuple(getattr(config, "VOICE_WEAK_WAKE_ALIASES", ()))))
                    logger.info("VOICE isolated user turn; microphone capture paused until reply ends")
                    if typed:
                        logger.info("Typed request ({} words)", len(gated_prompt.split()))
                    elif weak:  # likely room talk: not logged word for word
                        logger.info("Heard speech after everyday wake words ({} words): BMO's own commands only",
                                    len(gated_prompt.split()))
                    else:
                        shown = str(gated_prompt)
                        if len(shown) > 400 or "\n" in shown:  # a pasted program: its size, not all of it
                            first = shown.strip().split("\n", 1)[0][:120]
                            shown = f"{first} ... [{len(shown)} characters, {shown.count(chr(10)) + 1} lines]"
                        logger.info("Heard accepted speech: {}", shown)
                    self.state = State.THINKING  # working on it, whether it's the brain's or BMO's own command
                    self._woken = False
                    self.note_user_activity()
                    self._set_live_user_text(gated_prompt)
                    from systems.voice_intents import split_requests
                    if multiline:
                        requests = [gated_prompt]
                    else:
                        requests = split_requests(gated_prompt)
                    self._tracer().begin(kind="local", requests=len(requests), words=len(gated_prompt.split()))
                    if len(requests) > 1:
                        logger.info("VOICE {} requests in one breath: {}", len(requests), requests)
                    self._music_quiet("hold", 120.0)  # the music waits while he works it out and answers
                    try:
                        for request in requests:
                            if self._turn_cancelled():
                                break
                            if weak:
                                self._weak_wake_request(request)
                            else:
                                self._handle_request_safely(request)
                    finally:
                        self._music_quiet("release", 1.5)
                    self.note_user_activity()
                    self._open_answer_followup()
                    self.state = State.DONE

        except Exception:
            logger.exception("Chat worker stopped because of an unrecoverable error")
            self.state = State.DONE
            self._restart_after_failure()
        finally:
            self._active_microphone = None

    def _restart_after_failure(self):
        """A failure outside any one command (the microphone, say) used to leave him on screen and deaf until Esc. Now he
        says so and leaves with an error, and the Supervisor starts him again (app.py). Not while closing, and not during
        the install screen, which saves each step and has its own retry."""
        if self.stop_event.is_set() or self.setup_view.active:
            return
        try:
            self.speak("Something went wrong, so I'm restarting.")
        except Exception:
            logger.exception("Could not say that BMO is restarting")
        self.worker_failed = True


    _STANDING = "Where the job stands (BMO's own record):"

    def _standing_at_trim(self, messages):
        """At a trim, BMO's record of where the job stands goes right after the request, or replaces the one an earlier
        trim put there (2026-12-15): the steps it summarises were just shortened. The trim changes the prompt from there
        anyway, so it costs no extra reading. Returns the characters added."""
        if not (getattr(self, "active_profile", None) or {}).get("project_tools") or not hasattr(self, "_job_standing"):
            return 0
        try:
            if not self._project_mode():
                return 0
            standing = self._job_standing(at_trim=True)
        except Exception:
            noted("chat._standing_at_trim")
            return 0
        if not standing:
            return 0
        for i, message in enumerate(messages):
            if isinstance(message, dict) and str(message.get("content", "")).startswith(self._STANDING):
                old = len(str(message.get("content", "")))
                messages[i] = {"role": "system", "content": standing}
                return len(standing) - old
        first_step = next((i for i, m in enumerate(messages) if isinstance(m, dict)
                           and (m.get("role") == "tool" or m.get("tool_calls"))), None)
        if first_step is None:
            return 0
        messages.insert(first_step, {"role": "system", "content": standing})
        return len(standing)



    # A request to make a 3D part shows the parts menu while BMO works on it (2026-10-22).
    _PART_WORDS = (r"cube|block|box|bracket|cylinder|spacer|washer|enclosure|plate|hook|knob|holder|stand|mount|lid|"
                   r"planter|cone|sphere|ball|bead|hexagon|prism|tube|"
                   r"container|bin|tray|divider|standoff|clip|clamp|sign|name ?tag|part|model|stl")
    _3D_REQUEST = re.compile(r"\b(?:3d|stl|scad|openscad|3d print\w*|printable)\b|\b(?:make|create|design|build|model|"
                             r"print|draw)\b(?:\s+\S+){0,5}?\s+(?:" + _PART_WORDS + r")s?\b")
    _PARTS_MENU_QUESTION = re.compile(r"^(?:(?:can you |please )?show (?:me )?(?:the |your )?(?:3d )?(?:parts|shapes)"
                                      r"(?: menu| catalog| list)?|(?:3d )?(?:parts|shapes) (?:menu|catalog)|"
                                      r"what (?:3d )?(?:parts|shapes) (?:can you make|do you have)|what can you 3d print)$")

    def _recent_3d_part(self):
        """The last part Engineering made in the past hour, while Engineering is the brain; else None."""
        toolkit = getattr(self, "engineering_toolkit", None)
        if toolkit is None or not self.active_profile.get("engineering_tools"):
            return None
        part = getattr(toolkit, "last_part", None)
        if not part or time.monotonic() - float(part.get("at", 0)) >= 3600:
            part = toolkit.latest_part(self._parts_folder()) if hasattr(toolkit, "latest_part") else None
        return part if part and time.monotonic() - float(part.get("at", 0)) < 3600 else None

    # "Make it 30 millimeters tall": one number of the last part, changed by BMO himself with no brain
    # (2026-10-23: Engineering thought for three and a half minutes to fill in the same six numbers again).
    _PART_CHANGE = re.compile(
        r"^(?:(?:now|ok|okay|and|please|can you|could you) )*(?:make|change|set|resize) (?:it|that|"
        r"the (part|block|cube|box|plate|cylinder|tube|spacer|washer|cup|cone|sphere|ball|bead|prism|hexagon|"
        r"hole|holes|wall|walls)) (?:to |be )?(\d+(?:\.\d+)?) ?(?:mm|millimeters?|millimetres?)?"
        r"(?: (tall|high|thick|wide|across|in diameter|deep|long))?(?: please)?$")



    _FILE_KINDS = {"jpg": "picture", "jpeg": "picture", "png": "picture", "gif": "picture", "bmp": "picture",
                   "webp": "picture", "stl": "3D model", "3mf": "3D model", "obj": "3D model", "scad": "3D design",
                   "step": "CAD file", "stp": "CAD file", "txt": "text file", "md": "text file", "pdf": "PDF",
                   "py": "Python file", "csv": "spreadsheet", "xlsx": "spreadsheet", "doc": "document",
                   "docx": "document", "zip": "zip file", "mp3": "sound", "wav": "sound", "mp4": "video"}

    def _make_part(self, shape, settings, name):
        """make_cad_part run by BMO himself (no brain), into the open project's models folder or ~/BMO-3D."""
        arguments = {"shape": shape, "name": name, "settings": settings}
        if self.project_manager.active_workspace:
            arguments["_output_dir"] = str(self._parts_folder())
        return self.engineering_toolkit.execute("make_cad_part", arguments)

    def _handle_request_safely(self, request):
        """One command that breaks mustn't cost him his hearing: live 2026-11-03 a weather crash ended this worker and
        left him on screen, deaf, until Esc."""
        if self._update_input_locked():
            return
        self._spoken_now = []
        try:
            self._handle_one_request(request)
        except Exception:
            logger.exception("A request failed; BMO keeps listening")
            self._say_local(request, "Sorry, something went wrong with that one.")
        finally:
            spoken, self._spoken_now = self._spoken_now, None
            if spoken:
                self._last_spoken = " ".join(spoken)

    # What Whisper leaves at the start of a spoken request after "Hey BMO" (voice test 2026-12-16): the tail of "BMO's",
    # a "so", or his name as it misheard it ("Kemo sent an alarm for 730 AM", "Memo opened the file manager."), and the
    # verb it misheard right after it. Only at the very start.
    # "Memo mode" is the memo's own command, not his name (hunt 2026-12-16: it became "mode").
    # And the everyday words Whisper makes of "Hey BMO" (live 2026-12-17: "They'd be more volume 80%" went to Main, though
    # the wake was found in the recording).
    _SAID_LEAD = re.compile(r"^\s*(?:(?:'s|so)\b[\s,.!]*|(?:hey\s+)?(?:bemo|beemo|bmo|b m o|kemo|(?:memo|demo)(?![\s,.!:]+(?:mode|done|"
                            r"over)\b))\b[\s,.!:]*|(?:they|he|it)['’]?d be (?:more|most)\b[\s,.!:]*|hey people\b[\s,.!:]*|"
                            # "Go turn the brightness all the way up." (live 2026-12-22: Main): a "go" in front of what to do
                            r"go[\s,.!]+(?=(?:turn|make|set|put|dim|mute|unmute|show|open|close|switch|change|raise|lower|"
                            r"play|pause|start)\b)|"
                            # "No, stop the alarm." (live check 2026-12-22: Main): a no, okay or wait in front of stopping
                            r"(?:no|okay|ok|wait)[\s,.!]+(?=(?:stop|cancel|turn (?:it |that |the \w+ )?off|snooze|pause|mute|"
                            r"close)\b))+", re.I)

    def _handle_one_request(self, request):
        """One question or command: BMO's own commands first, then "didn't catch", then the brain."""
        if type(request) is str:  # spoken (typed and clicked ones carry their own kind)
            request = getattr(self, "_as_said", lambda said: said)(request)
        mark = getattr(self, "KEEP_GOING_MARK", "")
        if mark and not str(request).startswith(mark) and self._owner_continues(request) \
                and not self._media_holds_keep_going() and any(str(x).startswith(mark) for x in self._typed_inbox()):
            # Typed while the job was carrying on by itself (2026-12-16): it already is, so not a new job called "keep going".
            self.speak(self.JOB_STILL_WORKING)
            return
        if mark and not str(request).startswith(mark) and getattr(self, "_job_waiting", None) \
                and self._owner_continues(request) and not self._media_holds_keep_going():
            # The owner's "keep going" on a job BMO stopped carrying on (2026-12-15): the same job, its record and its
            # brain, with a fresh count of turns.
            unfinished, self._job_waiting = self._job_waiting, None
            self._keep_going = {"count": 0, "progress": None}
            request = self._keep_going_message(unfinished)
        if mark and str(request).startswith(mark):
            self.respond(request)  # BMO carrying a coding job on: straight to the brain, never a local command
            return
        if self._game_or_video_open():
            # 2026-10-20: while a game or video is on, only game, movie, sound and sleep commands work;
            # nothing else, and nothing goes to a brain. Live: Smash Bros' announcer, heard as "Thun away." and
            # "Melee", got two answers from Main; 2026-10-22 "what's the weather?" was answered during both.
            if self._watching_command(request) and self._handle_local_command(request):
                return
            from systems import media
            try:
                movie_on = bool(self._player().bmo_player_open())  # the same check as watching itself
            except Exception:
                noted("chat._handle_one_request")
                movie_on = False
            # A repeat or a word in front makes the whole sentence miss ("stop. Hey Bemo, stop the movie.",
            # "No. Stop the movie.", live 2026-11-30): the last piece is the one meant, so it's tried first.
            for piece in reversed(self._command_pieces(request)):
                if piece != request and self._watching_command(piece) and self._handle_local_command(piece):
                    logger.info("WATCHING: took the command from the end of a longer sentence ({} words)",
                                len(piece.split()))
                    return
            meant = None
            if movie_on:
                for piece in reversed(self._command_pieces(request) or [request]):
                    meant = media.sounds_like_control(piece)
                    if meant:
                        break
            if meant and self._handle_local_command(meant):
                logger.info("WATCHING: a short command heard as something else, taken as {!r}", meant)
                return
            words = len(str(request).split())
            logger.info("WATCHING: not a game or video command ({} words)", words)
            what = "movie" if movie_on else "game"
            # A question waits for the end; a few words that aren't one were a command he didn't catch, not something
            # to put off (live 2026-11-28: "Buzz" for "pause" got "I'll answer that once the game or video is off").
            question = bool(re.match(r"^\W*(?:what|whats|what's|when|where|who|why|how|is|are|can|could|do|does|will|"
                                     r"would|should|did|tell me)\b", str(request), re.IGNORECASE)) or "?" in str(request)
            # A game can't be paused or played by voice (hunt 2026-12-22: "pause" over a game got "Say pause, play or
            # stop.", and saying pause again got the same): what works there is closing it.
            # (A movie just started may not show yet: only a game that's really running gets the game's.)
            hint = "Sorry, I didn't catch that. Say pause, play or stop."
            if not movie_on and self._game_running():
                control = media.control_command(request)
                hint = ("I can't pause or play a game by voice. Say close the game when you're done playing."
                        if control and control[0] in ("Pause", "Play") else
                        "Sorry, I didn't catch that. Say close the game when you're done playing.")
            self._say_local(request, hint if words <= 4 and not question else f"I'll answer that once the {what} is off.")
            return
        if self._handle_local_command(request):
            return
        if self._didnt_catch_switch(request):
            return
        if hasattr(self, "engineering_toolkit") and self._quick_part_change(request):
            return
        from systems import part_requests
        simple = part_requests.read(request) if hasattr(self, "engineering_toolkit") else None
        if not simple and not self._3D_REQUEST.search(self._plain_words(request)):
            self.respond(request)
            return
        self._show_parts_menu(3600, busy=True)
        try:
            if simple:
                # Every word understood: BMO fills in the shape himself, in any brain (2026-10-23).
                shape, settings, name = simple
                self._unread_part_at = 0.0
                logger.info("3D read by BMO: {} {}", shape, settings)
                self._say_part_result(request, self._make_part(shape, settings, name), "I couldn't make that")
            elif (not self.active_profile.get("engineering_tools") and "engineering" in config.MODEL_PROFILES
                  and part_requests.asks_to_make(request)):
                self._part_needs_engineering(request)
            else:
                self.respond(request)
        finally:
            self._show_parts_menu(10)  # the answer stays readable next to the parts for a moment

    # What a game or video leaves working: the game and the player, sound, and going to sleep.
    _WATCHING_COMMAND = re.compile(
        r"^(?:(?:please|can you|could you|now) )*(?:play|watch|put on|start|launch|boot|pause|resume|unpause|"
        r"keep playing|stop|skip|rewind|fast forward|go back|go forward|next|previous|close|closes|closed|clothes|"
        r"cloze|post|quit|exit|end|turn|volume|mute|unmute|louder|quieter|go (?:back )?to sleep|"
        r"shut ?down yourself)\b"
        r"|\b(?:volume|louder|quieter|mute|unmute|episode|game|games|movie|show|video|film|restart|beginning)\b")

    _LEADING_NOISE = re.compile(r"^(?:no+|nope|nah|ugh|come on|i said|please|okay|ok|hey|just|wait|stop it|again)\W+",
                                re.IGNORECASE)

    @classmethod
    def _command_pieces(cls, request):
        """The sentence split at full stops and at any "Hey BMO" inside it, each without "no", "ugh", "I said" and the
        like in front, in the order said: ["stop", "stop the movie"] for "stop. Hey Bemo, stop the movie."."""
        parts = re.split(r"[.!?;]+|\b(?:hey\W+)?(?:bemo|beemo|bmo)\b\W*", str(request or ""), flags=re.IGNORECASE)
        pieces = []
        for part in parts:
            part = part.strip(" ,")
            previous = None
            while part and part != previous:
                previous = part
                part = cls._LEADING_NOISE.sub("", part).strip(" ,")
            if part:
                pieces.append(part)
        return pieces

    @staticmethod
    def _plain_words(text):
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", str(text or "").lower())).strip()

    _JUST_STARTED_SECONDS = 20.0

    @staticmethod
    def _normalize_spaces(text):
        return re.sub(r"\s+", " ", text.strip())

    @staticmethod
    def _normalize_command_text(text):
        text = text.lower().strip()
        text = re.sub(r"[^a-z0-9.\- ]+", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    _SLEEP_LATER = re.compile(r"^(?:(?:you can|please|can you|could you) )?(?:go (?:back )?to sleep|go to bed|sleep|take a nap|nap|"
                              r"turn (?:yourself )?off|shut (?:yourself )?down)(?: now)?(?: in (?:\d+|an?|half an?|one|two|three|"
                              r"four|five|ten|fifteen|twenty|thirty|forty|sixty|a few|a couple of)\b.*| (?:after|when|once) .+| at "
                              r"(?:\d+|noon|midnight|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b.*)$")

    @staticmethod
    def _is_sleep_command(normalized):
        """"go to sleep", also after a misheard "Hey BMO" ("Ybemo, go to sleep.") and as the first sentence when
        Whisper heard more after it ("go to sleep. They must be stopped."): both went to Main, who said he has no
        sleep mode (live 2026-12-14). A one-word "sleep" still has to be the whole thing."""
        phrases = set(getattr(config, "VOICE_SLEEP_PHRASES", ("go to sleep",)))
        said = normalized.strip(" .!?")
        said = re.sub(r"^(?:(?:hey|hi|a|okay|ok|ay|y)\s*)?(?:bemo|beemo|bmo|be mo|bima|beema)\b[\s,.!]*", "", said).strip(" .!?")
        if said in phrases:
            return True
        # With a word or two after it (live 2026-12-18: "go to sleep for now" went to Main and he stayed up).
        trimmed = re.sub(r"(?:[\s,]+(?:for now|now|please|buddy|bud|pal|little buddy|my friend|for a while|for a bit|"
                         r"for the night|for tonight|okay|ok|thanks|thank you|bmo|bemo|beemo))+$", "", said).strip(" .!?,")
        if trimmed != said and trimmed in phrases:
            return True
        # Whisper's broken "Hey BMO" in front ("He'd be my go to sleep", "Hey B-Melt, go to sleep": both refused over a
        # movie): only wake-like words, so "my kids go to sleep at 8" isn't taken.
        garbled = re.match(r"^((?:(?:hey|hi|he|hed|he'd|d|a|ay|b|be|bee|my|melt|nemo|mo|me|beam|bemo|beemo|bmo|okay|ok|y)[\s,.-]+){1,4})"
                           r"(?P<rest>.+)$", said)
        if garbled and len(garbled.group("rest").split()) > 1 and garbled.group("rest").strip(" .!?,") in phrases:
            return True
        first = re.split(r"[.!?]\s+", said, maxsplit=1)[0].strip(" .!?")
        return first != said and len(first.split()) > 1 and first in phrases

    @staticmethod
    def _is_good_night(normalized):
        """Two-word "good night", the way Whisper writes "Hey BMO, goodnight" (voice test 2026-12-16: it went to Main
        twice). Sleep only after an explicit Hey BMO: said to people in the room, it isn't for him."""
        said = re.sub(r"^(?:(?:hey|hi|a|okay|ok|ay|y)\s*)?(?:bemo|beemo|bmo|be mo|bima|beema)\b[\s,.!]*", "",
                      str(normalized or "").lower().strip(" .!?")).strip(" .!?,")
        return said == "good night"

    def _open_voice_session(self):
        self.voice_gate.wake()

    def _close_voice_session(self):
        self.voice_gate.sleep()

    def _apply_command_gate(self, text):
        """Apply the explicit Hey Bemo wake gate and one-shot wake follow-up."""
        return self.voice_gate.apply(text, started_at=self._last_capture_started)

    def _extract_switch_target(self, command):
        """Return a requested profile name for a pure model-switch instruction.

        Polite forms such as "can you switch to the coding model" are handled
        locally so the switch request itself is never handed to the specialist
        as though it were the coding/engineering task. Any text after the model
        name is ignored here; after a successful switch Bemo announces readiness
        and waits for the user's next Hey Bemo instruction.
        """
        # One clean-up step for all of BMO's commands: wake leftovers, fillers, verb forms, known
        # mishearings ("bemo switched to maine" -> "switch to main"); voice-command plan V2.
        from systems.voice_intents import canonical
        normalized = canonical(command)
        starters = (
            "switch model to ", "switch to ", "switch over to ",
            "change model to ", "change to ", "go back to ",
            "use model ", "use the ", "use ",
            "please switch model to ", "please switch to ",
            "can you switch model to ", "can you switch to ",
            "could you switch model to ", "could you switch to ",
            "would you switch model to ", "would you switch to ",
        )
        # Whisper variants ("switch the coding", "switch too coding") count
        # only when a real model name follows; otherwise they are not switch
        # commands (v1.28.18 live test: Main answered and faked the switch).
        loose = (
            "switch the ", "switch too ", "switch two ", "switch into ", "switch me to ",
            "swap to ", "swap the ", "swap over to ", "switch back to ", "change the ",
            # Live 2026-10-19: "switched to coding." (twice) went to Main, which played along.
            "switched to ", "switched over to ", "switching to ", "switches to ", "switch it to ",
        )
        remainder = None
        for prefix in starters:
            if normalized.startswith(prefix):
                remainder = normalized[len(prefix):].strip()
                break
        strict = remainder is not None
        # "Use the main breaker for the shop", "change to engineering units", "go back to the main menu": everyday
        # sentences, so these count only when the brain's name is all that follows (2026-12-13: they switched brains,
        # and "use the hammer for this" was answered "I didn't catch which brain").
        only_the_name = strict and prefix.strip() in {"use the", "use", "change to", "go back to"}
        if only_the_name:
            remainder = re.sub(r"[\s.!?,]*(?:\s+(?:please|now|again))*[\s.!?,]*$", "", remainder)
            remainder = re.sub(r"\s+(?:model|brain|specialist|mode)$", "", re.sub(r"^the\s+", "", remainder))
        if remainder is None:
            for prefix in loose:
                if normalized.startswith(prefix):
                    remainder = normalized[len(prefix):].strip()
                    break
        if remainder is None and len(normalized.split()) <= 10:
            # Anywhere in a short sentence: "you need to switch to coding brain", "can we go back to main"
            # (live 2026-10-19). Like the loose forms, only when a real brain name follows.
            found = re.search(r"\b(?:switch|switched|switching|swap|swapped|change|changed|go|going|move)"
                              r"(?:\s+(?:back|over|it|me|us))?\s+(?:to|into)\s+(.+)$", normalized)
            if found:
                remainder = found.group(1).strip()
                anywhere = True
        if remainder is None:
            return None
        remainder = re.sub(r"^the\s+", "", remainder).strip()
        if locals().get("anywhere"):
            # The sentence must END with the brain: "go to main street" is not a switch.
            remainder = re.sub(r"[\s.!?]*(?:\s+(?:please|now|again))*[\s.!?]*$", "", remainder)
            remainder = re.sub(r"\s+(?:model|brain|specialist|mode)$", "", remainder)
            if self._match_profile_name(remainder) is None or len(remainder.split()) > 2:
                return None
        # Match the longest alias at the start only. This intentionally treats
        # the utterance as a switch command, not as a task for the new model.
        matches = []
        for profile_name, profile in config.MODEL_PROFILES.items():
            aliases = {profile_name, *profile.get("aliases", ())}
            if profile_name == config.MAIN_MODEL_PROFILE:
                aliases.update({"main", "main brain", "normal"})
            for alias in aliases:
                key = self._normalize_command_text(str(alias))
                forms = (key, key + " model", key + " brain", key + " specialist")
                for form in forms:
                    if remainder == form or (remainder.startswith(form + " ") and not only_the_name):
                        matches.append((len(form), profile_name))
        if not matches:
            if only_the_name:
                return None  # not a switch: the brain answers it
            if strict:
                return remainder
            fuzzy = self._match_profile_name(remainder.strip(". "))
            return fuzzy  # a loose phrase with no model name is not a switch
        matches.sort(reverse=True)
        return matches[0][1]




    # Phrasings heard live (2026-10-18), including Whisper's "wether".
    _WEATHER_SET = (
        re.compile(r"\b(?:set|change|update|make|put)\s+(?:my\s+|the\s+)?weather(?:\s+location)?\s+(?:to|for|as|in|be)\s+(?P<place>.+)", re.I),
        re.compile(r"\bi\s+(?:want|need|would like)\s+(?:the\s+|my\s+)?weather\s+(?:location\s+)?(?:set\s+)?(?:to|for|in)\s+(?P<place>.+)", re.I),
        re.compile(r"\buse\s+(?P<place>.+?)\s+for\s+(?:the\s+|my\s+)?weather\b", re.I),
        re.compile(r"\bmy\s+weather\s+location\s+(?:is|should be)\s+(?P<place>.+)", re.I),
        # "Set my location to Seattle" (hunt 2026-12-22: it got "I don't have GPS ... unless you tell me")
        re.compile(r"\b(?:set|change|update)\s+(?:my\s+)?(?:location|town|city)\s+(?:to|as)\s+(?P<place>.+)", re.I),
        re.compile(r"^\W*my\s+(?:location|town|city)\s+(?:is|should be)\s+(?P<place>.+)", re.I),
    )
    _WEATHER_ASK_SAVED = re.compile(
        r"\b(?:what|which|where)\b.*\b(?:town|city|place|location|zip)\b.*\bweather\b"
        r"|\b(?:what|where)\W*s?\s*(?:is\s+)?(?:my|the)\s+weather\s+location\b", re.I)
    _WEATHER_FORGET = re.compile(r"\b(?:forget|clear|remove|delete)\s+(?:my\s+|the\s+)?(?:weather\s+)?location\b", re.I)
    _WEATHER_SETUPISH = re.compile(r"\bweather\b.*\b(?:set|location|zip|town|city)\b|\b(?:set|zip|town|city)\b.*\bweather\b", re.I)

    @staticmethod
    def _version_reply():
        found = re.search(r"\d+(?:\.\d+)+", str(config.APP_VERSION))
        return f"I'm BMO version {found.group()}." if found else "I don't know my version number."


    # "What about tomorrow?" with the weather up (hunt 2026-12-22: it went to Main, which has no forecast to read).
    _DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    _WEATHER_MORE = re.compile(r"^(?:(?:and|what|how)(?: about)? )?(?:for |on |in )?(?P<when>today|tonight|tomorrow(?: (?:night|"
                               r"morning|afternoon|evening))?|the day after tomorrow|(?:this |the )?weekend|next week|"
                               rf"(?:this |next )?{_DAY}(?: (?:night|morning|afternoon|evening))?|"
                               # "this afternoon", "the morning", "the next few days", "Saturday and Sunday" (hunt 2026-12-22)
                               rf"this (?:morning|afternoon|evening)|the morning|the next (?:few|couple of|two|three|four|five|\d) "
                               rf"days|{_DAY} and {_DAY})$")

    def _confirm_by_voice(self, question, *, tag, target, extra_yes=(), extra_no=(), timeout=None):
        """Speak a yes/no question and wait for the owner's answer.

        A bare "no" declines (always safe); "yes" needs the Hey Bemo prefix, except for a brain switch or the weather
        town.
        Silence, timeout, or a missing microphone all mean NO.
        """
        source = self._active_microphone
        self._last_confirm_outcome = "expired"
        if source is None or self.stop_event.is_set():
            logger.warning("{} denied {}: no active microphone", tag, target)
            return False
        # Everyday yeses too (hunt 2026-12-16: "Hey BMO, yeah" was ignored without a word, and the question ran out as a
        # no). They still need "Hey BMO" like "yes"; said bare, he says how.
        affirmative = {"yes", "yes please", "approve", "confirm", "yeah", "yep", "yup", "sure", "okay", "ok", "go ahead",
                       "do it", "yes do it", "sure thing", "absolutely", "of course", "please do", *extra_yes}
        # Declining is always safe, so Whisper's spellings of "nah" count too
        # (live: "nah" came back as "Ma.").
        negative = {"no", "no thanks", "no thank you", "nope", "nah", "na", "naw", "nay", "ma", "nuh uh",
                    "no way", "not now", "don t",
                    "do not", "cancel", "cancel that", "stop", "deny", "never mind", "nevermind", *extra_no}
        self.state = State.RESPONDING
        self.speak(question)
        deadline = time.monotonic() + float(timeout or config.SPECIALIST_SWITCH_APPROVAL_TIMEOUT_SECONDS)
        self._awaiting_answer_until = deadline  # the ear on BMO's face while he waits for the answer
        hinted = woke_alone = False
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            # listen() performs the existing local Whisper transcription, no
            # new model or LLM call. It uses the already calibrated microphone.
            utterance = self.listen(source, take_typed=True)
            if not utterance:
                continue
            # parse() has no side effects: a wake heard here must not arm the
            # normal follow-up window (v1.28.7 leaked it into the next capture).
            # A clipped "Hey B-" ("Nemo yes") counts here: BMO just asked.
            # A typed answer is as good as "Hey BMO, ..." (2026-12-07): it was typed at his keyboard.
            typed = isinstance(utterance, Typed)
            woke, spoken = (True, self.voice_gate.parse(utterance)[1]) if typed else self.voice_gate.clipped_wake(utterance)
            answer = self._normalize_command_text(spoken).strip(". ")
            if answer not in affirmative and answer not in negative:
                # "Oh yes." was ignored as unrelated speech (live 2026-10-19): interjections in front and
                # "please/thanks" after don't change the answer (voice-command plan V3).
                tidy = re.sub(r"^(?:(?:oh|ah|um|uh|well|okay|ok)\s+)+", "", answer)
                tidy = re.sub(r"\s+(?:please|thanks|thank you)$", "", tidy).strip(". ")
                if tidy in affirmative or tidy in negative:
                    answer = tidy
            if tag == "MODEL_APPROVAL" and answer in {"yeah", "yep", "yup", "sure", "okay", "ok", "go ahead",
                                                      "do it", "yes do it", "sure thing"}:
                answer = "yes"  # a brain switch takes everyday yeses (decided 2026-10-19: plain yes)
            if not answer:
                # "Hey BMO" heard on its own, and "yes" after it (live 2026-12-12: the yes was lost): it counts as said
                # with Hey BMO.
                logger.info("{} ignored wake-only response", tag)
                woke_alone = woke
                continue
            woke, woke_alone = woke or woke_alone, False
            # Declining is always safe, so a bare "no" counts. Approving
            # still needs the explicit Hey Bemo prefix.
            if answer in negative:
                logger.info("{} declined target={} by voice reply", tag, target)
                self._last_confirm_outcome = "declined"
                self.state = State.THINKING
                return False
            if tag == "MODEL_APPROVAL" and answer not in affirmative:
                # "Hey Bemo, switch to main." answering "Would you like me to switch to Main?" was
                # thrown away twice as unrelated speech (live 2026-10-19). Naming the asked brain is
                # a yes; naming another brain is a no.
                phrase = self._extract_switch_target(spoken)
                named = self._match_profile_name(phrase) if phrase else None
                if named == target:
                    logger.info("{} approved target={} by naming it", tag, target)
                    self._last_confirm_outcome = "approved"
                    self.state = State.THINKING
                    return True
                if named:
                    logger.info("{} declined target={}: the owner named {}", tag, target, named)
                    self._last_confirm_outcome = "declined"
                    self.state = State.THINKING
                    return False
            if answer in affirmative:
                # A brain switch BMO just asked about takes a plain "yes" (decided 2026-10-19:
                # "yes" was refused twice). Everything else (computer actions, replacing files) still
                # needs "Hey BMO, yes".
                # Questions that change only his own settings take a bare "yes" too: saving the weather town (the
                # Windows test, 2026-12-25: its "yes" was refused). Anything acting on the computer or on files still
                # needs "Hey BMO, yes", so the TV can't approve it.
                if not woke and tag not in {"MODEL_APPROVAL", "WEATHER_LOCATION"}:
                    logger.info("{} ignored unprefixed yes; Hey Bemo, yes is required", tag)
                    if not hinted:
                        hinted = True
                        started = time.monotonic()
                        self.speak("Say: Hey BMO, yes.")
                        deadline += time.monotonic() - started
                    continue
                logger.info("{} approved target={} by explicit voice reply", tag, target)
                self._last_confirm_outcome = "approved"
                self.state = State.THINKING
                return True
            if typed:
                # Something else typed while he waits: that's a no, and the message is taken next (2026-12-07).
                self._typed_inbox().appendleft(utterance)
                logger.info("{} declined target={}: a typed message came instead", tag, target)
                self._last_confirm_outcome = "declined"
                self.state = State.THINKING
                return False
            logger.info("{} ignored unrelated speech ({} words)", tag, len(str(utterance or "").split()))
        logger.info("{} expired target={} (no change)", tag, target)
        self.state = State.THINKING
        return False

    def _voice_on(self):
        """Whether BMO says things out loud: his speech setting, and on the projects screen its voice toggle (2026-12-09,
        the owner's request). Everything he says is shown as text either way."""
        settings = self.interface_settings
        if not settings.tts_enabled:
            return False
        view = getattr(self, "library_view", None)
        return bool(getattr(settings, "project_voice", True) or view is None or not view.active
                    or view.kind != "projects")







    # --- Files into a project (2026-12-09, systems/project_files.py) --------------------------------------------------
    def _attachments(self):
        """The files waiting to go with the next message, in the project."""
        with self._visual_lock:
            if self._attached_project != self.project_manager.active_slug:
                return []
            return list(getattr(self, "_attached", None) or [])

    def _attach(self, paths, slug):
        with self._visual_lock:
            if self.project_manager.active_slug != slug:
                return
            if self._attached_project != slug:
                self._attached = []
            self._attached_project = slug
            self._attached.extend(path for path in paths if path not in self._attached)

    def unattach(self, name):
        """A click on a file's x above the typing box: it won't go with the message. It stays in the project."""
        with self._visual_lock:
            self._attached = [path for path in getattr(self, "_attached", None) or [] if path.name != name]

    def submit_drop(self, path):
        """A file or folder dropped on BMO's window, from the window's thread. In project mode it's copied into the open
        project now, beside the typing box, and goes with the next message: True. Elsewhere BMO says how when he's
        listening: False."""
        if self._update_input_locked():
            return False
        slug = self.project_manager.active_slug if self._project_mode() else None
        self.note_user_activity()
        if not slug:
            self._typed_inbox().append(DropHint())
            return False
        self._copy_project_attachments([Path(path)], slug)
        return True

    def _take_attachments(self, user_input):
        """The files waiting go with this message: their names in the chat, pictures to the brain as pictures, and the
        rest told about in _files_brief(). The message as it's kept."""
        from systems import project_files
        with self._visual_lock:
            slug = self.project_manager.active_slug
            files = list(self._attached) if slug and self._attached_project == slug else []
            self._attached = []
            self._turn_files_project = slug
        self._turn_files = files
        if not files:
            return user_input
        for path in files:
            if path.suffix.lower() in project_files.IMAGE_TYPES:
                self._selected_image_paths.append(str(path))
                if config.ENABLE_TASK_LEDGER and getattr(self, "_active_task_id", None):
                    try:
                        self.task_ledger.add_asset(str(path), kind="image")
                    except Exception:
                        logger.exception("Could not record the picture on the task")
        logger.info("FILES going with this message: {}", len(files))
        return f"{user_input}\n[Attached: {', '.join(path.name for path in files)}]"



    # "Auto brains", "brains on manual", "let me pick the brains" (2026-12-09), with Whisper's "brain's", "brian".
    _BRAINS_MODE = re.compile(
        r"^(?:(?:set|put|turn|switch|change|make)(?: the)? (?:brains?|brain s|brian) (?:to|on|onto)? ?"
        r"|(?:brains?|brain s|brian) (?:on |to )?)(?P<mode>auto|automatic|automatically|manual|manually)(?: mode)?$"
        r"|^(?P<mode2>auto|automatic|manual)(?: brains?| brain s| brain mode| brain switching)$"
        r"|^(?P<auto>(?:you |bmo )?(?:pick|choose|switch) (?:the )?brains?(?: for me| yourself| automatically| as needed))$"
        r"|^(?P<manual>(?:let me|i ll|ill|i will|i want to) (?:pick|choose) (?:the )?brains?(?: myself)?)$")

    # On the projects screen: BMO's answers spoken too, or text only (2026-12-09). "text mode", "mute" and "stop talking"
    # keep their old jobs; "voice of" / "boys off" are Whisper's spellings.
    _PROJECT_VOICE = re.compile(
        r"^(?:please )?(?:"
        r"(?P<off>(?:turn|switch|shut) off (?:your |the )?(?:voice|voices|speech|tts|talking)"
        r"|(?:turn|switch|shut) (?:your |the )?(?:voice|voices|speech|tts) off"
        r"|(?:voice|voices|boys|speech|tts) (?:off|of)"
        r"|(?:mute|disable|silence) (?:your |the )?(?:voice|speech|tts)|mute yourself"
        r"|text only|only text|just text|text answers only|(?:answer|answers|reply|replies) in text(?: only)?"
        r"|no (?:voice|talking)|(?:quiet|silent) mode|(?:stop|don t|do not) (?:talking|speaking|talk|speak) (?:out loud|aloud))"
        r"|(?P<on>(?:turn|switch) on (?:your |the )?(?:voice|voices|speech|tts|talking)"
        r"|(?:turn|switch) (?:your |the )?(?:voice|voices|speech|tts) (?:back )?on"
        r"|(?:voice|voices|boys|speech|tts) (?:back )?on"
        r"|(?:unmute|enable) (?:your |the )?(?:voice|speech|tts)|unmute yourself"
        r"|(?:talk|speak|say (?:your )?answers|read (?:your )?answers) (?:out loud|aloud)(?: again)?)"
        r")(?: please| again)?$")

    def _archive_local_exchange(self, command, response):
        self._record_message("user", command)
        self._record_message("assistant", response)
        # Raw messages are durable; do not launch a competing LLM summarization
        # request while the conversational model should stay warm.

    # --- A project's status and name (workbench W5) -------------------------------------------------------------------
    # "Put the project on hold", "mark the garage shelf done", "take it off hold" ("this/the/my project", a project's
    # name, or "number 2" with the project list up), "rename the project to Bike Rack". Whisper's "on hole" counts.
    _THIS_PROJECT = r"(?:this|the|my|our|current|open) project"
    _PROJECT_STATUS = re.compile("|".join((
        r"^(?:put|place|set|mark) (?P<hold>.+?) (?:on hold|on hole|on old|as on hold)$",
        r"^(?:pause|shelve|park) (?P<hold2>" + _THIS_PROJECT + r")$",
        r"^(?:mark|set) (?P<done>.+?) (?:as )?(?:done|finished|complete|completed)$",
        r"^(?P<done2>" + _THIS_PROJECT + r") is (?:all )?(?:done|finished|complete|completed)$",
        r"^(?:we re|were|we are|i m|im|i am) (?:all )?(?:done|finished) with (?P<done3>" + _THIS_PROJECT + r")$",
        r"^(?:take|bring) (?P<active>.+?) off (?:hold|hole)$",
        r"^(?:mark|set) (?P<active2>.+?) (?:as )?active(?: again)?$",
        r"^(?:unpause|resume|reactivate) (?P<active3>" + _THIS_PROJECT + r")$",
        r"^(?:rename|re name) (?P<rename>.+?) (?:to|as) (?P<to>.+)$",
        r"^(?:call|name) (?P<rename2>" + _THIS_PROJECT + r") (?P<to2>.+)$",
        r"^change (?:the name of )?(?P<rename3>" + _THIS_PROJECT + r")(?: s)?(?: name)? to (?P<to3>.+)$",
    )))





    _COMPUTER_POWER = re.compile(r"^(?:please )?(?:(?:restart|reboot|turn off|shut down|shutdown|power off|power down|switch off) "
                                 r"(?:the |this |my )?(?:computer|pc|machine|laptop)(?: now)?|(?:put|send) (?:the |this |my )?"
                                 r"(?:computer|pc|machine|laptop) to sleep|(?:turn|shut|switch|power) (?:the |this |my )?"
                                 r"(?:computer|pc|machine|laptop) (?:off|down))$")
    _WHAT_GAME = re.compile(r"^(?:(?:what|which) game is (?:this|that|on|playing)|what (?:am i|are we|is he|is she) playing|"
                            r"what game (?:am i|are we) playing|what(?: s| is) this game(?: called)?|what(?: s| is) the name of "
                            r"(?:this|the) game)$")


    _APP_OPEN = re.compile(
        r"^(?:(?:can|could|would|will) you |please |go ahead and |i want you to )*"
        r"(open|launch|start|boot up|bring up|pull up)\s+(.+?)(?:\s+(?:please|for me|now))*$"
    )
    _NOT_AN_APP = re.compile(
        # "files" alone is left out: "open files" usually means the file manager.
        # "file manager" is an app (2026-12-15: it was refused, and BMO's own hint says to ask for it that way).
        r"\b(?:file(?! (?:manager|browser|explorer|search))|folder|directory|document|pdf|website|site|url|http|www|tab|"
        r"page|project|script|link)\b"
        r"|\.(?:com|org|net|py|txt|pdf)\b|/"
    )

    _APP_ALIASES = {"files": "file manager", "my files": "file manager", "email": "mail", "e mail": "mail",
                    "my email": "mail", "system monitor": "task manager", "activity monitor": "task manager"}

    # "Open downloads", "open my documents folder" (hunt 2026-12-16: "I couldn't find an app called downloads"). Music,
    # videos and pictures need "folder": "open my music" is the music on BMO's screen.
    _HOME_FOLDER = re.compile(r"\b(?:my |the )?(?:(downloads?|documents?|desktop|home)(?: folder| directory)?|"
                              r"(music|videos?|movies|pictures?|photos)(?: folder| directory))\b")
    _SHOW_FOLDER = re.compile(r"^(?:(?:show|bring up|pull up|let me see|open up)(?: me)?|what(?: s| is) in) (?:my|the) "
                              r"(downloads?|documents?|desktop)(?: folder)?$")  # "what's in my downloads?" (hunt 2026-12-22)
    _FOLDER_NAMES = {"download": "Downloads", "document": "Documents", "desktop": "Desktop", "music": "Music",
                     "video": "Videos", "movie": "Videos", "picture": "Pictures", "photo": "Pictures"}








    _APP_SWITCH = re.compile(
        r"^(?:(?:can|could|would|will) you |please )*(?:switch to|go to|focus on|focus|bring)\s+(.+?)"
        r"(?:\s+to the front)?(?:\s+(?:please|for me|now))*$"
    )
    _APP_CLOSE = re.compile(
        r"^(?:(?:can|could|would|will) you |please )*(?:close|quit|exit)\s+(.+?)(?:\s+(?:please|for me|now))*$"
    )

    def _say_local(self, command, response):
        self.state = State.RESPONDING
        self.speak(response)
        self._archive_local_exchange(command, response)
        return True



    # Only about this computer: a general "what can you do?" opens the help center (systems/help_center.py).
    _CAPABILITY_QUESTION = re.compile(
        r"^(?:(?:so |okay |ok )?(?:what|which things?) can you (?:do|control|change|run)(?: on| with| in)? "
        r"(?:this|the|my|our) (?:computer|pc|machine|system)"
        r"|what can you (?:do|control) (?:here|on here)"
        r"|what (?:computer|machine|pc|system) (?:is this|am i on|are we on|are you on)"
        r"|(?:what are|list|tell me) your capabilities(?: here| on this computer)?"
        r"|(?:run a |give me a |do a )?capability (?:report|check))\b")

    # Answered from what BMO really saved (live 2026-10-19: asked the model, Coding guessed
    # a folder, failed to find it and wrote the whole game again).
    _SAVED_FILE_QUESTION = re.compile(
        # One misheard word may come first: "Demon where's the file for the game?" (live 2026-10-19).
        r"^(?:\w+ )?(?:(?:so|okay|ok|and|hey) )?(?:"
        # "it/them" only as "where is it / where did you put it": "where is it raining" isn't about a file.
        r"where\b(?:\W+\w+){0,6}?\W+(?:file|files|game|program|script|code)\b"
        r"|where(?: s| is|s| did you (?:put|save))? (?:it|them)(?: saved| now)?\W*$"
        r"|what did you (?:call|name|save) (?:it|the file|the game|the program|the script)\b"
        r"|what(?: s| is|s) the file (?:called|named)\b"
        # "what is the latest snake game file call?" (live 2026-10-19)
        r"|what(?: s| is|s| was)? the (?:\w+ ){0,4}(?:file|game|program|script)(?: \w+)? (?:call|called|named|name)\b"
        r"|what(?: s| is|s)? the name of the (?:\w+ ){0,3}(?:file|game|program|script)\b"
        r"|did you save (?:it|the file|the game|the program|the code)\b)")

    _HARDWARE_QUESTION = re.compile(
        r"^(?:(?:so |okay |ok )?(?:what|which) hardware (?:am i on|is this|are we on|are you on|do (?:i|you|we) have)"
        r"|what(?:'s| is) (?:inside |in )?(?:this|the|my) (?:computer|pc|machine)(?:'s hardware)?"
        r"|(?:what are )?(?:your|this computer's|the computer's|the system's|system) specs"
        r"|(?:run a |give me a |do a )?hardware (?:report|check)"
        r"|how much (?:memory|ram) (?:do you have|does this computer have|is there)"
        # "What computer are you running on?" (hunt 2026-12-22: Main, which can only guess)
        r"|what (?:kind of |sort of )?(?:computer|pc|machine|hardware) (?:are you(?: running)? on|am i (?:using|on)|is this|do i have)"
        r"|what (?:kind of |sort of )?(?:processor|cpu|graphics card|gpu) (?:do you have|does this computer have|is this|"
        r"are you (?:running )?on))\b")

    _SETTING_KEEP = re.compile(r"^(?:keep it|keep that|keep|save it|looks good|that's good|good|perfect|"
                               r"done|yes|that's fine|fine|lock it in)$")
    _SETTING_CANCEL = re.compile(r"^(?:cancel|no|put it back|change it back|undo|revert|never mind|go back|stop)$")

    @staticmethod
    def _describe_setting(kind, value):
        if kind == "text":
            return f"Text is {value} percent"
        if kind == "pointer":
            return f"The mouse pointer is {value} pixels"
        return ("The panel is hidden; it slides out when the mouse touches that screen edge" if value
                else "The panel is showing")

    def _setting_target(self, kind, current, parsed):
        if "value" in parsed:
            return parsed["value"]
        levels = desktop_settings.TEXT_LEVELS if kind == "text" else desktop_settings.POINTER_LEVELS
        target = desktop_settings.step(levels, current, parsed["dir"])
        if target is not None and parsed.get("big"):
            target = desktop_settings.step(levels, target, parsed["dir"]) or target
        return target



    # "Captions" and what Whisper may write for it ("captains", "capsions", "cap shuns"), with or without "closed".
    _CAPTION_WORD = r"(?:closed )?(?:captions?|captains?|captain s|caption s|capsions?|cap ?shuns?|cap shins?|subtitles?|sub titles?)"
    _CAPTIONS_ON = re.compile(
        rf"^(?:(?:turn|switch|put|flip) on (?:the |your |my )?{_CAPTION_WORD}(?: mode)?"
        rf"|(?:turn|switch|put|flip) (?:the |your |my )?{_CAPTION_WORD}(?: mode)? (?:back )?on"
        rf"|{_CAPTION_WORD}(?: mode)? (?:back )?on|(?:show|start|enable|use) (?:the |your |my )?{_CAPTION_WORD}(?: mode)?"
        rf"|{_CAPTION_WORD} mode|caption (?:yourself|what you say)"
        rf"|show (?:me )?(?:what|the words) you(?: re| are)? say(?:ing)?(?: on (?:the|your) screen)?)$")
    _CAPTIONS_OFF = re.compile(
        rf"^(?:(?:turn|switch|put|flip) off (?:the |your |my )?{_CAPTION_WORD}(?: mode)?"
        rf"|(?:turn|switch|put|flip) (?:the |your |my )?{_CAPTION_WORD}(?: mode)? off"
        rf"|{_CAPTION_WORD}(?: mode)? off|(?:hide|stop|disable|no|no more|close|clothes) (?:the |your |my )?{_CAPTION_WORD}(?: mode)?"
        rf"|stop showing (?:what|the words) you(?: re| are)? say(?:ing)?)$")

    def _handle_voice_command(self, command):
        normalized = self._normalize_command_text(command)

        if normalized in {
            "voice status",
            "permanent voice status",
            "what voice are you using",
        }:
            response = "I'm using my locally trained Piper voice, epoch twenty three."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "test voice",
            "test my voice",
            "test permanent voice",
            "voice test",
        }:
            response = str(config.VOICE_TEST_PHRASE)
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, "Voice test played.")
            return True

        # "import voice from usb": voice cloning left with Chatterbox (2026-10-19); Bemo explains instead
        # of the request going to Main.
        asked = re.match(
            r"^(?:import|clone|set up|setup|use|make)(?:\s+(?:my|the|a))?\s+(?:permanent\s+)?voice(?:\s+.+?)?\s+from\s+(?:usb|the usb|removable drive|the removable drive)$",
            normalized,
        ) or normalized == "make this my voice"
        if not asked:
            return False

        response = "I'm using my trained Piper voice. Changing it needs another exported Piper voice model."
        self.state = State.RESPONDING
        self.speak(response)
        self._archive_local_exchange(command, response)
        return True

    def _handle_local_command(self, command):
        """BMO's own commands; a second try with the cleaned wording (voice-command plan V3).

        The owner's words are tried first, exactly as before. Only if nothing matched is the
        cleaned form tried ("can you mute" -> "mute", "you need to press 7 in calculator" ->
        "press 7 in calculator"); the brain-name mishearing table is left out of that try.
        """
        # Which of his commands answered goes in the log (2026-12-22: a live check could only guess it from the reply's
        # word count); never what he said, which stays out of the log (2026-10-20).
        self._answered_by = None
        if self._handle_local_command_once(command):
            logger.info("LOCAL answered by {}", self._answered_by or "a step of the command order itself")
            return True
        from systems.voice_intents import canonical
        clean = canonical(command, mishearings=False)
        # Compared with the words as heard, full stop included: a sentence that differs only by its
        # punctuation is retried too ("go to sleep." live 2026-10-20).
        if clean and clean != self._normalize_command_text(command):
            if self._handle_local_command_once(clean):
                logger.info("VOICE understood after clean-up: {!r} -> {!r}", command, clean)
                logger.info("LOCAL answered by {}", self._answered_by or "a step of the command order itself")
                return True
        return False

    def _handle_local_command_once(self, command):
        normalized = self._normalize_command_text(command)

        late = self._gui_late_yes
        if late and normalized.strip(". !") in {"yes", "yes please", "do it", "go ahead", "okay do it"}:
            self._gui_late_yes = None
            if time.monotonic() < late["until"] and late.get("text"):
                # The yes came after the question timed out: do that request now.
                logger.info("GUI late yes: redoing {!r}", late["text"][:80])
                self._gui_preapproved = {"until": time.monotonic() + 600.0}
                self.respond(late["text"])
                self._gui_preapproved = None
                return True
            return self._say_local(command, "That question timed out, so I didn't change anything. "
                                            "Ask me again and I'll check with you first.")

        # Session control is always local and never consumes an LLM turn. It is
        # intentionally not archived as conversation/project memory.
        # Whisper often ends it with a full stop ("go to sleep." went to Main twice, live 2026-10-20).
        if getattr(self, "_current_turn_explicit_wake", False) and self._is_good_night(normalized):
            normalized = config.CANONICAL_SLEEP_PHRASE  # "Hey BMO, good night" (voice test 2026-12-16)
        if self._SLEEP_LATER.match(normalized.strip(" .!?")):
            # "Go to sleep in 10 minutes" went to Main, who could say it would (hunt 2026-12-22); he has no sleep timer.
            return self._say_local(command, "I can't go to sleep on a timer yet. Say go to sleep when you want me to.")
        if self._is_sleep_command(normalized):
            # 2026-10-20: means back to standby (as "shutdown yourself" does): the
            # Supervisor stops BMO and his brain is unloaded; the next "Hey BMO" starts him again.
            self._compact_before_closing()  # a big project chat is tidied up first (2026-12-10)
            self._close_voice_session()
            self.state = State.RESPONDING
            self.speak(config.VOICE_SLEEP_ACKNOWLEDGEMENT)
            # His eyes close slowly and Zzz's float up before the window goes (2026-11-24, systems/render.py).
            with self._visual_lock:
                self._falling_asleep_since = time.monotonic()
            self.stop_event.wait(float(config.SLEEP_ANIMATION_SECONDS))
            try:
                if self.supervisor is not None:
                    self.supervisor.stop_bemo()
            except SupervisorError:
                logger.warning("Supervisor unreachable; staying up with the conversation closed")
                with self._visual_lock:
                    self._falling_asleep_since = None  # still awake after all: his eyes open again
            return True

        if self._handle_emergency_call(command):
            return True
        if self._handle_repeat(command):
            return True

        # Before the timers, which would take "timer commands" for a timer with no time.
        if self._handle_help(command):
            return True

        if self._handle_reminder_command(command):
            return True

        if self._handle_sky_command(command):
            return True

        if self._handle_weather_alerts(command):
            return True

        offered = self._quick_scan_offered_at
        if (offered is not None and time.monotonic() - offered < 60
                and normalized.strip(". !") in {"yes", "yes please", "sure", "do it", "ok", "okay", "yeah"}
                and self.active_profile.get("vision")):
            # "yes" to "If you want a closer look, say detailed scan."
            self._quick_scan_offered_at = None
            self.respond("Do a detailed scan of the screen and describe what is on it.")
            return True

        saved_code = self._last_saved_code
        if (saved_code and time.monotonic() - saved_code["at"] < 3600 and len(normalized.split()) <= 10
                and self._SAVED_FILE_QUESTION.search(normalized)):
            names = saved_code["names"]
            what = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            response = f"{'It is' if len(names) == 1 else 'They are'} {what}, {saved_code['where']}."
            shown = response + ("\n" + "\n".join(saved_code["paths"]) if saved_code["paths"] else "")
            self.state = State.RESPONDING
            self.speak(response, display_text=shown)
            self._archive_local_exchange(command, shown)
            return True

        from systems import pc_status
        status_asked = pc_status.asked(normalized)
        if status_asked:
            return self._say_local(command, pc_status.temperature_reply() if status_asked == "temperature"
                                   else pc_status.disk_reply())

        if self._HARDWARE_QUESTION.search(normalized):
            # Portability plan P3: what is inside this computer, read now and saved.
            from systems import hardware_report
            if getattr(self, "_sound", None) is None:
                self._sound = host_sound() or False
            report = hardware_report.collect(config, sound=self._sound or None, display=self.display_manager)
            try:
                hardware_report.save(report, config.HARDWARE_PROFILE_PATH)
            except OSError:
                logger.warning("Could not save the hardware profile")
            response = hardware_report.spoken(report)
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if self._CAPABILITY_QUESTION.search(normalized):
            # Portability plan P1: what this computer lets BMO do, from what is installed.
            from systems.host import capabilities, detect_host, spoken_report
            if getattr(self, "_host", None) is None:
                self._host = detect_host()
            response = spoken_report(self._host, capabilities(
                self._host, vision_files=bool(getattr(config, "GUI_VISION_MODEL", None)) and config.GUI_VISION_MODEL.exists()))
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if normalized in {
            "list commands", "list voice commands", "voice commands",
            "what commands do you know", "what can i say", "help",
        }:
            self.state = State.RESPONDING
            response = compact_spoken_summary()
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # The radio (2026-11-24): every radio command says "radio" or "station", so it goes first.
        if self._handle_radio_command(command):
            return True

        if config.LITE and self._LITE_PROJECT_ASK.match(normalized.strip(" .!?")):
            return self._say_local(command, self.NO_PROJECTS_IN_LITE)
        if config.LITE and self._handle_lite_screensaver(command, normalized):
            return True

        # Files into the open project (2026-12-09): "bring in bracket.stl from downloads".
        if self._handle_bring_files(command):
            return True

        # The movie and game libraries (2026-10-28): before the player and the games, which also hear "play".
        if self._handle_library_command(command):
            return True

        if self._handle_show_face(command):
            return True

        if self._handle_sort_downloads(command):
            return True

        if self._handle_sort_usb(command):
            return True

        if self._handle_speed_test(command):
            return True

        if self._handle_eject_usb(command):
            return True

        if self._PARTS_MENU_QUESTION.match(normalized.strip(" .!?")):
            # "Hey BMO, show me the shapes" (2026-10-22): the 3D shapes menu for a minute.
            from systems import part_gallery
            part_gallery.draw_in_background(delay=0)
            self._show_parts_menu(60)
            response = "Here are my shapes. Tell me the part you want, with its sizes in millimeters."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if self._handle_weather_setup(command):
            return True

        if self._handle_weather_memory(command):
            return True

        if self._handle_personal_memory(command):
            return True

        if self._weather_follow_up(command):
            return True

        # Live weather/location questions are answered from a real data source
        # or honestly declined here, before any model can invent an answer.
        topic = live_data_topic(command)
        if topic:
            if topic in CLOCK_TOPICS:
                response = clock_reply(topic)
            elif topic == "time_in":
                response = self._time_in_reply(command)
            elif topic == "version":
                response = self._version_reply()
            elif topic in ("weather", "location"):
                response = self._weather_reply(topic, command)
                if not response:
                    return True
                if topic == "weather":
                    self._show_weather(command)
            else:
                response = HONEST_REPLIES[topic]
            logger.info("GROUNDING live-data question topic={} answered without a model", topic)
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # Persistent presentation controls are local and model-independent.
        if self._handle_project_voice(command):  # before the face's own speech switch (2026-12-09)
            return True
        if self._handle_interface_command(command):
            return True

        # Display resolution/crop previews are local and deterministic. Every
        # change is temporary until a separate approval turn saves it.
        if self._handle_brightness(command):
            return True

        if self._handle_display_command(command):
            return True

        # Volume, mute and sound output: local, read back after each change.
        if self._handle_sound_command(command):
            return True

        # Text size, pointer size, panel auto-hide: previewed, kept on "keep it".
        if self._handle_desktop_setting(command):
            return True

        # Voice status and test are deterministic and never sent to an LLM.
        if self._handle_voice_command(command):
            return True

        # His own frame editor and desktop pet (2026-12-23): before the movies, where "show ..." could be a title.
        if self._handle_own_app(command, normalized):
            return True

        # Movies and shows (2026-10-20): before the games, which also answer "play <name>".
        if self._handle_music_command(command):
            return True

        if self._handle_media_command(command):
            return True

        if self._QUIET_PLEASE.match(normalized.strip(" .!?")):
            # "Be quiet" with no alarm going off and nothing playing (hunt 2026-12-22): it went to Main, which answered
            # out loud. He stays quiet, as asked.
            logger.info("QUIET asked with nothing to quiet; nothing said")
            self.state = State.READY
            return True

        # App lifecycle is local/deterministic: the LLM never gets an arbitrary
        # shell.  A command like "Hey Bemo, boot emulator" remains available
        # even while a large model is loading or after a model failure.
        if self._handle_supervisor_command(command):
            return True

        if self._handle_maintenance_command(command):
            return True

        if self._handle_downloads_question(command):
            return True

        if self._handle_update_command(command):
            return True

        if self._handle_coding_tools(command):
            return True

        if self._handle_learn_voice(command):
            return True

        if self._handle_work_on_step(command):
            return True
        if self._handle_make_plan(command):
            return True
        if self._handle_project_page(command):
            return True
        if self._handle_brains_mode(command):
            return True
        if self._handle_move_chat_command(command):
            return True
        if self._handle_compact_command(command):
            return True
        if self._handle_show_notes(command):
            return True

        if self._handle_project_fact_capture(command):
            return True

        if self._handle_plan_command(command):
            return True

        if self._handle_day_question(command) or self._handle_task_command(command) or self._handle_file_history(command):
            return True
        if self._handle_fact_question(command) or self._handle_trend_question(command) or self._handle_memo(command):
            return True
        if self._handle_saved_prompt(command):
            return True
        if self._handle_work_log_question(command):
            return True

        if self._handle_project_status(command):
            return True

        # Project commands are deliberately model-independent and work even if
        # the currently selected LLM is weak or a future model changes behavior.
        project_before = self.project_manager.active_slug
        handled = self._handle_project_command(command)
        if self.project_manager.active_slug != project_before:
            # Another project or none: the last one's talk leaves this conversation too (2026-11-01), and the new
            # one's own last few messages come back (2026-12-08).
            self._follow_project()
        if handled:
            return True

        if not config.ENABLE_VOICE_MODEL_SWITCHING:
            return False

        # Which brain is active is a fact Bemo knows, never a model's guess.
        # Live 2026-10-18: Main answered "Yes, I'm on the coding model."
        status = re.search(
            r"\b(?:which|what) (?:model|brain|mode|specialist)\b.*\b(?:you|this|active|using|on)\b"
            r"|\bcurrent (?:model|brain|mode)\b"
            r"|\b(?:are you|is this|am i talking to)(?: on| using| in| running| still on)? (?:the )?(?P<asked>[a-z ]+?) (?:model|brain|mode|specialist)\b",
            normalized.strip(". "),
        )
        if status:
            current = self._profile_spoken_name(self.active_profile_name)
            response = f"I'm on {current} right now."
            asked = self._match_profile_name(status.group("asked") or "") if status.group("asked") else None
            if asked and asked != self.active_profile_name:
                response = f"I'm on {current} right now, not {self._profile_spoken_name(asked)}."
            return self._say_local(command, response)

        list_phrases = {
            "list models",
            "list model profiles",
            "what models do you have",
            "what model profiles do you have",
        }
        if normalized in list_phrases:
            names = ", ".join(config.MODEL_PROFILES.keys())
            response = f"My profiles are {names}."
            self.state = State.RESPONDING
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        # One-shot specialist delegation: "Hey Bemo, ask coder to fix the tests"
        # loads the specialist, executes that task immediately, then the normal
        # respond() finally block unloads it and preloads the main brain again.
        delegate = re.match(
            r"^(?:ask|use)\s+(?:the\s+)?(.+?)(?:\s+model)?\s+(?:to|for)\s+(.+)$",
            normalized,
        )
        if delegate:
            profile_name = self._match_profile_name(delegate.group(1))
            task = delegate.group(2).strip()
            if profile_name and profile_name != config.MAIN_MODEL_PROFILE and task:
                ok, response = self._switch_profile(profile_name)
                if not ok:
                    self.state = State.RESPONDING
                    spoken = ("Okay, I will stay on this model." if response == "USER_DECLINED_MODEL_SWITCH" else response)
                    self.speak(spoken)
                    self._archive_local_exchange(command, spoken)
                    return True
                self.respond(task, preserve_project=True)
                return True

        if self._NOTHING_TO_STOP.match(normalized.strip(" .!?")):
            # A plain "stop" that no alarm, music, radio, movie or job took (live check 2026-12-22: said after a timer
            # had spoken and was done, it went to Main, which said it had stopped something). Nothing is going on, so
            # nothing is said, as with "be quiet".
            logger.info("STOP asked with nothing going on; nothing said")
            self.state = State.READY
            return True

        target_phrase = self._extract_switch_target(command)
        if target_phrase is None:
            return False

        profile_name = self._match_profile_name(target_phrase)
        self.state = State.RESPONDING
        if profile_name is None:
            response = "I didn't catch which brain. Say switch to coding, or switch to main."
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True

        if profile_name == self.active_profile_name:
            # Said nothing before (live 2026-10-19: "switch to the cooking brain" while on Coding, twice).
            self._manual_profile_pin = profile_name != config.MAIN_MODEL_PROFILE
            response = f"I'm already using {self._profile_spoken_name(profile_name)}."
            self.speak(response)
            self._archive_local_exchange(command, response)
            return True
        ok, response = self._switch_profile(profile_name, pin=True,
                                            ask=profile_name != config.MAIN_MODEL_PROFILE)
        if ok:
            # _switch_profile already announced that the newly loaded model is
            # ready. End this turn here and wait for the actual task.
            self._archive_local_exchange(command, response)
            return True
        spoken = ("Okay, I will stay on this model." if response == "USER_DECLINED_MODEL_SWITCH" else response)
        self.speak(spoken)
        self._archive_local_exchange(command, spoken)
        return True

    def _handle_lite_screensaver(self, command, normalized):
        """"Turn on the screensaver" in BMO Lite: his own screensaver, which then comes on only while his face fills a
        second monitor (the owner, 2026-12-23: a CRT beside someone's own screen)."""
        found = self._LITE_SCREENSAVER_SWITCH.match(normalized.strip(" .!?"))
        if not found:
            return False
        word = found.group("a") or found.group("b") or found.group("c") or found.group("d")
        on = word in ("on", "enable", "start using")
        self.interface_settings.set_second_screen_saver(on)
        return self._say_local(command, self.SCREENSAVER_ON_IN_LITE if on else self.SCREENSAVER_OFF_IN_LITE)

    @staticmethod
    def _date_line(now=None):
        from datetime import datetime
        now = now or datetime.now()
        return f"Today is {now.strftime('%A')}, {now.strftime('%B')} {now.day}, {now.year}."


    # "it" / "that" and friends carry on from the turn before; words that always mean the project or its files.
    _CARRIES_ON = re.compile(r"\b(?:it|its|it's|that|this|those|these|them|one|again|also|too|instead)\b", re.I)

    def _chat_room(self) -> int:
        """The room for the conversation: more in project mode, where auto-compact keeps it from running out
        (2026-12-09, systems/compaction.py)."""
        room = self.history_char_budget(getattr(self, "active_profile", None))
        return max(room, int(config.PROJECT_CHAT_CHAR_BUDGET)) if self._project_brains() else room

    @staticmethod
    def _chunk_content(chunk):
        try:
            return chunk.message.content or ""
        except AttributeError:
            return chunk.get("message", {}).get("content", "")













    PACKAGE_BUILT = "I built the executable. It's in the project's dist folder."
    PACKAGE_FAILED = "The executable build didn't work."

    def _finish_requested_package(self):
        if self._project_package_declined:
            return "The executable build was not approved. The Python source is saved."
        results = getattr(self, "_project_package_results", {})
        if results:
            path = next(reversed(results))
            report, digest, data = results[path]
            if report.startswith("exit=0\n"):
                try:
                    changed = _sha256(Path(path)) != digest
                except OSError:
                    changed = True
                if changed:
                    report = self._build_project_executable(path, data)
            return report.removeprefix("exit=0\n")
        pm = self.project_manager
        # Every file the job saved, over all its turns (2026-12-15: a job finished by a keep-going turn looked only at
        # that turn's files, and one fixed protocol.py would have been built as the app).
        written = list(getattr(self, "_job_files", []) or []) + list(getattr(pm, "written", ()) or ())
        paths = dict.fromkeys(str(path) for path in written if str(path).lower().endswith(".py")
                              and (pm.active_workspace / str(path)).is_file())
        # The app is the one that opens a window and starts itself (2026-12-15: BMO asked the owner which file mid-job):
        # asked only when that isn't one file. A test or helper module is never built as the app.
        apps = [p for p in paths if self._starts_a_window(p)]
        if not apps:
            # The window's file started by another (2026-12-16: main.py starts ui.py): that file is the app.
            workspace = pm.active_workspace
            windows = [p for p in paths if "tests" not in Path(p).parts
                       and re.search(r"\b(?:mainloop\(|QApplication\(|pygame\.display\.set_mode\b|exec\(\))",
                                     (workspace / p).read_text(encoding="utf-8", errors="replace"))]
            apps = list(dict.fromkeys(e for w, e in ((w, pm._app_entry(workspace, w)) for w in windows)
                                      if self._starts_a_window(e) or e != w and pm._MAIN_GUARD.search(
                                          (workspace / e).read_text(encoding="utf-8", errors="replace"))))
        if len(apps) == 1:
            paths = {apps[0]: None}
        elif not apps:
            paths = {p: None for p in paths if "tests" not in Path(p).parts and not Path(p).name.startswith("test_")}
        if len(paths) == 1:
            return self._build_project_executable(next(iter(paths))).removeprefix("exit=0\n")
        return ("I need the Python entry point to build the executable. "
                "Say or type build executable followed by its .py path.")


    # What a brain on a job is told when the step it wants is the owner's to do (2026-12-16: told only "keep working",
    # Heavy spent 27 minutes trying every other way to put a launcher in the owner's menu).
    OWNER_STEP = ("If what's left can only be done outside the project or on the owner's computer, stop and say exactly "
                  "what the owner should do in your final answer.")

    # What computer control does on a project job: files, and a look at what's running.
    _JOB_COMPUTER_ACTIONS = frozenset({"status", "list", "read_text", "write_text", "append_text", "mkdir", "copy", "move",
                                       "delete", "processes"})
    # Asked once a job when what's left is partly the owner's (2026-12-16: "I'll create the launcher file in the project,
    # then give you the exact commands to install it:" ended the job without the commands).
    OWNER_GAP = "Some of what's left can only be done by the owner, so the final answer should give the exact steps."

    def _note_owner_wall(self):
        """This turn ran into something only the owner can do: a program run, a place outside the project."""
        self._turn_owner_walls = self._turn_owner_walls + 1

    def _owners_words(self):
        """The owner's own request this turn: on a turn a job carried on into, the request that started the job, not
        BMO's own "keep going" (2026-12-16: a launch was refused as unasked-for, and a place the owner named was missed)."""
        request = str(self._agent_request or "")
        if request.startswith(getattr(self, "KEEP_GOING_MARK", "\0")):
            request = str(getattr(self, "_job_request", "") or "")
        return request

    @staticmethod
    def _moved_tool_note(name):
        return f" (The path you gave is outside the project, so it's in the project as {name}. {Chat.OWNER_STEP})"


    _GENERIC_FOLDERS = {"home", "tmp", "var", "usr", "opt", "src", "lib", "bin", "etc", "dev", "shm", "mnt", "media",
                        "srv", "root", "run", "local", "share", "code", "projects", "workspace"}

    def _owner_named_place(self, path):
        """Whether the owner's request names this place: the whole path, or a folder of it by name ("save it to my
        Desktop"). Then a file goes there, by a computer action; any other place outside the project is a brain's slip
        and the file lands in the project (2026-12-13: one rule for every way a file is written)."""
        request = self._owners_words().lower()
        if not request:
            return False
        path = Path(path)
        # A path or folder must follow a write verb as its destination. A file's name may come between ("save
        # snake.py to my desktop"), and "on the desktop" counts (2026-12-13: both landed in the project).
        destination = (r"\b(?:save|write|put|export|copy|move|store|place)\b"
                       r"(?:[^\n.!?;]|\.(?=\S))*?\b(?:to|in|into|under|at|on|onto)\s+(?:(?:my|the)\s+)?[\"']?")
        # "Don't save it to the desktop" names the desktop only to rule it out (2026-12-13).
        refused = re.compile(r"\b(?:don't|dont|do not|never|not)\s+(?:\w+\s+){0,2}$")
        parents = path.parents
        folders = [parent.name for parent in parents if len(parent.name) > 2
                   and parent.name.casefold() not in self._GENERIC_FOLDERS and parent != Path.home()]
        paths = [str(item) for item in (path, *parents) if item != Path("/")]
        paths += ["~" + item[len(str(Path.home())):] for item in paths if item.startswith(str(Path.home()) + "/")]
        boundary = r"(?=$|[\s,;!?)\"']|\.(?:\s|$))"
        for candidate in (*paths, *folders):
            for found in re.finditer(destination + re.escape(candidate.lower()) + r"/?" + boundary, request):
                if not refused.search(request[:found.start()]):
                    return True
        return False

    def _moved_name(self, path):
        """A file the brain wrote this turn by a path outside the project is read back from where it went."""
        text = str(path or "").strip()
        draft = (self._turn_drafts or {}).get(text)
        if draft:
            return draft
        if not self.project_manager.outside_workspace(text):
            return path
        return getattr(self, "_moved_paths", {}).get(str(Path(text).expanduser()), path)

    # Awaiting the owner's OK on the wording (2026-12-13).
    CODE_SAVED_OUTSIDE = "I saved {name} in {folder}, where you asked."
    CODE_CUT_OFF = "My answer hit its length limit, so the last file wasn't finished, and it isn't saved."

    @staticmethod
    def _moved_sentence(names):
        if len(names) == 1:
            return f"{names[0]} was meant for outside the project, so I saved it in the project instead."
        listed = ", ".join(names[:-1]) + " and " + names[-1]
        return f"{listed} were meant for outside the project, so I saved them in the project instead."

    def _write_outside(self, path, content):
        """A file the owner asked to have outside the project, written by a computer action (its safety checks, and
        its spoken OK where they ask for one). Whether it's there now."""
        try:
            self._execute_shared_tool("computer_control", {"action": "write_text",
                                                           "args": {"path": str(path), "content": content}})
            return Path(path).is_file() and Path(path).read_text(encoding="utf-8", errors="replace") == content
        except Exception:
            logger.exception("Could not write {} outside the project", path)
            return False

    # The owner's approved wording (2026-12-13); it had been changed without their OK in c516f5f.
    TRIED_APP_WORKS = "I tried the app on a hidden screen: it started, and every button worked."
    TRIED_APP_CRASHED = "I tried the app on a hidden screen, and it crashed."



    # A coding job keeps going by itself (the owner, 2026-12-15: "gets the job and completes it all on his own"): when a
    # turn ends with work still open, the next turn is queued like a typed message, up to KEEP_GOING_TURNS times in a
    # row, and only while each turn saves something or runs a check. Esc or "stop" ends it, as for any turn.
    KEEP_GOING_MARK = "[BMO, keep going] "


    JOB_PAUSED = "I've stopped working on this job by myself for now. Say keep going to carry on."
    JOB_STILL_WORKING = "I'm still working on that job."



    # The owner carrying a paused job on (2026-12-15), with the other ways to say it and Whisper's versions.
    _OWNER_CONTINUES = re.compile(
        r"^(?:(?:ok|okay|yes|yeah|sure|please|alright|all right|go ahead and|now)\s+)*"
        r"(?:keep going|keep on going|keep working|keep at it|carry on|go on|continue|keep go in|keep goin|keep doing it|"
        r"finish (?:it|the job|the project|up)|get back to (?:it|work|the job)|resume(?: the job)?|"
        r"fix (?:it|that|the app|the crash|the bug)|fix it please)"
        r"(?:\s+(?:on|with)\s+(?:it|the job|the project|the code|the app))?(?:\s+(?:please|then|now))*$")

    def _owner_continues(self, request):
        try:
            said = self._heard(request)
        except Exception:
            noted("chat._owner_continues")
            said = re.sub(r"[^a-z ]+", " ", str(request or "").lower())
        said = re.sub(r"^(?:hey\s+)?(?:bmo|bemo|beemo)\s+", "", re.sub(r"\s+", " ", said).strip())
        return bool(self._OWNER_CONTINUES.match(said))

    def _nudge(self, messages, text):
        """BMO's word to a brain mid-run. A brain that thinks but can't keep its thinking in the prompt (Engineering:
        no preserve_thinking in its chat format) gets it inside the last tool result, since a new message there
        rewrites how every earlier step is shown and the engine reads the whole run again (2026-12-16). The others get
        it as its own message, as before."""
        model = str((getattr(self, "active_profile", None) or {}).get("model") or "")
        spec = (getattr(config, "ENGINE_MODELS", {}) or {}).get(model) or {}
        thinks_unkept = "--reasoning-format" in [str(f) for f in spec.get("flags", [])] and not spec.get("keep_thinking")
        if thinks_unkept and messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "tool":
            messages[-1] = dict(messages[-1], content=f"{messages[-1].get('content', '')}\n\n[BMO: {text}]")
        else:
            messages.append({"role": "system", "content": text})


    # The last sentence announcing more work: "Let me try a different approach", "Now I'll write the client:". Not "Let
    # me know if you need anything else" or "I'll be here".
    _ANNOUNCES_MORE = re.compile(
        r"(?:^|[.!?:]\s+)(?:let me (?!know)|let's |next,? i |now i(?:'ll| will) |i'm going to |i need to |"
        r"i(?:'ll| will) (?:now |next |then )?(?:try|fix|write|add|update|create|run|rewrite|implement|change|finish|"
        r"build|test|check|make|move|save)\b)[^.!?]*[.!?:]?\s*$", re.I)

    # Files a request names for the job to make: code and docs, never a data file like habits.json that the app makes
    # when it runs.
    _NAMED_FILE = re.compile(r"(?<![\w./-])((?:[\w-]+/)*[\w-]+\.(?:py|md)|requirements(?:-[\w-]+)?\.txt|pyproject\.toml)(?![\w-])")
    # Words just before a name that mean it isn't wanted in the end: "delete old.py", "rename a.py to b.py", "no README".
    _NOT_WANTED = re.compile(r"\b(?:delete|deleting|remove|removing|rename|renaming|move|moving|drop|without|instead of|"
                             r"replace|replacing|don't|do not|never|no|skip|old)\b[^.\n]*$", re.I)
    _GAP_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".pytest_cache", ".mypy_cache"}


    # An answer that needs the owner: their OK, or something done outside the project or on their computer.
    _NEEDS_OWNER = re.compile(
        r"\b(?:approv(?:e|al|ed|ing)|permission|the owner|your ok(?:ay)?|sudo|root access|admin(?:istrator)? (?:rights|"
        r"access)|system (?:location|folder|directory)|outside (?:the|this) project|prompt you|on your (?:computer|system|"
        r"desktop|machine)|you(?:'ll| will)? need to|please (?:run|install|copy|move|open))\b", re.I)

    def _failing_check_unchanged(self):
        """The kind of this turn's last check when it failed and no code has changed since, else None."""
        evidence = getattr(self, "_project_check_evidence", None) or []
        if not evidence or not self._project_mode():
            return None
        kind, passed, revision = evidence[-1]
        return kind if passed is False and revision == self._code_revision() else None




    _PROJECT_VERIFICATION = re.compile(
        r"(?<!to )\b(?:run|rerun|execute)\s+(?:(?:the|any|a|appropriate|automated|functional|relevant)\s+)*"
        r"(?:verification|tests?|checks?|regressions?|smoke tests?)\b"
        r"|\b(?:test|verify)\s+(?:it|them|that|whether|the (?:feature|app|client|relay|program|implementation))\b",
        re.I,
    )
    _NOT_CODE = (".md", ".txt", ".rst")


    _FUNCTIONAL_CHECKS = {"python-unittest", "pytest", "npm-test", "cargo-test", "go-test", "java-test"}



    _AGREEMENT = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|please do|sounds good|"
                            r"go for it|absolutely)\b", re.I)
    _OFFER_TO_WRITE = re.compile(r"[^.?!\n]*\b(?:want|would you like|shall|should|do you want)\b[^.?!\n]{0,40}?"
                                 r"\b(?:write|create|make|build|code)\b[^.?!\n]*\?", re.I)

    def _offer_just_accepted(self, request):
        """The offer sentence when the owner just said yes to "Want me to write …?" (review 2026-10-19:
        the code written after a "yes" was never saved, because "yes" doesn't ask for a file)."""
        if not self._AGREEMENT.match(str(request or "")):
            return ""
        history = list(getattr(self, "chat_history", None) or [])
        if history and history[-1].get("role") == "user":
            history = history[:-1]  # the "yes" itself
        last = next((m for m in reversed(history) if m.get("role") == "assistant"), None)
        found = self._OFFER_TO_WRITE.search(str((last or {}).get("content", "")))
        if not found:
            return ""
        verb = re.search(r"\b(?:write|create|make|build|code)\b[^?]*", found.group(0), re.I)
        return verb.group(0).strip() if verb else ""  # "write a Python snake game" (names the file)

    def _keep_earlier_program(self, payload):
        """A new program never replaces an earlier one: 'write a snake game' again saves
        snake_game_2.py without asking; 'fix the snake game' still asks before replacing."""
        from systems.code_blocks import alternative_name, changes_existing
        raw = str(payload.get("path") or "")
        path = Path(raw).expanduser() if raw else None
        created = getattr(self, "_code_turn_created", None)
        if created is None:
            created = self._code_turn_created = set()
        if not path or str(path) in created:
            return payload  # nothing to keep, or this turn's own new file being corrected
        if not path.exists():
            created.add(str(path))
            return payload
        if changes_existing(getattr(self, "_owners_words", lambda: str(self._agent_request))()):
            return payload
        fresh = path.parent / alternative_name(path.name, lambda name: (path.parent / name).exists())
        created.add(str(fresh))
        logger.info("CODE {} exists; the new program goes to {}", path, fresh)
        redirects = getattr(self, "_code_path_redirects", None)
        if redirects is None:
            redirects = self._code_path_redirects = {}
        for old in [key for key, value in redirects.items() if value == str(path)] + [raw, str(path)]:
            redirects[old] = str(fresh)
        moved = dict(payload)
        moved["path"] = str(fresh)
        return moved

    _OPEN_ASKED = re.compile(r"\b(open|show|launch|run|play|start|view|test)\b", re.I)




    # The work is finished when this is spoken: "Let me create the game" (bench 2026-10-19)
    # and "save it as snake_game.py" (BMO already did) would be wrong to say.
    _UNSPOKEN_SENTENCE = re.compile(
        r"^(?:let me|let's|i'll|i will|i'm going to|now,? i'll|first,? i'll)\b"
        r"|\b(?:copy (?:all |the |this )*(?:code|text)|save (?:it|this|the (?:code|file)) as|paste (?:it|the code))\b", re.I)

    def _details_hint(self):
        """Where the full answer can be read. In face mode nothing is on screen (live 2026-10-19:
        "the details are on my screen" while the face showed)."""
        settings = getattr(self, "interface_settings", None)
        mode = getattr(settings, "display_mode", "face") if settings is not None else "face"
        return (" The details are on my screen." if mode == "text"
                else " Say Hey BMO, text mode, to read the details.")



    _SHORT_ANSWER = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|please|do it|go ahead|go for it|that one|"
                               r"the (?:first|second|third|last) one|correct|right|exactly|absolutely|definitely|"
                               r"that'?s (?:it|right|the one)|no|nope)\b")

    def _active_role(self):
        """The active brain's job: "normal" (Main), "coding" or "engineering". A local brain says it in its profile;
        before, its own name was taken for the job, and a local Engineering brain got none of Engineering's tools
        (review 2026-12-12). Written out where it's used too, as the older tests copy those methods on their own."""
        return (getattr(self, "active_profile", None) or {}).get("role") or self.active_profile_name

    def _tool_schemas_for_active_profile(self, user_input=""):
        tools = self._shared_tool_schemas()
        if config.ENABLE_ENGINEERING_TOOLS and self.active_profile.get("engineering_tools"):
            tools.extend(engineering_tool_schemas())
        if config.ENABLE_VISION_ASSIST_TOOLS and self.active_profile.get("vision_assist_tools"):
            tools.extend(vision_tool_schemas())
        if config.ENABLE_HARDWARE_DIAGNOSTICS and self.active_profile.get("diagnostic_tools"):
            tools.append(diagnostics_tool_schema())
        if config.ENABLE_TECHNICAL_REFERENCE_LIBRARY and self.active_profile.get("reference_tools"):
            tools.append(reference_library_tool_schema())
        if config.ENABLE_INSTRUMENT_TELEMETRY and self.active_profile.get("instrument_tools"):
            tools.append(instrument_tool_schema())
        if config.ENABLE_DATA_LOGGER and self.active_profile.get("data_logger_tools"):
            tools.append(telemetry_tool_schema())
        if config.ENABLE_PROJECT_TOOLS and self.project_manager.active_slug:
            if self.active_profile.get("project_tools"):
                tools.extend(self._project_tool_schemas())
            else:
                tools.extend(t for t in self._project_tool_schemas()
                             if t["function"]["name"] in READ_ONLY_PROJECT_TOOLS)
        allowed = tool_names_for_request(
            user_input,
            ((getattr(self, "active_profile", None) or {}).get("role") or self.active_profile_name),
            bool(self.project_manager.active_slug),
        )
        # A short answer to Main's own question ("yes", "do it", "that one") keeps the tools of the turn that
        # asked it (live 2026-10-20: "Did you mean ~/BMO-code/trash-test.txt?" -> "Yes" got no tools, so Main
        # couldn't delete it and said it had).
        last = getattr(self, "_last_turn_tools", None)
        answer = str(user_input or "").strip().lower()
        if (last and time.monotonic() - last[0] < 180 and len(answer.split()) <= 6
                and self._SHORT_ANSWER.match(answer)):
            allowed |= set(last[1])
        gui_task = getattr(self, "_gui_task", None) or {}
        if gui_task.get("escalated"):
            allowed.add("gui")  # a one-step command needed more than one step
        elif "gui" in allowed and not self._mentions_open_app(user_input, gui_task):
            allowed.discard("gui")  # "what is a tab in python" is not about an app
        for category in getattr(self, "_requested_local_tool_categories", set()):
            if category == "computer":
                allowed.update({"computer_control", "gui"})
            elif category == "files":
                allowed.update({"find_files", "select_image"})
            elif category == "project" and self.project_manager.active_slug:
                allowed.update({"get_project_facts", "set_project_fact", "supersede_project_fact", "search_project_assets", "select_project_image"})
            elif category == "vision":
                allowed.update({"select_image", "crop_zoom_image", "ocr_image"})
            elif category == "engineering" and self.active_profile.get("engineering_tools"):
                allowed.update(ENGINEERING_TOOL_NAMES)
            elif category == "references" and self.active_profile.get("reference_tools"):
                allowed.update({"lookup_technical_reference", "technical_reference_library"})
            elif category == "instruments" and self.active_profile.get("instrument_tools"):
                allowed.update({"instrument_telemetry", "data_logger"})
            elif category == "coding" and self.active_profile.get("project_tools") and self.project_manager.active_slug:
                allowed.update({"list_project_files", "read_project_file", "search_project", "write_project_file", "replace_project_text", "replace_project_lines", "show_project_diff", "run_project_check"})
        if getattr(config, "CODE_SAVE_BLOCKS", True) and not getattr(self, "_writes_whole_files", lambda: False)():
            # Whole files arrive as code blocks that BMO saves (_save_code_blocks); a
            # whole program inside one tool call broke Ollama's parser (2026-10-18).
            allowed.discard("write_project_file")
        if hasattr(self, "_recent_3d_part") and self._recent_3d_part():
            allowed.update({"make_cad_part", "make_cad_model"})  # "make it taller" names no part
        # The tools a brain has been offered stay offered (in a project since 2026-12-10; in chat mode too since
        # 2026-12-15): they come first in what it reads, so a tool coming and going made it read the whole chat again
        # (live: 33 s and 98 s in a project; in chat mode 31 of Main's 99 requests in a week, 20 s each). Only a tool
        # it hasn't had before still changes the start.
        if not hasattr(self, "_project_tools_offered"):
            self._project_tools_offered = {}
        where = self.project_manager.active_slug if self._project_mode() else "chat mode"
        offered = self._project_tools_offered.setdefault((where, self.active_profile_name), set())  # each brain its own
        offered.update(allowed & {item.get("function", {}).get("name") for item in tools})
        allowed = allowed | offered
        if (self.active_profile.get("project_tools") and not self.active_profile.get("vision")
                and getattr(self, "_project_mode", lambda: False)()):
            # A coding brain on a project job has no use for the app clicker or picture tools (2026-12-15): they were
            # read at the start of every turn and every trim. Left out the same way every time, so the start stays put;
            # the clicker stays for a click task handed over in the middle (gui_task escalated).
            allowed -= {"select_image", "select_project_image"} | (set() if gui_task.get("escalated") else {"gui"})
            # Offered every time, so the warm-up's tools are the job's (2026-12-16: the warm-up's sentence named no
            # project work, so it went without this one, and the job's first request read all 4,473 tokens again).
            allowed.add("request_local_tools")
        if self.active_profile.get("project_tools") and firmware_authoring_only(user_input):
            allowed -= FIRMWARE_HOST_TOOLS | {
                "select_project_image", "checkpoint_task", "set_project_fact", "supersede_project_fact",
            }
            slug = self.project_manager.active_slug
            if slug and not self.project_manager.project_facts(slug):
                allowed.discard("get_project_facts")
            if slug and next(self.project_manager._iter_all_project_files(slug), None) is None:
                allowed -= {"list_project_files", "read_project_file", "search_project", "search_project_assets",
                            "replace_project_text", "replace_project_lines", "show_project_diff"}
        selected = [item for item in tools if item.get("function", {}).get("name") in allowed]
        # Advertise only routes actually supported by the ORIGINAL task.
        # Models previously hallucinated GENERAL_IMAGE_READ with zero images,
        # then chained FAST_VISION -> ENGINEERING to answer "I'm in California".
        filtered = []
        candidate_to_route = {
            "CAD_MEASURE": "ENGINEERING", "HARDWARE_DIAGNOSTICS": "ENGINEERING",
            "TECHNICAL_REFERENCE": "ENGINEERING", "DOCUMENT_SEARCH": "ENGINEERING",
            "INSTRUMENT_TELEMETRY": "ENGINEERING", "DATA_LOGGER": "ENGINEERING",
            "HEAVY_CODE_EDIT": "HEAVY_CODING",
            "GENERAL_IMAGE_READ": "DEEP_TECHNICAL_VISION",
            "TECHNICAL_IMAGE_ANALYSIS": "DEEP_TECHNICAL_VISION",
            "BACK_TO_MAIN": "MAIN",
        }
        project_auto = self._project_brains() == "auto"
        for schema in selected:
            if schema.get("function", {}).get("name") != "request_capability_handoff":
                filtered.append(schema)
                continue
            choices = schema["function"]["parameters"]["properties"]["capability"].get("enum", [])
            valid = [cap for cap in choices
                     if cap not in {"TECHNICAL_REFERENCE", "DOCUMENT_SEARCH"}
                     and authorize_route(
                         user_input, candidate_to_route.get(cap, ""),
                         current_profile=self.active_profile_name,
                         images_selected=bool(self._selected_image_paths),
                         hops=self._routing_hops_in_turn,
                         recent_context=getattr(self, "_recent_routing_context_cache", ""),
                         project_auto=project_auto,
                     )[0]]
            if valid:
                schema["function"]["parameters"]["properties"]["capability"]["enum"] = valid
                filtered.append(schema)
        selected = filtered
        if not self.active_profile.get("tools_supported", True):
            # The model can't take tools at all (Deep Vision): send none rather than fail the turn.
            selected = []
        logger.info("CONTEXT tools profile={} selected={}/{} names={}",
                    self.active_profile_name, len(selected), len(tools),
                    [item["function"]["name"] for item in selected])
        self._last_turn_tools = (time.monotonic(), {item["function"]["name"] for item in selected})
        return selected

    _FILE_WRITE_NAMES = {"write_text", "write_file", "create_file", "save_file"}

    @staticmethod
    def _already_saved(relative, content):
        """A save of what the file already holds (2026-12-16: "already saved … Nothing was written" made Heavy think the
        save tool wasn't writing, and he went on to save his files by other means)."""
        lines = len(str(content).splitlines())
        return f"{relative} already has exactly this content ({lines} line{'' if lines == 1 else 's'}), so the file is up to date."


    _PROJECT_WRITE_TOOLS = {"write_project_file", "replace_project_text", "replace_project_lines", "run_project_check"}

    _PROJECT_FILE_ACTIONS = {"write_text", "append_text", "read_text", "delete", "mkdir", "copy", "move"}


    _WRITE_ARGUMENTS = {"write_project_file": ("content",), "computer_control": ("content",),
                        "replace_project_text": ("old_text", "new_text"), "replace_project_lines": ("new_text",)}

    def _shorten_written(self, assistant_message, written, saved=True):
        """Once a file is written, its whole text in this step of the chat becomes a note: the file has it. Done right
        away, it's the newest step, so the engine reads only a few lines again (2026-12-12: two 20 KB writes took a
        coding task to 14,569 tokens and 174 s a step). A save or edit that failed (saved=False) becomes a note that
        nothing changed (2026-12-15)."""
        calls = list(assistant_message.get("tool_calls") or [])
        for index in written:
            if index >= len(calls):
                continue
            function = dict((calls[index] or {}).get("function") or {})
            arguments = function.get("arguments")
            if not isinstance(arguments, dict):
                continue
            arguments = dict(arguments)
            holder = arguments.get("args") if isinstance(arguments.get("args"), dict) else arguments
            keys = self._WRITE_ARGUMENTS.get(function.get("name"), ())
            shortened = {}
            for key in keys:
                value = holder.get(key)
                if isinstance(value, str) and len(value) > 400:
                    lines = value.count("\n") + 1
                    shortened[key] = self._removed_note(lines, "failed" if not saved else
                                                        "replaced" if key == "old_text" else "saved")
            if shortened:
                holder = {**holder, **shortened}
                arguments = dict(arguments, args=holder) if "args" in arguments and isinstance(arguments["args"], dict) \
                    else holder
            elif function.get("name") == "computer_control" and isinstance(arguments.get("args"), str) \
                    and len(arguments["args"]) > 400:
                # Its args came as one long text instead of fields (2026-12-15: a 52,000-character file that way).
                lines = arguments["args"].count("\n") + 1
                arguments = dict(arguments, args=self._removed_note(lines, "saved" if saved else "failed"))
            else:
                continue
            calls[index] = dict(calls[index], function=dict(function, arguments=arguments))
        assistant_message["tool_calls"] = calls

    def _count_save(self):
        """The save just made went through: one more of its kind toward the identical-save check."""
        key, self._save_pending = self._save_pending, None
        if key is not None:
            saves = self.__dict__.setdefault("_turn_saves", {})
            saves[key] = saves.get(key, 0) + 1

    def _keeps_saved_text(self):
        """Whether this brain's saves and edits keep their text in the turn's steps: a brain that keeps its thinking
        (Heavy). With the text swapped for BMO's note right after he wrote it, he copied that note as his next file's
        content in 4 of 12 saves (2026-12-16), though the note said it isn't content. His engine keeps what it has read,
        so the text costs room but no reading again, and the trim makes room when it's needed. A failed one still becomes
        a note."""
        model = str((getattr(self, "active_profile", None) or {}).get("model") or "")
        return bool(((getattr(config, "ENGINE_MODELS", {}) or {}).get(model) or {}).get("keep_thinking"))


    # BMO's own notes and markers, never a file's content (2026-12-16): the note above, the old bracketed one, and the
    # marks a trim leaves in shortened text.
    _BMO_NOTE = re.compile(
        r"^\s*(?:\(BMO removed these \d+ lines\b[^)]*\)|\[\d+ lines?(?:, (?:saved|replaced) in the file|: this call failed)"
        r"[^\]]*\])\s*$"
        r"|\[\.\.\. shortened to fit; this was used in an earlier step \.\.\.\]"
        r"|\[\.\.\. the rest of this result didn't fit\b")

    NOT_SAVED_NOTE = ("Not saved: that text is BMO's note standing in for lines it removed from your earlier steps, not "
                      "real file content. Nothing was written. Save the file's actual content.")

    def _save_target(self, name, arguments):
        """(tool kind, path, the text it would put in a file) for a save or edit, else None."""
        if not isinstance(arguments, dict):
            return None
        if name == "write_project_file":
            return "write", str(arguments.get("path") or ""), arguments.get("content")
        if name in ("replace_project_text", "replace_project_lines"):
            return "edit", str(arguments.get("path") or ""), arguments.get("new_text")
        if name == "computer_control" and str(arguments.get("action", "")).strip().lower() in {"write_text", "append_text"}:
            nested = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
            return "write", str(nested.get("path") or ""), nested.get("content")
        return None


    _SCREEN_REQUEST = re.compile(r"\b(?:screen|screenshot|desktop|monitor|display|what do you see|look at)\b", re.I)


    # designed 2026-10-19: "detailed scan" / reading text -> full size; "quick/simple scan" and
    # anything else -> a smaller copy (much faster), with an offer of a detailed scan.
    _DETAILED_SCAN = re.compile(
        r"\b(?:detailed|detail|closely|closer|carefully|zoom|read|reading|say|says|text|error|message|code|"
        r"file ?name|word|words|number|numbers|exact|exactly|small print|fine print)\b", re.I)
    _QUICK_SCAN = re.compile(r"\b(?:quick|simple|glance|briefly|rough)\b", re.I)

    def _ensure_selected_images_on_messages(self, messages):
        if not self.active_profile.get("vision") or not self._selected_image_paths:
            return
        for message in reversed(messages):
            if isinstance(message, dict) and message.get("role") == "user":
                message["images"] = list(self._selected_image_paths)
                return

    def _finish_main_sentence(self, messages, text):
        """Finish cut-off Main output; never silently add a fake full stop.

        This is an internal constrained completion of the same answer, not a
        separate user command. It cannot invoke tools or specialist routing.
        """
        current = str(text or "")
        if not current or ends_in_sentence(current):
            return current
        for attempt in range(int(config.MAIN_FINISH_MAX_ATTEMPTS)):
            if self.stop_event.is_set():
                break
            logger.warning("GENERATION unfinished Main sentence; bounded continuation attempt {}", attempt + 1)
            opts = dict(self._ollama_options())
            opts["num_predict"] = int(config.MAIN_FINISH_NUM_PREDICT)
            opts["temperature"] = 0.1
            completion_messages = list(messages) + [
                {"role": "assistant", "content": current},
                {"role": "user", "content": (
                    "Continue ONLY the assistant's unfinished final sentence. "
                    "Start where it stopped; do not repeat previously written words, "
                    "add a new idea, call a tool, or mention these instructions. "
                    "Finish with a full stop, question mark, or exclamation mark."
                )},
            ]
            try:
                response = ollama.chat(
                    model=self.active_model, messages=self._for_brain(completion_messages),
                    stream=False, options=opts, keep_alive=self._keep_alive(), **self._think_switch(),
                )
                extra = strip_emoji(str(self._response_content(response) or "")).strip()  # never any (2026-12-16)
            except Exception:
                logger.exception("GENERATION bounded Main completion failed")
                break
            if not extra or extra.upper().startswith("ROUTE:"):
                break
            # Some LLMs start again with the final unfinished word.
            last = current.split()[-1].strip(" ,") if current.split() else ""
            if last and extra.lower().startswith(last.lower() + " "):
                extra = extra[len(last):].lstrip()
            # no second space where the answer already ended in one (2026-12-23: an emoji taken off its end left one)
            current += ("" if extra.startswith((".", "!", "?", ",", ";", ":")) or current.endswith(" ") else " ") + extra
            if ends_in_sentence(current):
                logger.info("GENERATION completed Main sentence after {} continuation(s)", attempt + 1)
                return current
        # If the model cannot finish, do not speak a dangling tail or invent a
        # continuation. Preserve only completed sentences and disclose failure.
        safe = completed_prefix(current)
        fallback = "Sorry, I couldn't finish that last thought."
        logger.warning("GENERATION dropped unfinished fragment after bounded completion failed")
        return (safe + " " + fallback).strip()




    # --- The project's work log (workbench W1, systems/worklog.py) -------------------------------------------------

    # "What did we do on this project?" and the other ways to ask (workbench W1). Without a project named or open,
    # it's a question for the brain ("what did you do today?" is conversation).
    _WORK_LOG_QUESTION = re.compile(
        r"^(?:so |okay |ok )?(?:what|whats|what s|what all)(?: did| have| has| had)? (?:we|you|i|bmo|bemo|the brains)"
        r"(?: been)? (?:do|done|doing|did|worked on|work on|get done|got done|gotten done|accomplish(?:ed)?)"
        r"(?: (?:on|for|with|in) (?:(?:this|the|my|our) project|(?:the |my |our )?(?P<name>.+?)(?: project)?))?"
        r"(?: (?:so far|lately|recently|last time|today|yesterday))?$"
        r"|^(?:what did we do|where did we (?:leave off|stop|get to)|where were we)(?: (?:on|with|in) "
        r"(?:(?:this|the|my|our) project|(?:the |my |our )?(?P<name2>.+?)(?: project)?))?(?: last time)?$"
        r"|^(?:catch me up|fill me in|bring me up to (?:speed|date))(?: on (?:(?:this|the|my|our) project|"
        r"(?:the |my |our )?(?P<name3>.+?)(?: project)?))?$"
        r"|^(?:read |show |tell me |give me |play )?(?:me )?(?:the |this |my )?(?:project'?s? )?(?:work|project) "
        r"(?:log|blog|lock|history)(?: for (?:(?:this|the|my) project|(?:the |my )?(?P<name4>.+?)(?: project)?))?$")

    # --- Days, tasks and fact questions, answered without a brain (2026-12-12: systems/daily_log.py, tasks_md.py,
    # fact_query.py). Wording OK'd by the owner 2026-12-12.
    @staticmethod
    def _heard(command):
        """The words for matching, with Whisper's usual mishearings of these questions put right (systems/sound_alikes.py:
        "what's do?" for what's due, heard through BMO's own voice 2026-12-12). The brain still gets the words as heard."""
        return Chat._normalize_command_text(put_right(Chat._normalize_command_text(command))).strip(" .?!")

    _DAY_STEM = re.compile(r"^(?:so |okay |ok )?(?:(?:what|whats|what s)(?: did| have| has)? (?:we|i|you|bmo|bemo)(?: been)? "
                           r"(?:do|done|doing|did|work on|worked on|working on|get done|got done|accomplish(?:ed)?|get "
                           r"through)|what (?:got|was|have we got) done|(?:give me )?(?:a )?recap(?: of)?"
                           r"(?= (?:today|yesterday|this week|last week|on [a-z]+day)\b))\b")
    _TASKS_DUE = re.compile(r"^(?:(?:so |okay |ok )?(?:what s|whats|what is|what are|which tasks are|anything|is anything|"
                            r"is there anything|do (?:i|we) have anything|what do (?:i|we) have|what have (?:i|we) got) "
                            r"(?:due|overdue)(?: (?P<when>today|tomorrow|this week|soon))?"
                            r"|any (?:overdue|late) tasks|(?:what|which) tasks are (?:overdue|late|due(?: (?P<when2>today|"
                            r"this week))?)|what s on my (?:task|to do) list|what s on my plate(?: (?P<when3>today|tomorrow|"
                            r"this week))?|what do (?:i|we) (?:have|need) to do (?P<when4>today|tomorrow|"
                            r"this week))$")
    _TASK_ADD = re.compile(r"^(?:add|put|make)(?: a| the)? (?:task|to do)(?: to (?:the |this |my )?(?:project|list|tasks))?"
                           r"(?:,|:)? (?:to )?(?P<text>.+)$")
    _TASK_LIST = re.compile(r"^(?:list|read|show)(?: me)? (?:my |the |this project s |all )?(?:open )?tasks$|^(?:what|which) "
                            r"tasks (?:are|do i have|do we have) (?:left|open|still open)$|^what (?:are|re) (?:my|the|our) "
                            r"(?:open )?tasks$")  # "what are my tasks" (2026-12-22: it went to Main)
    # "test" for task too: "mark the filament test done" (heard 12-12), only when such a task is there.
    _TASK_TICK = re.compile(r"^(?:mark|check off|tick off|cross off|check)(?: the)? (?P<what>.+?) (?:task|test)(?: as)?(?: done| "
                            r"complete| completed| finished)?$|^(?:mark|check off|tick off|cross off) (?:the )?task (?P<what2>.+?)"
                            r"(?: as)?(?: done| complete| completed| finished)?$|^i (?:finished|did|completed|got done) the "
                            r"(?P<what3>.+?) task$")



    _TREND = re.compile(r"^(?:how (?:has|have|did) (?:the |our |my )?(?P<a>.+?) (?:changed|change|gone|been "
                        r"going|trended|trend)(?: over time| lately| so far)?|(?:chart|graph|plot|draw|show (?:me )?the "
                        r"(?:trend|chart|graph|history) (?:for|of))\b (?:the |our |my )?(?P<b>.+?)|what s the trend (?:for|"
                        r"of|on) (?:the |our |my )?(?P<c>.+?)|how (?:is|s|are) (?:the |our |my )?(?P<d>.+?) trending"
                        r"(?: over time| lately)?|(?:show|give|draw|make)(?: me)? a (?:chart|graph|plot) (?:of|for) "
                        r"(?:the |our |my )?(?P<e>.+?))$")
    _FILE_CHANGES = re.compile(r"^what (?:changed|did we change|s changed|was changed) in (?:the )?(?P<file>.+?)"
                               r" (?P<when>today|yesterday|this week)$")
    _FILE_HISTORY = re.compile(r"^(?:show|read|tell me|what s) (?:me )?the (?:history|versions|old versions) of "
                               r"(?:the )?(?P<file>.+?)$")
    _FILE_RESTORE = re.compile(r"^(?:put back|restore|bring back|go back to) (?P<when>yesterday s|last week s|"
                               r"this morning s) (?P<file>.+?)$|^(?:put back|restore) (?:the )?(?P<file2>.+?) from "
                               r"(?P<when2>yesterday|last week)$")



    _MEMO_START = re.compile(r"^(?:(?:can you |please )?(?:take|record|start|make|do)(?: me)? (?:a |an )?(?:new )?(?:voice )?"
                             r"(?:memo|memos|dictation|voice note|note)|(?:voice )?memo mode|new (?:voice )?memo|let me "
                             r"dictate(?: a note)?|start dictating|i want to dictate(?: a note)?)$")
    _MEMO_END = re.compile(r"^(?:(?:(?:hey )?(?:bmo|bemo)[, ]+)?(?:end|stop|finish|finished|done with|that s the end of|save)(?: the| my)?"
                           r" (?:memo|memos|dictation|voice note)|end of (?:the )?memo|memo (?:done|over)|that s all|"
                           r"(?:stop|done|i m done) (?:dictating|recording))$")

    def _take_memo(self, source):
        """What's said until "end memo", a long quiet, or the longest a memo can be: a phrase per pause. The microphone
        keeps listening while a phrase is written down, on a thread of its own (live 2026-12-12: small.en takes about
        3 s a phrase, and "Order a forty amp breaker", said meanwhile, was lost while listening was paused)."""
        import queue
        phrases, pieces, done = queue.Queue(), [], threading.Event()

        def write_down():
            while True:
                audio = phrases.get()
                if audio is None:
                    return
                if done.is_set():
                    continue  # said after "end memo": not the memo's
                try:
                    text = audio[1] if isinstance(audio, tuple) else self._transcribe_local(audio)  # ("heard", words)
                except Exception:
                    logger.exception("MEMO could not write a phrase down")
                    continue
                words, ended = self._memo_words(text)
                if words:
                    pieces.append(words)
                if ended:
                    done.set()

        writer = threading.Thread(target=write_down, name="memo-writer", daemon=True)
        writer.start()
        # Esc, or anything typed, ends it too (live 2026-12-12: nothing could stop a memo but closing the window). Esc
        # on the projects screen arrives as a typed "chat mode", which then closes project mode as usual.
        stopped = lambda: done.is_set() or bool(self._typed_inbox())  # noqa: E731
        started = last = time.monotonic()
        heard_any = False
        try:
            while not self.stop_event.is_set() and not stopped():
                audio = self._capture_phrase(source, stop_waiting=stopped)
                now = time.monotonic()
                if audio is None:
                    if now - started > MEMO_MOST_SECONDS or (not heard_any and now - last > MEMO_START_SECONDS):
                        break
                    if heard_any and now - last > MEMO_QUIET_SECONDS:
                        if self._memo_asks_done(source, phrases, stopped):
                            break
                        last = time.monotonic()  # a no, or more words: another 3 s before he asks again
                    continue
                phrases.put(audio)
                last, heard_any = now, True
                if now - started > MEMO_MOST_SECONDS:
                    break
        finally:
            phrases.put(None)
            writer.join()  # every phrase said before the end is written down
            self._suspend_microphone_capture(source)  # he speaks next
        inbox = self._typed_inbox()
        if inbox and self._is_memo_end(str(inbox[0])):
            inbox.popleft()  # a typed "end memo" has done its job
        return pieces

    _MEMO_YES = frozenset({"yes", "yeah", "yep", "yup", "yes please", "yes i m done", "i m done", "done", "i am done",
                           "that s it", "that s all", "save it", "yes save it", "finished", "all done"})
    _MEMO_NO = frozenset({"no", "nope", "nah", "na", "ma", "no not yet", "not yet", "no i m not", "no keep going",
                          "keep going", "wait", "hold on", "not done", "i m not done"})

    def _memo_asks_done(self, source, phrases, stopped):
        """After a quiet: "Are you done?" (the owner's design, 2026-12-12). Yes, "end memo" or no answer saves it; no
        says sorry and listens on; anything else said is more of the memo. True when it's done."""
        self._suspend_microphone_capture(source)
        self.state = State.RESPONDING
        self.speak("Are you done?")
        deadline = time.monotonic() + MEMO_ANSWER_SECONDS
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if stopped():
                inbox = self._typed_inbox()
                typed = self._normalize_command_text(str(inbox[0])).strip(" .!?") if inbox else ""
                if typed in self._MEMO_NO:
                    inbox.popleft()
                    break
                if typed in self._MEMO_YES:
                    inbox.popleft()
                return True  # Esc, or typed: done
            audio = self._capture_phrase(source, stop_waiting=stopped)
            if audio is None:
                continue
            text = self._transcribe_local(audio)
            woke, rest = self.voice_gate.clipped_wake(str(text or ""))
            answer = self._normalize_command_text(rest if woke else str(text or "")).strip(" .!?")
            answer = re.sub(r"^(?:(?:oh|ah|um|uh|well|okay|ok)\s+)+", "", answer)
            # A short answer that ends in yes or no is one, whatever Whisper made of "Hey BMO" before it ("Take the
            # moe, yes", BMO's voice 12-12). Not "now" or "know": "I don't know" is dictation.
            short = len(answer.split()) <= 4
            if short and re.search(r"\b(?:yes|yeah|yep|yup)$", answer):
                answer = "yes"
            elif short and re.search(r"\b(?:no|nope|nah|not yet)$", answer):
                answer = "no"
            if answer in self._MEMO_YES or self._is_memo_end(answer):
                logger.info("MEMO done: yes")
                return True
            if answer in self._MEMO_NO:
                break
            if answer:
                phrases.put(("heard", str(text)))  # no answer, just more of the memo
                return False
        else:
            logger.info("MEMO done: no answer")
            return True
        logger.info("MEMO not done yet")
        self._suspend_microphone_capture(source)
        self.state = State.RESPONDING
        self.speak("Okay, sorry. Keep saying your memo.")  # the owner's words (12-12)
        return False


    _MEMO_WAKE = re.compile(r"^\W*(?:(?:hey|hay|hi|okay|ok)[\s,]+)?(?:bemo|beemo|bmo|be mo|habemo)\b[\s,.!?]*", re.IGNORECASE)
    # At the end of a phrase: "…line set and memo.", "…comes on Habemo and Memo" (live 2026-12-12, the owner's voice).
    # With BMO's name before it, more sound-alikes count; without, "end (the) memo", "stop (the) memo" and "and memo",
    # not "…and the memo". "And Bemo": Whisper's hint to expect BMO's name turns memo into Bemo (fan noise, 12-12);
    # "end the moe" (BMO's voice). Not "and Moe", which may be someone's name.
    _MEMO_END_TRAILING = re.compile(
        r"[\s,.!?]+(?:(?:(?:hey|hay|ha)[\s,]*)?(?:bmo|bemo|beemo|habemo|be mo)[\s,.!?]+(?:end|and|an|in|stop|finish) "
        r"(?:the |my )?(?:memo|meno|nemo|moe)|(?:end|stop) (?:the |my )?(?:memo|meno|nemo|bemo|moe|mo)"
        r"|and (?:memo|meno|nemo|bemo))\W*$", re.IGNORECASE)


    _PROMPT_SAVE = re.compile(r"^(?:save|keep) (?:that|this|it|my last message) as (?:a |my |the )?(?:prompt|command|"
                              r"saved prompt)(?: called| named)? (?P<name>.+)$")
    _PROMPT_RUN = re.compile(r"^(?:run|do|use|send)(?: my| the)? (?P<name>.+?)(?: prompt| command)?$")





    # --- The projects screen (workbench W5; a sidebar like a chat app, owner's choice 2026-12-08) ---------------------
    # systems/project_screen.py. "Show my projects" or "show this project": every project in a sidebar, the open one's
    # own conversation beside it; "show the plan" swaps in its steps. Click a project, or say "switch to" and its name or
    # number, to open it, and its last few messages come back for the brain.
    _PROJECT_PAGE = re.compile(
        r"^(?:(?:can you |could you |please )?(?:show|bring up|pull up|open up|let me see|display|look at|see|go to)"
        r"(?: me)? (?:(?P<plan>(?:the |this |our |my )?(?:project s )?(?:plan|steps|plan s steps)(?: page)?"
        r"|(?:this|the|current|open|our) project(?: s)? (?:plan|steps))"
        r"|(?P<talk>(?:the |our |this )?(?:project s )?(?:conversation|chat|talk))"
        r"|(?P<this>(?:this|the|current|open|our) project(?: s)?(?: page| screen| details)?"
        r"|(?:this|current|open) projects"  # Whisper's extra s; "the projects" is the list
        r"|(?:the |this )?project (?:page|screen|details))"
        r"|(?:the )?project (?P<name>.+?)(?: page| details)?"
        r"|(?P<name2>.+?) project(?: s)?(?: page| details| plan)?)(?: please| now)?"
        r"|(?:what s|whats|what is) (?:in|on) (?:this|the|my|our|the current) project)$")
    _PAGE_BACK = re.compile(
        r"^(?:(?:go|take me|bring me|let s go|lets go|okay go|ok go) )?back(?: (?:to|up to) (?:the )?"
        r"(?:conversation|chat|talk))?$|^(?:go |take me )?back a (?:page|screen)$|^previous (?:page|screen)$"
        r"|^go (?:bag|black|bake)$")
    _SWITCH_PROJECT = re.compile(
        r"^(?:(?:switch|switch over|change|go|jump|move|flip|swap|take me|bring me|get me)(?: back)? to|open|open up|pick"
        r"|select|choose|let s work on|lets work on|let s do|lets do|on to|onto) (?:the )?(?P<target>.+?)(?: project)?$"
        r"|^(?:(?:go|switch|move|jump) to )?(?:the )?(?P<step>next|previous|last) project$")

    def _cut_room(self):
        """The room the oldest messages are cut against: the chat's own, or the smaller room the brain's token count
        implies when that made the chat full first (a chat of numbers and code is more tokens per character), so a
        tidy-up always takes it down to COMPACT_TO of whichever said it was full."""
        from systems import compaction
        room = self._chat_room()
        by_chars = compaction.fullness(self.chat_history, room, self._chat_max_messages())
        full = self._chat_fullness()
        return max(1, int(room * by_chars / full)) if full > by_chars > 0 else room

    def _chat_max_messages(self) -> int:
        """In project mode the number of messages doesn't decide anything: how much the brain holds does."""
        return int(config.PROJECT_MAX_MESSAGES if self._project_brains() else config.MAX_RECENT_MESSAGES)









    # The owner's call (2026-12-09): at COMPACT_AT BMO gives a heads-up once; at COMPACT_MUST_AT, or when the owner
    # asks, he says so and tidies up with everything else waiting. Said word for word.
    COMPACT_HEADS_UP = ("Heads up: our chat's getting full. I'll tidy it up soon, or say compact the chat to do it "
                        "now.")
    COMPACT_NOTICE = "Our chat is getting full, so I need to tidy it up before we keep going. It takes a minute or two."
    COMPACT_BUSY = "Hang on, I'm still tidying up the chat. I'll say when I'm done."
    COMPACT_BUSY_BRAIN = "Hang on, I'm still tidying up the chat. Pick the brain again when I'm done."
    COMPACT_DONE = "All tidied up. Go ahead."
    COMPACT_FAILED = "I couldn't tidy up the chat this time, so its oldest messages will just drop off. Go ahead."

    def _chat_outgrows_its_room(self):
        """The chat no longer fits what the loaded brain's prompt has for it (its room less its whole answer), so the
        next turn would leave older messages out: a long answer can push it there in one go (2026-12-13)."""
        budget = getattr(self, "_history_budgets", {}).get(self.active_profile_name)
        if not budget:
            return False
        from systems import compaction
        try:
            view = self._handoff_view()
        except Exception:
            noted("chat._chat_outgrows_its_room")
            view = None
        return compaction.size(self._history_for_brain(view)) > 0.95 * budget  # a little for the next request





    # Leaving a big project chat (2026-12-10, the owner's idea): it's tidied up first, while the brain still holds it (the
    # fold reads only the request), so the project opens again with a short read from scratch. Locked like any tidy-up.
    # Said word for word; wording for the owner's OK.
    COMPACT_ON_CLOSE = ("Before I close this project, I'm tidying up its chat so it opens quickly next time. It takes "
                        "a minute or two.")
    COMPACT_ON_CLOSE_DONE = "All tidied up."
    COMPACT_ON_CLOSE_FAILED = "I couldn't tidy it up this time, so I'll do it first when you open it next."
    # The owner's call (2026-12-10): a big project can't be left untidied. Whatever closed it without its tidy-up (a crash,
    # the power, the PC shutting down), it's tidied up when it opens, before anything else.
    COMPACT_ON_OPEN = ("This project wasn't tidied up when it last closed, so I'm doing that first. It takes a minute or "
                       "two.")

    # A switch is a natural break (the owner, 2026-12-15): a brain taking over reads the whole chat when there's no hand-off
    # (from Engineering, a chat it has read before, or a small one), so it's tidied first when it's over the incoming
    # brain's own tidy-up point. In the middle of a job (Heavy asking Vision to look at a screenshot) only when it
    # wouldn't fit the incoming brain's working space at all, so a quick side task doesn't stop the work.
    COMPACT_ON_SWITCH = "Before I switch, I'm tidying up the chat so {brain} can read all of it. It takes a minute or two."

    def _switch_limits(self, target):
        """(tidy-up point, working space) of `target`, in tokens: its room less its answer buffer is what it can read."""
        profile = config.MODEL_PROFILES.get(target, {})
        room = int(profile.get("num_ctx") or (getattr(config, "ENGINE_MODELS", {}).get(profile.get("model")) or {}).get("ctx")
                   or config.OLLAMA_NUM_CTX)
        working = room - int(profile.get("reply_reserve") or profile.get("num_predict") or 0)
        return int(config.compact_tokens_for(target)), max(1, working)

    def _record_closed(self):
        """This project's chat was checked as it closed (small enough, or tidied up): no tidy-up when it opens."""
        if self.project_manager.active_slug and self.chat_history_ids:
            data = self._handoff_data()
            data.pop("close_tidy_pending", None)
            data["closed_through"] = int(self.chat_history_ids[-1])
            self._save_handoff_data()






    # Engineering thinks before everything it writes (it ignores being asked not to: 2026-12-10), which made its own
    # tidy-up kept 21 of 28 details against Main's 24-26. So Main tidies up for it, reading only what Engineering added
    # since Main last read the chat, and Engineering comes back after (the owner's call); for a brain working from a
    # hand-off too. Said word for word.
    TIDY_WITH_MAIN = "Main does the tidying up, so I'm switching to Main first."
    TIDY_BACK = "Back to the {brain} brain."





    # Chat mode as full as a project chat gets (2026-12-10, the owner's call): BMO suggests moving it into a project, or
    # compacts it where it is, kept only until he sleeps or shuts down. Said word for word.
    CHAT_FULL_QUESTION = ("This chat's getting long. If you want me to keep giving detailed answers, I think we should "
                          "move it into a project. Do you want to move it to a project, or should I compact it and stay "
                          "here?")
    CHAT_NAME_QUESTION = "What should I call the project?"
    CHAT_MOVED = "Done. Our chat is in the project {name}, and we're in project mode now."
    CHAT_COMPACTED = ("Okay, I compacted our chat so we can keep going. Just so you know, I won't keep it long term: "
                      "chat mode forgets it when I go to sleep or shut down.")
    CHAT_COMPACTED_UNANSWERED = ("I didn't catch an answer, so I compacted our chat to keep going. I won't keep it long "
                                 "term: chat mode forgets it when I go to sleep or shut down.")
    CHAT_NOT_MOVED = "I couldn't make that project, so I compacted our chat here instead."
    CHAT_NO_NAME = ("I didn't catch a name, so I compacted our chat here instead. I won't keep it long term: chat mode "
                    "forgets it when I go to sleep or shut down.")
    # Whisper's versions too ("protect", "pro jekt"; "contact", "impact", "come pact").
    _MOVE_ANSWER = re.compile(r"\b(?:move|moving|project|projects|protect|pro jekt|workbench|work bench|save it|"
                              r"keep it|make (?:it )?a project|the first(?: one)?|first one|option one|yes|yeah|yep|sure)\b")
    _COMPACT_ANSWER = re.compile(r"\b(?:compact|compacted|compress|contact it|impact it|come pact|tidy|clean (?:it )?up|"
                                 r"shrink|stay|here|chat mode|keep chatting|the second(?: one)?|second one|option two|no|"
                                 r"nah|nope)\b")

    def _hear_answer(self, source, seconds=20.0):
        """What the owner said or typed next, within `seconds` (no "Hey BMO" needed: he just asked). "" if nothing."""
        deadline = time.monotonic() + float(seconds)
        self._awaiting_answer_until = deadline  # the ear on BMO's face while he waits
        try:
            while not self.stop_event.is_set() and time.monotonic() < deadline:
                heard = self.listen(source, take_typed=True) if source is not None else self._take_typed()
                if isinstance(heard, (Clicked, BrainPicked, DropHint, ProjectAction)):
                    continue
                if heard:
                    spoken = self.voice_gate.parse(heard)[1] if isinstance(heard, Typed) else \
                        self.voice_gate.clipped_wake(heard)[1]
                    text = self._normalize_command_text(spoken or "").strip(" .!?")
                    if text:
                        return text
                if source is None:
                    time.sleep(0.2)
            return ""
        finally:
            self._awaiting_answer_until = 0.0










    _COMPACT_ASK = re.compile(
        r"^(?:please )?(?:compact|tidy up|tidy|clean up|clean|condense|compress|shrink)(?: up)? (?:the |this |that |our |my )?"
        r"(?:chat|conversation|project chat|chat history|memory|context)(?: now| please)?$|^/compact$")



    # "Move this chat into a project" (2026-12-10, the owner's idea): any time in chat mode, with or without a name.
    # Whisper's "protect" and "pro ject" count.
    _PROJECT_WORD = r"(?:project|protect|pro ?jekt|pro ject|projects)"
    _MOVE_CHAT = re.compile(
        r"^(?:(?:move|put|save|turn|make|keep|store|copy)\s+(?:(?:this|our|that|it)(?:\s+(?:chat|conversation|talk|"
        r"discussion))?|the\s+(?:chat|conversation|talk|discussion))\s*(?:in|into|to|as|for)?\s*(?:a|an|the|my)?\s*"
        r"(?:new\s+)?"
        + _PROJECT_WORD +
        r"|(?:make|start|create|open)\s+(?:a|an)?\s*(?:new\s+)?" + _PROJECT_WORD +
        r"\s+(?:out of|from|with|for)\s+(?:this|the|our|that)\s*(?:chat|conversation|talk)?)"
        r"(?:\s+(?:called|named|name it|call it|titled)\s+(?P<name>.+))?$")

    def _handle_move_chat_command(self, command):
        from systems.media_phrases import clean
        said = clean(command).strip(" .?!")
        found = self._MOVE_CHAT.match(said)
        if not found:
            return False
        if self._project_mode() or self.project_manager.active_slug:
            return self._say_local(command, "This chat is already in a project.")
        if not [m for m in self.chat_history if m.get("role") == "user"]:
            return self._say_local(command, "There's nothing in this chat to move yet. Say project mode to start one.")
        name = self._project_name_from(found.group("name") or "")
        if not name:
            self.state = State.RESPONDING
            self.speak(self.CHAT_NAME_QUESTION)
            self.state = State.DONE
            name = self._project_name_from(self._hear_answer(self._active_microphone))
        if not name:
            return self._say_local(command, "I didn't catch a name, so this chat stays here for now.")
        full = self._chat_fullness() >= self._compact_warning()
        if not self._move_chat_to_project(name, fold_first=full):
            return self._say_local(command, "I couldn't make that project.")
        return True

    def _pick_files(self, start, title):
        """Open file's chooser: BMO's own (tools/pick_files.py, with the desktop's GTK), which starts with nothing
        picked; Zenity's where that GTK is missing. Live 2026-12-12 Zenity's opened with a folder picked, so
        Ctrl-clicking two files kept the folder in, and OK silently did nothing."""
        helper = Path(__file__).resolve().parents[1] / "tools" / "pick_files.py"
        if getattr(self, "_desktop_gtk", None) is None:
            try:
                self._desktop_gtk = helper.is_file() and subprocess.run(
                    [SYSTEM_PYTHON, "-I", "-c", "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15).returncode == 0
            except (OSError, subprocess.SubprocessError):
                self._desktop_gtk = False
        if self._desktop_gtk:
            return self._run_dialog([SYSTEM_PYTHON, "-I", str(helper), str(start), title])
        return self._project_dialog("--file-selection", "--multiple", "--separator=\x1f", f"--title={title}",
                                    f"--filename={start}/")

    def _run_dialog(self, command):
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as dialog:
            while not self.stop_event.is_set():
                try:
                    output, _ = dialog.communicate(timeout=0.25)
                except subprocess.TimeoutExpired:
                    continue
                if dialog.returncode == 0 or (dialog.returncode == 1 and output):
                    return os.fsdecode(output).removesuffix("\n")
                if dialog.returncode == 1:
                    return None
                raise OSError("The desktop dialog could not open.")
            dialog.terminate()
        return None

    def _reference_choice(self, title, rows):
        if not rows:
            self._project_dialog("--info", "--text=There are no matching records.")
            return None
        values = [str(value) for row in rows for value in row]
        return self._project_dialog("--list", f"--title={title}", "--width=570", "--height=390", "--hide-column=1",
                                    "--print-column=1", "--column=ID", "--column=Name", "--", *values)









    _SHOW_NOTES = re.compile(r"^(?:show|open|read|see|let me see|pull up)(?: me)? (?:the |this |our |my )?(?:project s |"
                             r"projects |chat )?(?:running )?(?:notes|summary|compact notes|chat summary)$")



    # --- The project's plan (workbench W2, systems/plan.py) ----------------------------------------------------------
    _PLAN_ASK = re.compile(
        r"^(?P<next>(?:so |okay |ok )?(?:what s|whats|what is) (?:next|the next step|our next step|left to do next)"
        r"|what (?:do|should|shall) (?:we|i) do next|next step|whats? the next step on the plan)$"
        r"|^(?P<status>where are we (?:on|with) (?:the|our) plan|how s the plan|hows the plan|how is the plan going|plan status"
        r"|how far (?:along )?are we|what s left|whats left|what is left|what s left to do|whats left to do)$"
        r"|^(?P<read>(?:read|show|tell)(?: me)? (?:the|my|our) plan|what s the plan|whats the plan|what is the plan"
        r"|(?:go over|run through|walk me through) the plan|(?:the )?plan)$")
    @staticmethod
    def _step_n(group):
        """A step's number as said: a digit, a number word, or Whisper's "to", "too", "for" and "won" ("start stop
        watch" is no step)."""
        words = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
                 "seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|first|second|third|fourth|fifth|sixth|seventh|"
                 "eighth|ninth|tenth|to|too|for|won")
        return rf"step (?P<{group}>\d+(?:st|nd|rd|th)?|(?:(?:twenty|thirty|forty|fifty) )?(?:{words}))"


    _PLAN_CHANGE = re.compile("|".join((
        r"^(?:(?:mark|check off|tick off|cross off|check) " + _step_n.__func__("n1")
        + r"(?: as)?(?: (?:done|complete|completed|finished))?)$",
        r"^" + _step_n.__func__("n2") + r" is (?:done|finished|complete|completed)$",
        r"^(?:i m|im|we re|were|i am|we are) (?:done|finished) with " + _step_n.__func__("n3") + r"$",
        r"^(?:finished|completed|done with) " + _step_n.__func__("n4") + r"$",
        r"^(?P<skip>skip " + _step_n.__func__("n5") + r"|mark " + _step_n.__func__("n6") + r"(?: as)? skipped|we don t need "
        + _step_n.__func__("n7") + r")$",
        r"^(?P<reopen>(?:undo|reopen|uncheck) " + _step_n.__func__("n8") + r"|" + _step_n.__func__("n9")
        + r" (?:isn t|is not|isnt) done|mark " + _step_n.__func__("n10") + r"(?: as)? not done)$",
    )))
    # "An engineering step", and Deep Vision, Heavy Coding and Fast Coding steps too (2026-12-13: "add an engineering
    # step" wasn't heard as one, and "a step for deep vision" became a Main step called "for deep vision ...").
    _PLAN_BRAINS = r"heavy coding|fast coding|deep vision|coding|engineering|main|vision"
    _PLAN_ADD = re.compile(
        r"^add (?:a |an |another |one more )?(?:(?P<brain>" + _PLAN_BRAINS + r") )?step(?: for (?P<brain2>"
        + _PLAN_BRAINS + r"))?(?: to the plan)?(?: (?:that says|saying|called))?,? (?P<text>.+)$"
        r"|^add (?P<text2>.+?) to the plan$")





    # What BMO asks a brain when drafting a plan. Shown to the owner word for word before it ships (2026-12-06).
    PLAN_DRAFT_SYSTEM = (
        "You plan projects for BMO's brains. Reply with numbered steps only, one per line, written as: "
        "<short step> | <brain>. Brains: Main (questions, writing, deciding, checking), Coding (programs and scripts), "
        "Engineering (measurements, calculations, 3D parts), Deep Vision (reading drawings and photos). Give 3 to 8 "
        "steps, each small enough to finish in one go, in the order to do them. No other text.")

    _MAKE_PLAN = re.compile(
        r"^(?:(?:make|write|draft|come up with|create|put together|build) (?:a |the |me a |us a |our )?plan (?:for|to|on) "
        r"(?:how to )?(?P<goal>.+)"
        r"|(?:plan out|let s plan|lets plan|help me plan|help us plan) (?P<goal2>.+))$")


    # --- Working through the plan (workbench W3) ----------------------------------------------------------------------
    # "Work on the next step", "do step 3", "let's keep going with the plan". Whisper's "stop" for "step", and "walk
    # on" for "work on", count.
    _WORK_ON_STEP = re.compile(
        r"^(?:(?:okay|ok|so|now|alright|all right|right) )?(?:let s |lets |let us |can you |could you |please |go ahead and )?"
        r"(?:(?:work on|walk on|working on|do|start|start on|get started on|begin|tackle|move on to|go on to|on to|onto)"
        r" (?:the )?(?:(?P<next>next) (?:step|stop)|" + _step_n.__func__("n").replace("step ", "(?:step|stop) ", 1) + r")"
        r"|(?:work on|do|tackle) the (?P<next2>next) one)"  # "start the next one" is the next episode, not a step
        r"(?: (?:of|on|in|from) (?:the|our|this|my) plan)?(?: (?:now|please|next))?$"
        r"|^(?:(?:okay|ok|so|alright|all right) )?(?:let s |lets )?(?:continue|carry on|keep going|keep working|go on|"
        r"get back to work) (?:with|on) (?:the|our|this|my) plan$")

    def _check_kind_for(self, files):
        """The project check for the files a step wrote (workbench W4): its tests when there are tests and a way to
        run them, else compiling Python, which runs nothing; None when no check fits."""
        import importlib.util
        import shutil
        workspace = self.project_manager.active_workspace
        names = [str(f).lower() for f in files]
        if workspace is None:
            return None
        if any(n.endswith((".js", ".jsx", ".ts", ".tsx")) for n in names) and (workspace / "package.json").exists():
            return "npm-test" if shutil.which("npm") else None
        if any(n.endswith(".rs") for n in names) and (workspace / "Cargo.toml").exists():
            return "cargo-test" if shutil.which("cargo") else None
        if any(n.endswith(".go") for n in names) and (workspace / "go.mod").exists():
            return "go-test" if shutil.which("go") else None
        if any(n.endswith(".java") for n in names):
            return "java-test" if shutil.which("javac") else None
        if not any(n.endswith(".py") for n in names):
            return None
        if importlib.util.find_spec("pytest") is not None:
            for folder, dirs, found in os.walk(workspace):
                dirs[:] = [d for d in dirs if d not in {".git", ".venv", "venv", "node_modules", "__pycache__"}]
                if any(f.startswith("test_") and f.endswith(".py") or f.endswith("_test.py") for f in found):
                    return "pytest"
        return "python-compile"





def _naming_who_answers(name, method):
    @functools.wraps(method)
    def answering(self, *args, **kwargs):
        answered = method(self, *args, **kwargs)
        if answered and self.__dict__.get("_answered_by") is None:
            self.__dict__["_answered_by"] = name  # the first to answer is the one that did: an inner one finishes first
        return answered
    return answering


# Which of his commands answered goes in the log, "LOCAL answered by ..." (2026-12-22: a live check could only guess it
# from the reply's word count): each _handle_* method notes its own name when it answers; a name, never what he said
# (replies stay out of the log, 2026-10-20). The ones that hand a request round are left as they are.
for _class in Chat.__mro__[:-1]:
    for _name, _value in list(vars(_class).items()):
        if _name.startswith("_handle_") and inspect.isfunction(_value) and _name not in (
                "_handle_local_command", "_handle_local_command_once", "_handle_one_request"):
            setattr(_class, _name, _naming_who_answers(_name, _value))
