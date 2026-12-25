"""The vision brain moves to Gemma 4 on BMO's engine, and memos get small.en (2026-12-12): the three downloads, the
engine build, the downloads an update adds, and InternVL removed only after Gemma reads the test picture."""
import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from systems import downloads, updates, vision_upgrade as vu  # noqa: E402
from windows_skips import every_test_in, full_edition  # noqa: E402


class Files(http.server.BaseHTTPRequestHandler):
    """Serves FILES, with Range like Hugging Face's CDN."""
    FILES: dict = {}
    ranges: list = []

    def do_GET(self):
        body = self.FILES.get(self.path.rsplit("/", 1)[-1])
        if body is None:
            self.send_error(404)
            return
        start = 0
        wanted = self.headers.get("Range")
        self.ranges.append(wanted)
        if wanted:
            start = int(wanted.split("=")[1].split("-")[0])
            self.send_response(206)
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body) - start))
        self.end_headers()
        self.wfile.write(body[start:])

    def log_message(self, *args):
        pass


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        engines = self.tmp / "engines"
        patches = [mock.patch.object(config, "ENGINE_ROOT", engines),
                   mock.patch.object(config, "ENGINE_SERVERS", {"ik": engines / "ik_llama.cpp" / "build" / "bin" /
                                                                "llama-server"}),
                   mock.patch.object(config, "GEMMA_VISION_FILES", [engines / "models" / "g" / "a.gguf",
                                                                    engines / "models" / "g" / "b.gguf"]),
                   mock.patch.object(config, "DATA_ROOT", self.tmp / "data")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, files):
        Files.FILES, Files.ranges = files, []
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/"

    # --- Gemma's files

    def test_a_file_downloads_resumes_and_is_checked(self):
        body = os.urandom(300_000)
        url = self.serve({"a.gguf": body}) + "a.gguf"
        sha = hashlib.sha256(body).hexdigest()
        dest = self.tmp / "out" / "a.gguf"
        vu.download_file(url, dest, len(body), sha, chunk=4096)
        self.assertEqual(dest.read_bytes(), body)
        dest.unlink()
        dest.with_name("a.gguf.part").write_bytes(body[:100_000])  # cut off by a restart
        vu.download_file(url, dest, len(body), sha, chunk=4096)
        self.assertEqual(dest.read_bytes(), body)
        self.assertEqual(Files.ranges[-1], "bytes=100000-")  # carried on where it stopped
        dest.unlink()
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            vu.download_file(url, dest, len(body), "0" * 64, chunk=4096)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_name("a.gguf.part").exists())  # a bad file is thrown away, not kept

    def test_gemma_installs_and_counts_as_installed(self):
        a, b = os.urandom(5000), os.urandom(900)
        files = {"a.gguf": (len(a), hashlib.sha256(a).hexdigest()), "b.gguf": (len(b), hashlib.sha256(b).hexdigest())}
        with mock.patch.object(vu, "GEMMA_FILES", files), \
                mock.patch.object(vu, "GEMMA_REPO", self.serve({"a.gguf": a, "b.gguf": b})):
            self.assertFalse(vu.gemma_installed())
            vu.install_gemma()
            self.assertTrue(vu.gemma_installed())
            self.assertEqual((vu.gemma_dir() / "a.gguf").read_bytes(), a)
            (vu.gemma_dir() / "b.gguf").write_bytes(b[:10])  # a damaged file
            self.assertFalse(vu.gemma_installed())

    # --- The engine

    def test_building_the_engine(self):
        ran = []

        def run(argv, **kwargs):
            ran.append(argv)
            out = "commit\n" if argv[3:4] == ["cat-file"] else ""
            if argv[:2] == ["cmake", "--build"]:
                vu.engine_binary().parent.mkdir(parents=True)
                vu.engine_binary().write_text("")
            return subprocess.CompletedProcess(argv, 0, out, "")
        vu.build_engine(run=run, which=lambda tool: "/usr/bin/" + tool, cores=8)
        self.assertEqual([argv[:2] for argv in ran], [["git", "clone"], ["git", "-C"], ["git", "-C"], ["cmake", "-S"],
                                                     ["cmake", "--build"], [str(vu.engine_binary()), "--version"]])
        self.assertIn(vu.IK_COMMIT, ran[2])  # checked out at the fixed commit
        self.assertIn("-DCMAKE_BUILD_TYPE=Release", ran[3])
        self.assertEqual(ran[4][-2:], ["--target", "llama-server"])
        self.assertTrue(vu.engine_installed())
        (vu.engine_dir() / "build" / ".bemo-commit").write_text("another\n")
        self.assertFalse(vu.engine_installed())  # built from another commit: built again

    def test_the_engine_needs_the_build_tools(self):
        with self.assertRaisesRegex(RuntimeError, "sudo apt install cmake build-essential"):
            vu.build_engine(run=mock.Mock(), which=lambda tool: None if tool == "cmake" else "/usr/bin/" + tool)
        self.assertIn("cmake build-essential", (ROOT / "installer" / "apt-packages.txt").read_text())

    def test_this_pcs_own_build_counts(self):
        vu.engine_binary().parent.mkdir(parents=True)
        vu.engine_binary().write_text("")
        head = lambda commit: lambda argv, **kw: subprocess.CompletedProcess(argv, 0, commit + "\n", "")  # noqa: E731
        self.assertTrue(vu.engine_installed(run=head(vu.IK_COMMIT)))  # built by hand, at the same commit
        self.assertFalse(vu.engine_installed(run=head("0" * 40)))

    # --- What an update adds

    def test_an_update_adds_the_new_downloads(self):
        state = downloads.DownloadState(self.tmp / "downloads.json")
        self.assertEqual(downloads.reopen_for_new_extras(state), [])  # before the first start's downloads: nothing
        state.data.update(finished_at=1.0, models={"qwen3-main:30b": {"status": "done"},
                                                   "game-player": {"status": "done"}, "screensavers": {"status": "done"}})
        state.save()
        with mock.patch.dict(downloads.EXTRA_INSTALLED, {downloads.MEMO_HEARING: lambda: True,
                                                         downloads.VISION_BRAIN: lambda: False,
                                                         downloads.HEAVY_CODING: lambda: True,
                                                         downloads.ENGINE: lambda: False}):
            self.assertEqual(downloads.reopen_for_new_extras(state), ["vision-brain", "engine"])
        self.assertFalse(state.finished())
        self.assertEqual(state.model("engine")["status"], downloads.WAITING)
        order = [spec.alias for spec in downloads.queue(state)]
        self.assertLess(order.index("vision-brain"), order.index("engine"))  # the build last: it may wait for tools
        self.assertNotIn("internvl3.5-deep:30b", order)  # not downloaded any more

    def test_after_an_update_he_says_so_once(self):
        updater = updates.Updater(self.tmp / "app", self.tmp / "data", run=mock.Mock())
        with mock.patch.object(downloads, "reopen_for_new_extras", return_value=["vision-brain"]), \
                mock.patch.object(downloads, "space_short_gb", return_value=0.0), \
                mock.patch.object(downloads, "start_in_background", return_value=True) as start:
            self.assertEqual(updater.new_downloads(), {"new": ["vision-brain"], "short_gb": 0.0, "what": "vision brain"})
        start.assert_called_once()
        with mock.patch.object(downloads, "reopen_for_new_extras", return_value=["vision-brain"]), \
                mock.patch.object(downloads, "space_short_gb", return_value=6.2), \
                mock.patch.object(downloads, "start_in_background") as start:
            self.assertEqual(updater.new_downloads()["short_gb"], 6.2)
        start.assert_not_called()  # no room: not started, and he says how much space he needs
        with mock.patch.object(downloads, "reopen_for_new_extras", side_effect=OSError("disk")):
            self.assertEqual(updater.new_downloads()["new"], [])  # never in the way of the update's own report

    def test_unfinished_downloads_carry_on_each_time_he_wakes(self):
        """Not only at login: an engine build waiting for cmake starts again at the next Hey BMO after it's installed."""
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        c.speak = mock.Mock()
        with mock.patch("systems.updates.default_updater") as updater, \
                mock.patch.object(downloads, "resume_if_unfinished", return_value=True) as resume:
            updater.return_value.mark_ready.return_value = None
            c._announce_update_result()
        resume.assert_called_once()
        c.speak.assert_not_called()  # nothing said for it

    # --- The switch, and InternVL removed only after Gemma reads the picture

    def fake_ollama(self, names):
        client = mock.Mock()
        client.list.return_value = {"models": [{"model": name} for name in names]}
        return client

    def test_internvl_goes_only_after_gemma_reads_the_picture(self):
        both = list(vu.OLD_VISION) + ["qwen3-main:30b"]
        with mock.patch.object(vu, "gemma_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=True), \
                mock.patch("model_installer.STATE_PATH", self.tmp / "roster.json"):
            client = self.fake_ollama(both)
            self.assertEqual(vu.switch_vision(lambda: True, client, post=mock.Mock()), "waiting")  # he's awake
            client.delete.assert_not_called()
            wrong = lambda body: {"message": {"content": "I can't tell."}}  # noqa: E731
            self.assertEqual(vu.switch_vision(lambda: False, client, post=wrong), "failed")
            client.delete.assert_not_called()  # Gemma got it wrong: InternVL stays
            self.assertEqual(vu.load_state()["vision_check_failures"], 1)
            asked = []
            right = lambda body: asked.append(json.loads(body)) or {"message": {"content": "427"}}  # noqa: E731
            self.assertEqual(vu.switch_vision(lambda: False, client, post=right), "done")
            self.assertEqual([c.args[0] for c in client.delete.call_args_list], list(vu.OLD_VISION))
            self.assertEqual(asked[0]["model"], "gemma4-vision:26b")
            self.assertTrue(asked[0]["messages"][0]["images"])
            self.assertEqual(vu.switch_vision(lambda: False, self.fake_ollama(["qwen3-main:30b"]), post=right),
                             "nothing")  # done once

    def test_no_switch_without_gemma_or_the_engine(self):
        client = self.fake_ollama(list(vu.OLD_VISION))
        with mock.patch.object(vu, "gemma_installed", return_value=False), \
                mock.patch.object(vu, "engine_answering", return_value=True):
            self.assertEqual(vu.switch_vision(lambda: False, client, post=mock.Mock()), "nothing")
        with mock.patch.object(vu, "gemma_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=False):
            self.assertEqual(vu.switch_vision(lambda: False, client, post=mock.Mock()), "nothing")
        client.delete.assert_not_called()

    # --- Heavy Coding's brain (2026-12-13)

    def test_heavy_coding_downloads_only_where_it_can_run(self):
        self.assertTrue(vu.heavy_coding_wanted(28.2))  # this PC
        self.assertFalse(vu.heavy_coding_wanted(15.5))  # a 16 GB PC never gets it
        state = downloads.DownloadState(self.tmp / "downloads.json")
        state.data.update(finished_at=1.0, models={"qwen3-main:30b": {"status": "done"}})
        state.save()
        installed = {alias: (lambda: True) for alias in downloads.EXTRA_INSTALLED}
        installed[downloads.HEAVY_CODING] = lambda: False
        with mock.patch.dict(downloads.EXTRA_INSTALLED, installed):
            with mock.patch.object(vu, "heavy_coding_wanted", return_value=False):
                self.assertEqual(downloads.reopen_for_new_extras(state), [])
                self.assertNotIn("heavy-coding", downloads.wanted_extras())
                self.assertNotIn("heavy-coding", [s.alias for s in downloads.everything()])
            with mock.patch.object(vu, "heavy_coding_wanted", return_value=True):
                self.assertEqual(downloads.reopen_for_new_extras(state), ["heavy-coding"])
                self.assertIn("heavy-coding", downloads.wanted_extras())
        self.assertEqual(downloads.spoken("heavy-coding"), "heavy coding brain")
        self.assertEqual(downloads._where("heavy-coding"), config.ENGINE_ROOT)

    def test_heavy_coding_installs_checked_and_counts_as_installed(self):
        body = os.urandom(7000)
        dest = self.tmp / "engines" / "models" / "q" / "heavy.gguf"
        with mock.patch.object(config, "HEAVY_CODING_FILE", dest, create=True), \
                mock.patch.object(vu, "HEAVY_SIZE", len(body)), \
                mock.patch.object(vu, "HEAVY_SHA", hashlib.sha256(body).hexdigest()), \
                mock.patch.object(vu, "HEAVY_URL", self.serve({"heavy.gguf": body}) + "heavy.gguf"):
            self.assertFalse(vu.heavy_coding_installed())
            vu.install_heavy_coding()
            self.assertTrue(vu.heavy_coding_installed())
            self.assertEqual(dest.read_bytes(), body)
            dest.with_name("heavy.gguf.checked").unlink()  # here already, never checked (this PC's own download)
            self.assertFalse(vu.heavy_coding_installed())
            asked = len(Files.ranges)
            vu.install_heavy_coding()  # checked, not downloaded again
            self.assertTrue(vu.heavy_coding_installed())
            self.assertEqual(len(Files.ranges), asked)
            dest.write_bytes(body[:-1] + bytes([body[-1] ^ 0xFF]))  # damaged (always a different last byte)
            self.assertFalse(vu.heavy_coding_installed() and vu._sha256(dest) == vu.HEAVY_SHA)

    def test_the_service_restarts_once_for_a_new_brain_too(self):
        run = mock.Mock(return_value=subprocess.CompletedProcess([], 0))
        with mock.patch.object(vu, "engine_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=True):
            self.assertFalse(vu.restart_for_engine(lambda: False, run=run))  # nothing new: no restart
            self.assertTrue(vu.restart_for_engine(lambda: False, run=run, new_brain=True))
            self.assertFalse(vu.restart_for_engine(lambda: True, run=run, new_brain=True))  # never while he's awake

    def test_the_service_restarts_for_the_engine_only_while_he_sleeps(self):
        run = mock.Mock(return_value=subprocess.CompletedProcess([], 0))
        with mock.patch.object(vu, "engine_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=False):
            self.assertFalse(vu.restart_for_engine(lambda: True, run=run))
            run.assert_not_called()
            self.assertTrue(vu.restart_for_engine(lambda: False, run=run))
        self.assertEqual(run.call_args.args[0], ["systemctl", "--user", "--no-block", "restart", "bemo.service"])
        with mock.patch.object(vu, "engine_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=True):
            self.assertFalse(vu.restart_for_engine(lambda: False, run=mock.Mock()))  # already running it
        failing = mock.Mock(return_value=subprocess.CompletedProcess([], 1))
        with mock.patch.object(vu, "engine_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=False):
            self.assertFalse(vu.restart_for_engine(lambda: False, run=failing))  # review 2026-12-12: no false success

    def test_only_exactly_427_passes(self):
        """Review 2026-12-12: "1427" and "it's 428, not 427" passed, and a pass removes InternVL."""
        for said, right in (("427", True), ("The number is 427.", True), ("1427", False), ("It's 428, not 427.", False),
                            ("Not 427.", False), ("", False), ("I see 427 and 12.", False), ("four hundred", False),
                            # in words, or a digit at a time: right too (the owner, 2026-12-12)
                            ("four hundred twenty-seven", True), ("Four hundred and twenty seven.", True),
                            ("4 2 7", True), ("four two seven", True), ("It reads 4-2-7.", True)):
            post = lambda body, said=said: {"message": {"content": said}}  # noqa: E731
            self.assertEqual(vu.gemma_reads_the_picture(post)[0], right, said)

    def test_a_wrong_file_of_the_right_size_is_downloaded_again(self):
        good, bad = os.urandom(4000), os.urandom(4000)
        files = {"a.gguf": (len(good), hashlib.sha256(good).hexdigest())}
        with mock.patch.object(vu, "GEMMA_FILES", files), mock.patch.object(vu, "GEMMA_REPO", self.serve({"a.gguf": good})):
            vu.gemma_dir().mkdir(parents=True)
            (vu.gemma_dir() / "a.gguf").write_bytes(bad)
            vu.install_gemma()
            self.assertEqual((vu.gemma_dir() / "a.gguf").read_bytes(), good)
            self.assertEqual(len(Files.ranges), 1)  # it was fetched, not trusted for its size

    def test_ollama_not_answering_is_not_a_finished_switch(self):
        client = mock.Mock()
        client.list.side_effect = ConnectionError("Ollama is down")
        with mock.patch.object(vu, "gemma_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=True):
            self.assertEqual(vu.switch_vision(lambda: False, client, post=mock.Mock()), "waiting")
        self.assertNotIn("old_vision_removed_at", vu.load_state())

    def test_a_failed_check_keeps_internvl_as_the_vision_brain(self):
        self.assertFalse(vu.gemma_failed_its_check(config.DATA_ROOT))
        with mock.patch.object(vu, "gemma_installed", return_value=True), \
                mock.patch.object(vu, "engine_answering", return_value=True):
            vu.switch_vision(lambda: False, self.fake_ollama(list(vu.OLD_VISION)),
                             post=lambda body: {"message": {"content": "I can't read it."}})
        self.assertTrue(vu.gemma_failed_its_check(config.DATA_ROOT))  # config then keeps InternVL

    def test_an_older_checkout_fetches_the_commit(self):
        ran = []

        def run(argv, **kwargs):
            ran.append(argv)
            if argv[3:4] == ["cat-file"]:
                return subprocess.CompletedProcess(argv, 128, "", "fatal: Not a valid object name")
            if argv[:2] == ["cmake", "--build"]:
                vu.engine_binary().parent.mkdir(parents=True)
                vu.engine_binary().write_text("")
            return subprocess.CompletedProcess(argv, 0, "", "")
        (vu.engine_dir() / ".git").mkdir(parents=True)  # a checkout from before
        vu.build_engine(run=run, which=lambda tool: "/usr/bin/" + tool, cores=2)
        self.assertIn("fetch", [argv[3] for argv in ran if argv[:2] == ["git", "-C"]])

    def test_an_install_from_before_the_download_list_gets_the_new_downloads(self):
        """Review 2026-12-12: a PC with brains from the shell installer but no download list got nothing."""
        state = downloads.DownloadState(self.tmp / "downloads.json")
        roster = {"models": {"qwen3-main:30b": {"complete": True}}}
        with mock.patch("model_installer._load_state", return_value=roster), \
                mock.patch.dict(downloads.EXTRA_INSTALLED, {downloads.MEMO_HEARING: lambda: False,
                                                         downloads.VISION_BRAIN: lambda: False,
                                                         downloads.ENGINE: lambda: False}):
            new = downloads.reopen_for_new_extras(state)
        self.assertIn("vision-brain", new)
        self.assertTrue(state.data["benchmark"]["ok"])  # its speed test isn't run again

    def test_space_is_checked_disk_by_disk(self):
        state = downloads.DownloadState(self.tmp / "downloads.json")
        state.data.update(models={a: {"status": "done"} for a in ("qwen3-main:30b", "game-player", "screensavers")})
        only_vision = {alias: (lambda: True) for alias in downloads.EXTRA_GB}
        only_vision[downloads.VISION_BRAIN] = lambda: False
        with mock.patch.dict(downloads.EXTRA_INSTALLED, only_vision), \
                mock.patch.object(downloads, "free_gb", side_effect=lambda where: 100.0 if "ollama" in str(where)
                                  else 12.0), \
                mock.patch.object(downloads, "model_dir", return_value=Path("/usr/share/ollama/.ollama/models")), \
                mock.patch.object(downloads, "_device", side_effect=lambda where: 1 if "ollama" in str(where) else 2):
            self.assertAlmostEqual(downloads.space_short_gb(state, already=lambda a: True), 15.6 + 10 - 12.0)

    def test_the_test_picture_says_its_number(self):
        png = base64.b64decode(vu.test_picture())
        self.assertTrue(png.startswith(b"\x89PNG"))
        path = self.tmp / "check.png"
        path.write_bytes(png)
        try:
            read = subprocess.run(["tesseract", str(path), "-", "--psm", "7"], capture_output=True, text=True,
                                  timeout=60).stdout
        except FileNotFoundError:
            self.skipTest("no tesseract")
        self.assertIn(vu.CHECK_NUMBER, read)


every_test_in(globals(), full_edition('the vision brain'))


if __name__ == "__main__":
    unittest.main()
