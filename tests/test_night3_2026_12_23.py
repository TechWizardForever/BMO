"""The night of 2026-12-22 to 23: other Linux for real (package lists checked against Ubuntu 26.04, Mint 27, Debian 12
and 13), and what came with it."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import host, updates  # noqa: E402
from systems.updates import Updater  # noqa: E402
from windows_skips import full_edition, linux_only  # noqa: E402


def names(path):
    return [w for line in (ROOT / path).read_text().splitlines() for w in line.split("#")[0].split()]


@linux_only("Linux distributions' package tools")
class LinuxPackageNames(unittest.TestCase):
    def test_no_name_that_newer_releases_dropped(self):
        # One name apt can't find stops install.sh (set -e) and rolls every update back: policykit-1 is gone from
        # Ubuntu 26.04 (so Mint 27) and Debian 13, software-properties-common from Debian 13, and BMO never used it.
        wanted = names("installer/apt-packages.txt")
        for gone in ("policykit-1", "software-properties-common"):
            self.assertNotIn(gone, wanted)
        self.assertIn("pkexec", wanted)  # what BMO's administrator prompt runs
        self.assertIn("polkitd", wanted)
        self.assertEqual(host.PACKAGES["pkexec"], "pkexec")  # the "install X" advice names a package that exists

    def run_coding_block(self, failing):
        """install.sh's coding-languages step, with sudo apt-get faked: `failing` names never install, and neither
        does a group of packages that includes one of them."""
        text = (ROOT / "install.sh").read_text()
        start = text.index('  CODING_PACKAGES="$(grep')
        end = text.index("\n  fi\n", start) + len("\n  fi\n")
        folder = Path(tempfile.mkdtemp())
        (folder / "installer").mkdir()
        (folder / "installer" / "apt-packages-coding.txt").write_text("# x\nnodejs rustc-1.97 cargo-1.97 golang-go\n")
        log = folder / "log"
        script = ("set -euo pipefail\n"
                  f'SCRIPT_DIR="{folder}"\n'
                  f'sudo() {{ shift 3; echo "$*" >> "{log}"; for p in "$@"; do '
                  f'case " {" ".join(failing)} " in *" $p "*) return 100;; esac; done; }}\n' + text[start:end])
        done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return log.read_text().splitlines(), done.stderr

    def test_install_sh_installs_the_rest_when_one_coding_language_is_missing(self):
        # Debian has no rustc-1.97: that one name left out JavaScript, Go and Java as well. Now each goes on its own,
        # with Debian's own rustc and cargo.
        calls, err = self.run_coding_block(["rustc-1.97", "cargo-1.97"])
        self.assertEqual(calls[0], "nodejs rustc-1.97 cargo-1.97 golang-go")
        for single in ("nodejs", "rustc-1.97", "rustc", "cargo-1.97", "cargo", "golang-go"):
            self.assertIn(single, calls)
        self.assertNotIn("WARNING", err)  # everything that exists got in
        calls, err = self.run_coding_block(["golang-go"])
        self.assertNotIn("rustc", calls)  # no stand-in when the versioned one installed
        self.assertIn("WARNING: some coding languages didn't install", err)
        calls, err = self.run_coding_block([])
        self.assertEqual(calls, ["nodejs rustc-1.97 cargo-1.97 golang-go"])  # one apt run as before, on Mint

    def test_the_updater_installs_each_with_debians_rust_standing_in(self):
        folder = Path(tempfile.mkdtemp())
        fake = folder / "apt-get"
        log = folder / "log"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\ncase "$*" in *rustc-1.97*|*cargo-1.97*) exit 100;; esac\n')
        fake.chmod(0o755)
        command = updates._APT_INSTALL_EACH.replace("/usr/bin/apt-get", str(fake))
        subprocess.run(["sh", "-c", command, "test", "nodejs", "rustc-1.97", "cargo-1.97"], check=True, timeout=30)
        installed = [line.split(" install -- ")[1] for line in log.read_text().splitlines() if " install -- " in line]
        self.assertEqual(installed, ["nodejs rustc-1.97 cargo-1.97", "nodejs", "rustc-1.97", "rustc", "cargo-1.97",
                                     "cargo"])

    def updater(self, installed, apt_has):
        app = Path(tempfile.mkdtemp())
        (app / "installer").mkdir()
        (app / "installer" / "apt-packages-coding.txt").write_text("# x\nnodejs rustc-1.97 cargo-1.97\n")
        (app / "installer" / "coding-packages.lock").write_text("")

        def run(argv, **k):
            if argv[0] == "dpkg-query":
                return mock.Mock(returncode=0, stdout="".join(f"{n} install ok installed\n" for n in argv[3:]
                                                              if n in installed), stderr="")
            if argv[:2] == ["apt-cache", "policy"]:
                out = f"{argv[2]}:\n  Installed: (none)\n  Candidate: 1.97.0\n" if argv[2] in apt_has else ""
                return mock.Mock(returncode=0, stdout=out, stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")
        return Updater(app, app / "data", run=run)

    def test_debians_own_rust_counts_so_updates_stop_asking(self):
        # On Debian rustc-1.97 never comes: with its plain rustc and cargo in, an update no longer asks for them.
        debian = self.updater(installed={"nodejs", "rustc", "cargo"}, apt_has=set())
        self.assertEqual(debian.missing_coding_packages()[0], [])
        nothing_yet = self.updater(installed={"nodejs"}, apt_has=set())
        self.assertEqual(nothing_yet.missing_coding_packages()[0], ["rustc-1.97", "cargo-1.97"])  # the stand-in comes
        # Mint has the versioned Rust: an old plain rustc there doesn't stand in for it
        mint = self.updater(installed={"nodejs", "rustc", "cargo"}, apt_has={"rustc-1.97", "cargo-1.97"})
        self.assertEqual(mint.missing_coding_packages()[0], ["rustc-1.97", "cargo-1.97"])


def in_edition(code, lite=True, extra_env=None):
    """Run `code` in a fresh Python with BMO's data folder made Lite (or not); its printed lines."""
    data = Path(tempfile.mkdtemp())
    if lite:
        (data / "edition").write_text("lite\n")
    env = {k: v for k, v in os.environ.items() if k != "BEMO_EDITION"}
    env.update(BEMO_DATA_DIR=str(data), **(extra_env or {}))
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return done.stdout.splitlines()


@linux_only("Linux distributions' package tools")
class FedoraAndArch(unittest.TestCase):
    """Roadmap #2 (2026-12-23): BMO's Linux packages by Fedora's, Arch's and openSUSE's names, checked against their
    real lists."""

    def test_each_linux_gets_its_own_names(self):
        sys.path.insert(0, str(ROOT / "installer"))
        import system_packages as sp
        debian = sp.read_list(ROOT / "installer" / "apt-packages.txt")
        self.assertEqual(sp.names(debian, "apt"), debian)  # Debian, Ubuntu and Mint: unchanged
        fedora, arch = sp.names(debian, "dnf"), sp.names(debian, "pacman")
        for wanted in ("python3-devel", "polkit", "lm_sensors", "xorg-x11-server-Xvfb", "gcc-c++", "ffmpeg-free",
                       "python3-gobject", "python3-tkinter", "xrandr"):
            self.assertIn(wanted, fedora)
        for wanted in ("polkit", "base-devel", "python-gobject", "tk", "xorg-xrandr", "tesseract-data-eng"):
            self.assertIn(wanted, arch)
        for gone in ("python3-venv", "pkexec", "polkitd", "build-essential", "x11-xserver-utils"):
            self.assertNotIn(gone, fedora + arch)
        self.assertEqual(len(fedora), len(set(fedora)))
        self.assertEqual(sp.names(["xprintidle"], "dnf"), [])  # Fedora hasn't got it; BMO's own idle check then
        have = lambda *tools: (lambda tool: f"/usr/bin/{tool}" if tool in tools else None)
        self.assertEqual(sp.manager(have("apt-get", "pacman")), "apt")  # Debian's pacman is a game, not this
        self.assertEqual(sp.manager(have("dnf")), "dnf")
        self.assertEqual(sp.manager(have("pacman")), "pacman")
        self.assertEqual(sp.manager(have()), "")
        self.assertEqual(sp.installed_from("dnf", "polkit installed\npackage gtk3 is not installed\n"), {"polkit"})
        self.assertEqual(sp.installed_from("pacman", "polkit 127-1\n"), {"polkit"})

    def test_opensuse_by_its_own_names_checked_by_what_provides_them(self):
        sys.path.insert(0, str(ROOT / "installer"))
        import system_packages as sp
        debian = sp.read_list(ROOT / "installer" / "apt-packages.txt")
        suse = sp.names(debian, "zypper")
        for wanted in ("python3-atspi", "python3-gobject", "typelib-1_0-Gtk-3_0", "sensors", "polkit", "xrandr",
                       "dbus-1-daemon", "tesseract-ocr-traineddata-eng", "xorg-x11-server-Xvfb", "gcc-c++", "python3-tk"):
            self.assertIn(wanted, suse)
        for gone in ("python3-venv", "pkexec", "polkitd", "build-essential", "x11-xserver-utils", "dbus-x11", "lm-sensors"):
            self.assertNotIn(gone, suse)
        self.assertEqual(len(suse), len(set(suse)))
        have = lambda *tools: (lambda tool: f"/usr/bin/{tool}" if tool in tools else None)
        self.assertEqual(sp.manager(have("zypper")), "zypper")
        self.assertEqual(sp.manager(have("dnf", "zypper")), "dnf")
        # python3-atspi is what python313-atspi provides: rpm asked what provides each, by a stand-in rpm here
        tools = Path(tempfile.mkdtemp())
        (tools / "rpm").write_text('#!/bin/sh\n[ "$1 $2 $3" = "-q --whatprovides python3-atspi" ]\n')
        (tools / "rpm").chmod(0o755)
        check = sp.installed_check("zypper", ["python3-atspi", "sensors"])
        done = subprocess.run(check, capture_output=True, text=True, env=dict(os.environ, PATH=f"{tools}:/usr/bin:/bin"))
        self.assertEqual(sp.installed_from("zypper", done.stdout), {"python3-atspi"})

    def updater(self, kind, installed):
        app = Path(tempfile.mkdtemp())
        (app / "installer").mkdir()
        (app / "installer" / "apt-packages.txt").write_text("# x\npython3-venv lm-sensors pkexec polkitd xvfb\n")
        calls = []

        def run(argv, **k):
            calls.append(argv)
            if argv[0] in ("rpm", "pacman"):
                names = [a for a in argv[1:] if not a.startswith("-") and "%" not in a]
                out = "".join(f"{n} installed\n" if argv[0] == "rpm" else f"{n} 1-1\n" for n in names if n in installed)
                return mock.Mock(returncode=0, stdout=out, stderr="")
            if argv[:2] == ["sh", "-c"] and "--whatprovides" in argv[2]:  # openSUSE's check
                return mock.Mock(returncode=0, stdout="".join(f"{n} installed\n" for n in argv[4:] if n in installed),
                                 stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")
        updater = Updater(app, app / "data", run=run)
        updater.package_manager = kind
        return updater, calls

    def test_the_updater_checks_and_installs_with_each_linuxs_tool(self):
        updater, calls = self.updater("dnf", installed={"polkit"})
        self.assertEqual(updater.missing_system_packages(), ["lm-sensors", "xvfb"])  # by Fedora's names
        self.assertEqual(calls[0][:2], ["rpm", "-q"])
        updater._install_system_packages(lambda *a: None)
        install = next(argv for argv in calls if argv[0] == "/usr/bin/pkexec")
        self.assertIn("/usr/bin/dnf install -y", install[4])
        self.assertEqual(install[-2:], ["lm_sensors", "xorg-x11-server-Xvfb"])  # capitals and _ are allowed
        updater, calls = self.updater("pacman", installed={"polkit", "lm_sensors", "xorg-server-xvfb"})
        self.assertEqual(updater.missing_system_packages(), [])
        self.assertEqual(calls[0][:2], ["pacman", "-Q"])
        updater, calls = self.updater("zypper", installed={"polkit"})
        self.assertEqual(updater.missing_system_packages(), ["lm-sensors", "xvfb"])  # by openSUSE's names
        updater._install_system_packages(lambda *a: None)
        install = next(argv for argv in calls if argv[0] == "/usr/bin/pkexec")
        self.assertIn("/usr/bin/zypper --non-interactive install", install[4])
        self.assertEqual(install[-2:], ["sensors", "xorg-x11-server-Xvfb"])

    def test_rpm_fusions_ffmpeg_stands_in_for_fedoras(self):
        # 2026-12-23: the two conflict; with RPM Fusion's in, asking dnf for ffmpeg-free failed the whole install
        sys.path.insert(0, str(ROOT / "installer"))
        import system_packages as sp
        self.assertEqual(sp.installed_check("dnf", ["ffmpeg-free", "gcc"])[-3:], ["ffmpeg-free", "gcc", "ffmpeg"])
        self.assertEqual(sp.installed_from("dnf", "ffmpeg installed\n"), {"ffmpeg", "ffmpeg-free"})
        self.assertEqual(sp.installed_from("dnf", "package ffmpeg is not installed\n"), set())
        fake = lambda have: lambda argv, **k: mock.Mock(  # noqa: E731
            stdout="".join(f"{n} installed\n" for n in argv[4:] if n in have))
        self.assertEqual(sp.missing(["ffmpeg-free", "gcc"], "dnf", run=fake({"ffmpeg"})), ["gcc"])
        self.assertEqual(sp.missing(["ffmpeg-free", "gcc"], "dnf", run=fake({"gcc"})), ["ffmpeg-free"])
        self.assertEqual(sp.missing(["a", "b"], "dnf", run=mock.Mock(side_effect=OSError)), ["a", "b"])  # can't tell
        updater, calls = self.updater("dnf", installed={"polkit", "lm_sensors", "xorg-x11-server-Xvfb", "ffmpeg"})
        (updater.app / "installer" / "apt-packages.txt").write_text("lm-sensors pkexec xvfb ffmpeg\n")
        self.assertEqual(updater.missing_system_packages(), [])  # RPM Fusion's counts: no ffmpeg-free asked for
        updater, calls = self.updater("dnf", installed={"polkit", "lm_sensors", "xorg-x11-server-Xvfb"})
        (updater.app / "installer" / "apt-packages.txt").write_text("lm-sensors pkexec xvfb ffmpeg\n")
        self.assertEqual(updater.missing_system_packages(), ["ffmpeg"])  # neither: Fedora's own, as before

    def test_install_sh_adds_the_full_ffmpeg_for_movies(self):
        # 2026-12-23: every kind of the owner's movies is H.265; Fedora's and openSUSE's own ffmpeg can't play it
        text = (ROOT / "install.sh").read_text()
        block = text[text.index("  # Movies (2026-12-23)"):text.index('  CODING_PACKAGES="$(pkg_names --missing')]
        for piece in ('[ "${BEMO_SKIP_MOVIE_CODECS:-0}" != "1" ]',
                      'rpm -q ffmpeg-free >/dev/null 2>&1 && ! rpm -q ffmpeg >/dev/null 2>&1',
                      "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm",
                      "sudo dnf swap -y ffmpeg-free ffmpeg --allowerasing",
                      "^ID=\"?opensuse-tumbleweed\"?$",
                      "https://ftp.gwdg.de/pub/linux/misc/packman/suse/openSUSE_Tumbleweed/",
                      'install --from "$PACKMAN" --allow-vendor-change $FFMPEG_PARTS'):
            self.assertIn(piece, block)
        self.assertLess(text.index("pkg_names --missing celluloid"), text.index("  # Movies (2026-12-23)"))
        done = subprocess.run(["bash", "-n", str(ROOT / "install.sh")], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_install_sh_has_a_way_for_fedora_and_arch(self):
        text = (ROOT / "install.sh").read_text()
        block = text[text.index('PKG_MANAGER="$(python3'):text.index("# Ollama at the version BMO is tested with")]
        for piece in ('sudo dnf install -y "$@"', 'sudo pacman -S --needed --noconfirm "$@"',
                      'sudo zypper --non-interactive install "$@"',
                      'pkg_names --missing "$SCRIPT_DIR/installer/apt-packages.txt"', "configure-autologin"):
            self.assertIn(piece, block)
        apt_part = text[text.index("if command -v apt-get >/dev/null 2>&1; then\n  echo"):text.index('PKG_MANAGER="$(python3')]
        self.assertNotIn("pkg_install", apt_part)  # Debian, Ubuntu and Mint go the apt way as before
        self.assertIn('elif command -v pacman >/dev/null 2>&1; then sudo pacman -Sy --needed --noconfirm python', text)
        self.assertIn('elif command -v zypper >/dev/null 2>&1; then sudo zypper --non-interactive install python3', text)


class LiteEdition(unittest.TestCase):
    """Roadmap #5 (2026-12-23): one small brain and no project mode, for a 16 GB PC, made by install.sh --lite."""

    def test_which_bmo(self):
        from systems import edition
        data = Path(tempfile.mkdtemp())
        self.assertEqual(edition.edition(data, env={}, os_name="posix"), "full")
        (data / "edition").write_text("lite\n")
        self.assertEqual(edition.edition(data, env={}, os_name="posix"), "lite")
        self.assertEqual(edition.edition(data, env={"BEMO_EDITION": "full"}, os_name="posix"), "full")  # one run as full
        (data / "edition").write_text("something else")
        self.assertEqual(edition.edition(data, env={}, os_name="posix"), "full")
        self.assertEqual(edition.edition(data, env={"BEMO_EDITION": "LITE"}, os_name="posix"), "lite")
        # Windows is Lite only (2026-12-23), whatever's said or written
        self.assertEqual(edition.edition(data, env={"BEMO_EDITION": "full"}, os_name="nt"), "lite")

    @linux_only("Windows lists the brain's file for its engine")
    def test_lite_has_one_small_brain_in_8192_of_room(self):
        out = in_edition(
            "import config as c\n"
            "n = c.MODEL_PROFILES['normal']\n"
            "print(c.LITE, n['model'], n['num_ctx'], n['num_predict'], n['reply_reserve'], sorted(c.ENGINE_MODELS))\n"
            "print(sorted(k for k, v in c.MODEL_PROFILES.items() if v.get('not_in_lite')), 'heavy-coding' in c.MODEL_PROFILES)\n"
            "print(c.ENABLE_GAME_SUBSYSTEM, c.ENABLE_GUI_VISION, c.ENABLE_WINDOWS_SCR_SCREENSAVERS, n['route_signals'])\n"
            "print(c.COMPACT_TOKENS, c.compact_tokens_for('normal'))\n"
            "p = n['system_prompt']\n"
            "print(c.LITE_PLAY in p, 'warm, curious, lightly mischievous' in p, 'project notes' in p,"
            " 'specialist' in p or 'Supervisor user approval' in p or 'route' in p.lower(), 'specialists' in c.GROUNDING_RULE)\n"
            "print(c.ENGINE_MODELS[c.LITE_MODEL])\n")
        self.assertEqual(out[0], "True nemotron-lite:4b 8192 1024 1024 ['nemotron-lite:4b']")
        left_out, heavy_here = out[1].rsplit(" ", 1)  # Heavy Coding is there only on a PC with its brain
        self.assertEqual(left_out, str(["coding", "deep-vision", "emergency", "engineering"]
                                       + (["heavy-coding"] if heavy_here == "True" else [])))
        self.assertEqual(out[2], "True False False False")  # Lite has the games (the owner, 2026-12-23)
        limit = int(out[3].split()[1])
        self.assertLessEqual(limit + 1024, 8192)  # the chat and a whole answer always fit (the owner's rule)
        # BMO's own personality and Main's rules, less what Lite hasn't got (2026-12-23: Bolt kept them all)
        self.assertEqual(out[4], "True True False False False")
        self.assertEqual(out[5], "{'ctx': 8192, 'pictures': False, 'min_available_gib': 8.0, 'label': \"Lite's brain\", "
                                 "'request': {'chat_template_kwargs': {'enable_thinking': False}}}")
        # thinking off, its picture reader left out, and 8 GB free to load (the owner: 16 GB for the PC, 8 free is enough)

    @full_edition('its full half')
    def test_lite_tells_its_brain_not_to_think_in_every_request(self):
        # 2026-12-23: through Ollama (a Lite PC without BMO's engine) Bolt thought before every answer, 7 to 31 s
        # before the first word, unless the request said think: false (0.3 to 0.6 s with it)
        code = (
            "import json, threading\n"
            "from unittest import mock\n"
            "import config as c\n"
            "from systems import chat as m\n"
            "from systems.chat import Chat\n"
            "class Client:\n"
            "    sent = []\n"
            "    def chat(self, **kw):\n"
            "        Client.sent.append(kw)\n"
            "        return iter([{'message': {'role': 'assistant', 'content': 'Hi.'}, 'done': True}])\n"
            "    def close(self):\n"
            "        pass\n"
            "x = Chat.__new__(Chat)\n"
            "x.stop_event = threading.Event(); x.chat_history = []; x.state = None\n"
            "x._visual_lock = threading.RLock(); x.active_profile_name = c.MAIN_MODEL_PROFILE\n"
            "with mock.patch.object(m.ollama, 'Client', Client):\n"
            "    x._stream_chat_round([{'role': 'user', 'content': 'hi'}], None, allow_speech=False)\n"
            "print(c.MODEL_PROFILES['normal'].get('think'), Client.sent[0].get('think', 'none'), x._think_switch())\n"
            "from systems import engine\n"
            "print(engine.to_openai_body({'messages': [], 'think': False}, {})['chat_template_kwargs'])\n")
        quiet = {"PYGAME_HIDE_SUPPORT_PROMPT": "1"}
        lite, full = in_edition(code, extra_env=quiet), in_edition(code, lite=False, extra_env=quiet)
        self.assertEqual(lite[0], "False False {'think': False}")
        self.assertEqual(lite[1], "{'enable_thinking': False}")  # on BMO's engine, the same switch
        self.assertEqual(full[0], "None none {}")  # the full BMO's requests are as before

    @full_edition('the full BMO')
    def test_the_full_bmo_is_unchanged(self):
        out = in_edition(
            "import config as c\n"
            "print(c.LITE, c.MODEL_PROFILES['normal']['model'], len(c.ENGINE_MODELS) >= 5, c.ENABLE_GAME_SUBSYSTEM,"
            " any(v.get('not_in_lite') for v in c.MODEL_PROFILES.values()), 'specialists' in c.GROUNDING_RULE)\n",
            lite=False)
        self.assertEqual(out[0], "False qwen3-main:30b True True False True")

    @full_edition('its full half')
    def test_lite_downloads_one_brain_and_needs_16_gb(self):
        out = in_edition(
            "import model_installer as m\n"
            "print([s.alias for s in m.MODELS], sum(s.approx_gb for s in m.MODELS))\n"
            "import sys; sys.path.insert(0, 'installer')\n"
            "import precheck as p\n"
            "print(p.check_memory('MemTotal: 15800000 kB', False).status, p.check_memory('MemTotal: 12000000 kB', False).detail)\n"
            "from systems import downloads as d\n"
            "print(sorted(a for a in (d.GAME_PLAYER, d.SCREENSAVERS, d.VISION_BRAIN, d.HEAVY_CODING) if d.wanted(a)))\n")
        self.assertEqual(out[0], "['nemotron-lite:4b'] 7.2")  # NVIDIA's Bolt, from its own page, checked by Ollama
        self.assertEqual(out[1], "OK 11.4 GiB; BMO's brains need about 16 GB")
        self.assertEqual(out[2], "['game-player']")  # the game emulator, and nothing else of the extras
        full = in_edition("import sys; sys.path.insert(0, 'installer')\nimport precheck as p\n"
                          "print(p.check_memory('MemTotal: 15800000 kB', False).status)\n", lite=False)
        self.assertEqual(full[0], "NOT OK")

    def test_project_mode_and_other_brains_say_lite_hasnt_got_them(self):
        out = in_edition(
            "import sys; sys.path.insert(0, 'tests')\n"
            "import command_router as r\n"
            "for said in ('project mode', 'show my projects', 'open the workbench', 'create a project called bird house',"
            " 'move this chat into a project', 'what are my projects', 'switch to the coding brain',"
            " 'ask the engineering brain to design a bracket', 'what time is it', 'tell me about the solar system'):\n"
            "    print(said, '|', *r.route(said))\n")
        said = {line.split(" | ")[0]: line.split(" | ")[1] for line in out if " | " in line}  # not pygame's hello
        lite_line = "Project mode isn't in this BMO: he's the light one."
        for ask in ("project mode", "show my projects", "open the workbench", "create a project called bird house",
                    "move this chat into a project", "what are my projects"):
            self.assertTrue(said[ask].endswith(lite_line), (ask, said[ask]))
        for ask in ("switch to the coding brain", "ask the engineering brain to design a bracket"):
            self.assertTrue(said[ask].endswith("That brain isn't in this BMO: he's the light one."), (ask, said[ask]))
        self.assertFalse(said["what time is it"].endswith(lite_line))
        self.assertTrue(said["tell me about the solar system"].startswith("BRAIN"))  # the Lite brain answers it

    def test_lite_project_asks_are_only_commands(self):
        from systems.chat import Chat
        for said in ("project mode", "open project mode", "show me the workbench", "new project", "open bird house project",
                     "close the project", "list my projects", "which project are we in", "save this chat as a project called kiln",
                     "make this a project"):
            self.assertTrue(Chat._LITE_PROJECT_ASK.match(said), said)
        for said in ("what projects should i do this weekend", "i have a school project about volcanoes",
                     "show me how to start a garden project in my yard this spring", "how do i finish my science project",
                     "projects are fun"):
            self.assertFalse(Chat._LITE_PROJECT_ASK.match(said), said)

    @linux_only('install.sh')
    def test_install_sh_lite(self):
        text = (ROOT / "install.sh").read_text()
        start = text.index('if [ "${1:-}" = "--lite" ]; then')
        end = text.index("# One screen of")
        case = text[text.index('case "${BEMO_EDITION:-}" in'):text.index("esac", text.index('case "${BEMO_EDITION:-}"')) + 4]
        data = Path(tempfile.mkdtemp())
        script = (f'BEMO_DATA_DIR="{data}"\nset -- "$@"\n' + text[start:end] + case +
                  '\necho "edition=${BEMO_EDITION:-} games=${BEMO_SKIP_GAME_SETUP:-0} wine=${BEMO_SKIP_WINE:-0} rest=$*"\n')
        run = lambda *args, env=None: subprocess.run(["bash", "-c", script, "install.sh", *args], capture_output=True,
                                                     text=True, timeout=30, env={**os.environ, **(env or {})}).stdout
        self.assertEqual(run("--lite", "--check"), "edition=lite games=0 wine=1 rest=--check\n")  # games stay
        self.assertEqual((data / "edition").read_text(), "lite\n")
        clean_env = {k: v for k, v in os.environ.items() if k != "BEMO_EDITION"}
        self.assertEqual(subprocess.run(["bash", "-c", script, "install.sh"], capture_output=True, text=True,
                                        env=clean_env).stdout, "edition=lite games=0 wine=1 rest=\n")  # stays Lite
        self.assertEqual(run(env={"BEMO_EDITION": "full"}), "edition=full games=0 wine=0 rest=\n")
        self.assertFalse((data / "edition").exists())  # the full BMO again


    def test_lite_screensaver_only_on_a_second_monitor_he_fills(self):
        # The owner (2026-12-23): Lite's screensaver is an option, and only while his face fills a monitor that isn't
        # the main one (a CRT beside someone's own screen)
        import types
        import config
        from systems.interface import InterfaceSettings
        from systems.render import FaceRenderer
        path = Path(tempfile.mkdtemp()) / "interface.json"
        settings = InterfaceSettings(path)
        self.assertFalse(settings.second_screen_saver)               # off until switched on
        settings.set_second_screen_saver(True)
        self.assertTrue(InterfaceSettings(path).second_screen_saver)  # kept
        renderer = types.SimpleNamespace(_app=types.SimpleNamespace(chat=types.SimpleNamespace(interface_settings=settings)))
        check = lambda: FaceRenderer._saver_fits_here(renderer)

        def window(index, size):
            fake = types.SimpleNamespace(from_display_module=lambda: types.SimpleNamespace(display_index=index, size=size))
            return mock.patch("pygame._sdl2.video.Window", fake)
        sizes = mock.patch("pygame.display.get_desktop_sizes", return_value=[(1920, 1080), (640, 480)])
        with mock.patch.object(config, "LITE", False):
            self.assertTrue(check())                                   # the full BMO: as always
        with mock.patch.object(config, "LITE", True), sizes:
            with window(1, (640, 480)):
                self.assertTrue(check())                               # his face fills the CRT
            with window(0, (1920, 1080)):
                self.assertFalse(check())                              # never over the main screen
            with window(1, (400, 300)):
                self.assertFalse(check())                              # a window on the CRT, not full face
            settings.set_second_screen_saver(False)
            with window(1, (640, 480)):
                self.assertFalse(check())                              # switched off

    def test_lite_screensaver_by_voice(self):
        out = in_edition(
            "import sys; sys.path.insert(0, 'tests')\n"
            "import command_router as r\n"
            "for said in ('turn on the screensaver', 'screen saver off', 'enable the screensaver', "
            "'turn off the screen savior', 'please switch the screensaver on', 'what is a screensaver'):\n"
            "    print(said, '|', *r.route(said))\n")
        said = {line.split(" | ")[0]: line.split(" | ")[1] for line in out if " | " in line}
        on, off = "Screensaver on. It comes on when my face fills a second monitor.", "Screensaver off."
        for ask in ("turn on the screensaver", "enable the screensaver", "please switch the screensaver on"):
            self.assertTrue(said[ask].endswith(on), (ask, said[ask]))
        for ask in ("screen saver off", "turn off the screen savior"):
            self.assertTrue(said[ask].endswith(off), (ask, said[ask]))
        self.assertFalse(said["what is a screensaver"].endswith((on, off)))

    def test_lite_needs_8_gb_free_and_says_so(self):
        from systems import engine
        from systems.chat import Chat
        folder = Path(tempfile.mkdtemp())
        for name in ("brain.gguf", "llama-server"):
            (folder / name).write_text("x")
        eng = engine.Engine(models={"bolt": {"files": [str(folder / "brain.gguf")], "min_available_gib": 8.0,
                                             "label": "Lite's brain"}},
                            servers={"ik": folder / "llama-server"}, saved_dir=folder / "saved", threads=2,
                            server_flags=[], ollama_url="http://127.0.0.1:9")
        with mock.patch("hardware.available_ram_gb", return_value=6.2), mock.patch.object(engine.time, "sleep"):
            with self.assertRaises(engine.EngineUnavailable) as caught:
                eng.ensure("bolt")
        eng.close()
        self.assertEqual(str(caught.exception), "Lite's brain needs 8 GiB available before loading; 6.2 GiB is available.")
        said = Chat._heavy_short_line(None, caught.exception)
        self.assertEqual(said, "Only 6.2 gigabytes of memory are free right now, and my brain needs 8. Close something "
                               "big and try again.")
        heavy = Chat._heavy_short_line(None, "Heavy Coding needs 22 GiB available before loading; 20.5 GiB is "
                                                      "available.")
        self.assertTrue(heavy.startswith("Heavy Coding needs about 22 gigabytes free to load"))  # as before

    def test_a_brains_picture_reader_can_be_left_out(self):
        import config
        from systems import engine
        folder = Path(tempfile.mkdtemp())
        for name in ("brain.gguf", "pictures.gguf", "llama-server"):
            (folder / name).write_text("x")
        started = []

        class Stopped:
            returncode, pid = 1, 0   # pid: on Windows the engine hands it to his job object (2026-12-24)
            def poll(self):
                return 1

        def popen(argv, **k):
            started.append(argv)
            return Stopped()
        files = [str(folder / "brain.gguf"), str(folder / "pictures.gguf")]
        eng = engine.Engine(models={"a": {"files": files}, "b": {"files": files, "pictures": False}},
                            servers={"ik": folder / "llama-server"}, saved_dir=folder / "saved", threads=2,
                            server_flags=[], ollama_url="http://127.0.0.1:9")
        with mock.patch.object(engine.subprocess, "Popen", popen):
            for model in ("a", "b"):
                with self.assertRaises(engine.EngineError):
                    eng._start(model, eng.models[model], 8192)
        eng.close()
        self.assertIn("--mmproj", started[0])
        self.assertNotIn("--mmproj", started[1])  # Lite's Bolt: 1 GB less
        self.assertTrue(config.MODEL_PROFILES)  # config loaded the full BMO here


class SupervisorLink(unittest.TestCase):
    """Windows Lite step 2 (2026-12-23): BMO's parts reach the Supervisor through systems/adapters/supervisor_link: a
    user-only Unix socket on Linux, a port of this PC and a token the Windows way (Python there has no Unix sockets)."""

    def service(self, folder, env):
        from supervisor import SupervisorService

        class Models:
            def list(self):
                return {"models": []}

            def ps(self):
                return {"models": []}
        with mock.patch.dict(os.environ, env):
            service = SupervisorService(socket_path=folder / "supervisor.sock", state_path=folder / "state.json",
                                        app_config={}, known_models=[], ollama_module=Models(),
                                        computer_state_path=folder / "computer.json",
                                        pending_actions_path=folder / "pending.json",
                                        computer_action_log_path=folder / "actions.jsonl")
            service.start()
        self.addCleanup(service.stop)
        return service

    @linux_only('file modes')
    def test_both_ways_carry_the_same_requests(self):
        from systems.supervisor import SupervisorClient
        for env in ({"BEMO_SUPERVISOR_LINK": ""}, {"BEMO_SUPERVISOR_LINK": "tcp"}):
            folder = Path(tempfile.mkdtemp())
            self.service(folder, env)
            link = folder / "supervisor.sock"
            client = SupervisorClient(link, timeout=3)
            self.assertTrue(client.available(), env)
            self.assertTrue(client.request("status").get("ok"), env)
            self.assertEqual(oct(link.stat().st_mode & 0o777), "0o600")  # this user only, either way
            if env["BEMO_SUPERVISOR_LINK"] == "tcp":
                kind, port, token = link.read_text().split()
                self.assertEqual((kind, len(token)), ("tcp", 64))

    def test_the_windows_way_answers_only_with_the_token(self):
        import socket as sockets
        from systems.supervisor import SupervisorClient, SupervisorError
        folder = Path(tempfile.mkdtemp())
        self.service(folder, {"BEMO_SUPERVISOR_LINK": "tcp"})
        _, port, token = (folder / "supervisor.sock").read_text().split()
        for given in (b"0" * 64, b"", b"not-the-token"):
            with sockets.create_connection(("127.0.0.1", int(port)), timeout=3) as other:
                other.sendall(given + b"\n" + b'{"action": "status"}\n')
                self.assertEqual(other.recv(4096), b"", given)  # another account on the PC gets nothing
        (folder / "wrong.sock").write_text(f"tcp {port} {'1' * 64}\n")
        with self.assertRaises(SupervisorError):
            SupervisorClient(folder / "wrong.sock", timeout=2).request("status")
        (folder / "damaged.sock").write_text("tcp nonsense\n")
        self.assertFalse(SupervisorClient(folder / "damaged.sock", timeout=1).available())
        self.assertFalse(SupervisorClient(folder / "nothing-here.sock", timeout=1).available())

    @unittest.skipIf(os.name == "nt", "Windows has no Unix sockets for it: its link is always the local port")
    def test_linux_keeps_its_unix_socket(self):
        from systems.adapters import supervisor_link
        self.assertFalse(supervisor_link.use_tcp({}))
        self.assertTrue(supervisor_link.use_tcp({"BEMO_SUPERVISOR_LINK": "tcp"}))
        folder = Path(tempfile.mkdtemp())
        self.service(folder, {"BEMO_SUPERVISOR_LINK": ""})
        self.assertTrue((folder / "supervisor.sock").is_socket())


def control_path(folder, name):
    """Where a test's mpv listens: a socket file on Linux, a named pipe on Windows (2026-12-23)."""
    if os.name == "nt":
        return rf"\\.\pipe\bemo-test-{os.getpid()}-{Path(folder).name}-{name}"
    return Path(folder) / name


class FakeMpv:
    """mpv's JSON control socket, enough of it for BMO's player: the properties and commands MpvPlayer uses. On
    Windows a named pipe, as mpv's is there."""

    def __init__(self, path):
        import socket
        import threading
        self.props = {"pid": 4242, "path": "Movies/Test.mkv", "working-directory": "/videos", "time-pos": 61.5,
                      "duration": 5400.0, "pause": False, "idle-active": False, "volume": 100.0}
        self.commands = []
        if os.name == "nt":
            from multiprocessing.connection import Listener
            self.server = Listener(str(path), family="AF_PIPE")
        else:
            self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.server.bind(str(path))
            self.server.listen(5)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        import json
        while True:
            try:
                conn = self.server.accept()
            except OSError:
                return
            if os.name == "nt":
                line, send = conn.recv_bytes(), conn.send_bytes
            else:
                conn = conn[0]
                line, send = conn.makefile("rb").readline(), conn.sendall
            with conn:
                ask = json.loads(line)
                command, rid = ask["command"], ask["request_id"]
                self.commands.append(command)
                reply = {"error": "success", "request_id": rid, "data": None}
                if command[0] == "get_property":
                    if command[1] in self.props:
                        reply["data"] = self.props[command[1]]
                    else:
                        reply["error"] = "property unavailable"
                elif command[0] == "set_property":
                    self.props[command[1]] = command[2]
                elif command[0] == "cycle":
                    self.props[command[1]] = not self.props[command[1]]
                elif command[0] == "seek":
                    self.props["time-pos"] = (command[1] if command[2] == "absolute"
                                              else self.props["time-pos"] + command[1])
                # its own events come on the same socket, before the answer
                send(json.dumps({"event": "property-change"}).encode() + b"\n" + json.dumps(reply).encode() + b"\n")
                if command[0] == "quit":
                    self.server.close()
                    return


class SecondMoviePlayer(unittest.TestCase):
    """Plain mpv where there's no Celluloid (2026-12-23; other Linux, and Windows Lite's player)."""

    def player(self):
        from systems import media
        folder = Path(tempfile.mkdtemp())
        sock = control_path(folder, "mpv.sock")
        fake = FakeMpv(sock)
        return media.MpvPlayer(socket_path=sock, watch_later=folder / "later"), fake

    def test_steers_mpv_through_its_socket(self):
        player, fake = self.player()
        self.assertTrue(player.running())
        self.assertTrue(player.bmo_player_open())
        self.assertEqual(player.now_playing(), (Path("/videos/Movies/Test.mkv"), 61.5, 5400.0))
        self.assertEqual(player.status(), "Playing")
        self.assertTrue(player.control("Pause"))
        self.assertEqual(player.status(), "Paused")
        self.assertTrue(player.control("PlayPause"))
        self.assertEqual(player.status(), "Playing")
        self.assertTrue(player.seek(30))
        self.assertTrue(player.control("Seek", "int64 -10000000"))  # how BMO's movie commands say it (MPRIS)
        self.assertEqual(fake.props["time-pos"], 81.5)
        self.assertTrue(player.restart())
        self.assertEqual(fake.props["time-pos"], 0)
        self.assertEqual(player.volume(), 1.0)
        self.assertTrue(player.set_volume(0.25))  # "Hey BMO" turns the movie down
        self.assertEqual(fake.props["volume"], 25.0)
        self.assertTrue(player.control("Next"))
        self.assertIn(["playlist-next"], fake.commands)
        self.assertFalse(player.control("Shuffle"))  # nothing it doesn't know
        self.assertTrue(player.quit())
        self.assertFalse(player.running())
        self.assertIsNone(player.status())
        self.assertIsNone(player.now_playing())

    def test_no_mpv_is_no_player(self):
        from systems import media
        player = media.MpvPlayer(socket_path=control_path(tempfile.mkdtemp(), "none.sock"))
        self.assertFalse(player.running())
        self.assertFalse(player.quit())
        self.assertIsNone(player.volume())
        self.assertFalse(player.seek(10))

    def test_starts_mpv_with_celluloids_options(self):
        from systems import media
        folder = Path(tempfile.mkdtemp())
        started = []
        player = media.MpvPlayer(popen=lambda argv, **k: started.append(argv), socket_path=control_path(folder, "mpv.sock"),
                                 watch_later=folder / "later")
        movie = Path("/videos/-odd name.mkv")
        player.play_files([movie], from_start=True)
        argv = started[0]
        self.assertEqual(argv[0], "mpv")
        for option in ("--fs=yes", "--alang=eng,en,english", "--sid=no", "--volume=100", "--save-position-on-quit=yes",
                       "--watch-later-options=start", f"--watch-later-directory={folder / 'later'}",
                       "--resume-playback=no", f"--input-ipc-server={control_path(folder, 'mpv.sock')}"):
            self.assertIn(option, argv)
        self.assertEqual(argv[-2:], ["--", str(movie)])  # a file is never read as an option
        for celluloid in media.PLAYER[1:]:  # the same choices as Celluloid's, without its --mpv- in front
            self.assertIn(celluloid.replace("--mpv-", "--"), argv)

    def test_celluloid_first_then_mpv(self):
        from systems import media
        have = lambda *names: (lambda name: f"/usr/bin/{name}" if name in names else None)
        linux = {"os_name": "posix"}
        self.assertIs(type(media.make_player(which=have("celluloid", "mpv"), env={}, **linux)), media.Player)  # Mint
        self.assertIs(type(media.make_player(which=have("mpv"), env={}, **linux)), media.MpvPlayer)
        self.assertIs(type(media.make_player(which=have(), env={}, **linux)), media.Player)  # neither: BMO says so
        self.assertIs(type(media.make_player(which=have("celluloid", "mpv"), env={"BEMO_MOVIE_PLAYER": "mpv"}, **linux)),
                      media.MpvPlayer)
        self.assertIs(type(media.make_player(which=have(), env={}, os_name="nt")), media.MpvPlayer)  # Windows: mpv
        self.assertTrue(media.player_installed(which=have("mpv")))
        self.assertFalse(media.player_installed(which=have()))


if __name__ == "__main__":
    unittest.main()
