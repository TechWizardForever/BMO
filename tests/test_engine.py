"""BMO's engine layer (systems/engine.py, 2026-12-10): it answers in Ollama's language and runs the brains in
ik_llama.cpp's server. Here with a stand-in server and a stand-in Ollama, so no brain is ever loaded: the translation
both ways (streaming, tool calls, thinking, pictures), one brain at a time, saved chats put back after a switch,
everything else passed on to Ollama, and no words in the logs."""
import base64
import http.client
import http.server
import json
import logging
import os
import socket
from pathlib import Path
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

import ollama

from systems import engine

# A stand-in llama-server: /health, /v1/chat/completions (streamed or not) and /slots save/restore.
FAKE_SERVER = textwrap.dedent('''
    import http.server, json, sys, time
    args = sys.argv[1:]
    port = int(args[args.index("--port") + 1])
    saves = args[args.index("--slot-save-path") + 1]
    log = open(saves + "/requests.jsonl", "a")
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        def log_message(self, *a): pass
        def _json(self, data):
            raw = json.dumps(data).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers()
            self.wfile.write(raw)
        def do_GET(self):
            self._json({"status": "ok"})
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if self.path.startswith("/slots/0"):
                action = self.path.split("action=")[1]
                log.write(json.dumps({"slot": action, "filename": body["filename"]}) + "\\n"); log.flush()
                if action == "save":
                    for extra in ("", ".tokens.json", ".checkpoints"):  # as ik_llama.cpp saves one
                        open(saves + "/" + body["filename"] + extra, "w").write("kv")
                    return self._json({"n_saved": 900})
                return self._json({"n_restored": 900})
            log.write(json.dumps({"chat": body}) + "\\n"); log.flush()
            last = body["messages"][-1]
            text = last["content"] if isinstance(last["content"], str) else last["content"][0].get("text", "")
            tool = body.get("tools") and "file" in text
            usage = {"prompt_tokens": 1234, "completion_tokens": 3}
            timings = {"prompt_ms": 500.0, "predicted_ms": 300.0, "prompt_n": 34, "predicted_n": 3, "cache_n": 1200}
            if text == "stall before headers":
                time.sleep(8)
            if text == "empty response":
                return self._json({"error": {"message": "backend error"}})
            if not body.get("stream"):
                message = {"role": "assistant", "content": "" if tool else "Hello there friend"}
                if tool:
                    message["tool_calls"] = [{"id": "a", "type": "function", "function": {
                        "name": "read_project_file", "arguments": json.dumps({"path": "cutlist.py"})}}]
                if "think" in text:
                    message["reasoning_content"] = "Let me work it out."
                return self._json({"choices": [{"message": message, "finish_reason": "stop"}], "usage": usage,
                                   "timings": timings})
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            def send(data):
                self.wfile.write(("data: " + json.dumps(data) + "\\n\\n").encode()); self.wfile.flush()
            if "think" in text:
                send({"choices": [{"delta": {"reasoning_content": "Hmm."}, "finish_reason": None}]})
            if tool:
                send({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "read_project_file",
                                                                                     "arguments": "{\\"path\\": "}}]},
                                   "finish_reason": None}]})
                send({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\\"cutlist.py\\"}"}}]},
                                   "finish_reason": None}]})
            else:
                for word in ("Hello", " there", " friend"):
                    send({"choices": [{"delta": {"content": word}, "finish_reason": None}]})
                    if "slow" in text:
                        time.sleep(0.5)
            if text == "interrupted response":
                return
            if text == "error event":
                send({"error": {"message": "backend error"}})
                self.wfile.write(b"data: [DONE]\\n\\n")
                return
            send({"choices": [{"delta": {}, "finish_reason": "stop"}], "timings": timings})
            send({"choices": [], "usage": usage})
            self.wfile.write(b"data: [DONE]\\n\\n")
    http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
''')


class FakeOllama(http.server.BaseHTTPRequestHandler):
    loaded: list = []
    seen: list = []
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        return

    def _json(self, data):
        raw = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        FakeOllama.seen.append(("GET", self.path))
        if self.path == "/api/ps":
            return self._json({"models": [{"name": m, "model": m} for m in FakeOllama.loaded]})
        if self.path == "/api/tags":
            return self._json({"models": [{"name": "qwen3-main:30b", "model": "qwen3-main:30b"}]})
        return self._json({"version": "0.40.5"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        FakeOllama.seen.append(("POST", self.path, body.get("model")))
        if self.path == "/api/show":
            blob = FakeOllama.blob
            return self._json({"modelfile": f"FROM {blob}\n", "parameters": "top_k 20\ntop_p 0.8\nstop \"<x>\""})
        if self.path == "/api/generate" and body.get("keep_alive") == 0:
            FakeOllama.loaded = [m for m in FakeOllama.loaded if m != body.get("model")]
            return self._json({"done": True, "done_reason": "unload"})
        if self.path == "/api/chat":
            FakeOllama.loaded = [body["model"]]
            return self._json({"model": body["model"], "message": {"role": "assistant", "content": "from Ollama"},
                               "done": True, "done_reason": "stop"})
        return self._json({})


# On Windows the stand-in is started by a .cmd (Windows runs no #! scripts), so it ends itself once that has ended.
# It runs on the real Python: a venv's python.exe starts that as its child, and the stand-in, watching the venv's one
# instead of the .cmd, ran on (a real Windows PC, 2026-12-24: 62 of them after one run).
# Its parent from Windows itself: os.getppid() needs PssCaptureSnapshot, which Wine hasn't got (it crashed there).
WATCH_PARENT = textwrap.dedent('''
    import ctypes, os, threading
    class _Basic(ctypes.Structure):   # PROCESS_BASIC_INFORMATION: the last field is the parent's PID
        _fields_ = [("status", ctypes.c_long), ("peb", ctypes.c_void_p), ("mask", ctypes.c_size_t),
                    ("priority", ctypes.c_long), ("pid", ctypes.c_size_t), ("parent", ctypes.c_size_t)]
    def _parent_gone():
        basic = _Basic()
        ctypes.windll.ntdll.NtQueryInformationProcess(ctypes.c_void_p(-1), 0, ctypes.byref(basic), ctypes.sizeof(basic),
                                                      None)
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x00100000, False, int(basic.parent))   # SYNCHRONIZE
        if handle:
            kernel32.WaitForSingleObject(ctypes.c_void_p(handle), ctypes.c_uint32(0xFFFFFFFF))
        os._exit(0)
    threading.Thread(target=_parent_gone, daemon=True).start()
''')


def runnable(folder: Path, name: str, script: str) -> Path:
    """A stand-in program the engine can start: a #! script on Linux, a .cmd running it with this Python on Windows."""
    if os.name != "nt":
        path = folder / name
        path.write_text(f"#!{sys.executable}\n" + script)
        path.chmod(0o755)
        return path
    body = folder / f"{name}.py"
    body.write_text(WATCH_PARENT + script)
    path = folder / f"{name}.cmd"
    path.write_text(f'@"{getattr(sys, "_base_executable", sys.executable)}" "{body}" %*\r\n')
    return path


class Harness(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        fake = runnable(self.dir, "llama-server", FAKE_SERVER)
        blob = self.dir / "brain.gguf"
        blob.write_bytes(b"GGUF")
        FakeOllama.blob, FakeOllama.loaded, FakeOllama.seen = str(blob), [], []
        self.ollama_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=self.ollama_server.serve_forever, daemon=True).start()
        self.saved = self.dir / "saved"
        vision = [str(self.dir / "vision.gguf"), str(self.dir / "vision-mmproj.gguf")]
        for path in vision:
            Path(path).write_bytes(b"GGUF")
        self.engine = engine.Engine(
            models={"qwen3-main:30b": {"ctx": 4096}, "qwen3-coder:30b": {"ctx": 4096},
                    "gemma4-vision:26b": {"ctx": 4096, "files": vision,
                                          "request": {"chat_template_kwargs": {"enable_thinking": False}}}},
            servers={"ik": fake}, ollama_url=f"http://127.0.0.1:{self.ollama_server.server_port}",
            saved_dir=self.saved, saved_per_brain=2, threads=2, server_flags=["-np", "1"], default_keep_alive="10m",
            start_timeout=20)
        self.server, _ = engine.serve(self.engine, host="127.0.0.1:0")  # any free port, never BMO's own
        self.assertNotEqual(self.server.server_port, 11435)
        self.client = ollama.Client(host=f"http://127.0.0.1:{self.server.server_port}")

    def tearDown(self):
        self.engine.close()
        for server in (self.server, self.ollama_server):
            server.shutdown()
            server.server_close()

    def requests(self):
        path = self.saved / "requests.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class Translation(unittest.TestCase):
    def test_keep_alive(self):
        for value, seconds in ((None, 9.0), (0, 0.0), ("0", 0.0), (-1, -1.0), ("-1", -1.0), ("10m", 600.0),
                               ("1h", 3600.0), ("30s", 30.0), (120, 120.0), ("soon", 9.0)):
            self.assertEqual(engine.keep_alive_seconds(value, 9.0), seconds, value)

    def test_messages(self):
        png = base64.b64encode(b"\x89PNG\r\n\x1a\nrest").decode()
        jpg = base64.b64encode(b"\xff\xd8\xffrest").decode()
        out = engine.to_openai_messages([
            {"role": "user", "content": "What's this?", "images": [png, jpg]},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "f", "arguments": {"a": 1}}}]},
            {"role": "tool", "content": "42", "tool_name": "f"}])
        self.assertEqual(out[0]["content"][0], {"type": "text", "text": "What's this?"})
        self.assertTrue(out[0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertTrue(out[0]["content"][2]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        call = out[1]["tool_calls"][0]
        self.assertEqual((call["function"]["arguments"], out[2]["tool_call_id"], out[2]["name"]),
                         ('{"a": 1}', call["id"], "f"))

    def test_invalid_backend_tool_arguments_are_never_emitted_as_empty_calls(self):
        invalid = [{"function": {"name": "run", "arguments": args}}
                   for args in ('{"path":', "[]", [1], None)]
        valid = {"function": {"name": "list_project_files", "arguments": "{}"}}
        # Unreadable text is passed on marked, never as an empty call, so BMO says so (2026-12-16); other shapes go.
        self.assertEqual(engine._tool_calls_out([*invalid, valid]),
                         [{"function": {"name": "run", "arguments": {"__unreadable__": 8}}},
                          {"function": {"name": "list_project_files", "arguments": {}}}])

    def test_options(self):
        body = engine.to_openai_body({"messages": [{"role": "user", "content": "hi"}], "stream": False, "think": False,
                                      "options": {"num_predict": 50, "temperature": 0.2, "num_ctx": 8192,
                                                  "num_thread": 8, "stop": ["x"]}},
                                     {"top_k": 20, "temperature": 0.7})
        self.assertEqual((body["max_tokens"], body["temperature"], body["top_k"], body["stop"]), (50, 0.2, 20, ["x"]))
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("num_ctx", body)
        self.assertEqual(engine.parse_parameters('top_k 20\ntop_p 0.8\nstop "<x>"\nnum_ctx 4096'),
                         {"top_k": 20, "top_p": 0.8})

    def test_fingerprints(self):
        a = engine.chain_of({"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "a"}]})
        b = engine.chain_of({"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "b"}]})
        self.assertEqual((a[0] == b[0], a[1] == b[1]), (True, False))
        self.assertNotEqual(a[0], engine.chain_of({"messages": [{"role": "system", "content": "s"}],
                                                   "tools": [{"x": 1}]})[0])


class AsOllama(Harness):
    def test_heavy_memory_gate_after_unload_and_context_ceiling(self):
        name = "heavy-test:35b"
        self.engine.models[name] = {"ctx": 4096, "max_ctx": 4096, "min_available_gib": 24,
                                    "files": [str(self.dir / "brain.gguf")]}
        self.client.generate(model="qwen3-main:30b", prompt="", keep_alive="5m")
        with self.assertRaisesRegex(ollama.ResponseError, "up to 4096"):
            self.client.generate(model=name, prompt="", options={"num_ctx": 8192})
        self.assertEqual(self.engine.loaded.model, "qwen3-main:30b")
        with mock.patch("hardware.available_ram_gb", return_value=21):
            with self.assertRaisesRegex(ollama.ResponseError, "21.0 GiB is available"):
                self.client.generate(model=name, prompt="")
            # The brain that was loaded comes back (2026-12-13: a refusal used to leave none).
            self.assertEqual(self.engine.loaded.model, "qwen3-main:30b")
        with mock.patch("hardware.available_ram_gb", side_effect=[23.3, 24]):
            self.client.generate(model=name, prompt="", keep_alive="5m")
        self.assertEqual(self.engine.loaded.model, name)

    def test_lists_and_loads(self):
        names = [m.model for m in self.client.list().models]
        self.assertIn("gemma4-vision:26b", names)  # a brain outside Ollama is listed too
        self.assertIn("qwen3-main:30b", names)
        self.client.generate(model="qwen3-main:30b", prompt="", keep_alive="5m")
        self.assertEqual([m.model for m in self.client.ps().models], ["qwen3-main:30b"])
        self.client.chat(model="qwen3-main:30b", messages=[], keep_alive=0)
        self.assertEqual(self.client.ps().models, [])

    def test_streamed_answer(self):
        pieces = list(self.client.chat(model="qwen3-main:30b", stream=True, options={"num_predict": 20},
                                       messages=[{"role": "user", "content": "hi"}]))
        self.assertEqual("".join(p.message.content for p in pieces), "Hello there friend")
        final = pieces[-1]
        self.assertTrue(final.done)
        self.assertEqual((final.prompt_eval_count, final.eval_count, final.done_reason), (1234, 3, "stop"))
        self.assertEqual(final.prompt_eval_duration, 500_000_000)
        self.assertGreater(final.load_duration, 0)
        warm = self.client.chat(model="qwen3-main:30b", stream=False,
                                messages=[{"role": "user", "content": "hi again"}])
        self.assertEqual(warm.load_duration, 0)
        sent = self.requests()[0]["chat"]
        self.assertEqual((sent["max_tokens"], sent["top_k"], sent["top_p"]), (20, 20, 0.8))  # Ollama's defaults

    def test_incomplete_upstream_response_does_not_finish_or_save_a_reading(self):
        for prompt in ("interrupted response", "error event"):
            with self.subTest(prompt=prompt), self.assertRaises(ollama.ResponseError):
                list(self.client.chat(model="qwen3-main:30b", stream=True,
                                      messages=[{"role": "user", "content": prompt}]))
        self.client.chat(model="qwen3-main:30b", messages=[], keep_alive=0)
        self.assertFalse([r for r in self.requests() if r.get("slot") == "save"])

    def test_tool_calls_both_ways(self):
        tools = [{"type": "function", "function": {"name": "read_project_file", "parameters": {"type": "object"}}}]
        reply = self.client.chat(model="qwen3-main:30b", stream=False, tools=tools,
                                 messages=[{"role": "user", "content": "open the file"}])
        self.assertEqual(reply.message.tool_calls[0].function.arguments, {"path": "cutlist.py"})
        calls = [c for p in self.client.chat(model="qwen3-main:30b", stream=True, tools=tools,
                                             messages=[{"role": "user", "content": "open the file"}])
                 for c in (p.message.tool_calls or [])]
        self.assertEqual((calls[0].function.name, calls[0].function.arguments),
                         ("read_project_file", {"path": "cutlist.py"}))

    def test_thinking_kept_apart(self):
        reply = self.client.chat(model="qwen3-main:30b", stream=False, messages=[{"role": "user", "content": "think"}])
        self.assertEqual((reply.message.thinking, reply.message.content), ("Let me work it out.", "Hello there friend"))
        pieces = list(self.client.chat(model="qwen3-main:30b", stream=True,
                                       messages=[{"role": "user", "content": "think"}]))
        self.assertEqual(pieces[0].message.thinking, "Hmm.")

    def test_pictures_and_a_brain_outside_ollama(self):
        png = self.dir / "p.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\nrest")
        self.client.chat(model="gemma4-vision:26b", stream=False,
                         messages=[{"role": "user", "content": "what is it", "images": [str(png)]}])
        sent = self.requests()[-1]["chat"]
        self.assertEqual(sent["messages"][0]["content"][1]["type"], "image_url")
        self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": False})  # the brain's own request settings

    def test_one_brain_at_a_time_and_saved_chats(self):
        FakeOllama.loaded = ["internvl3.5-deep:30b"]  # Ollama had a brain in memory
        chat = [{"role": "system", "content": "You are BMO."}, {"role": "user", "content": "hi"}]
        self.client.chat(model="qwen3-main:30b", messages=chat, stream=False)
        self.assertEqual(FakeOllama.loaded, [])  # Ollama's went first
        self.client.chat(model="qwen3-coder:30b", messages=[{"role": "user", "content": "hi"}], stream=False)
        saves = [r for r in self.requests() if r.get("slot") == "save"]
        self.assertEqual(len(saves), 1)  # Main's read chat, saved when Coding loaded
        self.assertTrue(list(self.saved.glob("qwen3-main-30b-*.bin.json")))
        self.client.chat(model="qwen3-main:30b", messages=chat + [{"role": "assistant", "content": "Hello"},
                                                                  {"role": "user", "content": "more"}], stream=False)
        restores = [r for r in self.requests() if r.get("slot") == "restore"]
        self.assertEqual([r["filename"] for r in restores], [saves[0]["filename"]])

    def test_a_chat_is_saved_before_something_else_replaces_it(self):
        chat = [{"role": "system", "content": "You are BMO."}, {"role": "user", "content": "plan the shelf"}]
        self.client.chat(model="qwen3-main:30b", messages=chat, stream=False)
        self.client.chat(model="qwen3-main:30b", messages=chat + [{"role": "assistant", "content": "Hello there friend"},
                                                                  {"role": "user", "content": "and then?"}], stream=False)
        self.assertEqual([r for r in self.requests() if r.get("slot")], [])  # a chat carrying on isn't saved
        self.client.chat(model="qwen3-main:30b", stream=False,  # the Supervisor's warm-up, say
                         messages=[{"role": "user", "content": "Reply with exactly: ready"}])
        saves = [r for r in self.requests() if r.get("slot") == "save"]
        self.assertEqual(len(saves), 1)
        meta = __import__("json").loads((self.saved / (saves[0]["filename"] + ".json")).read_text())
        self.assertEqual(len(meta["chain"]), 4)  # the chat as it last was, not the warm-up

    def test_returning_to_a_project_on_the_loaded_brain_restores_its_longer_prefix(self):
        self.engine.saved_per_brain = 1  # saving the second mustn't evict the first before restoring it
        model = "qwen3-main:30b"
        first = [{"role": "system", "content": "BMO"}, {"role": "user", "content": "first project"}]
        other = [first[0], {"role": "user", "content": "other project"}]
        for messages in [first, other, first + [{"role": "assistant", "content": "hello"},
                                               {"role": "user", "content": "continue"}]]:
            self.client.chat(model=model, messages=messages, stream=False)
        slots = [r for r in self.requests() if r.get("slot")]
        self.assertEqual([r["slot"] for r in slots], ["save", "save", "restore"])
        self.assertEqual(slots[-1]["filename"], slots[0]["filename"])
        self.assertEqual(len(list(self.saved.glob("*.bin"))), 1)

    def test_ollama_must_finish_unloading_before_either_backend_answers(self):
        FakeOllama.loaded = ["previous:30b"]
        with mock.patch.object(self.engine, "ollama_loaded", return_value=FakeOllama.loaded), \
                mock.patch.object(engine.time, "monotonic", side_effect=[0, 60]):
            with self.assertRaises(engine.EngineUnavailable):
                self.engine.ensure("qwen3-main:30b")
        self.assertIsNone(self.engine.loaded)
        with mock.patch.object(self.engine, "_unload_ollama", side_effect=engine.EngineUnavailable("still loaded")):
            with self.assertRaises(ollama.ResponseError) as caught:
                self.client.chat(model="qwen3-main:30b", messages=[{"role": "user", "content": "hello"}])
            self.assertEqual(caught.exception.status_code, 503)
        self.assertFalse([r for r in FakeOllama.seen if r[1] == "/api/chat"])

    def test_ollama_owns_the_slot_until_its_reply_finishes(self):
        started = threading.Event()
        finished = threading.Event()
        def load_main():
            started.set()
            self.engine.ensure("qwen3-main:30b")
            finished.set()
        with self.engine.ollama_turn("other:30b"):
            thread = threading.Thread(target=load_main)
            thread.start()
            self.assertTrue(started.wait(5))
            self.assertFalse(finished.wait(.05))
            self.assertIsNone(self.engine.loaded)
        thread.join(5)
        self.assertTrue(finished.is_set())

    def test_only_a_few_saved_chats_per_brain(self):
        for n in range(4):
            self.client.chat(model="qwen3-main:30b", messages=[{"role": "user", "content": f"chat {n}"}], stream=False)
            self.client.chat(model="qwen3-main:30b", messages=[], keep_alive=0)
        self.assertEqual(len(list(self.saved.glob("qwen3-main-30b-*.bin"))), 2)
        self.assertEqual(len(list(self.saved.glob("qwen3-main-30b-*"))), 2 * 4)  # each with all its own files, no more
        self.assertTrue(os.name == "nt" or  # a Windows file's mode is only read-only or not
                        all(oct(p.stat().st_mode)[-3:] == "600" for p in self.saved.glob("qwen3-main-30b-*")))

    def test_a_brain_can_keep_fewer_saved_chats(self):
        self.engine.models["qwen3-main:30b"] = {"ctx": 4096, "saved_per_brain": 1}  # Heavy Coding keeps 3 (big files)
        for n in range(3):
            self.client.chat(model="qwen3-main:30b", messages=[{"role": "user", "content": f"chat {n}"}], stream=False)
            self.client.chat(model="qwen3-main:30b", messages=[], keep_alive=0)
        self.assertEqual(len(list(self.saved.glob("qwen3-main-30b-*.bin"))), 1)

    def test_everything_else_goes_to_ollama(self):
        self.client.chat(model="qwen3-main:30b", messages=[{"role": "user", "content": "hi"}], stream=False)
        reply = self.client.chat(model="internvl3.5-deep:30b", stream=False,
                                 messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(reply.message.content, "from Ollama")
        self.assertIsNone(self.engine.loaded)  # one big brain at a time
        self.assertIn(("POST", "/api/chat", "internvl3.5-deep:30b"), FakeOllama.seen)

    def test_kept_as_long_as_asked(self):
        self.client.chat(model="qwen3-main:30b", messages=[{"role": "user", "content": "hi"}], stream=False,
                         keep_alive=0)
        deadline = time.monotonic() + 10
        while self.engine.loaded is not None and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertIsNone(self.engine.loaded)

    def test_hanging_up_frees_the_brain(self):
        stream = self.client.chat(model="qwen3-main:30b", stream=True, messages=[{"role": "user", "content": "slow"}])
        next(iter(stream))
        stream.close() if hasattr(stream, "close") else None
        del stream
        deadline = time.monotonic() + 10
        while self.engine.busy and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(self.engine.busy, 0)

    def test_hanging_up_before_the_first_byte_releases_the_engine(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        body = {"model": "qwen3-main:30b", "messages": [{"role": "user", "content": "stall before headers"}]}
        try:
            conn.request("POST", "/api/chat", body=json.dumps(body))
            deadline = time.monotonic() + 5
            while not any("chat" in item for item in self.requests()) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(self.engine.busy, 1)
            conn.sock.shutdown(socket.SHUT_RDWR)
        finally:
            conn.close()
        deadline = time.monotonic() + 2
        while self.engine.busy and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.engine.busy, 0)

    def test_the_wait_for_the_first_byte_ends_three_ways(self):
        """Its first byte, the client hanging up, or the socket's time limit (a shutdown doesn't wake a waiting read on
        Windows, 2026-12-23)."""
        wait = engine._Handler._wait_for_first_byte
        brain, ours = socket.socketpair()
        with brain, ours:
            hung_up = threading.Event()
            brain.sendall(b"H")
            wait(ours, hung_up)                                  # it answered: no wait
            ours.recv(1)
            hung_up.set()
            started = time.monotonic()
            with self.assertRaises(ConnectionAbortedError):
                wait(ours, hung_up)
            self.assertLess(time.monotonic() - started, 1.0)
            ours.settimeout(0.3)
            with self.assertRaises(TimeoutError):
                wait(ours, threading.Event())

    def test_error_body_does_not_finish_or_save_a_nonstreaming_reading(self):
        model = "qwen3-main:30b"
        with self.assertRaises(ollama.ResponseError):
            self.client.chat(model=model, stream=False, messages=[{"role": "user", "content": "empty response"}])
        self.client.chat(model=model, messages=[], keep_alive=0)
        self.assertFalse([request for request in self.requests() if request.get("slot") == "save"])

    def test_no_words_in_the_logs(self):
        with self.assertLogs("bemo-engine", level=logging.INFO) as logs:
            self.client.chat(model="qwen3-main:30b", stream=False,
                             messages=[{"role": "user", "content": "the secret garden code is 4471"}])
            self.client.chat(model="qwen3-main:30b", messages=[], keep_alive=0)
        self.assertFalse(any("4471" in line or "secret" in line for line in logs.output), logs.output)

    def test_a_brain_that_wont_start_is_answered_by_ollama(self):
        broken = runnable(self.dir, "broken-server", "import sys\nsys.exit(3)\n")
        self.engine.servers = {"ik": broken}
        reply = self.client.chat(model="qwen3-main:30b", stream=False, messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(reply.message.content, "from Ollama")
        with self.assertRaises(ollama.ResponseError):  # a brain only the engine has can't go to Ollama
            self.client.chat(model="gemma4-vision:26b", stream=False, messages=[{"role": "user", "content": "hi"}])

    def test_a_brain_loads_while_ollama_restarts(self):
        self.client.chat(model="qwen3-main:30b", messages=[{"role": "user", "content": "hi"}], stream=False)
        self.client.chat(model="qwen3-main:30b", messages=[], keep_alive=0)
        self.ollama_server.shutdown()
        self.ollama_server.server_close()
        self.engine._files_cache.clear()  # as after BMO starts again
        reply = self.client.chat(model="qwen3-main:30b", stream=False, messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(reply.message.content, "Hello there friend")  # its file remembered on disk
        with self.assertRaises(ollama.ResponseError):  # never seen, and Ollama away: an error answer, not a hang-up
            self.client.chat(model="qwen3-coder:30b", stream=False, messages=[{"role": "user", "content": "hi"}])
        self.ollama_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)  # for tearDown to stop
        threading.Thread(target=self.ollama_server.serve_forever, daemon=True).start()

    def test_a_missing_engine_leaves_the_brain_to_ollama(self):
        self.engine.servers = {"ik": self.dir / "not-built"}
        reply = self.client.chat(model="qwen3-main:30b", stream=False, messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(reply.message.content, "from Ollama")


if __name__ == "__main__":
    unittest.main()
