"""Project facts, evidence, and portable exports use the same local records."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import compaction, library, project_information
from systems.chat import Chat
from systems.persistence import MemoryStore
from systems.projects import ProjectManager
from systems.typing_box import ProjectAction


class ProjectInformation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pm = ProjectManager(data_root=self.root, projects_root=self.root / "projects",
                                 index_extensions=(".md", ".txt"), exclude_dirs=(".git",), max_file_bytes=100000,
                                 context_char_budget=1000, retrieval_chunks=2, reindex_interval_seconds=0,
                                 auto_git=False)
        self.slug = self.pm.create_project("Bench Fan")["slug"]
        self.store = MemoryStore(self.root / "messages.db")
        self.addCleanup(self.store.close)
        self.session = self.store.start_session()

    def message(self, slug, content):
        return self.store.add_message(session_id=self.session, role="assistant", content=content, project_slug=slug,
                                      model_profile="normal", model_name="test")

    def chat(self):
        chat = Chat.__new__(Chat)
        chat.project_manager, chat.memory_store = self.pm, self.store
        chat.library_view = library.LibraryView()
        chat.library_view.open("projects", library.project_items(self.pm.list_projects()), grid=False)
        return chat

    def test_measurement_does_not_supersede_a_specification(self):
        before = self.pm.set_project_fact("Fan voltage", "24", units="V")
        reading = self.pm.set_project_fact("Fan voltage", "23.8", category="measurement", units="V",
                                           setup="Bench supply", conditions="Fan running")
        self.assertEqual(reading["status"], "recorded")
        self.assertEqual(self.pm.project_facts(), [before])
        self.assertIn("24 V", self.pm.current_facts_text())
        self.assertNotIn("23.8", self.pm.current_facts_text())
        newer = self.pm.set_project_fact("Fan voltage", "25", units="V")
        self.assertEqual(newer["supersedes"], [before["id"]])
        self.assertEqual(self.pm.project_facts(include_superseded=True, query="running 23.8"), [reading])

    def test_fact_dialog_preserves_units_and_original_message_evidence(self):
        source = self.message(self.slug, "We agreed on a final opening of 19.25 mm.")
        chat = self.chat()
        chat._project_dialog = mock.Mock(side_effect=["Opening\x1f19.25\x1fmm\x1f", ""])
        self.assertTrue(chat._handle_project_fact_capture("Save that as a project fact"))
        fact, = self.pm.project_facts()
        self.assertEqual((fact["value"], fact["units"], fact["evidence"]), ("19.25", "mm", {"message_id": source}))
        chat._project_dialog = mock.Mock(side_effect=[fact["id"], ""])
        chat._run_project_action(ProjectAction("facts", self.slug))
        # Straight to the table, every fact in it (live 2026-12-12: a search box first looked empty).
        table = chat._project_dialog.call_args_list[0].args
        self.assertIn("--list", table)
        self.assertIn("--column=Status", table)
        self.assertIn("19.25", table)
        self.assertIn("mm", table)
        self.assertTrue(any("19.25 mm." in arg for arg in chat._project_dialog.call_args.args))

    def test_export_resolves_files_and_keeps_fact_provenance_after_rename(self):
        source_id = self.message(self.slug, "Original bench observation.")
        first = self.pm.set_project_fact("Air gap", "2", units="mm", evidence={"message_id": source_id})
        path = self.pm.active_workspace / "manual (rev B).md"
        path.write_text("Fan setup", encoding="utf-8")
        fact = self.pm.set_project_fact("Air gap", "3", units="mm", evidence={"path": path.name})
        compaction.save_notes(self.pm.project_dir(self.slug), "Remember the guard.", source_id)
        self.pm.rename_project(self.slug, "Revised fan")
        target = self.root / "information.md"
        project_information.export_markdown(self.pm, self.store, self.slug, target)
        text = target.read_text(encoding="utf-8")
        self.assertIn("# Revised fan", text)
        self.assertIn(f"[fact {first['id']}](#fact-{first['id']})", text)
        self.assertIn(f'<a id="fact-{fact["id"]}"></a>', text)
        self.assertIn("manual%20%28rev%20B%29.md", text)
        self.assertIn("> Original bench observation.", text)
        self.assertIn("Remember the guard.", text)

    def test_evidence_cannot_follow_a_link_outside_the_workspace(self):
        secret = self.root / "unrelated.txt"
        secret.write_text("outside", encoding="utf-8")
        (self.pm.active_workspace / "shortcut.txt").symlink_to(secret)
        with self.assertRaises(ValueError):
            project_information.source_file(self.pm, self.slug, "shortcut.txt")
        second = self.pm.create_project("Second")["slug"]
        private_message = self.message(second, "another project's chat")
        self.assertIsNone(project_information.source_message(self.pm, self.store, self.slug, private_message))

    def test_shared_passage_only_enters_matching_destination_questions(self):
        source = self.pm.active_workspace / "methods.md"
        source.write_text("# Thermal soak\nRecord the fixture temperature every minute.\n# Private limit\nHidden 86 C.\n")
        self.pm.set_project_fact("Source temperature limit", "71", units="C")
        target = self.pm.create_project("Battery Pack")["slug"]
        self.pm.set_project_fact("Pack temperature limit", "44", units="C")
        before = self.pm.context_for_query("Show the thermal soak method")
        link = project_information.link_file(self.pm, target, self.slug, source.name, heading="Thermal soak")
        self.assertNotIn("every minute", before)
        after = self.pm.context_for_query("Show the thermal soak method")
        self.assertIn("Thermal soak — Bench Fan", after)
        self.assertIn("every minute", after)
        self.assertIn("44 C", after)
        self.assertNotIn("71 C", after)
        self.assertNotIn("Hidden 86 C", after)
        self.assertNotIn("every minute", self.pm.context_for_query("What material is the base made of?"))
        self.assertEqual(project_information.backlinks(self.pm, self.slug, path=source.name)[0]["link"], link)

    def test_pinned_excerpt_survives_source_edits_and_bookmark_reruns(self):
        source = self.pm.active_workspace / "measurements.md"
        source.write_text("# Test\nOriginal passage.\n")
        target = self.pm.create_project("Completed build")["slug"]
        pinned = project_information.link_file(self.pm, target, self.slug, source.name, heading="Test", pin=True)
        live = project_information.link_file(self.pm, target, self.slug, source.name, heading="Test")
        source.write_text("# Test\nRevised passage.\n")
        self.assertIn("Original passage", project_information.reference_content(self.pm, pinned))
        self.assertIn("Revised passage", project_information.reference_content(self.pm, live))
        saved = project_information.bookmark_search(self.pm, target, "fan recorded")
        self.assertEqual(self.pm.project_facts(target, include_superseded=True, query=saved["query"]), [])
        reading = self.pm.set_project_fact("Fan voltage", "24", category="measurement")
        self.assertEqual(self.pm.project_facts(target, include_superseded=True, query=saved["query"]), [reading])

    def test_a_link_never_reads_a_new_project_that_took_a_trashed_ones_name(self):
        source = self.pm.active_workspace / "setup.md"
        source.write_text("# Probe placement\nMount marker VX-71 at the fixture inlet.\n")
        fact = self.pm.set_project_fact("Probe offset", "2.5", units="mm")
        target = self.pm.create_project("Foam Cabinet")["slug"]
        pinned = project_information.link_file(self.pm, target, self.slug, source.name, heading="Probe placement",
                                               pin=True)
        live = project_information.link_file(self.pm, target, self.slug, source.name, heading="Probe placement")
        fact_link = project_information.link_fact(self.pm, target, self.slug, fact["id"])
        question = "where does the probe placement marker go?"
        self.assertIn("Probe placement — Bench Fan (pinned revision)",
                      project_information.linked_context(self.pm, target, question))
        trash = self.root / "trash"
        trash.mkdir()
        self.pm.trash_project(self.slug, trash=lambda folder: folder.rename(trash / folder.name) or True)
        gone = project_information.linked_context(self.pm, target, question)
        self.assertIn("Probe placement — Bench Fan (that project is gone) (pinned revision)", gone)  # its source
        self.assertEqual(gone.count("VX-71"), 1)  # the live link has nothing to read
        with mock.patch("systems.projects._utc_now", return_value="2030-01-01T00:00:00+00:00"):
            again = self.pm.create_project("Bench Fan")["slug"]
        self.assertEqual(again, self.slug)  # the same ID
        (self.pm._workspace(again) / "setup.md").write_text("# Probe placement\nAnother project: marker QQ-12.\n")
        self.pm.set_project_fact("Probe offset", "9", units="mm", slug=again)
        reused = project_information.linked_context(self.pm, target, question)
        self.assertNotIn("QQ-12", reused)
        self.assertIn("Bench Fan (that project is gone)", reused)
        for record in (live, fact_link):
            with self.assertRaises(OSError):
                project_information.reference_content(self.pm, record)
        self.assertEqual(project_information.backlinks(self.pm, again, path="setup.md"), [])
        exported = project_information.export_markdown(self.pm, self.store, target, self.root / "out.md").read_text()
        self.assertNotIn("QQ-12", exported)
        self.assertIn("From project: Bench Fan (that project is gone)", exported)
        self.assertIn("VX-71", exported)  # the pinned passage
        self.assertEqual(pinned["source_name"], "Bench Fan")
        chat = self.chat()
        chat._project_dialog = mock.Mock(return_value=None)
        for record, shown in ((live, "The source is no longer there."), (pinned, "VX-71")):
            chat._view_project_reference(target, record)
            args = chat._project_dialog.call_args[0]
            self.assertIn(shown, args[-1])
            self.assertIn("From project: Bench Fan (that project is gone)", args[-1])
            self.assertNotIn("--extra-button=Open source file", args)  # never the new project's file

    def test_capture_from_the_menu_takes_the_excerpt_in_its_own_box(self):
        # 2026-12-12: in the form's one-line field only the end of a multi-line paste showed.
        chat = self.chat()
        excerpt = "Section 4.2 Clearance\nKeep at least 20 mm between blade tips and the shroud."
        answers = ["capture", "Fan manual\x1fhttps://example.com/fan.pdf\x1fp. 12", excerpt]
        chat._project_dialog = mock.Mock(side_effect=lambda *args: answers.pop(0))
        chat._project_references(self.slug)
        box = chat._project_dialog.call_args_list[-1].args
        self.assertIn("--text-info", box)
        self.assertIn("--editable", box)
        record, = project_information.project_links(self.pm, self.slug)
        self.assertEqual((record["title"], record["excerpt"], record["section"], record["url"]),
                         ("Fan manual", excerpt, "p. 12", "https://example.com/fan.pdf"))
        answers[:] = ["capture", "Empty\x1f\x1f", "  "]
        chat._project_references(self.slug)
        self.assertEqual(len(project_information.project_links(self.pm, self.slug)), 1)  # nothing pasted: nothing kept

    def test_evidence_capture_keeps_provenance_without_creating_a_fact(self):
        reference = project_information.capture_reference(self.pm, self.slug, "Fan manual", "Probe at fixture inlet.",
                                                           location="https://example.invalid/manual", section="Page 8")
        self.assertIn("saved_at", reference)
        self.assertEqual(reference["section"], "Page 8")
        self.assertEqual(self.pm.project_facts(), [])
        self.assertIn("Probe at fixture inlet", project_information.linked_context(self.pm, self.slug, "Fan manual"))

    def test_captured_reference_can_be_selected_as_fact_evidence(self):
        reference = project_information.capture_reference(self.pm, self.slug, "Fan manual", "Probe at fixture inlet.")
        chat = self.chat()
        chat._project_dialog = mock.Mock(side_effect=["Probe location\x1ffixture inlet\x1f\x1freference: Fan manual", ""])
        self.assertTrue(chat._handle_project_fact_capture("Save a project fact"))
        fact, = self.pm.project_facts()
        self.assertEqual(fact["evidence"], {"reference_id": reference["id"]})
        path = project_information.export_markdown(self.pm, self.store, self.slug, self.root / "export.md")
        self.assertIn(f"[open reference](#reference-{reference['id']})", path.read_text())

    def test_labelled_capture_keeps_the_spoken_value_and_blank_fields(self):
        chat = self.chat()
        chat._say_local = mock.Mock(return_value=True)
        self.assertTrue(chat._handle_project_fact_capture(
            "Log a bench test name Intake Fan value 23.8 units V conditions running at half speed"))
        reading, = self.pm.project_facts(include_superseded=True)
        self.assertEqual((reading["key"], reading["value"], reading["units"]), ("Intake Fan", "23.8", "V"))
        self.assertEqual(reading["conditions"], "running at half speed")
        self.assertNotIn("setup", reading)
        self.assertEqual(self.pm.project_facts(), [])

    def test_a_spoken_bench_test_keeps_whispers_stops_and_commas_out_of_the_fields(self):
        chat = self.chat()
        chat._say_local = mock.Mock(return_value=True)
        for said in ("Log a bench test. Name, intake fan. Value, 23.8. Units, volts. Conditions, running at half speed.",
                     "Lock a bench test: name intake fan, value 23.8, unit volts, condition running at half speed",
                     "Record a benchtest. Names: intake fan. Values: 23.8. Units: volts. Conditions: running at half speed."):
            self.assertTrue(chat._handle_project_fact_capture(said), said)
            reading = self.pm.project_facts(include_superseded=True)[-1]
            self.assertEqual((reading["key"], reading["value"], reading["units"], reading["conditions"]),
                             ("intake fan", "23.8", "volts", "running at half speed"), said)
        chat._say_local.reset_mock()
        self.assertTrue(chat._handle_project_fact_capture("Log a bench test. Name, exhaust fan. Value, 12."))
        reading = self.pm.project_facts(include_superseded=True)[-1]
        self.assertEqual((reading["value"], reading.get("units", ""), reading.get("setup", "")), ("12", "", ""))
        self.assertEqual(chat._say_local.call_args[0][1], "Logged the bench measurement.")
        chat._run_project_action = mock.Mock()
        for said in ("Log a bench test.", "lock a bench test", "record the bench test", "Log bench tests"):
            self.assertTrue(chat._handle_project_fact_capture(said), said)
        self.assertEqual([call.args[0].action for call in chat._run_project_action.call_args_list], ["log_test"] * 4)

    def test_suggested_alias_needs_explicit_link_and_handoff_flag(self):
        fact = self.pm.set_project_fact("VX-447Q clearance", "40.75", units="mm")
        note = self.pm.active_workspace / "test plan.md"
        note.write_text("Verify the bench fan bracket during the test.")
        plans = project_information.suggested_mentions(self.pm, self.slug, fact["key"], "bench fan bracket")
        self.assertEqual(plans, [note.name])
        self.assertEqual(project_information.backlinks(self.pm, self.slug, fact_id=fact["id"]), [])
        link = project_information.link_fact(self.pm, self.slug, self.slug, fact["id"], mentioned_in=plans[0])
        self.assertEqual(project_information.handoff_bookmarks(self.pm, self.slug), "")
        project_information.set_handoff_bookmark(self.pm, self.slug, link["id"], True)
        self.assertIn("40.75 mm", project_information.handoff_bookmarks(self.pm, self.slug))
        self.assertEqual(project_information.backlinks(self.pm, self.slug, fact_id=fact["id"])[0]["link"]["mentioned_in"], note.name)
        project_information.set_handoff_bookmark(self.pm, self.slug, link["id"], False)
        self.assertEqual(project_information.handoff_bookmarks(self.pm, self.slug), "")


if __name__ == "__main__":
    unittest.main()
