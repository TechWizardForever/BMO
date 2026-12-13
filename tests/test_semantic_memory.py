"""Find related facts and references (BMO-04): exact part names first, then keyword and meaning matches."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import semantic_memory

DOCUMENTS = ["Blade gap: 20.5 mm (current)", "VX-447Q clearance: 40.75 mm", "VX-447R clearance: 41 mm",
             "Fan manual: keep 20 mm between blade tips and the shroud", "Lunch order for the workshop"]


class WithoutTheModel(unittest.TestCase):
    """The model files aren't in the installer, so another PC may not have them (2026-12-12: an error box)."""

    def setUp(self):
        self.empty = Path(tempfile.mkdtemp())
        semantic_memory._encoder.cache_clear()
        semantic_memory._vectors.cache_clear()

    def test_keyword_and_exact_matches_still_come_back(self):
        self.assertEqual(semantic_memory.rank(self.empty, "VX-447Q", DOCUMENTS)[0], 1)  # the exact part, not its twin
        found = semantic_memory.rank(self.empty, "blade shroud", DOCUMENTS)
        self.assertEqual(found[0], 3)
        self.assertNotIn(4, found)

    def test_nothing_to_match(self):
        self.assertEqual(semantic_memory.rank(self.empty, "", DOCUMENTS), [])
        self.assertEqual(semantic_memory.rank(self.empty, "blade", []), [])
        self.assertEqual(semantic_memory.rank(self.empty, "zebra", DOCUMENTS), [])


if __name__ == "__main__":
    unittest.main()
