"""BMO Lite's folder on Windows and what his installer fetches into it (2026-12-23, systems/windows_install.py):
pinned downloads checked against their SHA-256, going on from where one stopped, unpacked whole or not at all, and the
layout where config looks for his engine and brain. On made-up downloads; under Wine with the real ones too."""
import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

import config  # noqa: E402
from systems import windows_install as wi  # noqa: E402


class Reply(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status


class Server:
    """urlopen for one file: honours Range unless told not to, and can drop the first connection."""

    def __init__(self, data, ranges=True, drop_first=False):
        self.data, self.ranges, self.drop_first, self.asked = data, ranges, drop_first, []

    def __call__(self, request, timeout=None):
        wanted = request.get_header("Range")
        self.asked.append(wanted)
        if self.drop_first:
            self.drop_first = False
            raise ConnectionResetError("reset")
        start = int(wanted[6:-1]) if wanted and self.ranges else 0
        return Reply(self.data[start:], 206 if start else 200)


def piece_for(data, place, **more):
    return wi.Piece("thing", "the thing", "https://example.test/files/thing.bin", len(data),
                    hashlib.sha256(data).hexdigest(), place, **more)


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for name, value in (("RECORD", self.tmp / "installed.json"), ("DOWNLOADS", self.tmp / "downloads"),
                            ("SEVEN_ZIP", self.tmp / "tools" / "7zr.exe")):
            patch = mock.patch.object(wi, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_his_tools_go_first_on_path_each_once(self):
        ffmpeg, mpv = self.tmp / "ffmpeg" / "bin", self.tmp / "mpv"
        ffmpeg.mkdir(parents=True)
        mpv.mkdir()
        folders = (ffmpeg, mpv, self.tmp / "dolphin")   # Dolphin not unpacked: left out
        path = wi.tool_path(os.pathsep.join(["system", str(mpv)]), folders)
        self.assertEqual(path.split(os.pathsep), [str(ffmpeg), "system", str(mpv)])
        self.assertEqual(wi.tool_path("", folders).split(os.pathsep), [str(ffmpeg), str(mpv)])

    def test_a_download_is_checked_and_goes_on_from_where_it_stopped(self):
        data = os.urandom(3 * wi.CHUNK + 5)
        piece = piece_for(data, self.tmp / "brain.gguf")
        part = piece.place.with_name("brain.gguf.part")
        part.write_bytes(data[:wi.CHUNK])   # the last try stopped here
        server, seen = Server(data), []
        self.assertTrue(wi.install(piece, progress=lambda p, have: seen.append(have), opener=server))
        self.assertEqual(piece.place.read_bytes(), data)
        self.assertEqual(server.asked, [f"bytes={wi.CHUNK}-"])
        self.assertEqual(seen[-1], len(data))
        self.assertFalse(part.exists())
        self.assertTrue(wi.installed(piece))
        self.assertFalse(wi.install(piece, opener=server))   # there already: nothing fetched
        self.assertEqual(len(server.asked), 1)

    def test_a_server_that_sends_it_all_again_starts_it_over(self):
        data = os.urandom(5000)
        piece = piece_for(data, self.tmp / "voice.onnx")
        piece.place.with_name("voice.onnx.part").write_bytes(b"x" * 100)
        wi.install(piece, opener=Server(data, ranges=False))
        self.assertEqual(piece.place.read_bytes(), data)

    def test_a_dropped_connection_is_tried_again(self):
        data = os.urandom(5000)
        piece, naps = piece_for(data, self.tmp / "voice.onnx"), []
        wi.fetch(piece, piece.place, opener=Server(data, drop_first=True), sleep=naps.append)
        self.assertEqual((piece.place.read_bytes(), naps), (data, [5]))
        with self.assertRaises(wi.DownloadError):
            wi.fetch(replace(piece, place=self.tmp / "other"), self.tmp / "other",
                     opener=mock.Mock(side_effect=OSError("no internet")), sleep=naps.append)

    def test_a_file_that_doesnt_match_its_checksum_is_never_used(self):
        data = os.urandom(5000)
        piece = replace(piece_for(data, self.tmp / "engine.exe"), sha256="0" * 64)
        with self.assertRaises(wi.DownloadError) as caught:
            wi.install(piece, opener=Server(data))
        self.assertIn("checksum", str(caught.exception))
        self.assertFalse(piece.place.exists())
        self.assertFalse(piece.place.with_name("engine.exe.part").exists())
        self.assertFalse(wi.installed(piece))

    def zipped(self, files):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as made:
            for name, text in files.items():
                made.writestr(name, text)
        return out.getvalue()

    def test_an_archive_is_unpacked_into_its_folder_without_its_top_folder(self):
        data = self.zipped({"ffmpeg-9.1/bin/ffmpeg.exe": "new", "ffmpeg-9.1/LICENSE": "GPL"})
        piece = piece_for(data, self.tmp / "tools" / "ffmpeg", unpack="zip", inside="ffmpeg-9.1")
        (piece.place / "bin").mkdir(parents=True)
        (piece.place / "bin" / "ffmpeg.exe").write_text("old version")
        wi.install(piece, opener=Server(data))
        self.assertEqual((piece.place / "bin" / "ffmpeg.exe").read_text(), "new")
        self.assertEqual(sorted(p.name for p in piece.place.parent.iterdir()), ["ffmpeg"])   # nothing left over
        self.assertFalse((wi.DOWNLOADS / piece.file_name).exists())
        self.assertTrue(wi.installed(piece))

    def test_an_archive_without_what_it_should_hold_leaves_the_old_one(self):
        data = self.zipped({"something-else/readme.txt": "?"})
        piece = piece_for(data, self.tmp / "tools" / "dolphin", unpack="zip", inside="Dolphin-x64")
        piece.place.mkdir(parents=True)
        (piece.place / "Dolphin.exe").write_text("the one that works")
        with self.assertRaises(wi.DownloadError):
            wi.install(piece, opener=Server(data))
        self.assertEqual((piece.place / "Dolphin.exe").read_text(), "the one that works")
        self.assertEqual(sorted(p.name for p in piece.place.parent.iterdir()), ["dolphin"])

    def test_7z_archives_go_through_7_zips_unpacker(self):
        data = b"7z archive"
        piece = piece_for(data, self.tmp / "tools" / "mpv", unpack="7z")
        ran = []

        def run(argv, **kwargs):
            ran.append(argv)
            out = Path(argv[3][2:])
            (out / "mpv.exe").write_text("mpv")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        wi.install(piece, opener=Server(data), run=run)
        (argv,) = ran
        self.assertEqual(argv[:3], [str(wi.SEVEN_ZIP), "x", "-y"])
        self.assertEqual(argv[4], str(wi.DOWNLOADS / "thing.bin"))
        self.assertEqual((piece.place / "mpv.exe").read_text(), "mpv")

    def test_a_new_version_counts_as_not_installed_and_remove_forgets_it(self):
        data = os.urandom(100)
        piece = piece_for(data, self.tmp / "7zr.exe")
        wi.install(piece, opener=Server(data))
        newer = replace(piece, sha256="1" * 64)
        self.assertFalse(wi.installed(newer))
        wi.remove(piece)
        self.assertFalse(piece.place.exists())
        self.assertFalse(wi.installed(piece))

    def test_the_layout_is_where_config_looks_on_windows(self):
        found = wi.pieces()
        self.assertEqual(found["brain"].place.relative_to(wi.ENGINES), config.LITE_FILE.relative_to(config.ENGINE_ROOT))
        self.assertEqual(found["engine"].place.relative_to(wi.HOME), Path("engines", "llama.cpp"))
        self.assertEqual(found["voice"].place, Path(config.PIPER_MODEL_PATH))
        self.assertEqual(found["voice-config"].place, Path(str(config.PIPER_MODEL_PATH) + ".json"))
        self.assertEqual(wi.data_root(), Path(config.DATA_ROOT))
        in_tools = {piece.place.name for piece in found.values() if piece.place.parent == wi.TOOLS}
        for folder in wi.TOOL_FOLDERS:   # each folder on his PATH is one his installer fills
            self.assertIn(folder.relative_to(wi.TOOLS).parts[0], in_tools)
        self.assertEqual(list(found)[:4], ["uv", "git", "openssh", "7zr"])   # 7-Zip's unpacker before the .7z ones
        self.assertEqual(wi.SSH_KEYGEN.parent, found["openssh"].place)
        for piece in found.values():
            self.assertRegex(piece.sha256, "^[0-9a-f]{64}$")
            self.assertTrue(piece.url.startswith("https://"))
            self.assertNotIn("/resolve/main/", piece.url)   # pinned, never a file that can change


class DownloaderOnWindowsTest(unittest.TestCase):
    """BMO's own downloader (systems/downloads.py) fetches a missing piece again: Lite's brain as its file, the engine
    and the game player as their pinned downloads."""

    def setUp(self):
        from systems import downloads
        self.downloads = downloads
        patch = mock.patch.object(downloads, "ON_WINDOWS", True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_lite_brain_is_its_file_not_an_ollama_pull(self):
        d = self.downloads
        with mock.patch.object(wi, "installed", return_value=True) as checked:
            no_ollama = mock.Mock(show=mock.Mock(side_effect=AssertionError))
            self.assertTrue(d.installed(config.LITE_MODEL, client=no_ollama))
        self.assertEqual(checked.call_args.args[0].name, "brain")
        self.assertTrue(d._windows_brain(config.LITE_MODEL))
        self.assertFalse(d._windows_brain("qwen3-main:30b"))
        self.assertEqual(d._where(config.LITE_MODEL), Path(config.ENGINE_ROOT))

    def test_its_download_shows_progress_like_a_pull(self):
        d = self.downloads
        state = d.DownloadState(Path(tempfile.mkdtemp()) / "downloads.json")
        spec = SimpleNamespace(alias=config.LITE_MODEL)
        ticks = iter(range(0, 100, 3))

        def install(piece, progress=None, **_):
            for have in (piece.size // 2, piece.size // 2 + 10, piece.size):
                progress(piece, have)
            return True

        with mock.patch.object(wi, "install", side_effect=install):
            d.download(spec, state, client=mock.Mock(pull=mock.Mock(side_effect=AssertionError)),
                       clock=lambda: next(ticks))
        saved = state.models()[config.LITE_MODEL]
        size = wi.pieces()["brain"].size
        self.assertEqual((saved["status"], saved["total"], saved["completed"]), (d.DONE, size, size))

    def test_the_engine_and_game_player_are_the_pinned_downloads(self):
        d = self.downloads
        for table in (d.EXTRA_INSTALLED, d.EXTRAS, d.EXTRA_DISK):
            patch = mock.patch.dict(table)
            patch.start()
            self.addCleanup(patch.stop)
        d.use_windows_downloads()   # what loading it does on Windows
        installed, done = [], []
        with mock.patch.object(wi, "installed", side_effect=lambda piece: installed.append(piece.name) or True), \
                mock.patch.object(wi, "install", side_effect=lambda piece, **_: done.append(piece.name)):
            self.assertTrue(d.EXTRA_INSTALLED[d.ENGINE]())
            self.assertTrue(d.EXTRA_INSTALLED[d.GAME_PLAYER]())
            d.EXTRAS[d.ENGINE]()
            d.EXTRAS[d.GAME_PLAYER]()
        self.assertEqual(installed, ["engine", "7zr", "dolphin"])
        self.assertEqual(done, ["engine", "7zr", "dolphin"])
        self.assertEqual(d.EXTRA_DISK[d.GAME_PLAYER], wi.TOOLS)


if __name__ == "__main__":
    unittest.main()
