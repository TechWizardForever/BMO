"""Local model profile overrides are validated and live benchmark suggestions are separate."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import model_profiles


class ModelProfiles(unittest.TestCase):
    def test_editable_profile_reloads_and_benchmark_keeps_manual_trigger(self):
        with tempfile.TemporaryDirectory() as directory:
            key, profile_path, _ = model_profiles.save(directory, {
                "name": "Bench Main", "model": "local:4b", "context_tokens": 8192,
                "reply_reserve": 1024, "trigger_tokens": 6200, "warning_fraction": 0.67,
            })
            roles = {"normal": {"system_prompt": "Main instructions."}}
            model_profiles.configure(directory, roles)
            self.assertEqual(roles[key]["compaction_trigger"], 6200)
            self.assertEqual(roles[key]["reply_reserve"], 1024)
            self.assertEqual(roles[key]["compact_warning"], 0.67)
            source = json.loads(profile_path.read_text())
            source["trigger_tokens"] = 5000
            profile_path.write_text(json.dumps(source))
            model_profiles.configure(directory, roles)
            self.assertEqual(roles[key]["compaction_trigger"], 5000)
            model_profiles.save_benchmark(directory, key, {
                "model": "local:4b", "suggested_trigger": 3600,
                "samples": [{"prompt_tokens": 200, "generation_tps": 12}, {"prompt_tokens": 3600, "generation_tps": 7}],
            })
            self.assertEqual(json.loads(profile_path.read_text())["trigger_tokens"], 5000)

    def test_suggestions_use_measured_generation_and_leave_reply_room(self):
        samples = [{"prompt_tokens": 450, "generation_tps": 18}, {"prompt_tokens": 3000, "generation_tps": 15},
                   {"prompt_tokens": 6000, "generation_tps": 11}]
        # 18 x 0.67 = 12.06 tok/s falls between 3,000 (15) and 6,000 (11): about 5,200, not the next sample's 6,000.
        self.assertEqual(model_profiles.suggested_trigger(samples, 8192, 1024), (5184, True))
        self.assertEqual(model_profiles.suggested_trigger(samples, 6000, 1024), (4976, True))  # the ceiling
        self.assertEqual(model_profiles.suggested_trigger(samples[:2], 8192, 1024), (7168, False))
        with self.assertRaises(ValueError):
            model_profiles.normalize({"name": "bad", "model": "a", "context_tokens": 8192,
                                      "reply_reserve": 1024, "trigger_tokens": 8100})


    def test_samples_are_sized_by_the_tokens_the_brain_counted(self):
        # Live 2026-12-12 on Main: sized at 2.6 characters a token, the filler ran about 5, so the biggest prompt was
        # 6,223 tokens of a planned 12,000, no slowdown was seen, and it suggested the 15,360 ceiling.
        from types import SimpleNamespace

        def chat(model, messages, **kwargs):
            tokens = 500 + sum(len(m["content"]) for m in messages[1:-1]) // 5
            return SimpleNamespace(eval_count=96, eval_duration=int(96 / (18.0 - tokens / 1000) * 1e9),
                                   prompt_eval_count=tokens, prompt_eval_duration=int(tokens / 60 * 1e9),
                                   load_duration=0)
        result = model_profiles.benchmark(chat, "main", "", "", 16384, 1024)
        reached = [sample["prompt_tokens"] for sample in result["samples"]]
        self.assertGreater(reached[-1], 0.7 * 15360)  # the later samples reach their planned size
        self.assertTrue(result["threshold_observed"])
        self.assertAlmostEqual(result["suggested_trigger"], 6440, delta=200)  # 18 -> 12.06 tok/s at about 6,440
        self.assertEqual(result["largest_measured"], reached[-1])


if __name__ == "__main__":
    unittest.main()
