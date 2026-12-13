"""Names said aloud, matched to the ones BMO knows (2026-12-12): Whisper
writes "pickle kings", "green house controller" or "e s p thirty two thermostat" for names typed as
"Pickle King", "Greenhouse Controller" and "ESP32 Thermostat". Only a clear winner counts; two close names, or nothing
close, is no match, so a wrong project is never opened."""
from __future__ import annotations

from difflib import SequenceMatcher
import re

_NUMBERS = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
            "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
            "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19", "twenty": "20",
            "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
            "ninety": "90", "hundred": "100"}
_TENS = {"20", "30", "40", "50", "60", "70", "80", "90"}
_FILLER = {"the", "my", "our", "a", "an", "project", "one", "thing", "called", "named"}
# Words too general to name a project by themselves ("switch to screen").
_GENERIC = {"screen", "controller", "monitor", "system", "setup", "test", "box", "app", "build", "stuff", "new", "old",
            "panel", "unit", "board", "station", "light", "mask", "rack", "arm", "shelf", "pump", "cabinet"}


def plain(text: str) -> str:
    """Lowercase words and digits, number words as digits ("thirty two" -> "32"), single letters run together
    ("e s p" -> "esp"), filler like "the ... one" and "project" left out."""
    words = re.findall(r"[a-z]+|\d+", str(text or "").lower())
    if len(words) > 1 and words[-1] == "one" and words[-2] not in _NUMBERS:
        words = words[:-1]  # "the kiln one"
    out = []
    for word in words:
        word = _NUMBERS.get(word, word)
        if word.isdigit() and out and out[-1] in _TENS and len(word) == 1:
            out[-1] = str(int(out[-1]) + int(word))  # "thirty two"
        elif len(word) == 1 and word.isalpha() and out and re.fullmatch(r"[a-z]+", out[-1]) and len(out[-1]) <= 3 \
                and out[-1] not in _FILLER:
            out[-1] += word  # "e s p" spelled out
        else:
            out.append(word)
    kept = [word for word in out if word not in _FILLER]
    return " ".join(kept or out)


def _sound(text: str) -> str:
    """A rough sound-key: what Whisper confuses (ph/f, ck/k, doubled letters, a plural s, most vowels). Word by word,
    with plain string steps: a pattern here would also match inside longer words (tests/test_whole_words.py)."""
    keys = []
    for word in text.split():
        word = word.replace("ph", "f").replace("ck", "k").replace("q", "k")
        if len(word) > 3 and word.endswith("es"):
            word = word[:-2]
        elif len(word) > 2 and word.endswith("s"):
            word = word[:-1]
        squeezed = ""
        for letter in word:
            if not squeezed or letter != squeezed[-1]:
                squeezed += letter
        keys.append(squeezed[:1] + "".join(c for c in squeezed[1:] if c not in "aeiouy"))
    return "".join(keys)


def _word_alike(a: str, b: str) -> bool:
    return a == b or (len(a) > 3 and len(b) > 3 and (SequenceMatcher(None, a, b).ratio() >= 0.85
                                                      or _sound(a) == _sound(b)))


def score(said: str, name: str) -> float:
    """0..1: how alike the whole of what was said is to the whole name, spelled and by sound, with the spaces left out
    ("green house" = "greenhouse"). What was said has to cover most of the name: "controller" isn't "Kiln
    Controller"."""
    a, b = plain(said), plain(name)
    if not a or not b:
        return 0.0
    joined_a, joined_b = a.replace(" ", ""), b.replace(" ", "")
    if joined_a == joined_b:
        return 1.0
    if len(joined_a) < 0.75 * len(joined_b):
        return 0.0
    spelled = SequenceMatcher(None, joined_a, joined_b).ratio()
    sound = SequenceMatcher(None, _sound(a), _sound(b)).ratio()
    return max(spelled, sound * 0.97)


def _part_of(said: str, name: str) -> bool:
    """Every word said is (nearly) a word of the name: "kiln" or "the greenhouse" for a part of it."""
    words = plain(said).split()
    if len(words) == 1 and (words[0] in _GENERIC or len(words[0]) < 4):
        return False
    named = plain(name).split()
    joined = [named[i] + named[i + 1] for i in range(len(named) - 1)]
    return bool(words) and all(any(_word_alike(word, part) for part in named + joined) for word in words)


def best(said: str, names: dict, *, cutoff: float = 0.8, margin: float = 0.08):
    """The key in `names` ({key: name}) that `said` clearly means, or None. A whole name that's close enough and
    clearly closest; or else part of a name that only one name has ("kiln", not "controller" with two)."""
    ranked = sorted(((score(said, name), key) for key, name in names.items()), reverse=True)
    if ranked and ranked[0][0] >= cutoff and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= margin):
        return ranked[0][1]
    parts = [key for key, name in names.items() if _part_of(said, name)]
    return parts[0] if len(parts) == 1 else None
