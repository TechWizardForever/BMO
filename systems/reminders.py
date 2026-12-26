"""Timers and reminders, kept by the Supervisor so they go off even while BMO sleeps (2026-10-24).

"Set a timer for 10 minutes", "set a pasta timer for 8 minutes", "remind me in 20 minutes to check the oven",
"remind me at 5 pm to water the basil", "remind me to call my mom tomorrow at 9", "how much time is left?",
"what reminders do I have?", "cancel the timer". BMO reads these himself (no brain), the way he reads simple 3D
parts: a sentence is taken only when every part of it is understood, and the time he heard is said back.

Kept in ~/.bemo/reminders.json (the owner's data: in backups, private like the rest of ~/.bemo). The logs get the
kind and the time, never the words of a reminder.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

TIMER, REMINDER, ALARM = "timer", "reminder", "alarm"
MISSED_REMINDER_HOURS = 12  # a reminder that came due while the PC was off is still said this long after
# An alarm rings this many times, a minute apart, until "stop the alarm" or "snooze" (hunt 2026-12-16: it was said once,
# softly, as "Reminder: your alarm."). Missed by more than half an hour (the PC was off), it isn't rung late.
ALARM_RINGS, ALARM_GAP_SECONDS, MISSED_ALARM_MINUTES, SNOOZE_MINUTES = 5, 60, 30, 9
# A done timer, and an alarm each time it goes off, rings this long, counted from when it went off, unless it's stopped
# first (the owner, 2026-12-22: a timer said its line once and was gone, so a "stop" a few seconds later had nothing to
# stop; then "the alarms should be like timers too, 15 seconds").
RING_SECONDS = 15

_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_UNITS = {"second": 1, "seconds": 1, "sec": 1, "secs": 1, "minute": 60, "minutes": 60, "min": 60, "mins": 60,
          "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600}
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_NUM = r"(?:\d+(?:\.\d+)?|a|an)"
# "1 hour and 20 minutes", "an hour and a half", "half an hour", "90 seconds", "1.5 hours"
_DURATION = (rf"(?:half an? hour|{_NUM} (?:and a half )?{_UNIT}(?: and a half)?"
             rf"(?:(?: and|,)? {_NUM} {_UNIT})*)")
_CLOCK = (r"(?:noon|midday|midnight|\d{1,2}(?: \d{2})?(?: ?(?:am|pm|a m|p m|in the morning|in the afternoon|"
          r"in the evening|at night|tonight))?)")


def _words_to_numbers(text: str) -> str:
    out, value, skip = [], None, False
    words = text.split()
    for i, word in enumerate(words):
        if skip:
            skip = False
            continue
        if word in _TENS and value is not None and value < 20:
            out.append(str(value))  # "five thirty" is 5:30, not 35 (2026-12-15)
            value = None
        if value is not None and 1 <= value <= 12 and _ONES.get(word, 0) >= 10:
            out.append(str(value))  # "seven fifteen" is 7:15 and "ten ten" 10:10, not 22 and 20 (hunt 2026-12-16)
            value = None
        if word in ("oh", "o") and value is not None and 1 <= value <= 12 and i + 1 < len(words) and \
                0 < _ONES.get(words[i + 1], 0) < 10:
            out += [str(value), f"0{_ONES[words[i + 1]]}"]  # "seven oh five" is 7:05
            value, skip = None, True
            continue
        if word == "hundred" and (value is not None or (out and out[-1] in ("a", "one"))):
            if value is None:
                out.pop()
            value = (value or 1) * 100  # "one hundred", "a hundred" (hunt 2026-12-16)
            continue
        if word in _ONES or word in _TENS:
            value = (value or 0) + (_ONES.get(word) if word in _ONES else _TENS[word])
            continue
        if value is not None:
            out.append(str(value))
            value = None
        out.append(word)
    if value is not None:
        out.append(str(value))
    return " ".join(out)


def plain(text: str) -> str:
    """Lower case, '5:30' -> '5 30', 'p.m.' -> 'p m', number words -> digits, no punctuation."""
    text = str(text or "").lower()
    text = re.sub(r"(\d):(\d\d)", r"\1 \2", text)
    # "7.30" and "730" as Whisper writes 7:30 (voice test 2026-12-16), but never a duration ("1.25 hours", "for 100
    # minutes"), and only where a time goes: after at, for, by or until, before am or pm, or said on its own (an answer
    # to "for what time?"). "Buy 2.50 milk" and "set the oven to 350" stay as said (hunt 2026-12-16).
    measure = rf"(?! ?(?:{_UNIT}|degrees?|dollars?|bucks|cents?|percent|pounds?|miles?|feet|inch(?:es)?)\b)"
    text = re.sub(rf"\b(at|for|by|until|till) (\d{{1,2}})\.(\d\d)\b{measure}", r"\1 \2 \3", text)
    text = re.sub(r"\b(\d{1,2})\.(\d\d)(?= ?(?:a\.? ?m|p\.? ?m)\b)", r"\1 \2", text)
    text = re.sub(r"^(\d{1,2})\.(\d\d)(?=\W*$)", r"\1 \2", text)
    text = re.sub(rf"\b(at|for|by|until|till) ([1-9]|1[0-2])([0-5]\d)\b{measure}", r"\1 \2 \3", text)
    text = re.sub(r"^([1-9]|1[0-2])([0-5]\d)(?=\W*$|\s?(?:a\.? ?m|p\.? ?m)\b)", r"\1 \2", text)
    text = re.sub(r"\b([1-9]|1[0-2])([0-5]\d)(?= ?(?:a\.? ?m|p\.? ?m)\b)", r"\1 \2", text)
    text = re.sub(r"\b([ap])\.\s?m\.?", r"\1 m", text)
    text = re.sub(r"(\d)(am|pm)\b", r"\1 \2", text)
    text = re.sub(r"[^a-z0-9.' ]+", " ", text).replace("'", "")
    text = re.sub(r"\.(?!\d)", " ", text)
    text = _words_to_numbers(re.sub(r"\s+", " ", text).strip())
    # "5 o'clock", "quarter past 3", "half past 4", "a quarter to 6" (2026-12-15: each was "I didn't catch the time").
    text = re.sub(r"\b(\d{1,2}) ?o ?clock\b", r"\1", text)
    text = re.sub(r"\b(?:a )?quarter (?:past|after) (\d{1,2})\b", r"\1 15", text)
    text = re.sub(r"\bhalf past (\d{1,2})\b", r"\1 30", text)
    return re.sub(r"\b(?:a )?quarter (?:to|of|till|til) (\d{1,2})\b",
                  lambda m: f"{(int(m.group(1)) - 1) or 12} 45", text)


def duration_seconds(text: str) -> int | None:
    """'1 hour and 20 minutes' -> 4800; None unless the whole text is a duration."""
    text = text.strip()
    if text in ("half an hour", "half a hour"):
        return 1800
    if not re.fullmatch(_DURATION, text):
        return None
    total = 0.0
    for number, half_before, unit, half_after in re.findall(
            rf"({_NUM}) (and a half )?({_UNIT})( and a half)?", text):
        amount = 1.0 if number in ("a", "an") else float(number)
        if half_before or half_after:
            amount += 0.5
        total += amount * _UNITS[unit]
    return int(round(total)) if total > 0 else None


def spoken_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{n} {word}{'s' if n != 1 else ''}" for n, word in ((hours, "hour"), (minutes, "minute"),
                                                                    (secs, "second")) if n]
    if not parts:
        return "less than a second"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def timer_name(item: dict) -> str:
    """'pasta timer', '10 minute timer', 'timer for 1 hour and 20 minutes'."""
    if item.get("name"):
        return f"{item['name']} timer"
    words = spoken_duration(item.get("seconds") or 0)
    if " and " not in words and "," not in words:
        return words.rstrip("s") + " timer" if not words.startswith("1 ") else words + " timer"
    return f"timer for {words}"


def spoken_clock(when: datetime, now: datetime) -> str:
    hour = when.hour % 12 or 12
    clock = f"{hour}:{when.minute:02d}" if when.minute else f"{hour}"
    clock += " AM" if when.hour < 12 else " PM"
    if when.hour == 12 and when.minute == 0:
        clock = "noon"
    elif when.hour == 0 and when.minute == 0:
        clock = "midnight"
    if when.date() == now.date():
        return clock if clock in ("noon", "midnight") else f"{clock}"
    if when.date() == (now + timedelta(days=1)).date():
        return f"{clock} tomorrow"
    if (when.date() - now.date()).days >= 7:  # "on Friday" a week out is ambiguous (2026-12-12)
        from systems.spoken_dates import ordinal
        return f"{clock} on {when.strftime('%A, %B')} {ordinal(when.day)}"
    return f"{clock} on {when.strftime('%A')}"


def clock_time(text: str, now: datetime, *, tomorrow: bool = False) -> datetime | None:
    """'5 pm', '5 30', 'noon', '9 in the morning' -> the next such time after now (or tomorrow's)."""
    text = text.strip()
    if text in ("noon", "midday"):
        hour, minute, half = 12, 0, "fixed"
    elif text == "midnight":
        hour, minute, half = 0, 0, "fixed"
    else:
        found = re.fullmatch(r"(\d{1,2})(?: (\d{2}))?(?: ?(am|pm|a m|p m|in the morning|in the afternoon|"
                             r"in the evening|at night|tonight))?", text)
        if not found:
            return None
        hour, minute = int(found.group(1)), int(found.group(2) or 0)
        if hour > 23 or minute > 59:
            return None
        tag = found.group(3) or ""
        half = ("am" if tag in ("am", "a m", "in the morning") else
                "pm" if tag in ("pm", "p m", "in the afternoon", "in the evening", "at night", "tonight") else "")
        if hour > 12:
            half = "fixed"
        elif half and hour == 0:
            return None
    day = (now + timedelta(days=1)).date() if tomorrow else now.date()
    if half == "fixed":
        options = [hour]
    elif half == "am":
        options = [hour % 12]
    elif half == "pm":
        options = [hour % 12 + 12]
    elif tomorrow:
        # "tomorrow at 9" means the morning; "tomorrow at 3" the afternoon.
        options = [hour % 12 + 12 if 1 <= hour <= 6 else hour % 12]
    elif hour == 12:
        options = [12]  # "at 12:30" is lunchtime (2026-12-15: it was 12:30 at night)
    elif 1 <= hour <= 6 and now.hour < 18:
        options = [hour + 12]  # "at 2" in the day means the afternoon, not 2 in the night
    elif 1 <= hour <= 6:
        options = [hour]  # said in the evening, "at 6" is the morning (it was 6 the next evening)
    else:
        options = sorted({hour % 12, hour % 12 + 12})
    for days in range(0, 2):
        for h in options:
            candidate = datetime.combine(day + timedelta(days=days), datetime.min.time()).replace(hour=h, minute=minute)
            if candidate > now:
                return candidate
    return None


# A day and a time, in either order and anywhere in a reminder (2026-12-12):
# "on Friday at 3", "next Tuesday morning", "December 15th at noon", "a week from Friday", "in
# 2 days". Before, "remind me to order filament on Friday at 3" was set for today at 3 pm.
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_PARTS = {"morning": 9, "afternoon": 15, "evening": 19, "night": 20}  # a part of the day with no time said
_MONTHS = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_ORDINAL = r"(?:\d{1,2}(?:st|nd|rd|th)?|[a-z]+(?:st|nd|rd|th|first|second|third))"
# "On Christmas", "on New Year's Eve" (re-check 2026-12-15), as systems/spoken_dates reads them.
from systems.spoken_dates import HOLIDAY as _HOLIDAY  # noqa: E402
_DAY_PATTERNS = (
    rf" (?P<from>(?:a|one|1|2|two|3|three) weeks? from (?:today|tomorrow|{'|'.join(_WEEKDAYS)}))(?= )",
    rf" (?:on )?(?:(?P<rel>next|this|coming) )?(?P<weekday>{'|'.join(_WEEKDAYS)})(?: (?P<part>morning|afternoon|evening|night))?(?= )",
    r" (?P<word>today|tonight|tomorrow)(?: (?P<part>morning|afternoon|evening|night))?(?= )",
    r" this (?P<part>morning|afternoon|evening)(?= )",
    r" (?<!\d )in the (?P<inpart>morning|afternoon|evening)(?= )",
    rf" (?:on )?(?:the )?(?P<date>{_MONTHS} (?:the )?{_ORDINAL}|{_ORDINAL} of {_MONTHS}|\d{{1,2}}(?:st|nd|rd|th)|{_HOLIDAY})(?= )",
    r" in (?P<days>\d+|a|an) (?P<unit>days?|weeks?)(?= )",
)


def _hour_on(clock: str, day, now: datetime, part: str = "") -> datetime | None:
    """`clock` ("3", "10 am", "noon") on `day`; an hour without am or pm is the afternoon from 1 to 6, as said."""
    found = re.fullmatch(r"(\d{1,2})(?: (\d{2}))?(?: ?(am|pm|a m|p m|in the morning|in the afternoon|in the evening|"
                         r"at night|tonight))?", clock)
    if clock in ("noon", "midday"):
        hour, minute = 12, 0
    elif clock == "midnight":
        hour, minute = 0, 0
    elif found:
        hour, minute, tag = int(found.group(1)), int(found.group(2) or 0), found.group(3) or ""
        if hour > 23 or minute > 59:
            return None
        pm = tag in ("pm", "p m", "in the afternoon", "in the evening", "at night", "tonight") or part in (
            "afternoon", "evening", "night")
        am = tag in ("am", "a m", "in the morning") or part == "morning"
        if hour <= 12 and pm:
            hour = hour % 12 + 12
        elif hour <= 12 and am:
            hour = hour % 12
        elif 1 <= hour <= 6:
            hour += 12
    else:
        return None
    return datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)


def _day_and_time(rest: str, now: datetime, past_too: bool = False):
    """(due, spans) for a reminder's day and time, or (None, []); with `past_too`, a time already gone today too."""
    from systems import spoken_dates
    today = now.date()
    day, part, spans, groups = None, "", [], {}
    for pattern in _DAY_PATTERNS:
        found = re.search(pattern, rest)
        if not found:
            continue
        groups = found.groupdict()
        if groups.get("weekday"):
            ahead = (_WEEKDAYS.index(groups["weekday"]) - today.weekday()) % 7
            day = today + timedelta(days=ahead)
            if ahead == 0 and groups.get("rel") == "next":
                day += timedelta(days=7)
        elif groups.get("word"):
            day = today + timedelta(days=1 if groups["word"] == "tomorrow" else 0)
            part = "night" if groups["word"] == "tonight" else ""
        elif groups.get("date") or groups.get("from"):
            said = spoken_dates.read(found.group(0).strip(), today)
            if not said or not said.dates:
                continue
            day = said.dates[0]
        elif groups.get("days"):
            count = 1 if groups["days"] in ("a", "an") else int(groups["days"])
            day = today + timedelta(days=count * (7 if groups["unit"].startswith("week") else 1))
        else:
            day = today
        part = groups.get("part") or groups.get("inpart") or part
        spans.append(found.span())
        break
    clock = re.search(rf" at (?P<clock>{_CLOCK})(?= )", rest)
    if day == today and groups.get("weekday") and not clock and not part:
        day += timedelta(days=7)   # "by Friday" said on a Friday: next Friday (2026-12-25: no day was set at all)
    if clock:
        spans.append(clock.span())
        if day is None:
            when = clock_time(clock.group("clock"), now)
            return (when, spans) if when else (None, [])
        when = _hour_on(clock.group("clock"), day, now, part)
    elif day is not None and (part or day != today):
        when = datetime.combine(day, datetime.min.time()).replace(hour=_PARTS.get(part, 9))
        if groups.get("days"):  # "in 2 days": this time of day, then
            when = datetime.combine(day, now.time().replace(second=0, microsecond=0))
    else:
        return None, []  # "today" with no time, or nothing at all: not something he can set
    if when is not None and when <= now and groups.get("inpart"):
        when += timedelta(days=1)  # "in the morning", said after it: tomorrow's
    if when is None or (when <= now and not past_too):
        return None, []
    merged = []  # "at 8 tonight": the time and the day overlap; cut once (review 2026-12-12: both cuts broke the task)
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return when, merged


def second_person(task: str) -> str:
    """'call my mom' -> 'call your mom' (what BMO says back)."""
    swaps = {"my": "your", "me": "you", "myself": "yourself", "mine": "yours", "im": "youre", "i": "you",
             "our": "your", "us": "you"}
    words = task.split()
    out = [swaps.get(w, w) for w in words]
    return " ".join(out).replace("youre", "you're")


# --- understanding a request ------------------------------------------------------------------------------------

_POLITE = r"^(?:(?:please|can you|could you|would you|hey|ok|okay|now|and) )*"
# "Every day at 8", "every morning": one-time reminders only, so said, not set once with "every day" in it (hunt 2026-12-16)
_REPEATING = re.compile(r"\b(?:every (?:single )?(?:day|morning|night|evening|afternoon|week|weekday|weekend|month|year|hour|"
                        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)|daily|weekly|monthly|each (?:day|morning|"
                        r"night|week))\b")


def parse(request: str, now: datetime | None = None) -> dict | None:
    """What the owner asked, or None when it isn't a timer or reminder request BMO fully understands."""
    now = now or datetime.now()
    text = re.sub(_POLITE, "", plain(request))
    text = re.sub(r" please$", "", text)
    # Durations said the short way (hunt 2026-12-22: "set a timer for an hour thirty", "half a minute" and "a quarter of
    # an hour" were "I didn't catch the time")
    text = re.sub(r"\b(?:three|3) quarters of an hour\b", "45 minutes", text)
    text = re.sub(r"\b(?:a )?quarter (?:of an )?hour\b", "15 minutes", text)
    text = re.sub(r"\bhalf a minute\b", "30 seconds", text)
    text = re.sub(rf"\b({_NUM}) (hours?|hrs?) (\d{{1,2}})\b(?! (?:minutes?|mins?|seconds?|secs?|am|pm|a m|p m)\b)",
                  r"\1 \2 \3 minutes", text)
    text = re.sub(r"\ba couple(?: of)? (?=(?:seconds?|minutes?|hours?|days?|weeks?)\b)", "2 ", text)
    # "I need to remember to water the plants tomorrow", "help me remember to ..." (hunt 2026-12-22)
    text = re.sub(r"^(?:i need to|i have to|i ve got to|ive got to|i gotta|make sure i|help me) remember to\b", "remind me to", text)
    # "Remind the next Tuesday morning to call the supplier", "reminding the next…" (BMO's own voice through base.en,
    # 2026-12-12): only when a time or "to" follows, so "remind the team about it" isn't taken.
    text = re.sub(r"^(?:reminding(?: the| me)?|remind the|remind a|remained|remain me) (?=(?:to|next|on|at|in|tomorrow|"
                  r"tonight|this|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b)", "remind me ", text)

    # Said the other way round (hunt 2026-12-16: each went to Main): "in 20 minutes remind me to check the oven",
    # "remember to buy milk", "don't forget to call Sam", "set a reminder for 5 pm".
    # "2 minutes from now" is in 2 minutes (live 2026-12-17: "set an alarm for two minutes from now" was set for 2 o'clock)
    text = re.sub(rf"\b(?:in )?({_DURATION}) from now\b", r"in \1", text)
    lead = re.fullmatch(r"(?P<when>(?:in|at|on|tomorrow|tonight|this|next)\b.*?) remind me (?P<rest>(?:to|that|about) .+)", text)
    if lead:
        text = f"remind me {lead.group('rest')} {lead.group('when')}"
    text = re.sub(r"^(?:remember to|(?:dont|do not) (?:let me )?forget to)\b", "remind me to", text)
    if re.fullmatch(r"(?:(?:set|make|create|add|new)(?: me)? (?:a |an |another |the )?reminder|remind me)", text):
        return {"action": "need_both"}
    reminder = re.match(r"^(?:set|make|create|add)(?: me)? (?:a |an |another )?reminder (?:(?P<at>for|at) )?(?P<rest>.+)$", text)
    if reminder:
        rest = reminder.group("rest")
        text = ("remind me at " if re.match(r"(?:\d|noon\b|midnight\b)", rest) else "remind me ") + rest
    if _REPEATING.search(text) and re.match(r"(?:remind me|set (?:an |my |the |a )?alarm|alarm|wake me)\b", text):
        return {"action": "repeating"}

    # Alarms (2026-12-15; their own kind since the hunt of 2026-12-16): in the morning unless said, as the command list
    # promises ("tomorrow at 6" and "at 7", the answer to "for what time?", were 6 and 7 in the evening).
    if re.fullmatch(r"(?:set|make|start)(?: me)? (?:an |my |the |a )?alarm|wake me up|alarm", text):
        return {"action": "need_time", "what": "wake up" if text == "wake me up" else "alarm"}  # "set an alarm" with no time (re-check 2026-12-15: it went to Main)
    alarm = re.fullmatch(r"(?:(?:set|make)(?: me)? (?:an |my |the |a )?alarm (?:for|at)|alarm (?:for|at)|"
                         r"wake me(?: up)?(?: at)?) (?P<when>.+)|"
                         # "Set an alarm in two minutes", "alarm in 10 minutes", "set an alarm tomorrow at 6" (after the
                         # hunt, 2026-12-22: they went to Main, which can't set one)
                         r"(?:(?:set|make)(?: me)? (?:an |my |the |a )?alarm|alarm) "
                         r"(?P<when2>(?:in|tomorrow|tonight|this|next|on)\b.*)", text)
    alarm_task = ""
    if alarm:
        when = re.sub(r"^(?:for|at) ", "", alarm.group("when") or alarm.group("when2"))
        when = re.sub(rf"^({_DURATION})$", r"in \1", when)  # "set an alarm for 20 minutes": from now, not 8 o'clock
        alarm_task = "wake up" if alarm.group(0).startswith("wake") else "alarm"
        if not re.search(r"\d|\bnoon\b|\bmidnight\b", when):
            return {"action": "need_time", "what": alarm_task}  # "wake me up tomorrow": at what time?
        if not re.search(r"\b(?:am|pm|a m|p m|morning|afternoon|evening|night|tonight)\b", when):
            when = re.sub(r"(^|\bat )(\d{1,2})((?: \d{2})?)\b(?! ?(?:%s|days?|weeks?)\b)" % _UNIT,
                          lambda m: f"{m[1]}{m[2]}{m[3]} am" if 4 <= int(m[2]) <= 11 else m[0], when, count=1)
        text = f"remind me at {when} about your alarm" if re.match(r"\d|(?:noon|midnight)\b", when) else \
            f"remind me {when} about your alarm"
    # "Set a timer for 10 minutes called pasta" (2026-12-15).
    called = re.fullmatch(r"(?P<head>.*\btimer\b.*?) (?:called|named) (?P<name>[a-z]+)", text)
    if called:
        text = re.sub(r"\btimer\b", f"{called.group('name')} timer", called.group("head"), count=1)

    # Timers ("set the timer for 5 minutes" and "start the timer" were "I didn't catch the time", and "set my timer"
    # made a timer called "my": hunt 2026-12-16)
    for pattern in (r"^(?:set|start|make|put)(?: me)? (?:a |an |the |my |another )?(?:(?P<name>[a-z]+) )?timer "
                    r"(?:on )?(?:for |of )?(?P<dur>.+)$",
                    rf"^(?:set|start|make|put)(?: me)? (?:a |an |the |my |another )?(?P<dur>{_DURATION}) "
                    rf"(?:(?P<name>[a-z]+) )?timer(?: on)?$",
                    rf"^(?P<dur>{_DURATION}) (?:(?P<name>[a-z]+) )?timer$",
                    r"^timer (?:for )?(?P<dur>.+)$"):
        found = re.match(pattern, text)
        if found:
            # "a 10 minute timer": the unit is singular before "timer"
            seconds = duration_seconds(found.group("dur"))
            name = (found.groupdict().get("name") or "").strip()
            if seconds and 0 < seconds <= 24 * 3600 and name not in ("a", "an", "the", "new", "my", "another"):
                return {"action": "add", "kind": TIMER, "seconds": seconds, "name": name}
            return None

    # Reminders
    found = re.match(r"^remind me (?P<rest>.+)$", text)
    if found:
        rest = f" {found.group('rest')} "
        due, spans, relative = None, [], 0
        for match in re.finditer(rf" in (?P<dur>{_DURATION})(?= )", rest):
            seconds = duration_seconds(match.group("dur"))
            if seconds:
                due, spans, relative = now + timedelta(seconds=seconds), [match.span()], seconds
        if due is None:
            due, spans = _day_and_time(rest, now)
        if due is None and _day_and_time(rest, now, past_too=True)[0] is not None:
            # Understood, but already gone today (hunt 2026-12-22: "set an alarm for 7 tonight" at 9 PM was "I didn't
            # catch the time"). "Tonight" alone after its 8 o'clock, while it's still the night: at what time?
            part = re.search(r"\b(morning|afternoon|evening|night|tonight)\b", rest)
            if not re.search(rf" at {_CLOCK}(?= )", rest) and part and now.hour < {"morning": 12, "afternoon": 18}.get(
                    part.group(1), 24):
                return {"action": "need_time", "what": alarm_task or "reminder"}
            return {"action": "passed"}
        if due is None and alarm_task:
            return None
        if due is None:
            # "Remind me to call mom" with no time: he asks when (hunt 2026-12-16: "I didn't catch the time").
            return {"action": "need_time", "what": "reminder"} if re.fullmatch(r" (?:to|that|about) .+ ", rest) else None
        for start, end in reversed(spans):
            rest = rest[:start] + " " + rest[end:]
        task = re.sub(r"\s+", " ", rest).strip()
        if alarm_task:
            return {"action": "add", "kind": ALARM, "due": due.timestamp(), "task": alarm_task, "seconds": relative}
        if not task:
            return {"action": "need_task"}  # "remind me in 2 hours": the time was heard, the what wasn't (2026-12-15)
        task_match = re.fullmatch(r"(to|that|about) (.+)", task)
        if not task_match:
            return None
        return {"action": "add", "kind": REMINDER, "due": due.timestamp(), "task": task_match.group(2),
                "connector": task_match.group(1), "seconds": relative}

    # Alarms asked about, stopped and snoozed (hunt 2026-12-16: each went to Main)
    alarms = r"(?:alarms?|wake ?up calls?)"
    if re.fullmatch(rf"(?:cancel|stop|delete|remove|clear|turn off|shut off|switch off|dismiss|disable|kill) "
                    rf"(?:the |my |that |this |all (?:the |my )?|all )?{alarms}(?: (?:for|at) .+)?|"
                    # "Turn the alarm off", "alarm off" (hunt 2026-12-22)
                    rf"(?:turn|shut|switch) (?:the |my |that |this |all (?:the |my )?|all )?{alarms} off|{alarms} off", text):
        # "Cancel my alarms" is all of them, as "all" is (hunt 2026-12-22: it cancelled the first one only)
        plural = re.search(r"\b(?:alarms|calls)\b", text) and not re.search(r" (?:for|at) ", text)
        return {"action": "cancel", "kind": ALARM, "all": "all" in text.split()[:3] or bool(plural)}
    snooze = re.fullmatch(rf"(?:hit |press )?snooze(?: it| that| this)?(?: (?:the |my |that |this )?{alarms})?"
                          rf"(?: for (?P<n>\d+)(?: min(?:ute)?s?)?)?(?: please)?|"
                          # "Okay, one more minute", heard as "K, one more minute" too (the owner's re-check
                          # 2026-12-22: Main said "I'm already on it" and the alarm rang on)
                          rf"(?:give me |just |okay |ok |kay |k )*(?P<more>\d+) more min(?:ute)?s?(?: please)?", text)
    if snooze:
        minutes = int(snooze.group("n") or snooze.group("more") or SNOOZE_MINUTES)
        return {"action": "snooze", "minutes": min(max(minutes, 1), 60)}
    if re.fullmatch(rf"(?:what|which|any) {alarms} (?:do i have|are (?:set|there|on))|(?:list|read) (?:my |the )?{alarms}|"
                    rf"do i have (?:an |any )?{alarms}(?: set)?|(?:is|are) my {alarms} (?:set|on)|"
                    rf"(?:when|what time) is my {alarms}(?: set for)?|whats my alarm set for|my {alarms}|"
                    # "How long until my alarm?", "when does my alarm go off?" (hunt 2026-12-22)
                    rf"how long (?:until|till|before) (?:my |the )?{alarms}(?: goes off| rings)?|"
                    rf"when (?:does|will) (?:my |the )?{alarms} (?:go off|ring)|"
                    # "What are my alarms?", "when is my next alarm?" (hunt 2026-12-22: Main, which can't see them)
                    rf"what are my {alarms}|(?:when|what time) is my next {alarms}|whats my next {alarms}|"
                    # "How many alarms do I have?", "is the alarm set?", "did you set my alarm?" (hunt 2026-12-22)
                    rf"how many {alarms} (?:do i have|are (?:set|there))|are there any {alarms}(?: set)?|"
                    rf"is (?:the|my) alarm (?:set|on)|did you set (?:the|my|an?) alarm", text):
        return {"action": "list", "kind": ALARM}
    if re.fullmatch(r"stop|stop it|turn it off|shut it off|dismiss|enough|(?:okay |ok )?(?:i m|im|i am) (?:up|awake)(?: now)?|"
                    # More ways (hunt 2026-12-22); with nothing going off they're still other commands' or the brain's
                    r"stop (?:the )?ringing|shut up|be quiet|quiet|hush|"
                    r"(?:okay |ok )?(?:i m|im|i am) getting up", text):
        return {"action": "stop_ringing"}  # only when an alarm is going off; anything else, these are other commands'

    # Questions and cancelling
    # "How much time on the pizza timer", "when does the pizza timer go off" too (hunt 2026-12-22)
    named = re.fullmatch(r"(?:how (?:much time|long) (?:is |s )?(?:(?:left|remaining) )?on|whats left on|time left on|"
                         r"how long until|is|what about|when (?:does|will)) (?:the |my )?"
                         r"(?P<name>(?!(?:my|the) )[a-z]+) timer(?: is done| done| go off| ring| be done| finish| still (?:going|running|on))?",
                         text)
    if named and named["name"] not in ("a", "an", "any", "this", "that", "your", "our"):
        return {"action": "list", "kind": TIMER, "name": named["name"]}
    if re.fullmatch(r"(?:how (?:much time|long) (?:is |s )?(?:left|remaining)(?: on (?:the |my )?(?:[a-z]+ )?timers?)?|"
                    r"time left|whats left on (?:the |my )?timers?|how long until (?:the |my )?timer(?: is done)?|"
                    r"is my timer done|how (?:much time|long) (?:is |s )?on (?:the |my )?timers?|time left on (?:the |my )?timers?|"
                    r"when (?:does|will) (?:the |my )?timers? (?:go off|ring|be done|finish)|how long is (?:my|the) timer|"
                    # "Is there a timer running?", "is my timer still going?" (hunt 2026-12-22)
                    r"is (?:there )?a timer (?:running|going|set|on)|is (?:my|the) timer (?:still )?(?:running|going|on|set))", text):
        return {"action": "list", "kind": TIMER}
    nouns = r"(?:timers and reminders|reminders and timers|timers|reminders)"
    if re.fullmatch(rf"(?:what|which) {nouns} (?:do i have|are (?:set|there)|have i (?:got|set))|"
                    rf"(?:list|read) (?:my |the )?{nouns}|(?:do i have any|any|my) {nouns}|"
                    # "What are my reminders?", "when is my next reminder?", "do I have any reminders today?", "what's on
                    # my schedule?" (hunt 2026-12-22: Main, which can't see them and could make some up)
                    rf"what are my {nouns}|(?:do i have any|any) {nouns} (?:today|tonight|tomorrow|set|coming up)|"
                    r"(?:when is|whens|whats|what is) my next (?:reminder|timer)|whats on my schedule(?: today| tonight| tomorrow)?|"
                    # "How many timers do I have?", "do I have a reminder?", "did you set the timer?" (hunt 2026-12-22)
                    rf"how many {nouns} (?:do i have|are (?:set|there|running|going))|"
                    r"do i have (?:a|any) (?:timer|reminder)s?(?: (?:running|going|set))?|did you set (?:the|my|a) (?:timer|reminder)", text):
        kind = (REMINDER if re.search(r"\breminder\b|\bschedule\b", text) else TIMER if re.search(r"\btimer\b", text) else
                TIMER if "reminders" not in text else REMINDER if "timers" not in text else None)
        return {"action": "list", "kind": kind}
    found = re.fullmatch(r"(?:cancel|stop|delete|remove|clear|turn off) (?:the |my |all (?:the |my )?|all )?"
                         r"(?:(?P<name>[a-z]+) )?(?P<kind>timers?|reminders?)(?: (?:to|about) (?P<task>.+))?", text)
    if found:
        name = found.group("name") or ""
        if name in ("all", "both", "every"):
            name = ""
        # "Clear my timers" is all of them, as "all" is (hunt 2026-12-22: it cancelled the soonest one only)
        return {"action": "cancel", "kind": TIMER if found.group("kind").startswith("timer") else REMINDER,
                "name": name, "task": found.group("task") or "",
                "all": "all" in text.split()[:3] or (found.group("kind").endswith("s") and not name and not found.group("task"))}
    return None


# --- the book ---------------------------------------------------------------------------------------------------

class ReminderBook:
    def __init__(self, path: str | Path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [item for item in data.get("items", []) if isinstance(item, dict) and item.get("due")]
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"items": items}, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def items(self, kind: str | None = None) -> list[dict]:
        with self._lock:
            return sorted((i for i in self._load() if kind in (None, i["kind"])), key=lambda i: i["due"])

    def add(self, kind: str, due: float, *, name: str = "", task: str = "", seconds: int = 0,
            connector: str = "to") -> dict:
        item = {"id": uuid.uuid4().hex[:8], "kind": kind, "due": float(due), "name": name, "task": task,
                "connector": connector, "seconds": int(seconds), "created": self.clock()}
        with self._lock:
            items = self._load()
            items.append(item)
            self._save(items)
        return item

    def cancel(self, kind: str, *, name: str = "", task: str = "", everything: bool = False) -> list[dict]:
        """Cancel matching items: all of them, the named one, the one about `task`, or the only/soonest one."""
        with self._lock:
            items = self._load()
            mine = sorted((i for i in items if i["kind"] == kind), key=lambda i: (not i.get("rings"), i["due"]))
            if name:
                chosen = [i for i in mine if i.get("name") == name]
            elif task:
                chosen = [i for i in mine if plain(i.get("task", "")) == plain(task)][:1]
            elif everything:
                chosen = mine
            else:
                chosen = mine[:1]
            ids = {i["id"] for i in chosen}
            if ids:
                self._save([i for i in items if i["id"] not in ids])
            return chosen

    def mark_delivery(self, item_id: str) -> bool:
        """Remember that delivery started so an audio failure can be retried after a restart."""
        with self._lock:
            items = self._load()
            for item in items:
                if item["id"] == item_id:
                    if not item.get("delivery_pending"):
                        item["delivery_pending"] = True
                        self._save(items)
                    return True
            return False

    def ring_again(self, item_id: str, due: float, rang_at: float | None = None) -> bool:
        """An alarm that has rung: once more at `due`, unless it's stopped or snoozed first. `rang_at` is the due time it
        rang for: snoozed while it was speaking, its due time moved, and the snooze stands (2026-12-22). False if it
        was stopped, snoozed or cancelled while it spoke."""
        with self._lock:
            items = self._load()
            for item in items:
                if item["id"] == item_id and (rang_at is None or abs(float(item["due"]) - float(rang_at)) < 0.5):
                    item.setdefault("at", item["due"])
                    item["due"], item["rings"], item["delivery_pending"] = float(due), int(item.get("rings", 0)) + 1, False
                    self._save(items)
                    return True
            return False

    def ringing(self) -> list[dict]:
        """The alarms going off now: rung at least once, not stopped."""
        with self._lock:
            return [i for i in self._load() if i["kind"] == ALARM and i.get("rings")]

    def snooze(self, minutes: int) -> list[dict]:
        with self._lock:
            items = self._load()
            chosen = [i for i in items if i["kind"] == ALARM and i.get("rings")]
            for item in chosen:
                item["due"], item["rings"], item["delivery_pending"] = self.clock() + minutes * 60, 0, False
            if chosen:
                self._save(items)
            return chosen

    def discard(self, item_id: str, rang_at: float | None = None) -> bool:
        """Gone; with `rang_at`, only if it's still due then (an alarm snoozed while it spoke stays). False if it wasn't
        there (a timer cancelled while it spoke)."""
        with self._lock:
            items = self._load()
            remaining = [item for item in items if item["id"] != item_id or
                         (rang_at is not None and abs(float(item["due"]) - float(rang_at)) >= 0.5)]
            if len(remaining) != len(items):
                self._save(remaining)
                return True
            return False


# --- what BMO says ----------------------------------------------------------------------------------------------

def confirmation(item: dict, now: datetime | None = None) -> str:
    now = now or datetime.now()
    if item["kind"] == ALARM:
        if item.get("seconds"):
            return f"Alarm set for {spoken_duration(item['seconds'])} from now."
        return f"Alarm set for {spoken_clock(datetime.fromtimestamp(item['due']), now)}."
    if item["kind"] == TIMER:
        what = f"{item['name'].capitalize()} timer" if item.get("name") else "Timer"
        return f"{what} set for {spoken_duration(item['seconds'])}."
    when = datetime.fromtimestamp(item["due"])
    at = (f"in {spoken_duration(item['seconds'])}" if item.get("seconds")
          else f"at {spoken_clock(when, now)}")
    connector = "to" if item.get("connector", "to") == "to" else "that" if item.get("connector") == "that" else "about"
    return f"Okay, {at} I'll remind you {connector} {second_person(item['task'])}."


def alert(item: dict, *, late_minutes: float = 0, now: datetime | None = None) -> str:
    """What BMO says when an item comes due."""
    if item["kind"] == TIMER:
        return f"Ding ding! Your {timer_name(item)} is done."
    if item["kind"] == ALARM:
        # The time it is now (hunt 2026-12-22: rung again after a snooze at 9:29, it said "It's 9:20 PM", the time it was
        # set for).
        now = now or datetime.now()
        clock = spoken_clock(now, now)
        clock = clock[:1].upper() + clock[1:] if clock in ("noon", "midnight") else clock
        return f"It's {clock}. Time to wake up!" if item.get("task") == "wake up" else f"It's {clock}. This is your alarm."
    task = second_person(item.get("task", ""))
    if late_minutes >= 2:
        when = datetime.fromtimestamp(item["due"])
        return f"While I was off, you had a reminder at {spoken_clock(when, now or datetime.now())}: {task}."
    return f"Reminder: {task}."


def listing(items: list[dict], kind: str | None, now: datetime | None = None) -> str:
    now = now or datetime.now()
    if not items:
        return {TIMER: "There are no timers running.", REMINDER: "You don't have any reminders.",
                ALARM: "You don't have any alarms set."}.get(kind, "You don't have any timers or reminders.")
    lines = []
    for item in items[:6]:
        left = item["due"] - now.timestamp()
        if item["kind"] == ALARM:
            # When it goes off next: a snoozed one's new time (hunt 2026-12-22: "when is my alarm?" after a snooze gave
            # the time it was set for); one ringing now, its own time.
            when = (item.get("at") or item["due"]) if item.get("rings") else item["due"]
            lines.append(f"an alarm at {spoken_clock(datetime.fromtimestamp(when), now)}")
        elif item["kind"] == TIMER:
            lines.append(f"the {timer_name(item)} has {spoken_duration(max(0, left))} left")
        else:
            lines.append(f"at {spoken_clock(datetime.fromtimestamp(item['due']), now)}: "
                         f"{second_person(item.get('task', ''))}")
    more = f" And {len(items) - 6} more." if len(items) > 6 else ""
    text = "; ".join(lines)
    return text[0].upper() + text[1:] + "." + more


def cancelled(chosen: list[dict], kind: str, now: datetime | None = None) -> str:
    if kind == ALARM:
        if not chosen:
            return "You don't have an alarm set."
        if len(chosen) > 1:
            return f"Cancelled {len(chosen)} alarms."
        if chosen[0].get("rings"):
            return "Okay, alarm off."
        return f"Cancelled the alarm for {spoken_clock(datetime.fromtimestamp(chosen[0]['due']), now or datetime.now())}."
    if not chosen:
        return "There's no timer like that running." if kind == TIMER else "I couldn't find that reminder."
    if len(chosen) > 1:
        return f"Cancelled {len(chosen)} {kind}s."
    item = chosen[0]
    if kind == TIMER:
        return f"Cancelled the {item['name'] + ' ' if item.get('name') else ''}timer."
    return f"Cancelled the reminder to {second_person(item.get('task', ''))}."


# --- the Supervisor's side --------------------------------------------------------------------------------------

class ReminderKeeper:
    """Runs in the Supervisor: answers BMO's requests and says each item when it comes due, awake or asleep."""

    def __init__(self, path: str | Path, *, say=None, clock=time.time, poll_seconds: float = 1.0, chime=None):
        import logging
        self.book = ReminderBook(path, clock=clock)
        self.clock, self.poll_seconds = clock, float(poll_seconds)
        self._say = say or self._say_aloud
        self.chime = chime  # the Supervisor's systems/timer_chime.Chime; None (tests) rings without a sound
        self._ring_until, self._ringing_for = 0.0, set()  # a done timer or an alarm going off rings until then
        self._stop = threading.Event()
        self._delivery_lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}  # item: (failed tries, when to try again)
        self.log = logging.getLogger("bemo-reminders")

    MAX_TRIES = 10  # about an hour of tries

    @staticmethod
    def _wait(tries: int) -> float:
        return min(600.0, 15.0 * 2 ** (tries - 1))

    @staticmethod
    def _say_aloud(text: str) -> None:
        import subprocess
        import sys
        from systems import announcing
        announcing.mark(text)  # so BMO's microphone doesn't take it for a request (hunt 2026-12-16)
        app = Path(__file__).resolve().parents[1]
        subprocess.run([sys.executable, str(app / "say_cli.py"), text], cwd=str(app), timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    def handle(self, request: dict) -> dict:
        op, kind = request.get("op"), request.get("kind")
        now = datetime.fromtimestamp(self.clock())
        if op == "add" and kind in (TIMER, REMINDER, ALARM):
            seconds = int(request.get("seconds") or 0)
            due = now.timestamp() + seconds if kind == TIMER else float(request.get("due") or 0)
            if due <= now.timestamp():
                return {"ok": False, "say": "That time has already passed."}
            if kind == ALARM and any(abs(i["due"] - due) < 60 and not i.get("rings") for i in self.book.items(ALARM)):
                return {"ok": True, "say": f"You already have an alarm for "
                                           f"{spoken_clock(datetime.fromtimestamp(due), now)}."}  # said twice
            item = self.book.add(kind, due, name=str(request.get("name") or ""), task=str(request.get("task") or ""),
                                 seconds=seconds, connector=str(request.get("connector") or "to"))
            self.log.info("%s set, due in %.0f s", kind.capitalize(), due - now.timestamp())
            return {"ok": True, "say": confirmation(item, now)}
        if op == "list":
            items = self.book.items(kind)
            name = str(request.get("name") or "")
            if kind == TIMER and name:
                items = [item for item in items if item.get("name") == name]
                if not items:
                    return {"ok": True, "say": "There's no timer like that running."}
            if kind is None and items:
                text = " ".join(listing([i for i in items if i["kind"] == group], group, now)
                                for group in (TIMER, REMINDER, ALARM) if group != ALARM or any(
                                    i["kind"] == ALARM for i in items))
                return {"ok": True, "say": text}
            return {"ok": True, "say": listing(items, kind, now)}
        if op == "cancel" and kind in (TIMER, REMINDER, ALARM):
            name, task, everything = str(request.get("name") or ""), str(request.get("task") or ""), bool(request.get("all"))
            if kind == TIMER and not (name or task or everything) and self._stop_ring(TIMER):
                return {"ok": True, "say": "Okay."}  # "cancel the timer" while a done one rings: one still running stays
            chosen = self.book.cancel(kind, name=name, task=task, everything=everything)
            self.log.info("%d %s(s) cancelled", len(chosen), kind)
            if kind == TIMER and (everything or not chosen):
                rang = self._stop_ring(TIMER)  # "cancel all timers", or the done one by its name, while it rings
                if rang and not chosen:
                    return {"ok": True, "say": "Okay."}
            if kind == ALARM and any(item.get("rings") for item in chosen):
                self._stop_ring()  # it was going off
            return {"ok": True, "say": cancelled(chosen, kind, now)}
        if op == "snooze":
            minutes = int(request.get("minutes") or SNOOZE_MINUTES)
            chosen = self.book.snooze(minutes)
            self.log.info("%d alarm(s) snoozed", len(chosen))
            rang = self._stop_ring()
            # "Okay, 1 more minute." (it said "1 more minutes", 2026-12-22); a done timer can't snooze, but it stops
            return {"ok": True, "say": f"Okay, {minutes} more minute{'' if minutes == 1 else 's'}." if chosen
                    else "Okay." if rang else "There's no alarm going off right now."}
        if op == "stop_ringing":
            chosen = self.book.ringing()
            for item in chosen:
                self.book.discard(item["id"])
            self.log.info("%d ringing alarm(s) stopped", len(chosen))
            rang = self._stop_ring()
            if rang:
                self.log.info("The ring stopped")
            return {"ok": True, "say": "Okay, alarm off."} if chosen else {"ok": True, "say": "Okay."} if rang else {"ok": False}
        return {"ok": False, "say": "I didn't understand that timer request."}

    def sounding(self, kind: str | None = None) -> bool:
        """A done timer or an alarm is ringing (`kind`: one of those is)."""
        return self.clock() < self._ring_until and (kind is None or kind in self._ringing_for)

    def _stop_ring(self, kind: str | None = None) -> bool:
        """Stop the ring (`kind`: only if that kind's is going); True if it was going."""
        if kind is not None and not self.sounding(kind):
            return False
        rang = self.sounding()
        self._ring_until, self._ringing_for = 0.0, set()
        stopped = self.chime.stop() if self.chime is not None else False
        return rang or stopped

    def _ring(self) -> None:
        if self.chime is not None and self.sounding():
            self.chime.ring(self._ring_until)

    def check_once(self) -> list[str]:
        """Say everything that is due; returns what was said (for tests and logs)."""
        said = []
        now = self.clock()
        with self._delivery_lock:
            for item in self.book.items():
                late = now - item["due"]
                if late < 0:
                    break
                if item["kind"] == ALARM and int(item.get("rings", 0)) >= ALARM_RINGS:
                    self.book.discard(item["id"], item["due"])  # its last ring has rung out
                    continue
                expiry = {TIMER: 120, ALARM: MISSED_ALARM_MINUTES * 60}.get(item["kind"], MISSED_REMINDER_HOURS * 3600)
                if item.get("rings"):
                    expiry = max(expiry, ALARM_GAP_SECONDS * ALARM_RINGS)  # still going off, not missed
                if late > expiry and not item.get("delivery_pending"):
                    self.log.info("A %s came due %.0f seconds ago while BMO was away", item["kind"], late)
                    self.book.discard(item["id"])
                    continue
                tries, retry_at = self._failures.get(item["id"], (0, 0.0))
                if now < retry_at:
                    continue
                if not self.book.mark_delivery(item["id"]):
                    continue
                text = alert(item, late_minutes=late / 60, now=datetime.fromtimestamp(now))
                if self.chime is not None and self.sounding():
                    self.chime.stop()  # a line isn't said over a ring that's going: the ring goes on after it
                try:
                    self._say(text)
                except Exception:
                    # Waited for longer each time, and given up after a while (2026-12-15: with the sound device off,
                    # it started the speech program every second, forever).
                    tries += 1
                    if tries >= self.MAX_TRIES:
                        self.log.error("Gave up saying a %s after %d tries", item["kind"], tries)
                        self._failures.pop(item["id"], None)
                        self.book.discard(item["id"])
                    else:
                        self.log.warning("Could not say a %s; trying again in %.0f s", item["kind"], self._wait(tries))
                        self._failures[item["id"]] = (tries, now + self._wait(tries))
                    self._ring()
                    continue
                self._failures.pop(item["id"], None)
                if item["kind"] == ALARM:  # again in a minute until it's stopped or snoozed; after its last, kept while it rings
                    last = int(item.get("rings", 0)) + 1 >= ALARM_RINGS
                    going = self.book.ring_again(item["id"], now + (RING_SECONDS if last else ALARM_GAP_SECONDS), item["due"])
                else:
                    going = self.book.discard(item["id"]) and item["kind"] == TIMER
                if going:  # after its line, it rings until 15 seconds after it went off (not if it was stopped as it spoke)
                    if not self.sounding():
                        self._ringing_for = set()
                    self._ringing_for.add(item["kind"])
                    self._ring_until = max(self._ring_until, now + RING_SECONDS)
                self._ring()
                said.append(text)
        return said

    def start(self) -> threading.Thread:
        def loop():
            while not self._stop.wait(self.poll_seconds):
                try:
                    self.check_once()
                except Exception:
                    self.log.exception("Reminder check failed")
        thread = threading.Thread(target=loop, name="bemo-reminders", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()
