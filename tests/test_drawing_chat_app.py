"""The drawing chat's window (roadmap #6, 2026-12-22; one shared canvas, and rooms named after people, since
2026-12-23), driven with made-up mouse and key events on a hidden screen: the name first, the rooms open now, a room's
canvas, and the room handed to the next oldest; then real windows drawing together and passing a room along."""
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())
os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

import drawing_chat_app as app  # noqa: E402
from systems import drawing_chat as dc  # noqa: E402


class FakeClient:
    def __init__(self, place, name, me, mine, on_message):
        self.place, self.name, self.me, self.mine, self.on_message = place, name, me, list(mine), on_message
        self.sent, self.connected, self.closed = [], True, False

    def send(self, message):
        self.sent.append(dict(message, p=list(message["p"])) if "p" in message else dict(message))
        return True

    def close(self):
        self.closed = True


class FakeRelay:
    def __init__(self):
        self.handed = []

    def hand_off(self, member_id):
        self.handed.append(member_id)


class FakePlaces:
    def __init__(self):
        self.clients, self.looks, self.names, self.relays, self.taken = [], [], [], [], []

    def remember_name(self, name):
        self.names.append(name)

    def look(self, on_found):
        self.looks.append(on_found)

    def open(self):
        self.relays.append(FakeRelay())
        return {"id": "mine1", "room": "", "url": "ws://127.0.0.1:1/room", "where": "home"}, self.relays[-1]

    def take_over(self, room_id, lines, rank, unclaimed):
        self.taken.append({"id": room_id, "lines": lines, "rank": rank, "unclaimed": unclaimed})
        self.relays.append(FakeRelay())
        return {"id": room_id, "room": "", "url": "ws://127.0.0.1:2/room", "where": "home"}, self.relays[-1]

    def client(self, place, name, token, me, mine, on_message):
        self.clients.append(FakeClient(place, name, me, mine, on_message))
        return self.clients[-1]


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def pixel(chat, x, y):
    """The color in the middle of canvas pixel (x, y) on a window's paper."""
    return tuple(chat.paper.get_at((x * chat.scale + chat.scale // 2, y * chat.scale + chat.scale // 2)))[:3]


def finn_ink(line_id, p, c=3, s=2):
    return {"t": "ink", "id": line_id, "by": "Finn", "c": c, "s": s, "p": p}


FINNS_ROOM = {"id": "room1", "room": "Finn's room", "url": "ws://192.168.1.4:8765/room", "where": "home"}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode(app.layout(2)[1])

    def setUp(self):
        self.places, self.clock = FakePlaces(), Clock()
        self.chat = app.DrawingChat(self.places, "Henry", clock=self.clock, ask_name=False)

    def enter(self, people=("finn", "henry"), place=FINNS_ROOM):
        self.chat.join(place)
        me = self.chat.me
        names = {"finn": "Finn", "henry": "Henry", "jake": "Jake"}
        self.relay_says({"t": "welcome", "id": place["id"], "you": me},
                        {"t": "people", "room": f"{names[people[0]]}'s room",
                         "people": [{"id": me if p == "henry" else p, "name": names[p]} for p in people]})

    def relay_says(self, *messages):
        for message in messages:
            self.places.clients[-1].on_message(message)
        self.chat.take_in()

    def found(self, rooms):
        self.places.looks[-1](rooms)
        self.chat.take_in()

    def at(self, x, y):
        return (self.chat.canvas.left + x * self.chat.scale, self.chat.canvas.top + y * self.chat.scale)

    def mouse(self, kind, x, y):
        event = {"down": (pygame.MOUSEBUTTONDOWN, {"button": 1}), "up": (pygame.MOUSEBUTTONUP, {"button": 1}),
                 "move": (pygame.MOUSEMOTION, {"rel": (1, 1), "buttons": (1, 0, 0)})}[kind]
        self.chat.handle(pygame.event.Event(event[0], pos=self.at(x, y), **event[1]))

    def key(self, key, text="", mod=0):
        self.chat.handle(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode=text))

    def click(self, label):
        self.chat.draw(self.screen)
        rect = next(rect for rect, _, name in self.chat.buttons if name == label)
        self.chat.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=rect.center))

    def labels(self):
        self.chat.draw(self.screen)
        return [name for _, _, name in self.chat.buttons]

    def sent(self):
        return list(self.places.clients[-1].sent)


class TheNameAndTheRooms(Base):
    def test_the_name_comes_first_and_has_to_be_given(self):
        # everyone gives a name before anything else (2026-12-23)
        chat = app.DrawingChat(self.places, "Henry", clock=self.clock)     # last time's name, filled in
        self.chat, looks = chat, len(self.places.looks)
        self.assertEqual((chat.view, chat.typed), ("name", "Henry"))
        for _ in range(5):
            self.key(pygame.K_BACKSPACE)
        self.key(pygame.K_RETURN, "\r")
        self.assertEqual((chat.view, chat.status), ("name", "Type your name first."))
        chat.handle(pygame.event.Event(pygame.TEXTINPUT, text="<Finn>"))
        self.click("OK")
        self.assertEqual((chat.view, chat.name, self.places.names), ("lobby", "Finn", ["Finn"]))
        self.assertEqual(len(self.places.looks), looks + 1)     # looking for rooms

    def test_the_rooms_open_now_to_join_or_open_your_own(self):
        chat = self.chat
        self.assertEqual((chat.view, chat.rooms), ("lobby", None))   # still looking
        self.labels()
        self.found([FINNS_ROOM | {"people": 2}, {"id": "room2", "room": "Jake's room", "people": 1, "url": None,
                                                  "where": "internet"}])
        self.assertIn("join room2", self.labels())
        self.clock.now += app.LOOK_EVERY
        chat.tick()
        self.assertEqual(len(self.places.looks), 2)    # and again every few seconds
        self.click("join room1")
        self.assertEqual((chat.view, self.places.clients[-1].place["id"], chat.status),
                         ("room", "room1", "Joining Finn's room..."))
        self.assertEqual(self.places.clients[-1].name, "Henry")
        self.click("Leave")
        self.assertEqual((chat.view, self.places.clients[-1].closed), ("lobby", True))
        self.click("Open my own room")
        self.assertEqual((chat.view, chat.relay), ("room", self.places.relays[-1]))
        self.assertEqual(app.people_count(1), "1 person")
        self.assertEqual(app.people_count(3), "3 people")

    def test_no_rooms_open_and_esc_closes(self):
        self.found([])
        self.assertEqual(self.chat.rooms, [])
        self.labels()
        self.assertFalse(self.chat.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="")))

    def test_from_the_command_line(self):
        self.chat.then = "open"
        self.chat.go()
        self.assertEqual((self.chat.view, len(self.places.relays)), ("room", 1))
        self.chat.leave()
        self.chat.then = {"id": "", "room": "", "url": "ws://192.168.1.4:8765/room", "where": "home"}
        self.chat.go()
        self.assertEqual(self.places.clients[-1].place["url"], "ws://192.168.1.4:8765/room")
        self.relay_says({"t": "welcome", "id": "room7", "you": self.chat.me})
        self.assertEqual(self.chat.place["id"], "room7")    # learned from the room itself


class TheCanvas(Base):
    def setUp(self):
        super().setUp()
        self.enter()

    def test_a_line_goes_out_while_its_drawn_and_ends_when_the_pen_lifts(self):
        chat = self.chat
        self.mouse("down", 10, 20)
        self.mouse("move", 30, 25)
        line_id = chat.pen
        self.assertEqual(self.sent(), [{"t": "ink", "id": line_id, "c": 1, "s": 2, "p": [10, 20]}])  # a dot at once
        chat.tick()
        self.assertEqual(len(self.sent()), 1)          # the next piece a moment later
        self.clock.now += app.SEND_EVERY + 0.001
        chat.tick()
        self.assertEqual(self.sent()[1]["p"], [30, 25])
        self.mouse("move", 40, 40)
        self.mouse("up", 40, 40)
        self.assertEqual(self.sent()[2:], [{"t": "ink", "id": line_id, "c": 1, "s": 2, "p": [40, 40]},
                                           {"t": "end", "id": line_id}])
        self.assertIn(line_id, chat.wet)                # on the canvas until the relay sends it back finished
        self.relay_says({"t": "done", "id": line_id, "by": "Henry", "c": 1, "s": 2, "p": [10, 20, 30, 25, 40, 40]})
        self.assertNotIn(line_id, chat.wet)
        self.assertEqual(pixel(chat, 30, 25), dc.PALETTE[1])
        self.assertEqual(chat.mine, [line_id])

    def test_a_friends_line_shows_while_its_drawn_with_their_name(self):
        chat = self.chat
        self.relay_says(finn_ink("f1", [5, 5, 60, 60]), finn_ink("f1", [90, 60]))
        self.assertEqual(chat.wet["f1"]["p"], [5, 5, 60, 60, 90, 60])
        chat.draw(self.screen)
        tag = pygame.Rect(self.at(90, 60), (1, 1))
        self.assertTrue(any(self.screen.get_at((x, y))[:3] == app.PANEL for x in range(tag.x, tag.x + 60)
                            for y in range(tag.y - 30, tag.y)), "no name tag by Finn's pen")
        self.relay_says({**finn_ink("f1", [5, 5, 60, 60, 90, 60]), "t": "done"})
        self.assertEqual((list(chat.wet), [line["id"] for line in chat.lines]), ([], ["f1"]))
        self.assertEqual(pixel(chat, 60, 60), dc.PALETTE[3])
        self.relay_says({"t": "done", "id": "bad", "by": "X", "c": 99, "s": 2, "p": [1, 1]})   # against the rules
        self.assertEqual(len(chat.lines), 1)

    def test_undo_takes_back_your_own_last_line_only(self):
        chat = self.chat
        self.mouse("down", 50, 50)
        self.mouse("up", 50, 50)
        mine = self.sent()[0]["id"]
        self.relay_says({"t": "done", "id": mine, "by": "Henry", "c": 1, "s": 2, "p": [50, 50]},
                        {**finn_ink("f1", [70, 70]), "t": "done"})
        self.places.clients[-1].sent.clear()
        self.key(pygame.K_z, mod=pygame.KMOD_CTRL)
        self.key(pygame.K_z, mod=pygame.KMOD_CTRL)
        self.assertEqual(self.sent(), [{"t": "undo", "id": mine}])   # once, not again while it's on its way
        self.assertEqual(pixel(chat, 50, 50), dc.PALETTE[1])  # gone when the relay says so
        self.relay_says({"t": "undo", "id": mine, "by": "Henry"})
        self.assertEqual(pixel(chat, 50, 50), dc.PALETTE[0])
        self.click("Undo (Ctrl+Z)")
        self.assertEqual(chat.status, "Nothing of yours to take back.")   # Finn's isn't yours

    def test_no_clearing_for_everyone_and_the_oldest_lines_come_off_when_the_relay_says(self):
        chat = self.chat
        names = self.labels()
        self.assertIn("Undo (Ctrl+Z)", names)
        self.assertFalse([name for name in names if "Clear" in str(name)])   # no clearing for everyone
        self.mouse("down", 50, 50)
        self.mouse("up", 50, 50)
        mine = self.sent()[0]["id"]
        self.relay_says({**finn_ink("f1", [70, 70]), "t": "done"}, {**finn_ink("f2", [90, 90]), "t": "done"},
                        {"t": "done", "id": mine, "by": "Henry", "c": 1, "s": 2, "p": [50, 50]})
        with mock.patch.object(chat, "_repaint", wraps=chat._repaint) as repaint:
            self.relay_says({"t": "gone", "id": "f1"}, {"t": "gone", "id": mine}, {"t": "gone", "id": "nope"})
        self.assertEqual(repaint.call_count, 1)          # once, however many came off
        self.assertEqual(([line["id"] for line in chat.lines], chat.mine), (["f2"], []))
        self.assertEqual((pixel(chat, 70, 70), pixel(chat, 50, 50)), (dc.PALETTE[0], dc.PALETTE[0]))
        self.assertEqual(pixel(chat, 90, 90), dc.PALETTE[3])

    def test_colors_sizes_and_the_eraser(self):
        self.click("color 3")
        self.click("8")
        self.mouse("down", 5, 5)
        self.mouse("up", 5, 5)
        self.click("Eraser")
        self.mouse("down", 6, 6)
        self.mouse("up", 6, 6)
        inks = [m for m in self.sent() if m["t"] == "ink"]
        self.assertEqual([(m["c"], m["s"]) for m in inks], [(3, 8), (0, 8)])   # the eraser paints paper

    def test_a_refused_line_stops_and_comes_off(self):
        chat = self.chat
        self.mouse("down", 10, 10)
        line_id = chat.pen
        self.relay_says({"t": "error", "why": "slow down", "id": line_id})
        self.assertEqual((chat.pen, chat.status, self.sent()[-1]),
                         (None, "The relay said: slow down.", {"t": "end", "id": line_id}))
        self.relay_says({"t": "gone", "id": line_id})
        self.assertNotIn(line_id, chat.wet)

    def test_a_long_line_goes_on_as_a_new_one(self):
        chat = self.chat
        self.mouse("down", 0, 0)
        first = chat.pen
        for i in range(1, dc.MAX_LINE + 1):
            self.mouse("move", i % dc.WIDTH, i // dc.WIDTH)
        self.assertNotEqual(chat.pen, first)
        self.assertIn({"t": "end", "id": first}, self.sent())
        self.assertEqual(len(chat.wet[first]["p"]) // 2, dc.MAX_LINE)
        self.assertEqual(chat.wet[chat.pen]["p"][:2], chat.wet[first]["p"][-2:])   # on from where it got to

    def test_a_long_status_fits_beside_the_title(self):
        self.chat.status = "No relay: it's away or the address is wrong. Trying again in 30 seconds."
        self.chat.draw(self.screen)
        right = self.screen.get_width() - 16 - 110 - 16
        left = 16 + self.chat.big.size(self.chat.room_name)[0] + 20
        lines = app.wrapped(self.chat.status, self.chat.small, right - left)
        self.assertEqual(" ".join(lines), self.chat.status)


class TheRoomsOwner(Base):
    """A room is its oldest member's: when they leave it's the next oldest's, with their name, and at home it moves to
    their PC (the owner, 2026-12-23)."""

    def test_its_named_after_its_oldest_and_says_so_when_that_changes(self):
        chat = self.chat
        self.enter(("finn", "jake", "henry"))
        self.assertEqual(chat.room_name, "Finn's room")
        self.relay_says({"t": "people", "room": "Jake's room", "people": [{"id": "jake", "name": "Jake"},
                                                                          {"id": chat.me, "name": "Henry"}]})
        self.assertEqual((chat.room_name, chat.status), ("Jake's room", "Finn left, so it's Jake's room now."))
        self.relay_says({"t": "people", "room": "Henry's room", "people": [{"id": chat.me, "name": "Henry"}]})
        self.assertEqual(chat.status, "Jake left, so it's your room now.")
        self.labels()    # and drawn, "(you)" among them

    def test_leaving_your_own_room_hands_it_on(self):
        chat = self.chat
        self.click("Open my own room")
        relay = chat.relay
        self.relay_says({"t": "welcome", "id": "mine1", "you": chat.me},
                        {"t": "people", "room": "Henry's room", "people": [{"id": chat.me, "name": "Henry"}]})
        self.key(pygame.K_ESCAPE)     # Esc leaves the room
        self.assertEqual((relay.handed, self.places.clients[-1].closed, chat.view), ([chat.me], True, "lobby"))

    def test_the_next_oldest_takes_it_over_with_its_picture(self):
        chat = self.chat
        self.enter(("finn", "henry", "jake"))
        self.mouse("down", 50, 50)
        self.mouse("up", 50, 50)
        mine = self.sent()[0]["id"]
        self.relay_says({**finn_ink("f1", [70, 70]), "t": "done"},
                        {"t": "done", "id": mine, "by": "Henry", "c": 1, "s": 2, "p": [50, 50]},
                        {"t": "people", "room": "Henry's room", "people": [{"id": chat.me, "name": "Henry"},
                                                                           {"id": "jake", "name": "Jake"}]},
                        {"t": "moving", "to": chat.me, "people": [{"id": chat.me, "name": "Henry"},
                                                                  {"id": "jake", "name": "Jake"}]},
                        {"t": "closed", "why": "closed"})
        taken = self.places.taken[0]
        self.assertEqual((taken["id"], taken["rank"], taken["unclaimed"]), ("room1", [chat.me, "jake"], ["f1"]))
        self.assertEqual({line["id"]: line["owner"] == chat.token for line in taken["lines"]}, {"f1": False, mine: True})
        self.assertEqual((chat.relay, chat.status), (self.places.relays[-1], "Finn left, so it's your room now."))
        self.assertEqual(self.places.clients[-1].place["url"], "ws://127.0.0.1:2/room")
        self.assertIn(mine, self.places.clients[-1].mine)   # its own lines, told to the room again

    def test_the_others_find_it_on_its_new_pc(self):
        chat = self.chat
        self.enter(("finn", "jake", "henry"))
        self.mouse("down", 50, 50)
        self.mouse("up", 50, 50)
        mine = self.sent()[0]["id"]
        self.relay_says({"t": "moving", "to": "jake", "people": [{"id": "jake", "name": "Jake"}]},
                        {"t": "closed", "why": "closed"})
        self.assertEqual(self.places.taken, [])
        chat.tick()
        self.found([{"id": "room9", "room": "Someone's room", "people": 1, "url": "ws://x:1/room", "where": "home"}])
        self.clock.now += app.FIND_EVERY
        chat.tick()
        self.found([{"id": "room1", "room": "Jake's room", "people": 1, "url": "ws://192.168.1.7:41234/room",
                     "where": "home"}])
        self.assertEqual(self.places.clients[-1].place["url"], "ws://192.168.1.7:41234/room")
        self.assertIn(mine, self.places.clients[-1].mine)

    def test_a_room_that_doesnt_come_back_has_closed(self):
        chat = self.chat
        self.enter(("finn", "jake", "henry"))
        self.relay_says({"t": "moving", "to": "jake", "people": []}, {"t": "closed", "why": "closed"})
        for _ in range(int(app.FIND_FOR / app.FIND_EVERY) + 2):
            chat.tick()
            if chat.looking:
                self.found([])
            self.clock.now += app.FIND_EVERY
        self.assertEqual((chat.view, chat.status), ("lobby", "That room has closed."))

    def test_when_the_oldest_goes_without_a_word_the_next_looks_then_takes_it_over(self):
        chat = self.chat
        self.enter(("finn", "henry", "jake"))
        self.relay_says({"t": "closed", "why": "ConnectionClosedError"})   # Finn's PC went off
        chat.tick()
        self.found(None)                     # no network here at all: it's not this BMO's to open
        self.assertEqual(self.places.taken, [])
        self.clock.now += app.FIND_EVERY
        chat.tick()
        self.found([])                       # it's nowhere: this BMO's now
        self.assertEqual(self.places.taken[0]["rank"], [chat.me, "jake"])

    def test_the_last_one_out_closes_the_room(self):
        self.enter(("finn", "henry"))
        self.relay_says({"t": "people", "room": "Henry's room", "people": [{"id": self.chat.me, "name": "Henry"}]})
        self.relay_says({"t": "closed", "why": "closed"})    # its relay went without a word, and nobody's next
        self.assertEqual((self.chat.view, self.chat.status), ("lobby", "That room has closed."))

    def test_a_full_room_goes_back_to_the_list(self):
        self.chat.join(FINNS_ROOM)
        self.relay_says({"t": "error", "why": "the room is full"}, {"t": "closed", "why": "closed"})
        self.assertEqual((self.chat.view, self.chat.status), ("lobby", "That room is full."))

    def test_the_relay_on_the_internet_away_is_tried_again(self):
        chat = self.chat
        self.enter(place={"id": "room5", "room": "Finn's room", "url": None, "where": "internet"})
        self.relay_says({"t": "closed", "why": "ConnectionRefusedError"})
        self.assertEqual(chat.status, "No relay: it's away or the address is wrong. Trying again in 5 seconds.")
        self.mouse("down", 10, 10)
        self.assertEqual((chat.pen, chat.status), (None, app.NOT_IN))
        self.clock.now += 5
        chat.tick()
        self.assertEqual(len(self.places.clients), 2)
        self.relay_says({"t": "closed", "why": "ConnectionRefusedError"})
        self.assertIn("Trying again in 10 seconds.", chat.status)


class TheSettings(unittest.TestCase):
    def test_the_name_and_the_relay_on_the_internet_kept_together(self):
        settings = Path(tempfile.mkdtemp()) / "drawing-chat.json"
        self.assertEqual((app.remembered_name(settings), app.saved_internet_relay(settings)), ("", None))
        settings.write_text('{"relay": "wss://bmo-chat.example.workers.dev", "key": "k1"}')
        app.Places(settings).remember_name("Finn")
        self.assertEqual(json.loads(settings.read_text()),
                         {"relay": "wss://bmo-chat.example.workers.dev", "key": "k1", "name": "Finn"})
        self.assertEqual(app.remembered_name(settings), "Finn")
        self.assertEqual(app.saved_internet_relay(settings), "wss://bmo-chat.example.workers.dev")
        self.assertEqual(app.relay_url("wss://bmo-chat.example.workers.dev/", "room5", settings),
                         "wss://bmo-chat.example.workers.dev/room/room5?key=k1")   # the key it has: no asking
        settings.write_text('{"relay": "wss://bmo-chat.example.workers.dev"}')
        self.assertIsNone(app.saved_internet_relay(settings))  # no key kept: not joined after all
        settings.write_text("not json")
        self.assertEqual((app.remembered_name(settings), app.saved_internet_relay(settings)), ("", None))

    def test_a_home_relay_needs_no_key(self):
        self.assertEqual(app.relay_url("ws://192.168.1.5:8765/", "x", Path(tempfile.mkdtemp()) / "s.json"),
                         "ws://192.168.1.5:8765/room")

    def test_the_rooms_on_the_internet(self):
        settings = Path(tempfile.mkdtemp()) / "drawing-chat.json"
        settings.write_text('{"relay": "wss://bmo-chat.example.workers.dev", "key": "k1"}')
        reply = mock.MagicMock()
        reply.__enter__.return_value = reply
        reply.read.return_value = json.dumps({"rooms": [{"id": "room5", "room": "Finn's room", "people": 2},
                                                        {"id": "bad id!", "room": "X", "people": 1}]}).encode()
        with mock.patch.object(app.urllib.request, "urlopen", return_value=reply) as opened:
            rooms = app.internet_rooms("wss://bmo-chat.example.workers.dev", settings)
        self.assertEqual(opened.call_args[0][0], "https://bmo-chat.example.workers.dev/rooms?key=k1")
        self.assertEqual(rooms, [{"id": "room5", "room": "Finn's room", "people": 2, "url": None, "where": "internet"}])

    def test_one_chat_at_a_time(self):
        source = (ROOT / "drawing_chat_app.py").read_text()
        self.assertIn("own_apps.one_copy(own_apps.DRAWING_CHAT)", source.split('if __name__ == "__main__":')[1])


@unittest.skipUnless(dc.available(), "needs the websockets package")
class RealWindowsPassingARoomAlong(unittest.TestCase):
    """Real windows' canvases, real clients, real relays on this PC and real asking for rooms (on a port of the
    test's own): one opens a room, the others join, and when its oldest leaves the room moves on with its picture."""

    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode(app.layout(2)[1])

    def setUp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
            free.bind(("", 0))
            self.ask = free.getsockname()[1]
        self.windows = {}

    def tearDown(self):
        for chat in self.windows.values():
            chat.close()

    def window(self, name):
        places = app.Places(Path(tempfile.mkdtemp()) / "s.json", ask_port=self.ask, to="127.0.0.1", host="127.0.0.1",
                            relay_ports=(0,))
        places.remember_firewall_asked()   # a PC that has opened rooms before: Windows' own question is behind it
        self.windows[name] = app.DrawingChat(places, name, ask_name=False)
        return self.windows[name]

    def until(self, check, seconds=8.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for chat in list(self.windows.values()):
                chat.tick()
                chat.take_in()
            if check():
                return
            time.sleep(0.02)
        raise AssertionError("not in time")

    def join_the_room(self, chat):
        chat.rooms = None
        chat._look()
        self.until(lambda: bool(chat.rooms))
        chat.join(chat.rooms[0])
        self.until(lambda: chat.joined)

    @staticmethod
    def drag(chat, points):
        at = [(chat.canvas.left + x * chat.scale, chat.canvas.top + y * chat.scale) for x, y in points]
        chat.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=at[0]))
        for pos in at[1:]:
            chat.handle(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(1, 1), buttons=(1, 0, 0)))
        chat.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=at[-1]))

    def test_a_room_passed_along_keeps_its_picture_and_takes_its_new_oldests_name(self):
        henry, finn, jake = self.window("Henry"), self.window("Finn"), self.window("Jake")
        henry.open_room()
        self.until(lambda: henry.joined and henry.room_name == "Henry's room")
        self.join_the_room(finn)
        self.join_the_room(jake)
        self.until(lambda: [p["name"] for p in jake.people] == ["Henry", "Finn", "Jake"])
        self.drag(henry, [(20, 20), (60, 40), (100, 20)])
        self.drag(jake, [(20, 100), (60, 120)])
        self.until(lambda: all(len(chat.lines) == 2 for chat in (henry, finn, jake)))
        henry.leave()                      # the oldest goes: Finn's BMO runs it now
        self.until(lambda: finn.relay is not None and finn.joined and jake.joined and len(jake.people) == 2)
        for chat in (finn, jake):
            self.assertEqual((chat.room_name, len(chat.lines), pixel(chat, 60, 40)), ("Finn's room", 2, dc.PALETTE[1]))
        self.assertEqual(jake.status, "Henry left, so it's Finn's room now.")
        self.assertEqual(finn.status, "Henry left, so it's your room now.")
        jake.undo()                        # his line is still his after the move
        self.until(lambda: len(finn.lines) == 1)
        self.until(lambda: bool(henry.rooms) and henry.rooms[0]["room"] == "Finn's room")   # Henry sees it listed
        finn.relay.stop()                  # Finn's PC goes off without a word: Jake's the oldest left
        del self.windows["Finn"]
        self.until(lambda: jake.relay is not None and jake.joined, seconds=15)
        self.assertEqual((jake.room_name, len(jake.lines)), ("Jake's room", 1))
        jake.leave()                       # the last one out: the room's gone
        henry.rooms = None
        henry._look()
        self.until(lambda: henry.rooms is not None)
        self.assertEqual(henry.rooms, [])

    def test_a_full_canvas_takes_its_oldest_lines_off_in_every_window(self):
        with mock.patch.object(dc, "MAX_POINTS", 300), mock.patch.object(dc, "SPARE_POINTS", 20):
            henry, finn = self.window("Henry"), self.window("Finn")
            henry.open_room()
            self.until(lambda: henry.joined)
            self.join_the_room(finn)
            for row in range(5):    # five lines of 100 points on a canvas of 300
                self.drag(henry, [(x, 20 + row * 30) for x in range(10, 110)])
                self.until(lambda: not henry.wet and henry.lines and finn.lines and
                           henry.lines[-1]["id"] == finn.lines[-1]["id"] and henry.lines[-1]["p"][1] == 20 + row * 30)
            kept = [line["id"] for line in henry.relay.room.lines]
            self.until(lambda: [line["id"] for line in henry.lines] == kept == [line["id"] for line in finn.lines])
            self.assertEqual(len(kept), 3)                          # the first two came off, for both
            for chat in (henry, finn):
                self.assertEqual([pixel(chat, 50, 20 + row * 30) for row in range(5)],
                                 [dc.PALETTE[0]] * 2 + [dc.PALETTE[1]] * 3)


if __name__ == "__main__":
    unittest.main()
