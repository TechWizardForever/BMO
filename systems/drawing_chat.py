"""BMO's drawing chat (roadmap #6, 2026-12-22; one shared canvas, and rooms named after people, since 2026-12-23):
friends' BMOs draw together on one 256x192 canvas through a small relay, each seeing the others' lines while they're
drawn.

A room is its oldest member's: it's "Henry's room" after the one who opened it, and when they leave it's handed to the
next oldest and takes their name; when nobody's left it's deleted (the owner, 2026-12-23). Who's in it goes to
everyone as "people", the oldest first, with the room's name. The chat window asks your name, then lists the rooms open
now to join, or opens your own.

A line goes out in pieces while it's drawn ("ink", 20 a second) and is finished when the pen lifts ("end"). The relay
keeps the room's canvas: its finished lines in the order they were finished, and the lines being drawn. A finished
line goes back to everyone, its drawer too, as "done" with all its points, so every canvas has the same lines in the
same order, and one who joins late is sent the whole canvas the same way. "undo" takes back one of your own finished
lines. Nobody can clear the canvas for everyone (the owner's call); when it's full, its oldest lines come off a few at
a time to make room ("gone", to everyone).

The rules are Room's, here and in chat_relay/protocol.js for the relay on the internet (chat_relay/worker.js on
Cloudflare); change both together (tests/test_drawing_chat.py makes the same moves in both and compares what they
send). At home a room's relay (LocalRelay) runs in its oldest member's chat window: when that one leaves, the next
oldest's window opens the room on its own PC with its copy of the canvas, and the others find it there by asking the
home network (find_rooms_at_home).

The WebSocket library (websockets) is in BMO's own package list since 2026-12-23 (it came with the coding extras
before); without it the chat says so.
"""
from __future__ import annotations

import json
import re
import socket as sockets
import threading
import time
import uuid

from systems.quiet_failures import noted

WIDTH, HEIGHT = 256, 192
# paper (also the eraser), ink, BMO's teal, red, yellow, green, blue, pink
PALETTE = ((255, 255, 255), (20, 20, 20), (63, 191, 174), (232, 65, 75), (245, 211, 58), (76, 192, 101),
           (63, 127, 224), (240, 120, 180))
MAX_PIECE = 200          # points in one piece of ink
MAX_LINE = 2000          # points in one line
MAX_LINES = 2000         # lines on one canvas, finished or being drawn
MAX_POINTS = 60000       # points on one canvas
MAX_PEOPLE = 16          # in one room
MAX_BYTES = 8 * 1024     # one message to the relay
FROM_RELAY = 64 * 1024   # one message from it: a finished line of MAX_LINE points is about 16 KB
# A full canvas takes off its oldest lines until what's coming fits with this much to spare, so it's a few lines every
# so often that come off, not one with every piece
SPARE_POINTS, SPARE_LINES = 200, 10
# Each BMO's budgets: so many at once, then so many a second. A BMO sends 20 pieces a second while drawing.
BUDGETS = {"ink": (60, 30), "line": (30, 3), "undo": (10, 2)}
ALL, OTHERS, ME = "all", "others", "me"   # who a message from the room goes to
HOME_PORT = 8765         # a room's relay at home when it's free (else any port), and (UDP) where BMOs at home ask
OWN_LINES = 200          # a BMO's own lines it tells a room's new relay about after a hand-off, the newest
ASK = b'{"bmo": "drawing-chat?"}'
_NOT_NAME = re.compile(r"[^\w .-]", re.UNICODE)
_NOT_ROOM = re.compile(r"[^\w .'-]", re.UNICODE)
_ID = re.compile(r"[A-Za-z0-9_-]{1,24}")
_TOKEN = re.compile(r"[A-Za-z0-9]{16,64}")


def available() -> bool:
    try:
        import websockets.sync.client  # noqa: F401
    except ImportError:
        return False
    return True


def clean_name(name) -> str:
    text = _NOT_NAME.sub("", str(name or "")).strip()[:16]
    return text or "BMO friend"


def given_name(typed) -> str | None:
    """A name as typed in the chat's name box, cleaned, or None when nothing's left of it."""
    text = _NOT_NAME.sub("", str(typed or "")).strip()[:16]
    return text or None


def clean_room(name) -> str:
    """A room's name as it may be shown ("Henry's room")."""
    return _NOT_ROOM.sub("", str(name or "")).strip()[:30]


def clean_id(value) -> str | None:
    """A line's id (the BMO drawing it makes it up), or None."""
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def clean_token(value) -> str | None:
    """A BMO's own secret for knowing which finished lines are its own, or None."""
    return value if isinstance(value, str) and _TOKEN.fullmatch(value) else None


def _clean(message, most: int) -> dict | None:
    """A line's id, color, size and points, when they keep to the rules: on the canvas, in the palette, sizes 1 to 8,
    whole numbers, 1 to `most` points."""
    if not isinstance(message, dict):
        return None
    line_id, color, size, p = clean_id(message.get("id")), message.get("c"), message.get("s"), message.get("p")
    if line_id is None or type(color) is not int or type(size) is not int or not isinstance(p, list):
        return None
    if not 0 <= color < len(PALETTE) or not 1 <= size <= 8 or not 2 <= len(p) <= 2 * most or len(p) % 2:
        return None
    if not all(type(v) is int for v in p) or not all(0 <= x < WIDTH for x in p[::2]) or \
            not all(0 <= y < HEIGHT for y in p[1::2]):
        return None
    return {"id": line_id, "c": color, "s": size, "p": list(p)}


def clean_ink(message) -> dict | None:
    """A piece of a line as it may go to the relay, or None when it breaks a rule."""
    kept = _clean(message, MAX_PIECE) if isinstance(message, dict) and message.get("t") == "ink" else None
    return {"t": "ink", **kept} if kept else None


def clean_drawn(message) -> dict | None:
    """A line or piece of one from the relay ("ink" or "done"), with who drew it, or None when it breaks a rule."""
    kept = _clean(message, MAX_LINE) if isinstance(message, dict) and message.get("t") in ("ink", "done") else None
    return {**kept, "by": clean_name(message.get("by"))} if kept else None


def _error(why: str, line_id=None) -> dict:
    return {"t": "error", "why": why, "id": line_id} if line_id else {"t": "error", "why": why}


def _done(line: dict) -> dict:
    return {"t": "done", "id": line["id"], "by": line["by"], "c": line["c"], "s": line["s"], "p": list(line["p"])}


class Budget:
    """So many at once, then so many a second (a token bucket): one BMO's pieces of ink, new lines or undos."""

    def __init__(self, size: float, per_second: float):
        self.size, self.per_second, self.left, self.then = size, per_second, float(size), None

    def take(self, now: float) -> bool:
        if self.then is not None:
            self.left = min(self.size, self.left + max(0.0, now - self.then) * self.per_second)
        self.then = now
        if self.left < 1:
            return False
        self.left -= 1
        return True


class Room:
    """One room as the relay keeps it: who's in it, the oldest first (the room is theirs and has their name), its canvas,
    and the rules. Each move gives what to send, as (to, message) pairs: to ALL (everyone in the room), OTHERS (all but
    the mover) or ME (the mover). A member is a dict: id (its BMO's own, shown to the others); name; token (whose
    finished lines are whose; a BMO keeps its own while its chat is open); conn (this connection: whose lines being
    drawn); key (whose budgets: the relay key on the internet, the connection at home); seq (when it came in, given here
    when the relay hasn't). rank: the members' ids from before a hand-off, oldest first, so they keep their places.
    now is in seconds."""

    def __init__(self, room_id: str = "", lines=(), rank=()):
        self.id, self.lines, self.wet, self.budgets, self.points = room_id, [], {}, {}, 0   # wet: id -> being drawn
        self.members, self.seq = [], 0
        self.rank = {member_id: i for i, member_id in enumerate(rank)}
        seen = set()
        for line in lines if isinstance(lines, (list, tuple)) else ():   # finished lines kept from before
            kept = _clean(line, MAX_LINE)
            if kept is None or clean_token(line.get("owner")) is None or kept["id"] in seen or \
                    len(self.lines) >= MAX_LINES or self.points + len(kept["p"]) // 2 > MAX_POINTS:
                continue
            seen.add(kept["id"])
            self.lines.append({**kept, "by": clean_name(line.get("by")), "owner": line["owner"]})
            self.points += len(kept["p"]) // 2

    @property
    def name(self) -> str:
        return f"{self.members[0]['name']}'s room" if self.members else ""

    def people(self) -> dict:
        return {"t": "people", "room": self.name, "people": [{"id": m["id"], "name": m["name"]} for m in self.members]}

    def _place(self, member) -> tuple:
        return (self.rank.get(member["id"], len(self.rank)), member["seq"])

    def join(self, member) -> list:
        """A BMO coming in, in its place by when it came (or by its place before a hand-off): it's told the room's id,
        its own, and the whole canvas, and everyone who's here now."""
        if "seq" not in member:
            self.seq += 1
            member["seq"] = self.seq
        place = self._place(member)
        at = next((i for i, m in enumerate(self.members) if self._place(m) > place), len(self.members))
        self.members.insert(at, member)
        return [(ME, {"t": "welcome", "id": self.id, "you": member["id"]}), (ALL, self.people())] + \
            [(ME, line) for line in self.replay()]

    def _finished(self, line_id):
        return next((line for line in self.lines if line["id"] == line_id), None)

    def _spend(self, member, kind: str, now: float) -> bool:
        budgets = self.budgets.setdefault(member["key"], {})
        if kind not in budgets:
            budgets[kind] = Budget(*BUDGETS[kind])
        return budgets[kind].take(now)

    def _finish(self, line) -> list:
        del self.wet[line["id"]]
        self.lines.append({k: line[k] for k in ("id", "by", "c", "s", "p", "owner")})
        return [(ALL, _done(line))]

    def _make_room(self, points: int, lines: int) -> list:
        """When points and lines more don't fit, the oldest finished lines come off for everyone until they do, with
        SPARE_POINTS and SPARE_LINES to spare."""
        if self.points + points <= MAX_POINTS and len(self.lines) + len(self.wet) + lines <= MAX_LINES:
            return []
        sends = []
        while self.lines and (self.points + points + SPARE_POINTS > MAX_POINTS or
                              len(self.lines) + len(self.wet) + lines + SPARE_LINES > MAX_LINES):
            oldest = self.lines.pop(0)
            self.points -= len(oldest["p"]) // 2
            sends.append((ALL, {"t": "gone", "id": oldest["id"]}))
        return sends

    def handle(self, member, message, now: float) -> list:
        kind = message.get("t") if isinstance(message, dict) else None
        if kind == "ink":
            return self._ink(member, message, now)
        line_id = clean_id(message.get("id")) if kind in ("end", "undo") else None
        if kind == "end":
            line = self.wet.get(line_id)
            if line is not None and line["conn"] == member["conn"]:
                return self._finish(line)
            if line is None and line_id and not self._finished(line_id):
                return [(ME, {"t": "gone", "id": line_id})]   # it never got here (refused, or the relay restarted)
            return []
        if kind == "undo":
            line = self._finished(line_id) if line_id else None
            if line is None or line["owner"] != member["token"]:
                return [(ME, _error("nothing to take back", line_id))]
            if not self._spend(member, "undo", now):
                return [(ME, _error("slow down", line_id))]
            self.lines.remove(line)
            self.points -= len(line["p"]) // 2
            return [(ALL, {"t": "undo", "id": line_id, "by": member["name"]})]
        return [(ME, _error("not a message"))]

    def _ink(self, member, message, now: float) -> list:
        piece = clean_ink(message)
        if piece is None:
            return [(ME, _error("that line breaks a rule", clean_id(message.get("id"))))]
        line = self.wet.get(piece["id"])
        if line is not None and line["conn"] != member["conn"]:
            return [(ME, _error("that line isn't yours", piece["id"]))]
        if line is None and self._finished(piece["id"]):
            return [(ME, _error("that line is finished", piece["id"]))]
        if not self._spend(member, "ink", now):
            return [(ME, _error("slow down", piece["id"]))]
        sends = []
        if line is None:
            for before in [w for w in self.wet.values() if w["conn"] == member["conn"]]:
                sends += self._finish(before)   # one line at a time each: a new one finishes the one before
            if not self._spend(member, "line", now):
                return sends + [(ME, _error("slow down", piece["id"]))]
            sends += self._make_room(len(piece["p"]) // 2, 1)
            if len(self.lines) + len(self.wet) >= MAX_LINES or self.points >= MAX_POINTS:
                return sends + [(ME, _error("the canvas is full", piece["id"]))]   # only lines being drawn on it
            line = {"id": piece["id"], "by": member["name"], "c": piece["c"], "s": piece["s"], "p": [],
                    "owner": member["token"], "conn": member["conn"]}
            self.wet[line["id"]] = line
        else:
            sends += self._make_room(len(piece["p"]) // 2, 0)
        room = min(MAX_LINE - len(line["p"]) // 2, MAX_POINTS - self.points)
        points = piece["p"][:2 * max(0, room)]
        if points:
            line["p"] += points
            self.points += len(points) // 2
            sends.append((OTHERS, {"t": "ink", "id": line["id"], "by": line["by"], "c": line["c"], "s": line["s"],
                                   "p": points}))
        if len(points) < len(piece["p"]):
            sends.append((ME, _error("the canvas is full" if self.points >= MAX_POINTS else "that line is long enough",
                                     line["id"])))
        return sends

    def leave(self, member) -> list:
        """A BMO gone: what it was drawing is finished as it is, and when it was the oldest, the room is the next
        oldest's now, with their name. With nobody left the room is to be deleted (members empty)."""
        if not any(m["conn"] == member["conn"] for m in self.members):
            return []
        self.members = [m for m in self.members if m["conn"] != member["conn"]]
        sends = []
        for line in [w for w in self.wet.values() if w["conn"] == member["conn"]]:
            sends += self._finish(line)
        return sends + ([(ALL, self.people())] if self.members else [])

    def replay(self) -> list:
        """The canvas for one who's just come in: every finished line, then the ones being drawn."""
        return [_done(line) for line in self.lines] + [
            {"t": "ink", "id": w["id"], "by": w["by"], "c": w["c"], "s": w["s"], "p": list(w["p"])}
            for w in self.wet.values()]


class Client:
    """One BMO in one room. on_message(dict) is called from the client's own thread for everything the relay sends
    (welcome, people, ink, done, gone, undo, moving, error), and with {"t": "closed"} when it's gone. url may be a
    function giving the address, called on that thread (an internet relay's key is fetched the first time). me is the
    BMO's id in the room; mine, its own lines from before (a room's new relay after a hand-off gives them back)."""

    def __init__(self, url, name: str, on_message, *, token: str | None = None, me: str | None = None, mine=(),
                 open_timeout: float = 10.0):
        self.url, self.name, self.on_message, self.open_timeout = url, clean_name(name), on_message, open_timeout
        self.token = clean_token(token) or uuid.uuid4().hex
        self.me, self.mine = clean_id(me) or uuid.uuid4().hex[:8], [i for i in mine if clean_id(i)][-OWN_LINES:]
        self._socket, self._thread, self._lock = None, None, threading.Lock()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="bemo-drawing-chat", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        from websockets.sync.client import connect
        try:
            url = self.url() if callable(self.url) else self.url
            with connect(url, open_timeout=self.open_timeout, max_size=FROM_RELAY) as socket:
                self._socket = socket
                socket.send(json.dumps({"t": "hello", "name": self.name, "token": self.token, "id": self.me,
                                        "mine": self.mine}, separators=(",", ":")))
                for text in socket:
                    try:
                        message = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(message, dict):
                        self.on_message(message)
        except Exception as error:  # the relay away, refused, or closed
            self.on_message({"t": "closed", "why": type(error).__name__})
            return
        finally:
            self._socket = None
        self.on_message({"t": "closed", "why": "closed"})

    @property
    def connected(self) -> bool:
        return self._socket is not None

    def send(self, message: dict) -> bool:
        """A message to the relay; False when it can't go (no relay, or ink that breaks a rule)."""
        if message.get("t") == "ink":
            message = clean_ink(message)
            if message is None:
                return False
        socket = self._socket
        text = json.dumps(message, separators=(",", ":"))
        if socket is None or len(text) > MAX_BYTES:
            return False
        with self._lock:
            try:
                socket.send(text)
            except Exception:
                noted("drawing_chat.send")
                return False
        return True

    def close(self) -> None:
        socket = self._socket
        if socket is not None:
            try:
                socket.close()
            except Exception:
                noted("drawing_chat.close")


class LocalRelay:
    """One room's relay on this PC, for the home network: ws://HOST:PORT/room, no keys. The chat window of the room's
    oldest member runs it (it opened the room, or took it over); answer_home lets BMOs at home find it. When that member
    leaves, hand_off tells the others who opens the room next ("moving") and closes it. After a hand-off its lines come
    with nobody's token (unclaimed) until their drawers' BMOs say which are theirs."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, clock=time.monotonic, room_id: str | None = None,
                 lines=(), rank=(), unclaimed=()):
        self.host, self.port, self.clock = host, port, clock
        self.room = Room(clean_id(room_id) or uuid.uuid4().hex[:12], lines, rank)
        self.unclaimed = set(unclaimed)
        self.members: list = []      # (socket, member) for who's in it
        self._lock = threading.Lock()
        self._server, self._stopping, self._answering = None, threading.Event(), None

    @property
    def room_id(self) -> str:
        return self.room.id

    def start(self) -> int:
        from websockets.sync.server import serve
        self._server = serve(self._visit, self.host, self.port, max_size=MAX_BYTES, close_timeout=1)
        self.port = self._server.socket.getsockname()[1]
        threading.Thread(target=self._server.serve_forever, name="bemo-drawing-relay", daemon=True).start()
        return self.port

    def stop(self) -> None:
        self._stopping.set()
        if self._answering is not None:
            self._answering.close()
        with self._lock:
            open_ = [socket for socket, _ in self.members]
        closing = [threading.Thread(target=self._close, args=(socket,), daemon=True) for socket in open_]
        for thread in closing:
            thread.start()
        for thread in closing:
            thread.join(1.5)
        if self._server is not None:
            self._server.shutdown()

    @staticmethod
    def _close(socket) -> None:
        try:
            socket.close()
        except Exception:
            noted("drawing_chat.relay_close")

    def hand_off(self, member_id: str) -> str | None:
        """This window's member is leaving the room it runs: it's out, the next oldest is told to open the room on its
        PC and the others to find it there, and this relay closes. The next oldest's id, or None (nobody's left: the
        room's gone)."""
        with self._lock:
            leaving = next(((socket, m) for socket, m in self.members if m["id"] == member_id), None)
            if leaving is not None:
                self.members.remove(leaving)
                self._deliver(leaving[0], self.room.leave(leaving[1]))
            heir = self.room.members[0]["id"] if self.room.members else None
            if heir is not None:
                self._everyone({"t": "moving", "to": heir, "people": self.room.people()["people"]})
        self.stop()
        return heir

    def answer_home(self, port: int = HOME_PORT, host: str = "") -> bool:
        """Answer BMOs at home asking which rooms are open (UDP broadcasts on port; rooms on one PC share it). On
        every network unless `host` says (the tests: on Windows every network brings up its firewall's question)."""
        answering = sockets.socket(sockets.AF_INET, sockets.SOCK_DGRAM)
        try:
            answering.setsockopt(sockets.SOL_SOCKET, sockets.SO_REUSEADDR, 1)
            answering.bind((host, port))
        except OSError:
            answering.close()
            return False
        answering.settimeout(1.0)
        self._answering = answering

        def answer():
            while not self._stopping.is_set():
                try:
                    asked, sender = answering.recvfrom(512)
                except TimeoutError:
                    continue
                except OSError:   # closed by stop()
                    return
                with self._lock:
                    name, people = self.room.name, len(self.room.members)
                if asked != ASK or not people:
                    continue
                try:
                    answering.sendto(json.dumps({"bmo": "drawing-chat", "id": self.room_id, "room": name,
                                                 "people": people, "port": self.port}).encode(), sender)
                except OSError:
                    noted("drawing_chat.answer_home")
        threading.Thread(target=answer, name="bemo-drawing-answer", daemon=True).start()
        return True

    @staticmethod
    def _send(socket, message) -> None:
        try:
            socket.send(message if isinstance(message, str) else json.dumps(message, separators=(",", ":")))
        except Exception:  # that one's gone; the rest still get it
            noted("drawing_chat.relay_send")

    def _everyone(self, message, except_=None) -> None:
        text = json.dumps(message, separators=(",", ":"))
        for socket, _ in self.members:
            if socket is not except_:
                self._send(socket, text)

    def _deliver(self, socket, sends) -> None:
        for to, message in sends:
            if to == ME:
                self._send(socket, message)
            else:
                self._everyone(message, socket if to == OTHERS else None)

    def _hello(self, socket, message):
        """The member for a BMO saying hello, or None."""
        if not isinstance(message, dict) or message.get("t") != "hello":
            self._send(socket, _error("say hello first"))
            return None
        conn, wanted = uuid.uuid4().hex, clean_id(message.get("id"))
        member = {"id": wanted if wanted and all(m["id"] != wanted for _, m in self.members) else conn[:8],
                  "name": clean_name(message.get("name")), "token": clean_token(message.get("token")) or conn,
                  "conn": conn, "key": conn}
        mine = message.get("mine")
        if isinstance(mine, list) and self.unclaimed:   # lines from before a hand-off: theirs again
            for line in self.room.lines:
                if line["id"] in self.unclaimed and line["id"] in mine:
                    line["owner"] = member["token"]
                    self.unclaimed.discard(line["id"])
        self.members.append((socket, member))
        self._deliver(socket, self.room.join(member))
        return member

    def _visit(self, socket) -> None:
        if socket.request.path.split("?")[0] not in ("/room", f"/room/{self.room_id}"):
            socket.close(1008, "no such room")
            return
        member = None
        try:
            for text in socket:
                if not isinstance(text, str) or len(text) > MAX_BYTES:
                    self._send(socket, _error("too big"))
                    continue
                try:
                    message = json.loads(text)
                except ValueError:
                    self._send(socket, _error("not a message"))
                    continue
                with self._lock:   # one move at a time, sent in the order it was made
                    if member is None:
                        if len(self.room.members) >= MAX_PEOPLE:
                            self._send(socket, _error("the room is full"))
                            break
                        member = self._hello(socket, message)
                        continue
                    self._deliver(socket, self.room.handle(member, message, self.clock()))
        finally:
            if member is not None:
                with self._lock:
                    self.members = [m for m in self.members if m[0] is not socket]
                    self._deliver(socket, self.room.leave(member))


def find_rooms_at_home(port: int = HOME_PORT, wait: float = 0.6, to: str = "<broadcast>") -> list | None:
    """The rooms BMOs at home have open, asked for by UDP broadcast: [{"id", "room", "people", "url", "where"}], or None
    when the home network couldn't be asked at all (no network)."""
    asking = sockets.socket(sockets.AF_INET, sockets.SOCK_DGRAM)
    try:
        asking.setsockopt(sockets.SOL_SOCKET, sockets.SO_BROADCAST, 1)
        asking.sendto(ASK, (to, port))
    except OSError:
        asking.close()
        return None
    rooms: dict = {}
    try:
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            asking.settimeout(left)
            try:
                answer, (address, _) = asking.recvfrom(512)
            except TimeoutError:
                break
            try:
                found = json.loads(answer)
            except ValueError:
                continue
            room_id = clean_id(found.get("id")) if isinstance(found, dict) else None
            if room_id and room_id not in rooms and found.get("bmo") == "drawing-chat" and \
                    type(found.get("port")) is int and type(found.get("people")) is int:
                rooms[room_id] = {"id": room_id, "room": clean_room(found.get("room")), "people": found["people"],
                                  "url": f"ws://{address}:{found['port']}/room", "where": "home"}
    except OSError:
        noted("drawing_chat.find_rooms_at_home")
    finally:
        asking.close()
    return list(rooms.values())
