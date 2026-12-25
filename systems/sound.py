"""Sound settings by voice (settings plan S1): volume, mute, and which output plays sound.

Deterministic, no model. Linux backend: pactl (PulseAudio, or PipeWire's
PulseAudio interface). Every change is read back before BMO reports it.
Microphone levels are left alone on purpose: turning BMO's own microphone
down would stop him hearing the owner.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

STEP = 10          # "volume up" / "down"
SMALL_STEP = 5     # "a little louder"
BIG_STEP = 20      # "a lot louder"
ASK_ABOVE = 85     # approved: going above this asks first
ASK_JUMP = 30      # approved: a jump bigger than this asks first


@dataclass(frozen=True)
class Output:
    name: str
    description: str
    volume: int
    muted: bool
    default: bool
    port: str = ""   # e.g. analog-output-headphones / analog-output-speaker / hdmi-output-0

    @property
    def spoken(self) -> str:
        """'Scarlett Solo (3rd Gen.) Analog Stereo' -> 'Scarlett Solo'; HDMI -> 'the HDMI output (TV or monitor)'."""
        desc = self.description
        if "hdmi" in desc.lower() or "displayport" in desc.lower():
            return "the HDMI output (TV or monitor)"
        desc = re.sub(r"\((?:R|TM)\)", "", desc, flags=re.I)   # Windows: "Speakers (Realtek(R) Audio)" (2026-12-23)
        desc = re.sub(r"\s*\([^)]*\)", "", desc)
        desc = re.sub(r"\b(?:analog|digital|stereo|mono|surround [\d.]+|output|audio|controller)\b", "", desc, flags=re.I)
        return re.sub(r"\s+", " ", desc).strip() or self.description

    def matches(self, spoken: str) -> float:
        words = set(re.findall(r"[a-z0-9]+", spoken.lower())) - {"the", "my", "a", "for", "sound", "audio", "output"}
        if not words:
            return 0.0
        desc = self.description.lower()
        aliases = set(re.findall(r"[a-z0-9]+", desc))
        port = self.port.lower()
        # Windows gives no port but names each output for what it is ("Headphones (USB Audio)", 2026-12-23)
        kind = port or desc
        if "hdmi" in desc or "displayport" in desc or "hdmi" in port:
            aliases |= {"tv", "television", "hdmi", "monitor", "screen", "crt", "displayport"}
        elif "headphone" in kind or "headset" in kind:  # the port says what it is: no guessing
            aliases |= {"headphones", "headphone", "headset"}
        elif "speaker" in kind or "lineout" in kind:
            aliases |= {"speakers", "speaker"}
        else:  # USB interfaces etc. report a plain "analog-output": either word fits
            aliases |= {"speakers", "speaker", "headphones", "headphone", "headset", "analog"}
        # Close spellings count: Whisper wrote "Scarlet" for Scarlett (live 2026-10-18).
        hits = sum(1 for w in words if w in aliases or any(
            len(w) >= 4 and difflib.SequenceMatcher(None, w, a).ratio() >= 0.8 for a in aliases))
        return hits / len(words)


class PactlSound:
    """Volume, mute and output through pactl."""

    def __init__(self, runner=subprocess.run):
        self._run = runner

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("pactl"))

    def _pactl(self, *args: str) -> str:
        done = self._run(["pactl", *args], capture_output=True, text=True, timeout=5, check=False)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout or "pactl failed").strip()[:200])
        return done.stdout

    def outputs(self) -> list[Output]:
        default = self._pactl("get-default-sink").strip()
        found = []
        for sink in json.loads(self._pactl("-f", "json", "list", "sinks") or "[]"):
            levels = [int(str(ch.get("value_percent", "0")).rstrip("%")) for ch in (sink.get("volume") or {}).values()]
            found.append(Output(sink["name"], sink.get("description") or sink["name"],
                                round(sum(levels) / len(levels)) if levels else 0, bool(sink.get("mute")),
                                sink["name"] == default, str(sink.get("active_port") or "")))
        return found

    def inputs(self) -> list[Output]:
        """Microphones (sources), leaving out the 'Monitor of …' loopbacks of each output."""
        default = self._pactl("get-default-source").strip()
        found = []
        for src in json.loads(self._pactl("-f", "json", "list", "sources") or "[]"):
            desc = src.get("description") or src["name"]
            if src["name"].endswith(".monitor") or desc.lower().startswith("monitor of"):
                continue
            found.append(Output(src["name"], desc, 0, bool(src.get("mute")), src["name"] == default,
                                str(src.get("active_port") or "")))
        return found

    def current(self) -> Output | None:
        return next((o for o in self.outputs() if o.default), None)

    def use_input(self, name: str) -> None:
        """Make this microphone the default; BMO records from the default (first boot, installer plan I2)."""
        self._pactl("set-default-source", name)

    def set_volume(self, percent: int) -> Output | None:
        self._pactl("set-sink-volume", "@DEFAULT_SINK@", f"{max(0, min(150, int(percent)))}%")
        return self.current()

    def set_mute(self, muted: bool) -> Output | None:
        self._pactl("set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0")
        return self.current()

    def use_output(self, output: Output) -> Output | None:
        """Make it the default and move everything that is playing (BMO's voice too)."""
        self._pactl("set-default-sink", output.name)
        for stream in json.loads(self._pactl("-f", "json", "list", "sink-inputs") or "[]"):
            try:
                self._pactl("move-sink-input", str(stream["index"]), output.name)
            except RuntimeError:
                pass  # a stream that ended meanwhile
        return self.current()


_NUM = r"(?P<num>\d{1,3})"
_WORD_LEVELS = {"max": 100, "maximum": 100, "full": 100, "half": 50, "zero": 0, "minimum": 0}
_SOUND = r"(?:the\s+)?(?:(?:music|song)\s+)?(?:volume|sound|audio)"
# The music is as loud as the computer, the same as a movie (2026-11-17): "turn down the music", "crank the tunes".
_MUSIC = r"(?:(?:the|my|this|that|our)\s+)?(?:music|songs?|tunes|radio)"  # "turn the radio up" too (hunt 2026-12-22)
_LOUDNESS = rf"(?:it|this|that|{_SOUND}|{_MUSIC})"
# Not "bring it up" or "put it up" (the screen's), nor "keep it up" (praise).
_UP_VERBS = r"(?:turn|turned|crank|pump|jack|kick|bump|dial)"
_DOWN_VERBS = r"(?:turn|turned|bring|take|knock|dial|keep)"
_MORE = r"(?:make (?:it|" + _MUSIC + r")\s+|a little\s+|a lot\s+|much\s+|way\s+|bit\s+|a bit\s+|a tad\s+|even\s+)*"
_TOO = r"(?:{m}|it|this|that|the sound)(?:s|\s+is)?\s+(?:too|way too|so|really|kind of|kinda|a little|a bit)\s+"
# What Whisper may write for these words, next to the loudness words only (how they sound; not heard live yet).
_SOUND_ALIKES = (
    (re.compile(r"\b(?:muse ?sick|mu sick|mew sick|musik)\b"), "music"),
    (re.compile(r"\b(it|music|songs?|sound|volume|bit|little|lot|tad|way|much|even) (?:lauder|loader|lowder|louter)\b"),
     r"\1 louder"),
    (re.compile(r"\b(it|music|songs?|sound|volume|bit|little|lot|tad|way|much|even) (?:quiet her|quite her|quitter|quiter)\b"),
     r"\1 quieter"),
    (re.compile(r"^(?:lauder|loader|lowder|louter)$"), "louder"),
    (re.compile(r"^(?:quiet her|quite her|quitter|quiter)$"), "quieter"),
)


def parse_sound_command(text: str) -> dict | None:
    """'volume up' -> {'kind': 'change', 'delta': 10}; 'set the volume to 40' -> {'kind': 'set', 'level': 40}."""
    t = re.sub(r"[?!.,]+", " ", str(text or "").lower())
    t = re.sub(r"^(?:(?:can|could|would|will) you |please )+", "", re.sub(r"\s+", " ", t).strip()).strip()
    small = re.search(r"\b(?:a notch|a touch|a smidge)$", t)
    t = re.sub(r"\s+(?:please|for me|a bit|now|a notch|a touch|a smidge)$", "", t)
    t = re.sub(r"'", "", t) if re.search(r"\b(?:music|songs?|tunes|it|this|that|sound)'s\b", t) else t
    for heard, meant in _SOUND_ALIKES:
        t = heard.sub(meant, t)
    from systems.reminders import _words_to_numbers
    t = _words_to_numbers(t)  # "set the volume to fifty" (2026-12-15)
    # More ways (2026-12-15): "all the way down", "max volume", "half volume", a bare "turn down".
    # The sound named, or "turn it" (re-check 2026-12-15: "scroll it all the way down" on a menu muted BMO).
    if re.search(rf"\b{_SOUND}\b.*\ball the way (?:down|off)\b|^turn (?:it|this|that) all the way (?:down|off)$", t):
        return {"kind": "set", "level": 0}
    if re.search(rf"\b{_SOUND}\b.*\ball the way up\b|^turn (?:it|this|that) all the way up$", t):
        return {"kind": "set", "level": 100}
    word_first = re.match(rf"^(?:put it on |set it to |go to )?(?P<word>max|maximum|full|half|minimum) {_SOUND}$", t)
    if word_first:
        return {"kind": "set", "level": _WORD_LEVELS[word_first.group("word")]}
    if t in ("turn down", "turn it down a bit", "down a bit"):
        return {"kind": "change", "delta": -STEP}
    if t in ("turn up", "up a bit"):
        return {"kind": "change", "delta": STEP}
    size = BIG_STEP if re.search(r"\b(?:a lot|much|way)\b", t) else SMALL_STEP if small or re.search(r"\b(?:a little|a bit|slightly|a tad)\b", t) else STEP
    by = re.search(r"\bby\s+" + _NUM + r"\b", t)
    if by:
        size = int(by.group("num"))
    too = _TOO.format(m=_MUSIC)
    up = (rf"^(?:turn\s+(?:it|{_SOUND})\s+up|turn\s+up\s+{_SOUND}|{_SOUND}\s+up|raise\s+{_SOUND}|increase\s+{_SOUND}|"
          rf"{_UP_VERBS}\s+(?:up\s+{_LOUDNESS}|{_LOUDNESS}\s+(?:way\s+|all the way\s+|back\s+)?up)|"
          rf"(?:raise|increase|boost|crank|blast)\s+{_MUSIC}|{_MUSIC}\s+(?:volume\s+)?up|louder\s+music|"
          rf"{_MORE}louder|{_MUSIC}\s+louder|{too}(?:quiet|soft|low)|"
          rf"i (?:cant|can't|can not|cannot) hear (?:{_MUSIC}|it|you|that|anything)(?: very well| well)?|"
          rf"i want to hear {_MUSIC} better|speak up|talk louder|say it louder|"
          # More ways (hunt 2026-12-22): "I can barely hear you", "speak louder"
          rf"i can (?:barely|hardly) hear (?:{_MUSIC}|it|you|that|anything)|speak louder)\b")
    down = (rf"^(?:turn\s+(?:it|{_SOUND})\s+down|turn\s+down\s+{_SOUND}|{_SOUND}\s+down|lower\s+{_SOUND}|"
            rf"decrease\s+{_SOUND}|reduce\s+{_SOUND}|"
            rf"{_DOWN_VERBS}\s+(?:down\s+{_LOUDNESS}|{_LOUDNESS}\s+(?:way\s+|all the way\s+)?down)|"
            rf"(?:lower|reduce|decrease|soften|quiet|quiet down)\s+{_MUSIC}(?:\s+down)?|"
            rf"{_MUSIC}\s+(?:volume\s+)?down|{_MUSIC}\s+(?:quieter|softer|lower)|quieter\s+music|"
            rf"{too}loud|(?:way\s+)?too loud|{_MORE}(?:quieter|softer)|"
            r"(?:talk|speak) (?:quieter|softer|more quietly|more softly)|lower your voice)\b")  # hunt 2026-12-22
    # Said bare (hunt 2026-12-16: "too quiet" and "I can't hear" went to a brain, or were refused over a movie).
    if re.match(r"^(?:(?:way|much|a bit|a little|kind of|kinda|so|really)\s+)?too (?:quiet|soft|low)$|"
                r"^i (?:cant|can't|can not|cannot) hear(?: (?:it|you|that|anything|the tv|the movie|the show))?"
                r"(?: (?:very )?well)?$", t):
        return {"kind": "change", "delta": size}
    if re.match(r"^(?:(?:way|much|a bit|a little|kind of|kinda|so|really)\s+)?too loud$", t):
        return {"kind": "change", "delta": -size}
    if re.match(up, t):
        return {"kind": "change", "delta": size}
    if re.match(down, t):
        return {"kind": "change", "delta": -size}
    # "Turn the volume to half", "volume to the max" too (hunt 2026-12-22)
    level = re.match(rf"^(?:set\s+|change\s+|put\s+|turn\s+)?{_SOUND}\s+(?:to\s+|at\s+)?(?:{_NUM}(?:\s*(?:percent|%))?|"
                     r"(?:the\s+)?(?P<word>max|maximum|full|half|zero|minimum))$", t)
    if level:
        if level.group("num"):
            number = int(level.group("num"))
            # "Volume 7" is 7 out of 10, not 7 percent, which can't be heard (2026-12-15); "7 percent" is 7 percent.
            if 1 <= number <= 10 and not re.search(r"(?:\bpercent|%)\s*$", t):
                number *= 10
            return {"kind": "set", "level": number}
        return {"kind": "set", "level": _WORD_LEVELS[level.group("word")]}
    things = rf"{_SOUND}|the speakers|the computer|everything|the tv|the television|it|that|{_MUSIC}"  # "mute the music" too
    if re.match(rf"^(?:mute|silence)(?:\s+(?:{things}))?$", t):
        return {"kind": "mute"}
    if re.match(rf"^(?:unmute|un-mute)(?:\s+(?:{things}))?$|"
                rf"^turn\s+(?:on\s+{_SOUND}|{_SOUND}\s+(?:back\s+)?on|on\s+the\s+sound\s+again)$|^{_SOUND}\s+(?:back\s+)?on$", t):
        return {"kind": "unmute"}  # "turn the sound back on" (hunt 2026-12-16)
    if re.match(rf"^(?:what(?:'s| is)\s+{_SOUND}(?:\s+(?:at|level|set to))?|how loud is (?:it|the sound|the volume)|"
                rf"(?:is|am i|are you)\s+(?:it\s+|{_SOUND}\s+|the tv\s+|everything\s+)?muted|is\s+{_SOUND}\s+(?:on|off))$", t):
        return {"kind": "query"}
    if re.match(r"^(?:list|what are)(?:\s+the)?\s+(?:sound|audio)\s+(?:outputs|devices)$|^where is (?:the )?sound (?:going|coming out)$", t):
        return {"kind": "list"}
    # "Use the headphones" names a kind of output, so it's the sound without saying "for sound" (the Windows test,
    # 2026-12-24: it went to a brain, and "switch to the headphones" was taken for a brain's name).
    named = re.match(r"^(?:use|switch to|change to)\s+(?P<target>(?:(?:the|my)\s+)?(?:head ?phones?|headsets?|"
                     r"ear ?buds|earphones|speakers?|tv|television|sound ?bar))$", t)
    # "back" is common when undoing a switch ("switch sound back to the Scarlett", live 2026-10-18).
    target = named or (re.match(r"^(?:use|switch(?: back)? to|change(?: back)? to|go back to)\s+(?P<target>.+?)\s+for\s+"
                       r"(?:the\s+)?(?:sound|audio)$", t)
              or re.match(r"^(?:switch|change|move|send|play|put)\s+(?:the\s+)?(?:sound|audio)\s+(?:back\s+)?"
                          r"(?:to|through|on|onto|over|out of)\s+(?P<target>.+)$", t)
              or re.match(r"^(?:switch|change|move|put)\s+(?:it\s+)?back\s+to\s+(?P<target>.+?)(?:\s+for\s+(?:the\s+)?"
                          r"(?:sound|audio))?$", t))
    if target:
        # Without "sound"/"audio" ("switch back to the speakers") it is only a sound
        # request if the target names an output; "switch back to coding" is a model switch.
        explicit = bool(re.search(r"\b(?:sound|audio)\b", t)) or target is named
        return {"kind": "output", "target": target.group("target").strip(), "explicit": explicit}
    return None


def plan_change(current: int, parsed: dict) -> int:
    if parsed["kind"] == "set":
        return max(0, min(100, int(parsed["level"])))
    return max(0, min(100, int(current) + int(parsed["delta"])))


def needs_ok(current: int, target: int) -> bool:
    """approved: big jumps and very loud levels are asked first (a CRT TV can be loud)."""
    return target - current > ASK_JUMP or (target > ASK_ABOVE and target > current)


def host_sound():
    if os.name == "nt":   # Windows' own Core Audio (2026-12-23)
        from systems.adapters.windows_sound import WindowsSound
        return WindowsSound() if WindowsSound.available() else None
    return PactlSound() if PactlSound.available() else None
