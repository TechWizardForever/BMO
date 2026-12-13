"""Questions about a project's facts, answered from the facts themselves without a brain (2026-12-12):
"list the measurements over 20 volts", "which facts are in millimeters", "what changed this
week", "show the old values of the blade gap". The brains only ever see current facts, never measurements or old
values, so before this such questions got a guess."""
from __future__ import annotations

from datetime import datetime, timedelta
import re

SPOKEN_MOST = 5  # facts read out; the rest are counted

# What a unit is called aloud -> how facts usually write it.
UNITS = {"millimeters": "mm", "millimetres": "mm", "millimeter": "mm", "mm": "mm", "centimeters": "cm", "cm": "cm",
         "meters": "m", "inches": "in", "inch": "in", "volts": "v", "volt": "v", "v": "v", "amps": "a", "amp": "a",
         "watts": "w", "watt": "w", "w": "w", "degrees": "degrees", "celsius": "c", "fahrenheit": "f",
         "rpm": "rpm", "grams": "g", "kilograms": "kg", "kg": "kg", "pounds": "lb", "ohms": "ohm", "hertz": "hz",
         "seconds": "s", "minutes": "min", "percent": "%", "btu": "btu", "cfm": "cfm", "psi": "psi"}
_UNIT_WORDS = "|".join(sorted(UNITS, key=len, reverse=True))
_NUMBER = r"-?\d+(?:\.\d+)?"

# Not "what change …": BMO's cleaned retry turns "what changed in the code?" into "what change in the code", which
# isn't asking for the old values (2026-12-12 hear check).
_ASK = re.compile(
    r"^(?!(?:what|which) change\b)(?:can you |please |hey )*(?:list|show|read|tell me|give me|what are|which are|what were|"
    r"which|what|any)(?: me)? (?:(?:all|every) )?(?:the |my |our |of the )?"
    r"(?P<kind>measurements?|readings?|bench tests?|facts?|specs?|old values?|history|changes?)"
    r"(?P<rest>(?: .+)?)$")
# "What's the measurements from yesterday?" (heard for "list the …", 12-12): only the kinds that are lists of facts, so
# "what is the history of Rome?" stays the brain's.
_ASK_IS = re.compile(r"^(?:what s|whats|what is|what re)(?: all)? (?:the |my |our )"
                     r"(?P<kind>measurements?|readings?|bench tests?|facts?|specs?)(?P<rest>(?: .+)?)$")
_CHANGED = re.compile(r"^what (?:facts )?(?:changed|did we change|was changed|did we decide|got decided)(?P<rest>(?: .+)?)$")
_OVER = re.compile(rf"\b(?:over|above|more than|greater than|at least|higher than) (?P<n>{_NUMBER})(?: (?P<u>{_UNIT_WORDS}))?\b")
_UNDER = re.compile(rf"\b(?:under|below|less than|at most|lower than) (?P<n>{_NUMBER})(?: (?P<u>{_UNIT_WORDS}))?\b")
_BETWEEN = re.compile(rf"\bbetween (?P<a>{_NUMBER}) and (?P<b>{_NUMBER})(?: (?P<u>{_UNIT_WORDS}))?\b")
_IN_UNIT = re.compile(rf"\b(?:are |is )?in (?P<u>{_UNIT_WORDS})\b")
_WHEN = re.compile(r"\b(?P<when>today|yesterday|this week|last week|in the last (?P<days>\d+) days|this month)\b")
_ABOUT = re.compile(r"\b(?:about|for|of|on) (?:the )?(?P<about>[a-z0-9][a-z0-9 \-]*?)$")


def parse(said: str) -> dict | None:
    """What the question asks for, or None when it isn't a question about the facts. `said` is plain lowercase words."""
    said = re.sub(r"[^a-z0-9.%\- ]+", " ", str(said or "").lower())
    said = re.sub(r"\s+", " ", said).strip(" .?")
    changed = _CHANGED.match(said)
    found = (_ASK.match(said) or _ASK_IS.match(said)) if not changed else None
    if not found and not changed:
        return None
    rest = (found or changed).group("rest").strip()
    kind = "changed" if changed else found.group("kind")
    kind = ("changed" if changed else "measurement" if kind.startswith(("measurement", "reading", "bench")) else
            "old" if kind.startswith(("old", "history", "change")) else "fact")
    query = {"kind": kind}
    for pattern, name in ((_BETWEEN, "between"), (_OVER, "over"), (_UNDER, "under")):
        hit = pattern.search(rest)
        if hit:
            query[name] = (float(hit.group("a")), float(hit.group("b"))) if name == "between" else float(hit.group("n"))
            if name != "between" and re.match(r"at (?:least|most)\b", hit.group(0)):
                query[name + "_or_equal"] = True  # "at least 20 volts" takes 20 V (review 2026-12-12)
            if hit.group("u"):
                query["unit"] = UNITS[hit.group("u")]
            rest = (rest[:hit.start()] + rest[hit.end():]).strip()
    unit = _IN_UNIT.search(rest)
    if unit:
        query["unit"] = UNITS[unit.group("u")]
        rest = (rest[:unit.start()] + rest[unit.end():]).strip()
    when = _WHEN.search(rest)
    if when:
        query["when"] = when.group("when") if not when.group("days") else f"days {when.group('days')}"
        rest = (rest[:when.start()] + rest[when.end():]).strip()
    rest = re.sub(r"^(?:(?:that|which|we|have|do we have|did we|are|were|is|there|so far)(?: |$))+", "", rest).strip()
    rest = re.sub(r"^(?:from|since|in|on|of)$", "", rest).strip()  # left from "readings from yesterday"
    if kind == "changed" and rest and not re.fullmatch(r"(?:in |with )?(?:the |our |my )?(?:facts|specs|measurements)", rest):
        return None  # "what changed in the code?", "what changed in the new kernel": the brain's
    about = _ABOUT.search(rest) if rest else None
    if about:
        query["about"] = about.group("about").strip()
    elif rest and kind != "changed" and not re.fullmatch(r"(?:do we have|are there|so far|recorded|saved|logged)", rest):
        if len(rest.split()) > 4:
            return None  # a sentence about something else: the brain's
        query["about"] = rest
    return query


def _since(when: str, now: datetime) -> tuple[datetime, datetime]:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if when == "today":
        return start, now + timedelta(seconds=1)
    if when == "yesterday":
        return start - timedelta(days=1), start
    if when == "this week":
        return start - timedelta(days=start.weekday()), now + timedelta(seconds=1)
    if when == "last week":
        monday = start - timedelta(days=start.weekday())
        return monday - timedelta(days=7), monday
    if when == "this month":
        return start.replace(day=1), now + timedelta(seconds=1)
    return start - timedelta(days=int(when.split()[1])), now + timedelta(seconds=1)


def _number(value) -> float | None:
    found = re.search(_NUMBER, str(value).replace(",", ""))
    return float(found.group()) if found else None


def _unit_of(fact: dict) -> str:
    units = str(fact.get("units") or "").strip().lower().rstrip(".")
    return UNITS.get(units, units)


def _when_of(fact: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(fact.get("updated_at") or fact.get("created_at"))).astimezone().replace(tzinfo=None)
    except ValueError:
        return None


def _about_words(query: dict) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", query.get("about", "")) if w not in ("the", "a", "an", "our", "my")]


def _is_about(fact: dict, words: list[str]) -> bool:
    return all(re.search(rf"\b{re.escape(w)}", str(fact.get("key", "")).lower()) for w in words)


def names_a_fact(facts: list[dict], query: dict) -> bool:
    """False when the question is about something no fact is about ("show me the history of the Roman Empire", "what
    are the specs for a Pi 5"): the brain's to answer, not "No old values match that" (2026-12-12 hear check)."""
    words = _about_words(query)
    return not words or any(_is_about(fact, words) for fact in facts)


def select(facts: list[dict], query: dict, now: datetime) -> list[dict]:
    kind = query["kind"]
    wanted = {"fact": {"current"}, "measurement": {"recorded"}, "old": {"superseded"},
              "changed": {"current", "recorded", "superseded"}}[kind]
    picked = []
    words = _about_words(query)
    window = _since(query["when"], now) if query.get("when") else None
    if kind == "changed" and not window:
        window = _since("this week", now)
    for fact in facts:
        if fact.get("status") not in wanted:
            continue
        if not _is_about(fact, words):
            continue
        if query.get("unit") and _unit_of(fact) != query["unit"]:
            continue
        value = _number(fact.get("value"))
        if "over" in query and (value is None or value < query["over"]
                                or value == query["over"] and not query.get("over_or_equal")):
            continue
        if "under" in query and (value is None or value > query["under"]
                                 or value == query["under"] and not query.get("under_or_equal")):
            continue
        if "between" in query and (value is None or not query["between"][0] <= value <= query["between"][1]):
            continue
        if window:
            when = _when_of(fact)
            if when is None or not window[0] <= when < window[1]:
                continue
        picked.append(fact)
    return sorted(picked, key=lambda f: str(f.get("updated_at") or f.get("created_at") or ""), reverse=True)


def spoken(picked: list[dict], query: dict, now: datetime) -> str:
    noun = {"fact": "fact", "measurement": "measurement", "old": "old value", "changed": "change"}[query["kind"]]
    if not picked:
        return f"No {noun}s match that."
    items = []
    for fact in picked[:SPOKEN_MOST]:
        value = f"{fact.get('value')} {fact.get('units') or ''}".strip()
        item = f"{fact.get('key')}, {value}"
        if query["kind"] in ("measurement", "changed", "old"):
            when = _when_of(fact)
            if when:
                item += f" ({_day(when, now)})"
        if query["kind"] == "changed" and fact.get("status") == "superseded":
            item += ", replaced"
        items.append(item)
    more = len(picked) - SPOKEN_MOST
    head = f"{len(picked)} {noun}{'s' if len(picked) != 1 else ''}"
    return f"{head}: " + "; ".join(items) + (f"; and {more} more." if more > 0 else ".")


def _day(when: datetime, now: datetime) -> str:
    from systems.spoken_dates import ordinal
    if when.date() == now.date():
        return "today"
    if when.date() == (now - timedelta(days=1)).date():
        return "yesterday"
    return f"{when.strftime('%B')} {ordinal(when.day)}"


def answer(facts: list[dict], said: str, now: datetime | None = None) -> str | None:
    query = parse(said)
    if query is None:
        return None
    now = now or datetime.now()
    return spoken(select(facts, query, now), query, now)
