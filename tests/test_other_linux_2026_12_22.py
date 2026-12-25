"""Other Linux PCs (the owner's roadmap #2, 2026-12-22): what stopped BMO on Linux other than Mint 22.3 Xfce, fixed
where it's small. BMO started at login on Xfce only; Cinnamon and MATE had no text or pointer size; dimming on a
Wayland desktop went to XWayland's stand-in screen; the installer stopped on other apt-based Linux, on Mint Cinnamon
and MATE (no Xfce session) and on PCs without LightDM; with no Celluloid, BMO said "Playing" with nothing to play."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import desktop_settings, host  # noqa: E402
from tests.chat_source import method_source  # noqa: E402
from windows_skips import every_test_in, linux_only  # noqa: E402


class Runner:
    """gsettings as a fake: answers from `values`, records what was set."""

    def __init__(self, values=None):
        self.values, self.calls = dict(values or {}), []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if argv[1] == "get":
            key = (argv[2], argv[3])
            return SimpleNamespace(returncode=0 if key in self.values else 1, stdout=self.values.get(key, ""))
        self.values[(argv[2], argv[3])] = argv[4]
        return SimpleNamespace(returncode=0, stdout="")


class StartsOnEveryDesktop(unittest.TestCase):
    def test_the_login_entry_isnt_xfce_only(self):
        from systems.autostart import AutostartManager
        entry = AutostartManager(ROOT).render_desktop_entry()
        self.assertNotIn("OnlyShowIn", entry)
        self.assertIn("bemo-session-start.sh", entry)
        self.assertIn("X-GNOME-Autostart-enabled=true", entry)


class TextAndPointerSize(unittest.TestCase):
    def pick(self, desktop, have=("gsettings", "xfconf-query")):
        real = desktop_settings.shutil.which
        desktop_settings.shutil.which = lambda name: f"/usr/bin/{name}" if name in have else None
        try:
            return desktop_settings.host_desktop_settings({"XDG_CURRENT_DESKTOP": desktop})
        finally:
            desktop_settings.shutil.which = real

    def test_each_desktop_gets_its_own(self):
        self.assertIsInstance(self.pick("XFCE"), desktop_settings.XfceSettings)
        self.assertIsInstance(self.pick("X-Cinnamon"), desktop_settings.CinnamonSettings)
        self.assertIsInstance(self.pick("MATE"), desktop_settings.MateSettings)
        self.assertIs(type(self.pick("ubuntu:GNOME")), desktop_settings.GnomeSettings)
        self.assertIs(type(self.pick("Budgie:GNOME")), desktop_settings.GnomeSettings)
        self.assertIsNone(self.pick("KDE"))
        self.assertIsNone(self.pick("X-Cinnamon", have=()))

    def test_cinnamon_uses_its_own_schema(self):
        run = Runner({("org.cinnamon.desktop.interface", "text-scaling-factor"): "1.25",
                      ("org.cinnamon.desktop.interface", "cursor-size"): "32"})
        settings = desktop_settings.CinnamonSettings(runner=run)
        self.assertEqual((settings.text_percent(), settings.pointer()), (125, 32))
        settings.set_text_percent(150)
        settings.set_pointer(48)
        self.assertEqual(run.calls[-2], ["gsettings", "set", "org.cinnamon.desktop.interface", "text-scaling-factor", "1.50"])
        self.assertEqual(run.calls[-1], ["gsettings", "set", "org.cinnamon.desktop.interface", "cursor-size", "48"])
        self.assertFalse(settings.supports("panel"))

    def test_mate_text_is_its_font_dpi(self):
        run = Runner({("org.mate.font-rendering", "dpi"): "0.0", ("org.mate.peripherals-mouse", "cursor-size"): "24"})
        settings = desktop_settings.MateSettings(runner=run)
        self.assertEqual((settings.text_percent(), settings.pointer()), (100, 24))  # 0 is MATE's own, 96
        settings.set_text_percent(125)
        self.assertEqual(run.values[("org.mate.font-rendering", "dpi")], "120.0")
        self.assertEqual(settings.text_percent(), 125)
        settings.set_text_percent(100)
        self.assertEqual(run.values[("org.mate.font-rendering", "dpi")], "0.0")  # back to MATE's own setting
        settings.set_pointer(64)
        self.assertEqual(run.calls[-1], ["gsettings", "set", "org.mate.peripherals-mouse", "cursor-size", "64"])

    def test_what_can_you_do_says_it_too(self):
        for desktop in ("X-Cinnamon", "MATE"):
            found = host.Host(os_name="Linux", desktop=desktop, session="x11", tools={"gsettings": True})
            readability = next(c for c in host.capabilities(found) if c.key == "readability")
            self.assertTrue(readability.ok, desktop)


class DimmingOnWayland(unittest.TestCase):
    def test_xwaylands_screens_arent_dimmed(self):
        from systems.adapters.xrandr import XrandrBackend
        listing = ("Screen 0: minimum 16 x 16, current 1920 x 1080, maximum 32767 x 32767\n"
                   "XWAYLAND0 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 0mm x 0mm\n")
        backend = XrandrBackend(runner=lambda *a, **k: SimpleNamespace(returncode=0, stdout=listing))
        self.assertEqual(backend.connected_outputs(), [])  # so BMO says it can't change the brightness here
        real = listing.replace("XWAYLAND0", "HDMI-1")
        backend = XrandrBackend(runner=lambda *a, **k: SimpleNamespace(returncode=0, stdout=real))
        self.assertEqual(backend.connected_outputs(), ["HDMI-1"])


class TheInstaller(unittest.TestCase):
    def test_no_lightdm_is_a_note_not_a_stop(self):
        text = (ROOT / "install.sh").read_text()
        guard = text.index("command -v lightdm")
        self.assertLess(guard, text.index("mint_appliance.py configure-autologin"))
        self.assertIn("automatic login wasn't set up", text)

    def test_autologin_without_an_xfce_session_logs_in_to_the_users_own(self):
        source = (ROOT / "mint_appliance.py").read_text()
        body = source[source.index("def configure_autologin"):source.index("def _write_root_file")]
        self.assertNotIn("Xfce X11 session is not installed", body)
        from mint_appliance import render_lightdm_autologin
        self.assertNotIn("autologin-session", render_lightdm_autologin("bemo", session=None))

    def test_celluloid_is_installed(self):
        text = (ROOT / "install.sh").read_text()
        self.assertIn("apt-get install -y celluloid", text)


class AutomaticLogin(unittest.TestCase):
    """GDM (Ubuntu, Fedora) and SDDM (KDE) log in by themselves too, as LightDM did on Mint (later 2026-12-22)."""

    UBUNTU = ("# GDM configuration storage\n[daemon]\n#WaylandEnable=false\n#  AutomaticLoginEnable = true\n"
              "#  AutomaticLogin = user1\n\n[security]\n\n[xdmcp]\n")

    def test_gdm_keeps_its_own_lines(self):
        import mint_appliance as m
        text = m.gdm_autologin_text(self.UBUNTU, "bemo")
        daemon = text.split("[security]")[0]
        self.assertIn("AutomaticLoginEnable=true\nAutomaticLogin=bemo\n", daemon)
        self.assertIn("#WaylandEnable=false", text)
        self.assertIn("[xdmcp]", text)
        self.assertEqual(m.gdm_autologin_text("[daemon]\nAutomaticLogin=old\n", "bemo").count("AutomaticLogin="), 1)
        self.assertIn("[daemon]\nAutomaticLoginEnable=true", m.gdm_autologin_text("", "bemo"))
        with self.assertRaises(ValueError):
            m.gdm_autologin_text("", "two words")

    def test_sddm_logs_in_to_the_last_desktop(self):
        import mint_appliance as m
        self.assertIn("[Autologin]\nUser=bemo\nRelogin=false\n", m.sddm_autologin_text("bemo"))

    def test_which_login_screen_starts(self):
        import mint_appliance as m
        folder = Path(tempfile.mkdtemp())
        for unit, screen in (("gdm3.service", "gdm"), ("sddm.service", "sddm"), ("lightdm.service", "lightdm")):
            link = folder / f"display-manager-{screen}.service"
            (folder / unit).write_text("")
            link.symlink_to(folder / unit)
            self.assertEqual(m.login_screen(link, which=lambda name: None), screen)

    def test_gdm_written_with_a_copy_of_the_old_file(self):
        import mint_appliance as m
        config = Path(tempfile.mkdtemp()) / "gdm3" / "custom.conf"
        config.parent.mkdir()
        config.write_text(self.UBUNTU)
        real = m._write_root_file
        m._write_root_file = lambda path, text, mode: Path(path).write_text(text)
        try:
            result = m._configure_gdm("bemo", configs=(config,))
        finally:
            m._write_root_file = real
        self.assertEqual(result["login_screen"], "gdm")
        self.assertIn("AutomaticLogin=bemo", config.read_text())
        self.assertEqual((config.parent / "custom.conf.pre-bemo").read_text(), self.UBUNTU)

    def test_the_installer_knows_all_three(self):
        text = (ROOT / "install.sh").read_text()
        # The step itself, not Lite's list of what it skips at the top (2026-12-23)
        start = text.index('if [ "${BEMO_SKIP_AUTOLOGIN_SETUP:-0}" != "1" ]')
        block = text[start:text.index('if [ "${BEMO_SKIP_WINE:-0}" != "1" ]', start)]
        for screen in ("lightdm", "gdm3", "sddm"):
            self.assertIn(screen, block)


class AfterASystemUpgrade(unittest.TestCase):
    """Linux Mint 27 (2026-12-18) has Python 3.14 only: upgrading a BMO PC takes away the 3.12 his folder runs on."""

    def broken_folder(self, script):
        folder = Path(tempfile.mkdtemp())
        shutil.copy(ROOT / script, folder / script)
        (folder / ".venv" / "bin").mkdir(parents=True)
        (folder / ".venv" / "bin" / "python").symlink_to("/nonexistent/python3.12")
        tools = folder / "fake-bin"
        tools.mkdir()
        for name in ("systemctl", "notify-send"):
            (tools / name).write_text(f'#!/bin/sh\necho "$@" >> "{folder}/{name}.called"\n')
            (tools / name).chmod(0o755)
        return folder, {**os.environ, "PATH": f"{tools}:/usr/bin:/bin"}

    def test_start_says_so_instead_of_crashing_on_the_systems_python(self):
        folder, env = self.broken_folder("start.sh")
        done = subprocess.run(["bash", str(folder / "start.sh")], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn("probably by a system upgrade", done.stderr)

    def test_the_login_start_shows_it_on_the_desktop(self):
        folder, env = self.broken_folder("bemo-session-start.sh")
        done = subprocess.run(["bash", str(folder / "bemo-session-start.sh")], capture_output=True, text=True,
                              env=env, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn("removed, probably by a system upgrade", (folder / "notify-send.called").read_text())
        self.assertFalse((folder / "systemctl.called").exists())   # nothing started


class NoMoviePlayer(unittest.TestCase):
    def test_it_says_so_instead_of_playing(self):
        from systems import media
        self.assertFalse(media.player_installed(which=lambda name: None))
        self.assertTrue(media.player_installed(which=lambda name: "/usr/bin/" + name))
        body = method_source("_play_video")
        self.assertLess(body.index("media.player_installed()"), body.index("Playing {video.spoken}"))


every_test_in(globals(), linux_only('other Linux distributions'))


if __name__ == "__main__":
    unittest.main()
