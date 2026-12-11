"""BMO's projects screen, laid out like a chat app (owner's choice 2026-12-08, after the page approved 2026-12-07): a
sidebar with every project, the one worked on last first, and on the right the open project's own conversation, with
the step being worked on in a bar above it and the typing box below. "Show the plan" swaps the conversation for the
plan's steps ticked off with the brain each needs, the latest work and the newest files; "go back" brings it back.
Click a project, or say "switch to" and its name or number, to switch to it. "Show my projects" or "show this project".

Project mode (2026-12-09): the brain toggle (Auto / Manual) and the brain menu at the top right; above the typing box a
status line with a little BMO who hops while he thinks, runs while a brain loads and moves his mouth while he talks,
what he's doing, and his ready / listening / thinking symbol; and what's just been said shows before it's saved.

BMO puts the right side together from the files when it changes (page()); the frame only draws it (render()), and
notes where a click lands (renderer._click_targets): a project, "+ new project", the typing box, the brain toggle, the
brain menu and a brain in it.
"""
from __future__ import annotations

from datetime import datetime
import math
import re
from pathlib import Path

import pygame

from systems import library, worklog

TEXT, DIM, GOLD, GREEN, AMBER = (205, 236, 228), (78, 128, 120), (255, 226, 140), (108, 245, 206), (255, 190, 90)
YOU, BMO = (230, 239, 192), (135, 255, 213)  # text mode's colors
PANEL, EDGE, PICKED = (3, 14, 12), (42, 106, 91), (14, 52, 44)
BRAIN_TAGS = {"Coding": "CODE", "Engineering": "ENG", "Deep Vision": "DEEP VISION", "Vision": "VISION"}
STEPS_SHOWN = 6
WORK_SHOWN = 3
FILES_SHOWN = 4
TALK_SHOWN = 12  # messages a page shows without scrolling, about
TALK_KEPT = 200  # messages read for the right side, back to the newest compact wall; scrolled with the bar (2026-12-09)
SCROLL_LINES = 3  # lines a mouse-wheel notch moves the chat


def _clock(at: str, now: datetime) -> str:
    """'today 2:10 pm', 'yesterday 9:05 am', 'Tuesday', 'Nov 30'."""
    when = library._when(at, now)
    if when in ("today", "yesterday"):
        try:
            then = datetime.fromisoformat(str(at))
        except (TypeError, ValueError):
            return when
        then = then.astimezone() if then.tzinfo else then
        when += " " + then.strftime("%I:%M %p").lstrip("0").lower()
    return when


def _work_line(item: dict, now: datetime) -> str:
    brains = "+".join(worklog.BRAIN_NAMES.get(b, str(b)) for b in item.get("brains") or []) or "BMO"
    if item.get("outcome") == "error":
        did = "ran into a problem"
    elif item.get("outcome") == "stopped":
        did = "was stopped"
    else:
        pieces = []
        if item.get("files"):
            names = [Path(f).name for f in item["files"]]
            pieces.append("changed " + ", ".join(names[:2]) + (f" +{len(names) - 2}" if len(names) > 2 else ""))
        for check in item.get("checks") or []:
            pieces.append(f"{check.get('kind', 'check')} {'passed' if check.get('passed') else 'failed'}")
        if not pieces:
            pieces.append("answered: " + worklog.first_sentence(item.get("answer", ""), 60).rstrip(".!?"))
        did = ", ".join(pieces)
    step = f"step {item['step']}: " if item.get("step") else ""
    return f"{_clock(item.get('at', ''), now)}  {step}{brains} {did}"


def page(name: str, status: str, worked_at, plan, entries: list[dict], files: list[str], talk: list[dict] = (),
         now: datetime | None = None, wall: dict | None = None, notes: str = "") -> dict:
    """What the right side shows, as plain words. `plan` is systems.plan.Plan or None; `entries` the work log and
    `talk` the project's own messages ({"role", "content"}), oldest first; `files` the project's files, newest first.
    `wall`: the newest compact wall (systems/compaction.load_wall), where scrolling up stops; `notes`: the running
    notes the wall stands for."""
    now = now or datetime.now().astimezone()
    when = library._when(worked_at, now) if worked_at else ""
    shown = {"name": name, "status": (status or "active"), "worked": f"worked on {when}" if when else "",
             "goal": "", "done": 0, "total": 0, "steps": [], "more_steps": ""}
    if plan is not None and plan.steps:
        finished, total = plan.counts()
        shown.update(goal=plan.goal, done=finished, total=total)
        steps = plan.steps
        upcoming = plan.next_step
        at = steps.index(upcoming) if upcoming is not None else len(steps)
        first = max(0, min(at - 1, len(steps) - STEPS_SHOWN))  # one finished step above the next one, where there is one
        window = steps[first:first + STEPS_SHOWN]
        shown["steps"] = [{"number": s.number, "text": s.text, "brain": BRAIN_TAGS.get(s.brain, ""), "status": s.status}
                          for s in window]
        if len(window) < len(steps):
            shown["more_steps"] = f"steps {window[0].number}-{window[-1].number} of {len(steps)}"
        if upcoming is not None:
            tag = BRAIN_TAGS.get(upcoming.brain, "")
            shown["now"] = (f"{'Now' if upcoming.status == 'working' else 'Next'}: step {upcoming.number} of {total}, "
                            f"{upcoming.text.rstrip('.')}" + (f" ({tag})" if tag else ""))
            hint = "work on the next step"
        else:
            shown["now"] = "Every step of the plan is done."
            hint = "add a step"
    else:
        shown["now"] = "No plan yet. Say: make a plan for, and your goal."
        hint = "make a plan for your goal"
    shown["work"] = [_work_line(item, now) for item in reversed(entries[-WORK_SHOWN:])]
    names = [Path(f).name for f in files]
    shown["files"] = "   ".join(names[:FILES_SHOWN]) + (f"   +{len(names) - FILES_SHOWN} more" if len(names) > FILES_SHOWN else "")
    shown["hint"] = f"Say: {hint}, or go back"
    shown["talk"] = [{"who": "you" if m.get("role") == "user" else "bmo", "text": " ".join(str(m.get("content", "")).split())}
                     for m in list(talk)[-TALK_KEPT:] if str(m.get("content", "")).strip()]
    shown["wall"] = None
    if wall:
        count = int(wall.get("messages") or 0)
        when = _clock(wall.get("at", ""), now) if wall.get("at") else ""
        shown["wall"] = {"head": "Chat compacted" + (f": {count} message{'s' if count != 1 else ''} into the notes"
                                                     if count else "") + (f", {when}" if when else ""),
                         "summary": str(wall.get("summary") or "")}
    shown["notes"] = str(notes or "")
    return shown


# --- Drawing it ----------------------------------------------------------------------------------------------------

def _fitted(font, text, room):
    """`text` cut to fit `room` pixels, with "..." when something was cut."""
    text = str(text)
    if font.size(text)[0] <= room:
        return text
    while text and font.size(text + "...")[0] > room:
        text = text[:-1]
    return text.rstrip() + "..."


def _checkbox(screen, box, status, thick):
    pygame.draw.rect(screen, DIM, box, thick)
    if status == "done":
        pygame.draw.lines(screen, GREEN, False, [(box.left + box.width * 0.2, box.centery),
                                                 (box.centerx - 1, box.bottom - box.height * 0.28),
                                                 (box.right - box.width * 0.2, box.top + box.height * 0.22)], thick + 1)
    elif status == "working":
        pygame.draw.rect(screen, AMBER, box.inflate(-box.width // 2.4, -box.height // 2.4))
    elif status == "skipped":
        pygame.draw.line(screen, DIM, (box.left + box.width * 0.25, box.centery), (box.right - box.width * 0.25, box.centery),
                         thick + 1)


def _panel(screen, rect, radius, alpha=235):
    surface = pygame.Surface(rect.size, pygame.SRCALPHA)
    pygame.draw.rect(surface, (*PANEL, alpha), surface.get_rect(), border_radius=radius)
    screen.blit(surface, rect)


def sides(w, h):
    """(sidebar, right side) on a w x h screen: the sidebar 29% wide, both 4% in from the edges."""
    top, bottom = int(h * 0.04), int(h * 0.96)
    side = pygame.Rect(int(w * 0.04), top, int(w * 0.29), bottom - top)
    left = side.right + int(w * 0.03)
    return side, pygame.Rect(left, top, int(w * 0.96) - left, bottom - top)


def _sidebar(renderer, screen, lib, side, fonts, h):
    _title_font, row_font, small_font = fonts
    radius = max(4, h // 100)
    _panel(screen, side, radius)
    pygame.draw.rect(screen, EDGE, side, 2, border_radius=radius)
    picked = (lib.get("extra") or {}).get("slug")
    x, y = side.left + max(8, side.width // 22), side.top + max(8, h // 64)
    screen.blit(small_font.render("Projects", True, GOLD), (x, y))
    tiles, total, first = lib.get("tiles") or [], int(lib.get("total") or 0), int(lib.get("first") or 1)
    if total > len(tiles):
        count = small_font.render(f"{first}-{first + len(tiles) - 1} of {total}", True, DIM)
        screen.blit(count, count.get_rect(topright=(side.right - x + side.left, y)))
    y += small_font.get_linesize() + max(6, h // 80)
    new = small_font.render("+ New project", True, DIM)
    new_top = side.bottom - max(8, h // 64) - new.get_height()
    number_w = max((small_font.size(str(tile["number"]))[0] for tile in tiles), default=0)
    row_h = row_font.get_linesize() + small_font.get_linesize() + max(6, h // 80)
    for tile in tiles:
        if y + row_h > new_top - 4:
            break
        row = pygame.Rect(side.left + 6, y - 4, side.width - 12, row_h)
        mine = tile.get("key") == picked
        if mine:
            pygame.draw.rect(screen, PICKED, row, border_radius=radius)
            pygame.draw.rect(screen, GREEN, (row.left, row.top + 6, max(3, h // 200), row.height - 12))
        screen.blit(small_font.render(str(tile["number"]), True, DIM), (x, y + 3))
        name = str(tile["title"]).removesuffix(" (open)")
        nx = x + number_w + max(6, side.width // 30)
        screen.blit(row_font.render(_fitted(row_font, name, side.right - nx - 10), True, GREEN if mine else TEXT), (nx, y))
        note = ((tile.get("data") or {}).get("note") or "")
        if note:
            screen.blit(small_font.render(_fitted(small_font, note, side.right - nx - 10), True, DIM),
                        (nx, y + row_font.get_linesize()))
        renderer._click_targets.append((row, ("open", tile.get("key"))))
        y += row_h + 4
    screen.blit(new, (x, new_top))
    renderer._click_targets.append((pygame.Rect(side.left + 6, new_top - 4, side.width - 12, new.get_height() + 8), ("new",)))


def _little_bmo(renderer, size, mouth_open):
    """BMO Jump's pixel BMO (systems/render.py), drawn once per size, with his mouth open or shut for talking."""
    cache = renderer.__dict__.setdefault("_project_bmo_cache", {})
    key = (size, mouth_open)
    if key not in cache:
        rows = list(renderer._BMO_PIXELS)
        rows[6], rows[7] = (("TTSSSKKKKSSSTT", "TTSSSKKKKSSSTT") if mouth_open else ("TTSSSSSSSSSSTT", "TTSSSKKKKSSSTT"))
        width, height = size
        surface = pygame.Surface(size, pygame.SRCALPHA)
        cols, count = len(rows[0]), len(rows)
        for r, row in enumerate(rows):
            y0, y1 = round(r * height / count), round((r + 1) * height / count)
            for c, cell in enumerate(row):
                if cell != " ":
                    x0, x1 = round(c * width / cols), round((c + 1) * width / cols)
                    surface.fill(renderer._BMO_COLORS[cell], pygame.Rect(x0, y0, max(1, x1 - x0), max(1, y1 - y0)))
        cache[key] = surface
    return cache[key]


BUBBLE, BUBBLE_DOTS = (205, 236, 228), (20, 40, 36)
# His thought bubble as pixel art, square pixels like his own (the owner's pick, B, 2026-12-09): a light bubble with a
# dark edge (E), three dots (d) that come and go, and two puffs (p) stepping down to his head.
_CLOUD = ("..EEEEEEEEEEE..",
          ".EXXXXXXXXXXXE.",
          "EXXXXXXXXXXXXXE",
          "EXXXdXXdXXdXXXE",
          "EXXXXXXXXXXXXXE",
          ".EXXXXXXXXXXXE.",
          "..EEEEEEEEEEE..",
          "...............",
          ".pp............",
          ".pp............",
          "...............",
          "p..............")


def _thought_bubble(screen, left, top, cell, now):
    """The bubble with its top-left corner at (`left`, `top`); its dots come and go."""
    shown = int(now * 2.5) % 4  # 0, 1, 2, 3 dots, again and again
    dots = 0
    for r, row in enumerate(_CLOUD):
        for c, mark in enumerate(row):
            if mark == ".":
                continue
            color = EDGE if mark == "E" else BUBBLE
            if mark == "d":
                dots += 1
                color = BUBBLE_DOTS if dots <= shown else BUBBLE
            screen.fill(color, (left + c * cell, top + r * cell, cell, cell))


def _status_line(renderer, screen, mode, rect, small_font, now):
    """Little BMO, what he's doing ("BMO is thinking... 12 s"), and his symbol at the right end. He hops a little with
    a thought bubble over him while he thinks, runs while a brain loads, and talks with his mouth and arms."""
    h = screen.get_height()
    # Whole screen pixels for each of his pixels, so both eyes come out the same size (2026-12-09: the right one was
    # thinner when a pixel came out 1 px in one place and 2 in another).
    cell = max(1, round(rect.height * 0.44 / len(renderer._BMO_PIXELS)))
    body_h, body_w = cell * len(renderer._BMO_PIXELS), cell * len(renderer._BMO_PIXELS[0])
    legs = max(2, body_h // 6)
    limb_w = max(2, body_w // 9)
    arm = body_h * 0.26  # little arms (2026-12-09: longer ones looked too long)
    busy, talking = bool(mode.get("busy")), bool(mode.get("talking"))
    loading = str(mode.get("line", "")).startswith("Loading")
    thinking = busy and not talking and not loading
    hop = 0
    if thinking:
        hop = int(abs(math.sin(now * math.pi * 1.6)) * rect.height * 0.08)  # little hops while he thinks
    elif talking:
        hop = int(abs(math.sin(now * math.pi * 3.0)) * 2)  # a bob as he talks
    if thinking:
        reach = (0.9, -0.55)  # a hand up to his chin
    elif loading:
        swing = 0.45 * math.sin(now * math.pi * 5)
        reach = (0.5 + swing, 0.5 - swing)  # swinging as he runs
    elif talking:
        reach = (0.8, -0.2 + 0.6 * abs(math.sin(now * math.pi * 2.2)))  # waving one hand as he talks
    else:
        reach = (0.95, 0.95)  # hanging loose
    x, ground = rect.left + 4 + int(arm * 0.55 + limb_w), rect.bottom - 2
    top = ground - legs - body_h - hop
    shoulder_y = top + body_h * renderer._BMO_SHOULDER_ROW / len(renderer._BMO_PIXELS)
    for side, down in ((-1, reach[0]), (1, reach[1])):
        shoulder = (x if side < 0 else x + body_w - 1, shoulder_y)
        hand = (shoulder[0] + side * arm * 0.55, shoulder_y + arm * down)
        pygame.draw.line(screen, renderer._BMO_LIMBS, shoulder, hand, limb_w)
        pygame.draw.rect(screen, renderer._BMO_LIMBS, (int(hand[0] - limb_w * 0.75), int(hand[1] - limb_w // 2),
                                                        int(limb_w * 1.5), int(limb_w * 1.5)))
    screen.blit(_little_bmo(renderer, (body_w, body_h), talking and int(now * 8) % 3 != 0), (x, top))
    leg_w = max(2, body_w // 7)
    stride = int(now * 10) % 2 if loading else 0  # running while a brain loads
    for i, leg_x in enumerate((x + body_w // 4, x + body_w * 3 // 4 - leg_w)):
        reach_down = legs - (legs // 2 if loading and i == stride else 0)
        pygame.draw.rect(screen, renderer._BMO_LIMBS, (leg_x, top + body_h, leg_w, reach_down))
    if thinking:
        cell = max(2, round(body_w / 9))  # a little bigger than his own pixels, so the dots show
        _thought_bubble(screen, x + body_w - cell, max(rect.top, top - len(_CLOUD) * cell - 1), cell, now)
    words = str(mode.get("line", ""))
    since = mode.get("since")
    if since:
        words += f" {max(0, int(now - float(since)))} s"
    text_x = x + body_w + int(arm * 0.55 + limb_w) + max(8, h // 80)
    px = max(1, round(h * 0.004))
    middle = top + hop + body_h // 2
    meter_right = rect.right - 4 - 14 * px - max(8, h // 80)
    full = mode.get("chat_full")
    if full is not None:  # how full the chat is; auto-compact tidies it up at 70% (2026-12-09)
        meter = small_font.render(f"chat {int(full)}%", True, AMBER if full >= 70 else DIM)
        screen.blit(meter, meter.get_rect(midright=(meter_right, middle)))
        meter_right -= meter.get_width() + max(8, h // 80)
    text = small_font.render(_fitted(small_font, words, max(20, meter_right - text_x)), True, AMBER if busy else DIM)
    screen.blit(text, text.get_rect(midleft=(text_x, middle)))
    renderer._draw_indicator(mode.get("indicator"), now, at=(rect.right - 4, middle - 6 * px))


VOICE_LABELS = {True: "Voice on", False: "Voice off"}


def _controls_size(small_font, h, mode):
    """(width, height) of the voice toggle, the brain toggle and the brain menu's button together."""
    pad, tall = max(6, h // 90), small_font.get_linesize() + 8
    arrow = max(6, tall // 4)
    width = small_font.size(str(mode.get("brain_name") or "Main"))[0] + 3 * pad + arrow + max(8, h // 70)
    width += small_font.size(VOICE_LABELS[False])[0] + 2 * pad + max(8, h // 70)
    return width + sum(small_font.size(label)[0] + 2 * pad for label in ("Auto", "Manual")) - 2, tall


def _controls(renderer, screen, right, top, small_font, h, mode):
    """The brain toggle and the brain menu's button at the top right. Their left edge, where the name has to stop."""
    radius = max(3, h // 140)
    pad = max(6, h // 90)
    tall = small_font.get_linesize() + 8
    name = str(mode.get("brain_name") or "Main")
    arrow = max(6, tall // 4)
    button = pygame.Rect(0, top, small_font.size(name)[0] + 3 * pad + arrow, tall)
    button.right = right
    _panel(screen, button, radius)
    pygame.draw.rect(screen, GREEN if mode.get("brains") == "manual" else EDGE, button, 2, border_radius=radius)
    screen.blit(small_font.render(name, True, TEXT), (button.left + pad, button.top + 4))
    ax, ay = button.right - pad - arrow, button.centery - arrow // 4
    pygame.draw.polygon(screen, TEXT, [(ax, ay), (ax + arrow, ay), (ax + arrow // 2, ay + arrow // 2)])
    renderer._click_targets.append((button, ("brain_menu",)))
    x = button.left - max(8, h // 70)
    for choice, label in (("manual", "Manual"), ("auto", "Auto")):
        seg = pygame.Rect(0, top, small_font.size(label)[0] + 2 * pad, tall)
        seg.right = x
        on = mode.get("brains", "auto") == choice
        if on:
            pygame.draw.rect(screen, PICKED, seg, border_radius=radius)
        pygame.draw.rect(screen, GREEN if on else EDGE, seg, 2, border_radius=radius)
        screen.blit(small_font.render(label, True, GREEN if on else DIM), (seg.left + pad, seg.top + 4))
        renderer._click_targets.append((seg, ("brains", choice)))
        x = seg.left + 2  # the two halves share an edge
    # Answers said out loud too, or only shown (2026-12-09): one button, a click turns it the other way.
    voice = bool(mode.get("voice", True))
    seg = pygame.Rect(0, top, small_font.size(VOICE_LABELS[False])[0] + 2 * pad, tall)
    seg.right = x - 2 - max(8, h // 70)
    if voice:
        pygame.draw.rect(screen, PICKED, seg, border_radius=radius)
    pygame.draw.rect(screen, GREEN if voice else EDGE, seg, 2, border_radius=radius)
    label = VOICE_LABELS[voice]
    screen.blit(small_font.render(label, True, GREEN if voice else DIM),
                (seg.centerx - small_font.size(label)[0] // 2, seg.top + 4))
    renderer._click_targets.append((seg, ("voice", not voice)))
    return seg.left, button


def _brain_menu(renderer, screen, button, small_font, h, mode):
    """The brains to pick from, under its button (open after a click on it). Picking one puts brains on Manual."""
    choices = list(mode.get("choices") or []) or [{"key": mode.get("brain"), "name": mode.get("brain_name")}]
    pad, radius = max(6, h // 90), max(3, h // 140)
    row_h = small_font.get_linesize() + 8
    width = max(button.width, max(small_font.size(str(c["name"]))[0] for c in choices) + 3 * pad)
    menu = pygame.Rect(0, button.bottom + 4, width, row_h * len(choices) + 8)
    menu.right = button.right
    _panel(screen, menu, radius, alpha=250)
    pygame.draw.rect(screen, GREEN, menu, 2, border_radius=radius)
    y = menu.top + 4
    for choice in choices:
        row = pygame.Rect(menu.left + 4, y, menu.width - 8, row_h)
        mine = choice["key"] == mode.get("brain")
        if mine:
            pygame.draw.rect(screen, PICKED, row, border_radius=radius)
        screen.blit(small_font.render(str(choice["name"]), True, GREEN if mine else TEXT), (row.left + pad, row.top + 4))
        renderer._click_targets.append((row, ("brain", choice["key"])))
        y += row_h


LOCKED_HINT = "Wait until BMO's done"  # the status line above says what he's doing


def _input_box(renderer, area, typing):
    """Where the typing box is: open (`typing`, its layout), or where its one-line stand-in goes."""
    if typing is not None:
        return typing["rect"]
    font, pad = renderer._typing_font_and_pad()
    return pygame.Rect(area.left, renderer._typing_bottom() - 2 * pad - font.get_linesize(), area.width,
                       2 * pad + font.get_linesize())


def _status_rect(box, area, small_font):
    tall = int((small_font.get_linesize() + 2) * 2.8)  # room for his thought bubble
    return pygame.Rect(area.left, box.top - 6 - tall, area.width, tall)


def _chips(renderer, screen, mode, bottom, area, small_font, h):
    """The files going with the next message, just above the status line, each with an x to take it off. Their top."""
    names = list(mode.get("attached") or []) + (["copying..."] if mode.get("copying") else [])
    if not names:
        return bottom
    pad, radius = max(5, h // 110), max(3, h // 140)
    tall = small_font.get_linesize() + 6
    x, top = area.left, bottom - tall
    for name in names:
        busy = name == "copying..."
        mark = "" if busy else "  x"
        room = area.right - x - small_font.size(mark)[0] - 2 * pad
        if room < 40:
            break
        label = _fitted(small_font, name, min(room, area.width // 2))
        chip = pygame.Rect(x, top, small_font.size(label + mark)[0] + 2 * pad, tall)
        pygame.draw.rect(screen, PICKED, chip, border_radius=radius)
        pygame.draw.rect(screen, DIM if busy else EDGE, chip, 2, border_radius=radius)
        screen.blit(small_font.render(label, True, DIM if busy else TEXT), (chip.left + pad, chip.top + 3))
        if not busy:
            screen.blit(small_font.render(mark, True, AMBER), (chip.left + pad + small_font.size(label)[0], chip.top + 3))
            renderer._click_targets.append((chip, ("unattach", name)))
        x = chip.right + pad
    return top


def _talk(renderer, screen, shown, area, small_font, typing, mode=None, now=0.0):
    """The conversation, newest at the bottom, above the status line and the typing box: the open one (`typing`, its
    layout), or a one-line stand-in to click (none while BMO tidies up a full chat: typing waits, 2026-12-09)."""
    font, pad = renderer._typing_font_and_pad()
    box = _input_box(renderer, area, typing)
    if typing is None:
        locked = bool((mode or {}).get("typing_locked"))
        _panel(screen, box, max(4, area.height // 100))
        pygame.draw.rect(screen, DIM if locked else EDGE, box, 2, border_radius=max(4, area.height // 100))
        screen.blit(font.render(">", True, renderer.TYPING_EDGE), (box.left + pad, box.top + pad))
        hint = LOCKED_HINT if locked else "Type or talk to BMO"
        x = box.left + pad + font.size("> ")[0]
        screen.blit(font.render(_fitted(font, hint, box.right - pad - x), True, renderer.TYPING_HINT), (x, box.top + pad))
        if not locked:
            renderer._click_targets.append((box, ("type",)))
    line_h, gap = small_font.get_linesize() + 2, max(4, small_font.get_linesize() // 3)
    bottom = box.top - 10
    if mode:
        status = _status_rect(box, area, small_font)
        _status_line(renderer, screen, mode, status, small_font, now)
        bottom = _chips(renderer, screen, mode, status.top - 4, area, small_font, renderer._app._screen.get_height()) - 6
    talk = list(shown.get("talk") or [])
    if mode:  # said or being answered now, before it's saved (2026-12-09)
        for who, words in (("you", mode.get("live_user")), ("bmo", mode.get("live_assistant"))):
            words = " ".join(str(words or "").split())
            if words and not (talk and talk[-1]["who"] == who and talk[-1]["text"] == words):
                talk.append({"who": who, "text": words})
    _scrolling_chat(renderer, screen, shown, talk, pygame.Rect(area.left, area.top, area.width, bottom - area.top),
                    small_font, line_h, gap)


def _wrapped(renderer, font, text, width):
    """Wrapped lines, kept between frames: a long chat is wrapped once, not 30 times a second."""
    cache = renderer.__dict__.setdefault("_talk_wrap_cache", {})
    key = (text, width, font.get_height())
    if key not in cache:
        if len(cache) > 4000:
            cache.clear()
        cache[key] = renderer._wrap_text(font, text, width)
    return cache[key]


def _scrolling_chat(renderer, screen, shown, talk, area, small_font, line_h, gap):
    """The chat, newest at the bottom, scrolled up with the wheel, Page Up / Down or the bar at the right, back to the
    newest compact wall (2026-12-09), which shows what was folded into the notes; a click on it shows the notes."""
    h = screen.get_height()
    bar_w = max(6, h // 110)
    width = area.width - bar_w - max(8, h // 90)
    rows = []  # (kind, label, words, color, indent, height), oldest first
    wall = shown.get("wall")
    if wall:
        rows.append(("rule", "", "", GOLD, 0, line_h))
        for words, color, indent in ((wall["head"], GOLD, 0), (wall["summary"] or "(no summary)", DIM, 12),
                                     ("Click here, or say show the notes.", EDGE, 12)):
            for line in _wrapped(renderer, small_font, words, width - indent):
                rows.append(("wall", "", line, color, indent, line_h))
        rows.append(("rule", "", "", GOLD, 0, line_h))
    for message in talk:
        label, color = ("You> ", YOU) if message["who"] == "you" else ("BMO> ", BMO)
        indent = small_font.size(label)[0]
        for i, line in enumerate(_wrapped(renderer, small_font, message["text"], max(60, width - indent))):
            rows.append(("talk", label if i == 0 else "", line, color, indent, line_h + (gap if i == 0 and rows else 0)))
    if not talk and not wall:
        rows.append(("talk", "", "Nothing said about this project yet.", DIM, 0, line_h))
    total = sum(row[5] for row in rows)
    most = max(0, total - area.height)
    # Where it's scrolled to, in pixels up from the newest line. Kept still while new lines come in below, and back
    # at the bottom for another project.
    if getattr(renderer, "_talk_for", None) != shown.get("name"):
        renderer._talk_for, renderer.talk_scroll = shown.get("name"), 0
    elif getattr(renderer, "talk_scroll", 0) and total > getattr(renderer, "_talk_total", total):
        renderer.talk_scroll += total - renderer._talk_total
    renderer._talk_total = total
    renderer.talk_scroll = max(0, min(int(getattr(renderer, "talk_scroll", 0)), most))
    renderer._talk_view = {"page": max(line_h, area.height - line_h), "line": line_h, "most": most, "track": None}
    clip = screen.get_clip()
    screen.set_clip(area)
    y = area.bottom + renderer.talk_scroll
    wall_box = None
    for kind, label, line, color, indent, height in reversed(rows):  # from the newest up
        if y - height > area.bottom:
            y -= height
            continue
        if y < area.top:
            break
        y -= height
        top = y + height - line_h
        if kind == "rule":
            pygame.draw.line(screen, color, (area.left, top + line_h // 2), (area.left + width, top + line_h // 2), 1)
        else:
            if label:
                screen.blit(small_font.render(label, True, color), (area.left, top))
            screen.blit(small_font.render(line, True, color), (area.left + indent, top))
        if kind != "talk":
            row = pygame.Rect(area.left, top, width, line_h)
            wall_box = row if wall_box is None else wall_box.union(row)
    screen.set_clip(clip)
    if wall_box is not None:
        renderer._click_targets.append((wall_box.clip(area), ("notes",)))
    if most:
        track = pygame.Rect(area.right - bar_w, area.top, bar_w, area.height)
        pygame.draw.rect(screen, PANEL, track, border_radius=bar_w // 2)
        thumb_h = max(bar_w * 3, int(track.height * area.height / max(1, total)))
        thumb_top = track.bottom - thumb_h - int((track.height - thumb_h) * renderer.talk_scroll / most)
        pygame.draw.rect(screen, EDGE if not renderer.talk_scroll else GREEN,
                         (track.left, thumb_top, bar_w, thumb_h), border_radius=bar_w // 2)
        renderer._talk_view.update(track=track, thumb_h=thumb_h)
        renderer._click_targets.append((track.inflate(bar_w * 2, 0), ("talk_bar",)))


def scroll_talk(renderer, notches=0, pages=0):
    """The mouse wheel (`notches`, up is positive) or Page Up / Down (`pages`) on the project chat."""
    view = getattr(renderer, "_talk_view", None)
    if not view:
        return False
    step = notches * SCROLL_LINES * view["line"] + pages * view["page"]
    renderer.talk_scroll = max(0, min(int(getattr(renderer, "talk_scroll", 0) + step), view["most"]))
    return True


def drag_talk(renderer, y):
    """The bar dragged (or clicked) at height `y`: the thumb's middle goes there."""
    view = getattr(renderer, "_talk_view", None)
    if not view or not view.get("track") or not view["most"]:
        return False
    track, thumb_h = view["track"], view["thumb_h"]
    room = max(1, track.height - thumb_h)
    share = (track.bottom - thumb_h / 2 - y) / room  # 0 at the bottom (newest), 1 at the top
    renderer.talk_scroll = int(max(0.0, min(1.0, share)) * view["most"])
    return True


def _notes_view(renderer, screen, shown, area, fonts, h):
    """The project's running notes in place of the chat ("show the notes", or a click on the compact wall)."""
    _title_font, row_font, small_font = fonts
    y = area.top
    screen.blit(small_font.render(_fitted(small_font, "Running notes: the chat before the compact wall", area.width),
                                  True, GOLD), (area.left, y))
    y += small_font.get_linesize() + max(6, h // 80)
    hint = small_font.render("Say go back, or press Esc, for the chat", True, GOLD)
    bottom = area.bottom - hint.get_height() - 6
    for paragraph in str(shown.get("notes") or "No notes yet.").splitlines():
        heading = bool(re.match(r"^[#*\s]*[A-Z][\w ,()]+[*:]*\s*$", paragraph)) and len(paragraph) < 45
        color = GREEN if heading else TEXT
        for line in _wrapped(renderer, small_font, paragraph.strip("#* ") or " ", area.width - 8):
            if y + small_font.get_linesize() > bottom:
                break
            screen.blit(small_font.render(line, True, color), (area.left + (0 if heading else 8), y))
            y += small_font.get_linesize() + 2
    screen.blit(hint, hint.get_rect(midbottom=(area.centerx, area.bottom)))


def _plan(screen, shown, area, fonts, h):
    _title_font, row_font, small_font = fonts
    small_h = small_font.get_linesize()
    left, right, y = area.left, area.right, area.top
    if shown.get("total"):
        head = f"Plan: {shown.get('goal') or '(no goal written)'}"
        count = f"   {shown.get('done', 0)} of {shown.get('total', 0)} done"
        screen.blit(small_font.render(_fitted(small_font, head, right - left - small_font.size(count)[0]) + count,
                                      True, GOLD), (left, y))
        y += small_h + max(4, h // 120)
        side = max(10, row_font.get_height() - 8)
        thick = max(2, side // 7)
        for step in shown.get("steps", []):
            box = pygame.Rect(left + 4, y + (row_font.get_height() - side) // 2, side, side)
            _checkbox(screen, box, step["status"], thick)
            tag = small_font.render(step["brain"], True, GOLD) if step["brain"] else None
            room = right - (box.right + side) - (tag.get_width() + 12 if tag else 0)
            color = DIM if step["status"] in ("done", "skipped") else TEXT
            screen.blit(row_font.render(_fitted(row_font, step["text"], room), True, color), (box.right + side, y))
            if tag:
                screen.blit(tag, tag.get_rect(topright=(right, y + (row_font.get_height() - tag.get_height()) // 2)))
            y += row_font.get_linesize() + max(4, h // 80)
        if shown.get("more_steps"):
            screen.blit(small_font.render(shown["more_steps"], True, DIM), (left + 4, y))
            y += small_h
    else:
        screen.blit(row_font.render("No plan yet.", True, TEXT), (left, y))
        y += row_font.get_linesize()
    y += max(6, h // 80)
    hint = small_font.render(_fitted(small_font, shown.get("hint", ""), right - left), True, GOLD)
    hint_top = area.bottom - hint.get_height()
    for heading, lines in (("Recent work", shown.get("work") or ["Nothing logged yet."]),
                           ("Files", [shown.get("files") or "No files yet."])):
        if y + small_h * 2 > hint_top:
            break
        screen.blit(small_font.render(heading, True, GOLD), (left, y))
        y += small_h + 4
        for line in lines:
            if y + small_h > hint_top:
                break
            screen.blit(small_font.render(_fitted(small_font, line, right - left - 8), True, TEXT), (left + 8, y))
            y += small_h + 3
        y += 8
    screen.blit(hint, hint.get_rect(midbottom=(area.centerx, area.bottom)))


def render(renderer, lib, now, mode=None):
    """`mode`: project mode's status from BMO (chat._project_mode_status), or None."""
    extra = lib.get("extra") or {}
    shown = extra.get("page") or {}
    screen = renderer._app._screen
    w, h = renderer._app.SCREEN_WIDTH, renderer._app.SCREEN_HEIGHT
    fonts = renderer._setup_fonts(h)
    title_font, row_font, small_font = fonts
    renderer._green_grid(now, speed=0.25)
    side, right = sides(w, h)
    _sidebar(renderer, screen, lib, side, fonts, h)
    if not shown:
        words = ("Pick a project: click it, or say its name or number." if lib.get("total")
                 else "No projects yet. Say: create project, and a name.")
        lines = renderer._wrap_text(row_font, words, right.width)
        y = right.centery - len(lines) * row_font.get_linesize() // 2
        for line in lines:
            surface = row_font.render(line, True, TEXT)
            screen.blit(surface, surface.get_rect(midtop=(right.centerx, y)))
            y += row_font.get_linesize()
        return
    title_room, button, below = right.right, None, 0
    if mode:
        ctrl_w, ctrl_h = _controls_size(small_font, h, mode)
        if title_font.size(str(shown.get("name", "")))[0] + 12 + ctrl_w <= right.width:
            title_room, button = _controls(renderer, screen, right.right, right.top + max(0, (title_font.get_height()
                                           - ctrl_h) // 2), small_font, h, mode)
        else:  # a small screen: under the name, so the name isn't cut short
            ctrl_left, button = _controls(renderer, screen, right.right, right.top + title_font.get_height() + 2,
                                          small_font, h, mode)
            below = ctrl_h - small_font.get_linesize()
    title = title_font.render(_fitted(title_font, shown.get("name", ""), title_room - right.left - 12), True, GREEN)
    screen.blit(title, (right.left, right.top))
    y = right.top + title.get_height() + 2
    corner = "   ".join(part for part in (shown.get("status", ""), shown.get("worked", "")) if part)
    if corner:
        room = (ctrl_left if below else right.right) - right.left - 8
        screen.blit(small_font.render(_fitted(small_font, corner, room), True, DIM), (right.left, y + below // 2))
    y += small_font.get_linesize() + below + max(8, h // 64)
    if extra.get("mode") == "notes":
        _notes_view(renderer, screen, shown, pygame.Rect(right.left, y, right.width, right.bottom - y), fonts, h)
    elif extra.get("mode") == "plan":
        bottom = right.bottom
        if mode:
            status = _status_rect(_input_box(renderer, right, getattr(renderer, "_typing_frame", None)), right,
                                  small_font)
            _status_line(renderer, screen, mode, status, small_font, now)
            bottom = status.top - 6
        _plan(screen, shown, pygame.Rect(right.left, y, right.width, bottom - y), fonts, h)
    else:
        bar = pygame.Rect(right.left, y, right.width, small_font.get_linesize() + 12)
        pygame.draw.rect(screen, PICKED, bar, border_radius=max(4, h // 100))
        screen.blit(small_font.render(_fitted(small_font, shown.get("now", ""), bar.width - 16), True, AMBER),
                    (bar.left + 8, bar.top + 6))
        _talk(renderer, screen, shown, pygame.Rect(right.left, bar.bottom + 12, right.width,
                                                   right.bottom - bar.bottom - 12),
              small_font, getattr(renderer, "_typing_frame", None), mode, now)
    if button is not None and getattr(renderer, "brain_menu_open", False):
        _brain_menu(renderer, screen, button, small_font, h, mode)  # last, over the rest


def typing_span(w, h):
    """Where the typing box goes on this screen: under the conversation, not across the sidebar."""
    _side, right = sides(w, h)
    return right.left, right.right
