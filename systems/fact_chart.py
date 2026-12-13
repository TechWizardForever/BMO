"""A measurement's history as a trend sentence and a chart (2026-12-12): "how has the
intake fan changed?" or "chart the intake fan" reads every bench test and value saved under that name, says the
trend, and draws it into the project's folder (charts/intake-fan.png)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def readings(facts: list[dict], name: str) -> tuple[str, list[tuple[datetime, float, str]]]:
    """(the fact's own name, [(when, value, units)] oldest first) for the facts called `name`, every status: bench
    tests, current values and the old ones they replaced. Values that aren't numbers are left out."""
    from systems import name_match
    keys = {str(f.get("key", "")) for f in facts}
    key = next((k for k in keys if k.lower() == name.lower().strip()), None)
    if key is None:
        key = name_match.best(name, {k: k for k in keys}, cutoff=0.75)  # "intake then" for intake fan (heard 12-12)
    if key is None:
        return "", []
    points = []
    for fact in facts:
        if fact.get("key") != key:
            continue
        found = _NUMBER.search(str(fact.get("value", "")).replace(",", ""))
        try:
            when = datetime.fromisoformat(str(fact.get("created_at"))).astimezone().replace(tzinfo=None)
        except ValueError:
            continue
        if found:
            points.append((when, float(found.group()), str(fact.get("units") or "")))
    return key, _in_one_unit(sorted(points))


# How many of a base unit each is, so readings in mm and cm are compared as one (review 2026-12-12: "10 mm" then
# "1 cm" was read out as "10 cm to 1 cm, down 90%").
_SCALE = {"mm": ("length", 0.001), "cm": ("length", 0.01), "m": ("length", 1.0), "km": ("length", 1000.0),
          "in": ("length", 0.0254), "ft": ("length", 0.3048), "v": ("volts", 1.0), "mv": ("volts", 0.001),
          "a": ("amps", 1.0), "ma": ("amps", 0.001), "w": ("watts", 1.0), "kw": ("watts", 1000.0),
          "g": ("mass", 0.001), "kg": ("mass", 1.0), "lb": ("mass", 0.45359237), "s": ("time", 1.0),
          "ms": ("time", 0.001), "min": ("time", 60.0), "h": ("time", 3600.0), "hz": ("hertz", 1.0),
          "khz": ("hertz", 1000.0)}
_TEMPERATURE = {"c": "c", "°c": "c", "f": "f", "°f": "f"}


def _canonical(unit: str) -> str:
    from systems.fact_query import UNITS
    unit = str(unit or "").strip().lower().rstrip(".")
    return UNITS.get(unit, unit)


def _in_one_unit(points: list[tuple[datetime, float, str]]) -> list[tuple[datetime, float, str]]:
    """Every reading in the latest one's unit: converted when it's the same kind (mm to cm, °F to °C), left out when
    it can't be (volts among millimeters)."""
    if not points:
        return points
    target = points[-1][2]
    to = _canonical(target)
    out = []
    for when, value, unit in points:
        here = _canonical(unit)
        if here == to:
            out.append((when, value, target))
        elif here in _SCALE and to in _SCALE and _SCALE[here][0] == _SCALE[to][0]:
            out.append((when, value * _SCALE[here][1] / _SCALE[to][1], target))
        elif _TEMPERATURE.get(here) and _TEMPERATURE.get(to):
            value = (value - 32) * 5 / 9 if _TEMPERATURE[here] == "f" else value  # to Celsius first
            out.append((when, value * 9 / 5 + 32 if _TEMPERATURE[to] == "f" else value, target))
    return out


def trend(key: str, points: list[tuple[datetime, float, str]]) -> str:
    """One or two sentences: how many, first to last, the change, the highest and lowest."""
    if not points:
        return f"I don't have any numbers saved for {key or 'that'}."
    from systems.spoken_dates import ordinal
    day = lambda when: f"{when.strftime('%B')} {ordinal(when.day)}"
    unit = points[-1][2]
    number = lambda v: f"{round(v, 4):g} {unit}".strip()
    if len(points) == 1:
        return f"{key} has one reading: {number(points[0][1])}, on {day(points[0][0])}."
    first, last = points[0][1], points[-1][1]
    change = last - first
    if first:
        how = f"{'up' if change > 0 else 'down'} {abs(change) / abs(first) * 100:.1f}%" if change else "no change"
    else:
        how = f"{'up' if change > 0 else 'down'} {number(abs(change))}" if change else "no change"
    high = max(points, key=lambda p: p[1])
    low = min(points, key=lambda p: p[1])
    return (f"{key}: {len(points)} readings from {day(points[0][0])} to {day(points[-1][0])}, {number(first)} to "
            f"{number(last)}, {how}. Highest {number(high[1])} on {day(high[0])}; lowest {number(low[1])} on "
            f"{day(low[0])}.")


def draw(key: str, points: list[tuple[datetime, float, str]], folder: Path) -> Path | None:
    """The chart as a PNG in `folder`/charts, or None (fewer than two readings, or no matplotlib)."""
    if len(points) < 2:
        return None
    try:
        from matplotlib.figure import Figure
    except ImportError:
        return None
    figure = Figure(figsize=(7, 3.6), layout="constrained")
    axis = figure.subplots()
    axis.plot([p[0] for p in points], [p[1] for p in points], "o-", color="#2a8c72")
    axis.set(title=key, ylabel=points[-1][2] or "value")
    axis.grid(alpha=0.25)
    figure.autofmt_xdate()
    path = Path(folder) / "charts" / (re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-") + ".png")
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=120)
    return path
