import os

from voice_commands import CANONICAL_SLEEP_PHRASE, CANONICAL_WAKE_PHRASE, model_command_catalog
import tempfile
from pathlib import Path

from hardware import apply_thread_environment, detect_hardware

# -----------------------------------------------------------------------------
# Hardware auto-tuning
# -----------------------------------------------------------------------------
# CPU tuning is topology-based and empirically refined: Bemo detects the
# physical/logical core count on whatever CPU is installed, then uses the saved
# hardware efficiency benchmark when one matches this CPU. No CPU-model profile
# list is required. Advanced benchmarking/recovery can still use the explicit
# thread overrides below.
AUTO_TUNE_CPU = True
AUTO_TUNE_CONTEXT = True

HARDWARE = detect_hardware()

LEGACY_CPU_THREADS = 4
LEGACY_CONTEXT = 2048

# Any override left as None uses the detected hardware value.
OLLAMA_THREAD_OVERRIDE = None
STT_THREAD_OVERRIDE = None
TORCH_THREAD_OVERRIDE = None
TORCH_INTEROP_THREAD_OVERRIDE = None
OLLAMA_CONTEXT_OVERRIDE = None


def _auto_or(value, detected):
    return detected if value is None else value


# Apply the math-library cap before NumPy/Torch are imported by systems.chat.
_ENV_TORCH_THREADS = _auto_or(
    TORCH_THREAD_OVERRIDE,
    HARDWARE.torch_threads if AUTO_TUNE_CPU else LEGACY_CPU_THREADS,
)
apply_thread_environment(HARDWARE, _ENV_TORCH_THREADS)



# -----------------------------------------------------------------------------
# Durable storage / project workspaces
# -----------------------------------------------------------------------------
# Bemo's long-term data lives outside the source tree by default, so replacing
# or upgrading the app cannot erase conversations or projects. Set BEMO_DATA_DIR
# to move the whole store to another disk.
APP_ROOT = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("BEMO_DATA_DIR", str(Path.home() / ".bemo"))).expanduser()
# The Lite edition (roadmap #5, 2026-12-23, systems/edition.py): one small brain and no project mode, for a 16 GB PC.
# `install.sh --lite` makes it; everything below that differs in Lite says so.
from systems import edition as _edition  # noqa: E402

EDITION = _edition.edition(DATA_ROOT)
LITE = EDITION == _edition.LITE
# Which engine runs the brains (2026-12-10, the owner's call after ~/BMO-dev-notes/ENGINE_BENCHMARK_2026-12-10.md):
# "ik" is ik_llama.cpp, run by BMO's own engine layer (systems/engine.py); "ollama" is Ollama, as before. ik needs the
# engine built in ENGINE_ROOT; without it, BMO uses Ollama. On Windows (BMO Lite there, 2026-12-23) it's upstream
# llama.cpp's own Windows build, which the installer unpacks beside BMO's folder: ik_llama.cpp has no Windows build,
# and there's no Ollama there (Lite's brain file is listed in ENGINE_MODELS).
ON_WINDOWS = os.name == "nt"
if ON_WINDOWS:  # BMO runs without a console there: the programs he starts don't open one either; and the tools his
    # installer unpacked beside him (systems/windows_install.py: ffmpeg, mpv, Dolphin, git) come first on his PATH
    from systems import no_console as _no_console, windows_install as _windows_install
    _no_console.install()
    os.environ["PATH"] = _windows_install.tool_path(os.environ.get("PATH", ""))
    if _windows_install.hugging_face_home() is not None:   # Whisper's model in his folder (2026-12-24)
        os.environ.setdefault("HF_HOME", str(_windows_install.hugging_face_home()))
    # Hugging Face's warnings a person can't act on: running Python as an administrator, and "unauthenticated requests"
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")
ENGINE_ROOT = Path(os.environ.get("BEMO_ENGINE_ROOT", str(APP_ROOT.parent / "engines" if ON_WINDOWS else
                                                          Path.home() / "BMO-engines"))).expanduser()
ENGINE_SERVERS = {"ik": ENGINE_ROOT / "ik_llama.cpp" / "build" / "bin" / "llama-server",
                  "llama.cpp": ENGINE_ROOT / "llama.cpp" / "llama-server.exe" if ON_WINDOWS else
                  ENGINE_ROOT / "llama.cpp" / "build" / "bin" / "llama-server"}
ENGINE = os.environ.get("BEMO_ENGINE", "llama.cpp" if ON_WINDOWS else "ik").strip().lower()
if os.environ.get("BEMO_ENGINE_SERVER") and ENGINE in ENGINE_SERVERS:  # another build of the same server, for one run
    ENGINE_SERVERS[ENGINE] = Path(os.environ["BEMO_ENGINE_SERVER"]).expanduser()
ENGINE_READY = ENGINE in ENGINE_SERVERS and ENGINE_SERVERS[ENGINE].exists()
MEMORY_DB_PATH = DATA_ROOT / "memory" / "conversation.sqlite3"
MEMORY_BACKUP_DIR = DATA_ROOT / "memory" / "backups"
# "Remember that ..." outside projects (systems/personal_memory.py): the owner's own words, private, in backups.
PERSONAL_NOTES_PATH = DATA_ROOT / "memory" / "notes.json"
BMO_CREATOR = "Tech Wizard"  # who made him: every brain is told, and he says it himself when asked
PROJECTS_ROOT = DATA_ROOT / "projects"
TASKS_ROOT = DATA_ROOT / "tasks"
APP_VERSION = "supervisor-v1.46.2-windows-round2"

# Raw messages stay indefinitely on disk. New sessions start with an empty
# live prompt. Historical summary and archive hits are retrieved on recall.
MAX_RECENT_MESSAGES = 32
HISTORY_CONTEXT_CHAR_BUDGET = 4800
# Room kept for the answer in every prompt: without it a full prompt squeezed the reply (2026-10-31).
ANSWER_RESERVE_TOKENS = 1024
HISTORY_COMPACTION_BATCH = 8
# A trim makes the brain read the whole chat again, so it's done after an answer when the next exchange would overflow
# (HISTORY_TRIM_AHEAD of the room, or 2 messages short), down to HISTORY_TRIM_TO, and read while idle (2026-12-09).
HISTORY_TRIM_AHEAD, HISTORY_TRIM_TO = 0.85, 0.60
RECENT_MESSAGE_CHAR_LIMIT = 4000
# Opening a project brings back its own last few messages for the brain, like returning to a chat (2026-12-08).
# Kept small: on this processor every 1,000 characters adds about 0.7 s before the first answer after a switch.
PROJECT_TALK_RESTORE_MESSAGES = 8
PROJECT_TALK_RESTORE_CHARS = 2400
# Auto-compact for project chats (2026-12-09, systems/compaction.py). In project mode a chat has more room than the
# face's chat. At COMPACT_AT of it BMO gives a heads-up once; at COMPACT_MUST_AT (or a request near the brain's limit)
# he says so and tidies up before he listens again, down to COMPACT_TO, keeping the newest messages as they are. While
# he does, typing, brain switching and talking to him wait, and he says so (the owner's call). At most
# COMPACT_MUST_MAX_SECONDS, and if that didn't help, not again for COMPACT_MUST_RETRY_SECONDS. "Compact the chat" does
# the same at any time.
# COMPACT_TO 0.20 since 2026-12-10 (the owner's call): a tidy-up at the limit keeps a quarter of the chat word for word,
# not half, now the notes keep the conclusions; about twice the room before the next one. A project closing keeps
# only its last exchange (CLOSE_KEEP_MESSAGES), so it opens again with little to read.
COMPACT_AT, COMPACT_TO = 0.70, 0.20
COMPACT_KEEP_MESSAGES = 6
CLOSE_KEEP_MESSAGES = 2
COMPACT_MUST_AT = 0.80
TIDY_IDLE_SECONDS = 120  # a tidy-up waits until he's been idle this long, any brain (owner 2026-12-14)
KEEP_GOING_TURNS = 8  # a coding job left unfinished carries on by itself this many turns in a row (2026-12-15; 8 since 12-16)
COMPACT_MUST_MAX_SECONDS = 300.0  # a close's tidy-up reads the new chat too, on a PC up to 25% slower (2026-12-10)
COMPACT_MUST_RETRY_SECONDS = 600.0
# How full is decided by how much slower the brain writes, measured for each brain on ik_llama.cpp (2026-12-10: writing
# speed every 1,000-3,000 tokens, three runs each, BMO's standby listening as usual). The owner's calls that day: first
# a third slower than a fresh chat; then each brain gets the room that costs next to nothing where its curve flattens,
# as long as it still writes about 10 tokens a second here (7 or so on a PC a quarter slower). Main 18.2 fresh, 11.8 at
# 8,400 and 10.9 at 12,200 (a flat stretch); Coding past its sharp drop (13.7 at 5,800, 10.9 at 6,900) flat to 10.3 at
# 8,500; Engineering 11.0 at 5,800, 10.6 at 8,500, 9.5 at 11,400; Emergency 9.9 at 8,500 and 8.2 at 11,300; Vision 11.1
# at 11,400, so its room decides (16,384 less a 4,096-token answer). That point is COMPACT_MUST_AT full, counted against
# the brain that's loaded. COMPACT_SLOWDOWN_MAX is for Ollama's one limit (compact_token_limit).
COMPACT_SLOWDOWN_MAX = 0.33
COMPACT_TOKENS_BY_BRAIN = {"normal": 12000, "coding": 8500, "engineering": 9500, "emergency": 8500, "deep-vision": 11500}
if LITE:  # Lite's one brain has 8,192 of room (LITE_CONTEXT): less a 1,024-token answer, with some to spare
    COMPACT_TOKENS_BY_BRAIN["normal"] = 6000
# A fresh project chat, measured with BMO's own prompts: his instructions and the brief (the face's is 503).
COMPACT_FRESH_TOKENS = 695
# On Ollama (BEMO_ENGINE=ollama), one limit from Main's curve there: seconds per token = a + b x tokens held.
OLLAMA_SPEED_CURVE = (0.05509, 1.885e-05)


def compact_token_limit(slowdown=None) -> int:
    """On Ollama: tokens Main may hold before it writes `slowdown` slower than in a fresh project chat."""
    a, b = OLLAMA_SPEED_CURVE
    fresh = a + b * COMPACT_FRESH_TOKENS
    return int((fresh / (1 - (COMPACT_SLOWDOWN_MAX if slowdown is None else slowdown)) - a) / b)


# BEMO_COMPACT_TOKENS sets a lower limit, the same for every brain, for a live test of the tidy-ups (2026-12-10).
_TEST_TOKENS = int(os.environ.get("BEMO_COMPACT_TOKENS") or 0)
COMPACT_TOKENS = _TEST_TOKENS or (COMPACT_TOKENS_BY_BRAIN["normal"] if ENGINE_READY else compact_token_limit())
# About a minute of reading from scratch, for every brain (measured that day: 3,750 to 4,170 tokens; 2,400 took 31 s,
# 4,900 72 s, 7,600 136 s). A project chat bigger than this is tidied up before it closes, so it opens quickly.
COLD_READ_MINUTE_TOKENS = 4000
CLOSE_COMPACT_TOKENS = min(COLD_READ_MINUTE_TOKENS, _TEST_TOKENS or COLD_READ_MINUTE_TOKENS)


def compact_tokens_for(profile: str) -> int:
    """The tokens `profile` may hold before its answers are a third slower (on Ollama, or in a live test, one limit)."""
    if _TEST_TOKENS or not ENGINE_READY:
        return COMPACT_TOKENS
    return int(COMPACT_TOKENS_BY_BRAIN.get(profile, COMPACT_TOKENS))


# Hand-offs between brains in a project (2026-12-10, systems/handoff.py): when a brain that hasn't read the chat takes
# over a chat this big, the leaving brain writes it a hand-off and the new one reads the notes, the hand-off and the last
# HANDOFF_KEEP_MESSAGES. Measured that day with Main handing over to Coding: the hand-off took 59-67 s to write and
# carried all 11 settled facts the job needed (twice); Coding read it in 22 s and answered in 71-80 s in all, against
# 104 s to read the whole chat (6,500 tokens) and 231 s in all, and it writes faster afterwards holding less. Counting the
# first answer, a hand-off wins from about 5,000 tokens.
HANDOFF_MIN_TOKENS = 5000
HANDOFF_KEEP_MESSAGES = 4
HANDOFF_NUM_PREDICT = 800  # up to about 350 words
# The same limits in characters, for a chat the brain hasn't counted yet; once it has, its count decides. Cautious:
# BMO's chats run 3.3 (numbers, code) to 4.4 (plain talk) characters a token. In project mode the number of messages
# doesn't decide anything, and one message keeps up to PROJECT_MESSAGE_CHAR_LIMIT.
CHARS_PER_TOKEN_ROOM = 3.4
PROJECT_CHAT_CHAR_BUDGET = int((COMPACT_TOKENS - COMPACT_FRESH_TOKENS) * CHARS_PER_TOKEN_ROOM / COMPACT_MUST_AT)
PROJECT_MAX_MESSAGES = 400
PROJECT_MESSAGE_CHAR_LIMIT = 16000
# Chat mode and project mode (2026-12-10, the owner's call). Project mode (the workbench screen) keeps everything, with
# running notes and auto-compact. Chat mode (the face) is for one-off questions: nothing said there goes in the
# long-term history (CHAT_MODE_KEEPS); it lasts until BMO sleeps or shuts down. On ik_llama.cpp it has the same room as
# a project chat, and when it's as full BMO offers to move it into a project, or to compact it there.
CHAT_MODE_KEEPS = False
# The oldest part of the chat given with the notes when the chat no longer holds it (after a restart). 12,000 since
# 2026-12-10: on ik_llama.cpp reading is quick and writing the notes is what takes time, once per slice, so fewer,
# bigger slices are faster and lose less in each rewrite. With 6,000 characters of notes that's about 5,600 tokens.
COMPACT_SLICE_CHARS = 12000
# The most of the running notes given to the brain: their start and their end. Dense notes on a scale (the owner's call,
# 2026-12-10): about 300 words young, at most about 600 (about 1,000 tokens), so 5,000 characters leaves room; longer
# notes than this go a slower way (a slice at a time).
COMPACT_NOTES_CHARS = 5000
# The brain rewrites all the notes each time; a fold cut short is thrown away, so this leaves room for them to grow.
# Measured 2026-12-09 with Main: 750 tokens of notes took 62 s to write, in the background.
COMPACT_NUM_PREDICT = 2048
COMPACT_PROMPT_TOKENS = 0.80  # a request using this much of the brain's context compacts too
SUMMARY_ARCHIVE_BATCH_MESSAGES = 12
# Durable summaries are no longer forced into tiny word-count boxes. They are
# stored in full on disk; prompt construction decides how much to retrieve.
SUMMARY_NUM_PREDICT = 2048
CONVERSATION_MEMORY_CONTEXT_CHAR_BUDGET = 5000
MEMORY_RETRIEVAL_COUNT = 4
MEMORY_RETRIEVAL_CHAR_BUDGET = 2800
# Older memories use a proportional, decaying heat score. Merely appearing in a
# search result does not reinforce a memory; only snippets actually injected into
# a task/answer receive reinforcement. One use stays cold, repeated useful use
# moves a memory through warm toward hot, and inactivity gradually cools it.
MEMORY_HEAT_HALF_LIFE_DAYS = 30.0
MEMORY_HEAT_REINFORCEMENT = 1.0
MEMORY_HEAT_WARM_THRESHOLD = 2.5
MEMORY_HEAT_HOT_THRESHOLD = 6.0
MEMORY_HEAT_MAX = 10.0
# Heat is deliberately only a bounded reranking bonus so semantic relevance can
# still beat a frequently used but weakly related memory.
MEMORY_HEAT_RANK_MAX_BOOST = 2.0
MEMORY_RETRIEVAL_CANDIDATE_MULTIPLIER = 8
PROMPT_CHAR_PER_TOKEN_BUDGET = 2.6
# When a turn's tool steps outgrow the room, the older ones are cut to this share of it in one go, so the engine re-reads
# the prompt once every several rounds instead of every round (2026-12-15). Half (2026-12-15, later): a trim reads all
# that's left again, so at 70% of Heavy's measured room each one re-read about 40,000 tokens (12-15 minutes) for 17,000
# new; at half, about 28,000 for 28,000, roughly half the reading over a big job. "Where the job stands" goes in at
# each trim, so what was cut isn't lost.
TOOL_ROUNDS_CUT_TO = 0.5
PROJECT_TOOL_SCHEMA_CHAR_RESERVE = 3500
MEMORY_BACKUP_INTERVAL_HOURS = 24
MEMORY_BACKUP_RETAIN = 7

# Active project context is also bounded: project memory + the most relevant
# source chunks, retrieved locally with SQLite FTS. No embedding model is needed.
PROJECT_CONTEXT_ENABLED = True
PROJECT_CONTEXT_CHAR_BUDGET = 6000
PROJECT_RETRIEVAL_CHUNKS = 5
PROJECT_REINDEX_INTERVAL_SECONDS = 30
PROJECT_FILE_MAX_BYTES = 1_000_000
PROJECT_INDEX_EXTENSIONS = (
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".html", ".css", ".scss",
    ".json", ".jsonc", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".md",
    ".txt", ".rst", ".c", ".h", ".cpp", ".ino", ".hpp", ".cc", ".cxx", ".java",
    ".kt", ".kts", ".rs", ".go", ".sh", ".bash", ".zsh", ".ps1", ".bat",
    ".sql", ".xml", ".csv", ".env",
)
PROJECT_EXCLUDE_DIRS = (
    ".git", ".venv", "venv", "node_modules", "dist", "build", "target",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".idea", ".vscode",
)
PROJECT_SUMMARY_BATCH_MESSAGES = 12
PROJECT_MEMORY_HISTORY_RETAIN = 100
PROJECT_IMPORT_REQUEST_TIMEOUT_SECONDS = 24 * 60 * 60  # verified removable-drive copies may be large
PROJECT_FILE_EXPORT_REQUEST_TIMEOUT_SECONDS = 24 * 60 * 60  # large verified file/folder exports may take time

# Automatic task/project association. Explicit project commands always win.
# Otherwise Bemo first uses deterministic name/keyword matching and may ask the
# Main Brain for a tiny classifier response when the match is ambiguous.
# A project opens only when the owner opens it (2026-11-01): a question that merely shares words with a saved project
# used to open it silently, and it then stayed open.
AUTO_PROJECT_CLASSIFICATION = False
AUTO_PROJECT_CLASSIFICATION_USE_LLM = False  # no extra inference for ordinary conversation
PROJECT_CLASSIFIER_NUM_PREDICT = 32
PROJECT_CLASSIFIER_MEMORY_CHARS = 1200

# Persistent task handoff ledger shared by all specialists.
ENABLE_TASK_LEDGER = True
TASK_CONTEXT_MAX_CHECKPOINTS = 8
MODEL_ROUTE_MAX_HOPS = 1  # One verified handoff per original user turn; no specialist chaining
SPECIALIST_SWITCH_APPROVAL_TIMEOUT_SECONDS = 20.0  # Every model change requires an explicit spoken YES

# Shared file discovery. Models may search the user's home directory, mounted
# removable drives, and (when explicitly requested) the broader local machine.
# Full read/write/app/terminal/desktop control is separately mediated by the
# Supervisor below, so every model role can use the same logged-in-user tools.
ENABLE_SHARED_FILE_TOOLS = True
ENABLE_FULL_PC_FILE_SEARCH = True
FILE_SEARCH_MAX_SCAN_FILES = 80_000
FILE_SEARCH_TIMEOUT_SECONDS = 4.0
FILE_SEARCH_EXCLUDE_DIRS = (
    ".cache", ".Trash", ".Trash-1000", "node_modules", ".git", "__pycache__",
    "proc", "sys", "dev", "run",
)
FILE_SEARCH_SYSTEM_ROOTS = ("/etc", "/opt", "/usr/local", "/var/log")
VISION_IMAGE_MAX_BYTES = 100 * 1024 * 1024
# Screenshots for a vision brain (2026-10-19: a full 1920x1080 screen took Deep Vision 2 minutes).
# A quick scan sends a copy at most this wide; a detailed scan (or a request to read text) sends it whole.
# Measured on a known test screen: 640 wide ~30 s, windows and large text right, small (16 px) text
# misread; 960 and 1280 cost the same as each other (same image tiles, ~65 s); full size ~130 s.
VISION_QUICK_SCAN_MAX_WIDTH = int(os.environ.get("BEMO_VISION_QUICK_SCAN_MAX_WIDTH", "640"))
# Detailed scans: 1280 wide read the test screen's small (16 px) text exactly, like full size, in about half
# the time (~65 s vs ~130-190 s on a 1920 screen). 0 sends the full screenshot.
VISION_DETAILED_SCAN_MAX_WIDTH = int(os.environ.get("BEMO_VISION_DETAILED_SCAN_MAX_WIDTH", "1280"))
VISION_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")

# Shared full-computer control. All model roles request actions through the
# Supervisor; models never execute OS calls themselves. Normal actions run with
# the logged-in Bemo user's permissions. Destructive/high-impact operations are
# queued for explicit voice confirmation. Administrator actions are never
# silently elevated; after confirmation they use the OS pkexec authorization
# prompt when available.
ENABLE_SHARED_COMPUTER_CONTROL = True
COMPUTER_CONTROL_DEFAULT_ENABLED = True
COMPUTER_CONTROL_STATE_PATH = DATA_ROOT / "runtime" / "computer_control.json"
COMPUTER_PENDING_ACTIONS_PATH = DATA_ROOT / "runtime" / "pending_computer_actions.json"
COMPUTER_ACTION_LOG_PATH = DATA_ROOT / "logs" / "computer-actions.jsonl"
COMPUTER_SCREENSHOT_DIR = DATA_ROOT / "runtime" / "screenshots"

# Runtime presentation controls. Every launch starts Face + TTS on. Voice commands
# may switch to Text mode; TTS may be disabled only while Text mode is active.
# Microphone/STT and the Hey Bemo wake gate remain available when Text mode is silent.
INTERFACE_SETTINGS_PATH = DATA_ROOT / "runtime" / "interface.json"
DEFAULT_DISPLAY_MODE = "face"
DEFAULT_TTS_ENABLED = True
COMPUTER_ACTION_TIMEOUT_SECONDS = 30.0
COMPUTER_ACTION_OUTPUT_MAX_CHARS = 40_000
COMPUTER_TEXT_READ_MAX_BYTES = 2_000_000
COMPUTER_CONFIRMATION_TTL_SECONDS = 600
COMPUTER_PENDING_ACTION_LIMIT = 8

# Git is completely local/offline. Bemo uses it as the project safety net.
AUTO_GIT_SNAPSHOTS = True
GIT_AUTHOR_NAME = "Bemo"
GIT_AUTHOR_EMAIL = "bemo@local"

# Leave None for automatic removable-drive detection. Set a path while testing
# or when a particular mounted drive should always be used.
EXPORT_ROOT_OVERRIDE = None
EXPORT_INCLUDE_GIT_HISTORY = True
EXPORT_CREATE_ZIP = True

# Full verified backup of Bemo's persistent state + app config to removable
# storage. Voice command: "backup Bemo to USB".
FULL_BACKUP_CREATE_ZIP = True

# Coding profiles can safely edit only the active workspace. They receive file
# tools, not an unrestricted shell. Every editing turn gets a pre-change Git
# baseline and a post-change Bemo commit when files actually changed.
ENABLE_PROJECT_TOOLS = True
PROJECT_TOOL_CHECK_TIMEOUT_SECONDS = 90
PROJECT_TEST_TIMEOUT_SECONDS = 300  # a test run; integration tests with real connections need more than 90 s (2026-12-16)
PROJECT_PACKAGE_TIMEOUT_SECONDS = 600  # building an executable; a PySide6 app takes several minutes (2026-12-15)
PROJECT_CHECK_OK_SECONDS = 600.0  # one spoken yes lets the coding brain re-run a project's tests this long
CODING_SPOKEN_MAX_WORDS = 24  # whole sentences only; never cut mid-sentence
# Conversational questions to a specialist (no tools needed) are answered
# briefly and streamed like Main. Real work turns keep their full budgets.
# A brain thinking quietly this long says so, and again every THINKING_NOTICE_REPEAT_SECONDS (2026-11-10: up to 8 minutes
# of silence on Engineering looked like he'd frozen).
THINKING_NOTICE_SECONDS = 20.0
THINKING_NOTICE_REPEAT_SECONDS = 150.0
THINKING_NOTICES = ("Let me think about that one. It might take a few minutes.", "Still thinking.")
# Said once when a brain that thinks before it talks takes over, so a two-minute silence isn't a surprise
# (2026-11-10: the engineering brain took 2 to 13 minutes on long design questions).
SLOW_BRAIN_HEADS_UP = {
    "engineering": "Heads up: I think before I talk, so my answers can take a few minutes. "
                   "For quick questions, Main is faster. Just say, switch to main.",
}
SPECIALIST_CHAT_NUM_PREDICT = int(os.environ.get("BEMO_SPECIALIST_CHAT_TOKENS", "320"))
SPECIALIST_CHAT_MAX_WORDS = 35  # ~10 s of speech, ended at a sentence/line boundary
SPECIALIST_CHAT_INSTRUCTION = (
    "Spoken question, not a work request: answer in 1-2 short sentences of plain speech. "
    "No lists, headings, markdown or code."
)
SPECIALIST_WORK_STARTED_CUE = "On it."

# Engineering specialist deterministic tool suite. These are explicit, bounded
# APIs rather than arbitrary shell/Python execution. Generated plots live under
# the persistent Bemo data root so upgrades do not erase them.
ENABLE_ENGINEERING_TOOLS = True
ENGINEERING_OUTPUT_ROOT = DATA_ROOT / "engineering"
ENGINEERING_FILE_MAX_BYTES = 50 * 1024 * 1024
ENGINEERING_TEXT_MAX_CHARS = 30_000
# 3D models (2026-10-20): Engineering writes OpenSCAD and BMO renders it to an STL, then measures it.
# 1 OpenSCAD unit = 1 mm. With a project open the files go to its models/ folder, otherwise here.
CAD_OUTPUT_DIR = Path(os.environ.get("BEMO_CAD_DIR", str(Path.home() / "BMO-3D")))
OPENSCAD_BINARY = os.environ.get("BEMO_OPENSCAD_BINARY", "openscad")
OPENSCAD_TIMEOUT_SECONDS = 180.0

# Grounding / diagnostics / laboratory tool suite. Vision tools are deliberately
# small and local: crop/zoom plus Tesseract OCR. Hardware diagnostics and the
# reference/instrument/logger tools are read-only or explicitly user-populated.
ENABLE_VISION_ASSIST_TOOLS = True
VISION_TOOL_OUTPUT_ROOT = DATA_ROOT / "vision"
VISION_OCR_LANGUAGE = "eng"
ENABLE_HARDWARE_DIAGNOSTICS = True
ENABLE_TECHNICAL_REFERENCE_LIBRARY = True
REFERENCE_LIBRARY_ROOT = DATA_ROOT / "references"
REFERENCE_LIBRARY_MAX_BYTES = 100 * 1024 * 1024
ENABLE_INSTRUMENT_TELEMETRY = True
INSTRUMENT_CONFIG_PATH = DATA_ROOT / "instruments.json"
ENABLE_DATA_LOGGER = True
TELEMETRY_LOG_ROOT = DATA_ROOT / "engineering" / "telemetry"


# -----------------------------------------------------------------------------
# Controller-first GameCube-only game subsystem
# -----------------------------------------------------------------------------
# ES-DE is the fullscreen/controller library and standalone Dolphin is the only
# emulator. Dolphin's dedicated user directory lives under Bemo's persistent
# data root so controller mappings, memory cards and save states survive updates.
ENABLE_GAME_SUBSYSTEM = True  # Lite has the games too (the owner, 2026-12-23)
GAME_ROOT = DATA_ROOT / "games"
GAME_ROM_ROOT = GAME_ROOT / "roms"
GAME_GAMECUBE_ROM_DIR = GAME_ROM_ROOT / "gamecube"
GAME_DOLPHIN_USER_DIR = GAME_ROOT / "dolphin-user"
# ES-DE's size: None is the screen's own (2026-12-24); 640 and 480 were the CRT's, a small box on a 1920x1080 screen
GAME_FRONTEND_WIDTH = None
GAME_FRONTEND_HEIGHT = None
GAME_ESDE_RELEASE_METADATA_URL = "https://gitlab.com/es-de/emulationstation-de/-/raw/master/latest_release.json"
GAME_IMPORT_REQUEST_TIMEOUT_SECONDS = 24 * 60 * 60  # a large USB library copy may run for hours

# -----------------------------------------------------------------------------
# Always-running supervisor / application lifecycle
# -----------------------------------------------------------------------------
# start.sh launches supervisor.py as Bemo's tiny parent process. It owns model,
# app, and shared computer-control execution and can restart the UI if it crashes.
# The Unix socket is mode 0600. Model computer requests are structured/audited;
# command execution uses argv arrays and destructive/admin work is confirmation-gated.
ENABLE_SUPERVISOR = True
SUPERVISOR_RUNTIME_DIR = DATA_ROOT / "runtime"
SUPERVISOR_SOCKET_PATH = SUPERVISOR_RUNTIME_DIR / "supervisor.sock"
SUPERVISOR_STATE_PATH = SUPERVISOR_RUNTIME_DIR / "supervisor_state.json"
SUPERVISOR_LOG_DIR = DATA_ROOT / "logs"
TURN_TRACE_PATH = SUPERVISOR_LOG_DIR / "turn-trace.jsonl"  # the per-turn stopwatch (systems/turn_trace.py); "" = off
# After "go to sleep" the main brain stays loaded this long, so a wake skips the ~36 s load and the ~12 s warm-up
# (measured 2026-10-31: a wake took 49 s, 48 of it those); 0 unloads it at once as before. It unloads sooner if free
# memory drops under STANDBY_KEEP_BRAIN_MIN_FREE_GB.
STANDBY_KEEP_BRAIN_MINUTES = float(os.environ.get("BEMO_STANDBY_KEEP_BRAIN_MINUTES", "60"))
STANDBY_KEEP_BRAIN_MIN_FREE_GB = 3.0
SUPERVISOR_REQUEST_TIMEOUT_SECONDS = 3.0
SUPERVISOR_MODEL_SWITCH_TIMEOUT_SECONDS = 180.0
SUPERVISOR_UNLOAD_WAIT_SECONDS = 20.0  # a brain switch waits this long for the old brain to leave memory
SUPERVISOR_PRELOAD_ACTIVE_MODEL_ON_START = True
SUPERVISOR_PRELOAD_MODELS_ON_SWITCH = True
SUPERVISOR_PARALLEL_PRELOAD_ON_STANDBY_WAKE = True
SUPERVISOR_WARM_MAIN_MODEL_ON_PRELOAD = False
RUNTIME_WARM_ACTIVE_PROMPT_ON_STANDBY_WAKE = False  # legacy behavior; use RUNTIME_WARM_ACTIVE_PROMPT_ON_START
# Pre-read the active model's prompt in the background after startup and every
# model switch, while Bemo listens. Saves ~8 s on the first answer (live test).
WARM_PROMPT_AFTER_SWITCH = os.environ.get("BEMO_WARM_PROMPT_AFTER_SWITCH", "1").lower() not in {"0", "false", "off"}
# On (2026-10-19): "ready" must mean he can answer now; the ~9 s warm-up runs while the loading
# message plays, before "ready" (it used to run after it, and the first question waited 17 s).
RUNTIME_WARM_ACTIVE_PROMPT_ON_START = os.environ.get("BEMO_WARM_RUNTIME_PROMPT", "1").lower() not in {"0", "false", "off"}
SUPERVISOR_MAX_CRASH_RESTARTS = 3
SUPERVISOR_RESTART_DELAY_SECONDS = 2.0
SUPERVISOR_APP_STOP_TIMEOUT_SECONDS = 5.0
SUPERVISOR_CLOSE_APPS_ON_EXIT = True
SUPERVISOR_UNLOAD_MODEL_ON_EXIT = True

# Only allowlisted programs can be started by voice.  Commands are argv lists,
# never shell strings.  Adjust these paths/names after the Linux install. Add a
# separate entry for another allowlisted application if desired. GameCube title
# launches are handled by the dedicated Dolphin game subsystem.
def _quiet_python() -> str:
    """BMO's pythonw beside his python on Windows (no console window), for the programs he starts there."""
    import sys
    quiet = Path(sys.executable).with_name("pythonw.exe")
    return str(quiet if quiet.is_file() else sys.executable)


SUPERVISOR_APPS = {
    "games": {
        # On Windows (2026-12-23) no shell scripts: game_launcher.py itself, on BMO's pythonw
        "command": ([_quiet_python(), str(APP_ROOT / "game_launcher.py"), "frontend"] if ON_WINDOWS else
                    [str(APP_ROOT / "game_launcher.sh"), "frontend"]),
        "aliases": ("games", "game library", "gamecube", "game cube", "dolphin", "emulator", "game emulator",
                    # ES-DE by its name, as Whisper writes it (the Windows test, 2026-12-24: "close ES-DE" wasn't one)
                    "games library", "es-de", "es de", "esde", "e s d e", "e.s.d.e", "e-s-d-e", "esd",
                    "emulation station", "emulationstation", "emulation station de"),
    },
    "media": {
        "command": ["vlc"],
        "aliases": ("media", "media player", "vlc", "movie player", "video player"),
    },
}

# Opt-in weather (Open-Meteo, no key). Inactive until the owner says "set my
# weather location to <town>" and confirms; the place is stored only here and
# the service is contacted only when weather is asked about.
ENABLE_WEATHER = True
WEATHER_SETTINGS_PATH = DATA_ROOT / "weather.json"
WEATHER_FAHRENHEIT = True

# "Open <app>" is handled without any model: the app comes from the host's
# installed-app catalog, launches through the Supervisor, and success is only
# reported after its window appears (X11 today; other hosts say they can't check).
ENABLE_APP_LAUNCHER = True
# One-step GUI commands ("press 7 in Calculator") through the accessibility tree.
# One spoken OK covers ordinary changes in the same app for this many seconds
# (approved "one OK per task"); critical actions always ask again.
ENABLE_GUI_COMMANDS = True
GUI_TASK_OK_SECONDS = 180.0
# Multi-step GUI tasks through the Main Brain's gui tool (milestone 3): one
# spoken OK for the plan, at most this many actions per request, every one verified.
ENABLE_GUI_TASKS = True
# Time to answer a GUI approval question. Live 2026-10-18 two clipped
# "Hey BMO, yes" answers used up the 20 s window and the task was dropped.
GUI_APPROVAL_TIMEOUT_SECONDS = 35.0
# A "Hey BMO, yes" this soon after an unanswered GUI question still counts.
GUI_LATE_YES_SECONDS = 60.0
# Readability by voice (settings plan S3): text size, pointer size, panel
# auto-hide. Each change is a preview kept with "keep it"; silence reverts it.
ENABLE_DESKTOP_SETTINGS = True
DESKTOP_SETTING_PREVIEW_SECONDS = 30.0
DESKTOP_SETTINGS_JOURNAL = DATA_ROOT / "settings" / "pending-revert.json"
# Coding writes files as fenced code blocks and BMO saves them (roadmap: whole
# programs inside one tool call broke Ollama's parser live, 2026-10-18).
# Without an open project they go here.
CODE_SAVE_BLOCKS = True
CODE_OUTPUT_DIR = Path(os.environ.get("BEMO_CODE_DIR", str(Path.home() / "BMO-code")))
# Sound by voice (settings plan S1): volume, mute, output. Big jumps and very
# loud levels ask first (systems/sound.py ASK_JUMP / ASK_ABOVE, approved).
ENABLE_SOUND_COMMANDS = True
# Movies and shows by voice (systems/media.py, 2026-10-20): the library and the player's settings.
ENABLE_MEDIA_COMMANDS = True


def _folders(variable: str, default: Path) -> list[Path]:
    """A list of folders in the environment, split as PATH is: on Windows at ";", so a drive letter keeps its ":"
    (the Windows test, 2026-12-24: the media folders were split at ":", and mpv was given paths with no drive)."""
    return [Path(p).expanduser() for p in os.environ.get(variable, str(default)).split(os.pathsep) if p]


MUSIC_DIRS = _folders("BEMO_MUSIC_DIRS", Path.home() / "Music")
MEDIA_DIRS = _folders("BEMO_MEDIA_DIRS", Path.home() / "Videos")
LOG_TOOL_ARGUMENTS = False  # True logs what tools are given in full (typed text, file contents): debugging only
MEDIA_STATE_PATH = DATA_ROOT / "media.json"
ENABLE_RADIO = True  # internet radio by voice (systems/radio.py, 2026-11-24)
RADIO_STATE_PATH = DATA_ROOT / "radio.json"
PLAN_CONTEXT_CHARS = 600  # the project plan given to a brain each turn (workbench W2); more slows the first word  # the last station and the saved ones
MEDIA_WATCH_LATER_DIR = DATA_ROOT / "watch-later"  # where the player saves its place (systems/media.py)
LIBRARY_STILLS_DIR = DATA_ROOT / "library-stills"  # stills for the movie library (systems/library.py)
# Vision fallback (milestone 4): MAI-UI-2B 8-bit in llama.cpp, started on first
# use, stopped when idle, only with enough memory (approved plan).
ENABLE_GUI_VISION = not LITE  # no clicking by sight in Lite
GUI_VISION_DIR = Path(os.environ.get("BEMO_GUI_VISION_DIR", str(DATA_ROOT / "models" / "gui")))
GUI_VISION_MODEL = GUI_VISION_DIR / "mai-ui-2b-Q8_0.gguf"
GUI_VISION_MMPROJ = GUI_VISION_DIR / "mmproj-mai-ui-2b-f16.gguf"
GUI_VISION_SERVER = Path(os.environ.get("BEMO_GUI_VISION_SERVER", str(GUI_VISION_DIR / "llama.cpp" / "llama-server")))
GUI_VISION_CTX = 4096  # one screenshot (co-residency test 2026-10-18)
GUI_VISION_IDLE_SECONDS = 600.0
GUI_VISION_MIN_TOTAL_GIB = float(os.environ.get("BEMO_GUI_VISION_MIN_TOTAL_GIB", "28"))
# Plan said 6 GB free; measured 2026-10-18 with Main loaded: the helper peaks at
# 3.45 GiB RSS but free memory fell only ~0.5 GiB (its weights are a file
# mapping the kernel can drop), and 6 GB blocked it on the 28 GiB test PC
# (5.3-5.8 GiB free in normal use). 4.5 then refused it live on 2026-10-20 with 4.1 GiB free (Main + Chrome +
# Firefox open), although the helper takes only ~0.5 GiB of free memory: 3.5 leaves ~3 GiB to spare.
GUI_VISION_MIN_AVAILABLE_GIB = float(os.environ.get("BEMO_GUI_VISION_MIN_AVAILABLE_GIB", "3.5"))
APP_LAUNCH_VERIFY_SECONDS = 20.0
# The desktop pet is out while his face is out of sight (its window minimized, or left for another window on its
# screen), and goes when it's back, when he sleeps or shuts down, and when he starts (the owner, 2026-12-23: "show up
# whenever you leave the full face tab"; "When BMO wakes up it should always be the full face").
PET_WHEN_FACE_MINIMIZED = True
APP_CLOSE_VERIFY_SECONDS = 6.0  # graceful close; a save prompt keeps the window open

# Specialist tasks may propose a return to Main after a completed turn, but the
# central switch gate requires explicit user approval for that return too. No
# model is ever unloaded or loaded merely because a model requested it.
MAIN_MODEL_PROFILE = "normal"
AUTO_RETURN_SPECIALISTS_TO_MAIN = True

# -----------------------------------------------------------------------------
# Display / animation
# -----------------------------------------------------------------------------
# These are the reference layout dimensions, not a required monitor mode. On
# startup Bemo detects the live X11 mode (or reapplies the last approved mode)
# and scales/repositions the face for the resulting safe viewport.
SCREEN_WIDTH = 1280
SCREEN_HEIGHT = 800
DISPLAY_SETTINGS_PATH = DATA_ROOT / "display" / "settings.json"
SCREEN_BRIGHTNESS_PATH = DATA_ROOT / "display" / "brightness.json"  # software dimming by voice (2026-12-22)
DISPLAY_PREVIEW_TIMEOUT_SECONDS = 45.0
FPS = 30
SHOW_DEBUG_OVERLAY = False

# Bemo face background. Keep this in config so the CRT color can be changed
# without editing renderer logic. #a3e6ca = RGB(163, 230, 202).
FACE_BACKGROUND_COLOR_HEX = "#a3e6ca"
FACE_BACKGROUND_COLOR = (163, 230, 202)

# CRT protection is built into Bemo rather than delegated to the desktop. The
# normal BMO face remains visible while Bemo is active; after a few minutes with
# no meaningful user interaction, the renderer switches to a dark, constantly
# moving saver and rotates styles so no bright shape sits in one place for long.
# Any accepted voice command, keyboard input, or mouse movement wakes it.
ENABLE_CRT_SCREENSAVER = True
CRT_SCREENSAVER_IDLE_SECONDS = 240.0
CRT_SCREENSAVER_MODE_SECONDS = 45.0
CRT_SCREENSAVER_MODES = ("star_drift", "bmo_bounce", "pixel_rain")
CRT_SCREENSAVER_STAR_COUNT = 72
CRT_SCREENSAVER_RAIN_COLUMNS = 28

# While the normal face is sitting still, briefly replace it with full-screen
# moving TV static. This reduces uninterrupted exposure to the same bright face
# geometry without interfering with model loading, active speech, games, or the
# full idle screensaver. The refresh waits until Bemo is idle/ready if it becomes
# due during an active response.
ENABLE_CRT_STATIC_REFRESH = True
CRT_STATIC_REFRESH_INTERVAL_SECONDS = 90.0
CRT_STATIC_REFRESH_DURATION_SECONDS = 7.0
CRT_STATIC_REFRESH_FRAME_WIDTH = 160
CRT_STATIC_REFRESH_FRAME_HEIGHT = 100
CRT_STATIC_REFRESH_FRAME_COUNT = 6

# Preferred CRT backend: legacy Windows .scr files run through Wine while Bemo
# keeps listening underneath. A normal online install automatically fetches the
# configured legacy screensaver pack into the folder below; user-added .scr files
# and removable-drive savers are discovered too. If Wine or usable .scr files are
# absent, the built-in pygame saver is used.
ENABLE_WINDOWS_SCR_SCREENSAVERS = not LITE  # no Wine screensavers in Lite: BMO's own ones
WINDOWS_SCREENSAVER_DIR = DATA_ROOT / "screensavers" / "windows"
WINDOWS_SCREENSAVER_WINEPREFIX = DATA_ROOT / "wine-screensavers"
WINDOWS_SCREENSAVER_WINE_BINARY = os.environ.get("BEMO_WINE_BINARY", "wine")
WINDOWS_SCREENSAVER_SEARCH_REMOVABLE = True
WINDOWS_SCREENSAVER_ROTATE_SECONDS = 180.0
# A saver that dies almost immediately is treated as incompatible/crashed, not
# as user activity. It is skipped for the rest of the Bemo process and another
# saver (or the built-in CRT-safe fallback) is tried without restarting the
# three-minute idle countdown.
WINDOWS_SCREENSAVER_STARTUP_GRACE_SECONDS = 2.0
WINDOWS_SCREENSAVER_MAX_DISCOVERED = 200

# Model swaps happen on the Chat worker while pygame keeps rendering, so Bemo can
# show an animated transition instead of appearing frozen. The included Data
# Catch mini-game uses Left/Right or A/D; it also animates unattended. The
# indeterminate loading bar intentionally does not pretend to know a percentage.
ENABLE_MODEL_SWITCH_LOADING_SCREEN = True
MODEL_SWITCH_MIN_DISPLAY_SECONDS = 1.25
# Classic Windows 95-style indeterminate progress bar. The blocks animate
# continuously because Supervisor cannot know a truthful load percentage.
MODEL_SWITCH_RETRO_PROGRESS = True
MODEL_SWITCH_RETRO_PROGRESS_BLOCKS = 18
MODEL_SWITCH_RETRO_PROGRESS_LIT_BLOCKS = 5
MODEL_SWITCH_RETRO_PROGRESS_STEP_SECONDS = 0.11
ENABLE_MODEL_SWITCH_MINIGAME = True  # the runner game (systems/runner_game.py)
# BMO's own screens' lettering (systems/render.py ui_font): Silkscreen, a pixel font that ships in assets/fonts
# (SIL Open Font License, 2026-10-27), in its bold cut since 2026-11-24.
UI_FONT = "assets/fonts/Silkscreen-Bold.ttf"
UI_FONT_SCALE = 1.1  # was 0.85 in thin letters; 2026-11-24: too hard to read on the CRT
UI_TEXT_OUTLINE = (6, 18, 14)  # a dark edge around every letter on BMO's screens; None for plain letters
UI_TEXT_OUTLINE_SHARE = 1 / 16  # its width, as a share of the letter size (at least 1 pixel)
CAPTION_COLOR = (0, 0, 0)  # captions: black letters, no background (2026-11-24)
CAPTION_EDGE = FACE_BACKGROUND_COLOR  # ...edged in the face's own green: unseen on the face, readable on dark screens
CAPTION_WORDS_PER_SECOND = 2.6  # BMO's Piper voice, for turning a long caption's pages as he talks
TYPING_BOX_HIDE_SECONDS = 15.0  # the typing box hides this long after the last key; unsent words stay (2026-12-07)
RUNNER_SCORES_PATH = DATA_ROOT / "runner-game.json"  # its best score and level

# Lip-sync sampling. The original sprite-driven animation structure is preserved.
VALUES_PER_SECOND = 29
TALK_DELAY = 0.07
LIP_SYNC_SILENCE_RMS = 0.012

# -----------------------------------------------------------------------------
# Microphone / local speech recognition
# -----------------------------------------------------------------------------
# Keep the original microphone index by default. Set to None to use the OS
# default microphone. Run print_microphones.py to list available devices.
DEVICE_INDEX = None

# Finish capture sooner when the user stops talking. Keep this configurable
# so longer natural pauses can be accommodated without editing Bemo source.
PAUSE_THRESHOLD = float(os.environ.get("BEMO_PAUSE_THRESHOLD", "1.10"))
ENERGY_THRESHOLD = 600
DYNAMIC_ENERGY_THRESHOLD = False
AMBIENT_CALIBRATION_SECONDS = 1.0
PHRASE_THRESHOLD = 0.20
NON_SPEAKING_DURATION = 0.50
LISTEN_TIMEOUT = 1.0
PHRASE_TIME_LIMIT = 30.0
POST_SPEECH_COOLDOWN_SECONDS = 0.35

STT_MODEL = "base.en"
# Memos only (2026-12-12): a bigger Whisper while dictating, loaded for the memo and let go after it, so commands keep
# base.en's speed. Used only if it's on this computer already; otherwise memos use STT_MODEL. "" turns it off.
MEMO_STT_MODEL = os.environ.get("BEMO_MEMO_STT_MODEL", "small.en").strip()
STT_DEVICE = "cpu"
STT_COMPUTE_TYPE = "int8"
STT_CPU_THREADS = _auto_or(
    STT_THREAD_OVERRIDE,
    HARDWARE.stt_threads if AUTO_TUNE_CPU else LEGACY_CPU_THREADS,
)
STT_NUM_WORKERS = 1
STT_BEAM_SIZE = 2
STT_LANGUAGE = "en"
STT_SAMPLE_RATE = 16000
STT_MIN_SILENCE_MS = 450
# SpeechRecognition has already detected/captured a phrase before faster-whisper runs.
# A second Silero VAD pass can discard short wake phrases on USB microphones.
STT_VAD_FILTER = False
# How a spoken phrase starts and ends. "vad": Silero voice detection (offline,
# bundled with faster-whisper) - ignores fan/room noise. "energy": the old
# loudness threshold, which never saw silence in a room measuring ~1,500
# against its 420 cap (2026-10-18). PAUSE_THRESHOLD is the silence that ends
# a phrase in both modes.
STT_ENDPOINTING = os.environ.get("BEMO_STT_ENDPOINTING", "vad").strip().lower()
# Measured 2026-10-18 on the test host: room/fan noise peaked at 0.05-0.13;
# short replies like a single "no" scored 0.30-0.43 and were missed at 0.5.
STT_VAD_START_THRESHOLD = 0.30
STT_VAD_END_THRESHOLD = 0.20
STT_VAD_STRONG_START_THRESHOLD = 0.40  # one step this sure starts a phrase (short words)
# Reject only unmistakable Whisper repeated-word loops; never gate ordinary speech.
STT_FILTER_REPETITION_LOOPS = True
# Plausibility limits checked before any transcript reaches the wake gate.
# Fast human speech is ~4 words/s; the v1.28.7 hallucination was 72 words/s.
STT_MAX_WORDS_PER_SECOND = float(os.environ.get("BEMO_STT_MAX_WORDS_PER_SECOND", "6.0"))
STT_MAX_COMPRESSION_RATIO = 2.4  # Whisper's own repetition threshold
STT_MAX_TOKENS_PER_AUDIO_SECOND = 12  # ~2x fast speech; ends decoder loops early
STT_MAX_NEW_TOKENS_CAP = 300  # must stay below Whisper's 448 limit minus prompt
# Long captures transcribed without a wake word get their first seconds
# re-transcribed alone; Whisper drops a leading "Hey BMO" from long audio.
STT_WAKE_HEAD_SECONDS = float(os.environ.get("BEMO_STT_WAKE_HEAD_SECONDS", "2.5"))
# Off: rejected captures are room sound, and recordings aren't kept (audit 2026-10-24). For a debugging session,
# BEMO_STT_SAVE_REJECTED_AUDIO=20 keeps the last 20 in runtime/stt-rejects.
STT_SAVE_REJECTED_AUDIO = int(os.environ.get("BEMO_STT_SAVE_REJECTED_AUDIO", "0"))
STT_REJECTED_AUDIO_DIR = DATA_ROOT / "runtime" / "stt-rejects"
# Timers and reminders (systems/reminders.py), kept by the Supervisor; the owner's data, so in backups.
REMINDERS_PATH = DATA_ROOT / "reminders.json"
# The sky (systems/sky.py): whether its alerts are on, what's been said, and the space station's orbit. Alerts are said out
# loud, so they start off and stay inside these hours.
SKY_STATE_PATH = DATA_ROOT / "sky.json"
SKY_ORBIT_PATH = DATA_ROOT / "sky-iss-orbit.json"
SKY_ALERT_HOURS = (8, 23)
WEATHER_ALERTS_STATE_PATH = DATA_ROOT / "weather-alerts.json"
WEATHER_ALERT_HOURS = (8, 23)  # only for alerts that can wait: the urgent ones come at any hour
# Give Whisper a tiny spelling hint for Bemo's invented name. This does not
# bypass the wake gate; it only nudges transcription toward the intended name.
# Do not seed Whisper with a full sentence about Bemo: on the target mic it
# began hallucinating that exact sentence during silence. Hotwords provide the
# name bias without giving the decoder a phrase to parrot.
STT_INITIAL_PROMPT = os.environ.get("BEMO_STT_INITIAL_PROMPT", "").strip()
# faster-whisper 1.2.1 inserts hotwords as previous-text context, so a list
# of repeated names primed repeated-name output: on 2026-10-18 "Hey Bemo,
# yes" came back as "Hey Bemo" x6 (three loops that day). One name only.
# Previous value, for an A/B test: "Hey Bemo Hey Beemo Hey BMO Bemo Beemo BMO".
STT_HOTWORDS = os.environ.get("BEMO_STT_HOTWORDS", "Bemo")
# Installed file managers with names Whisper can't spell are added to the
# hotwords ("auto"; "" turns it off). Live 2026-10-18 "Thunar" came back as
# "soon R", "sooner", "the center", "thunder". A/B with BMO's Piper voice:
# "Bemo Thunar" fixed it without changing other speech; five extra app
# names did not help more and made noise hallucinate, so this stays small.
STT_APP_HOTWORDS = os.environ.get("BEMO_STT_APP_HOTWORDS", "auto")
# "Did you mean Thunar?" when an app name was misheard (similar sound only;
# BMO opens it only after a spoken yes).
APP_SOUNDS_LIKE_MIN = 0.75
# Ambient calibration can otherwise raise the trigger above the user's softer
# initial 'Hey Bemo'. Background captures are still discarded by the wake gate.
MIC_ENERGY_THRESHOLD_MAX = float(os.environ.get("BEMO_MIC_ENERGY_THRESHOLD_MAX", "420"))

# -----------------------------------------------------------------------------
# Spoken conversation gate
# -----------------------------------------------------------------------------
# "Hey Bemo" is the canonical wake phrase. A command may include the wake
# prefix directly, or a bare wake can arm one short one-shot follow-up command.
# This remains explicit-trigger behavior rather than an open conversation mic.
VOICE_WAKE_PHRASE = CANONICAL_WAKE_PHRASE.lower()
VOICE_WAKE_ALIASES = (
    "hey bemo", "hey beemo", "hey bmo", "hey be mo", "hey be more",
    "hey people", "he'd be more",
    # "He'd be most switched to Maine.", "It'd be most switch to main brain." (live 2026-10-19)
    "he'd be most", "it'd be most",
    # Parakeet tdt-0.6b-v2: "Hibimo switched to deep vision.", "Hibino mute." (tools/compare_stt_models.py 2026-10-31)
    "hibimo", "heibimo", "hebemo", "hibino",
    # Whisper's spellings of "Hey BMO" (2026-11-24 command check; "Hibemo, stop the show." live 2026-10-20)
    "hibemo", "heybemo", "hey bimo", "hey nemo",  # not "he be my" ("he'd be my friend") or "hey demo" ("hey, demo time")
    # The robot's name itself is now an explicit wake trigger too. Keep this
    # list narrow: do not add ordinary phrases such as bare "be more".
    "bemo", "beemo", "bmo", "be mo",
)
# Everyday words among those (hunt 2026-12-16: "Hey people, dinner is ready" sent "dinner is ready." to Main): after
# one of these alone, only BMO's own commands are taken, never a brain's answer.
VOICE_WEAK_WAKE_ALIASES = ("hey people", "he'd be more", "he'd be most", "it'd be most")
VOICE_REQUIRE_WAKE_PREFIX_EVERY_TURN = True
# decided 2026-10-19: after BMO answers, one follow-up within a few seconds needs no "Hey BMO" (each answer
# opens one). Only short ones count, so TV talk that happens to fall in the window isn't taken.
VOICE_ANSWER_FOLLOWUP_SECONDS = float(os.environ.get("BEMO_ANSWER_FOLLOWUP_SECONDS", "6"))  # 2026-11-01, was 8
VOICE_FOLLOWUP_MAX_WORDS = 20
VOICE_SESSION_TIMEOUT_SECONDS = 90.0
# A bare "Hey Bemo" explicitly arms one immediate unprefixed follow-up. This is
# only a fallback for wake-name recognition; it does not open an always-listening session.
VOICE_WAKE_FOLLOWUP_SECONDS = 4.0  # from when "Yeah?" finishes (2026-11-01, was 12 from when he heard the name)
VOICE_WAKE_ACKNOWLEDGEMENT = "Yeah?"
# He boots far faster on ik_llama.cpp (2026-12-10, the owner's words): no "couple minutes" any more.
VOICE_STARTUP_LOADING_ANNOUNCEMENT = "Hi friend! I'll be ready soon."
VOICE_STARTUP_READY_ANNOUNCEMENT = "Hi friend I am all ready to talk to! All done loading"
# Woken with the brain still loaded (STANDBY_KEEP_BRAIN_MINUTES): he isn't booting, so he doesn't say so (2026-11-01).
VOICE_QUICK_WAKE_ANNOUNCEMENT = "One sec!"
VOICE_QUICK_WAKE_READY_ANNOUNCEMENT = "I'm ready!"
VOICE_SLEEP_ACKNOWLEDGEMENT = "Going to sleep."
SLEEP_ANIMATION_SECONDS = 3.0  # eyes closing and Zzz's before the window goes to standby (2026-11-24)
# Whisper's versions too: live 2026-11-01 "go to sleep" came back "good asleep", went to the brain, and got a joke.
VOICE_SLEEP_PHRASES = (CANONICAL_SLEEP_PHRASE, "go back to sleep", "good asleep", "go asleep", "go to asleep",
                       "got to sleep", "good to sleep", "good sleep",
                       # More ways to say it (2026-11-24 command check); all mean back to standby
                       "go to bed", "time for bed", "time to sleep", "bedtime", "bed time", "nap time", "take a nap",
                       "sleep", "sleep mode", "go to sleep now", "you can go to sleep", "you can go to sleep now",
                       "goodnight bmo", "good night bmo", "goodnight bemo",
                       # Plain too (2026-12-15): "Hey BMO, goodnight" reaches here without the name and went to Main.
                       "goodnight", "night bmo", "nighty night",  # not two-word "good night": said to people
                       "good night bemo", "night night", "go night night", "go to sleep bmo", "go to sleep bemo",
                       "go to slip", "go to sheep", "go to sleeps", "go too sleep", "go two sleep",
                       # More ways (hunt 2026-12-22): each went to Main
                       "go into sleep mode", "go to sleep mode", "enter sleep mode", "you can sleep now", "sleep time",
                       "its bedtime", "it s bedtime", "it is bedtime", "its bed time", "go on standby", "go into standby",
                       "standby mode", "you can go to bed", "you can go to bed now")

# Standby wake listener.  When the full Bemo process is stopped, the permanent
# Supervisor loads one small speech model and waits for "Hey Bemo".  Hearing it
# releases the standby microphone/model first, then starts the full Bemo stack.
# base.en + the "Bemo" hint, measured on the owner's own recording (2026-10-19:
# 10 "Hey BMO"s + 37 room sounds, tools/compare_wake_models.py): woke 9/10 with 0
# false starts and 0 room sounds heard as "Bemo"; tiny.en woke 5-8/10 and, with the
# hint, heard room sound as "Bemo" 4 times. ~0.8 s per heard phrase on 2 threads.
STANDBY_WAKE_ENABLED = os.environ.get("BEMO_STANDBY_WAKE_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}
STANDBY_WAKE_STT_MODEL = os.environ.get("BEMO_STANDBY_WAKE_STT_MODEL", "base.en")
STANDBY_WAKE_HOTWORDS = os.environ.get("BEMO_STANDBY_WAKE_HOTWORDS", "Bemo")
# BMO's own "Hey BMO" detector (openWakeWord), trained on this PC with tools/wakeword/make_hey_bmo.py and
# used beside Whisper: BMO wakes if either hears it (chosen 2026-10-19). Files: ~2.6 MB.
WAKEWORD_DIR = DATA_ROOT / "models" / "wakeword"
WAKEWORD_MODEL_PATH = Path(os.environ.get("BEMO_WAKEWORD_MODEL", str(WAKEWORD_DIR / "hey_bmo.onnx")))
WAKEWORD_MELSPEC_PATH = WAKEWORD_DIR / "melspectrogram.onnx"
WAKEWORD_EMBEDDING_PATH = WAKEWORD_DIR / "embedding_model.onnx"
# 0.7: cross-validated on the owner's recordings (9/9 usable held-out "Hey BMO"s, <=0.37 false starts/hour on
# held-back speech/music, 0/37 room sounds; 2026-10-19).
WAKEWORD_THRESHOLD = float(os.environ.get("BEMO_WAKEWORD_THRESHOLD", "0.7"))
ENABLE_WAKEWORD_MODEL = os.environ.get("BEMO_WAKEWORD", "1").strip().lower() not in {"0", "false", "no", "off"}
STANDBY_WAKE_STT_COMPUTE_TYPE = "int8"
STANDBY_WAKE_STT_CPU_THREADS = max(1, min(2, int(STT_CPU_THREADS)))
STANDBY_WAKE_PAUSE_THRESHOLD = 0.65
STANDBY_WAKE_ENERGY_THRESHOLD = ENERGY_THRESHOLD
STANDBY_WAKE_DYNAMIC_ENERGY_THRESHOLD = True
STANDBY_WAKE_AMBIENT_CALIBRATION_SECONDS = 0.5
STANDBY_WAKE_LISTEN_TIMEOUT = 1.0
STANDBY_WAKE_PHRASE_TIME_LIMIT = 3.5
STANDBY_WAKE_MIN_SILENCE_MS = 300
STANDBY_WAKE_VAD_FILTER = False
STANDBY_WAKE_RETRY_SECONDS = 3.0

# Compatibility names retained for old config consumers. The old Bemo/.../over
# gate is intentionally disabled in v1.13 and later.
REQUIRE_WAKE_WORD = True
REQUIRE_END_WORD = False
WAKE_WORDS = (VOICE_WAKE_PHRASE,)
END_WORDS = ()


# -----------------------------------------------------------------------------
# Model policy files
# -----------------------------------------------------------------------------
POLICY_DIR = Path(__file__).resolve().parent / "policies"

def _load_policy(filename: str) -> str:
    path = POLICY_DIR / filename
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""

# -----------------------------------------------------------------------------
# LLM / Ollama model profiles
# -----------------------------------------------------------------------------
INITIAL_MESSAGE = (
    "You are WIB, Bemo's local all-purpose computer companion made by Tech Wizard. "
    "Be concise when a short answer is enough, but use as much detail as the task actually requires. "
    "Do not invent completed actions, files, measurements, or observations."
)

def _host_facts() -> str:
    """Detected facts about this PC, so models stop guessing paths like /home/user."""
    import platform
    name = platform.system() or "an unknown OS"
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                name = line.split("=", 1)[1].strip().strip('"') or name
                break
    except OSError:
        pass
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").strip()
    from datetime import datetime
    zone = datetime.now().astimezone().tzname() or "unknown"
    return (f"This PC runs {name}" + (f" ({desktop} desktop)" if desktop else "")
            + f"; the user's home folder is {Path.home()}; its clock uses {zone} time.")


HOST_FACTS = _host_facts()


def _capability_facts() -> str:
    """What BMO can really do on this PC, from detection (portability plan P3).

    Replaces nothing that was there; it fills the gap that let Main improvise
    ("I can fix broken apps…", live 2026-10-19). Built once per start, so the
    prompt prefix stays cache-friendly.
    """
    try:
        from systems.host import capabilities, detect_host
        caps = capabilities(detect_host(), vision_files=GUI_VISION_MODEL.exists())
    except Exception:
        return ""
    ok = {c.key for c in caps if c.ok}
    can = ["chat"] if LITE else ["chat", "project notes", "coding/engineering/vision specialists"]
    if {"apps", "app_controls"} & ok:
        can.append("open and use apps")
    if "click_by_sight" in ok:
        can.append("click by looking")
    change = [w for k, w in (("screen", "screen"), ("sound", "sound"), ("readability", "text size")) if k in ok]
    if change:
        can.append("change " + (", ".join(change[:-1]) + " and " + change[-1] if len(change) > 1 else change[0]))
    can += (["weather"] if ENABLE_WEATHER else []) + (["games"] if ENABLE_GAME_SUBSYSTEM else [])
    return ("Real abilities here (mostly BMO's voice commands): " + ", ".join(can) + ". Claim no others.")


CAPABILITY_FACTS = _capability_facts()
HARDWARE_PROFILE_PATH = DATA_ROOT / "hardware-profile.json"

# Static (prefix-cache friendly) statement of what Bemo can actually sense.
# Python guards in systems/grounding.py enforce it; this only sets expectations.
GROUNDING_RULE = (
    # Weather is real when enabled (BMO's own weather command answers it); saying
    # "no weather" here made Main deny it while the capability line listed it (live 2026-10-19).
    # He insisted he had no speakers and couldn't talk to anyone in the room (live 2026-12-14); wording OK'd 2026-12-14.
    "You talk out loud through the speakers, so everyone in the room hears you; when asked to say something to someone "
    "here, just say it. "
    + ("Your only senses are the wake-word mic and tool results here; no camera, GPS or sensors; "
     "BMO's weather command answers weather. " if ENABLE_WEATHER else
     "Your only senses are the wake-word mic and tool results here; no camera, GPS, weather or sensors otherwise. ")
    +
    "If you lack live data, say so briefly; never guess or pretend to check. "
    + HOST_FACTS
    + (" " + CAPABILITY_FACTS if CAPABILITY_FACTS else "")
)

VOICE_COMMAND_CATALOG = model_command_catalog()  # UI/docs only; never injected into an LLM prompt

# Add as many profiles as you want. `num_ctx=None` means use the RAM-based
# automatic context size. install.sh installs Ollama, pulls the locked exact
# model roster, and creates the stable local aliases below automatically.
MODEL_PROFILES = {
    "normal": {
        # Qualified benchmark target: Qwen3-30B-A3B-Instruct-2507.
        # BEMO_MAIN_MODEL should point at the local Ollama tag created/imported
        # for the benchmarked GGUF on the final machine.
        "model": os.environ.get("BEMO_MAIN_MODEL", "qwen3-main:30b"),
        "benchmark_model": "Qwen3-30B-A3B-Instruct-2507",
        "qualification": "locked",
        "route_label": "HANDLE_YOURSELF",
        "route_signals": True,
        # Keep this prefix immutable while Main is active. Ollama can reuse a
        # matching prompt/KV prefix instead of re-evaluating the policy text.
        "system_prompt": (
            _load_policy("main_personality.md").replace("practical copilot", "robot friend") + "\n\n"
            + _load_policy("main_brain.md")
            + "\n\nYou're Bemo, the user's robot friend inspired by BMO from Adventure Time, running on this real computer, not a generic AI. "
            + GROUNDING_RULE
            + " Engineering, Coding, Vision, Emergency need Supervisor user approval. Handle normal questions in 1-2 sentences, 15-35 words; 2-4 short sentences if needed; expand only when needed or asked. No stage acts or name fights. End cleanly."
        ),
        # "maine"/"mane": Whisper's "main" (live 2026-10-19 "Bemo switched to Maine.").
        "aliases": ("normal", "default", "chat", "regular", "main", "main brain", "maine", "mane"),
        # Project mode (2026-12-09): its name in the brain menu, and what it's for, told to the brains there.
        "menu_name": "Main",
        "does": "conversation, planning, explanations, quick answers, and ordinary computer actions",
        "num_ctx": None,
        # Main uses a Python-selected per-turn cap below this ceiling. Specialists
        # retain their large independent budgets. Keep the high ceiling so an
        # explicitly detailed Main request can still finish naturally.
        "num_predict": 1024,
        "temperature": 0.35,
        "keep_alive": -1,
        "recommended_ram_gb": 24,
        "return_to_main_after_turn": False,
        "diagnostic_tools": False,
        "reference_tools": False,
    },
    "emergency": {
        # Existing lightweight recovery brain; not part of normal routing.
        "model": os.environ.get("BEMO_EMERGENCY_MODEL", "qwen3-emergency:4b"),
        "benchmark_model": "Qwen3-4B-Instruct-2507",
        "qualification": "fallback",
        "route_label": "HANDLE_YOURSELF",
        "route_signals": True,
        "system_prompt": (
            "You are WIB, Bemo's lightweight emergency/recovery brain made by Tech Wizard.\n\n"
            + _load_policy("emergency.md") + "\n\n" + GROUNDING_RULE
        ),
        "aliases": ("emergency", "emergency brain", "light brain", "fallback", "recovery brain"),
        "menu_name": "Emergency",
        "does": "a small, light brain for when memory is short; picked by hand only",
        "num_ctx": None,
        "num_predict": 1024,
        "temperature": 0.30,
        "keep_alive": -1,
        "recommended_ram_gb": 8,
        "return_to_main_after_turn": False,
        "diagnostic_tools": True,
        "reference_tools": True,
    },
    "coding": {
        # Qualified benchmark target: Qwen3-Coder-30B-A3B.
        "model": os.environ.get("BEMO_CODER_MODEL", "qwen3-coder:30b"),
        "benchmark_model": "Qwen3-Coder-30B-A3B",
        "qualification": "locked",
        "route_label": "HEAVY_CODING",
        "route_signals": True,
        # Its chat format in Ollama keeps only the first system message (measured 2026-12-09, Ollama 0.40.5: a second
        # one never reached it), so BMO joins them (systems/chat.py, _one_system_message).
        "one_system_message": True,
        "system_prompt": (
            "You are WIB, Bemo's heavy-coding specialist made by Tech Wizard.\n\n"
            + _load_policy("heavy_coding.md") + "\n"
            # On BMO's engine a whole file goes through write_project_file (2026-12-15: through computer_control its text
            # was escaped as one long field, and an 18-minute save was lost); on Ollama it's a code block BMO saves.
            + _load_policy("coding_files_engine.md" if ENGINE_READY else "coding_files_blocks.md") + "\n\n" + GROUNDING_RULE
        ),
        "project_tools": True,
        "aliases": (
            "coding",
            "coder",
            # Whisper's versions of "coding" (live 2026-10-18/19); every switch still needs a spoken yes.
            "codeine", "code aim", "cody", "code in", "codey", "coating", "code",
            "heavy coding",
            "heavy coder",
            "coding model",
            "qwen coder",
            "qwen3 coder",
            "qwen 3 coder",
            "qwen three coder",
        ),
        "menu_name": "Coding",
        "does": "writing, changing, debugging and testing code and the project's files",
        "num_ctx": None,
        "num_predict": 4096,
        "temperature": 0.20,
        "keep_alive": "10m",
        "recommended_ram_gb": 28,
        "return_to_main_after_turn": True,
    },
    "engineering": {
        # Qualified benchmark target: Qwen3-30B-A3B-Thinking-2507.
        "model": os.environ.get("BEMO_ENGINEERING_MODEL", "qwen3-engineering:30b"),
        "benchmark_model": "Qwen3-30B-A3B-Thinking-2507",
        "qualification": "locked",
        "route_label": "ENGINEERING",
        "route_signals": True,
        "system_prompt": (
            "You are WIB, Bemo's engineering and deep-reasoning specialist made by Tech Wizard.\n\n"
            + _load_policy("engineering.md") + "\n\n"
            + "Check dimensions and arithmetic; state units, assumptions and failure modes. Use available engineering tools for verification.\n\n"
            + GROUNDING_RULE
        ),
        "engineering_tools": True,
        "diagnostic_tools": True,
        "reference_tools": True,
        "instrument_tools": True,
        "data_logger_tools": True,
        "aliases": (
            "engineering",
            "engineer",
            "engineering model",
            "deep reasoning",
            "reasoning model",
        ),
        "menu_name": "Engineering",
        "does": "calculations, dimensions and units, design checks, 3D parts, and deep technical reasoning",
        # No limits on talking to Engineering (2026-11-15). 2026-11-10: it reasoned through its whole 4,096 and said
        # nothing after 8 minutes, and an 8,192 context with a 4,800-character history dropped the details it was given
        # a few turns before. 16,384 is about 1.6 GB more memory on a 28 GB PC; the answer can use all that's left.
        "num_ctx": 16384,
        "num_predict": 12288,
        # About his working space (32,768 tokens less his instructions, at 3.4 characters a token; 2026-12-15).
        "history_char_budget": 96000,
        "chat_cap": False,
        "temperature": 0.20,
        "keep_alive": "10m",
        "recommended_ram_gb": 28,
        "return_to_main_after_turn": True,
    },
    "deep-vision": {
        # Qualified benchmark target: InternVL3.5-30B-A3B. Chosen after direct
        # comparison with Qwen3-VL-Thinking and Mistral Small 3.1 on technical images.
        "model": os.environ.get("BEMO_DEEP_VISION_MODEL", "internvl3.5-deep:30b"),
        "benchmark_model": "InternVL3.5-30B-A3B",
        "qualification": "locked",
        "route_label": "DEEP_TECHNICAL_VISION",
        # Ollama refuses this model outright when any tool is offered (HTTP 400 "does not support
        # tools", checked 2026-10-19, checklist B3); it answers images fine without them.
        "tools_supported": False,
        "route_signals": True,
        "system_prompt": (
            "You are WIB, Bemo's visual-understanding specialist made by Tech Wizard: photos, screenshots and "
            "technical images alike.\n\n"
            + _load_policy("deep_technical_vision.md") + "\n\n" + GROUNDING_RULE
        ),
        "aliases": (
            "deep vision", "technical vision", "deep technical vision",
            "cad vision", "engineering vision", "internvl",
            # The only vision brain since 2026-10-24 (Fast Vision dropped: Qwen3-VL, 19 GB).
            "vision", "vision model", "general vision", "fast vision",
        ),
        "menu_name": "Vision",
        "does": "looking at photos, screenshots, drawings and other pictures",
        "num_ctx": None,
        "num_predict": 4096,
        "temperature": 0.10,
        "keep_alive": "10m",
        "recommended_ram_gb": 28,
        "return_to_main_after_turn": True,
        "vision": True,
        "vision_assist_tools": True,
    },
}

# Role labels are stable policy/API names. Model/profile names can change later
# without rewriting the Main Brain routing policy.
MODEL_ROUTE_TO_PROFILE = {
    profile.get("route_label"): name
    for name, profile in MODEL_PROFILES.items()
    if profile.get("route_label") not in (None, "HANDLE_YOURSELF")
}

# SYSTEM_CONTROL is now a shared Supervisor-mediated capability available to
# every model, not a separate LLM profile. Keep it unmapped for compatibility
# with older route parsing. Deep Technical Vision is now a qualified InternVL profile.
MODEL_ROUTE_TO_PROFILE.pop("SYSTEM_CONTROL", None)
# Fast Vision was dropped (2026-10-24); a brain that still asks for it gets the one vision brain.
MODEL_ROUTE_TO_PROFILE["FAST_VISION"] = "deep-vision"
# Back to Main: only in project mode with brains on Auto, where a specialist stays loaded until another brain fits the
# work better (2026-12-09; systems/context_policy.authorize_route).
MODEL_ROUTE_TO_PROFILE["MAIN"] = MAIN_MODEL_PROFILE

DEFAULT_MODEL_PROFILE = "normal"

# Spoken local commands such as "Hey Bemo, switch to coding model" are
# intercepted locally and do not waste an LLM turn.
ENABLE_VOICE_MODEL_SWITCHING = True
REQUIRE_INSTALLED_MODEL_FOR_SWITCH = True

OLLAMA_KEEP_ALIVE = "10m"
OLLAMA_NUM_CTX = _auto_or(
    OLLAMA_CONTEXT_OVERRIDE,
    HARDWARE.default_context if AUTO_TUNE_CONTEXT else LEGACY_CONTEXT,
)
OLLAMA_NUM_THREAD = _auto_or(
    OLLAMA_THREAD_OVERRIDE,
    HARDWARE.ollama_threads if AUTO_TUNE_CPU else LEGACY_CPU_THREADS,
)
# Load a brain by mapping its file instead of copying it into memory (Ollama 0.40 stopped mapping by default).
# 2026-11-01 on the 5700U: the main brain loaded in 22-27 s instead of 36 s, with the same answers word for word.
# Every request to a brain sends the same value: a request with a different one makes Ollama reload it.
OLLAMA_USE_MMAP = os.environ.get("BEMO_OLLAMA_USE_MMAP", "1") != "0"


def refresh_ollama_threads():
    """The speed test can finish after BMO and the Supervisor started (the install screen runs it): use
    its thread count from now on, without a restart."""
    global HARDWARE, OLLAMA_NUM_THREAD
    if OLLAMA_THREAD_OVERRIDE is None and AUTO_TUNE_CPU:
        HARDWARE = detect_hardware()
        OLLAMA_NUM_THREAD = HARDWARE.ollama_threads
    return OLLAMA_NUM_THREAD

# BMO's engine layer (systems/engine.py, 2026-12-10). It answers on ENGINE_HOST in Ollama's language and runs the brains
# below in ik_llama.cpp's server, one at a time; anything else goes on to Ollama (OLLAMA_URL), which stays for downloads
# and as the fallback. Every BMO process talks to ENGINE_HOST through OLLAMA_HOST, set here before Ollama's library
# loads. Measured on this PC: ~/BMO-dev-notes/ENGINE_BENCHMARK_2026-12-10.md.
ENGINE_HOST = os.environ.get("BEMO_ENGINE_HOST", "127.0.0.1:11435")
_inherited_host = os.environ.get("OLLAMA_HOST", "")
OLLAMA_URL = os.environ.get("BEMO_OLLAMA_URL") or (
    _inherited_host if _inherited_host and ENGINE_HOST not in _inherited_host else "http://127.0.0.1:11434")
if not OLLAMA_URL.startswith("http"):
    OLLAMA_URL = "http://" + OLLAMA_URL
# Each brain's server: 8-bit working memory (faster on this CPU, half the memory), flash attention, one conversation.
# No log file: ik_llama.cpp otherwise writes llama.log where it runs.
ENGINE_SERVER_FLAGS = ["-np", "1", "-fa", "on", "-b", "1024", "-ub", "1024", "--jinja", "-ctk", "q8_0", "-ctv", "q8_0",
                       "--log-disable"]
ENGINE_SAVED_CHATS_DIR = DATA_ROOT / "engine" / "saved-chats"
# Five per brain (2026-12-10): moving among several projects doesn't push one out, so each opens with its saved
# reading. About 0.05 MB a token each.
ENGINE_SAVED_CHATS_PER_BRAIN = 5
LONG_READ_SECONDS = 20.0  # a read before an answer this long is logged (CONTEXT long read)
ENGINE_SAVE_MIN_TOKENS = 256  # a shorter chat is quicker to read again than to save
# The Vision brain on ik_llama.cpp is Gemma 4 26B-A4B (Google's 4-bit build): InternVL3.5 reads pictures wrongly there
# (2026-12-10: made-up labels), Gemma 4 read all 7 labels of the test diagram in 26 s. Its thinking is off.
GEMMA_VISION_FILES = [ENGINE_ROOT / "models" / "gemma-4-26B-A4B-it" / "gemma-4-26B_q4_0-it.gguf",
                      ENGINE_ROOT / "models" / "gemma-4-26B-A4B-it" / "gemma-4-26B-it-mmproj.gguf"]
if ENGINE_READY:
    os.environ["OLLAMA_HOST"] = "http://" + ENGINE_HOST
    # Room and answers (the owner: "increase our character cap by a ton for the chats and answers"). Before, long
    # answers were cut off: Main at 1,024 tokens, Coding at 4,096. Engineering's thinking gets its own budget, so it
    # always leaves room for the answer (it once thought for all 12,288).
    OLLAMA_NUM_CTX = max(int(OLLAMA_NUM_CTX), 24576)
    # Owner 2026-12-14: Main, Emergency and Vision get 24k of room with a 12k answer buffer; Engineering 48k with 32k.
    MODEL_PROFILES["normal"]["num_predict"] = 12288
    MODEL_PROFILES["emergency"]["num_predict"] = 12288
    MODEL_PROFILES["deep-vision"]["num_predict"] = 12288
    # Engineering: 49,152 room, a 16,384 answer buffer and 32,768 of working space (the owner, 2026-12-15: the answer
    # buffer had been bigger than the working space).
    MODEL_PROFILES["engineering"]["num_predict"] = 16384
    # Coding: about 48,000 tokens of room (the owner, 2026-12-13). Its answer and tidy point follow the coding rule
    # below. Measured with BMO's engine: about 2.4 GiB of working memory, some 20.3 GiB with the brain (65,536: 21.1).
    MODEL_PROFILES["coding"]["num_ctx"] = 49152
    MODEL_PROFILES["engineering"]["num_ctx"] = 49152
    HISTORY_CONTEXT_CHAR_BUDGET = PROJECT_CHAT_CHAR_BUDGET  # chat mode: a project chat's room; its count decides
    MAX_RECENT_MESSAGES = PROJECT_MAX_MESSAGES
    # Opening a project brings back everything since its notes (2026-12-10): the same chat the brain held when it
    # closed, so the engine's saved copy of it fits and there's nothing to read again. The tidy-ups keep it in bounds.
    # Kept to a few messages, a project lost most of its recent talk until the next tidy-up folded it.
    PROJECT_TALK_RESTORE_MESSAGES = PROJECT_MAX_MESSAGES
    PROJECT_TALK_RESTORE_CHARS = 10 ** 9  # all of it: none is ever dropped; a project left big is tidied up as it opens
    # Full answers, not the old 15-35 words (2026-12-10, the owner's call): how long is the brain's call; the answer
    # room only stops a runaway. Wording for the owner's OK.
    MAIN_LENGTH_RULE = ("Handle normal questions in 1-2 sentences, 15-35 words; 2-4 short sentences if needed; expand "
                        "only when needed or asked.")
    MODEL_PROFILES["normal"]["system_prompt"] = MODEL_PROFILES["normal"]["system_prompt"].replace(
        MAIN_LENGTH_RULE, "Answer as fully as the question needs: a sentence or two for a quick one, a complete answer "
                          "for a real one; no padding or rambling.")
    if all(path.exists() for path in GEMMA_VISION_FILES) and not os.environ.get("BEMO_DEEP_VISION_MODEL"):
        from systems.vision_upgrade import gemma_failed_its_check
        if not gemma_failed_its_check(DATA_ROOT):  # it read the test picture wrong: InternVL stays
            MODEL_PROFILES["deep-vision"]["model"] = "gemma4-vision:26b"
ENGINE_MODELS = {
    MODEL_PROFILES["normal"]["model"]: {"ctx": 24576},
    MODEL_PROFILES["emergency"]["model"]: {"ctx": 24576},
    MODEL_PROFILES["coding"]["model"]: {"ctx": 49152},
    # No thinking budget (the owner, 2026-12-15): a cap cut reasoning off mid-thought. Thinking is bounded by the answer
    # buffer, and a thinking loop is caught as it streams (systems/stt_guard.thinking_is_looping).
    MODEL_PROFILES["engineering"]["model"]: {"ctx": 49152, "flags": ["--reasoning-format", "deepseek"]},
    "gemma4-vision:26b": {"ctx": 24576, "files": [str(path) for path in GEMMA_VISION_FILES],
                          "sampling": {"top_k": 64, "top_p": 0.95},
                          "request": {"chat_template_kwargs": {"enable_thinking": False}}},
}

HEAVY_CODING_FILE = ENGINE_ROOT / "models/qwen3.6-35b-a3b/Qwen_Qwen3.6-35B-A3B-Q4_K_M.gguf"
if ENGINE_READY and HEAVY_CODING_FILE.is_file():
    fast = MODEL_PROFILES["coding"]
    # 92,160 of room (owner 2026-12-14; 1.39.1 had cut it to 66,000), 22.5 GiB peak at this size. Answers 32,768 and the
    # tidy-up at 45,000 (owner 2026-12-15), so a job's working chat has 59,392 and the tidy-up stays inside it.
    heavy_context = 92160
    heavy_compact_tokens = 45000  # the owner, 2026-12-15: more of a big job's chat kept word for word; still inside 59,392
    # Answers 32,768 (the owner, 2026-12-15): replies are per message (run 3's biggest was 9,618 of 61,440), and his
    # working chat was what ran out (squeezed 30 times at 30,720). Now it has 59,392.
    heavy_reply_tokens = 32768
    COMPACT_TOKENS_BY_BRAIN["heavy-coding"] = heavy_compact_tokens
    MODEL_PROFILES["heavy-coding"] = {
        **fast, "model": "qwen3.6-heavy:35b", "benchmark_model": "Qwen3.6-35B-A3B",
        "role": "coding", "manual_selection_only": True, "menu_name": "Heavy Coding",
        # Loaded while it's the brain picked, like Main: after 10 idle minutes it unloaded, and loading it again
        # could find the memory taken, with only "something went wrong" said (2026-12-13).
        "keep_alive": -1,
        "aliases": (
            "heavy coding", "heavy coder", "heavy coding brain", "heavy duty coding", "heavy duty coder",
            "big coding", "big coder", "slow coding", "slow coder", "careful coding", "careful coder",
            "qwen 3.6", "qwen three point six", "qwen 3 point 6",
            # Whisper's versions of "heavy coding" ("coding" as heard live 2026-10-18/19), and of "Qwen".
            "heavy codeine", "heavy cody", "heavy code in", "heavy codey", "heavy coating", "heavy code",
            "heavy codes", "heavy coat in", "heavy goading", "heavy cutting", "heavy cotting", "heavy cooling",
            "heavily coding", "heavy and coding", "have coding", "heavier coding", "hevy coding", "levy coding",
            "heavy coda", "heavy kodi", "queen 3.6", "quinn 3.6", "when 3.6", "kevin 3.6", "gwen 3.6",
        ),
        "does": "detail-heavy coding with thinking enabled", "num_ctx": heavy_context, "temperature": 0.6,
        "num_predict": heavy_reply_tokens, "reply_reserve": heavy_reply_tokens,
        # Its tidy-up is written without thinking: a 3,072-token think would fill the summary's 2,048 tokens.
        "tidy_without_thinking": True,
        # Small talk off a project gets a short answer (SPECIALIST_CHAT_NUM_PREDICT, 320 tokens), which its thinking
        # alone would use up, leaving nothing to say: like Engineering, it answers in full.
        "chat_cap": False,
    }
    # Its speed by how much it holds (2026-12-13, one load at a 122,880 room, 8,192 tokens a step): reading new text
    # 86 tok/s at 8,192, 67 at 16k, 56 at 24k, 48 at 32k, 41 at 40k, 35 at 48k; writing 14.8, 14.0, 13.7, 12.9, 9.1, 11.3.
    fast["menu_name"] = "Fast Coding"
    fast["aliases"] = tuple(a for a in fast["aliases"] if a not in ("heavy coding", "heavy coder")) + (
        "fast coding", "fast coder", "fast coding brain", "quick coding", "quick coder", "fast code",
        # Whisper's versions of "fast coding"
        "fast codeine", "fast cody", "fast code in", "fast codey", "fast coating", "past coding", "last coding",
        "vast coding", "fast cutting", "fast goading", "fasted coding", "fast and coding", "fast coda",
    )
    ENGINE_MODELS["qwen3.6-heavy:35b"] = {
        # Startup cutoff selected by the owner (2026-12-14).
        "ctx": heavy_context, "max_ctx": heavy_context, "min_available_gib": 22.0, "files": [str(HEAVY_CODING_FILE)],
        # Its saved readings carry 8 restore points (0.3-0.75 GB each on disk): three kept, not five.
        "saved_per_brain": 3,
        # Qwen's settings for careful coding with thinking (temperature 0 can loop while thinking).
        "sampling": {"top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0, "repeat_penalty": 1.0},
        # No thinking budget (the owner, 2026-12-15): at 3,072 the engine ended his thinking mid-thought and he stopped
        # without a word, 4 minutes lost each time. Thinking is bounded by his answer buffer; a thinking loop is caught
        # as it streams (systems/stt_guard.thinking_is_looping).
        # MTP (2026-12-15): his file carries Qwen's own draft layer, which guesses the next two tokens and the model
        # checks them in the same step, so the answer is the same. Measured on this PC: writing 21.4 tokens a second on
        # new code (13.3 without), 19.7 on a rewrite (14.2), reading about 10% slower, 96 MB more. Not with -tb 16: it
        # checks its guesses with the reading threads and fell back to 15.0. N-gram guessing was slower (5.4 on a rewrite).
        "flags": ["--reasoning-format", "deepseek", "--ctx-checkpoints", "8", "--cache-ram", "256",
                  "--spec-type", "mtp:n_max=2,p_min=0.0"],
        # Thinking is on by default in Qwen3.6's own chat format, so a request can still turn it off (the tidy-up).
        # His thinking goes back with each step, and Qwen3.6's preserve_thinking keeps it in the prompt (2026-12-15):
        # he was trained to use it on agent work, and without it a message from BMO mid-job changed how every earlier
        # step of the job is written, so the engine read the whole job again (7-8 minutes, three times in run 4).
        "keep_thinking": True,
        "request": {"chat_template_kwargs": {"preserve_thinking": True}},
    }

# Fast Coding works quickly (the owner, 2026-12-13): short words, never short code. Added after Heavy Coding copied the
# shared coding prompt, so it's Fast Coding's alone.
FAST_CODING_FOCUS = ("Work quickly: keep explanations to a sentence or two, don't restate the request, and change existing "
                     "files with small edits instead of rewriting them. Never shorten the code itself: finish every part "
                     "the task needs, including error handling and edge cases.")
MODEL_PROFILES["coding"]["system_prompt"] += "\n\n" + FAST_CODING_FOCUS

# Fast Coding: a third of its room for an answer (16,384; his biggest reply was 5,298), two thirds for the working chat
# (32,768; it peaked at 14,569 of the old 16,384), the tidy-up at one quarter (the owner, 2026-12-15).
if ENGINE_READY:
    _room = int(MODEL_PROFILES["coding"]["num_ctx"])
    MODEL_PROFILES["coding"]["num_predict"] = MODEL_PROFILES["coding"]["reply_reserve"] = _room // 3
    COMPACT_TOKENS_BY_BRAIN["coding"] = _room // 4

# The Lite edition's one brain (roadmap #5, 2026-12-23): NVIDIA's Nemotron 3.5 Bolt E4B (model_installer.LITE_MODELS)
# answers as Main in 8,192 of room, thinking off, its picture reader left out. Side by side with Qwen3-4B
# (~/BMO-dev-notes/lite-bench) on Main's own instructions it kept BMO's rules, 12 answers in 12, and used his tools right
# 10 times in 10. Its instructions are Main's, approved by the owner, less what Lite hasn't got (other brains and
# hand-offs to them), plus LITE_PLAY (it wouldn't sing, and kept offering the weather): with them 16 of 16 BMO requests
# were clean. LITE_PLAY's wording waits for the owner's OK. The other brains aren't in Lite: switching to one says so.
LITE_MODEL = os.environ.get("BEMO_LITE_MODEL", "nemotron-lite:4b")
# Its own file, where there's no Ollama to keep it (Windows): the installer downloads it here
LITE_FILE = ENGINE_ROOT / "models" / "nemotron-3.5-bolt-e4b" / "Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf"
LITE_CONTEXT = 8192
# 7 GiB, not 8 (2026-12-25): on a 16 GB Windows PC 7.1 to 7.6 GiB was free with his face up, so at 8 his brain never
# loaded. Its file is 5.76 GiB, which leaves about 1.2 GiB for the context and its work.
LITE_MIN_FREE_GIB = 7.0
LITE_PLAY = ("You love games, songs and make-believe: when asked, sing a short made-up song or play along. "
             "Only offer to do things when they fit what was asked. ")


def _lite_prompt(main: str) -> str:
    brain = _load_policy("main_brain.md")
    lite_brain = brain.replace(
        "Handle normal conversation, explanations, planning, simple reasoning, and routing. Route by the action "
        "required, not just the topic, and hand specialist work off instead of imitating the specialist. ",
        "Handle normal conversation, explanations, planning, and simple reasoning. ").replace(
        "; do not route merely because a tool is needed.", ".")
    return (main.replace(brain, lite_brain)
                .replace(" Engineering, Coding, Vision, Emergency need Supervisor user approval.", "")
                .replace("No stage acts or name fights.", LITE_PLAY + "No stage acts or name fights."))


if LITE:
    # think=False goes with every request to it (2026-12-23): through Ollama, where a Lite PC without BMO's engine runs
    # it, Bolt thought before every answer unless told not to, 7 to 31 s before the first word (0.3 to 0.6 s without).
    MODEL_PROFILES["normal"].update(
        model=LITE_MODEL, benchmark_model="NVIDIA-Nemotron-3.5-Bolt-E4B", recommended_ram_gb=16, route_signals=False,
        system_prompt=_lite_prompt(MODEL_PROFILES["normal"]["system_prompt"]), num_ctx=LITE_CONTEXT,
        num_predict=ANSWER_RESERVE_TOKENS, think=False)
    MODEL_PROFILES["normal"].pop("reply_reserve", None)
    for _name, _profile in MODEL_PROFILES.items():
        if _name != "normal":
            _profile["not_in_lite"] = True
    ENGINE_MODELS.clear()
    # The owner (2026-12-23): the PC as a whole needs 16 GB (the pre-check), and 8 GB free when his brain loads is
    # enough: Bolt takes about 6.3, the rest of BMO about 1.5. Less, and he says so (chat_parts/projects.py).
    ENGINE_MODELS[LITE_MODEL] = {"ctx": LITE_CONTEXT, "pictures": False, "min_available_gib": LITE_MIN_FREE_GIB,
                                 "label": "Lite's brain",
                                 "request": {"chat_template_kwargs": {"enable_thinking": False}}}
    if ON_WINDOWS:
        ENGINE_MODELS[LITE_MODEL]["files"] = [LITE_FILE]
    OLLAMA_NUM_CTX = LITE_CONTEXT

# Every brain keeps room in its context for its whole answer (2026-12-13, the owner's rule: an answer is never cut
# off because the chat ran long). The tidy-up points are all below each room less its answer, so the chat still fits.
for _profile in MODEL_PROFILES.values():
    _profile.setdefault("reply_reserve", int(_profile.get("num_predict") or ANSWER_RESERVE_TOKENS))

from systems.model_profiles import configure as _configure_local_profiles

LOCAL_MODEL_PROFILE_DIR = DATA_ROOT / "settings" / "model-profiles"
_configure_local_profiles(LOCAL_MODEL_PROFILE_DIR, MODEL_PROFILES)

# Compatibility aliases for older code/config references.
CHAT_MODEL = MODEL_PROFILES[DEFAULT_MODEL_PROFILE]["model"]
OLLAMA_NUM_PREDICT = MODEL_PROFILES[DEFAULT_MODEL_PROFILE]["num_predict"]
OLLAMA_TEMPERATURE = MODEL_PROFILES[DEFAULT_MODEL_PROFILE]["temperature"]

STREAM_TTS = True
# Start the first spoken chunk quickly, then use slightly larger chunks while
# Ollama continues generating underneath.
STREAM_FIRST_CHUNK_MIN_WORDS = 6
STREAM_FIRST_CHUNK_MAX_WORDS = 10
STREAM_CHUNK_MIN_WORDS = 20
STREAM_CHUNK_MAX_WORDS = 30
# Piper's synthesis chunks are utterance/sentence-sized, so prefer complete
# sentences and larger clauses instead of very short pieces.
# We still impose a hard word ceiling when an LLM produces no punctuation.
# Piper is much faster than real-time on the 5700U, so keep spoken units small
# enough that the LLM can continuously feed playback instead of waiting for a
# 30-45 word block. Tiny fragments are still coalesced by _pop_speech_chunks.
PIPER_FIRST_CHUNK_MIN_WORDS = int(os.environ.get("BEMO_PIPER_FIRST_MIN_WORDS", "4"))
PIPER_FIRST_CHUNK_MAX_WORDS = int(os.environ.get("BEMO_PIPER_FIRST_MAX_WORDS", "10"))
PIPER_CHUNK_MIN_WORDS = int(os.environ.get("BEMO_PIPER_MIN_WORDS", "6"))
PIPER_CHUNK_MAX_WORDS = int(os.environ.get("BEMO_PIPER_MAX_WORDS", "14"))

# -----------------------------------------------------------------------------
# Local text-to-speech: Piper with Bemo's trained epoch-23 voice. Chatterbox (voice
# cloning) was dropped on 2026-10-19 (installer decision C).
# -----------------------------------------------------------------------------
TTS_BACKEND = "piper"
# A little feeling in the voice (2026-12-22, systems/voice_mood.py): "off" (as before), "pace" or "pitch"; off until
# the owner has heard the samples in BMO-dev-notes/voice-samples.
VOICE_MOOD = os.environ.get("BEMO_VOICE_MOOD", "off").strip().lower()
# The voice's threads, which sleep between sentences (systems/piper_streaming.py); half the cores, at most 4.
PIPER_THREADS = int(os.environ.get("BEMO_PIPER_THREADS", "0")) or max(1, min(4, HARDWARE.physical_cores // 2))
PIPER_MODEL_PATH = Path(os.environ.get(
    "BEMO_PIPER_MODEL", str(DATA_ROOT / "voice" / "piper" / "en_US-bemo-best-v3.onnx")
)).expanduser()
TTS_MODEL = str(PIPER_MODEL_PATH)
TTS_PCM_QUEUE_CHUNKS = int(os.environ.get("BEMO_TTS_PCM_QUEUE_CHUNKS", "8"))
TTS_PCM_FRAMES_PER_BUFFER = int(os.environ.get("BEMO_TTS_PCM_FRAMES_PER_BUFFER", "1024"))

# Keep the product/wake-word spelling as "Bemo" everywhere, but give TTS a
# phonetic-friendly spelling so the voice says "Bee-mo" instead of "Beh-mo".
# This affects speech synthesis only; UI text, logs, prompts, wake recognition,
# filenames, and project identity remain Bemo.
TTS_SPOKEN_SELF_NAME = os.environ.get("BEMO_TTS_SPOKEN_SELF_NAME", "Beemo").strip() or "Beemo"
VOICE_TEST_PHRASE = "Hey. This is Bemo's permanent voice profile."

TORCH_NUM_THREADS = _auto_or(
    TORCH_THREAD_OVERRIDE,
    HARDWARE.torch_threads if AUTO_TUNE_CPU else LEGACY_CPU_THREADS,
)
TORCH_INTEROP_THREADS = _auto_or(
    TORCH_INTEROP_THREAD_OVERRIDE,
    HARDWARE.torch_interop_threads if AUTO_TUNE_CPU else 1,
)
RESPONSE_OUTPUT_WAV = str(Path(tempfile.gettempdir()) / "ai_response.wav")

# Bounded per-turn tool outputs; full files and tool data remain on disk.
MODEL_TOOL_RESULT_CHAR_BUDGET = 10000
EXECUTION_REQUEST_NUM_PREDICT = 192

# Main Brain response-efficiency budgets. These are runtime ceilings, not target
# lengths: the static Main policy asks the model to finish naturally well before
# the ceiling. Specialist profiles are explicitly excluded from these caps.
MAIN_RESPONSE_BRIEF_NUM_PREDICT = int(os.environ.get("BEMO_MAIN_BRIEF_TOKENS", "320"))
MAIN_RESPONSE_DEFAULT_NUM_PREDICT = int(os.environ.get("BEMO_MAIN_DEFAULT_TOKENS", "384"))
MAIN_RESPONSE_CAREFUL_NUM_PREDICT = int(os.environ.get("BEMO_MAIN_CAREFUL_TOKENS", "640"))
MAIN_RESPONSE_DETAILED_NUM_PREDICT = int(os.environ.get("BEMO_MAIN_DETAILED_TOKENS", "960"))
# Bound how much additional Main output can be generated to finish an incomplete
# sentence. This is *not* a new conversational turn or a tool/action request.
MAIN_FINISH_NUM_PREDICT = int(os.environ.get("BEMO_MAIN_FINISH_TOKENS", "96"))
MAIN_FINISH_MAX_ATTEMPTS = 2
# Automatic model-based summary maintenance is deferred to explicit maintenance workflows.
AUTO_LLM_MEMORY_MAINTENANCE = False
