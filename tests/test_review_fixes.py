"""The code review of 2026-12-12: each case it found, as it found it, so it stays fixed."""
from datetime import date, datetime
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import file_history, library  # noqa: E402
from systems.chat import Chat  # noqa: E402
from systems.projects import ProjectManager  # noqa: E402
from windows_skips import linux_only  # noqa: E402


def manager(root, auto_git=False):
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0, auto_git=auto_git)


def commit(workspace, when, message):
    env = dict(os.environ, GIT_AUTHOR_DATE=when.isoformat(), GIT_COMMITTER_DATE=when.isoformat())
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True, env=env)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message], cwd=workspace,
                   check=True, env=env)


class DataLoss(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.pm = manager(self.root)
        self.slug = self.pm.create_project("Bench Fan")["slug"]
        self.ws = self.pm._workspace(self.slug)
        self.said = []
        c = self.c = Chat.__new__(Chat)
        c.project_manager = self.pm
        c.library_view = library.LibraryView()
        c._say_local = lambda command, text: self.said.append(text) or True
        c.state = None

    def test_two_memos_in_one_minute_are_both_kept(self):
        c = self.c
        c._active_microphone = object()
        c.stop_event = mock.Mock(is_set=lambda: False)
        c.speak = lambda text, **kw: None
        c._memo_whisper = lambda: None
        c.stt = "base.en"
        c._suspend_microphone_capture = lambda source: None
        c._transcribe_local = lambda audio: audio
        for words in ("First memo.", "Second memo."):
            phrases = iter([words, "End memo."])
            c._capture_phrase = lambda source, stop_waiting=None, phrases=phrases: next(phrases, None)
            self.assertTrue(c._handle_memo("take a memo"))
        texts = sorted(path.read_text() for path in (self.ws / "memos").glob("*.md"))
        self.assertEqual(len(texts), 2)
        self.assertTrue(any("First memo." in t for t in texts) and any("Second memo." in t for t in texts))

    def test_a_bench_value_keeps_its_point(self):
        self.c._project_mode = lambda: True
        self.assertTrue(self.c._handle_project_fact_capture("Log a bench test. Name, blade gap. Value, .75. Units, mm."))
        fact = next(f for f in self.pm.project_facts(self.slug, include_superseded=True) if f["key"] == "blade gap")
        self.assertEqual((fact["value"], fact["units"]), ("0.75", "mm"))

    def test_a_new_workspace_file_never_lands_on_another(self):
        self.pm.open_project(self.slug)
        (self.ws / "workspace").mkdir()
        (self.ws / "config.py").write_text("ROOT = True\n")
        self.pm.write_workspace_file("workspace/config.py", "NEW = True\n")
        self.assertEqual((self.ws / "config.py").read_text(), "ROOT = True\n")
        self.assertEqual((self.ws / "workspace" / "config.py").read_text(), "NEW = True\n")
        (self.ws / "workspace").rename(self.ws / "elsewhere")
        self.pm.write_workspace_file("workspace/notes.md", "new\n")  # no workspace folder: where the brain meant
        self.assertEqual((self.ws / "notes.md").read_text(), "new\n")

    def test_a_long_reply_moves_into_a_project_whole(self):
        """Chat mode keeps no archive, so the shortened copy in the chat was all a move had (review 2026-12-12)."""
        c = self.c
        stored = []
        c.memory_store = mock.Mock(add_message=lambda **kw: stored.append(kw["content"]) or len(stored))
        c.session_id, c.active_profile_name = "s", "normal"
        c.chat_history, c.chat_history_ids = [], []
        c._project_mode = lambda: False
        c._project_for_message = lambda role, content: None
        c._history_guard = mock.MagicMock()
        c._show_projects = c._load_running_notes = lambda *a, **k: None
        c.speak = lambda *a, **k: None
        c._chat_notes = ""
        import threading
        c._visual_lock = threading.Lock()
        c._display_log = []
        c._warm_runtime_prompt = c._refresh_project_page = lambda *a, **k: None
        c._counted_by_tokens = lambda *a, **k: False
        long_reply = "start " + "word " * 1500 + "THE END"
        with mock.patch("config.CHAT_MODE_KEEPS", False), \
                mock.patch.object(Chat, "active_model", new_callable=mock.PropertyMock, return_value="m"):
            c._record_message("user", "Write me a long plan.")
            c._record_message("assistant", long_reply)
            kept = c.chat_history[-1]["content"]  # the chat's own copy is shortened: its start and end kept
            self.assertLess(len(kept), len(long_reply))
            self.assertIn("characters from the middle were left out here", kept)
            self.assertEqual(stored, [])  # and chat mode stored nothing
            self.assertTrue(c._move_chat_to_project("Long Plan"))
        self.assertIn(long_reply, stored)  # the whole reply, its end too


class HandOffNumbers(unittest.TestCase):
    """What the review showed the repair would have kept, each with zero lines dropped."""
    def test_a_number_keeps_its_unit(self):
        from systems import compaction
        self.assertEqual(compaction.repair_numbers("The gap is 20 cm.\nThe gap is 20 mm.", "The gap is 20 mm.",
                                                   most_dropped=1.0), ("The gap is 20 mm.", 1))
        self.assertEqual(compaction.repair_numbers("Budget is $1,200.", "The plate is 30 mm by 40 mm.",
                                                   most_dropped=1.0), ("", 1))
        self.assertEqual(compaction.repair_numbers("Thermal limit 43°C.", "Use the 43 mm bracket.", most_dropped=1.0),
                         ("", 1))
        self.assertEqual(compaction.repair_numbers("Delivers 54,000 BTU.", "60,000 BTU at 90%.", most_dropped=1.0),
                         ("Delivers 54,000 BTU.", 0))  # still worked out


class Trends(unittest.TestCase):
    def test_readings_in_two_units(self):
        from systems import fact_chart
        facts = [{"key": "Gap", "value": "10", "units": "mm", "created_at": "2026-12-10T09:00:00+00:00"},
                 {"key": "Gap", "value": "1", "units": "cm", "created_at": "2026-12-11T09:00:00+00:00"},
                 {"key": "Gap", "value": "3", "units": "V", "created_at": "2026-12-11T10:00:00+00:00"}]
        key, points = fact_chart.readings(facts, "gap")
        self.assertEqual([(round(p[1], 6), p[2]) for p in points], [(3.0, "V")])  # millimeters aren't volts
        facts.pop()
        key, points = fact_chart.readings(facts, "gap")
        said = fact_chart.trend(key, points)
        self.assertIn("1 cm to 1 cm, no change", said)  # not "10 cm to 1 cm, down 90%"


class TasksAndFacts(unittest.TestCase):
    def test_overdue_tomorrow_and_later(self):
        from systems import tasks_md
        today = date(2026, 12, 12)
        Task = tasks_md.Task
        def task(text, due):
            return mock.Mock(spec=Task, text=text, due=due, done=False, project="fan")
        tasks = [task("sand it", date(2026, 12, 10)), task("order parts", date(2026, 12, 13)),
                 task("paint it", date(2027, 1, 1))]
        names = {"fan": "Fan"}
        self.assertEqual(tasks_md.due_report(tasks, today, names=names, overdue_only=True),
                         "Overdue: sand it, due Thursday, on Fan.")
        self.assertEqual(tasks_md.due_report(tasks, today, names=names, on_day=date(2026, 12, 13)),
                         "Due tomorrow: order parts, on Fan.")
        self.assertEqual(tasks_md.due_report([tasks[2]], today, names=names),
                         "Nothing's due in the next 7 days. The next is paint it, due January 1st.")

    def test_at_least_and_at_most_take_the_number_itself(self):
        from systems import fact_query
        facts = [{"key": "Fan", "value": "20", "units": "V", "status": "recorded",
                  "created_at": "2026-12-12T09:00:00+00:00"}]
        for said in ("list the measurements of at least 20 volts", "list the measurements of at most 20 volts"):
            self.assertIn("Fan, 20 V", fact_query.answer(facts, said), said)
        self.assertEqual(fact_query.answer(facts, "list the measurements over 20 volts"), "No measurements match that.")

    def test_a_negative_value_in_front_matter(self):
        from systems import inline_fields
        text = "---\nlow temp: -5 °C\nhigh temp: 40 °C\ntags:\n- shed\n---\nNotes\n"
        self.assertEqual([(k, v) for k, v, n in inline_fields.fields(text)], [("low temp", "-5 °C"), ("high temp", "40 °C")])


class MixedPdfAndReminders(unittest.TestCase):
    def test_a_typed_cover_doesnt_hide_the_scanned_pages(self):
        from systems import project_files as pf
        folder = Path(tempfile.mkdtemp())
        pdf = folder / "manual.pdf"
        pdf.write_bytes(b"%PDF-1.4 mixed")
        cover = mock.Mock(extract_text=lambda: "Service manual title", images=[])
        scan = mock.Mock(extract_text=lambda: "", images=[mock.Mock(image=mock.Mock(width=1400, height=800))])
        with mock.patch("pypdf.PdfReader", return_value=mock.Mock(pages=[cover, scan])), \
                mock.patch("shutil.which", return_value="/usr/bin/tesseract"), \
                mock.patch("systems.ocr_cache.upright_words", return_value="Actual scan says sixteen millimeters"):
            words = pf._attached_words(pdf, 5000, folder / "cache")
        self.assertIn("Service manual title", words)
        self.assertIn("Actual scan says sixteen millimeters", words)

    def test_at_8_tonight_in_any_order(self):
        from systems import reminders
        now = datetime(2026, 12, 12, 8, 0)  # a Saturday morning
        for said in ("remind me at 8 tonight to call Pat", "remind me to call Pat at 8 tonight"):
            asked = reminders.parse(said, now)
            self.assertEqual((asked["task"], datetime.fromtimestamp(asked["due"]).hour), ("call pat", 20), said)


class PromptsTasksAndLinks(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.pm = manager(self.root)
        self.said = []
        c = self.c = Chat.__new__(Chat)
        c.project_manager = self.pm
        c.library_view = library.LibraryView()
        c._say_local = lambda command, text: self.said.append(text) or True
        c.state = None

    def test_a_prompt_that_runs_itself_runs_once(self):
        c = self.c
        sent = []
        c.submit_typed = lambda text: sent.append(text)
        with mock.patch("config.DATA_ROOT", self.root):
            (self.root / "prompts").mkdir()
            (self.root / "prompts" / "review.md").write_text("run my review\n")
            (self.root / "prompts" / "tests.md").write_text("Run every test twice.\n")
            self.assertTrue(c._handle_saved_prompt("run my review"))
            self.assertFalse(c._handle_saved_prompt(sent[-1]))  # its own words go on as typed: no loop
            self.assertEqual(len(sent), 1)
            self.assertFalse(c._handle_saved_prompt("run the tests"))  # a request of the owner's, prompt or not
            self.assertTrue(c._handle_saved_prompt("run my tests"))

    def test_an_empty_project_doesnt_tick_another_projects_task(self):
        c = self.c
        other = self.pm.create_project("Shed")["slug"]
        (self.pm._workspace(other) / "TASKS.md").write_text("- [ ] redraw panel\n")
        empty = self.pm.create_project("Empty")["slug"]
        self.pm.open_project(empty)
        c.library_view.open("projects", library.project_items(self.pm.list_projects()), grid=False,
                            extra={"slug": empty, "mode": "talk"})
        self.assertTrue(c._handle_task_command("mark the redraw panel task done"))
        self.assertEqual(self.said[-1], "I couldn't find that task.")
        self.assertIn("- [ ] redraw panel", (self.pm._workspace(other) / "TASKS.md").read_text())
        self.pm.close_project()
        c.library_view = library.LibraryView()  # on his face: any project's, and he says which
        self.assertTrue(c._handle_task_command("mark the redraw panel task done"))
        self.assertEqual(self.said[-1], "Ticked off redraw panel on Shed.")

    def test_an_older_project_gets_an_id_when_linked(self):
        from systems import project_information as info
        old = self.pm.create_project("Old Source")["slug"]
        metadata = self.pm._read_metadata(old)
        metadata.pop("project_id")  # made before project IDs
        self.pm._write_metadata(old, metadata)
        (self.pm._workspace(old) / "spec.md").write_text("# Spec\nGap 20 mm\n")
        here = self.pm.create_project("Here")["slug"]
        link = info.link_file(self.pm, here, old, "spec.md")
        self.assertTrue(link["target_id"])
        self.assertEqual(self.pm._read_metadata(old)["project_id"], link["target_id"])

    def test_run_the_one_word_prompt(self):
        c = self.c
        sent = []
        c.submit_typed = lambda text: sent.append(text)
        with mock.patch("config.DATA_ROOT", self.root):
            (self.root / "prompts").mkdir()
            (self.root / "prompts" / "tests.md").write_text("Run every test twice.\n")
            self.assertFalse(c._handle_saved_prompt("run the tests"))  # the owner's own request
            self.assertTrue(c._handle_saved_prompt("run the tests prompt"))  # said as a prompt
        self.assertEqual(sent, ["Run every test twice."])

    def test_a_link_knows_a_project_remade_in_the_same_second(self):
        from systems import project_information as info
        first = self.pm._read_metadata(self.pm.create_project("Source")["slug"])
        again = dict(first, project_id="another")  # trashed and made again, same name, same second
        with mock.patch.object(info, "_project_exists", return_value=True):
            record = {"target": "source", "target_id": first["project_id"], "target_created": first["created_at"]}
            self.assertTrue(info._same_source(mock.Mock(_read_metadata=lambda slug: first), record))
            self.assertFalse(info._same_source(mock.Mock(_read_metadata=lambda slug: again), record))


class LocalBrains(unittest.TestCase):
    def test_a_local_brain_gets_its_roles_tools(self):
        """Review 2026-12-12: a local Engineering brain got 0 tools for "calculate the torque" (built-in: 7), and a
        local Coding brain no edit, diff or check tools."""
        import config
        from systems import model_profiles
        from systems.context_policy import tool_names_for_request
        roles = {name: dict(profile) for name, profile in config.MODEL_PROFILES.items()}
        for role, request in (("engineering", "calculate the torque"), ("coding", "refactor the project")):
            key, settings = model_profiles.normalize({"name": f"My {role}", "model": "some-model:30b", "role": role})
            local = model_profiles.profile(settings, roles)
            c = Chat.__new__(Chat)
            c.active_profile_name = key
            with mock.patch.dict(config.MODEL_PROFILES, {key: local}):
                self.assertEqual(c._active_role(), role)
                self.assertEqual(tool_names_for_request(request, c._active_role(), True),
                                 tool_names_for_request(request, role, True))
        c.active_profile_name = "engineering"
        self.assertEqual(c._active_role(), "engineering")  # the built-in brains by their names, as before


class ExportToAnotherBmo(unittest.TestCase):
    """A project exported from one BMO and imported into another, with its own data and database (review 2026-12-12:
    its talk stayed behind, and a link into another project showed "The linked project is gone")."""
    def test_export_filters_out_a_previous_project_with_the_same_slug_and_date(self):
        from systems.persistence import MemoryStore
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            base = Path(tmp)
            pm = manager(base)
            old = pm.create_project("Test")
            pm.project_dir(old["slug"]).rename(base / "removed-project")
            new = pm.create_project("Test")
            self.assertEqual(old["slug"], new["slug"])
            chat = Chat.__new__(Chat)
            chat.project_manager = pm
            chat.memory_store = store = MemoryStore(base / "talk.sqlite3")
            stack.callback(store.close)   # before its folder goes: Windows can't delete an open file
            session = store.start_session()
            with mock.patch("systems.persistence._utc_now", return_value=new["created_at"]):
                for project, words in ((old, "previous project"), (new, "new project")):
                    store.add_message(session_id=session, role="user", project_slug=project["slug"],
                                      project_id=project["project_id"], content=words, model_profile="normal", model_name="m")
            self.assertEqual([row["content"] for row in chat._project_talk_for_export()], ["new project"])
            for use_fts in (store._fts_enabled, False):
                store._fts_enabled = use_fts
                found = store.search_messages("project", active_project_slug=new["slug"],
                                              **chat._project_chat_scope(new["slug"]))
                self.assertEqual([row["content"] for row in found], ["new project"])

    def test_notes_only_import_resets_foreign_cursors_before_new_messages(self):
        from systems import compaction
        from systems.persistence import MemoryStore
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            base = Path(tmp)
            usb = base / "usb"
            usb.mkdir()
            sender = manager(base / "sender")
            slug = sender.create_project("Notes Only")["slug"]
            compaction.save_notes(sender.project_dir(slug), "Old facts", 9999, compaction.wall_for("Old facts", 9999, 9))
            with mock.patch.object(sender, "removable_drives", return_value=[usb]):
                self.assertTrue(sender.export_active_project([])["ok"])
            receiver = manager(base / "receiver")
            imported = receiver.import_project_from_removable([usb])
            self.assertTrue(imported["ok"], imported)
            slug = imported["slug"]
            folder = receiver.project_dir(slug)
            notes, through = compaction.load_notes(folder)
            self.assertEqual((notes, through), ("Old facts", 0))
            self.assertEqual(compaction.load_wall(folder)["through"], 0)
            chat = Chat.__new__(Chat)
            chat.project_manager = receiver
            chat.memory_store = store = MemoryStore(base / "receiver" / "talk.sqlite3")
            stack.callback(store.close)   # before its folder goes: Windows can't delete an open file
            store.add_message(session_id=store.start_session(), role="user", content="New question", project_slug=slug,
                              project_id=chat._project_chat_scope(slug)["project_id"], model_profile="normal", model_name="m")
            self.assertEqual([row["content"] for row in chat._project_talk_for_export()], ["New question"])

    def test_failed_batch_and_failed_final_rename_retry_without_losing_dates(self):
        from systems.persistence import MemoryStore
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            base = Path(tmp)
            chat = Chat.__new__(Chat)
            chat.project_manager = pm = manager(base)
            slug = pm.create_project("Test")["slug"]
            source = pm.project_dir(slug) / "conversation.jsonl"
            dates = ["2026-02-02T12:00:00+00:00", "2026-02-03T12:00:00+00:00"]
            source.write_text("\n".join(json.dumps({"role": "user", "content": words, "created_at": when})
                                        for words, when in zip(("first", "second"), dates)))
            chat.memory_store = store = MemoryStore(base / "talk.sqlite3")
            stack.callback(store.close)   # before its folder goes: Windows can't delete an open file
            chat.session_id = store.start_session()
            chat.active_profile_name = "normal"
            with store._conn:
                store._conn.execute("CREATE TRIGGER break_import BEFORE INSERT ON messages WHEN NEW.content = 'second' "
                                    "BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END")
            with self.assertRaises(sqlite3.DatabaseError):
                chat._import_project_talk(slug)
            self.assertEqual(store.load_project_recent(slug, 10), [])
            self.assertTrue(source.exists())
            with store._conn:
                store._conn.execute("DROP TRIGGER break_import")
            with mock.patch.object(Path, "rename", side_effect=OSError("I/O error")), self.assertRaises(OSError):
                chat._import_project_talk(slug)
            self.assertTrue(source.exists())
            self.assertEqual(chat._import_project_talk(slug), 2)
            rows = store.load_project_recent(slug, 10, **chat._project_chat_scope(slug))
            self.assertEqual([(row["content"], row["created_at"]) for row in rows], list(zip(("first", "second"), dates)))

    def test_talk_and_linked_passages_go_along(self):
        from systems import compaction, project_information as info
        from systems.persistence import MemoryStore
        a_root, b_root, usb = (Path(tempfile.mkdtemp()) for _ in range(3))
        a = manager(a_root, auto_git=True)
        source = a.create_project("Source Notes")["slug"]
        (a._workspace(source) / "spec.md").write_text("# Spec\n## Gap\nGap 20 mm\n")
        slug = a.create_project("Heat Pump")["slug"]
        a.open_project(slug)
        info.link_file(a, slug, source, "spec.md", heading="Gap")
        store_a = MemoryStore(a_root / "conv.sqlite3")
        session = store_a.start_session()
        for role, text in (("user", "How big?"), ("assistant", "5-ton."), ("user", "What breaker?"),
                           ("assistant", "A 40 amp breaker.")):
            store_a.add_message(session_id=session, role=role, content=text, project_slug=slug, model_profile="normal",
                                model_name="m")
        compaction.save_notes(a.project_dir(slug), "Goal: size it. Chose 5-ton.", 2)  # the first two are in the notes
        sender = Chat.__new__(Chat)
        sender.project_manager, sender.memory_store = a, store_a
        with mock.patch.object(a, "removable_drives", return_value=[usb]):
            self.assertTrue(a.export_active_project(sender._project_talk_for_export())["ok"])
        b = manager(b_root, auto_git=True)
        store_b = MemoryStore(b_root / "conv.sqlite3")
        imported = b.import_project_from_removable([usb])
        self.assertTrue(imported["ok"])
        receiver = Chat.__new__(Chat)
        receiver.project_manager, receiver.memory_store = b, store_b
        receiver.session_id, receiver.active_profile_name = store_b.start_session(), "normal"
        with mock.patch.object(Chat, "active_model", new_callable=mock.PropertyMock, return_value="m"):
            self.assertEqual(receiver._import_project_talk(imported["slug"]), 2)
            self.assertEqual(receiver._import_project_talk(imported["slug"]), 0)  # once only
        through = compaction.load_notes(b.project_dir(imported["slug"]))[1]
        self.assertEqual([m["content"] for m in store_b.load_project_recent(imported["slug"], 10, after_id=through)],
                         ["What breaker?", "A 40 amp breaker."])
        link = info.project_links(b, imported["slug"])[0]
        self.assertEqual(info.reference_content(b, link), "## Gap\nGap 20 mm")  # its passage came along


class FileHistory(unittest.TestCase):
    def test_diff_includes_staged_unstaged_and_untracked_work(self):
        workspace = self.pm._workspace(self.slug)
        (workspace / "tracked.txt").write_text("initial")
        commit(workspace, datetime(2026, 12, 12), "Initial")
        (workspace / "tracked.txt").write_text("staged update")
        self.pm._git(self.slug, "add", "tracked.txt")
        (workspace / "tracked.txt").write_text("working update")
        (workspace / "new.txt").write_text("untracked")
        diff = self.pm.git_diff()
        for snippet in ("+staged update", "+working update", "[Untracked files]\nnew.txt"):
            self.assertIn(snippet, diff)

    @linux_only('file modes')
    def test_custom_template_retains_executable_mode_after_expansion(self):
        from systems import project_templates
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            template = base / "templates" / "example"
            template.mkdir(parents=True)
            script = template / "run.sh"
            script.write_text("#!/bin/sh\necho {{name}}\n")
            script.chmod(0o755)
            workspace = base / "new"
            project_templates.apply("example", workspace, "New Thing", template.parent)
            self.assertEqual((workspace / "run.sh").stat().st_mode & 0o777, 0o755)
            self.assertIn("echo New Thing", (workspace / "run.sh").read_text())

    def setUp(self):
        self.pm = manager(Path(tempfile.mkdtemp()), auto_git=True)
        self.slug = self.pm.create_project("Heat Pump")["slug"]
        self.pm.open_project(self.slug)
        self.ws = self.pm._workspace(self.slug)
        self.pm.ensure_git(self.slug)
        self.plan = self.ws / "plan.md"
        for when, text in ((datetime(2026, 12, 10, 9), "# Plan\n- size it\n"),
                           (datetime(2026, 12, 11, 9), "# Plan\n- size it\n- pick ducts\n"),
                           (datetime(2026, 12, 12, 9), "# Plan\n- size it\n- pick ducts\n- wire it\n")):
            self.plan.write_text(text)
            commit(self.ws, when, f"Bemo: {when.day}")

    def test_yesterdays_changes_leave_out_todays(self):
        changes = file_history.changes_since(self.pm, self.slug, "plan.md", date(2026, 12, 11), until=date(2026, 12, 12))
        self.assertEqual(changes["added"], 1)
        self.assertEqual(changes["lines"], ["added: - pick ducts"])  # not today's "wire it"

    def test_a_restore_that_cant_save_leaves_the_file_alone(self):
        self.plan.write_text("today's unsaved words\n")
        real = self.pm.snapshot
        with mock.patch.object(self.pm, "snapshot", return_value={"ok": False, "reason": "git-commit-failed"}):
            result = file_history.restore(self.pm, self.slug, "plan.md", date(2026, 12, 12))
        self.assertEqual(result["reason"], "snapshot")
        self.assertEqual(self.plan.read_text(), "today's unsaved words\n")
        calls = iter([None, {"ok": False, "reason": "git-commit-failed"}])  # the first save works, the second doesn't
        with mock.patch.object(self.pm, "snapshot", side_effect=lambda *a, **k: next(calls) or real(*a, **k)):
            result = file_history.restore(self.pm, self.slug, "plan.md", date(2026, 12, 12))
        self.assertFalse(result["ok"])
        self.assertEqual(self.plan.read_text(), "today's unsaved words\n")  # put back as it was

    def test_a_picture_comes_back_byte_for_byte(self):
        picture = self.ws / "label.png"
        old = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
        picture.write_bytes(old)
        commit(self.ws, datetime(2026, 12, 11, 10), "Bemo: picture")
        picture.write_bytes(b"\x89PNG\r\n\x1a\nnew")
        commit(self.ws, datetime(2026, 12, 12, 10), "Bemo: new picture")
        self.assertTrue(file_history.restore(self.pm, self.slug, "label.png", date(2026, 12, 12))["ok"])
        self.assertEqual(picture.read_bytes(), old)

    def test_a_date_older_than_the_newest_fifty(self):
        for n in range(55):
            self.plan.write_text(f"# Plan\nversion {n}\n")
            commit(self.ws, datetime(2026, 12, 12, 10, n), f"Bemo: {n}")
        self.assertIn("has 58 saved versions", file_history.spoken_history(
            "plan.md", file_history.versions(self.pm, self.slug, "plan.md", limit=None), datetime(2026, 12, 12, 12)))
        self.assertTrue(file_history.restore(self.pm, self.slug, "plan.md", date(2026, 12, 11))["ok"])
        self.assertEqual(self.plan.read_text(), "# Plan\n- size it\n")  # the version from before December 11


if __name__ == "__main__":
    unittest.main()
