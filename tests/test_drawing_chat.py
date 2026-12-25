"""BMO's drawing chat (roadmap #6, 2026-12-22; one shared canvas, and rooms named after people, since 2026-12-23): the
relay's rules on BMO's side, the same moves through both relays' rules (chat_relay/protocol.js), BMOs drawing together
through a room's relay at home, the room handed to the next oldest, and rooms found on the home network."""
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import drawing_chat as dc  # noqa: E402


def ink(line_id, p, c=1, s=2):
    return {"t": "ink", "id": line_id, "c": c, "s": s, "p": p}


def member(name, n):
    return {"id": name.lower(), "name": name, "token": str(n) * 32, "conn": f"conn{n}", "key": f"key{n}"}


HENRY, FINN, JAKE = member("Henry", 1), member("Finn", 2), member("Jake", 3)


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(("", 0))
        return free.getsockname()[1]


class TheRules(unittest.TestCase):
    def test_same_as_the_relays(self):
        self.assertEqual(dc.clean_ink({**ink("x1", [0, 0, 10, 10]), "extra": 1}), ink("x1", [0, 0, 10, 10]))
        for bad in (ink("x", []), ink("x", [dc.WIDTH, 0]), ink("x", [0, -1]), ink("x", [0, 0, 1]), ink("x", [0.5, 0]),
                    ink("x", [0, 0], 8), ink("x", [0, 0], 1, 9), ink("x", [0, 0], 1, 0),
                    ink("x", [1] * (2 * dc.MAX_PIECE + 2)), ink("", [0, 0]), ink("no spaces", [0, 0]),
                    ink("x" * 25, [0, 0]), {**ink("x", [0, 0]), "t": "draw"}, None, ink("x", [True, 0]),
                    ink("x", [0, 0], True)):
            self.assertIsNone(dc.clean_ink(bad), str(bad)[:60])
        self.assertEqual(dc.clean_name("Henry <script>"), "Henry script")
        self.assertEqual(dc.clean_name(""), "BMO friend")
        self.assertEqual(len(dc.clean_name("x" * 40)), 16)
        # from the relay a whole finished line may come, with who drew it
        line = {"t": "done", "id": "x", "by": "Finn", "c": 1, "s": 1, "p": [1, 1] * dc.MAX_LINE}
        self.assertEqual(dc.clean_drawn(line)["by"], "Finn")
        self.assertIsNone(dc.clean_drawn({**line, "p": [1, 1] * (dc.MAX_LINE + 1)}))

    def test_names_typed_and_rooms_shown(self):
        self.assertEqual(dc.given_name("  Finn  "), "Finn")
        self.assertIsNone(dc.given_name("  <>  "))    # nothing's left of it: no name
        self.assertIsNone(dc.given_name(""))
        self.assertEqual(dc.clean_room("Finn's room<script>"), "Finn's roomscript")
        self.assertEqual(len(dc.clean_room("x" * 50)), 30)

    def test_the_numbers_match_protocol_js(self):
        text = (ROOT / "chat_relay" / "protocol.js").read_text()
        for name, value in (("WIDTH", dc.WIDTH), ("HEIGHT", dc.HEIGHT), ("COLORS", len(dc.PALETTE)),
                            ("MAX_PIECE", dc.MAX_PIECE), ("MAX_LINE", dc.MAX_LINE), ("MAX_LINES", dc.MAX_LINES),
                            ("MAX_POINTS", dc.MAX_POINTS), ("MAX_PEOPLE", dc.MAX_PEOPLE),
                            ("SPARE_POINTS", dc.SPARE_POINTS), ("SPARE_LINES", dc.SPARE_LINES)):
            self.assertRegex(text, rf"export const {name} = {value};", name)
        self.assertIn("export const MAX_BYTES = 8 * 1024;", text)
        self.assertEqual(dc.MAX_BYTES, 8 * 1024)
        budgets = ", ".join(f"{kind}: [{size}, {rate}]" for kind, (size, rate) in dc.BUDGETS.items())
        self.assertIn("export const BUDGETS = { " + budgets + " };", text)
        self.assertNotIn("ROOMS", text)   # rooms A to D are gone: rooms are people's now

    def test_a_budget(self):
        budget = dc.Budget(3, 2)
        self.assertEqual([budget.take(10) for _ in range(4)], [True, True, True, False])
        self.assertEqual([budget.take(10.5), budget.take(10.5)], [True, False])   # half a second: one more

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_relays_own_tests(self):
        done = subprocess.run(["node", "--test", str(ROOT / "chat_relay")], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout[-800:] + done.stderr[-400:])


class TheRoom(unittest.TestCase):
    def test_a_line_shows_while_its_drawn_and_comes_back_to_everyone_finished(self):
        room = dc.Room()
        self.assertEqual(room.handle(HENRY, ink("l1", [1, 1, 5, 5], 2, 3), 0),
                         [(dc.OTHERS, {"t": "ink", "id": "l1", "by": "Henry", "c": 2, "s": 3, "p": [1, 1, 5, 5]})])
        room.handle(HENRY, ink("l1", [9, 9], 7, 8), 0.05)     # its color and size stay the first piece's
        self.assertEqual(room.handle(FINN, ink("l1", [2, 2]), 0.05)[0][1]["why"], "that line isn't yours")
        self.assertEqual(room.handle(HENRY, {"t": "end", "id": "l1"}, 0.1),
                         [(dc.ALL, {"t": "done", "id": "l1", "by": "Henry", "c": 2, "s": 3, "p": [1, 1, 5, 5, 9, 9]})])
        self.assertEqual(room.handle(HENRY, ink("l1", [3, 3]), 0.2)[0][1]["why"], "that line is finished")
        self.assertEqual(room.replay(), [{"t": "done", "id": "l1", "by": "Henry", "c": 2, "s": 3,
                                          "p": [1, 1, 5, 5, 9, 9]}])

    def test_your_own_lines_to_take_back_and_no_clearing_for_everyone(self):
        room = dc.Room()
        room.handle(HENRY, ink("l1", [1, 1]), 0)
        room.handle(HENRY, {"t": "end", "id": "l1"}, 0)
        room.handle(FINN, ink("f1", [2, 2]), 0)
        self.assertEqual(room.handle(FINN, {"t": "undo", "id": "l1"}, 0)[0][1]["why"], "nothing to take back")
        self.assertEqual(room.handle(HENRY, {"t": "undo", "id": "l1"}, 0),
                         [(dc.ALL, {"t": "undo", "id": "l1", "by": "Henry"})])
        # nobody clears the canvas for everyone (the owner's call, 2026-12-23)
        self.assertEqual(room.handle(FINN, {"t": "clear"}, 0), [(dc.ME, {"t": "error", "why": "not a message"})])
        self.assertEqual(room.points, 1)
        self.assertNotIn("clear", dc.BUDGETS)

    def test_a_full_canvas_takes_off_its_oldest_lines_a_few_at_a_time(self):
        def old(i, points):
            return {"id": f"old{i}", "by": "Jake", "c": 1, "s": 1, "p": [1, 1] * points, "owner": "j" * 32}
        room = dc.Room("", [old(i, 100) for i in range(dc.MAX_POINTS // 100)])   # full of points
        self.assertEqual(room.points, dc.MAX_POINTS)
        sent = room.handle(HENRY, ink("l1", [5, 5]), 0)
        self.assertEqual([(to, m["id"]) for to, m in sent if m["t"] == "gone"],
                         [(dc.ALL, "old0"), (dc.ALL, "old1"), (dc.ALL, "old2")])   # room for it, and 200 to spare
        self.assertEqual(sent[-1][1]["t"], "ink")
        self.assertLessEqual(room.points + dc.SPARE_POINTS, dc.MAX_POINTS)
        self.assertFalse([m for _, m in room.handle(HENRY, ink("l1", [6, 6]), 0.1) if m["t"] == "gone"])
        self.assertEqual([line["id"] for line in room.lines[:2]], ["old3", "old4"])
        lines = dc.Room("", [old(i, 1) for i in range(dc.MAX_LINES)])          # full of lines
        self.assertEqual(len([m for _, m in lines.handle(FINN, ink("f1", [5, 5]), 0) if m["t"] == "gone"]), 11)

    def test_lines_kept_from_before_keep_to_the_rules(self):
        good = {"id": "k1", "by": "Jake", "c": 1, "s": 1, "p": [1, 1], "owner": "j" * 32}
        room = dc.Room("", [good, {**good, "id": "k2", "owner": "short"}, {**good, "p": [999, 1]}, good, "junk"])
        self.assertEqual([line["id"] for line in room.lines], ["k1"])
        self.assertEqual(dc.Room("", {"not": "a list"}).lines, [])

    def test_a_room_is_its_oldest_members_and_goes_to_the_next_oldest(self):
        # named after its oldest member, handed to the next oldest with their name, deleted when empty (2026-12-23)
        room = dc.Room("room1", [{"id": "k1", "by": "Old", "c": 1, "s": 1, "p": [1, 1], "owner": "o" * 32}])
        self.assertEqual(room.name, "")
        sent = room.join(dict(HENRY))
        self.assertEqual(sent[0], (dc.ME, {"t": "welcome", "id": "room1", "you": "henry"}))
        self.assertEqual(sent[1], (dc.ALL, {"t": "people", "room": "Henry's room",
                                            "people": [{"id": "henry", "name": "Henry"}]}))
        self.assertEqual(sent[2][1]["t"], "done")                 # and the canvas
        room.join(dict(FINN))
        room.join(dict(JAKE))
        room.handle(HENRY, ink("h1", [5, 5]), 0)
        sent = room.leave(HENRY)
        self.assertEqual(sent[0][1]["t"], "done")                 # what he was drawing stays, finished
        self.assertEqual(sent[1], (dc.ALL, {"t": "people", "room": "Finn's room", "people": [
            {"id": "finn", "name": "Finn"}, {"id": "jake", "name": "Jake"}]}))
        self.assertEqual(room.leave(HENRY), [])                   # gone already
        room.leave(JAKE)
        self.assertEqual(room.name, "Finn's room")
        self.assertEqual(room.leave(FINN), [])                    # the last one: nothing to tell anyone
        self.assertEqual(room.members, [])                         # and the room's to be deleted

    def test_after_a_hand_off_everyone_keeps_their_place(self):
        room = dc.Room("room1", rank=["finn", "jake", "bea"])
        bea, newcomer = member("Bea", 4), member("Amy", 5)
        for who in (dict(bea), dict(newcomer), dict(JAKE), dict(FINN)):   # back in any order
            room.join(who)
        self.assertEqual([m["name"] for m in room.members], ["Finn", "Jake", "Bea", "Amy"])
        self.assertEqual(room.name, "Finn's room")


MOVES = [
    {"join": "henry"}, {"join": "finn"}, {"join": "jake"},
    {"who": "henry", "do": ink("a1", [1, 1, 5, 5], 2, 3), "now": 0},
    {"who": "henry", "do": ink("a1", [9, 9]), "now": 0.05},
    {"who": "finn", "do": ink("a1", [2, 2]), "now": 0.05},
    {"who": "finn", "do": ink("b1", [100, 100], 4, 1), "now": 0.06},
    {"who": "henry", "do": {"t": "end", "id": "a1"}, "now": 0.1},
    {"who": "finn", "do": ink("a1", [3, 3]), "now": 0.2},
    {"who": "finn", "do": {"t": "undo", "id": "a1"}, "now": 0.2},
    {"who": "henry", "do": {"t": "undo", "id": "a1"}, "now": 0.3},
    {"who": "henry", "do": {"t": "undo", "id": "a1"}, "now": 0.3},
    {"who": "jake", "do": {"t": "end", "id": "zz"}, "now": 0.3},
    {"who": "jake", "do": ink("bad id!", [1, 1]), "now": 0.3},
    {"who": "jake", "do": ink("j1", [1, 1], 9), "now": 0.3},
    {"who": "jake", "do": {"t": "end", "id": 5}, "now": 0.3},
    {"who": "jake", "do": {"t": "hello", "name": "again"}, "now": 0.3},
    {"who": "jake", "do": ["not", "a", "message"], "now": 0.3},
    {"replay": True},
    {"who": "finn", "do": ink("b2", [50, 50, 51, 51]), "now": 0.4},
    {"who": "finn", "do": {"t": "clear"}, "now": 0.5},
    *[{"who": "henry", "do": ink("h2", [i % 256, 7]), "now": 1.0} for i in range(62)],
    *[{"who": "jake", "do": ink("j2", [3, 3] * 200), "now": 2.0 + i} for i in range(11)],
    {"who": "jake", "do": {"t": "end", "id": "j2"}, "now": 20},
    {"leave": "finn"},
    {"leave": "henry"},
    {"join": "finn"},
    {"replay": True},
]


@unittest.skipUnless(shutil.which("node"), "needs node")
class SameAsTheRelay(unittest.TestCase):
    """Every move through Room here and through chat_relay/protocol.js's: the same messages to the same people."""

    def both(self, moves, kept=(), rank=()):
        """The moves through Room here and through protocol.js's, compared message by message; what was sent here."""
        members = {"henry": HENRY, "finn": FINN, "jake": JAKE}
        room = dc.Room("room1", list(kept), list(rank))
        here = []
        for move in moves:
            if move.get("replay"):
                here.append(room.replay())
            elif move.get("join"):
                here.append(room.join(dict(members[move["join"]])))
            elif move.get("leave"):
                here.append(room.leave(members[move["leave"]]))
            else:
                here.append(room.handle(members[move["who"]], move["do"], move["now"]))
        here = json.loads(json.dumps({"sent": here, "points": room.points, "lines": len(room.lines),
                                      "name": room.name, "people": [m["id"] for m in room.members]}))
        done = subprocess.run(["node", str(ROOT / "tests" / "drawing_chat_moves.mjs")], capture_output=True, text=True,
                              input=json.dumps({"id": "room1", "lines": list(kept), "rank": list(rank),
                                                "members": members, "moves": moves}), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        there = json.loads(done.stdout)
        self.assertEqual(len(here["sent"]), len(there["sent"]))
        for i, (mine, theirs) in enumerate(zip(here["sent"], there["sent"])):
            self.assertEqual(mine, theirs, f"move {i}: {moves[i]}"[:200])
        self.assertEqual({k: v for k, v in here.items() if k != "sent"}, {k: v for k, v in there.items() if k != "sent"})
        return here["sent"]

    def test_the_same_moves_send_the_same(self):
        kept = [{"id": "k1", "by": "Old", "c": 5, "s": 4, "p": [7, 7, 8, 8], "owner": "o" * 32},
                {"id": "k2", "by": "Old", "c": 5, "s": 4, "p": [7, 7], "owner": "nope"},
                {"id": "k1", "by": "Twice", "c": 5, "s": 4, "p": [7, 7], "owner": "o" * 32}]
        sent = self.both(MOVES, kept)
        # and the moves did what they're for
        messages = [m for sends in sent for m in sends if isinstance(m, list)]
        whys = [m[1].get("why") for m in messages]
        for why in ("that line isn't yours", "that line is finished", "nothing to take back", "that line breaks a rule",
                    "not a message", "slow down", "that line is long enough"):
            self.assertIn(why, whys)
        self.assertIn(["me", {"t": "gone", "id": "zz"}], messages)
        rooms = [m[1]["room"] for m in messages if m[1].get("t") == "people"]
        self.assertEqual(rooms, ["Henry's room"] * 3 + ["Henry's room", "Jake's room", "Jake's room"])

    def test_a_hand_off_keeps_everyones_place_the_same_way(self):
        sent = self.both([{"join": "jake"}, {"join": "henry"}, {"join": "finn"}, {"leave": "jake"}, {"replay": True}],
                         rank=["finn", "jake", "henry"])
        self.assertEqual(sent[2][1][1]["room"], "Finn's room")

    def test_a_full_canvas_makes_room_the_same_way(self):
        kept = [{"id": f"k{i}", "by": "Old", "c": 2, "s": 2, "p": [i % 256, 9] * 500, "owner": "o" * 32}
                for i in range(dc.MAX_POINTS // 500)]
        moves = [*[{"who": "henry", "do": ink("h1", [i % 256, 50] * 40), "now": i * 0.05} for i in range(40)],
                 {"who": "henry", "do": {"t": "end", "id": "h1"}, "now": 2.5},
                 {"who": "finn", "do": {"t": "undo", "id": "k0"}, "now": 2.6},
                 *[{"who": "finn", "do": ink(f"f{i}", [i, i]), "now": 3 + i} for i in range(5)],
                 {"replay": True}]
        sent = self.both(moves, kept)
        gone = [m[1]["id"] for sends in sent for m in sends if isinstance(m, list) and m[1]["t"] == "gone"]
        self.assertEqual(gone[:4], ["k0", "k1", "k2", "k3"])   # the oldest first
        self.assertTrue(4 <= len(gone) < 10, gone)


@unittest.skipUnless(dc.available(), "needs the websockets package")
class BMOsDrawingTogether(unittest.TestCase):
    def setUp(self):
        self.relay = dc.LocalRelay(room_id="room1")
        self.port = self.relay.start()
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.relay.stop()

    def join(self, name, port=None, **kwargs):
        heard = queue.Queue()
        client = dc.Client(f"ws://127.0.0.1:{port or self.port}/room", name, heard.put, **kwargs)
        client.start()
        self.clients.append(client)
        self.assertEqual(self.next(heard, "welcome")["id"], "room1" if port is None else self.next_id)
        return client, heard

    @staticmethod
    def next(heard, kind, seconds=5.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                message = heard.get(timeout=0.2)
            except queue.Empty:
                continue
            if message.get("t") == kind:
                return message
        raise AssertionError(f"no {kind} within {seconds} s")

    def test_a_line_reaches_the_others_while_its_drawn_and_everyone_who_comes_later(self):
        henry, henry_heard = self.join("Henry", me="henry")
        self.assertEqual(self.next(henry_heard, "people")["room"], "Henry's room")
        finn, finn_heard = self.join("Finn", me="finn")
        self.assertEqual([p["name"] for p in self.next(henry_heard, "people")["people"]], ["Henry", "Finn"])
        self.assertTrue(henry.send(ink("h1", [10, 10, 20, 20], 2, 3)))
        self.assertEqual(self.next(finn_heard, "ink"),
                         {"t": "ink", "id": "h1", "by": "Henry", "c": 2, "s": 3, "p": [10, 10, 20, 20]})
        henry.send(ink("h1", [30, 30], 2, 3))
        self.assertEqual(self.next(finn_heard, "ink")["p"], [30, 30])
        henry.send({"t": "end", "id": "h1"})
        self.assertEqual(self.next(finn_heard, "done")["p"], [10, 10, 20, 20, 30, 30])
        self.assertEqual(self.next(henry_heard, "done")["id"], "h1")     # the drawer too: it's on the canvas
        finn.send(ink("f1", [5, 5], 3, 1))                                # Finn still drawing his
        self.next(henry_heard, "ink")
        jake, jake_heard = self.join("Jake")
        self.assertEqual(self.next(jake_heard, "done")["p"], [10, 10, 20, 20, 30, 30])
        self.assertEqual(self.next(jake_heard, "ink")["id"], "f1")
        while not henry_heard.empty():
            self.assertNotEqual(henry_heard.get()["t"], "ink", "his own line came back to him while drawing")

    def test_the_oldest_leaving_makes_it_the_next_oldests_room(self):
        henry, henry_heard = self.join("Henry", me="henry")
        _, finn_heard = self.join("Finn", me="finn")
        _, jake_heard = self.join("Jake", me="jake")
        henry.close()
        people = self.next(finn_heard, "people")
        while [p["id"] for p in people["people"]] != ["finn", "jake"]:
            people = self.next(finn_heard, "people")
        self.assertEqual(people["room"], "Finn's room")

    def test_handing_off_tells_who_runs_it_next_and_closes(self):
        henry, henry_heard = self.join("Henry", me="henry")
        _, finn_heard = self.join("Finn", me="finn")
        _, jake_heard = self.join("Jake", me="jake")
        self.assertEqual(self.relay.hand_off("henry"), "finn")
        moving = self.next(jake_heard, "moving")
        self.assertEqual((moving["to"], [p["id"] for p in moving["people"]]), ("finn", ["finn", "jake"]))
        self.next(finn_heard, "closed")
        self.next(jake_heard, "closed")
        alone = dc.LocalRelay(room_id="room2")
        alone.start()
        self.assertIsNone(alone.hand_off("nobody"))   # nobody left: the room's gone

    def test_after_a_hand_off_your_own_lines_are_yours_again(self):
        mine = {"id": "h1", "by": "Henry", "c": 1, "s": 1, "p": [1, 1], "owner": "x" * 32}
        theirs = {**mine, "id": "f1", "by": "Finn"}
        moved = dc.LocalRelay(room_id="room9", lines=[mine, theirs], rank=["finn", "henry"], unclaimed=["h1", "f1"])
        port = moved.start()
        self.next_id = "room9"
        try:
            henry, heard = self.join("Henry", port=port, me="henry", mine=["h1", "f1"][:1])
            henry.send({"t": "undo", "id": "h1"})
            self.assertEqual(self.next(heard, "undo")["id"], "h1")
            henry.send({"t": "undo", "id": "f1"})
            self.assertEqual(self.next(heard, "error")["why"], "nothing to take back")   # Finn's, until he's back
        finally:
            moved.stop()

    def test_a_relay_thats_away_says_so(self):
        heard = queue.Queue()
        client = dc.Client("ws://127.0.0.1:9/room", "Henry", heard.put, open_timeout=2)
        client.start()
        self.assertEqual(self.next(heard, "closed")["t"], "closed")
        self.assertFalse(client.send(ink("h1", [1, 1])))
        broken = dc.Client(lambda: 1 / 0, "Henry", heard.put)   # its address couldn't be had (an internet key)
        broken.start()
        self.assertEqual(self.next(heard, "closed")["why"], "ZeroDivisionError")

    def test_a_full_room_says_so(self):
        with mock.patch.object(dc, "MAX_PEOPLE", 2):
            self.join("Henry")
            self.join("Finn")
            heard = queue.Queue()
            third = dc.Client(f"ws://127.0.0.1:{self.port}/room", "Jake", heard.put)
            third.start()
            self.clients.append(third)
            self.assertEqual(self.next(heard, "error")["why"], "the room is full")
            self.next(heard, "closed")

    def test_two_rooms_dont_see_each_other(self):
        other = dc.LocalRelay(room_id="room2")
        port = other.start()
        self.next_id = "room2"
        try:
            henry, _ = self.join("Henry")
            _, bea_heard = self.join("Bea", port=port)
            henry.send(ink("h1", [1, 1]))
            with self.assertRaises(AssertionError):
                self.next(bea_heard, "ink", seconds=0.8)
        finally:
            other.stop()

    def test_a_same_id_is_kept_and_a_taken_one_isnt(self):
        _, heard = self.join("Henry", me="henry")
        heard2 = queue.Queue()
        twin = dc.Client(f"ws://127.0.0.1:{self.port}/room", "Twin", heard2.put, me="henry")
        twin.start()
        self.clients.append(twin)
        self.assertNotEqual(self.next(heard2, "welcome")["you"], "henry")


class FindingRoomsAtHome(unittest.TestCase):
    def test_a_bmo_at_home_finds_a_room_open_there(self):
        port = free_udp_port()
        self.assertEqual(dc.find_rooms_at_home(port, wait=0.3, to="127.0.0.1"), [])   # nobody's
        self.assertIsNone(dc.find_rooms_at_home(port, wait=0.3, to="256.1.1.1"))      # no network to ask
        relay = dc.LocalRelay(room_id="room0")
        try:
            relay.start()
            self.assertTrue(relay.answer_home(port, "127.0.0.1"))   # only this PC: no firewall question on Windows
            self.assertEqual(dc.find_rooms_at_home(port, wait=0.5, to="127.0.0.1"), [])   # an empty room doesn't answer
            relay.room.join({"id": "x", "name": "Henry", "token": "t" * 32, "conn": "c", "key": "c"})
            self.assertEqual(dc.find_rooms_at_home(port, wait=0.8, to="127.0.0.1"), [
                {"id": "room0", "room": "Henry's room", "people": 1, "url": f"ws://127.0.0.1:{relay.port}/room",
                 "where": "home"}])
        finally:
            relay.stop()

    def test_rooms_on_one_pc_all_answer_the_home_network(self):
        if os.name == "nt":   # the home network itself, which brings up Windows Firewall's question (2026-12-24)
            self.skipTest("Windows asks its firewall first")
        port = free_udp_port()
        if dc.find_rooms_at_home(port, wait=0.2) is None:
            self.skipTest("no home network to ask")
        rooms = [dc.LocalRelay(room_id=f"room{i}") for i in range(2)]
        try:
            for i, relay in enumerate(rooms):
                relay.start()
                self.assertTrue(relay.answer_home(port))   # rooms on one PC share the port
                relay.room.join({"id": "x", "name": ("Henry", "Finn")[i], "token": "t" * 32, "conn": "c", "key": "c"})
            found = sorted(dc.find_rooms_at_home(port, wait=0.8), key=lambda r: r["id"])
            self.assertEqual([(r["id"], r["room"]) for r in found], [("room0", "Henry's room"), ("room1", "Finn's room")])
        finally:
            for relay in rooms:
                relay.stop()


if __name__ == "__main__":
    unittest.main()
