"""live_validation.py checks every brain in turn; one at a time, or two 30B brains fill this PC's memory (2026-12-09:
the loop kept Main loaded, keep_alive -1, while it loaded the next)."""
import ast
import os
from pathlib import Path
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))


class OneBrainAtATime(unittest.TestCase):
    def test_every_brain_is_unloaded_after_its_check(self):
        tree = ast.parse((ROOT / "live_validation.py").read_text())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "chat"]
        self.assertGreaterEqual(len(calls), 2)
        for call in calls:
            keep = next(k.value for k in call.keywords if k.arg == "keep_alive")
            self.assertEqual(ast.literal_eval(keep), 0, ast.unparse(call)[:80])


if __name__ == "__main__":
    unittest.main()
