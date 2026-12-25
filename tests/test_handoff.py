"""Hand-offs between brains in a project (2026-12-10, the owner's idea; systems/handoff.py). A brain taking over a big
project chat it hasn't read gets a hand-off from the one leaving, written for it, instead of reading the whole chat from
scratch; a brain that has read it gets its saved reading back and needs none."""
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.chdir(ROOT)

import config
from systems import compaction, handoff
from test_compaction import chat
from chat_source import chat_source, method_source  # noqa: E402
from windows_skips import full_edition, linux_only  # noqa: E402

SOURCE = chat_source()


class Stored(unittest.TestCase):
    @linux_only('file modes')
    def test_a_handoff_is_kept_until_the_notes_change(self):
        folder = Path(__import__("tempfile").mkdtemp())
        data = handoff.record(handoff.load(folder), "coding", text="Battery: 600 Ah.", from_id=40, source="normal",
                              notes_through=12)
        data["read"]["normal"] = 12
        handoff.save(folder, data)
        again = handoff.load(folder)
        self.assertEqual(handoff.current(again, "coding", 12)["text"], "Battery: 600 Ah.")
        self.assertIsNone(handoff.current(again, "coding", 30))  # a tidy-up since: the notes have it all
        self.assertTrue(handoff.has_read(again, "normal", 12))
        self.assertFalse(handoff.has_read(again, "normal", 30))  # the reading the engine kept is of the old chat
        self.assertFalse(handoff.has_read(again, "coding", 12))
        self.assertEqual(oct((folder / handoff.HANDOFF_FILE).stat().st_mode & 0o777), "0o600")

    def test_a_routing_line_is_left_out(self):
        self.assertEqual(handoff.clean("ROUTE: HEAVY_CODING\nBattery: 600 Ah.\n route : x\nTilt 45."),
                         "Battery: 600 Ah.\nTilt 45.")

    def test_the_wording(self):
        self.assertEqual(handoff.HANDOFF_NOTICE.format(brain="Coding"), "Getting the Coding brain up to speed.")
        asked = handoff.HANDOFF_INSTRUCTION.format(brain="Coding", asked=handoff.HANDOFF_ASKED)
        for words in ("The Coding brain is taking over this project now, to answer the owner's last message",
                      "every number", "the assumptions, rules and methods behind them", "exactly what it's being asked to do",
                      "up to about 350 words",
                      "not from your own instructions"):
            self.assertIn(words, asked)


@full_edition("project mode's hand-offs")
class InAProject(unittest.TestCase):
    def setUp(self):
        self.c = chat()
        self.c.project_manager.create_project("Shed Solar")
        self.c._open_project_list("project mode")
        for n in range(8):
            self.c._record_message("user", f"question {n}: how do I size part {n}?")
            self.c._record_message("assistant", f"answer {n}: part {n} is {n * 100} watts.")
        self.c._last_prompt_tokens = (int(config.HANDOFF_MIN_TOKENS) + 500, 16384)
        self.c._last_prompt_chars = compaction.size(self.c.chat_history)
        self.c._fold = lambda messages, cancel, **kw: self.c.fold_requests.append((messages, kw)) or "Battery: 600 Ah."

    def test_only_a_big_chat_the_new_brain_hasnt_read(self):
        c = self.c
        self.assertTrue(c._handoff_due("coding"))
        self.assertFalse(c._handoff_due("normal"))  # the brain that's loaded
        c._last_prompt_tokens = (int(config.HANDOFF_MIN_TOKENS) - 500, 16384)
        self.assertFalse(c._handoff_due("coding"))  # small: reading it is quicker than a hand-off
        c._last_prompt_tokens = (int(config.HANDOFF_MIN_TOKENS) + 500, 16384)
        c.active_profile_name = "coding"
        c._mark_project_read()  # Coding read it (the engine keeps that reading)
        c.active_profile_name = "normal"
        self.assertFalse(c._handoff_due("coding"))
        c.library_view.close()
        self.assertFalse(c._handoff_due("engineering"))  # only in project mode

    def test_the_leaving_brain_writes_it_and_the_new_one_reads_it(self):
        c = self.c
        tools = [{"type": "function", "function": {"name": "get_project_facts"}}]
        c._project_read_tools = {"normal": tools}
        self.assertTrue(c._write_handoff("coding"))
        self.assertIn(f"Getting the {config.MODEL_PROFILES['coding']['menu_name']} brain up to speed.", c.said)
        messages, kw = c.fold_requests[-1]
        self.assertIn(f"The {config.MODEL_PROFILES['coding']['menu_name']} brain is taking over this project now.",
                      messages[-1]["content"])
        self.assertEqual(kw["num_predict"], int(config.HANDOFF_NUM_PREDICT))
        self.assertEqual(kw["tools"], tools)
        stored = handoff.load(c.project_manager.project_dir("shed-solar"))["brains"]["coding"]
        self.assertEqual(stored["text"], "Battery: 600 Ah.")
        self.assertEqual(stored["from"], "normal")
        kept = [m for m, i in zip(c.chat_history, c.chat_history_ids) if i >= stored["from_id"]]
        self.assertEqual(kept[0]["role"], "user")
        self.assertEqual(len(kept), int(config.HANDOFF_KEEP_MESSAGES))
        # Coding's view: the hand-off, then the chat from its point on, the same every turn.
        c.active_profile_name = "coding"
        c._effective_context = lambda: 49152  # Coding's real room (it keeps two thirds of it free for its answer)
        self.assertEqual(c._handoff_view()["text"], "Battery: 600 Ah.")
        for fake in ("_ollama_messages",):
            delattr(c, fake)
        c.conversation_summary, c._manual_profile_pin, c._selected_image_paths = "", None, []
        c.task_ledger = mock.Mock(prompt_context=lambda **kw: "")
        c._record_message("user", "Write the sizing script.")
        sent = c._ollama_messages("Write the sizing script.")
        text = [m["content"] for m in sent]
        self.assertTrue(any(t.startswith("Hand-off from the Main brain") and t.endswith("Battery: 600 Ah.")
                            for t in text))
        chat_part = [m["content"] for m in sent if m["role"] != "system"]
        self.assertFalse(any(t.startswith("question 0") for t in chat_part))  # the start it never read
        self.assertTrue(chat_part[0].startswith("question 6"))
        self.assertEqual(chat_part[-1], "Write the sizing script.")

    def test_cancelled_handoff_never_updates_the_target_view(self):
        c = self.c
        c.cancel_turn_event = threading.Event()

        def cancel_fold(messages, cancel, **kwargs):
            self.assertIs(cancel, c.cancel_turn_event)
            cancel.set()
            return "Incomplete."

        c._fold = cancel_fold
        self.assertFalse(c._write_handoff("coding"))
        c.active_profile_name = "coding"
        self.assertIsNone(c._handoff_view())

    def test_what_the_chat_doesnt_back_is_taken_out_of_a_handoff(self):
        c = self.c  # 2026-12-11: "43°C" for a limit recorded as 43 degrees; a real one added R-19 and R-38 insulation
        c._record_message("user", "The cabinet limit is 43 degrees. The house needs 60,000 BTU, 90% at -10.")
        c._record_message("assistant", "Noted: 43 degrees.")
        stored = lambda: handoff.load(c.project_manager.project_dir("shed-solar"))["brains"]["coding"]["text"]
        c._fold = lambda messages, cancel, **kw: ("Cabinet limit: 43°C.\nWalls R-19, attic R-38.\nDelivers 54,000 BTU."
                                                  "\nPart 7 is 700 watts.\nPart 2 is 200 watts.")
        self.assertTrue(c._write_handoff("coding"))
        self.assertEqual(stored(), "Cabinet limit: 43 degrees.\nDelivers 54,000 BTU.\nPart 7 is 700 watts.\n"
                                   "Part 2 is 200 watts.")  # 60,000 x 0.9 is worked out from the chat, so it stays
        c._fold = lambda messages, cancel, **kw: "Temperatures are in °C.\nPart 7 is 700 watts.\nPart 2 is 200 watts."
        self.assertTrue(c._write_handoff("coding"))
        self.assertEqual(stored(), "Part 7 is 700 watts.\nPart 2 is 200 watts.")  # no scale the chat never named
        c._fold = lambda messages, cancel, **kw: "Alert at 41 degrees.\nCheck it 75 times.\nPart 7 is 700 watts."
        self.assertFalse(c._write_handoff("coding"))  # mostly made up: the whole chat is read instead
        self.assertEqual(stored(), "Part 7 is 700 watts.\nPart 2 is 200 watts.")  # the last good one, untouched

    def test_repair_on_its_own(self):
        source = "The limit is 43 degrees. Size: 60,000 BTU, 0.9 at -10°F."
        self.assertEqual(compaction.repair_numbers("Limit 43 degrees Celsius.\nRated at -10°F.", source),
                         ("Limit 43 degrees.\nRated at -10°F.", 0))
        self.assertEqual(compaction.repair_numbers("Limit 43.\nR-19 walls.\nSize 60,000.", source),
                         ("Limit 43.\nSize 60,000.", 1))
        self.assertIsNone(compaction.repair_numbers("R-19 walls.\nR-38 attic.\nLimit 43.", source))

    def test_warmup_uses_the_handoff_and_keeps_a_pending_question(self):
        c = self.c
        c._write_handoff("coding")
        c.active_profile_name = "coding"
        # Coding's real room: the helper's 8,192 is all of it, and Coding keeps two thirds free for its answer (2026-12-13).
        c._effective_context = lambda: 49152
        del c._ollama_messages, c._warm_runtime_prompt
        c.conversation_summary, c._selected_image_paths = "", []
        c.task_ledger = mock.Mock(prompt_context=lambda **kw: "")
        c._record_message("user", "Write the sizing script.")
        with mock.patch.object(config, "RUNTIME_WARM_ACTIVE_PROMPT_ON_START", True), \
                mock.patch("systems.chat.ollama.chat") as send:
            c._warm_runtime_prompt()
        messages = send.call_args.kwargs["messages"]
        contents = [m["content"] for m in messages if m["role"] != "system"]
        self.assertTrue(contents[0].startswith("question 6"))
        self.assertIn("Write the sizing script.", contents)
        self.assertIn("Startup readiness probe", contents[-1])
        self.assertEqual(c.chat_history[-1]["content"], "Write the sizing script.")

    def test_the_notes_are_never_folded_from_a_handoff(self):
        c = self.c
        c._write_handoff("coding")
        c.active_profile_name = "coding"
        self.assertIsNone(c._fold_after_chat("shed-solar", threading.Event(), int(c.chat_history_ids[-1]), None))

    def test_a_big_project_still_tidies_up_when_closed_from_a_handoff(self):
        # The brain on a hand-off counted only its small view; closing measures the whole chat (2026-12-10).
        c = self.c
        c._write_handoff("coding")
        c.active_profile_name = "coding"
        c._last_prompt_tokens = (1200, 24576)  # Coding's view: small
        with mock.patch.object(config, "CLOSE_COMPACT_TOKENS", 300):
            self.assertTrue(c._close_compaction_due())  # the project's chat is bigger than that

    def test_it_comes_before_the_switch(self):
        block = method_source('_switch_profile', source=SOURCE)
        self.assertLess(block.index("handing_off = not chosen and self._handoff_due(profile_name)"), block.index("old_model = self.active_model"))
        self.assertLess(block.index("self._tidy_for_switch(profile_name)"), block.index("old_model = self.active_model"))
        self.assertLess(block.index("old_model = self.active_model"), block.index("self._supervisor_switch_model("))


if __name__ == "__main__":
    unittest.main()
