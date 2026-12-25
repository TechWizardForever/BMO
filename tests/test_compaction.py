"""Auto-compact for project chats (2026-12-09; design and wording OK'd by the owner): the newest messages word for
word, the rest as the project's running notes; a cheap tidy-up first, then a fold by the loaded brain. A heads-up at
70%; at 80%, or "compact the chat" any time, BMO says so and tidies up with typing, brain switching and talking to him
waiting until he's done (the owner's call that evening)."""
import collections
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import config
from systems import compaction, library
from systems.chat import Chat, State
from systems.interface import InterfaceSettings
from systems.persistence import MemoryStore
from systems.projects import ProjectManager
from chat_source import chat_source, method_source  # noqa: E402
from windows_skips import full_edition  # noqa: E402

CODE = "File: cutlist.py\n```python\n" + "".join(f"line_{n} = {n}\n" for n in range(20)) + "```"


class Pieces(unittest.TestCase):
    def test_the_owners_wording(self):
        self.assertEqual(compaction.NOTES_INSTRUCTION.format(name="Garden"), (
            "These are the running notes for the project \"Garden\", and the oldest part of its chat, which the brains "
            "won't see word for word any more. Fold what still matters from the chat into the notes, and give back all "
            "the notes, with these headings:\nGoal and where it stands (two or three lines)\nWorked out and decided "
            "(each answer, result and choice the project builds on, with its numbers and why)\nProblems solved (only "
            "what actually went wrong: the cause, and the fix)\nTried and ruled out (what was tried or considered, and why it didn't "
            "work)\nMust have, and limits\nStill open (only what the chat raised and didn't solve; often nothing)\n"
            "Next (the steps the chat agreed on)\nPut each thing under one heading only, and don't repeat it under "
            "another. Conclusions matter most: keep every answer, result, fix and decision the project still builds on, "
            "with its exact numbers, sizes, units, part names and file names and a few words of why; never drop one to "
            "save room, shorten the rest first. When the chat changes or replaces something, keep only the new version "
            "and say what it replaced. Write short lines with the numbers, not full sentences, and leave out general "
            "explanation, greetings and small talk. Don't add anything that isn't in the notes or the chat, and leave a "
            "heading empty rather than guess. Keep the notes as short as the project allows: about 300 words while it's "
            "young, growing to at most about 600 as conclusions pile up. Copy the facts explicitly stated in the "
            "source. Preserve the stated unit, or keep the value without a unit if the source did not give one. "
            "Leave a heading empty when there is no evidence for it, including prior values, tests, root causes, "
            "materials, or dimensions."))
        asked = compaction.fold_messages("Garden", "", "You: hi")[0]["content"]
        self.assertTrue(asked.endswith("\n\nNotes so far:\n(none yet)\n\nOldest part of the chat:\nYou: hi"))

    def test_tidying_old_code(self):
        # "Saved in the project" only when it's checked to be (2026-12-13).
        self.assertEqual(compaction.tidy_text("Here it is.\n" + CODE + "\nDone.", saved=lambda name, code: True),
                         "Here it is.\n[the code for cutlist.py was shown here; it's saved in the project]\nDone.")
        self.assertEqual(compaction.tidy_text("Here it is.\n" + CODE + "\nDone."),
                         "Here it is.\n[the code for cutlist.py was shown here]\nDone.")
        self.assertEqual(compaction.tidy_text("```\n" + "x\n" * 30 + "```"), "[30 lines of code were shown here]")
        small = "Try `ls`:\n```\nls -l\n```"
        self.assertEqual(compaction.tidy_text(small), small)  # a little code stays
        history = [{"role": "assistant", "content": CODE}, {"role": "user", "content": "ok"},
                   {"role": "assistant", "content": CODE}]
        saved = compaction.tidy(history, keep=2)
        self.assertGreater(saved, 100)
        self.assertTrue(history[0]["content"].startswith("[the code for cutlist.py"))
        self.assertEqual(history[2]["content"], CODE)  # the newest stay word for word

    def test_how_full_and_where_to_cut(self):
        history = [{"role": "user" if n % 2 == 0 else "assistant", "content": "x" * 100} for n in range(20)]
        self.assertAlmostEqual(compaction.fullness(history, 4000, 32), 0.625)
        self.assertAlmostEqual(compaction.fullness(history[:4], 4000, 5), 0.8)  # by message count too
        n = compaction.cut(history, 4000, 6, 0.40)
        self.assertEqual(n, 4)  # 2,000 characters -> 1,600 or less, starting with something the owner said
        self.assertEqual(history[n]["role"], "user")
        self.assertEqual(compaction.cut(history, 4000, 6, 0.0), 14)  # asked: all but the newest 6
        self.assertEqual(compaction.cut(history, 100000, 6, 0.40), 0)  # nothing to do

    def test_the_slice_given_to_the_brain(self):
        rows = [{"id": n + 1, "role": "user" if n % 2 == 0 else "assistant", "content": f"message {n} " + "w " * 30}
                for n in range(10)]
        text, last = compaction.transcript(rows, 300)
        self.assertTrue(text.startswith("You: message 0"))
        self.assertEqual(last % 2, 0)  # it ends with an answer, not a question cut from it
        self.assertLessEqual(len(text), 300)
        whole, last = compaction.transcript(rows, 100000)
        self.assertEqual((whole.count("\n"), last), (9, 10))
        huge = {"id": 1, "role": "user", "content": "y" * 9000}
        self.assertEqual(compaction.transcript([huge], 500), ("", 0))
        parts = list(compaction.transcript_fragments(huge, 500))
        self.assertTrue(all(len(part) <= 500 for part in parts))
        self.assertEqual("".join(part.removeprefix("You: ") for part in parts), huge["content"])
        # Its end too, where a long answer usually gives its conclusion (2026-12-10: only the start was kept).
        answer = "Background. " * 800 + "So the fix is 2/0 cable and a 21 volt cutoff."
        slices = list(compaction.transcript_fragments({"id": 1, "role": "assistant", "content": answer}, 4000))
        self.assertTrue(slices[0].startswith("BMO: Background."))
        self.assertTrue(slices[-1].endswith("So the fix is 2/0 cable and a 21 volt cutoff."))

    def test_notes_must_keep_the_temperature_scale_and_reported_values(self):
        source = "Setpoint 58.4 degrees. Target water temperature 29.0 °F. Final count 47."
        self.assertTrue(compaction.grounded_numbers("58.40 degrees, 29 °F, 47.", source))
        self.assertFalse(compaction.grounded_numbers("58.4 °C and 47.", source))
        self.assertFalse(compaction.grounded_numbers("29 °C and 47.", source))
        self.assertFalse(compaction.grounded_numbers("47 plus a previous setpoint of 55.", source))
        self.assertFalse(compaction.grounded_numbers("Changed the aperture to 25mm.", source))
        self.assertTrue(compaction.grounded_numbers("Final count 047.", source))
        self.assertTrue(compaction.grounded_numbers("1. Final count 47.", source))

    def test_the_walls_short_summary(self):
        self.assertEqual(compaction.short_summary("Goal and where it stands\nA garage shelf. Cut list written.\n\n"
                                                  "Decided (and why)\n- plywood"), "A garage shelf. Cut list written.")
        self.assertEqual(compaction.short_summary("## Goal and where it stands\n- A shelf.\n- Tests to do.\n"
                                                  "## Decided (and why)\n- x"), "A shelf. Tests to do.")
        self.assertEqual(compaction.short_summary("**Goal and where it stands:** a shelf\n**Decided (and why):**"),
                         "a shelf")
        # With the heading's hint copied in (2026-12-10 wording).
        self.assertEqual(compaction.short_summary("Goal and where it stands (two or three lines)\nShed on solar. Wired.\n\n"
                                                  "Worked out and decided\n- 24 V"), "Shed on solar. Wired.")
        long = compaction.short_summary("Goal and where it stands\n" + "A long sentence about the shelf. " * 20)
        self.assertLessEqual(len(long), 240)
        self.assertTrue(long.endswith("."))

    def test_only_the_newest_wall_is_kept(self):
        folder = Path(tempfile.mkdtemp())
        self.assertIsNone(compaction.load_wall(folder))
        compaction.save_notes(folder, "Goal and where it stands\nOne.", 10, wall=compaction.wall_for("Goal and where it stands\nOne.", 10, 8))
        compaction.save_notes(folder, "Goal and where it stands\nTwo.", 12)  # a slice: the wall stays
        self.assertEqual(compaction.load_wall(folder)["through"], 10)
        compaction.save_notes(folder, "Goal and where it stands\nThree.", 30, wall=compaction.wall_for("Goal and where it stands\nThree.", 30, 6))
        wall = compaction.load_wall(folder)
        self.assertEqual((wall["through"], wall["messages"], wall["summary"]), (30, 6, "Three."))

    def test_long_notes_keep_their_start_and_their_next_steps(self):
        notes = "Goal and where it stands\n" + "A long goal. " * 300 + "\nNext\n- Write the tests"
        given = compaction.fitted_notes(notes, 1500)
        self.assertLessEqual(len(given), 1500)
        self.assertTrue(given.startswith("Goal and where it stands"))
        self.assertTrue(given.endswith("Next\n- Write the tests"))
        self.assertIn("[... part of the notes left out ...]", given)
        self.assertEqual(compaction.fitted_notes("short", 1500), "short")

    def test_notes_kept_beside_the_project(self):
        folder = Path(tempfile.mkdtemp())
        self.assertEqual(compaction.load_notes(folder), ("", 0))
        compaction.save_notes(folder, "Goal and where it stands\nA shelf.", 42)
        self.assertEqual(compaction.load_notes(folder), ("Goal and where it stands\nA shelf.", 42))
        self.assertEqual(compaction.clean_notes("<think>hmm</think>\n```\nNext\nPaint.\n```"), "Next\nPaint.")


def chat():
    root = Path(tempfile.mkdtemp())
    c = Chat.__new__(Chat)
    c.project_manager = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                                       exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                       retrieval_chunks=2, reindex_interval_seconds=0.0, auto_git=False)
    c.memory_store = MemoryStore(root / "memory.db")
    c.session_id = c.memory_store.start_session()
    c.interface_settings = InterfaceSettings(root / "interface.json")
    c.library_view = library.LibraryView()
    c.active_profile_name = "normal"
    c.state = State.READY
    c.stop_event = threading.Event()
    c._visual_lock = threading.RLock()
    c._display_log = []
    c._live_user_text = c._live_assistant_text = ""
    c._typed = collections.deque()
    c.note_user_activity = lambda: None
    c.said = []
    c._say_local = lambda command, text: c.said.append(text) or True
    c.speak = c.said.append
    c._archive_local_exchange = lambda *a, **k: None
    c._music_playing = lambda: False
    c._installed_ollama_models = lambda: []
    c.chat_history, c.chat_history_ids = [], []
    c.warmed = []
    c._warm_runtime_prompt = lambda background=False, **kwargs: c.warmed.append(background)
    c.folds, c.fold_requests = [], []

    def fold(messages, cancel, **kw):
        c.folds.append(messages[-1]["content"])
        c.fold_requests.append(messages)
        c.fold_tools = kw.get("tools")
        return f"Goal and where it stands\nA garage shelf (fold {len(c.folds)})."
    c._fold = fold

    def prompt(user_input="", *, tool_schema_chars=0, prefix_only=False):  # the chat as a turn's prompt starts
        assert prefix_only
        notes = c._running_notes()
        return ([{"role": "system", "content": "You are BMO."}] + ([{"role": "system", "content": notes}] if notes else [])
                + [dict(m) for m in c.chat_history])
    c._ollama_messages = prompt
    c._effective_context = lambda: 8192
    return c


@full_edition('project mode')
class InProjectMode(unittest.TestCase):
    def setUp(self):
        # The mechanics, in a chat with the room it had on Ollama (the room now follows the engine's speed: TokenLimit).
        for name, value in (("PROJECT_CHAT_CHAR_BUDGET", 8000), ("HISTORY_CONTEXT_CHAR_BUDGET", 4800), ("COMPACT_TO", 0.40)):
            room = mock.patch.object(config, name, value)
            room.start()
            self.addCleanup(room.stop)
        self.c = chat()
        self.c.project_manager.create_project("Garage Shelf")
        self.c._open_project_list("project mode")

    def talk(self, exchanges, size=300):
        for n in range(exchanges):
            self.c._record_message("user", f"question {n} " + "q" * size)
            self.c._record_message("assistant", f"answer {n} " + "a" * size)

    def test_long_archived_message_is_folded_only_after_every_fragment(self):
        c = self.c
        c._record_message("user", "alpha " * 120 + "retain middle fact 9187 " + "omega " * 120)
        message_id = c.chat_history_ids[-1]
        requests = []

        def fold(messages, cancel, **kwargs):
            requests.append(messages[-1]["content"])
            return "" if len(requests) == 2 else "Goal and where it stands\nKeep the facts."

        c._fold = fold
        with mock.patch.multiple(config, COMPACT_SLICE_CHARS=200, COMPACT_NOTES_CHARS=200):
            self.assertEqual(c._fold_slices("garage-shelf", threading.Event(), message_id, "Garage Shelf", None), 0)
            self.assertEqual(c._notes_through(), 0)
            self.assertEqual(c.chat_history_ids, [message_id])
            c._fold = lambda messages, cancel, **kwargs: requests.append(messages[-1]["content"]) or "Goal and where it stands\nKeep the facts."
            self.assertEqual(c._fold_slices("garage-shelf", threading.Event(), message_id, "Garage Shelf", None), 1)
        self.assertTrue(any("retain middle fact 9187" in request for request in requests))
        self.assertEqual(c._notes_through(), message_id)
        self.assertFalse(c.chat_history_ids)

    def test_single_message_fold_keeps_the_source_verbatim_and_restores_it_on_reopen(self):
        c = self.c
        slug = c.project_manager.active_slug
        folder = c.project_manager.project_dir(slug)
        source = "Final label: Amber Finch.\n\n" + "Background detail. " * 100 + "\n\nSetpoint: 58.4 degrees."
        c._record_message("user", source)
        original_id = c.chat_history_ids[-1]
        c._record_message("user", "The shipping box is on order.")
        with mock.patch.object(config, "COMPACT_SLICE_CHARS", 200):
            self.assertTrue(c._fold_oldest(slug, threading.Event(), 1000, 1, 0.40))
        self.assertEqual(c.folds, [])
        expected = "Archived messages (verbatim):\nYou: " + source
        self.assertEqual(compaction.load_notes(folder), (expected, original_id))
        self.assertEqual(compaction.load_wall(folder)["through"], original_id)
        c.project_manager.close_project()
        c._project_changed()
        c.project_manager.open_project(slug)
        c._project_changed()
        self.assertEqual(c._running_notes(), expected)
        self.assertEqual(c.chat_history, [{"role": "user", "content": "The shipping box is on order."}])
        stored = c.memory_store.messages_after(0, limit=1, before_id=original_id, project_slug=slug)
        self.assertEqual(stored[0]["content"], source)

    def test_rejected_fold_falls_back_to_whole_messages_when_they_fit(self):
        for method in ("_fold_after_chat", "_fold_slices"):
            with self.subTest(method=method):
                c = chat()
                slug = c.project_manager.create_project("Garage Shelf")["slug"]
                c._open_project_list("project mode")
                folder = c.project_manager.project_dir(slug)
                compaction.save_notes(folder, "Original project goal.", 0)
                c._project_changed()
                c._record_message("user", "Setpoint 58.4 degrees.")
                c._record_message("assistant", "Recorded as given.")
                cut_id = c.chat_history_ids[-1]
                c._fold = mock.Mock(side_effect=compaction.UnverifiedNotes)
                args = ("Garage Shelf", None) if method == "_fold_slices" else (None,)
                self.assertEqual(getattr(c, method)(slug, threading.Event(), cut_id, *args), 2)
                c._fold.assert_called_once()
                self.assertEqual(compaction.load_notes(folder), (
                    "Original project goal.\n\nArchived messages (verbatim):\nYou: Setpoint 58.4 degrees."
                    "\n\nBMO: Recorded as given.", cut_id,
                ))

    def test_rejected_fold_over_the_notes_budget_keeps_the_prior_checkpoint(self):
        c = self.c
        slug = c.project_manager.active_slug
        folder = c.project_manager.project_dir(slug)
        c._record_message("user", "Original project goal.")
        through = c.chat_history_ids[-1]
        compaction.save_notes(folder, "Original project goal.", through)
        c._project_changed()
        c._record_message("user", "Setpoint 58.4 degrees.")
        c._record_message("assistant", "Recorded as given.")
        pending_ids = list(c.chat_history_ids)
        c._fold = mock.Mock(side_effect=compaction.UnverifiedNotes)
        with mock.patch.object(config, "COMPACT_NOTES_CHARS", 60):
            self.assertEqual(c._fold_slices(slug, threading.Event(), pending_ids[-1], "Garage Shelf", None), 0)
        self.assertEqual(compaction.load_notes(folder), ("Original project goal.", through))
        self.assertEqual(c.chat_history_ids, pending_ids)

    def test_partial_fold_stream_cannot_replace_notes(self):
        c = self.c
        del c._fold
        response = mock.MagicMock(status=200)
        partial = b'{"message":{"content":"partial notes"}}'
        with mock.patch("systems.chat.http.client.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value = response
            response.__iter__.side_effect = lambda: iter([partial])
            self.assertEqual(c._fold([], threading.Event()), "")
            response.__iter__.side_effect = lambda: iter([partial, b'{"done":true,"done_reason":"stop"}'])
            self.assertEqual(c._fold([], threading.Event()), "partial notes")

    def test_completed_fold_with_unverified_values_is_rejected(self):
        c = self.c
        del c._fold
        response = mock.MagicMock(status=200)
        response.__iter__.side_effect = lambda: iter([
            rb'{"message":{"content":"Setpoint 58.4 \u00b0C, previously 55."}}',
            b'{"done":true,"done_reason":"stop"}',
        ])
        with mock.patch("systems.chat.http.client.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value = response
            with self.assertRaises(compaction.UnverifiedNotes):
                c._fold([], threading.Event(), evidence="Setpoint 58.4 degrees")

    def test_a_fold_sends_its_tools_as_a_turn_does(self):
        # 2026-12-13: sent raw, a tool's "minimum" made the tools differ from the turn's (the ollama library leaves it
        # out), so the brain read the whole chat again for every tidy-up: 10 minutes on Heavy Coding.
        from ollama._client import _copy_tools
        c = self.c
        del c._fold
        tools = [{"type": "function", "function": {"name": "find_files", "description": "Find files.", "parameters": {
            "type": "object", "required": ["query"], "properties": {
                "query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}}}}]
        response = mock.MagicMock(status=200)
        response.__iter__.side_effect = lambda: iter([b'{"message":{"content":"notes"}}', b'{"done":true}'])
        with mock.patch("systems.chat.http.client.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value = response
            c._fold([], threading.Event(), tools=tools)
            sent = json.loads(connection.return_value.request.call_args.kwargs["body"])
        self.assertEqual(sent["tools"], [t.model_dump(exclude_none=True) for t in _copy_tools(tools)])
        self.assertNotIn("minimum", json.dumps(sent["tools"]))

    def test_a_fold_with_one_unbacked_line_keeps_the_rest(self):
        # 2026-12-13: one made-up count refused the whole fold, and the chat was folded again ten messages at a time.
        c = self.c
        del c._fold
        notes = ("Goal and where it stands\nBracket 1: plate 4.5 mm, M3 bolts.\nBracket 2: plate 8.5 mm, M4 bolts.\n"
                 "Stud spacing 16 inches.\n62 steps so far.")
        response = mock.MagicMock(status=200)
        response.__iter__.side_effect = lambda: iter([
            json.dumps({"message": {"content": notes}}).encode(), b'{"done":true,"done_reason":"stop"}'])
        evidence = ("Bracket 1: plate 4.5 mm with M3 bolts. Bracket 2: plate 8.5 mm with M4 bolts. "
                    "The stud spacing is 16 inches.")
        with mock.patch("systems.chat.http.client.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value = response
            kept = c._fold([], threading.Event(), evidence=evidence)
        self.assertIn("Bracket 2: plate 8.5 mm, M4 bolts.", kept)
        self.assertNotIn("62 steps", kept)

    def test_cached_fold_checks_for_a_gap_after_row_200(self):
        c = self.c
        c.chat_history_ids = list(range(1, 201)) + [202]
        c.chat_history = [{"role": "assistant", "content": "a"} for _ in c.chat_history_ids]
        c.memory_store.messages_after = lambda through, limit, **kw: [{"id": i} for i in range(1, min(202, limit)+1)]
        self.assertIsNone(c._fold_after_chat("garage-shelf", threading.Event(), 202, None))
        self.assertFalse(c.folds)

    def test_the_fold_is_read_with_the_last_answers_tools(self):
        # They come first in what the brain reads; without them the fold would read the whole chat again (2026-12-10).
        tools = [{"type": "function", "function": {"name": "request_local_tools", "parameters": {}}}]
        self.talk(10)
        self.c._project_read_tools = {"normal": tools}
        self.assertEqual(self.c._compact("garage-shelf", threading.Event()), "folded")
        self.assertEqual(self.c.fold_tools, tools)

    def test_more_room_in_project_mode(self):
        self.assertEqual(self.c._chat_room(), config.PROJECT_CHAT_CHAR_BUDGET)
        self.c.library_view.close()
        self.assertEqual(self.c._chat_room(), config.HISTORY_CONTEXT_CHAR_BUDGET)

    def test_folded_into_the_notes_when_its_getting_full(self):
        c = self.c
        self.talk(4)
        self.assertFalse(c._compaction_heads_up_due())
        self.talk(6)
        self.assertTrue(c._compaction_heads_up_due())
        before = len(c.chat_history)
        self.assertEqual(c._compact("garage-shelf", threading.Event()), "folded")
        self.assertLessEqual(c._chat_fullness(), config.COMPACT_TO + 0.01)
        self.assertGreaterEqual(len(c.chat_history), config.COMPACT_KEEP_MESSAGES)
        self.assertLess(len(c.chat_history), before)
        self.assertEqual(c.chat_history[0]["role"], "user")
        # Fix 2 (2026-12-09): the request goes after the chat as the brain last read it.
        self.assertEqual(c.folds[0], compaction.FOLD_AFTER_CHAT)
        sent = c.fold_requests[0]
        self.assertEqual(sent[0]["content"], "You are BMO.")
        self.assertTrue(sent[1]["content"].startswith("question 0"))
        self.assertEqual(len(sent), 1 + before + 1)
        self.assertIsNone(c.fold_tools)  # no answer yet, so no tools it was read with
        notes, through = compaction.load_notes(c.project_manager.project_dir("garage-shelf"))
        self.assertTrue(notes.startswith("Goal and where it stands"))
        self.assertEqual(through, c.chat_history_ids[0] - 1)
        self.assertEqual(c._running_notes(), notes)
        self.assertEqual(c.warmed, [True])  # the new prompt is read now, not at the next answer
        # Opened again later: the notes, and only the messages after them.
        c._project_changed()
        self.assertTrue(all(i > through for i in c.chat_history_ids))
        self.assertEqual(c._notes["text"], notes)

    def test_notes_go_to_the_brain_after_its_instructions(self):
        source = chat_source()
        build = method_source('_ollama_messages', source=source)
        self.assertLess(build.index("piece = self._project_mode_brief(brains)"),
                        build.index("piece = NOTES_LABEL + fitted_notes(notes, int(config.COMPACT_NOTES_CHARS))"))
        self.assertLess(build.index("piece = NOTES_LABEL + fitted_notes"), build.index("prior_history = list(self.chat_history)"))

    def test_main_measurement_guidance_goes_next_to_the_live_question(self):
        c = self.c
        del c._ollama_messages
        c.conversation_summary = ""
        c.task_ledger = mock.Mock(prompt_context=lambda **kw: "")
        question = "What are the sensor setpoint and opening diameter?"
        guidance = {"role": "system", "content": compaction.MEASUREMENT_RECALL}
        self.assertNotIn(guidance, c._ollama_messages(question, recorded=False))

        folder = c.project_manager.project_dir(c.project_manager.active_slug)
        compaction.save_notes(folder, "Setpoint 58.4 degrees. Opening diameter 19.25 mm.", 0)
        c._project_changed()
        messages = c._ollama_messages(question, recorded=False)
        self.assertEqual(messages[-2:], [guidance, {"role": "user", "content": question}])
        self.assertEqual(c._ollama_messages(prefix_only=True), messages[:-2])

    def test_old_code_is_tidied_first_without_a_brain(self):
        c = self.c
        for n in range(4):
            c._record_message("user", f"write part {n}")
            c._record_message("assistant", "Here you go.\n" + CODE * 3)
        c._record_message("user", "thanks")
        self.assertEqual(c._compact("garage-shelf", threading.Event()), "tidied")
        self.assertEqual(c.folds, [])
        self.assertIn("[the code for cutlist.py was shown here", c.chat_history[1]["content"])

    def test_tidy_ups_never_touch_the_projects_files(self):
        # The owner's rule (2026-12-13): a tidy-up changes only BMO's chat and its notes, never a saved program.
        c = self.c
        pm = c.project_manager
        workspace = pm._workspace("garage-shelf")
        programs = {"cutlist.py": CODE * 3, "src/app.py": "print('app')\n"}
        for name, text in programs.items():
            (workspace / name).parent.mkdir(parents=True, exist_ok=True)
            (workspace / name).write_text(text)
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in workspace.rglob("*") if p.is_file()}
        for n in range(4):
            c._record_message("user", f"write part {n}")
            c._record_message("assistant", "File: cutlist.py\n" + CODE * 3)
        c._record_message("user", "thanks")
        self.assertEqual(c._compact("garage-shelf", threading.Event()), "tidied")
        self.talk(10)
        self.assertEqual(c._compact("garage-shelf", threading.Event()), "folded")
        after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in workspace.rglob("*") if p.is_file()}
        self.assertEqual(after, before)  # every file still there, byte for byte, not even rewritten

    def test_it_stops_when_the_owner_talks(self):
        c = self.c
        self.talk(10)
        before = list(c.chat_history_ids)
        cancel = threading.Event()

        def interrupted(messages, cancel_, **kw):
            cancel.set()  # "Hey BMO" mid-fold
            return ""
        c._fold = interrupted
        self.assertEqual(c._compact("garage-shelf", cancel), "")
        self.assertEqual(c.chat_history_ids, before)
        self.assertEqual(compaction.load_notes(c.project_manager.project_dir("garage-shelf")), ("", 0))

    def test_never_while_working_only_when_idle(self):
        # Owner 2026-12-14: the tidy-up must never get in the way of his work; only once the task is finished and saved.
        c = self.c
        open_task = {"status": "in_progress"}
        c.task_ledger = type("Ledger", (), {"active_task": lambda self: open_task})()
        self.talk(11)  # 80% full
        c._last_prompt_tokens = (7000, 8192)  # and near the brain's limit
        self.assertFalse(c._compaction_required())
        open_task["status"] = "interrupted"  # stopped part way: still his work
        self.assertFalse(c._compaction_required())
        c.task_ledger = type("Ledger", (), {"active_task": lambda self: None})()  # finished: nothing open
        c._idle_since = time.monotonic() - 30  # but he answered only half a minute ago
        self.assertFalse(c._compaction_required())
        c._idle_since = time.monotonic() - config.TIDY_IDLE_SECONDS - 1  # idle a couple of minutes: now
        self.assertTrue(c._compaction_required())
        self.assertIn("self._chat_mode_full() and self._idle_for_tidy_up()", chat_source())

    def test_a_heads_up_once_then_a_tidy_up_at_80(self):
        c = self.c
        self.talk(10)  # 70%: said once
        self.assertGreaterEqual(c._chat_fullness(), config.COMPACT_AT)
        self.assertFalse(c._compaction_required())
        self.assertTrue(c._compaction_heads_up_due())
        c._compaction_heads_up()
        self.assertEqual(c.said[-1], Chat.COMPACT_HEADS_UP)
        self.assertFalse(c._compaction_heads_up_due())
        self.assertIsNone(getattr(c, "_compaction_thread", None))  # nothing in the background
        c._last_prompt_tokens = (7000, 8192)  # near the brain's limit: before he listens again
        self.assertTrue(c._compaction_required())
        c._last_prompt_tokens = (0, 0)
        self.talk(1)  # 80% full: the same
        self.assertGreaterEqual(c._chat_fullness(), config.COMPACT_MUST_AT)
        self.assertTrue(c._compaction_required())
        c._compact_before_talking()
        self.talk(6)  # past 70% and 80% in one go: the heads-up first, the tidy-up after the next answer
        self.assertFalse(c._compaction_required())
        self.assertTrue(c._compaction_heads_up_due())
        c._compaction_heads_up()
        self.assertTrue(c._compaction_required())
        c._compact_before_talking()
        self.assertFalse(c._compaction_heads_up_due())  # under 70% again
        self.talk(5)
        self.assertTrue(c._compaction_heads_up_due())  # and getting full again: said again
        c.active_profile_name = "engineering"  # a brain that thinks first would take minutes
        self.talk(2)
        self.assertFalse(c._compaction_required())

    def test_while_he_tidies_up_everything_waits_and_he_says_so(self):
        c = self.c
        self.talk(11)
        heard = ["Hey BMO, what about the brackets?", "the TV in the next room"]
        folding = threading.Event()
        c._active_microphone = object()
        c.voice_gate = type("Gate", (), {"has_wake_prefix": staticmethod(lambda text: text.startswith("Hey BMO"))})()
        shown = []

        def listen(source, take_typed=False, show=True):
            shown.append(show)
            folding.wait(5)
            time.sleep(0.01)
            return heard.pop(0) if heard else None
        c.listen = listen
        fold = c._fold

        def slow(messages, cancel, **kw):
            c.submit_brain("coding")  # picked in the menu mid-tidy-up
            folding.set()
            time.sleep(0.3)
            return fold(messages, cancel)
        c._fold = slow
        c._compact_before_talking()
        said = c.said[c.said.index(Chat.COMPACT_NOTICE):]  # after "Project mode, on Garage Shelf."
        self.assertEqual((said[0], said[-1]), (Chat.COMPACT_NOTICE, Chat.COMPACT_DONE))
        self.assertCountEqual(said[1:-1], [Chat.COMPACT_BUSY_BRAIN, Chat.COMPACT_BUSY])  # nothing to the room's TV
        self.assertEqual(list(c._typed), [])  # the brain wasn't switched to
        self.assertEqual(c.interface_settings.project_brains, "auto")
        self.assertFalse(any(shown))  # the face kept showing he's busy
        c.submit_brain("coding")  # afterwards it's picked as usual
        self.assertEqual(len(c._typed), 1)

    def test_nearly_full_he_says_so_and_tidies_up_before_listening(self):
        c = self.c
        self.talk(11)
        locked = []
        fold = c._fold
        c._fold = lambda messages, cancel, **kw: locked.append((c.typing_locked(), c._project_mode_status(
            {"model_switch_active": False, "indicator": "thinking"}, 1.0)["line"])) or fold(messages, cancel)
        c._compact_before_talking()
        self.assertEqual(c.said[-2:], [Chat.COMPACT_NOTICE, Chat.COMPACT_DONE])
        self.assertEqual(locked, [(True, "Tidying up the chat...")])
        self.assertFalse(c.typing_locked())
        self.assertLessEqual(c._chat_fullness(), config.COMPACT_TO + 0.01)
        self.assertFalse(c._compaction_required())
        self.assertIs(c.state, State.DONE)
        self.assertEqual(Chat.COMPACT_NOTICE, "Our chat is getting full, so I need to tidy it up before we keep going. "
                                              "It takes a minute or two.")  # 2026-12-10: notes that keep every conclusion

    def test_a_full_chat_that_wont_tidy_up_lets_him_talk(self):
        c = self.c
        self.talk(11)
        c._fold = lambda messages, cancel, **kw: ""  # the brain failed
        c._compact_before_talking()
        self.assertEqual(c.said[-2:], [Chat.COMPACT_NOTICE, Chat.COMPACT_FAILED])
        self.assertFalse(c.typing_locked())
        self.assertFalse(c._compaction_required())  # not again for a while
        with mock.patch.object(time, "monotonic", return_value=time.monotonic() + config.COMPACT_MUST_RETRY_SECONDS + 1):
            self.assertFalse(c._compaction_required())  # nor later, aloud, with nothing new to fold (2026-12-15)
            self.talk(1)
            self.assertTrue(c._compaction_required())

    def test_a_full_chat_tidy_up_has_a_time_limit(self):
        c = self.c
        self.talk(11)
        stopped = []

        def stuck(messages, cancel, **kw):  # a brain that never answers
            stopped.append(cancel.wait(5))
            return ""
        c._fold = stuck
        started = time.monotonic()
        with mock.patch.object(config, "COMPACT_MUST_MAX_SECONDS", 0.2):
            c._compact_before_talking()
        self.assertEqual(stopped, [True])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(c.said[-1], Chat.COMPACT_FAILED)
        self.assertFalse(c.typing_locked())

    def test_the_listening_loop_tidies_up_first(self):
        loop = chat_source()
        loop = loop[loop.index("self._tracer().finish()  # the last turn is over"):]
        self.assertLess(loop.index("if self._compaction_required():"), loop.index("prompt = self.listen(source"))

    def test_folded_on_its_own_when_the_chat_lost_some(self):
        c = self.c
        self.talk(10)
        del c.chat_history[:2], c.chat_history_ids[:2]  # dropped before they were folded (or BMO started again)
        self.assertEqual(c._compact("garage-shelf", threading.Event()), "folded")
        self.assertIn("You: question 0", c.folds[0])  # the notes and the oldest part, on their own
        self.assertEqual(len(c.fold_requests[0]), 1)

    def test_a_stopped_fold_after_the_chat_changes_nothing(self):
        c = self.c
        self.talk(10)
        before = list(c.chat_history_ids)
        cancel = threading.Event()
        c._fold = lambda messages, cancel_, **kw: cancel.set() or ""
        self.assertEqual(c._compact("garage-shelf", cancel), "")
        self.assertEqual(c.chat_history_ids, before)
        self.assertEqual(compaction.load_notes(c.project_manager.project_dir("garage-shelf")), ("", 0))

    def test_a_brain_that_thinks_first_waits(self):
        c = self.c
        self.talk(10)
        c.active_profile_name = "engineering"
        with mock.patch.object(config, "PROJECT_CHAT_CHAR_BUDGET", 8000):
            self.assertEqual(c._compact("garage-shelf", threading.Event()), "")
        self.assertEqual(c.folds, [])

    def counted_big(self):
        """A project chat the brain counted as more than it reads from scratch in about a minute."""
        self.talk(8)
        self.c._last_prompt_tokens = (self.c._close_compact_tokens() + 500, 16384)
        self.c._last_prompt_chars = compaction.size(self.c.chat_history)

    def test_a_big_chat_is_tidied_up_before_it_closes(self):
        # The owner's idea (2026-12-10): tidied up while the brain still holds it, so it opens quickly next time;
        # locked like any tidy-up.
        c = self.c
        self.counted_big()
        locked = []
        fold = c._fold
        c._fold = lambda messages, cancel, **kw: locked.append(c.typing_locked()) or fold(messages, cancel)
        self.assertTrue(c._library_action("chat mode", "close") is not False)
        self.assertEqual(locked, [True])
        self.assertIn(Chat.COMPACT_ON_CLOSE, c.said)
        self.assertIn(Chat.COMPACT_ON_CLOSE_DONE, c.said)
        self.assertEqual(len(c.chat_history), config.CLOSE_KEEP_MESSAGES)  # all but the last exchange folded
        self.assertFalse(c.library_view.active)

    def test_two_long_exchanges_compact_on_close(self):
        c = self.c
        self.talk(2, size=3500)
        c._compact_before_closing()
        self.assertIn(Chat.COMPACT_ON_CLOSE_DONE, c.said)
        self.assertEqual(len(c.chat_history), config.CLOSE_KEEP_MESSAGES)

    def test_failed_fold_after_code_tidy_is_retried_on_reopen(self):
        c = self.c
        self.talk(2, size=3500)
        c.chat_history[1]["content"] = "```python\n" + "code\n" * 800 + "```"
        c._fold = lambda *args, **kw: ""
        c._compact_before_closing()
        self.assertIn(Chat.COMPACT_ON_CLOSE_FAILED, c.said)
        c._project_changed()
        self.assertTrue(c._open_tidy_due())

    def test_failed_measured_close_is_retried_even_if_estimate_is_small(self):
        c = self.c
        self.counted_big()
        self.assertLess(c._estimated_project_tokens(), c._close_compact_tokens())
        with mock.patch.object(c, "_fold", return_value=""):
            c._compact_before_closing()
        self.assertIn(Chat.COMPACT_ON_CLOSE_FAILED, c.said)
        del c._handoff_cache  # reopen with only the state on disk
        c._project_changed()
        self.assertTrue(c._open_tidy_due())
        c._tidy_up_on_open()
        self.assertIn(Chat.COMPACT_DONE, c.said)
        self.assertNotIn("close_tidy_pending", c._handoff_data())
        c._project_changed()
        self.assertFalse(c._open_tidy_due())

    def test_a_small_chat_closes_at_once(self):
        c = self.c
        self.talk(8)
        c._last_prompt_tokens = (c._close_compact_tokens() - 500, 16384)
        c._last_prompt_chars = compaction.size(c.chat_history)
        c._library_action("chat mode", "close")
        self.assertEqual(c.folds, [])
        self.assertNotIn(Chat.COMPACT_ON_CLOSE, c.said)
        self.assertFalse(c.library_view.active)
        self.assertIsNone(c.project_manager.active_slug)  # leaving project mode closes the project (2026-12-10)

    def test_esc_hands_a_big_close_to_bmo(self):
        # Esc comes on the window's thread, which mustn't wait: BMO takes it as "chat mode" when he's listening.
        c = self.c
        self.counted_big()
        self.assertTrue(c.leave_project_mode())
        self.assertTrue(c.leave_project_mode())  # Esc twice: one "chat mode"
        self.assertTrue(c.library_view.active)  # not closed yet
        self.assertEqual(str(c._take_typed()), "chat mode")
        self.assertIsNone(c._take_typed())
        c._compacting_required = True
        self.assertTrue(c.leave_project_mode())  # tidying up: Esc waits too
        self.assertIsNone(c._take_typed())

    def test_leaving_for_another_project_tidies_up_the_one_left(self):
        c = self.c
        c.project_manager.create_project("Bike Rack")
        c.project_manager.open_project("garage-shelf")
        self.counted_big()
        c._switch_project("switch to bike rack", "bike-rack")
        self.assertIn(Chat.COMPACT_ON_CLOSE, c.said)
        notes, _ = compaction.load_notes(c.project_manager.project_dir("garage-shelf"))
        self.assertTrue(notes)  # folded into the project being left
        self.assertEqual(c.project_manager.active_slug, "bike-rack")

    def test_a_project_left_big_is_tidied_up_when_it_opens(self):
        # The owner's call (2026-12-10): a big project can't be left untidied. Closed some other way (a crash, the
        # power), it's tidied up when it opens, before anything else.
        c = self.c
        with mock.patch.object(config, "CLOSE_COMPACT_TOKENS", 1500):
            self.talk(8)
            c.project_manager.close_project()  # gone without its tidy-up
            c.project_manager.open_project("garage-shelf")
            c._project_changed()
            self.assertTrue(c._open_tidy_due())
            c._tidy_up_on_open()
            self.assertIn(Chat.COMPACT_ON_OPEN, c.said)
            self.assertIn(Chat.COMPACT_DONE, c.said)
            self.assertFalse(c._open_tidy_due())
            self.assertEqual(len(c.chat_history), config.CLOSE_KEEP_MESSAGES)

    def test_a_project_closed_properly_opens_at_once(self):
        c = self.c
        with mock.patch.object(config, "CLOSE_COMPACT_TOKENS", 1500):
            self.talk(8)
            c._last_prompt_tokens = (1000, 16384)  # counted: small enough
            c._last_prompt_chars = compaction.size(c.chat_history)
            c._library_action("chat mode", "close")  # checked as it closed
            self.assertEqual(c.folds, [])
            c.project_manager.open_project("garage-shelf")
            c._open_project_list("project mode")
            c._project_changed()
            self.assertFalse(c._open_tidy_due())

    def test_close_project_tidies_up_first(self):
        c = self.c
        self.counted_big()
        self.assertTrue(c._handle_project_command("close project"))
        self.assertIn(Chat.COMPACT_ON_CLOSE, c.said)
        self.assertIsNone(c.project_manager.active_slug)

    def test_main_tidies_up_for_engineering(self):
        # The owner's call (2026-12-10): Engineering thinks before everything it writes and its notes kept less, so
        # Main tidies up for it, and Engineering comes back after.
        c = self.c
        self.talk(10)
        switches, folded_by = [], []

        def switch(profile, **kw):
            switches.append((profile, kw.get("quiet"), kw.get("chosen")))
            c.active_profile_name = profile
            return True, ""
        c._switch_profile = switch
        fold = c._fold
        c._fold = lambda messages, cancel, **kw: folded_by.append(c.active_profile_name) or fold(messages, cancel)
        c.active_profile_name = "engineering"
        c._manual_profile_pin = True
        self.assertEqual(c._compact_locked(Chat.COMPACT_NOTICE, asked=True), "folded")
        self.assertEqual(folded_by, ["normal"])
        self.assertEqual(switches, [("normal", True, None), ("engineering", True, True)])
        self.assertEqual(c.active_profile_name, "engineering")
        self.assertIn(Chat.TIDY_WITH_MAIN, c.said)
        self.assertIn("Back to the Engineering brain.", c.said)
        self.assertLess(c.said.index(Chat.COMPACT_NOTICE), c.said.index(Chat.TIDY_WITH_MAIN))

    def test_engineering_has_its_set_point_too(self):
        c = self.c
        self.talk(10)
        c.active_profile_name = "engineering"
        c._compact_warned = "garage-shelf"
        c._last_prompt_tokens = (config.compact_tokens_for("engineering") + 100, 32768)
        c._last_prompt_chars = compaction.size(c.chat_history)
        self.assertTrue(c._compaction_required())
        if config.ENGINE_READY and not os.environ.get("BEMO_COMPACT_TOKENS"):
            self.assertEqual(config.compact_tokens_for("engineering"), 9500)  # about 10 tokens a second there

    def test_going_to_sleep_tidies_up_first(self):
        source = chat_source()
        block = source[source.index("if self._is_sleep_command(normalized):"):][:900]
        self.assertLess(block.index("self._compact_before_closing()"), block.index("self._close_voice_session()"))

    def test_compact_the_chat(self):
        c = self.c
        self.assertTrue(c._handle_compact_command("compact the chat"))
        self.assertIn("nothing to tidy up yet", c.said[-1])
        self.talk(5)
        locked = []
        fold = c._fold
        c._fold = lambda messages, cancel, **kw: locked.append(c.typing_locked()) or fold(messages, cancel)
        self.assertTrue(c._handle_compact_command("Hey BMO, tidy up the chat."))
        self.assertIn("Tidying up the chat.", c.said)
        self.assertEqual(locked, [True])  # asked for: the same wait as at 80%
        self.assertFalse(c.typing_locked())
        self.assertTrue(c.said[-1].startswith("Done. The chat's down to "), c.said[-1])
        self.assertEqual(len(c.chat_history), config.COMPACT_KEEP_MESSAGES)
        self.assertTrue(c._handle_compact_command("/compact"))
        c.library_view.close()
        self.assertTrue(c._handle_compact_command("compact the conversation"))
        self.assertEqual(c.said[-1], "Compacting is for project chats. Say project mode, and open a project.")
        for said in ("compact disc", "clean the kitchen", "compact"):
            self.assertFalse(c._handle_compact_command(said), said)

    def test_a_deleted_projects_talk_is_never_folded(self):
        c = self.c
        c.memory_store.add_message(session_id=c.session_id, role="user", content="november secret", project_slug="garage-shelf",
                                   model_profile="normal", model_name="x")
        with c.memory_store._lock, c.memory_store._conn:
            c.memory_store._conn.execute("UPDATE messages SET created_at = '2026-11-03T23:57:19+00:00'")
        self.talk(10)
        c._compact("garage-shelf", threading.Event())
        self.assertNotIn("november secret", str(c.fold_requests[0]))
        c.chat_history_ids[0] = 1  # not held by the chat any more: folded on its own, still without it
        self.talk(6)
        c._notes["through"] = 0
        c._compact("garage-shelf", threading.Event())
        self.assertNotIn("november secret", str(c.fold_requests[-1]))

    def test_the_chat_scrolls_back_to_the_wall(self):
        c = self.c
        self.talk(10)
        c._compact("garage-shelf", threading.Event())
        wall = compaction.load_wall(c.project_manager.project_dir("garage-shelf"))
        self.assertEqual(wall["through"], c._notes["through"])
        self.assertGreater(wall["messages"], 0)
        self.assertEqual(wall["summary"], "A garage shelf (fold 1).")
        page = c._project_page("garage-shelf")
        self.assertTrue(page["wall"]["head"].startswith(f"Chat compacted: {wall['messages']} messages into the notes"))
        self.assertEqual(page["wall"]["summary"], "A garage shelf (fold 1).")
        self.assertNotIn("question 0 ", " ".join(m["text"] for m in page["talk"]))  # before the wall: in the notes
        self.assertTrue(page["notes"].startswith("Goal and where it stands"))

    def test_show_the_notes(self):
        c = self.c
        self.assertTrue(c._handle_show_notes("show the notes"))
        self.assertEqual(c.said[-1], "There are no notes yet. They start when the chat first gets compacted.")
        self.talk(10)
        c._compact("garage-shelf", threading.Event())
        for said in ("show the notes", "show me the running notes", "open the chat summary"):
            c.library_view.update_extra(c.library_view.generation, mode="talk")
            self.assertTrue(c._handle_show_notes(said), said)
            self.assertEqual(c.library_view.extra["mode"], "notes", said)
        self.assertTrue(c._screen_back(c.library_view, "go back"))
        self.assertEqual(c.library_view.extra["mode"], "talk")
        self.assertTrue(c.show_notes())  # a click on the wall
        self.assertTrue(c.leave_project_mode())  # Esc: back to the chat, still in project mode
        self.assertEqual(c.library_view.extra["mode"], "talk")
        self.assertTrue(c.library_view.active)
        c.library_view.close()
        self.assertFalse(c._handle_show_notes("show the notes"))

    def test_the_heads_up_comes_after_his_answer_before_he_listens(self):
        loop = chat_source()
        loop = loop[loop.index("self._tracer().finish()  # the last turn is over"):]
        self.assertLess(loop.index("if self._compaction_required():"), loop.index("if self._compaction_heads_up_due():"))
        self.assertLess(loop.index("if self._compaction_heads_up_due():"), loop.index("prompt = self.listen(source"))
        self.assertNotIn("_schedule_compaction", chat_source())  # no background tidy-up

    def test_the_meter(self):
        c = self.c
        self.talk(5)
        status = c._project_mode_status({"model_switch_active": False, "indicator": "ready"}, 1.0)
        self.assertEqual(status["chat_full"], c._chat_fullness_percent())
        self.assertGreater(status["chat_full"], 30)
        c._compacting_since = 0.5
        self.assertEqual(c._project_mode_status({"model_switch_active": False, "indicator": "ready"}, 2.0)["line"],
                         "Tidying up the chat...")


@full_edition("the full brains' rooms")
class TokenLimit(unittest.TestCase):
    """How full a project chat is follows how much slower the brain writes (2026-12-10): the owner accepts answers up
    to a third slower than in a fresh project chat, and BMO tidies up there."""

    def test_each_brains_limit_is_where_it_writes_a_third_slower(self):
        # Measured 2026-12-10 for each brain on ik_llama.cpp; every limit leaves room for its longest answer.
        rooms = {"normal": 24576 - 12288, "coding": 49152 - 16384, "engineering": 49152 - 16384,
                 "emergency": 24576 - 12288, "deep-vision": 24576 - 12288, "heavy-coding": 92160 - 32768}
        self.assertEqual(set(config.COMPACT_TOKENS_BY_BRAIN), set(config.MODEL_PROFILES))
        for profile, limit in config.COMPACT_TOKENS_BY_BRAIN.items():
            self.assertLessEqual(limit, rooms[profile], profile)
            self.assertGreater(limit, config.COLD_READ_MINUTE_TOKENS, profile)  # a tidied chat has room to work
        # Fast Coding tidies at one quarter of its context. Heavy Coding keeps its fixed 30,720-token point.
        coding = {"coding": 12288, "heavy-coding": 45000} if config.ENGINE_READY else {"coding": 8500}
        coding = {k: v for k, v in coding.items() if k in config.MODEL_PROFILES}
        self.assertEqual(config.COMPACT_TOKENS_BY_BRAIN, {"normal": 12000, "engineering": 9500,
                                                          "emergency": 8500, "deep-vision": 11500, **coding})
        if config.ENGINE_READY and not os.environ.get("BEMO_COMPACT_TOKENS"):
            self.assertEqual(config.COMPACT_TOKENS, 12000)
            self.assertEqual(config.compact_tokens_for("coding"), 12288)
        # On Ollama, one limit from Main's curve there.
        a, b = config.OLLAMA_SPEED_CURVE
        fresh = a + b * config.COMPACT_FRESH_TOKENS
        self.assertAlmostEqual(1 - fresh / (a + b * config.compact_token_limit()), 0.33, places=3)
        self.assertLess(config.compact_token_limit(0.25), config.compact_token_limit())

    def test_a_tidy_up_keeps_a_quarter_and_a_close_the_last_exchange(self):
        # The owner's call (2026-12-10): dense notes on a scale, so less word for word and more room between tidy-ups.
        self.assertEqual(config.COMPACT_TO, 0.20)  # a quarter of the chat at COMPACT_MUST_AT (0.8): 0.2 / 0.8
        self.assertEqual(config.CLOSE_KEEP_MESSAGES, 2)
        self.assertEqual(config.COMPACT_NOTES_CHARS, 5000)  # about 600 dense words at most
        self.assertIn("about 300 words while it's young, growing to at most about 600", compaction.FOLD_AFTER_CHAT)

    def test_one_minute_of_reading_sets_the_close(self):
        self.assertEqual(config.COLD_READ_MINUTE_TOKENS, 4000)  # measured: 3,750 to 4,170 tokens a minute, all brains
        self.assertEqual(config.HANDOFF_MIN_TOKENS, 5000)  # a hand-off and the first answer beat reading it all from here
        if not os.environ.get("BEMO_COMPACT_TOKENS"):
            self.assertEqual(config.CLOSE_COMPACT_TOKENS, config.COLD_READ_MINUTE_TOKENS)

    def test_a_live_test_can_set_a_lower_limit(self):
        env = dict(os.environ, BEMO_COMPACT_TOKENS="3000", BEMO_DATA_DIR=tempfile.mkdtemp())
        out = subprocess.run([sys.executable, "-c", "import config; print(config.COMPACT_TOKENS, "
                              "config.PROJECT_CHAT_CHAR_BUDGET, config.compact_tokens_for('coding'), "
                              "config.CLOSE_COMPACT_TOKENS)"], cwd=ROOT, env=env, capture_output=True, text=True,
                             check=True).stdout.split()
        self.assertEqual(int(out[0]), 3000)
        self.assertEqual(int(out[1]), int((3000 - config.COMPACT_FRESH_TOKENS) * 3.4 / config.COMPACT_MUST_AT))
        self.assertEqual(int(out[2]), 3000)  # every brain the same in a live test
        self.assertEqual(int(out[3]), 3000)  # and a close tidies up from there
        if not os.environ.get("BEMO_COMPACT_TOKENS"):
            self.assertEqual(config.COMPACT_TOKENS, 12000 if config.ENGINE_READY else config.compact_token_limit())

    def test_fullness_counts_the_tokens_the_brain_held(self):
        c = chat()
        c.project_manager.create_project("Garage Shelf")
        c._open_project_list("project mode")
        c._record_message("user", "hi")
        c._record_message("assistant", "Hello!")
        self.assertLess(c._chat_fullness(), 0.1)
        c._last_prompt_tokens = (config.COMPACT_TOKENS, 16384)
        self.assertAlmostEqual(c._chat_fullness(), config.COMPACT_MUST_AT, places=3)
        self.assertTrue(c._compaction_heads_up_due())
        c._compaction_heads_up()
        self.assertTrue(c._compaction_required())
        c._last_prompt_tokens = (int(config.COMPACT_TOKENS * 0.5), 16384)
        self.assertFalse(c._compaction_required())
        c._project_changed()
        self.assertEqual(c._last_prompt_tokens, (0, 0))  # another chat's count never carries over
        c.library_view.close()
        c._last_prompt_tokens = (config.COMPACT_TOKENS * 2, 16384)
        self.assertLess(c._chat_fullness(), 0.5)  # outside project mode the face's chat trims as before

    def test_a_counted_chat_fills_to_the_33_percent_point(self):
        # 2026-12-10: plain talk runs about 4.4 characters a token, so the characters alone said "full" well before the
        # brain held COMPACT_TOKENS. Once the brain has counted, its count decides.
        c = chat()
        c.project_manager.create_project("Garage Shelf")
        c._open_project_list("project mode")
        while compaction.size(c.chat_history) < config.PROJECT_CHAT_CHAR_BUDGET * 0.9:
            c._record_message("user", "How should I fasten the next shelf? " + "plain talk " * 60)
            c._record_message("assistant", "Into the studs, with two screws each. " + "plain talk " * 60)
        self.assertGreaterEqual(c._chat_fullness(), config.COMPACT_MUST_AT)  # not counted yet: the characters
        c._last_prompt_tokens = (int(config.COMPACT_TOKENS * 0.75), 16384)
        c._last_prompt_chars = compaction.size(c.chat_history)
        self.assertAlmostEqual(c._chat_fullness(), 0.75 * config.COMPACT_MUST_AT, places=2)
        self.assertFalse(c._compaction_heads_up_due())
        c._record_message("user", "x" * int(config.COMPACT_TOKENS * 0.25 * config.CHARS_PER_TOKEN_ROOM))
        self.assertGreaterEqual(c._chat_fullness(), config.COMPACT_MUST_AT * 0.99)  # what was added since counts too

    def test_a_counted_chat_never_drops_a_message(self):
        # The owner's call (2026-12-10): the tidy-ups at each brain's limit in tokens are the only safety; no message is
        # ever dropped for its characters.
        c = chat()
        c.project_manager.create_project("Garage Shelf")
        c._open_project_list("project mode")
        for n in range(30):
            c._record_message("user", f"q{n} " + "word " * 600)
            c._record_message("assistant", f"a{n} " + "word " * 600)
        self.assertGreater(compaction.size(c.chat_history), config.PROJECT_CHAT_CHAR_BUDGET * 2)
        self.assertEqual(len(c.chat_history), 60)
        self.assertTrue(c.chat_history[0]["content"].startswith("q0 "))
        # Near the brain's whole context a tidy-up is tried again at once, whatever happened before.
        c._compact_required_after = time.monotonic() + 600
        c._last_prompt_tokens = (int(16384 * config.COMPACT_PROMPT_TOKENS) + 1, 16384)
        self.assertTrue(c._compaction_required())

    def test_each_brain_is_counted_against_its_own_limit(self):
        # Coding writes a third slower sooner than Main (measured 2026-12-10): the loaded brain's limit decides.
        if os.environ.get("BEMO_COMPACT_TOKENS"):
            self.skipTest("a live test's limit is the same for every brain")
        with mock.patch.object(config, "ENGINE_READY", True), \
                mock.patch.dict(config.COMPACT_TOKENS_BY_BRAIN, {"normal": 8000, "coding": 6500}):
            c = chat()
            c._record_message("user", "hi")
            c._record_message("assistant", "Hello!")
            c._last_prompt_tokens = (6500, 16384)
            c._last_prompt_chars = compaction.size(c.chat_history)
            self.assertLess(c._chat_fullness(), config.COMPACT_MUST_AT)  # Main still has room
            c.active_profile_name = "coding"
            self.assertAlmostEqual(c._chat_fullness(), config.COMPACT_MUST_AT, places=3)  # Coding is at its limit
        with mock.patch.object(config, "ENGINE_READY", False):  # on Ollama, the one limit from its curve
            self.assertEqual(config.compact_tokens_for("coding"), config.COMPACT_TOKENS)

    def test_many_short_messages_dont_fill_a_project_chat(self):
        c = chat()
        c.project_manager.create_project("Garage Shelf")
        c._open_project_list("project mode")
        for n in range(40):
            c._record_message("user", f"ok {n}")
            c._record_message("assistant", "Sure.")
        self.assertEqual(len(c.chat_history), 80)
        self.assertLess(c._chat_fullness(), config.COMPACT_AT)


@full_edition('project mode')
class ProjectReplyHistory(unittest.TestCase):
    def setUp(self):
        self.c = chat()
        self.c.project_manager.create_project("Garage Shelf")
        self.c._open_project_list("project mode")
        self.folder = self.c.project_manager.project_dir("garage-shelf")

    def reopen(self):
        self.c.project_manager.close_project()
        self.c._project_changed()
        self.c.project_manager.open_project("garage-shelf")
        self.c._project_changed()

    def test_saved_code_becomes_a_pointer_immediately_and_after_reopen(self):
        c = self.c
        answer = "Here it is.\n" + CODE + "\nAnd an unnamed one:\n```python\n" + "x = 1\n" * 20 + "```"
        c.project_manager.write_workspace_file("cutlist.py", "".join(f"line_{n} = {n}\n" for n in range(20)))
        c._record_message("user", "write the cut list")
        c._record_message("assistant", answer)
        brain = c.chat_history[-1]["content"]
        self.assertIn("[the code for cutlist.py was shown here; it's saved in the project]", brain)
        self.assertIn("x = 1", brain)
        self.assertEqual(c.memory_store.load_project_recent("garage-shelf", 1)[-1]["content"], answer)
        self.reopen()
        self.assertEqual(c.chat_history[-1]["content"], brain)

    def test_long_reply_stays_in_context_and_legacy_summary_is_ignored(self):
        c = self.c
        answer = "Step one: measure the wall. " * 80 + "The final opening is 42 mm."
        c._record_message("user", "What opening do we use?")
        reply_id = c._record_message("assistant", answer)
        self.assertEqual(c.chat_history[-1]["content"], answer)

        legacy = self.folder / "chat-condensed.json"
        previous_summary = {"messages": {str(reply_id): "The final opening is 21 mm."}}
        legacy.write_text(json.dumps(previous_summary), encoding="utf-8")
        self.reopen()
        self.assertEqual(c.chat_history[-1]["content"], answer)
        self.assertEqual(json.loads(legacy.read_text(encoding="utf-8")), previous_summary)
        self.assertFalse(c.folds)


if __name__ == "__main__":
    unittest.main()
