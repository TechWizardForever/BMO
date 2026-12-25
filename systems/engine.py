"""BMO's own engine layer (2026-12-10, the owner's call after the engine benchmark,
~/BMO-dev-notes/ENGINE_BENCHMARK_2026-12-10.md).

The rest of BMO talks to its brains in Ollama's language, as before. This answers on config.ENGINE_HOST in that
language and runs ik_llama.cpp's llama-server underneath, one brain at a time, all on this PC. Measured here against
Ollama: about twice as fast writing in a long chat, a brain loads in seconds instead of ~28 s, and a brain's read
chat is saved to disk when it unloads and put back when it loads again (0.3 s instead of reading it all again).

- Brains in config.ENGINE_MODELS run here. Their files are Ollama's own (found with /api/show) or listed in the spec.
- Anything else (downloads, a brain not listed) passes straight through to Ollama, which stays installed. Only one
  big brain is in memory at a time: loading one here unloads Ollama's, and the other way round.
- Ollama's options become the server's: num_predict, temperature, top_k, top_p, repeat_penalty, min_p, stop, seed.
  Images, tool calls and thinking are translated both ways. keep_alive works as in Ollama (0 unloads).
- Nothing BMO or the owner says is logged: only brains, token counts and times.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import http.server
import json
import logging
import os
from pathlib import Path
import re
import select
import selectors
import socket
import struct
import subprocess
import threading
import time
from urllib.parse import urlparse

import config
from systems import safe_files
from systems.quiet_failures import noted

LOG = logging.getLogger("bemo-engine")
_SAMPLING = ("temperature", "top_k", "top_p", "min_p", "repeat_penalty", "seed", "presence_penalty",
             "frequency_penalty")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def keep_alive_seconds(value, default: float) -> float:
    """Ollama's keep_alive in seconds: 300, "10m", "1h", "-1" or -1 (forever, given as -1), 0 (unload now)."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else -1.0
    text = str(value).strip().lower()
    for unit, scale in (("ms", 0.001), ("s", 1.0), ("m", 60.0), ("h", 3600.0)):
        if text.endswith(unit):
            try:
                number = float(text[:-len(unit)])
            except ValueError:
                break
            return number * scale if number >= 0 else -1.0
    try:
        number = float(text)
    except ValueError:
        return default
    return number if number >= 0 else -1.0


def _mime(image_b64: str) -> str:
    head = base64.b64decode(str(image_b64)[:32] + "=" * (-len(str(image_b64)[:32]) % 4), validate=False)
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


_HELP_CACHE: dict = {}
_MTP_CACHE: dict = {}


def _server_knows(server: str, flag: str) -> bool:
    """Whether this engine build lists flag in its --help (asked once per build)."""
    try:
        key = (str(server), Path(server).stat().st_mtime)
    except OSError:
        return False
    if key not in _HELP_CACHE:
        try:
            done = subprocess.run([str(server), "--help"], capture_output=True, text=True, timeout=30, check=False)
            _HELP_CACHE[key] = (done.stdout or "") + (done.stderr or "")
        except (OSError, subprocess.SubprocessError):
            _HELP_CACHE[key] = ""
    return flag in _HELP_CACHE[key]


def _has_mtp_layer(model_file) -> bool:
    """Whether a GGUF brain file carries a draft (MTP / nextn) layer: its nextn_predict_layers above 0."""
    try:
        path = Path(model_file)
        key = (str(path), path.stat().st_size)
    except (OSError, TypeError):
        return False
    if key not in _MTP_CACHE:
        found = False
        try:
            with path.open("rb") as handle:
                head = handle.read(32_000_000)  # the settings come before the weights
            at = head.find(b"nextn_predict_layers")
            if at >= 0:
                kind, value = struct.unpack_from("<II", head, at + len(b"nextn_predict_layers"))
                found = kind == 4 and value > 0  # 4: a 32-bit unsigned number
        except (OSError, struct.error):
            found = False
        _MTP_CACHE[key] = found
    return _MTP_CACHE[key]


def to_openai_messages(messages, keep_thinking: bool = False) -> list[dict]:
    """Ollama's chat messages as the server's: pictures as data URLs, tool calls with ids, tool answers matched. With
    keep_thinking, an answer's thinking goes back with it (Qwen3.6's preserve_thinking, 2026-12-15): the brain sees why
    it took each step, and the prompt matches what it wrote, so the engine doesn't read its last step again."""
    out, waiting = [], []
    for i, message in enumerate(messages or []):
        role = str(message.get("role") or "user")
        content = message.get("content") or ""
        item: dict = {"role": role}
        images = message.get("images") or []
        if images:
            item["content"] = ([{"type": "text", "text": content}] if content else []) + [
                {"type": "image_url", "image_url": {"url": f"data:{_mime(image)};base64,{image}"}} for image in images]
        else:
            item["content"] = content
        if keep_thinking and role == "assistant" and message.get("thinking"):
            item["reasoning_content"] = str(message["thinking"])
        if role == "assistant" and message.get("tool_calls"):
            calls = []
            for k, call in enumerate(message["tool_calls"]):
                function = call.get("function") or {}
                arguments = function.get("arguments", {})
                call_id = f"call_{i}_{k}"
                waiting.append(call_id)
                calls.append({"id": call_id, "type": "function", "function": {
                    "name": function.get("name", ""),
                    "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments)}})
            item["tool_calls"] = calls
        if role == "tool":
            item["tool_call_id"] = waiting.pop(0) if waiting else f"call_{i}"
            if message.get("tool_name"):
                item["name"] = message["tool_name"]
        out.append(item)
    return out


def parse_parameters(text: str) -> dict:
    """An Ollama Modelfile's PARAMETER lines (from /api/show) as sampling defaults; stop words are left to the chat
    format the server reads from the brain's file."""
    found: dict = {}
    for line in str(text or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2 or parts[0] not in _SAMPLING:
            continue
        try:
            value = float(parts[1].strip().strip('"'))
        except ValueError:
            continue
        found[parts[0]] = int(value) if parts[0] in ("top_k", "seed") else value
    return found


def to_openai_body(body: dict, defaults: dict, extra: dict | None = None, *, keep_thinking: bool = False) -> dict:
    options = dict(defaults)
    options.update({k: v for k, v in (body.get("options") or {}).items() if v is not None})
    out = {"messages": to_openai_messages(body.get("messages"), keep_thinking), "stream": bool(body.get("stream", True)),
           "cache_prompt": True}
    if body.get("stream", True):
        out["stream_options"] = {"include_usage": True}
    predict = options.get("num_predict")
    if predict is not None and int(predict) > 0:
        out["max_tokens"] = int(predict)
    for key in _SAMPLING:
        if key in options:
            out[key] = options[key]
    if options.get("stop"):
        out["stop"] = options["stop"]
    if body.get("tools"):
        out["tools"] = body["tools"]
    if body.get("think") is not None:
        out["chat_template_kwargs"] = {"enable_thinking": bool(body["think"])}
    extra = dict(extra or {})
    if isinstance(extra.get("chat_template_kwargs"), dict):  # added to the request's own, not in place of them
        extra["chat_template_kwargs"] = {**out.get("chat_template_kwargs", {}), **extra["chat_template_kwargs"]}
    out.update(extra)
    return out


def _tool_calls_out(calls) -> list[dict]:
    out = []
    for call in calls or []:
        function = call.get("function") or {}
        name = function.get("name")
        arguments = function.get("arguments", {})
        if not name:
            continue
        if isinstance(arguments, str):
            try:
                # strict=False: a file's lines inside a string, written with real line breaks, still read (2026-12-15)
                arguments = json.loads(arguments, strict=False) if arguments.strip() else {}
            except ValueError:
                # Passed on marked, so BMO can say so (2026-12-16): dropped, the call vanished and the brain heard
                # nothing back about it.
                LOG.warning("ENGINE a %s call's arguments weren't readable (%d characters)", name, len(arguments))
                arguments = {"__unreadable__": len(arguments)}
        if isinstance(arguments, dict):
            out.append({"function": {"name": name, "arguments": arguments}})
    return out


def _stats(usage: dict, timings: dict, finish: str | None, started: float, load_seconds: float) -> dict:
    prompt = usage.get("prompt_tokens")
    if prompt is None:
        prompt = int(timings.get("prompt_n") or 0) + int(timings.get("cache_n") or 0)
    written = usage.get("completion_tokens")
    if written is None:
        written = int(timings.get("predicted_n") or 0)
    stats = {"done": True, "done_reason": "length" if finish == "length" else "stop",
             "total_duration": int((time.monotonic() - started) * 1e9), "load_duration": int(load_seconds * 1e9),
             "prompt_eval_count": int(prompt or 0), "prompt_eval_duration": int(float(timings.get("prompt_ms") or 0) * 1e6),
             "eval_count": int(written or 0), "eval_duration": int(float(timings.get("predicted_ms") or 0) * 1e6)}
    # How much of the prompt was read only this time (the rest came from what the engine already had): the log's
    # cached_tokens, so a long read again shows (2026-12-15).
    if timings.get("prompt_n") is not None and prompt:
        stats["prompt_eval_cached_count"] = max(0, int(prompt) - int(timings.get("prompt_n") or 0))
    return stats


def _log_reading(model: str, stats: dict, timings: dict) -> None:
    """How much of a request the engine read fresh and how many MTP guesses it kept (2026-12-16): the client BMO reads
    answers with drops fields it doesn't know, so BMO's own log never had these. Counts only, never words."""
    total = int(stats.get("prompt_eval_count") or 0)
    if not total or timings.get("prompt_n") is None:
        return
    drafted, kept = timings.get("draft_n"), timings.get("draft_n_accepted")
    LOG.info("ENGINE %s read %d new of %d tokens%s", model, int(timings.get("prompt_n") or 0), total,
             f"; MTP kept {kept} of {drafted} guesses" if drafted else "")


def chain_of(body: dict) -> list[str]:
    """A fingerprint of each step of a request's prompt (instructions and tools first, then each message), so a saved
    chat can be matched to a new request without keeping any of its words."""
    head = hashlib.sha256(json.dumps({"tools": body.get("tools") or [], "think": body.get("think")},
                                     sort_keys=True, default=str).encode()).hexdigest()
    chain, previous = [], head
    for message in body.get("messages") or []:
        previous = hashlib.sha256((previous + json.dumps(message, sort_keys=True, default=str)).encode()).hexdigest()
        chain.append(previous)
    return chain


def _common(a: list[str], b: list[str]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


class EngineError(RuntimeError):
    pass


class EngineUnavailable(EngineError):
    """Neither backend may start an inference request at this time."""


class _Loaded:
    def __init__(self, model: str, spec: dict, ctx: int, port: int, proc: subprocess.Popen, files: dict,
                 load_seconds: float):
        self.model, self.spec, self.ctx, self.port, self.proc, self.files = model, spec, ctx, port, proc, files
        self.load_seconds = load_seconds
        self.loaded_at = time.monotonic()
        self.expires_at: float | None = None
        self.chain: list[str] = []  # the prompt the server holds, as fingerprints
        self.tokens = 0  # and how many tokens it is
        self.fresh = True  # nothing read yet: a saved chat may be put back
        self.saveable = True  # what it holds may be saved as a reading (not one a stopped reply left)


class Engine:
    """Runs one brain at a time in llama-server, and talks to Ollama for everything else."""

    def __init__(self, *, models: dict | None = None, servers: dict | None = None, ollama_url: str | None = None,
                 saved_dir: Path | None = None, saved_per_brain: int | None = None, threads: int | None = None,
                 server_flags: list | None = None, default_keep_alive=None, start_timeout: float = 600.0):
        self.models = dict(config.ENGINE_MODELS if models is None else models)
        self.servers = dict(config.ENGINE_SERVERS if servers is None else servers)
        # the server a brain runs on when its spec doesn't say: ik_llama.cpp here, upstream llama.cpp on Windows
        self.default_server = config.ENGINE if config.ENGINE in self.servers else next(iter(self.servers), "ik")
        self.ollama = urlparse(ollama_url or config.OLLAMA_URL)
        self.saved_dir = Path(saved_dir or config.ENGINE_SAVED_CHATS_DIR)
        self.saved_per_brain = int(config.ENGINE_SAVED_CHATS_PER_BRAIN if saved_per_brain is None else saved_per_brain)
        self.threads = int(threads or config.OLLAMA_NUM_THREAD)
        self.server_flags = list(config.ENGINE_SERVER_FLAGS if server_flags is None else server_flags)
        self.default_keep_alive = keep_alive_seconds(
            config.OLLAMA_KEEP_ALIVE if default_keep_alive is None else default_keep_alive, 600.0)
        self.start_timeout = float(start_timeout)
        self.lock = threading.RLock()
        self.idle = threading.Condition(self.lock)
        self.busy = 0
        self.loaded: _Loaded | None = None
        self._files_cache: dict[str, dict] = {}
        self._stop = threading.Event()
        self._reaper = threading.Thread(target=self._reap, name="bemo-engine-reaper", daemon=True)
        self._reaper.start()

    # ---- which brains run here ------------------------------------------------------------------------------
    def managed(self, model) -> dict | None:
        name = str(model or "")
        spec = self.models.get(name) or self.models.get(name.removesuffix(":latest"))
        if spec is None or not Path(self.servers.get(spec.get("server", self.default_server), "")).exists():
            return None
        return spec

    def _files(self, model: str, spec: dict) -> dict:
        """The brain's file, its picture reader if it has one, and its sampling defaults."""
        if model in self._files_cache:
            return self._files_cache[model]
        if spec.get("files"):
            paths = [Path(p) for p in spec["files"]]
            found = {"model": paths[0], "mmproj": paths[1] if len(paths) > 1 else None, "defaults": {}}
        else:
            found = self._ollama_files(model)
        found["defaults"] = {**found["defaults"], **(spec.get("sampling") or {})}
        for key in ("model", "mmproj"):
            if found[key] is not None and not found[key].exists():
                raise EngineError(f"The file for {model} is missing: {found[key]}")
        self._files_cache[model] = found
        return found

    def _ollama_files(self, model: str) -> dict:
        """Where Ollama keeps a brain's file (and picture reader) and its sampling defaults. Remembered on disk, so a
        brain still loads while Ollama is restarting (2026-12-10: it was, once, and the engine had no answer)."""
        memo = self.saved_dir.parent / "brain-files.json"
        try:
            known = json.loads(memo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        try:
            shown = self._ollama_json("POST", "/api/show", {"model": model})
        except (OSError, EngineError, ValueError):
            shown = None
        if shown is not None:
            froms = [line.split(None, 1)[1].strip() for line in str(shown.get("modelfile", "")).splitlines()
                     if line.startswith("FROM ") and len(line.split(None, 1)) == 2]
            if froms:
                known[model] = {"files": froms, "defaults": parse_parameters(shown.get("parameters", ""))}
                try:
                    memo.parent.mkdir(parents=True, exist_ok=True)
                    safe_files.write_text(memo, json.dumps(known, indent=1))
                except OSError:
                    pass
        entry = known.get(model)
        if not entry:
            raise EngineError(f"BMO doesn't know where {model}'s file is, and Ollama isn't answering")
        files = [Path(f) for f in entry["files"]]
        return {"model": files[0], "mmproj": files[1] if len(files) > 1 else None,
                "defaults": dict(entry.get("defaults") or {})}

    # ---- Ollama, for everything else --------------------------------------------------------------------------
    def _ollama_conn(self, timeout=3600):
        return http.client.HTTPConnection(self.ollama.hostname or "127.0.0.1", self.ollama.port or 11434,
                                          timeout=timeout)

    def _ollama_json(self, method: str, path: str, body: dict | None = None, timeout: float = 60) -> dict:
        conn = self._ollama_conn(timeout)
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None,
                         headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            data = response.read()
            if response.status >= 400:
                raise EngineError(f"Ollama {path}: {response.status}")
            return json.loads(data or b"{}")
        finally:
            conn.close()

    def ollama_loaded(self, *, required: bool = False) -> list[str]:
        try:
            return [m.get("name") or m.get("model") for m in self._ollama_json("GET", "/api/ps").get("models", [])]
        except Exception as exc:
            if required:
                raise EngineUnavailable("Could not verify that Ollama finished unloading the previous brain.") from exc
            return []

    def _unload_ollama(self, keep: str | None = None) -> None:
        """Free other Ollama models before either backend starts a new one."""
        def other_models(*, required=False):
            return [name for name in self.ollama_loaded(required=required) if name and
                    (keep is None or name.removesuffix(":latest") != keep.removesuffix(":latest"))]

        names = other_models()
        if not names:
            return
        for name in names:
            try:
                self._ollama_json("POST", "/api/generate", {"model": name, "keep_alive": 0})
            except Exception:
                LOG.warning("Could not ask Ollama to unload %s", name)
        deadline = time.monotonic() + 30
        while other_models(required=True):
            if time.monotonic() >= deadline:
                raise EngineUnavailable("Ollama is still unloading the previous brain.")
            time.sleep(0.25)

    # ---- loading and unloading --------------------------------------------------------------------------------
    def ensure(self, model: str, ctx: int = 0) -> _Loaded:
        """The brain loaded here (with at least `ctx`), loading it and unloading any other first."""
        spec = self.managed(model)
        if spec is None:
            raise EngineError(f"{model} doesn't run here")
        want = max(int(spec.get("ctx") or 0), int(ctx or 0), 2048)
        if spec.get("max_ctx") and want > spec["max_ctx"]:
            raise EngineUnavailable(f"{model} supports up to {spec['max_ctx']} tokens in this configuration.")
        with self.idle:
            self._wait_idle()
            current = self.loaded
            if current and current.model == model and current.ctx >= want and current.proc.poll() is None:
                return current
            previous = (self.loaded.model, self.loaded.ctx) if self.loaded and self.loaded.model != model else None
            if self.loaded:
                self._unload_locked("another brain" if self.loaded.model != model else "more room")
            self._unload_ollama()
            if spec.get("min_available_gib"):
                from hardware import available_ram_gb
                required = spec["min_available_gib"]
                available = available_ram_gb()
                if 0 < required - available <= 1.5 and available > 0:
                    # The previous brain has exited. Give Linux a moment to reclaim its memory
                    # before suggesting that the owner close another app.
                    for _ in range(8):
                        time.sleep(0.25)
                        available = available_ram_gb()
                        if available >= required or available <= 0:
                            break
                if available < required:
                    if available > 0:
                        reading = f"{available:.3f}".rstrip("0").rstrip(".")
                        if "." not in reading:
                            reading += ".0"
                        detail = f"{reading} GiB is available"
                    else:
                        detail = "the RAM reading is unavailable"
                    self._reload_after_refusal(previous)
                    name = spec.get("label", "Heavy Coding")  # Lite's brain says its own name (2026-12-23)
                    raise EngineUnavailable(f"{name} needs {required:g} GiB available before loading; {detail}.")
            try:
                self.loaded = self._start(model, spec, want)
            except EngineError:
                # A brain that won't start (it crashed, or never answered) leaves the one before it, as a refusal for
                # memory does (2026-12-15: it left no brain until the next request loaded one).
                self._reload_after_refusal(previous)
                raise
            return self.loaded

    def _reload_after_refusal(self, previous) -> None:
        """The brain that was loaded comes back when the one asked for can't load (2026-12-13: a refused Heavy Coding
        left no brain at all, and the next request waited for one). Its saved reading is put back as it loads."""
        if not previous:
            return
        model, ctx = previous
        spec = self.managed(model)
        if spec is None:
            return
        try:
            self.loaded = self._start(model, spec, ctx)
        except Exception as exc:
            LOG.warning("ENGINE couldn't load %s again after the refusal: %s", model, type(exc).__name__)

    def _flags_this_pc_can_use(self, server: str, flags: list[str], model_file) -> list[str]:
        """A brain's flags without the speculative ones this PC can't use (2026-12-15): an older engine build that
        doesn't know --spec-type wouldn't start the brain at all, and MTP needs the draft layer in the brain's file.
        Without them the brain runs as before, only without the faster writing."""
        out, i = [], 0
        while i < len(flags):
            if flags[i] == "--spec-type" and i + 1 < len(flags):
                value = flags[i + 1]
                if _server_knows(server, "--spec-type") and (not value.startswith("mtp") or _has_mtp_layer(model_file)):
                    out += flags[i:i + 2]
                else:
                    LOG.info("ENGINE leaves out --spec-type %s: this engine build or brain file can't use it", value)
                i += 2
                continue
            out.append(flags[i])
            i += 1
        return out

    def _start(self, model: str, spec: dict, ctx: int) -> _Loaded:
        files = self._files(model, spec)
        port = _free_port()  # a new port each time: ik_llama.cpp can't reuse one for a minute after closing it
        self.saved_dir.mkdir(parents=True, exist_ok=True)
        command = [str(self.servers[spec.get("server", self.default_server)]), "--host", "127.0.0.1", "--port", str(port),
                   "-m", str(files["model"]), "-c", str(ctx), "-t", str(self.threads), *self.server_flags,
                   "--slot-save-path", str(self.saved_dir)]
        if files["mmproj"] is not None and spec.get("pictures", True):  # Lite's brain leaves its own out (1 GB)
            command += ["--mmproj", str(files["mmproj"])]
        command += self._flags_this_pc_can_use(command[0], [str(flag) for flag in spec.get("flags", [])], files["model"])
        started = time.monotonic()
        # Its own output stays out of BMO's logs (the server can print what it reads), and it runs in BMO's private
        # data folder, so nothing it writes lands beside BMO's code.
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True, cwd=str(self.saved_dir.parent))
        if os.name == "nt":   # it ends with what it answers for, a crash of it too (2026-12-24)
            from systems import windows_jobs
            windows_jobs.end_with_me(proc.pid)
        while time.monotonic() - started < self.start_timeout:
            if proc.poll() is not None:
                raise EngineError(f"{model} didn't start (the server stopped with code {proc.returncode})")
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request("GET", "/health")
                ready = conn.getresponse().status == 200
                conn.close()
                if ready:
                    break
            except OSError:
                pass
            time.sleep(0.25)
        else:
            self._kill(proc)
            raise EngineError(f"{model} didn't start in {self.start_timeout:.0f} s")
        seconds = time.monotonic() - started
        LOG.info("ENGINE loaded %s (%d tokens of room) in %.1fs", model, ctx, seconds)
        return _Loaded(model, spec, ctx, port, proc, files, seconds)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)

    def unload(self, model: str | None = None, reason: str = "asked") -> bool:
        with self.idle:
            self._wait_idle()
            if not self.loaded or (model and self.loaded.model != model):
                return False
            self._unload_locked(reason)
            return True

    def _unload_locked(self, reason: str) -> None:
        loaded = self.loaded
        if loaded is None:
            return
        if not self.busy and loaded.proc.poll() is None and loaded.chain and getattr(loaded, "saveable", True):
            self._save(loaded)
            self._prune(loaded.model)
        self._kill(loaded.proc)
        self.loaded = None
        LOG.info("ENGINE unloaded %s (%s)", loaded.model, reason)

    def close(self) -> None:
        self._stop.set()
        with self.idle:
            self.idle.notify_all()
            if self.loaded:
                self._unload_locked("BMO stopped")

    def _reap(self) -> None:
        while not self._stop.wait(2.0):
            with self.lock:
                loaded = self.loaded
                if loaded and loaded.proc.poll() is not None:
                    LOG.warning("ENGINE %s stopped by itself (code %s)", loaded.model, loaded.proc.returncode)
                    self.loaded = None
                elif (loaded and not self.busy and loaded.expires_at is not None
                      and time.monotonic() >= loaded.expires_at):
                    self._unload_locked("kept long enough")

    # ---- saved chats ------------------------------------------------------------------------------------------
    def _slug(self, model: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")

    def _save(self, loaded: _Loaded) -> None:
        """The prompt the brain has read, saved to disk, so it needn't read it again when it next loads."""
        name = f"{self._slug(loaded.model)}-{loaded.chain[-1][:16]}.bin"
        try:
            started = time.monotonic()
            reply = self._server_json(loaded, "POST", "/slots/0?action=save", {"filename": name}, timeout=120)
            tokens = int(reply.get("n_saved") or 0)
            if tokens < int(getattr(config, "ENGINE_SAVE_MIN_TOKENS", 256)):  # a few words: quicker to read again
                self._remove_saved(self.saved_dir / name)
                return
            safe_files.write_text(self.saved_dir / (name + ".json"), json.dumps(
                {"model": loaded.model, "chain": loaded.chain, "tokens": tokens, "saved_at": _now()}))
            for part in self.saved_dir.glob(name + "*"):  # ik_llama.cpp adds .tokens.json and .checkpoints: the chat too
                os.chmod(part, 0o600)
            LOG.info("ENGINE saved %s's read chat: %d tokens in %.2fs", loaded.model, tokens, time.monotonic() - started)
        except Exception as exc:
            LOG.warning("ENGINE couldn't save %s's read chat: %s", loaded.model, type(exc).__name__)
            return

    def _saved(self, model: str) -> list[tuple[Path, dict]]:
        found = []
        for side in self.saved_dir.glob(f"{self._slug(model)}-*.bin.json"):
            try:
                meta = json.loads(side.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if (isinstance(meta, dict) and meta.get("model") == model and isinstance(meta.get("chain"), list)
                    and isinstance(meta.get("saved_at"), str) and side.with_suffix("").is_file()):
                found.append((side.with_suffix(""), meta))
        return sorted(found, key=lambda item: item[1].get("saved_at", ""), reverse=True)

    def _prune(self, model: str) -> None:
        """Only the newest few saved chats per brain are kept (they're BMO's own working files, 0.05 MB a token)."""
        try:
            keep = int((self.models.get(model) or {}).get("saved_per_brain") or self.saved_per_brain)
            for path, _meta in self._saved(model)[keep:]:
                self._remove_saved(path)
        except OSError as exc:
            LOG.warning("ENGINE couldn't prune %s's saved chats: %s", model, type(exc).__name__)

    @staticmethod
    def _remove_saved(path: Path) -> None:
        """A saved chat and every file beside it that's part of it (.json here; .tokens.json, .checkpoints from
        ik_llama.cpp)."""
        for part in list(path.parent.glob(path.name + "*")):
            try:
                part.unlink()
            except FileNotFoundError:
                pass

    def _restore(self, loaded: _Loaded, chain: list[str], live_prefix: int = 0) -> None:
        best, best_n = None, live_prefix
        for path, meta in self._saved(loaded.model):
            n = _common(chain, meta.get("chain") or [])
            if n > best_n:
                best, best_n = (path, meta), n
        if best is None:
            return
        try:
            started = time.monotonic()
            reply = self._server_json(loaded, "POST", "/slots/0?action=restore", {"filename": best[0].name},
                                      timeout=120)
            LOG.info("ENGINE put back %s's saved chat: %s tokens in %.2fs (%d of %d steps match)", loaded.model,
                     reply.get("n_restored"), time.monotonic() - started, best_n, len(chain))
        except Exception as exc:
            LOG.warning("ENGINE couldn't put back %s's saved chat: %s", loaded.model, type(exc).__name__)

    def _server_json(self, loaded: _Loaded, method: str, path: str, body: dict | None = None, timeout=60) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", loaded.port, timeout=timeout)
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None,
                         headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status >= 400:
                raise EngineError(f"slot request failed ({response.status})")
            return json.loads(response.read() or b"{}")
        finally:
            conn.close()

    # ---- a request --------------------------------------------------------------------------------------------
    def _wait_idle(self) -> None:
        self.idle.wait_for(lambda: not self.busy or self._stop.is_set())
        if self._stop.is_set():
            raise EngineUnavailable("BMO's engine is stopping.")

    @contextmanager
    def ollama_turn(self, model: str, *, unload_only: bool = False):
        """Hold the same reservation as an ik request while Ollama answers or unloads."""
        with self.idle:
            self._wait_idle()
            if not unload_only:
                self._unload_locked("an Ollama brain")
                self._unload_ollama(keep=model)
            self.busy += 1
        try:
            yield
        finally:
            with self.idle:
                self.busy -= 1
                self.idle.notify_all()

    def begin(self, model: str, body: dict) -> _Loaded:
        """The brain ready for this request (loaded, its saved chat put back if it just loaded), counted as busy."""
        ctx = int((body.get("options") or {}).get("num_ctx") or 0)
        chain = chain_of(body)
        # The server has one slot. Saving or restoring it must wait for the previous request to finish.
        with self.idle:
            loaded = self.ensure(model, ctx)
            shared = _common(chain, loaded.chain)
            if loaded.fresh:
                self._restore(loaded, chain)
                loaded.fresh = False
            elif shared < len(loaded.chain):
                if loaded.tokens >= int(config.ENGINE_SAVE_MIN_TOKENS):
                    self._save(loaded)
                # Coming back to another project or from a short probe on the same brain.
                # Keep the live slot whenever it already matches at least as far.
                self._restore(loaded, chain, live_prefix=shared)
                # The saved project we came back for may be the oldest one at the eviction boundary.
                self._prune(model)
            self.busy += 1
        return loaded

    def end(self, loaded: _Loaded, body: dict, completed: bool, tokens: int = 0, read_all: bool = False) -> None:
        keep = keep_alive_seconds(body.get("keep_alive"), self.default_keep_alive)
        with self.lock:
            self.busy = max(0, self.busy - 1)
            if completed:
                loaded.chain = chain_of(body)
                loaded.tokens = int(tokens or 0)
                loaded.saveable = True
            elif read_all:
                # Stopped while writing (2026-12-16: a thinking loop caught, or Esc): it had read this whole prompt, so the
                # next request goes on from that reading. Marked fresh, an older saved chat was put back (5 of 46 steps
                # matched) and 13,869 tokens were read again, 4 minutes. Never saved to disk as a reading, though.
                loaded.chain, loaded.tokens, loaded.saveable = chain_of(body), 0, False
            else:
                # An interrupted decode may already have replaced the slot with part of a different prompt.
                loaded.chain, loaded.tokens, loaded.fresh = [], 0, True
            loaded.expires_at = None if keep < 0 else time.monotonic() + keep
            self.idle.notify_all()


class _Handler(http.server.BaseHTTPRequestHandler):
    engine: Engine
    protocol_version = "HTTP/1.0"  # a streamed answer ends when the connection closes, as BMO reads it

    def log_message(self, format, *args):  # noqa: A002 - no request lines (or words) in the logs
        return

    # ---- plumbing ---------------------------------------------------------------------------------------------
    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _send_json(self, data: dict, status: int = 200) -> None:
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _proxy(self, method: str, raw: bytes | None) -> None:
        """Straight through to Ollama, streamed."""
        conn = self.engine._ollama_conn()
        try:
            headers = {"Content-Type": self.headers.get("Content-Type", "application/json")}
            conn.request(method, self.path, body=raw, headers=headers)
            response = conn.getresponse()
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            self.end_headers()
            while True:
                chunk = response.read1(65536) if hasattr(response, "read1") else response.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError as exc:
            try:
                self._send_json({"error": f"Ollama isn't answering: {type(exc).__name__}"}, 502)
            except OSError:
                pass
        finally:
            conn.close()

    # ---- routes -----------------------------------------------------------------------------------------------
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/api/ps"):
            return self._ps()
        if self.path.startswith("/api/tags"):
            return self._tags()
        return self._proxy("GET", None)

    def do_HEAD(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()

    def do_DELETE(self):  # noqa: N802
        return self._proxy("DELETE", self._body())

    def do_POST(self):  # noqa: N802
        try:
            return self._post()
        except (BrokenPipeError, ConnectionResetError):
            return None
        except EngineUnavailable as exc:
            return self._send_json({"error": str(exc)}, 503)
        except Exception as exc:  # an error answer, never a dropped connection (and never the request's words)
            LOG.exception("ENGINE request failed: %s", type(exc).__name__)
            try:
                self._send_json({"error": f"BMO's engine couldn't answer: {type(exc).__name__}"}, 500)
            except OSError:
                pass
            return None

    def _post(self):
        raw = self._body()
        path = self.path.split("?", 1)[0]
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        model = body.get("model") or body.get("name")
        if path in ("/api/chat", "/api/generate", "/api/show") and self.engine.managed(model) is None:
            if path == "/api/show":
                return self._proxy("POST", raw)
            unload_only = (not any(body.get(key) for key in ("messages", "prompt", "images"))
                           and keep_alive_seconds(body.get("keep_alive"), self.engine.default_keep_alive) == 0)
            with self.engine.ollama_turn(model, unload_only=unload_only):
                return self._proxy("POST", raw)
        if path == "/api/show":
            return self._show(model)
        if path == "/api/chat":
            return self._chat(model, body)
        if path == "/api/generate":
            return self._generate(model, body)
        return self._proxy("POST", raw)

    def _ps(self):
        models = []
        loaded = self.engine.loaded
        if loaded:
            expires = (datetime.now(timezone.utc) + timedelta(seconds=loaded.expires_at - time.monotonic())
                       if loaded.expires_at else datetime.now(timezone.utc) + timedelta(days=3650))
            models.append({"name": loaded.model, "model": loaded.model, "size": loaded.files["model"].stat().st_size,
                           "digest": "", "details": {"format": "gguf"}, "expires_at": expires.isoformat(),
                           "size_vram": 0, "context_length": loaded.ctx})
        try:
            models += self.engine._ollama_json("GET", "/api/ps").get("models", [])
        except Exception:
            noted("engine._ps")
            pass
        self._send_json({"models": models})

    def _tags(self):
        try:
            tags = self.engine._ollama_json("GET", "/api/tags")
        except Exception:
            noted("engine._tags")
            tags = {"models": []}
        names = {m.get("name") for m in tags.get("models", [])}
        for name, spec in self.engine.models.items():
            if name not in names and spec.get("files") and self.engine.managed(name):
                path = Path(spec["files"][0])
                tags.setdefault("models", []).append({"name": name, "model": name, "modified_at": _now(),
                                                      "size": path.stat().st_size, "digest": "", "details": {}})
        self._send_json(tags)

    def _show(self, model):
        spec = self.engine.managed(model)
        if not spec.get("files"):
            return self._proxy("POST", json.dumps({"model": model}).encode())
        files = spec["files"]
        self._send_json({"modelfile": "\n".join(f"FROM {f}" for f in files), "parameters": "", "template": "",
                         "details": {"format": "gguf"}, "model_info": {},
                         "capabilities": ["completion"] + (["vision"] if len(files) > 1 else [])})

    def _load_or_unload(self, model, body, *, generate: bool):
        keep = keep_alive_seconds(body.get("keep_alive"), self.engine.default_keep_alive)
        if keep == 0:
            self.engine.unload(model, reason="asked")
            reason = "unload"
        else:
            loaded = self.engine.ensure(model, int((body.get("options") or {}).get("num_ctx") or 0))
            loaded.expires_at = None if keep < 0 else time.monotonic() + keep
            reason = "load"
        reply = {"model": model, "created_at": _now(), "done": True, "done_reason": reason}
        reply.update({"response": ""} if generate else {"message": {"role": "assistant", "content": ""}})
        self._send_json(reply)

    def _generate(self, model, body):
        if not body.get("prompt") and not body.get("images"):
            return self._load_or_unload(model, body, generate=True)
        chat = dict(body, messages=([{"role": "system", "content": body["system"]}] if body.get("system") else [])
                    + [{"role": "user", "content": body.get("prompt", ""), "images": body.get("images") or []}])
        return self._chat(model, chat, generate=True)

    @staticmethod
    def _wait_for_first_byte(upstream_socket, disconnected) -> None:
        """Until the brain starts answering, or the client hangs up first. The watcher's shutdown wakes a read waiting
        on the brain on Linux but not on Windows (found running the tests on Windows Python, 2026-12-23), so this
        waits in short looks instead; the socket's own time limit still holds."""
        deadline = time.monotonic() + (upstream_socket.gettimeout() or 3600)
        with selectors.DefaultSelector() as ready:
            ready.register(upstream_socket, selectors.EVENT_READ)
            while not ready.select(0.2):
                if disconnected.is_set():
                    raise ConnectionAbortedError("the client hung up before the brain answered")
                if time.monotonic() > deadline:
                    raise TimeoutError("the brain didn't answer")

    def _watch_client(self, upstream_socket, finished, disconnected):
        """Release a model request if its client leaves before the first response bytes."""
        while not finished.is_set():
            try:
                readable, _, _ = select.select([self.connection], [], [], 0.2)
            except (OSError, ValueError):
                return
            if not readable:
                continue
            try:
                if self.connection.recv(1, socket.MSG_PEEK):
                    return  # this handler serves one request, never consume another request's bytes
            except OSError:
                pass  # a reset is also a disconnect
            if not finished.is_set():
                disconnected.set()
                try:
                    upstream_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            return

    def _chat(self, model, body, *, generate: bool = False):
        if not body.get("messages"):
            return self._load_or_unload(model, body, generate=False)
        engine = self.engine
        started = time.monotonic()
        try:
            loaded = engine.begin(model, body)
        except EngineUnavailable:
            raise
        except EngineError as exc:
            LOG.warning("ENGINE %s", exc)
            if not (engine.managed(model) or {}).get("files"):  # Ollama has this brain too: it answers instead
                LOG.warning("ENGINE %s goes to Ollama this time", model)
                with engine.ollama_turn(model):
                    return self._proxy("POST", json.dumps(dict(body, model=model)).encode())
            return self._send_json({"error": str(exc)}, 500)
        # ">": a warm answer can start in the very tick its brain finished loading in, on Windows' 15.6 ms clock (Python
        # 3.12), and it read 1.5 s of loading (2026-12-24)
        load_seconds = loaded.load_seconds if loaded.loaded_at > started else 0.0
        completed, tokens = False, 0
        progress = {"writing": False}  # set once the brain writes: the prompt is all read
        conn = http.client.HTTPConnection("127.0.0.1", loaded.port, timeout=3600)
        finished, disconnected = threading.Event(), threading.Event()
        response = None
        try:
            upstream = to_openai_body(body, loaded.files["defaults"], loaded.spec.get("request", {}),
                                      keep_thinking=bool(loaded.spec.get("keep_thinking")))
            conn.connect()
            threading.Thread(target=self._watch_client, args=(conn.sock, finished, disconnected),
                             name="bemo-engine-client", daemon=True).start()
            conn.request("POST", "/v1/chat/completions", body=json.dumps(upstream),
                         headers={"Content-Type": "application/json"})
            self._wait_for_first_byte(conn.sock, disconnected)
            response = conn.getresponse()
            if response.status >= 400:
                detail = response.read()[:300].decode("utf-8", "replace")
                LOG.warning("ENGINE %s answered %s", model, response.status)
                return self._send_json({"error": f"the brain couldn't answer ({response.status}): {detail}"}, 500)
            if upstream["stream"]:
                completed, tokens = self._relay_stream(model, response, started, load_seconds, generate, progress)
            else:
                reply = json.loads(response.read() or b"{}")
                if reply.get("error") or not reply.get("choices"):
                    return self._send_json({"error": "The brain returned no answer."}, 502)
                out = self._ollama_reply(model, reply, started, load_seconds, generate)
                tokens = out["prompt_eval_count"] + out["eval_count"]
                completed = True
                self._send_json(out)
        except (OSError, http.client.HTTPException) as exc:
            if not disconnected.is_set() and not isinstance(exc, (BrokenPipeError, ConnectionResetError)):
                raise
        finally:
            finished.set()
            if response is not None:
                response.close()
            conn.close()
            engine.end(loaded, body, completed, tokens, read_all=progress["writing"])

    @staticmethod
    def _message(content: str, thinking: str = "", calls=None, generate: bool = False) -> dict:
        if generate:
            out = {"response": content}
            if thinking:
                out["thinking"] = thinking
            return out
        message = {"role": "assistant", "content": content}
        if thinking:
            message["thinking"] = thinking
        if calls:
            message["tool_calls"] = calls
        return {"message": message}

    def _ollama_reply(self, model, reply, started, load_seconds, generate) -> dict:
        choice = (reply.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        out = {"model": model, "created_at": _now()}
        out.update(self._message(message.get("content") or "", message.get("reasoning_content") or "",
                                 _tool_calls_out(message.get("tool_calls")), generate))
        out.update(_stats(reply.get("usage") or {}, reply.get("timings") or {}, choice.get("finish_reason"), started,
                          load_seconds))
        _log_reading(model, out, reply.get("timings") or {})
        return out

    def _relay_stream(self, model, response, started, load_seconds, generate, progress=None) -> tuple[bool, int]:
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        calls: dict[int, dict] = {}
        usage, timings, finish = {}, {}, None
        ended = False

        def emit(data: dict) -> None:
            self.wfile.write((json.dumps(data) + "\n").encode())
            self.wfile.flush()

        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            line = line[5:].strip()
            if line == "[DONE]":
                ended = True
                break
            try:
                chunk = json.loads(line)
            except ValueError:
                continue
            if chunk.get("error"):
                emit({"error": "The brain stopped before finishing its response."})
                return False, 0
            usage = chunk.get("usage") or usage
            timings = chunk.get("timings") or timings
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                text, thought = delta.get("content") or "", delta.get("reasoning_content") or ""
                if progress is not None and (text or thought or delta.get("tool_calls")):
                    progress["writing"] = True
                if text or thought:
                    emit({"model": model, "created_at": _now(), "done": False,
                          **self._message(text, thought, generate=generate)})
                for call in delta.get("tool_calls") or []:
                    slot = calls.setdefault(int(call.get("index", len(calls))), {"name": "", "arguments": ""})
                    function = call.get("function") or {}
                    slot["name"] = slot["name"] or function.get("name") or ""
                    slot["arguments"] += function.get("arguments") or ""
                finish = choice.get("finish_reason") or finish
        if not (ended or finish):
            emit({"error": "The brain stopped before finishing its response."})
            return False, 0
        if calls:
            emit({"model": model, "created_at": _now(), "done": False, **self._message(
                "", calls=_tool_calls_out([{"function": calls[k]} for k in sorted(calls)]), generate=generate)})
        final = {"model": model, "created_at": _now(), **self._message("", generate=generate)}
        final.update(_stats(usage, timings, finish, started, load_seconds))
        _log_reading(model, final, timings)
        emit(final)
        return True, final["prompt_eval_count"] + final["eval_count"]


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(engine: Engine | None = None, host: str | None = None) -> tuple[_Server, Engine]:
    """Starts the engine's address in a thread; (server, engine). Raises OSError if the address is taken."""
    engine = engine or Engine()
    address = urlparse("http://" + str(host or config.ENGINE_HOST).removeprefix("http://"))
    handler = type("Handler", (_Handler,), {"engine": engine})
    server = _Server((address.hostname or "127.0.0.1", 11435 if address.port is None else address.port), handler)
    threading.Thread(target=server.serve_forever, name="bemo-engine", daemon=True).start()
    LOG.info("ENGINE answering on %s:%s", address.hostname, address.port)
    return server, engine


def answering(host: str | None = None, timeout: float = 1.0) -> bool:
    address = urlparse("http://" + str(host or config.ENGINE_HOST).removeprefix("http://"))
    try:
        with socket.create_connection((address.hostname or "127.0.0.1", 11435 if address.port is None else address.port),
                                      timeout=timeout):
            return True
    except OSError:
        return False


_RUNNING: tuple | None = None


def ensure_running() -> bool:
    """The engine answering on config.ENGINE_HOST: started here unless something (the Supervisor) already is."""
    global _RUNNING
    if not getattr(config, "ENGINE_READY", False):
        return False
    if _RUNNING or answering():
        return True
    try:
        _RUNNING = serve()
    except OSError:
        return answering()
    return True


def stop_running() -> None:
    global _RUNNING
    if _RUNNING:
        server, engine = _RUNNING
        _RUNNING = None
        engine.close()
        server.shutdown()
        server.server_close()
