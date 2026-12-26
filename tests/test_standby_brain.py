"""After "go to sleep" the main brain stays loaded for a while (2026-10-31: a wake took 49 s, 36 s of it reloading
the brain and 12 s warming it up). It unloads when its time is up, or at once if memory runs low."""
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
import supervisor


class StandbyBrainTests(unittest.TestCase):
    def setUp(self):
        self.unloads = []
        self.service = types.SimpleNamespace(unload_model=lambda *a: self.unloads.append(1))

    def test_kept_then_unloaded_when_its_time_is_up(self):
        with mock.patch.object(config, "STANDBY_KEEP_BRAIN_MINUTES", 60.0), \
                mock.patch.object(supervisor.time, "monotonic", return_value=1000.0):
            supervisor._enter_standby(self.service)
        self.assertEqual(self.unloads, [])                       # still loaded
        self.assertEqual(self.service.standby_unload_at, 1000.0 + 3600)
        self.assertFalse(supervisor._standby_brain_check(self.service, now=2000.0, free_gb=10.0))
        self.assertTrue(supervisor._standby_brain_check(self.service, now=4601.0, free_gb=10.0))
        self.assertEqual(self.unloads, [1])
        self.assertIsNone(self.service.standby_unload_at)
        self.assertFalse(supervisor._standby_brain_check(self.service, now=9999.0, free_gb=10.0))  # once

    def test_low_memory_unloads_at_once(self):
        with mock.patch.object(config, "STANDBY_KEEP_BRAIN_MINUTES", 60.0):
            supervisor._enter_standby(self.service)
        self.assertTrue(supervisor._standby_brain_check(self.service, free_gb=2.0))
        self.assertEqual(self.unloads, [1])

    def test_zero_minutes_is_the_old_way(self):
        with mock.patch.object(config, "STANDBY_KEEP_BRAIN_MINUTES", 0):
            supervisor._enter_standby(self.service)
        self.assertEqual(self.unloads, [1])

    def test_with_no_brain_loaded_it_says_so(self):
        # The Windows test (2026-12-25) logged "keeping the brain loaded for 60 minutes" when none had loaded
        for loaded, said in (([], "Standby: no brain loaded to keep"), (["nemotron-lite:4b"], "keeping the brain")):
            self.service._loaded_ollama_models = lambda: loaded
            with mock.patch.object(config, "STANDBY_KEEP_BRAIN_MINUTES", 60.0), \
                    self.assertLogs("bemo-supervisor", "INFO") as logs:
                supervisor._enter_standby(self.service)
            self.assertIn(said, "\n".join(logs.output))

    def test_wired_in(self):
        src = (ROOT / "supervisor.py").read_text()
        self.assertEqual(src.count("_enter_standby(service)"), 2)        # "go to sleep", and Esc
        self.assertIn("_standby_brain_check(service)", src)              # checked while he sleeps
        self.assertIn("service.standby_unload_at = None  # awake again", src)
        self.assertIn("service.standby_unload_at = None  # after a crash loop", src)


class UnloadWaitTests(unittest.TestCase):
    """A brain switch loads the new brain only once the old one has left memory: two 30B brains don't fit, and one
    loaded beside another ran Ollama out of memory (2026-12-09)."""

    def fake(self, listings):
        listings = iter(listings)
        last = []

        def loaded():
            nonlocal last
            last = next(listings, last)
            return last
        return types.SimpleNamespace(_loaded_ollama_models=loaded,
                                     _model_name_matches=supervisor.SupervisorService._model_name_matches)

    def test_waits_until_the_old_brain_is_gone(self):
        service = self.fake([["qwen3-main:30b"], ["qwen3-main:30b"], []])
        with mock.patch.object(supervisor.time, "sleep") as slept:
            self.assertTrue(supervisor.SupervisorService._wait_until_unloaded(service, {"qwen3-main:30b"}, 5))
        self.assertEqual(slept.call_count, 2)

    def test_gives_up_while_it_is_still_loaded(self):
        service = self.fake([["qwen3-main:30b"]])
        with mock.patch.object(supervisor.time, "sleep"), \
                mock.patch.object(supervisor.time, "monotonic", side_effect=[0.0, 1.0, 21.0]):
            self.assertFalse(supervisor.SupervisorService._wait_until_unloaded(service, {"qwen3-main:30b"}, 20))

    def test_nothing_to_wait_for(self):
        self.assertTrue(supervisor.SupervisorService._wait_until_unloaded(self.fake([["other:7b"]]), {"qwen3-main:30b"}))
        self.assertTrue(supervisor.SupervisorService._wait_until_unloaded(self.fake([]), set()))

    def test_wired_in(self):
        src = (ROOT / "supervisor.py").read_text()
        self.assertIn("if preload and not requested_already_resident and not self._wait_until_unloaded(seen):", src)


if __name__ == "__main__":
    unittest.main()
