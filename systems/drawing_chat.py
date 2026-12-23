"""BMO's drawing chat (roadmap #6, 2026-12-22): drawings to and from friends' BMOs through a small relay.

A message is one finished drawing on a 256x192 panel, in strokes of an 8-color palette. The rules are the same as the
relay's (chat_relay/protocol.js; change both together). The relay on the internet is chat_relay/worker.js on
Cloudflare; LocalRelay here does the same on this PC or the home network, for tests and for playing without it.
Drawings go through the relay, which keeps a room's last 30 for whoever joins next.

The WebSocket library (websockets) is in BMO's own package list since 2026-12-23 (it came with the coding extras
before); without it the chat says so.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid

from systems.quiet_failures import noted

WIDTH, HEIGHT = 256, 192
# paper (also the eraser), ink, BMO's teal, red, yellow, green, blue, pink
PALETTE = ((255, 255, 255), (20, 20, 20), (63, 191, 174), (232, 65, 75), (245, 211, 58), (76, 192, 101),
           (63, 127, 224), (240, 120, 180))
ROOMS = ("A", "B", "C", "D")
MAX_STROKES, MAX_POINTS, MAX_BYTES, HISTORY, PER_MINUTE = 300, 8000, 64 * 1024, 30, 8
_NOT_NAME = re.compile(r"[^\w .-]", re.UNICODE)


def available() -> bool:
    try:
        import websockets.sync.client  # noqa: F401
    except ImportError:
        return False
    return True


def clean_name(name) -> str:
    text = _NOT_NAME.sub("", str(name or "")).strip()[:16]
    return text or "BMO friend"


def clean_drawing(message) -> dict | None:
    """A drawing as it may go to everyone, or None when it breaks a rule."""
    if not isinstance(message, dict) or message.get("t") != "draw" or not isinstance(message.get("strokes"), list):
        return None
    strokes = message["strokes"]
    if not 0 < len(strokes) <= MAX_STROKES:
        return None
    points, kept = 0, []
    for stroke in strokes:
        if not isinstance(stroke, dict) or not isinstance(stroke.get("p"), list):
            return None
        p, color, size = stroke["p"], stroke.get("c"), stroke.get("s")
        if len(p) < 2 or len(p) % 2 or type(color) is not int or type(size) is not int:
            return None
        if not 0 <= color < len(PALETTE) or not 1 <= size <= 8:
            return None
        points += len(p) // 2
        if points > MAX_POINTS:
            return None
        if not all(type(v) is int for v in p) or not all(0 <= x < WIDTH for x in p[::2]) or \
                not all(0 <= y < HEIGHT for y in p[1::2]):
            return None
        kept.append({"c": color, "s": size, "p": list(p)})
    return {"t": "draw", "id": str(message.get("id") or "")[:40], "strokes": kept}


class RateLimit:
    def __init__(self, per_minute: int = PER_MINUTE):
        self.per_minute, self.times = per_minute, []

    def allow(self, now: float) -> bool:
        self.times = [t for t in self.times if now - t < 60.0]
        if len(self.times) >= self.per_minute:
            return False
        self.times.append(now)
        return True


def keep_history(history: list, drawing: dict) -> list:
    return (list(history) + [drawing])[-HISTORY:]


class Client:
    """One BMO in one room. on_message(dict) is called from the client's own thread for everything the relay sends:
    welcome (with the room's last drawings), draw, join, leave, error, and {"t": "closed"} when it's gone."""

    def __init__(self, url: str, name: str, on_message, *, open_timeout: float = 10.0):
        self.url, self.name, self.on_message, self.open_timeout = url, clean_name(name), on_message, open_timeout
        self._socket, self._thread, self._lock = None, None, threading.Lock()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="bemo-drawing-chat", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        from websockets.sync.client import connect
        try:
            with connect(self.url, open_timeout=self.open_timeout, max_size=MAX_BYTES * HISTORY + 4096) as socket:
                self._socket = socket
                socket.send(json.dumps({"t": "hello", "name": self.name}))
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

    def send_drawing(self, strokes) -> bool:
        message = clean_drawing({"t": "draw", "id": uuid.uuid4().hex[:12], "strokes": strokes})
        socket = self._socket
        if message is None or socket is None:
            return False
        text = json.dumps(message, separators=(",", ":"))
        if len(text) > MAX_BYTES:
            return False
        with self._lock:
            try:
                socket.send(text)
            except Exception:
                noted("drawing_chat.send_drawing")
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
    """The relay's rules on this PC: ws://HOST:PORT/room/A to D. No keys (tests, and the home network)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, clock=time.monotonic):
        self.host, self.port, self.clock = host, port, clock
        self.rooms: dict[str, list] = {room: [] for room in ROOMS}      # who's in each
        self.history: dict[str, list] = {room: [] for room in ROOMS}
        self._lock = threading.Lock()
        self._server = None

    def start(self) -> int:
        from websockets.sync.server import serve
        self._server = serve(self._visit, self.host, self.port, max_size=MAX_BYTES)
        self.port = self._server.socket.getsockname()[1]
        threading.Thread(target=self._server.serve_forever, name="bemo-drawing-relay", daemon=True).start()
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()

    def _everyone(self, room, message, except_=None):
        text = json.dumps(message, separators=(",", ":"))
        with self._lock:
            members = [m for m in self.rooms[room] if m[0] is not except_]
        for socket, _ in members:
            try:
                socket.send(text)
            except Exception:  # that one's gone; the rest still get it
                noted("drawing_chat.relay_send")

    def _visit(self, socket) -> None:
        found = re.fullmatch(r"/room/([A-D])", socket.request.path.split("?")[0])
        if not found:
            socket.close(1008, "no such room")
            return
        room, name, limit = found.group(1), None, RateLimit()
        try:
            for text in socket:
                if not isinstance(text, str) or len(text) > MAX_BYTES:
                    socket.send(json.dumps({"t": "error", "why": "too big"}))
                    continue
                try:
                    message = json.loads(text)
                except ValueError:
                    socket.send(json.dumps({"t": "error", "why": "not a message"}))
                    continue
                if isinstance(message, dict) and message.get("t") == "hello" and name is None:
                    name = clean_name(message.get("name"))
                    with self._lock:
                        self.rooms[room].append((socket, name))
                        people, history = [n for _, n in self.rooms[room]], list(self.history[room])
                    socket.send(json.dumps({"t": "welcome", "people": people, "history": history}))
                    self._everyone(room, {"t": "join", "name": name}, socket)
                    continue
                if name is None:
                    socket.send(json.dumps({"t": "error", "why": "say hello first"}))
                    continue
                drawing = clean_drawing(message)
                if drawing is None:
                    socket.send(json.dumps({"t": "error", "why": "that drawing breaks a rule"}))
                    continue
                if not limit.allow(self.clock()):
                    socket.send(json.dumps({"t": "error", "why": "slow down"}))
                    continue
                out = {**drawing, "from": name, "at": int(time.time() * 1000)}
                with self._lock:
                    self.history[room] = keep_history(self.history[room], out)
                self._everyone(room, out)
        finally:
            if name is not None:
                with self._lock:
                    self.rooms[room] = [m for m in self.rooms[room] if m[0] is not socket]
                self._everyone(room, {"t": "leave", "name": name})
