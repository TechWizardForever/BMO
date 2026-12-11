"""Stopping BMO ends the standby screensaver's Wine processes (2026-12-10). Its winedevice.exe ignores the stop signal,
and the signal reaches wineserver at the same moment, so systemd waited 90 s and called BMO failed. They're ended by
their own Wine folder, and nothing else is."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

import config
import supervisor


class WineAtShutdown(unittest.TestCase):
    def spawn(self, prefix=None):
        env = dict(os.environ)
        env.pop("WINEPREFIX", None)
        if prefix:
            env["WINEPREFIX"] = prefix
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc

    def test_only_the_screensavers_wine_is_ended(self):
        prefix = tempfile.mkdtemp()
        wine = self.spawn(prefix)
        other_wine = self.spawn(tempfile.mkdtemp())
        plain = self.spawn()
        time.sleep(0.3)
        with mock.patch.object(config, "WINDOWS_SCREENSAVER_WINEPREFIX", Path(prefix)):
            supervisor._stop_wine()
        self.assertIsNotNone(wine.wait(timeout=5))
        self.assertIsNone(other_wine.poll())
        self.assertIsNone(plain.poll())

    def test_it_runs_on_the_way_out(self):
        source = (ROOT / "supervisor.py").read_text()
        block = source[source.index("        if saver is not None:\n            saver.stop()"):]
        self.assertLess(block.index("_stop_wine()"), block.index("service.stop()"))


if __name__ == "__main__":
    unittest.main()
