"""Project search (2026-12-12): Markdown cut at its headings into
small pieces, only a question's content words, prefixes, near spellings and "lineset" for "line set", and a lift for a
word in the file's name or the piece's heading. 100-line pieces were cut to the prompt's budget and a third of the
answers never reached the brain (measured that day: 9/15 -> 15/15)."""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import projects
from systems.projects import ProjectManager

FILLER = "Background notes that ramble on and are not the answer to anything asked here. "


def section(title, answer):
    return [f"## {title}", *([FILLER] * 12), answer, *([FILLER] * 12), ""]


class Search(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md", ".ino", ".csv"),
                                 exclude_dirs=(".git",), max_file_bytes=200000, context_char_budget=6000,
                                 retrieval_chunks=5, reindex_interval_seconds=0, auto_git=False)
        self.slug = self.pm.create_project("Heat Pump")["slug"]
        ws = self.pm._workspace(self.slug)
        notes = ["# Heat pump notes", ""]
        for title, answer in (("Sizing", "ANSWER-SIZING 52,500 BTU/h, a 5-ton unit."),
                              ("Electrical", "ANSWER-ELEC a 40 amp breaker and a 60 amp disconnect."),
                              ("Rebates", "ANSWER-REBATE 1,500 dollars from the utility."),
                              ("Outdoor unit placement", "ANSWER-PLACE 18 inches above grade.")):
            notes += section(title, answer)
        (ws / "notes.md").write_text("\n".join(notes))
        bom = ["part,qty,price"] + [f"filler part {n},1,{n}.00" for n in range(80)]
        bom.insert(40, "ANSWER-BOM line set 3/8 x 7/8 inch,1,189.00")
        (ws / "parts.csv").write_text("\n".join(bom))
        self.pm.index_project(self.slug, force=True)

    def first(self, query):
        rows = self.pm.search_project(query, slug=self.slug, limit=3)
        return rows[0]["content"] if rows else ""

    def test_markdown_is_cut_at_its_headings(self):
        chunks = ProjectManager._chunk_text("# A\none\ntwo\n## B\nthree\n" + "x\n" * 70)
        self.assertEqual([c[2].splitlines()[0] for c in chunks], ["# A", "## B", "## B (continued)", "## B (continued)"])
        self.assertTrue(all(len(c[2].splitlines()) <= projects.CHUNK_LINES + 1 for c in chunks))

    def test_answers_with_typos_and_word_forms(self):
        for query, marker in (("what breaker and disconnect", "ANSWER-ELEC"), ("breakr and disconect size", "ANSWER-ELEC"),
                              ("rebate amounts", "ANSWER-REBATE"), ("how big is the heat pump load", "ANSWER-SIZING"),
                              ("placement of the outdoor unit", "ANSWER-PLACE"), ("how much is the lineset", "ANSWER-BOM")):
            self.assertIn(marker, self.first(query), query)

    def test_the_answer_reaches_the_brain_whole(self):
        self.pm.open_project(self.slug)
        for query, marker in (("rebate amounts", "ANSWER-REBATE"), ("outdoor unit placement", "ANSWER-PLACE")):
            self.assertIn(marker, self.pm.context_for_query(query), query)

    def test_question_words_alone_find_nothing_odd(self):
        self.assertEqual(projects._search_words("what is the how much does it"), [])
        self.assertEqual(projects._search_words("What size are the ducts?"), ["size", "ducts"])

    def test_an_old_index_is_built_again(self):
        path = self.pm._index_path(self.slug)
        with sqlite3.connect(path) as conn:
            conn.execute("PRAGMA user_version = 1")
        conn, _fts = self.pm._open_index(self.slug)
        try:
            self.assertEqual(conn.execute("SELECT count(*) FROM files").fetchone()[0], 0)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], projects.CHUNK_VERSION)
        finally:
            conn.close()
        self.assertIn("ANSWER-REBATE", self.first("rebate amounts"))  # read again on the next search


if __name__ == "__main__":
    unittest.main()
