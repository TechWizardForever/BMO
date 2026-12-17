"""Turn-safe, complete-sentence speech assembly (no arbitrary word slicing)."""
from __future__ import annotations
import re

# Do not mistake abbreviations for speech sentence boundaries.
_ABBREVIATIONS = frozenset({
    "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.",
    "vs.", "etc.", "e.g.", "i.e.", "approx.", "fig.", "no.",
    "st.", "mt.", "u.s.", "u.k.",
})
# Markdown emphasis may close after the stop: Main answered "*How does a refrigerator keep food cold?*" and BMO said
# only what came before it, the rest held as unfinished (live 2026-12-10). The voice leaves the asterisks out.
_END = re.compile(r"[.!?]+(?:[\"'”’)*_]*)?(?=\s|$)")
_COMPLETE = re.compile(r"[.!?]+(?:[\"'”’)*_]*)?\s*$")


def complete_sentences(text: str) -> tuple[list[str], str]:
    """Release only entire sentences; retain every unfinished character."""
    remaining = str(text or "")
    output: list[str] = []
    while remaining:
        match = None
        for candidate in _END.finditer(remaining):
            prefix = remaining[:candidate.end()].strip()
            last = prefix.split()[-1].strip("\"“”’)]*") if prefix.split() else ""
            if candidate.group().startswith(".") and last.lower() in _ABBREVIATIONS:
                continue
            # U.S.A. and single initials within a name are not sentences.
            if candidate.group().startswith(".") and candidate.end() < len(remaining) and re.fullmatch(r"(?:[A-Za-z]\.){1,5}", last):
                continue
            match = candidate
            break
        if match is None:
            break
        output.append(remaining[:match.end()].strip())
        remaining = remaining[match.end():].lstrip()
    return output, remaining


# Emoji, with their skin tones, joiners and variation selectors; not °, ©, ™, arrows or maths signs.
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u231A\u231B\u23E9-\u23FA\uFE0E\uFE0F\u200D\u20E3]+")


def strip_emoji(text: str) -> str:
    """The text with no emoji (owner 2026-12-14: "There should never be emojis at all"). A space left doubled by one
    taken out of a sentence is closed up."""
    cleaned = _EMOJI.sub("", str(text or ""))
    return re.sub(r"(?<=\S) {2,}(?=\S)", " ", cleaned) if cleaned != text else cleaned


def _without_trailing_symbols(text: str) -> str:
    """The text without emoji and other symbols at its very end ("Good night. 🌙✨"), which aren't words."""
    import unicodedata
    end = len(text)
    while end and (text[end - 1] in " *\n\t\u200d" or unicodedata.category(text[end - 1]) in ("So", "Sk", "Mn", "Cf", "Cs")):
        end -= 1
    return text[:end]


def ends_in_sentence(text: str) -> bool:
    # Ignore trailing Markdown emphasis markers but not arbitrary stage actions. Emoji after the stop don't make it
    # unfinished: Main ended answers "...notices. 💬✨", was told to finish the sentence, made up a new tail each time
    # and finally said "Sorry, I couldn't finish that last thought" (live 2026-12-14).
    return bool(_COMPLETE.search(_without_trailing_symbols(str(text or ""))))


def completed_prefix(text: str) -> str:
    parts, _ = complete_sentences(text)
    return " ".join(parts)


_LIST_MARKER = re.compile(r"^\s*(?:[-*•>#]+|\d+[.)])(?=\s)\s*")


def speakable_units(text: str, *, final: bool = False) -> tuple[list[str], str]:
    """Like complete_sentences, but a finished line is also a spoken unit.

    Models often answer in lists with no full stops (v1.28.8 Coding read a
    120-word list only after generation ended). Each completed line is spoken
    as soon as its newline arrives, without its bullet or number.

    While streaming (final=False) the last word is held until the next
    character arrives, so "Node." is not spoken before ".js" streams in, and
    a leading "1." list number is never treated as a sentence.
    """
    text = str(text or "")
    hold = ""
    if not final and text and not text[-1].isspace():
        cut = max(text.rfind(" "), text.rfind("\n"), text.rfind("\t"))
        text, hold = text[: cut + 1], text[cut + 1 :]
    units: list[str] = []
    if "\n" in text:
        done, text = text.rsplit("\n", 1)
        for line in done.split("\n"):
            line = _LIST_MARKER.sub("", line).replace("**", "").strip()
            if not line or line.startswith("```"):
                continue
            sentences, rest = complete_sentences(line)
            units.extend(sentences)
            if rest.strip():
                units.append(rest.strip())
    marker = _LIST_MARKER.match(text)
    prefix = text[: marker.end()] if marker else ""
    sentences, tail = complete_sentences(text[len(prefix):])
    if final and tail.strip():
        tail = _LIST_MARKER.sub("", prefix + tail) if not sentences else tail
    elif not sentences:
        tail = prefix + tail
    return units + sentences, tail + hold
