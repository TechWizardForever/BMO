"""Every wording in BMO's command list (voice_commands.py, printed as VOICE_COMMANDS.md) reaches his own handling, as
it did when this test was made (2026-12-22), so tidying the code can't quietly hand one to a brain. Each one goes through
his real command handling (tests/command_router.py) in the state its group is for. KNOWN holds the wordings this can't
check: they need a list, the help screen, a question or a ringing alarm up first, are pieces of a longer command, need
a show the test library doesn't have, or are project commands the test tool can't stand in for."""
import contextlib
import io
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import command_router as router  # noqa: E402
import voice_commands  # noqa: E402
from systems.chat import Chat  # noqa: E402

STATE = {"Movies and shows": "movie", "Music": "music", "Radio": "radio"}
FILL = {"name": "Kiln Timer", "app": "calculator", "show": "Twin Peaks", "town": "Denver", "n": "3", "time": "5 PM",
        "something": "buy milk", "pixels": "20", "task": "water the plants", "words": "hello there",
        "movie or show": "Spirited Away", "movie": "Spirited Away", "title": "Spirited Away", "game": "Mario Kart",
        "song or artist": "Queen", "style": "pixel art", "station": "KEXP", "when": "tomorrow at 9 AM", "percent": "50",
        "output": "HDMI", "width": "1920", "height": "1080", "edge": "left", "button": "OK", "setting": "dark mode",
        "profile": "coding", "specialist": "Engineering", "part": "bracket", "number": "3",
        "file-or-folder": "notes.txt", "note": "buy milk", "goal": "a habit tracker", "step": "2"}


def wordings():
    """(state, wording) for each way of saying each command: its syntax's alternatives, then the quoted ones in its
    description, with each <placeholder> filled in."""
    found, seen = [], set()
    for command in voice_commands.VOICE_COMMANDS:
        state = STATE.get(command.category, "idle")
        said = [re.sub(r"^(?:Hey Bemo|Bemo|BMO),?\s*", "", alternative.strip(), flags=re.I)
                for alternative in re.split(r"\s+/\s+|\|", command.syntax)]
        said += re.findall(r"\"([^\"]{3,80})\"", command.description)
        for text in said:
            text = re.sub(r"<([^>]+)>", lambda m: FILL.get(m.group(1).lower(), m.group(1)), text).strip()
            if text and (state, text.lower()) not in seen:
                seen.add((state, text.lower()))
                found.append((state, text))
    return found


def handled_by(state, text):
    with contextlib.redirect_stderr(io.StringIO()):
        return router.route(Chat._as_said(text), state)[0]


KNOWN = {'idle|11/8', 'idle|Are you done?', 'idle|Bemo autostart status', 'idle|Brains on auto', 'idle|Call me',
         'idle|Continue', 'idle|Do step 3', 'idle|End memo', 'idle|Friday and Saturday', 'idle|Go ahead',
         'idle|Go to', 'idle|Hey BMO, good night', 'idle|Hey BMO, yes', 'idle|How is the intake fan trending?',
         'idle|I go by', "idle|I'm up", 'idle|Next', 'idle|November 8th in Salem, Oregon',
         'idle|November 8th through the 10th', 'idle|Remove', 'idle|Save that as a project fact',
         'idle|Show project Kiln Timer', 'idle|Show the history of notes.md', 'idle|The newest download',
         'idle|The notes file', 'idle|Today', 'idle|Where are we on the plan?', 'idle|Where did we leave off?',
         'idle|Which facts are in millimeters?', 'idle|a little', 'idle|a lot', 'idle|a quarter of an hour',
         'idle|a week from Friday', 'idle|add a coding step ...', 'idle|an hour thirty',
         'idle|ask Engineering to water the plants', 'idle|auto brains', 'idle|back', 'idle|carry on',
         'idle|catch me up', 'idle|chart the intake fan', 'idle|chat mode', 'idle|close', 'idle|delete number 2',
         "idle|don't forget to...", 'idle|down', 'idle|everything from my desktop', 'idle|finish the job',
         'idle|fire up', 'idle|get rid of', 'idle|go back', 'idle|half a minute', 'idle|hide', 'idle|home',
         'idle|how has the intake fan changed?', 'idle|in 20 minutes remind me to...', 'idle|in five days',
         'idle|keep going', 'idle|last week', 'idle|let me pick the brains', "idle|let's play", "idle|let's work on",
         'idle|list the measurements over 20 volts', 'idle|log a bench test',
         'idle|log a bench test, name intake fan, value 23.8, units volts',
         'idle|make a 20 millimeter cube with an 8 millimeter hole through the middle', 'idle|make a bracket',
         'idle|make a plan for a habit tracker', 'idle|make it 3 millimeters tall', 'idle|manual brains',
         'idle|never mind', 'idle|new firmware project called Kiln Timer', 'idle|next project', 'idle|no',
         'idle|off', 'idle|off in calculator', 'idle|on Friday', 'idle|on the heat pump',
         'idle|pick the brains for me', 'idle|press 6, then equals', 'idle|previous project',
         "idle|put back yesterday's plan.md", 'idle|quit', 'idle|read the plan', 'idle|remember that buy milk',
         'idle|remember to...', 'idle|run my parts list', 'idle|run the parts list', 'idle|save the memo',
         'idle|scroll down', 'idle|scroll up', 'idle|show hidden files in Thunar',
         'idle|show me a chart of the intake fan', 'idle|show project facts', 'idle|show project references',
         'idle|show the notes', 'idle|smaller', 'idle|speak out loud', 'idle|start', 'idle|stop',
         'idle|stop dictating', 'idle|stop ringing', 'idle|switch to coding model', "idle|that's enough",
         'idle|the 8th of November', 'idle|the project', 'idle|this week', 'idle|this weekend?', 'idle|trash',
         'idle|turn dark mode on', 'idle|turn them on', 'idle|turn your voice off', 'idle|type on his keyboard',
         'idle|use the coding brain', 'idle|voice off', 'idle|voice on', 'idle|water the plants in calculator',
         'idle|what about tomorrow?', 'idle|what changed in plan.md today?', 'idle|what changed this week?',
         'idle|what did we do on this project?', 'idle|what game is this?', "idle|what's next?",
         'idle|work on the next step', 'idle|yes', 'idle|you can call me', 'movie|I want to watch',
         'movie|Pick up where I left off', 'movie|The first episode of Twin Peaks', 'movie|Watch', 'movie|back',
         'movie|continue watching', 'movie|go to 5 PM', 'movie|more', 'movie|play a random one', 'movie|play all',
         'movie|put on', 'movie|scroll down', 'movie|scroll up', 'movie|season 2 of Twin Peaks',
         'movie|what was I watching?', 'music|down'}


# On Windows BMO doesn't press buttons for you (the owner, 2026-12-23), and a test run there may have no app list
# (Wine's has no Start menu): these go to his brain there (2026-12-24)
NOT_ON_WINDOWS = {"idle|close calculator", "idle|press OK in calculator", "idle|what can I press in calculator?"}


class DocumentedCommands(unittest.TestCase):
    def test_there_are_enough_to_mean_something(self):
        self.assertGreater(len(wordings()), 600)

    def test_each_reaches_his_own_handling(self):
        from unittest import mock
        import config
        from loguru import logger
        logger.remove()
        # Commands only BMO Lite has (2026-12-23) are tried as Lite
        lite = {text.lower() for command in voice_commands.VOICE_COMMANDS if command.description.startswith("BMO Lite only")
                for text in [re.sub(r"^(?:Hey Bemo|Bemo|BMO),?\s*", "", a.strip(), flags=re.I)
                             for a in re.split(r"\s+/\s+|\|", command.syntax)] + re.findall(r"\"([^\"]{3,80})\"",
                                                                                         command.description)}
        missed = []
        for state, text in wordings():
            if os.name == "nt" and f"{state}|{text}" in NOT_ON_WINDOWS:
                continue
            with mock.patch.object(config, "LITE", text.lower() in lite):
                handler = handled_by(state, text)
            if (handler == "BRAIN" or handler.startswith("CRASH")) and f"{state}|{text}" not in KNOWN:
                missed.append(f"{state}|{text} -> {handler}")
        self.assertEqual(missed, [], "documented wordings that no longer reach BMO's own handling")


if __name__ == "__main__":
    unittest.main()
