"""BMO's drawing chat window (roadmap #6, 2026-12-22): draw on the panel, send it, see friends' drawings.

    .venv/bin/python drawing_chat_app.py --serve                  a relay on this PC for the home network, and join it
    .venv/bin/python drawing_chat_app.py --relay ws://HOST:8765   join a relay on another PC at home
    .venv/bin/python drawing_chat_app.py --relay wss://NAME.workers.dev   the one on the internet (chat_relay/)
    .venv/bin/python drawing_chat_app.py                          (its menu entry) the internet one joined before,
                                                                  otherwise as --serve

Left mouse draws, the palette and sizes are under the panel, Eraser paints paper. Enter sends, Ctrl+Z takes back
the last line, C clears. A-D change rooms. Drawings go through the relay, which keeps each room's last 30.
The chat itself (rules, relay, client) is systems/drawing_chat.py.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEO_X11_WMCLASS", "drawing-chat")  # as its menu entry names it (systems/own_apps.py)
os.environ.setdefault("SDL_VIDEO_WAYLAND_WMCLASS", "drawing-chat")

import pygame  # noqa: E402

from systems import drawing_chat as dc  # noqa: E402

BG, PANEL, EDGE, TEXT, DIM, ACCENT = (6, 20, 18), (12, 34, 31), (40, 90, 80), (215, 245, 235), (120, 160, 150), (108, 245, 206)
SCALE = 2
CANVAS = pygame.Rect(500, 70, dc.WIDTH * SCALE, dc.HEIGHT * SCALE)
SIZES = (1, 2, 4, 8)


def render(strokes, scale=1) -> pygame.Surface:
    """A drawing on its paper."""
    surface = pygame.Surface((dc.WIDTH * scale, dc.HEIGHT * scale))
    surface.fill(dc.PALETTE[0])
    for stroke in strokes:
        color, width, p = dc.PALETTE[stroke["c"]], max(1, stroke["s"] * scale), stroke["p"]
        points = [(p[i] * scale, p[i + 1] * scale) for i in range(0, len(p), 2)]
        for a, b in zip(points, points[1:]):
            pygame.draw.line(surface, color, a, b, width)
        for point in points:  # round ends, and a dot for a single point
            pygame.draw.circle(surface, color, point, max(1, width // 2))
    return surface


def saved_internet_relay(settings_path: Path) -> str | None:
    """The internet relay this BMO joined before (relay_url keeps it with its key), or None."""
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    relay = settings.get("relay") if isinstance(settings, dict) else None
    return relay if isinstance(relay, str) and relay.startswith("wss://") and settings.get("key") else None


def relay_url(base: str, room: str, settings_path: Path) -> str:
    """The room's address; a relay on the internet hands this BMO a key once, kept with the settings."""
    base = base.rstrip("/")
    if not base.startswith("wss://"):
        return f"{base}/room/{room}"
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    if settings.get("relay") != base or not settings.get("key"):
        request = urllib.request.Request("https://" + base[len("wss://"):] + "/key", data=b"", method="POST")
        with urllib.request.urlopen(request, timeout=15) as reply:
            settings = {**settings, "relay": base, "key": json.load(reply)["key"]}
        from systems import safe_files
        safe_files.write_json(settings_path, settings)
    return f"{base}/room/{room}?key={settings['key']}"


class DrawingChat:
    def __init__(self, connect, name: str, room: str = "A"):
        self.connect, self.name, self.room = connect, name, room   # connect(room, on_message) -> a started client
        self.inbox = queue.Queue()
        self.log: list[tuple[dict, pygame.Surface]] = []
        self.strokes: list[dict] = []
        self.color, self.size, self.erasing = 1, 2, False
        self.people, self.status, self.scroll = [], "Joining...", 0
        self.buttons = []
        self.client = connect(room, self.inbox.put)

    def points(self) -> int:
        return sum(len(s["p"]) // 2 for s in self.strokes)

    def change_room(self, room: str) -> None:
        if room != self.room:
            self.client.close()
            self.room, self.log, self.people, self.status = room, [], [], "Joining..."
            self.client = self.connect(room, self.inbox.put)

    def send(self) -> None:
        if not self.strokes:
            return
        if self.client.send_drawing(self.strokes):
            self.strokes, self.status = [], "Sent."
        else:
            self.status = "Not sent: no relay right now." if not self.client.connected else "Not sent: too big."

    def take_in(self) -> None:
        while True:
            try:
                message = self.inbox.get_nowait()
            except queue.Empty:
                return
            kind = message.get("t")
            if kind == "welcome":
                self.people = list(message.get("people") or [])
                self.log = [(d, render(d["strokes"])) for d in message.get("history") or [] if dc.clean_drawing(d)]
                self.status = f"In room {self.room}."
            elif kind == "draw" and dc.clean_drawing(message):
                self.log.append((message, render(message["strokes"])))
                self.log = self.log[-dc.HISTORY:]
            elif kind == "join":
                self.people.append(message.get("name", "?"))
            elif kind == "leave" and message.get("name") in self.people:
                self.people.remove(message["name"])
            elif kind == "error":
                self.status = f"The relay said: {message.get('why', 'no')}."
            elif kind == "closed":
                self.status = "No relay: it's away or the address is wrong."

    # --- drawing on the panel -------------------------------------------------------------------------------

    def to_panel(self, pos):
        return (min(dc.WIDTH - 1, max(0, (pos[0] - CANVAS.left) // SCALE)),
                min(dc.HEIGHT - 1, max(0, (pos[1] - CANVAS.top) // SCALE)))

    def handle(self, event) -> bool:
        if event.type == pygame.QUIT:
            return False
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.send()
            elif event.key == pygame.K_z and event.mod & pygame.KMOD_CTRL:
                if self.strokes:
                    self.strokes.pop()
            elif event.key == pygame.K_c:
                self.strokes = []
            elif event.key == pygame.K_ESCAPE:
                return False
            elif event.unicode and event.unicode.upper() in dc.ROOMS:
                self.change_room(event.unicode.upper())
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for rect, action in self.buttons:
                if rect.collidepoint(event.pos):
                    action()
                    return True
            if CANVAS.collidepoint(event.pos) and self.points() < dc.MAX_POINTS and len(self.strokes) < dc.MAX_STROKES:
                self.strokes.append({"c": 0 if self.erasing else self.color, "s": self.size,
                                     "p": list(self.to_panel(event.pos))})
                self._drawing = True
        elif event.type == pygame.MOUSEMOTION and event.buttons[0] and getattr(self, "_drawing", False):
            x, y = self.to_panel(event.pos)
            p = self.strokes[-1]["p"]
            if (x, y) != (p[-2], p[-1]) and self.points() < dc.MAX_POINTS:
                p += [x, y]
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self._drawing = False
        elif event.type == pygame.MOUSEWHEEL:
            self.scroll = max(0, self.scroll + event.y)
        return True

    # --- the window -----------------------------------------------------------------------------------------

    def _button(self, screen, rect, label, action, on=False, color=None):
        rect = pygame.Rect(rect)
        pygame.draw.rect(screen, color or ((24, 70, 62) if on else PANEL), rect, border_radius=6)
        pygame.draw.rect(screen, ACCENT if on else EDGE, rect, width=2 if on else 1, border_radius=6)
        if label:
            words = self.font.render(label, True, TEXT)
            screen.blit(words, words.get_rect(center=rect.center))
        self.buttons.append((rect, action))

    def draw(self, screen) -> None:
        self.font = getattr(self, "font", None) or pygame.font.Font(None, 20)
        self.buttons = []
        screen.fill(BG)
        for i, room in enumerate(dc.ROOMS):
            self._button(screen, (500 + i * 54, 20, 48, 36), room, lambda r=room: self.change_room(r), on=room == self.room)
        people = ", ".join(self.people[:6]) + (" ..." if len(self.people) > 6 else "")
        screen.blit(self.font.render(f"{self.status}  {people}", True, DIM), (724, 31))
        # friends' drawings, newest at the bottom
        y = screen.get_height() - 10
        shown = self.log[:len(self.log) - min(self.scroll, max(0, len(self.log) - 1))] if self.log else []
        for message, picture in reversed(shown):
            small = pygame.transform.smoothscale(picture, (dc.WIDTH * 3 // 2, dc.HEIGHT * 3 // 2))
            y -= small.get_height() + 24
            if y < 0:
                break
            screen.blit(self.font.render(message.get("from", "?"), True, ACCENT), (20, y))
            screen.blit(small, (20, y + 18))
        # the panel
        screen.blit(render(self.strokes, SCALE), CANVAS)
        pygame.draw.rect(screen, EDGE, CANVAS.inflate(4, 4), width=2)
        x0, y0 = CANVAS.left, CANVAS.bottom + 14
        for i, color in enumerate(dc.PALETTE):
            self._button(screen, (x0 + i * 40, y0, 34, 34), "", lambda c=i: self._pick(c),
                         on=not self.erasing and i == self.color, color=color)
        for i, size in enumerate(SIZES):
            self._button(screen, (x0 + i * 44, y0 + 46, 38, 30), str(size), lambda s=size: setattr(self, "size", s),
                         on=size == self.size)
        self._button(screen, (x0 + 190, y0 + 46, 70, 30), "Eraser", lambda: setattr(self, "erasing", not self.erasing),
                     on=self.erasing)
        self._button(screen, (x0 + 268, y0 + 46, 70, 30), "Clear", lambda: setattr(self, "strokes", []))
        self._button(screen, (x0 + 346, y0 + 46, 166, 30), "Send (Enter)", self.send)
        left = dc.MAX_POINTS - self.points()
        if left < 500:
            screen.blit(self.font.render(f"{max(0, left)} points left", True, DIM), (x0, y0 + 84))

    def _pick(self, color):
        self.color, self.erasing = color, False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BMO's drawing chat")
    parser.add_argument("--relay", help="ws://HOST:PORT for a relay at home, wss://NAME.workers.dev for the internet's")
    parser.add_argument("--serve", action="store_true", help="run a relay on this PC (port 8765) and join it")
    parser.add_argument("--room", default="A", choices=dc.ROOMS)
    parser.add_argument("--name", default=os.environ.get("USER", "BMO friend"))
    args = parser.parse_args(argv)
    if not dc.available():
        print("The drawing chat needs the websockets package (it comes with BMO's coding extras).", file=sys.stderr)
        return 2
    import config
    settings = Path(config.DATA_ROOT) / "drawing-chat.json"
    relay = None
    # Neither said (its app menu entry, 2026-12-23): the chat on the internet when this BMO has joined one before (its
    # address is kept with the key), otherwise one on this PC for the home network, as --serve
    saved = None if args.serve or args.relay else saved_internet_relay(settings)
    if args.relay or saved:
        base = args.relay or saved
    else:
        relay = dc.LocalRelay("0.0.0.0", 8765)
        relay.start()
        base = "ws://127.0.0.1:8765"
        print("A drawing chat on this PC: other BMOs at home join it with --relay ws://THIS-PC:8765", flush=True)

    def connect(room, on_message):
        client = dc.Client(relay_url(base, room, settings), args.name, on_message)
        client.start()
        return client
    pygame.init()
    pygame.display.set_caption("BMO Drawing Chat")
    screen = pygame.display.set_mode((1040, 640))
    chat = DrawingChat(connect, args.name, args.room)
    clock = pygame.time.Clock()
    try:
        while True:
            for event in pygame.event.get():
                if not chat.handle(event):
                    return 0
            chat.take_in()
            chat.draw(screen)
            pygame.display.flip()
            clock.tick(60)
    finally:
        chat.client.close()
        if relay is not None:
            relay.stop()
        pygame.quit()


if __name__ == "__main__":
    from systems import own_apps
    raise SystemExit(main() if own_apps.one_copy(own_apps.DRAWING_CHAT) else 0)  # one chat (one relay) at a time
