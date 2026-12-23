"""The vision brain moves to Gemma 4 on BMO's own engine, and memos get small.en (2026-12-12, the owner's call).

A PC that updates from an older BMO has neither the engine (ik_llama.cpp, built on each PC for its own processor) nor
Gemma 4, and keeps InternVL (19 GB) in Ollama. Three downloads, run by BMO's downloader (systems/downloads.py) with
its progress, retries and resume, smallest first:
  1. small.en for memos (484 MB);
  2. Gemma 4 26B-A4B, Google's own 4-bit files (15.6 GB), checksum-checked;
  3. the engine, built from a fixed commit (needs cmake and the C++ tools: installer/apt-packages.txt).
Then BMO's service restarts once, while he's asleep, so the Supervisor runs the engine; and once Gemma has read a test
picture right, InternVL is removed. Nothing is removed before that: if anything fails, InternVL and Ollama stay.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from systems.quiet_failures import noted

ENGINE, VISION, MEMO = "engine", "vision-brain", "memo-hearing"
IK_REPO = "https://github.com/ikawrakow/ik_llama.cpp"
IK_COMMIT = "0af42f7cc83f972509574e6181d223cc08c5d83e"  # the one this PC was measured on (2026-12-10)
GEMMA_REPO = "https://huggingface.co/google/gemma-4-26B-A4B-it-qat-q4_0-gguf/resolve/main/"
GEMMA_FILES = {  # name: (bytes, sha256), as Hugging Face lists them
    "gemma-4-26B_q4_0-it.gguf": (14439363584, "3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d"),
    "gemma-4-26B-it-mmproj.gguf": (1194828160, "a359953a076b877db30c31dbbb4c6d93b4a6e017ee5db5784247e4d4c0dd4f3b")}
GEMMA_ALIAS = "gemma4-vision:26b"
OLD_VISION = ("internvl3.5-deep:30b", "hf.co/bartowski/OpenGVLab_InternVL3_5-30B-A3B-GGUF:Q4_K_M")
BUILD_TOOLS = ("git", "cmake", "make", "g++")
CHECK_NUMBER = "427"  # what the test picture says


def _config():
    import config
    return config


def engine_dir() -> Path:
    return Path(_config().ENGINE_ROOT) / "ik_llama.cpp"


def engine_binary() -> Path:
    return Path(_config().ENGINE_SERVERS["ik"])


def gemma_dir() -> Path:
    return Path(_config().GEMMA_VISION_FILES[0]).parent


def state_path() -> Path:
    return Path(_config().DATA_ROOT) / "install" / "vision-upgrade.json"


def load_state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(**fields) -> dict:
    data = load_state()
    data.update(fields, updated_at=time.time())
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return data


# --- small.en for memos ------------------------------------------------------------------------------

def memo_hearing_installed() -> bool:
    name = str(getattr(_config(), "MEMO_STT_MODEL", "") or "")
    if not name:
        return True
    try:
        from faster_whisper.utils import download_model
        download_model(name, local_files_only=True)
        return True
    except Exception:
        noted("vision_upgrade.memo_hearing_installed")
        return False


def install_memo_hearing() -> None:
    from faster_whisper.utils import download_model
    download_model(str(_config().MEMO_STT_MODEL))


# --- Gemma 4 -----------------------------------------------------------------------------------------

def gemma_installed() -> bool:
    """Both files whole: the right size, and their checksums checked once (EXPECTED.txt lists them as checked)."""
    folder = gemma_dir()
    try:
        checked = (folder / "EXPECTED.txt").read_text(encoding="utf-8")
    except OSError:
        return False
    for name, (size, sha) in GEMMA_FILES.items():
        path = folder / name
        if not path.is_file() or path.stat().st_size != size or sha not in checked:
            return False
    return True


def download_file(url: str, dest: Path, size: int, sha256: str, *, opener=urllib.request.urlopen,
                  chunk: int = 4 << 20) -> None:
    """One file to `dest`, carrying on from a partial `.part` after a restart, then checked against its checksum.
    A wrong checksum throws the part away, so the next try starts clean."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if have < size:
        headers = {"User-Agent": "BMO", **({"Range": f"bytes={have}-"} if have else {})}
        request = urllib.request.Request(url, headers=headers)
        with opener(request, timeout=60) as response:
            if have and getattr(response, "status", 206) != 206:
                have = 0  # the server sent the whole file: start over
            with open(part, "ab" if have else "wb") as out:
                while True:
                    block = response.read(chunk)
                    if not block:
                        break
                    out.write(block)
    if part.stat().st_size != size:
        raise RuntimeError(f"{dest.name} stopped at {part.stat().st_size} of {size} bytes")
    digest = hashlib.sha256()
    with open(part, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    if digest.hexdigest() != sha256:
        part.unlink()
        raise RuntimeError(f"{dest.name} didn't match its checksum, so it was thrown away")
    os.replace(part, dest)


def _sha256(path: Path, chunk: int = 4 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


# --- Heavy Coding (Qwen3.6-35B-A3B, 2026-12-13): fetched by an update on PCs with the memory to run it -------------
HEAVY_URL = ("https://huggingface.co/bartowski/Qwen_Qwen3.6-35B-A3B-GGUF/resolve/main/"
             "Qwen_Qwen3.6-35B-A3B-Q4_K_M.gguf")
HEAVY_SIZE, HEAVY_SHA = 22285080192, "b46fedd33e0bfb0cae308aa3c158d0a4b2c4a1d2185a1ed6f093cdaf39064772"
# Measured here: 22.5 GiB at its full room, beside the desktop and BMO. A PC with less than this in all never gets it.
HEAVY_MIN_RAM_GIB = 27.0


def heavy_coding_file() -> Path:
    return Path(_config().HEAVY_CODING_FILE)


def heavy_coding_wanted(total_gib=None) -> bool:
    """Only a PC with the memory to run it downloads it."""
    if total_gib is None:
        try:
            import psutil
            total_gib = psutil.virtual_memory().total / (1024 ** 3)
        except Exception:
            noted("vision_upgrade.heavy_coding_wanted")
            return False
    return float(total_gib) >= HEAVY_MIN_RAM_GIB


def heavy_coding_installed() -> bool:
    """The file whole, and its checksum checked once (written beside it)."""
    path = heavy_coding_file()
    try:
        checked = path.with_name(path.name + ".checked").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return path.is_file() and path.stat().st_size == HEAVY_SIZE and checked == HEAVY_SHA


def install_heavy_coding(opener=urllib.request.urlopen) -> None:
    """Downloaded, carrying on from a partial file; one already there is checked against its checksum first."""
    path = heavy_coding_file()
    if not (path.is_file() and path.stat().st_size == HEAVY_SIZE and _sha256(path) == HEAVY_SHA):
        if path.is_file():
            path.unlink()  # wrong: downloaded again
        download_file(HEAVY_URL, path, HEAVY_SIZE, HEAVY_SHA, opener=opener)
    path.with_name(path.name + ".checked").write_text(HEAVY_SHA + "\n", encoding="utf-8")


def install_gemma(opener=urllib.request.urlopen) -> None:
    """Each file downloaded, or, when one is already there, checked against its checksum first: only checked files
    are listed in EXPECTED.txt (review 2026-12-12: a wrong file of the right size was listed unchecked)."""
    folder = gemma_dir()
    for name, (size, sha) in sorted(GEMMA_FILES.items(), key=lambda item: item[1][0]):  # the small one first
        path = folder / name
        if path.is_file() and path.stat().st_size == size and _sha256(path) == sha:
            continue
        if path.is_file():
            path.unlink()  # wrong: downloaded again
        download_file(GEMMA_REPO + name, path, size, sha, opener=opener)
    listed = "".join(f"{name} {size} {sha}\n" for name, (size, sha) in GEMMA_FILES.items())
    (folder / "EXPECTED.txt").write_text(listed, encoding="utf-8")


# --- The engine --------------------------------------------------------------------------------------

def missing_build_tools(which=shutil.which) -> list[str]:
    return [tool for tool in BUILD_TOOLS if not which(tool)]


def engine_installed(run=subprocess.run) -> bool:
    """The engine binary is there and was built from IK_COMMIT (this PC's own build, from before this, counts when
    its checkout is at that commit)."""
    if not engine_binary().exists():
        return False
    marker = engine_dir() / "build" / ".bemo-commit"
    if marker.exists():
        return marker.read_text(encoding="utf-8").strip() == IK_COMMIT
    head = run(["git", "-C", str(engine_dir()), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return head.returncode == 0 and head.stdout.strip() == IK_COMMIT


def build_engine(run=subprocess.run, which=shutil.which, cores: int | None = None) -> None:
    """ik_llama.cpp at IK_COMMIT, built here for this processor (only llama-server). Raises with a plain reason."""
    missing = missing_build_tools(which)
    if missing:
        raise RuntimeError("building my engine needs " + ", ".join(missing) + ": in the Terminal, type "
                           "sudo apt install cmake build-essential")
    folder = engine_dir()
    folder.parent.mkdir(parents=True, exist_ok=True)

    def step(*argv, timeout=3600):
        done = run(list(argv), capture_output=True, text=True, timeout=timeout, check=False)
        if done.returncode != 0:
            raise RuntimeError(f"{argv[0]} {argv[1] if len(argv) > 1 else ''} failed: "
                               f"{(done.stderr or done.stdout or '').strip()[-300:]}")
        return done
    if not (folder / ".git").exists():
        step("git", "clone", "--filter=blob:none", "--no-checkout", IK_REPO, str(folder))
    have = run(["git", "-C", str(folder), "cat-file", "-t", IK_COMMIT], capture_output=True, text=True, timeout=60,
               check=False)
    if have.returncode != 0 or have.stdout.strip() != "commit":  # an older checkout: fetch it first
        step("git", "-C", str(folder), "fetch", "--filter=blob:none", "origin")
    step("git", "-C", str(folder), "checkout", "--quiet", "--detach", IK_COMMIT)
    build = folder / "build"
    step("cmake", "-S", str(folder), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release")
    step("cmake", "--build", str(build), "--config", "Release", "-j", str(cores or os.cpu_count() or 4),
         "--target", "llama-server", timeout=4 * 3600)
    step(str(engine_binary()), "--version", timeout=60)
    (build / ".bemo-commit").write_text(IK_COMMIT + "\n", encoding="utf-8")


# --- After the downloads -----------------------------------------------------------------------------

def pending() -> list[str]:
    """What this version still needs to download or build."""
    checks = {MEMO: memo_hearing_installed, VISION: gemma_installed, ENGINE: engine_installed}
    return [name for name, done in checks.items() if not done()]


def engine_answering(host: str | None = None) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host or _config().ENGINE_HOST}/api/version", timeout=3):
            return True
    except Exception:
        noted("vision_upgrade.engine_answering")
        return False


def restart_for_engine(bemo_running, run=subprocess.run, new_brain: bool = False) -> bool:
    """The engine is built but the Supervisor started without it (or `new_brain`: a brain BMO lists only when he
    starts came): restart BMO's service once, while he's asleep. True when the restart was asked for."""
    if not engine_installed() or (engine_answering() and not new_brain) or bemo_running():
        return False
    done = run(["systemctl", "--user", "--no-block", "restart", "bemo.service"], check=False)
    if getattr(done, "returncode", 1) != 0:
        return False  # tried again in a minute; the next login starts the engine anyway
    save_state(restarted_for_engine_at=time.time())
    return True


def test_picture() -> str:
    """A PNG with CHECK_NUMBER in big black digits on white, base64."""
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (480, 240), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 140)
    except OSError:
        font = ImageFont.load_default(size=140)
    draw.text((60, 40), CHECK_NUMBER, fill="black", font=font)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def gemma_reads_the_picture(post=None, host: str | None = None) -> tuple[bool, str]:
    """Gemma, on the engine, reads the test picture: (right, what it said)."""
    body = json.dumps({"model": GEMMA_ALIAS, "stream": False, "options": {"temperature": 0, "num_predict": 16},
                       "messages": [{"role": "user", "content": "What number is written in this picture? Answer with "
                                     "the number only, in digits.", "images": [test_picture()]}]}).encode("utf-8")
    if post is None:
        def post(data):
            request = urllib.request.Request(f"http://{host or _config().ENGINE_HOST}/api/chat", data=data,
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=900) as response:
                return json.loads(response.read().decode("utf-8"))
    answer = str(((post(body) or {}).get("message") or {}).get("content") or "").strip()
    right = numbers_said(answer) == [CHECK_NUMBER] and not re.search(r"\b(?:not|isn t|isn't|no)\b", answer.lower())
    return right, answer[:80]


_ONES = {word: n for n, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                          "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {word: 10 * n for n, word in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if n > 1}


def numbers_said(answer: str) -> list[str]:
    """The numbers in an answer, as digits: "427", "four hundred (and) twenty-seven", or read a digit at a time ("4 2 7",
    "four two seven"). Only one number that reads 427 passes the picture check; the owner didn't want Gemma failed for
    saying it in words (2026-12-12)."""
    numbers, current = [], None

    def close():
        nonlocal current
        if current is not None:
            numbers.append(current)
            current = None
    for word in re.findall(r"\d+|[a-z]+", str(answer or "").lower().replace(",", "")):
        if word.isdigit():
            close()
            numbers.append(int(word))
        elif word in _ONES or word in _TENS:
            value = _ONES.get(word, _TENS.get(word))
            after_hundreds = current is not None and current >= 100 and current % 100 == 0
            after_tens = current is not None and current >= 20 and current % 10 == 0 and value < 10
            if after_hundreds or after_tens:
                current += value  # "four hundred twenty", "twenty seven"
            else:
                close()
                current = value
        elif word == "hundred" and current is not None and current < 10:
            current *= 100
        elif word != "and":
            close()
    close()
    said = [str(n) for n in numbers]
    if len(said) > 1 and all(len(n) == 1 for n in said):  # read a digit at a time
        return ["".join(said)]
    return said


def old_vision_names(client) -> list[str] | None:
    """InternVL's names that Ollama still has; None when Ollama couldn't be asked."""
    try:
        listed = client.list()
    except Exception:
        noted("vision_upgrade.old_vision_names")
        return None
    models = listed.get("models", []) if isinstance(listed, dict) else getattr(listed, "models", None) or []
    names = {str((m.get("model") or m.get("name")) if isinstance(m, dict) else getattr(m, "model", "")) for m in models}
    return [name for name in OLD_VISION if name in names]


def remove_old_vision(client) -> list[str]:
    """InternVL out of Ollama and out of the install roster's record. Returns the names removed."""
    import model_installer
    removed = []
    for name in old_vision_names(client) or []:
        client.delete(name)
        removed.append(name)
    roster = model_installer._load_state()
    if roster.get("models", {}).pop(OLD_VISION[0], None) is not None:
        model_installer._save_state(roster)
    return removed


def switch_vision(bemo_running, client=None, post=None) -> str:
    """On a Supervisor running the engine, with Gemma here and InternVL still in Ollama, while BMO is asleep: Gemma
    reads the test picture, and only then is InternVL removed. A word for the log: done, nothing, waiting, failed."""
    state = load_state()
    if state.get("old_vision_removed_at") or not gemma_installed() or not engine_answering():
        return "nothing"
    if client is None:
        import ollama
        client = ollama.Client(host=_config().OLLAMA_URL)
    present = old_vision_names(client)
    if present is None:
        return "waiting"  # Ollama didn't answer: asked again later
    if not present:
        save_state(old_vision_removed_at=time.time(), removed=[])
        return "nothing"
    if bemo_running():
        return "waiting"
    if int(state.get("vision_check_failures", 0)) >= 3:
        return "failed"
    try:
        right, said = gemma_reads_the_picture(post)
    except Exception as exc:
        right, said = False, f"{type(exc).__name__}: {exc}"[:120]
    if not right:
        save_state(vision_check_failures=int(state.get("vision_check_failures", 0)) + 1, vision_check_said=said,
                   vision_check_failed=True)
        return "failed"
    removed = remove_old_vision(client)
    save_state(old_vision_removed_at=time.time(), removed=removed, vision_check_said=said, vision_check_failed=False)
    return "done"


def gemma_failed_its_check(data_root: Path) -> bool:
    """For config: Gemma read the test picture wrong and InternVL is still here, so InternVL stays the vision brain
    (review 2026-12-12: the files being there was enough to pick Gemma)."""
    try:
        state = json.loads((Path(data_root) / "install" / "vision-upgrade.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(state.get("vision_check_failed")) and not state.get("old_vision_removed_at")
