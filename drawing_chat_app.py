"""BMO's drawing chat window (roadmap #6, 2026-12-22; one shared canvas, and rooms named after people, since
2026-12-23): everyone in a room draws on the same canvas and sees the others' lines while they're drawn.

    .venv/bin/python drawing_chat_app.py                          (its menu entry) your name, then the rooms open now
    .venv/bin/python drawing_chat_app.py --serve                  open your own room at home straight away
    .venv/bin/python drawing_chat_app.py --relay ws://HOST:8765   join the room on another PC at home by its address
    .venv/bin/python drawing_chat_app.py --relay wss://NAME.workers.dev   the relay on the internet (chat_relay/)
    --name NAME                                                   instead of the name box

First it asks your name (last time's is filled in), then lists the rooms open now, at home and on the relay on the
internet joined before ("Finn's room, 2 people"), to join, or opens your own. A room is its oldest member's and has
their name; when they leave it's the next oldest's, and at home it moves to their PC with its picture; with nobody left
it's gone (the owner, 2026-12-23). In a room the left mouse button draws; the colors, sizes, Eraser and Undo are beside
the canvas. Ctrl+Z takes back your last line, Esc leaves the room (and in the list, closes). Nobody clears the canvas
for everyone; a full one takes off its oldest lines to make room. The chat itself (rules, relay, client) is
systems/drawing_chat.py.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEO_X11_WMCLASS", "drawing-chat")  # as its menu entry names it (systems/own_apps.py)
os.environ.setdefault("SDL_VIDEO_WAYLAND_WMCLASS", "drawing-chat")
# Real pixels on Windows, as his face has (app.py): else at 125% or 150% Windows stretched it, blurry (2026-12-24)
os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")

import pygame  # noqa: E402

from systems import drawing_chat as dc  # noqa: E402
from systems.quiet_failures import noted  # noqa: E402

BG, PANEL, EDGE, TEXT, DIM, ACCENT = (6, 20, 18), (12, 34, 31), (40, 90, 80), (215, 245, 235), (120, 160, 150), (108, 245, 206)
SIZES = (1, 2, 4, 8)
SIDE = 200             # the column beside the canvas
SEND_EVERY = 0.05      # seconds between the pieces of a line being drawn
NAME_FOR = 1.5         # seconds a friend's name stays by their pen after its last piece
LOOK_EVERY = 3.0       # seconds between looks for rooms while the list is up
FIND_EVERY = 1.5       # and while a room moves to its next oldest's PC,
FIND_FOR = 20.0        # for at most this long
NOT_IN = "Not in a room right now."
HINT = "Ctrl+Z takes back your last line. Esc leaves the room."


def layout(scale: int):
    """The canvas's place, and the window's size, for canvas pixels of scale x scale."""
    canvas = pygame.Rect(16, 60, dc.WIDTH * scale, dc.HEIGHT * scale)
    return canvas, (canvas.right + 20 + SIDE + 16, max(canvas.bottom + 44, 542))


def pick_scale() -> int:
    """Canvas pixels of 3x3 where the screen is tall enough, else 2x2; on Windows times its own scale, a whole number,
    while the window fits on the screen (2026-12-24)."""
    try:
        heights = [height for _, height in pygame.display.get_desktop_sizes()]
    except pygame.error:
        heights = []
    from systems.adapters import windows_display
    scale = windows_display.whole_scale(3 if heights and min(heights) >= 800 else 2)
    area = windows_display.work_area()
    while area and scale > 2 and any(side > room for side, room in zip(layout(scale)[1], area)):
        scale -= 1
    return scale


def paint(surface, line, scale: int = 1) -> None:
    """One line on a canvas whose pixels are scale x scale on the screen."""
    color, width, p = dc.PALETTE[line["c"]], max(1, line["s"] * scale), line["p"]
    points = [(p[i] * scale + scale // 2, p[i + 1] * scale + scale // 2) for i in range(0, len(p), 2)]
    if len(points) > 1:
        pygame.draw.lines(surface, color, False, points, width)
    for point in points:  # round ends and bends, and a dot for a single point
        pygame.draw.circle(surface, color, point, max(1, width // 2))


def _settings(path: Path) -> dict:
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def remembered_name(settings_path: Path) -> str:
    """The name given last time, for the name box."""
    return dc.given_name(_settings(settings_path).get("name")) or ""


def saved_internet_relay(settings_path: Path) -> str | None:
    """The internet relay this BMO joined before (its key is kept with it), or None."""
    settings = _settings(settings_path)
    relay = settings.get("relay")
    return relay if isinstance(relay, str) and relay.startswith("wss://") and settings.get("key") else None


def _key(base: str, settings_path: Path) -> str:
    """This BMO's key for the relay on the internet at base, asked for once and kept with the settings."""
    settings = _settings(settings_path)
    if settings.get("relay") != base or not settings.get("key"):
        request = urllib.request.Request("https://" + base[len("wss://"):] + "/key", data=b"", method="POST")
        with urllib.request.urlopen(request, timeout=15) as reply:
            settings = {**settings, "relay": base, "key": json.load(reply)["key"]}
        from systems import safe_files
        safe_files.write_json(settings_path, settings)
    return settings["key"]


def relay_url(base: str, room_id: str, settings_path: Path) -> str:
    """A room's address: at home, its relay's one room; on the internet, that room, with this BMO's key."""
    base = base.rstrip("/")
    if not base.startswith("wss://"):
        return f"{base}/room"
    return f"{base}/room/{room_id}?key={_key(base, settings_path)}"


def internet_rooms(base: str, settings_path: Path) -> list:
    """The rooms open now on the relay on the internet."""
    base = base.rstrip("/")
    with urllib.request.urlopen("https://" + base[len("wss://"):] + f"/rooms?key={_key(base, settings_path)}",
                                timeout=10) as reply:
        found = json.load(reply)
    rooms = []
    for room in found.get("rooms") or [] if isinstance(found, dict) else []:
        room_id = dc.clean_id(room.get("id")) if isinstance(room, dict) else None
        if room_id and type(room.get("people")) is int:
            rooms.append({"id": room_id, "room": dc.clean_room(room.get("room")), "people": room["people"],
                          "url": None, "where": "internet"})
    return rooms


FIREWALL_NOTE = ("Windows will ask if Python may use the network. Allow it so other PCs at home can join, then click "
                 "Open my own room again.")

class Places:
    """Where rooms are, for the window: at home (BMOs answering on the home network) and on the relay on the internet
    this BMO has joined before. look() searches in the background, open() and take_over() make a room, client() joins
    one; everything that touches the network goes through here."""

    def __init__(self, settings: Path, internet: str | None = None, *, ask_port: int = dc.HOME_PORT,
                 to: str = "<broadcast>", host: str = "0.0.0.0", relay_ports=(dc.HOME_PORT, 0)):
        self.settings, self.internet = Path(settings), internet.rstrip("/") if internet else None
        self.ask_port, self.to, self.host, self.relay_ports = ask_port, to, host, relay_ports

    def remember_name(self, name: str) -> None:
        from systems import safe_files
        try:
            safe_files.write_json(self.settings, {**_settings(self.settings), "name": name})
        except OSError:
            noted("drawing_chat_app.remember_name")

    def asked_by_the_firewall(self) -> bool:
        """A room was opened on this PC before, so Windows has asked its firewall question already."""
        return bool(_settings(self.settings).get("firewall_asked"))

    def remember_firewall_asked(self) -> None:
        from systems import safe_files
        try:
            safe_files.write_json(self.settings, {**_settings(self.settings), "firewall_asked": True})
        except OSError:
            noted("drawing_chat_app.remember_firewall_asked")

    def look(self, on_found) -> None:
        """on_found(rooms), from its own thread: the rooms at home and on the internet (None: no network to ask)."""
        def run():
            rooms = dc.find_rooms_at_home(self.ask_port, to=self.to)
            if self.internet:
                try:
                    rooms = (rooms or []) + internet_rooms(self.internet, self.settings)
                except Exception:   # the relay on the internet away: the rooms at home still
                    noted("drawing_chat_app.look")
            on_found(rooms)
        threading.Thread(target=run, name="bemo-drawing-look", daemon=True).start()

    def _at_home(self, room_id=None, lines=(), rank=(), unclaimed=()):
        for port in self.relay_ports:   # the first room on a PC gets the usual port, so --relay finds it
            relay = dc.LocalRelay(self.host, port, room_id=room_id, lines=lines, rank=rank, unclaimed=unclaimed)
            try:
                relay.start()
            except OSError:
                continue
            relay.answer_home(self.ask_port, "" if self.host == "0.0.0.0" else self.host)
            return {"id": relay.room_id, "room": "", "url": f"ws://127.0.0.1:{relay.port}/room", "where": "home"}, relay
        raise OSError("no port for a room")

    def open(self):
        """A new room of this BMO's: on the relay on the internet when it has joined one, else at home on this PC.
        (the place, its LocalRelay or None)"""
        if self.internet:
            return {"id": uuid.uuid4().hex[:12], "room": "", "url": None, "where": "internet"}, None
        return self._at_home()

    def take_over(self, room_id: str, lines, rank, unclaimed):
        """A room at home whose oldest member left, opened again on this PC with this BMO's copy of its canvas."""
        return self._at_home(room_id, lines, rank, unclaimed)

    def client(self, place, name, token, me, mine, on_message):
        if place["where"] == "home":
            url = place["url"]
        else:
            def url():
                return relay_url(self.internet, place["id"], self.settings)
        client = dc.Client(url, name, on_message, token=token, me=me, mine=mine)
        client.start()
        return client


def wrapped(text: str, font, width: int, most: int = 2) -> list[str]:
    """text in lines of at most width pixels, at most `most` of them."""
    lines = [""]
    for word in text.split():
        joined = f"{lines[-1]} {word}".strip()
        if font.size(joined)[0] <= width or not lines[-1]:
            lines[-1] = joined
        elif len(lines) < most:
            lines.append(word)
        else:
            break
    return lines


def people_count(people: int) -> str:
    return "1 person" if people == 1 else f"{people} people"


class DrawingChat:
    """The chat window: the name first, then the rooms open now (join one, or open your own), then the room's canvas:
    its finished lines (in the relay's order) on paper, with the lines being drawn on top, this BMO's own among them
    until the relay sends them back finished."""

    def __init__(self, places, typed: str = "", scale: int = 2, clock=time.monotonic, ask_name: bool = True):
        self.places, self.clock = places, clock
        self.scale, (self.canvas, self.window_size) = scale, layout(scale)
        self.inbox = queue.Queue()
        self.paper = pygame.Surface(self.canvas.size)
        self.token, self.me = uuid.uuid4().hex, uuid.uuid4().hex[:8]    # this window's own, in every room
        self.typed, self.name = typed, None if ask_name else dc.given_name(typed)
        self.windows, self._firewall_noted = os.name == "nt", False
        self.view, self.status, self.then = ("lobby" if self.name else "name"), "", None
        self.rooms, self.next_look, self.looking = None, 0.0, False
        self.place, self.relay, self.client = None, None, None           # the room it's in, and its relay if it runs it
        self.lines, self.wet, self.seen, self.dirty = [], {}, {}, False  # wet: id -> a line being drawn
        self.mine, self.started, self.taking_back = [], {}, set()       # this BMO's lines, for Undo (started: in order)
        self.pen, self.unsent, self.sent_at = None, [], 0.0              # pen: the id of the line it's drawing
        self.color, self.size, self.erasing = 1, 2, False
        self.people, self.room_name, self.joined = [], "", False
        self.generation, self.retry_at, self.tries = 0, None, 0
        self.heir, self.rank, self.finding = None, [], None              # a room moving to its next oldest's PC
        self.buttons, self.font, self.small, self.big = [], None, None, None
        self._repaint()
        if self.view == "lobby":
            self._look()
        else:
            pygame.key.start_text_input()

    # --- the name, and the rooms open now ---------------------------------------------------------------------

    def name_given(self) -> None:
        name = dc.given_name(self.typed)
        if name is None:
            self.status = "Type your name first."
            return
        self.name, self.typed, self.status = name, name, ""
        pygame.key.stop_text_input()
        self.places.remember_name(name)
        if self.then:
            self.go()
        else:
            self.to_lobby()

    def go(self) -> None:
        """Straight on to what the command line asked for: a room of its own, or one by its address."""
        then, self.then = self.then, None
        if then == "open":
            self.open_room()
        elif then:
            self.join(then)

    def to_lobby(self, status: str = "") -> None:
        self.view, self.status, self.rooms = "lobby", status, None
        self._look()

    def _look(self) -> None:
        self.looking, self.next_look = True, self.clock() + (LOOK_EVERY if self.view == "lobby" else FIND_EVERY)
        generation = self.generation
        self.places.look(lambda rooms: self.inbox.put(("found", generation, rooms)))

    def _found(self, rooms) -> None:
        self.looking = False
        if self.view == "lobby":
            self.rooms = rooms or []
        elif self.view == "room" and self.finding is not None:
            self._found_moving(rooms)

    def join(self, place) -> None:
        self._enter(place, None)

    def open_room(self) -> None:
        # The first room opened on Windows brings Windows' own firewall question (the Windows test, 2026-12-25): said
        # first, and the next click opens the room
        windows = self.windows
        if windows and not self._firewall_noted and not getattr(self.places, "asked_by_the_firewall", lambda: True)():
            self._firewall_noted = True
            self.status = FIREWALL_NOTE
            return
        try:
            place, relay = self.places.open()
        except OSError:
            noted("drawing_chat_app.open_room")
            self.status = "A room couldn't be opened on this PC."
            return
        if windows:
            getattr(self.places, "remember_firewall_asked", lambda: None)()
        self._enter(place, relay)

    # --- in a room --------------------------------------------------------------------------------------------

    def _enter(self, place, relay, moving: bool = False) -> None:
        self.view, self.place, self.relay = "room", dict(place), relay
        if not moving:
            self.started, self.people = {}, []
            self.room_name = dc.clean_room(place.get("room"))
            self.status = f"Joining {self.room_name}..." if self.room_name else "Joining..."
        self.heir, self.finding, self.retry_at, self.tries = None, None, None, 0
        self.looking = False   # a look from before answers to a generation that's gone
        self._fresh()
        self._connect()

    def _connect(self) -> None:
        self.generation += 1
        generation = self.generation
        self.client = self.places.client(self.place, self.name, self.token, self.me, list(self.started),
                                         lambda message: self.inbox.put(("relay", generation, message)))

    def leave(self, status: str = "") -> None:
        """Out of the room, back to the list. A room this BMO runs goes to the next oldest, or with nobody left, it's
        gone."""
        self._out()
        self.to_lobby(status)

    def close(self) -> None:
        if self.view == "room":
            self._out()

    def _out(self) -> None:
        self.end_line()
        self.generation += 1     # what the room says from now on is from before
        self.looking = False
        relay, client, self.relay, self.client, self.place = self.relay, self.client, None, None, None
        if relay is not None:
            relay.hand_off(self.me)
        if client is not None:
            client.close()

    def _repaint(self) -> None:
        self.paper.fill(dc.PALETTE[0])
        for line in self.lines:
            paint(self.paper, line, self.scale)
        self.dirty = False

    def _fresh(self) -> None:
        """An empty canvas, until the relay sends the room's."""
        self.lines, self.wet, self.seen, self.taking_back, self.mine = [], {}, {}, set(), []
        self.pen, self.unsent, self.joined = None, [], False
        self._repaint()

    # --- what the relay sends -------------------------------------------------------------------------------

    def take_in(self) -> None:
        while True:
            try:
                kind, generation, payload = self.inbox.get_nowait()
            except queue.Empty:
                break
            if generation != self.generation:   # from a room or a connection before
                continue
            if kind == "found":
                self._found(payload)
            elif self.view == "room":
                self._take(payload)
        if self.dirty:   # lines taken off: the paper again once, however many went
            self._repaint()

    def _take(self, message) -> None:
        kind = message.get("t")
        if kind == "welcome":
            self.place["id"] = dc.clean_id(message.get("id")) or self.place["id"]
            self.me = dc.clean_id(message.get("you")) or self.me
            self._fresh()
            self.joined, self.tries = True, 0
            if self.status.startswith("Joining"):
                self.status = ""
        elif kind == "people":
            self._people(message)
        elif kind in ("ink", "done"):
            line = dc.clean_drawn(message)
            if line is not None:
                self._drawn(kind, line)
        elif kind in ("undo", "gone"):   # taken back, or the oldest off a full canvas (or yours that never got there)
            self._take_back(message.get("id"))
        elif kind == "moving":           # its oldest member is leaving: who runs the room next
            self.heir = dc.clean_id(message.get("to"))
            self.rank = [p.get("id") for p in message.get("people") or [] if isinstance(p, dict) and dc.clean_id(p.get("id"))]
        elif kind == "error":
            why = str(message.get("why") or "no")
            if why == "the room is full":
                self.leave("That room is full.")
                return
            self.status = f"The relay said: {why}."
            self.taking_back.discard(message.get("id"))
            if message.get("id") is not None and message.get("id") == self.pen:
                self.end_line()   # it can't go on: what got there comes back finished, or is gone
        elif kind == "closed":
            self._lost()

    def _people(self, message) -> None:
        people = [{"id": dc.clean_id(p.get("id")) or "", "name": dc.clean_name(p.get("name"))}
                  for p in message.get("people") or [] if isinstance(p, dict)]
        before = self.people[0] if self.people else None
        self.people, self.room_name = people, dc.clean_room(message.get("room")) or self.room_name
        if before and people and all(p["id"] != before["id"] for p in people):   # the oldest left: the next one's
            self.status = (f"{before['name']} left, so it's your room now." if people[0]["id"] == self.me else
                           f"{before['name']} left, so it's {self.room_name} now.")

    def _drawn(self, kind, line) -> None:
        if kind == "done":
            self.wet.pop(line["id"], None)
            self.seen.pop(line["id"], None)
            if line["id"] == self.pen:   # finished by the relay while still being drawn here
                self.pen, self.unsent = None, []
            self.lines.append(line)
            paint(self.paper, line, self.scale)
            if line["id"] in self.started:
                self.mine.append(line["id"])
        elif line["id"] != self.pen:   # a friend's line growing
            wet = self.wet.get(line["id"])
            if wet is None:
                self.wet[line["id"]] = line
            else:
                wet["p"] += line["p"]
            self.seen[line["id"]] = self.clock()

    def _take_back(self, line_id) -> None:
        self.taking_back.discard(line_id)
        self.wet.pop(line_id, None)
        self.seen.pop(line_id, None)
        if line_id in self.mine:
            self.mine.remove(line_id)
        kept = [line for line in self.lines if line["id"] != line_id]
        if len(kept) != len(self.lines):
            self.lines, self.dirty = kept, True

    def _lost(self) -> None:
        self.joined, self.pen, self.unsent, self.wet, self.seen = False, None, [], {}, {}
        if self.place["where"] == "home":
            self._move()
            return
        # the relay on the internet: the room's still there; joining again, less often each time
        self.tries += 1
        wait = min(30, 5 * 2 ** (self.tries - 1))
        self.retry_at = self.clock() + wait
        self.status = f"No relay: it's away or the address is wrong. Trying again in {wait} seconds."

    def _move(self) -> None:
        """The room's relay at home went with its PC's chat. The next oldest opens the room on its own PC (told by
        "moving"; when the oldest went without a word, the one after it), and the others find it there."""
        said = self.heir is not None
        if said:
            heir, rank = self.heir, self.rank or [p["id"] for p in self.people]
        else:   # the oldest ran it
            rank = [p["id"] for p in self.people[1:]]
            heir = rank[0] if rank else None
        self.heir, self.rank = None, rank
        if heir is None:
            self.leave("That room has closed.")
        elif heir == self.me and said:
            self._take_over()
        else:   # the next oldest looks first in case only this PC lost the network; the others find it
            self.finding = {"heir": heir, "until": self.clock() + FIND_FOR}
            self.next_look = 0.0

    def _found_moving(self, rooms) -> None:
        found = next((r for r in rooms or [] if r["id"] == self.place["id"] and r["where"] == "home"), None)
        if found is not None:
            self._enter({**found, "room": self.room_name}, None, moving=True)
        elif self.finding["heir"] == self.me and rooms is not None:   # it's nowhere else: this BMO's to open
            self.finding = None
            self._take_over()
        elif self.clock() >= self.finding["until"]:
            self.finding = None
            self.leave("That room has closed.")

    def _take_over(self) -> None:
        """This BMO is the room's oldest now: the room on this PC, with its copy of the canvas. Its own lines stay its
        own; the others' are theirs again when their BMOs come back and say which they are."""
        mine = set(self.mine)
        lines = [{**line, "owner": self.token if line["id"] in mine else uuid.uuid4().hex} for line in self.lines]
        try:
            place, relay = self.places.take_over(self.place["id"], lines, self.rank,
                                                 [line["id"] for line in self.lines if line["id"] not in mine])
        except OSError:
            noted("drawing_chat_app.take_over")
            self.leave("That room has closed.")
            return
        self._enter({**place, "room": self.room_name}, relay, moving=True)

    def tick(self) -> None:
        now = self.clock()
        if not self.looking and now >= self.next_look and (self.view == "lobby" or (
                self.view == "room" and self.finding is not None)):
            self._look()
        if self.view != "room":
            return
        if self.retry_at is not None and now >= self.retry_at:
            self.retry_at, self.status = None, f"Joining {self.room_name}..." if self.room_name else "Joining..."
            self._connect()
        if self.pen is not None and self.unsent and now - self.sent_at >= SEND_EVERY:
            self._send_ink()

    # --- drawing --------------------------------------------------------------------------------------------

    def to_canvas(self, pos):
        return (min(dc.WIDTH - 1, max(0, (pos[0] - self.canvas.left) // self.scale)),
                min(dc.HEIGHT - 1, max(0, (pos[1] - self.canvas.top) // self.scale)))

    def pen_down(self, pos) -> None:
        if not self.joined:
            self.status = NOT_IN
        else:   # a full canvas is the relay's to make room on
            self._start_line(list(self.to_canvas(pos)))

    def _start_line(self, point) -> None:
        self.pen = uuid.uuid4().hex[:12]
        self.started[self.pen] = True
        self.wet[self.pen] = {"id": self.pen, "by": self.name, "c": 0 if self.erasing else self.color, "s": self.size,
                              "p": list(point)}
        self.unsent = list(point)
        self._send_ink()   # a dot shows at once

    def pen_to(self, pos) -> None:
        line = self.wet.get(self.pen)
        point = list(self.to_canvas(pos))
        if line is None or line["p"][-2:] == point:
            return
        if len(line["p"]) // 2 >= dc.MAX_LINE:   # long enough: on with a new line from where it got to
            last = line["p"][-2:]
            self.end_line()
            self._start_line(last)
            line = self.wet[self.pen]
        line["p"] += point
        self.unsent += point

    def _send_ink(self) -> None:
        line = self.wet.get(self.pen)
        if line is None:
            self.unsent = []
            return
        while self.unsent:
            piece, self.unsent = self.unsent[:2 * dc.MAX_PIECE], self.unsent[2 * dc.MAX_PIECE:]
            self.client.send({"t": "ink", "id": self.pen, "c": line["c"], "s": line["s"], "p": piece})
        self.sent_at = self.clock()

    def end_line(self) -> None:
        if self.pen is None:
            return
        if self.unsent:
            self._send_ink()
        if self.client is not None:
            self.client.send({"t": "end", "id": self.pen})
        self.pen = None

    def undo(self) -> None:
        present = {line["id"] for line in self.lines}
        mine = [line_id for line_id in self.mine if line_id in present and line_id not in self.taking_back]
        if not mine:
            self.status = "Nothing of yours to take back."
        elif self.client.send({"t": "undo", "id": mine[-1]}):
            self.taking_back.add(mine[-1])
        else:
            self.status = NOT_IN

    def handle(self, event) -> bool:
        if event.type == pygame.QUIT:
            return False
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for rect, action, _ in self.buttons:
                if rect.collidepoint(event.pos):
                    action()
                    return True
        if self.view == "name":
            if event.type == pygame.TEXTINPUT:
                self.typed = (self.typed + event.text)[:16]
            elif event.type == pygame.KEYDOWN and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.name_given()
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_BACKSPACE:
                self.typed = self.typed[:-1]
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return False
            return True
        if self.view == "lobby":
            return not (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE)
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_z and event.mod & pygame.KMOD_CTRL:
                self.undo()
            elif event.key == pygame.K_ESCAPE:
                self.leave()
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.canvas.collidepoint(event.pos):
                self.pen_down(event.pos)
        elif event.type == pygame.MOUSEMOTION and self.pen is not None:
            if event.buttons[0]:
                self.pen_to(event.pos)
            else:
                self.end_line()   # let go outside the window
        elif (event.type == pygame.MOUSEBUTTONUP and event.button == 1) or event.type == pygame.WINDOWFOCUSLOST:
            self.end_line()
        return True

    # --- the window -----------------------------------------------------------------------------------------

    def _button(self, screen, rect, label, action, on=False, color=None, tag=None):
        rect = pygame.Rect(rect)
        pygame.draw.rect(screen, color or ((24, 70, 62) if on else PANEL), rect, border_radius=6)
        pygame.draw.rect(screen, ACCENT if on else EDGE, rect, width=3 if on else 1, border_radius=6)
        if label:
            words = self.font.render(label, True, TEXT)
            screen.blit(words, words.get_rect(center=rect.center))
        self.buttons.append((rect, action, tag or label))

    def _status(self, screen, x, right) -> None:
        for i, words in enumerate(wrapped(self.status, self.small, right - x)):
            screen.blit(self.small.render(words, True, DIM), (x, 16 + i * 16))

    def draw(self, screen) -> None:
        if self.font is None:
            # 20, not 22: pygame's own font leaves a gap after a "w" at 21 to 24 ("Open my ow n room", 2026-12-24)
            self.font, self.small = pygame.font.Font(None, 20), pygame.font.Font(None, 19)
            self.big = pygame.font.Font(None, 32)
        self.buttons = []
        screen.fill(BG)
        if self.view == "name":
            self._draw_name(screen)
        elif self.view == "lobby":
            self._draw_lobby(screen)
        else:
            self._draw_room(screen)

    def _draw_name(self, screen) -> None:
        width, height = screen.get_size()
        words = self.big.render("What's your name?", True, ACCENT)
        screen.blit(words, words.get_rect(midbottom=(width // 2, height // 2 - 50)))
        box = pygame.Rect(0, 0, 360, 48)
        box.center = (width // 2, height // 2)
        pygame.draw.rect(screen, PANEL, box, border_radius=6)
        pygame.draw.rect(screen, ACCENT, box, width=2, border_radius=6)
        caret = "|" if int(self.clock() * 2) % 2 else ""
        typed = self.big.render(self.typed + caret, True, TEXT)
        screen.blit(typed, typed.get_rect(midleft=(box.left + 14, box.centery)))
        hint = self.small.render(self.status or "Everyone in your room sees it.", True, DIM)
        screen.blit(hint, hint.get_rect(midtop=(width // 2, box.bottom + 12)))
        self._button(screen, (width // 2 - 60, box.bottom + 44, 120, 38), "OK", self.name_given)

    def _draw_lobby(self, screen) -> None:
        width, height = screen.get_size()
        screen.blit(self.big.render("Rooms open now", True, ACCENT), (16, 14))
        self._status(screen, 260, width - 16)
        y, rows = 64, max(1, (height - 150) // 60)
        if self.rooms is None:
            screen.blit(self.font.render("Looking for rooms...", True, DIM), (16, y))
        elif not self.rooms:
            screen.blit(self.font.render("No rooms open right now.", True, DIM), (16, y))
        for room in (self.rooms or [])[:rows]:
            row = pygame.Rect(16, y, width - 32, 52)
            pygame.draw.rect(screen, PANEL, row, border_radius=6)
            screen.blit(self.font.render(room["room"] or "A room", True, TEXT), (row.left + 14, row.top + 9))
            screen.blit(self.small.render(people_count(room["people"]), True, DIM), (row.left + 14, row.top + 30))
            self._button(screen, (row.right - 110, row.top + 8, 96, 36), "Join", lambda r=room: self.join(r),
                         tag=f"join {room['id']}")
            y += 60
        if len(self.rooms or []) > rows:
            screen.blit(self.small.render(f"and {len(self.rooms) - rows} more", True, DIM), (16, y))
        self._button(screen, (16, height - 62, 220, 44), "Open my own room", self.open_room)
        hint = self.small.render("Esc closes.", True, DIM)
        screen.blit(hint, hint.get_rect(bottomright=(width - 16, height - 26)))

    def _draw_room(self, screen) -> None:
        title = self.big.render(self.room_name or "Joining...", True, ACCENT)
        screen.blit(title, (16, 16))
        self._status(screen, 16 + title.get_width() + 20, screen.get_width() - 16 - 110 - 16)
        self._button(screen, (screen.get_width() - 16 - 110, 12, 110, 36), "Leave", self.leave)
        # the canvas: the finished lines, and on top the ones being drawn
        picture = self.paper.copy()
        for line in self.wet.values():
            paint(picture, line, self.scale)
        screen.blit(picture, self.canvas)
        pygame.draw.rect(screen, EDGE, self.canvas.inflate(4, 4), width=2)
        self._name_tags(screen)
        screen.blit(self.small.render(HINT, True, DIM), (16, self.canvas.bottom + 14))
        # beside it: who's here (the oldest first: the room is theirs), colors, sizes, and the rest
        x, y = self.canvas.right + 20, self.canvas.top
        screen.blit(self.font.render("In the room", True, DIM), (x, y))
        for i, person in enumerate(self.people[:8]):
            name = f"{person['name']} (you)" if person["id"] == self.me else person["name"]
            screen.blit(self.font.render(name, True, TEXT), (x, y + 24 + i * 22))
        if len(self.people) > 8:
            screen.blit(self.font.render(f"and {len(self.people) - 8} more", True, DIM), (x, y + 24 + 8 * 22))
        y += 24 + 9 * 22 + 8
        for i, color in enumerate(dc.PALETTE):
            self._button(screen, (x + i % 4 * 52, y + i // 4 * 52, 44, 44), "", lambda c=i: self._pick(c),
                         on=not self.erasing and i == self.color, color=color, tag=f"color {i}")
        y += 2 * 52 + 8
        for i, size in enumerate(SIZES):
            self._button(screen, (x + i * 52, y, 44, 34), str(size), lambda s=size: setattr(self, "size", s),
                         on=size == self.size)
        y += 46
        self._button(screen, (x, y, SIDE, 34), "Eraser", lambda: setattr(self, "erasing", not self.erasing),
                     on=self.erasing)
        self._button(screen, (x, y + 44, SIDE, 34), "Undo (Ctrl+Z)", self.undo)

    def _name_tags(self, screen) -> None:
        """A friend's name by their pen while they draw."""
        scale, now = self.scale, self.clock()
        for line_id, when in self.seen.items():
            line = self.wet.get(line_id)
            if line is None or now - when > NAME_FOR:
                continue
            x, y = line["p"][-2:]
            words = self.small.render(line["by"], True, TEXT)
            box = words.get_rect(bottomleft=(self.canvas.left + x * scale + 10, self.canvas.top + y * scale - 6))
            box = box.inflate(10, 6).clamp(self.canvas)
            pygame.draw.rect(screen, PANEL, box, border_radius=4)
            screen.blit(words, words.get_rect(center=box.center))

    def _pick(self, color):
        self.color, self.erasing = color, False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BMO's drawing chat")
    parser.add_argument("--relay", help="ws://HOST:PORT for a room at home, wss://NAME.workers.dev for the internet's")
    parser.add_argument("--serve", action="store_true", help="open your own room at home straight away")
    parser.add_argument("--name", help="your name, instead of the name box")
    args = parser.parse_args(argv)
    if not dc.available():
        print("The drawing chat needs the websockets package (it comes with BMO's coding extras).", file=sys.stderr)
        return 2
    import config
    settings = Path(config.DATA_ROOT) / "drawing-chat.json"
    internet = args.relay if args.relay and args.relay.startswith("wss://") else saved_internet_relay(settings)
    places = Places(settings, None if args.serve else internet)
    pygame.init()
    pygame.display.set_caption("BMO Drawing Chat")
    chat = DrawingChat(places, args.name or remembered_name(settings), pick_scale(), ask_name=not args.name)
    if args.serve:
        chat.then = "open"
    elif args.relay and not args.relay.startswith("wss://"):
        chat.then = {"id": "", "room": "", "url": args.relay.rstrip("/") + "/room", "where": "home"}
    if chat.then and chat.view != "name":
        chat.go()
    screen = pygame.display.set_mode(chat.window_size)
    clock = pygame.time.Clock()
    try:
        while True:
            for event in pygame.event.get():
                if not chat.handle(event):
                    return 0
            chat.tick()
            chat.take_in()
            chat.draw(screen)
            pygame.display.flip()
            clock.tick(60)
    finally:
        chat.close()
        pygame.quit()


if __name__ == "__main__":
    from systems import own_apps
    raise SystemExit(main() if own_apps.one_copy(own_apps.DRAWING_CHAT) else 0)  # one chat at a time
