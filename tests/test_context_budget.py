"""Long requests keep their end, the answer keeps its room, and tool rounds stay inside the context (2026-10-31: a 12,065-character request kept only its first 4,729 characters and lost its final constraint;
ten tool rounds could each add 10,000 characters unchecked)."""
import json
import os
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from chat_source import chat_source  # noqa: E402


def chat(history=()):
    from systems.chat import Chat
    c = Chat.__new__(Chat)
    c.active_profile_name = config.MAIN_MODEL_PROFILE
    c.chat_history = list(history)
    c.conversation_summary = ""
    c._effective_context = lambda: 8192
    c._reply_reserve_tokens = lambda: config.ANSWER_RESERVE_TOKENS  # a small test room, not Main's live 24k/12k
    c._older_memory_context = lambda q: ""
    c._selected_image_paths = []
    c.project_manager = types.SimpleNamespace(active_slug=None)
    c.task_ledger = types.SimpleNamespace(prompt_context=lambda **kw: "")
    return c


def size(messages):
    return sum(len(str(m.get("content", ""))) + len(json.dumps(m.get("tool_calls") or [])) for m in messages)


class RequestTests(unittest.TestCase):
    def long_request(self):
        middle = " ".join(f"Step {n}: measure the bracket and note the hole positions." for n in range(500))
        return "Here is my plan for the shelf. " + middle + " FINAL: make every hole 5 millimeters, not 4."

    def test_a_long_request_keeps_its_end_and_says_the_middle_was_left_out(self):
        request = self.long_request()
        self.assertGreater(len(request), 25000)  # more than fits (about 14,800 characters do now, 4,700 before)
        history = [{"role": "user", "content": "earlier question " * 50},
                   {"role": "assistant", "content": "earlier answer " * 50},
                   {"role": "user", "content": request[:config.RECENT_MESSAGE_CHAR_LIMIT]}]  # the RAM copy is cut
        messages = chat(history)._ollama_messages(request)
        current = messages[-1]["content"]
        self.assertEqual(messages[-1]["role"], "user")
        self.assertTrue(current.startswith("Here is my plan"))
        self.assertTrue(current.endswith("FINAL: make every hole 5 millimeters, not 4."))
        self.assertIn("left out to fit", current)
        room = int(8192 * config.PROMPT_CHAR_PER_TOKEN_BUDGET
                   - config.ANSWER_RESERVE_TOKENS * config.PROMPT_CHAR_PER_TOKEN_BUDGET)
        self.assertLessEqual(size(messages), room)  # and the answer keeps its room

    def test_a_request_that_fits_is_whole_even_past_the_ram_copy_limit(self):
        request = "Please check this list. " + "item, " * 900 + "and END HERE."  # ~5,500 characters
        history = [{"role": "user", "content": request[:config.RECENT_MESSAGE_CHAR_LIMIT]}]
        messages = chat(history)._ollama_messages(request)
        self.assertEqual(messages[-1]["content"], request)

    def test_a_short_voice_request_is_untouched_and_history_stays(self):
        history = [{"role": "user", "content": "what's a good name for a cat"},
                   {"role": "assistant", "content": "How about Biscuit?"},
                   {"role": "user", "content": "and a dog"}]
        messages = chat(history)._ollama_messages("and a dog")
        self.assertEqual(messages[-1]["content"], "and a dog")
        self.assertTrue(any(m.get("content") == "How about Biscuit?" for m in messages))


class ToolRoundTests(unittest.TestCase):
    def test_ten_rounds_of_big_results_stay_inside_the_context(self):
        c = chat()
        messages = [{"role": "system", "content": "policy " * 300}, {"role": "user", "content": "fix the project"}]
        for n in range(10):
            messages.append({"role": "assistant", "content": "",
                             "tool_calls": [{"function": {"name": "write_project_file",
                                                          "arguments": {"path": f"f{n}.py", "content": "x = 1\n" * 900}}}]})
            messages.append({"role": "tool", "content": f"result {n} " + "line\n" * 2000, "tool_name": "write_project_file"})
            c._fit_tool_rounds(messages, tools=[])
        room = int(8192 * config.PROMPT_CHAR_PER_TOKEN_BUDGET
                   - config.ANSWER_RESERVE_TOKENS * config.PROMPT_CHAR_PER_TOKEN_BUDGET)
        self.assertLessEqual(size(messages), room)
        self.assertEqual(messages[1], {"role": "user", "content": "fix the project"})   # the request untouched
        self.assertTrue(messages[-1]["content"].startswith("result 9 line"))            # the newest result whole
        self.assertNotIn("shortened to fit", messages[-1]["content"])
        roles = [m["role"] for m in messages[2:]]
        self.assertEqual(roles, ["assistant", "tool"] * 10)                             # calls and results in pairs

    def test_nothing_changes_while_it_fits(self):
        messages = [{"role": "user", "content": "hi"}, {"role": "tool", "content": "small", "tool_name": "x"}]
        self.assertEqual(chat()._fit_tool_rounds(messages, tools=[]), 0)
        self.assertEqual(messages[1]["content"], "small")

    def test_wired_in(self):
        src = chat_source()
        self.assertLess(src.index("self._fit_tool_rounds(messages, tools)"),
                        src.index("assistant_message, content, tool_calls = self._stream_chat_round("))



class LongChatTests(unittest.TestCase):
    """Where tidy-ups keep the chat in bounds (project mode, and chat mode on ik_llama.cpp) it gets all the room they
    allow (2026-12-10): capped at half the prompt, a long chat lost its oldest message from the front on every turn, so
    the brain read the whole chat again each time, and what it lost wasn't in the notes yet."""

    def setUp(self):
        # These are about how the chat is budgeted in the helper's 8,192-token room, which is half of Main's real one:
        # the answer's own reserve (each brain's whole answer since 2026-12-13) is tested in test_coding_room.py.
        from unittest import mock
        from systems.chat import Chat
        patcher = mock.patch.object(Chat, "_reply_reserve_tokens", lambda self: 1024)
        patcher.start()
        self.addCleanup(patcher.stop)

    def talk(self, exchanges):
        return [m for n in range(exchanges) for m in (
            {"role": "user", "content": f"Question {n}: " + "how should I wire the next part? " * 18},
            {"role": "assistant", "content": f"Answer {n}: " + "use the 2/0 cable and the Class T fuse. " * 15})]

    def test_a_long_chat_keeps_its_start_turn_after_turn(self):
        from unittest import mock
        history = self.talk(10)  # about 12,000 characters: more than half the prompt
        with mock.patch.object(config, "ENGINE_READY", True):
            c = chat(history + [{"role": "user", "content": "And next?"}])
            first = [m["content"] for m in c._ollama_messages("And next?") if m["role"] != "system"]
            self.assertTrue(first[0].startswith("Question 0: "), first[0][:40])
            self.assertNotIn("[prompt-truncated", "".join(first))
            c.chat_history = history + self.talk(11)[-2:] + [{"role": "user", "content": "Then?"}]
            second = [m["content"] for m in c._ollama_messages("Then?") if m["role"] != "system"]
            self.assertEqual(second[:len(first) - 1], first[:-1])  # the same start: only what's new is read
        with mock.patch.object(config, "ENGINE_READY", False):  # on Ollama the face's chat keeps its old half
            c = chat(history + [{"role": "user", "content": "And next?"}])
            kept = [m["content"] for m in c._ollama_messages("And next?") if m["role"] != "system"]
            self.assertFalse(kept[0].startswith("Question 0: "))

    def test_the_older_conversations_summary_comes_after_the_chat(self):
        from systems.context_policy import needs_archive_memory
        question = "Do you remember what we talked about last week?"
        self.assertTrue(needs_archive_memory(question))
        c = chat(self.talk(2) + [{"role": "user", "content": question}])
        c.conversation_summary = "Last week: a garage shelf, 3/4 inch plywood."
        messages = c._ollama_messages(question)
        where = next(n for n, m in enumerate(messages) if "Long-term conversation summary" in m["content"])
        last_chat = max(n for n, m in enumerate(messages) if m["content"].startswith("Answer 1: "))
        self.assertGreater(where, last_chat)  # after the conversation: its start stays the same

    def test_a_counted_chat_is_budgeted_at_its_real_characters_a_token(self):
        # 2026-12-10: at the cautious 2.6 characters a token, plain talk (about 4.4) ran out of characters long before
        # the brain's limit in tokens, and lost its oldest message every turn.
        from unittest import mock
        history = self.talk(20)  # about 24,000 characters: more than the cautious budget holds
        with mock.patch.object(config, "ENGINE_READY", True):
            c = chat(history + [{"role": "user", "content": "And next?"}])
            cautious = [m["content"] for m in c._ollama_messages("And next?") if m["role"] != "system"]
            self.assertFalse(cautious[0].startswith("Question 0: "))  # not counted yet: the cautious budget
            c._prompt_ratios = {"coding": 4.4}
            self.assertEqual([m["content"] for m in c._ollama_messages("And next?") if m["role"] != "system"], cautious)
            c._prompt_ratios[c.active_profile_name] = 4.4
            counted = [m["content"] for m in c._ollama_messages("And next?") if m["role"] != "system"]
            self.assertTrue(counted[0].startswith("Question 0: "), counted[0][:40])
            c._prompt_ratios[c.active_profile_name] = 9.0  # never more than 4.5 a token, whatever was measured
            self.assertLessEqual(sum(len(t) for t in [m["content"] for m in c._ollama_messages("And next?")]),
                                 int(8192 * 4.5))


if __name__ == "__main__":
    unittest.main()
