"""A failure BMO carries on past leaves a line in the log (systems/quiet_failures.py, 2026-12-22), and no new code can
quietly swallow one: every catch-all either logs, raises, hands the error on, or starts with noted(...)."""
import ast
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import quiet_failures  # noqa: E402


class Noting(unittest.TestCase):
    def setUp(self):
        quiet_failures._last.clear()
        self.lines = []
        self.patch = mock.patch.object(quiet_failures.logger, "debug",
                                       lambda text, *args: self.lines.append(text.format(*args)))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def fail(self, where, words="the owner said: call mom at five"):
        try:
            raise ValueError(words)
        except Exception:
            quiet_failures.noted(where)

    def test_where_and_what_kind_but_never_its_words(self):
        self.fail("chat._movie_running")
        self.assertEqual(len(self.lines), 1)
        self.assertIn("ValueError", self.lines[0])
        self.assertIn("chat._movie_running", self.lines[0])
        self.assertNotIn("call mom", self.lines[0])

    def test_once_a_minute_from_each_place(self):
        clock = [1000.0]
        with mock.patch.object(quiet_failures.time, "monotonic", lambda: clock[0]):
            for _ in range(30):
                self.fail("render.frame")
            self.fail("music.tick")
            clock[0] += 61
            self.fail("render.frame")
        self.assertEqual(len(self.lines), 3)

    def test_noting_never_fails(self):
        with mock.patch.object(quiet_failures.logger, "debug", side_effect=RuntimeError("no log")):
            self.fail("anywhere")  # nothing raised


# Programs run on their own, where BMO's code can't be imported: the app checks run as scripts by the project's Python,
# and the accessibility helper by the system's (2026-12-22: noted() there broke the app check; the tests caught it).
RUN_APART = {"gui_smoke.py", "gui_smoke_qt.py", "a11y_helper.py"}


class NoSilentCatches(unittest.TestCase):
    def test_every_catch_all_says_something(self):
        sys.path.insert(0, str(ROOT / "tests"))
        files = sorted((ROOT / "systems").rglob("*.py")) + [ROOT / "supervisor.py", ROOT / "standby_wake.py",
                                                            ROOT / "app.py"]
        quiet = []
        for path in files:
            if path.name == "quiet_failures.py" or path.name in RUN_APART:
                continue
            for h in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(h, ast.ExceptHandler):
                    continue
                if not (h.type is None or (isinstance(h.type, ast.Name) and h.type.id in ("Exception", "BaseException"))):
                    continue
                first = h.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Call) and \
                        getattr(first.value.func, "id", "") == "noted":
                    continue
                said = False
                for n in ast.walk(h):
                    if isinstance(n, ast.Raise):
                        said = True
                    elif isinstance(n, ast.Call):
                        f = n.func
                        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                        if name in ("exception", "error", "warning", "info", "debug", "critical", "log", "opt",
                                    "print_exc", "format_exc"):
                            said = True
                    elif h.name and isinstance(n, ast.Name) and n.id == h.name and n is not h:
                        said = True  # the error is handed on: stored, returned or passed along
                if not said:
                    quiet.append(f"{path.relative_to(ROOT)}:{h.lineno}")
        self.assertEqual(quiet, [], "catch-alls that swallow an error without a word (start them with noted(...))")


if __name__ == "__main__":
    unittest.main()
