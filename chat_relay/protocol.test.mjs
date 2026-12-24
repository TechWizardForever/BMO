// node --test chat_relay/   (Node 18+)
import test from "node:test";
import assert from "node:assert/strict";
import { Budget, cleanInk, cleanName, Room, MAX_LINE, MAX_LINES, MAX_PIECE, MAX_POINTS, SPARE_POINTS, WIDTH }
  from "./protocol.js";

const ink = (id, p, c = 1, s = 2) => ({ t: "ink", id, c, s, p });
const member = (name, n) => ({ id: name.toLowerCase(), name, token: String(n).repeat(32), conn: `conn${n}`,
  key: `key${n}` });
const henry = member("Henry", 1), finn = member("Finn", 2);

test("a piece of a line within the rules goes through, trimmed to what's needed", () => {
  assert.deepEqual(cleanInk({ ...ink("x1", [0, 0, 10, 10]), extra: "dropped" }), ink("x1", [0, 0, 10, 10]));
});

test("anything off the canvas, out of the palette or too long is refused", () => {
  for (const bad of [
    ink("x", []), ink("x", [WIDTH, 0]), ink("x", [0, -1]), ink("x", [0, 0, 1]), ink("x", [0.5, 0]),
    ink("x", [0, 0], 8), ink("x", [0, 0], 1, 9), ink("x", [0, 0], 1, 0), ink("x", Array(2 * MAX_PIECE + 2).fill(1)),
    ink("", [0, 0]), ink("no spaces", [0, 0]), ink("x".repeat(25), [0, 0]), { ...ink("x", [0, 0]), t: "draw" }, null,
  ]) assert.equal(cleanInk(bad), null, JSON.stringify(bad)?.slice(0, 60));
});

test("names are short and plain", () => {
  assert.equal(cleanName("Henry <script>"), "Henry script");
  assert.equal(cleanName(""), "BMO friend");
  assert.equal(cleanName("x".repeat(40)).length, 16);
});

test("a budget: so many at once, then so many a second", () => {
  const budget = new Budget(3, 2);
  for (let i = 0; i < 3; i++) assert.ok(budget.take(10));
  assert.equal(budget.take(10), false);
  assert.ok(budget.take(10.5));            // half a second: one more
  assert.equal(budget.take(10.5), false);
});

test("a line shows to the others while it's drawn and comes back to everyone when it's finished", () => {
  const room = new Room();
  assert.deepEqual(room.handle(henry, ink("l1", [1, 1, 5, 5], 2, 3), 0),
    [["others", { t: "ink", id: "l1", by: "Henry", c: 2, s: 3, p: [1, 1, 5, 5] }]]);
  assert.deepEqual(room.handle(henry, ink("l1", [9, 9], 7, 8), 0.05),   // its color and size stay the first piece's
    [["others", { t: "ink", id: "l1", by: "Henry", c: 2, s: 3, p: [9, 9] }]]);
  assert.equal(room.handle(finn, ink("l1", [2, 2]), 0.05)[0][1].why, "that line isn't yours");
  assert.deepEqual(room.handle(henry, { t: "end", id: "l1" }, 0.1),
    [["all", { t: "done", id: "l1", by: "Henry", c: 2, s: 3, p: [1, 1, 5, 5, 9, 9] }]]);
  assert.equal(room.handle(henry, ink("l1", [3, 3]), 0.2)[0][1].why, "that line is finished");
  assert.deepEqual(room.replay(), [{ t: "done", id: "l1", by: "Henry", c: 2, s: 3, p: [1, 1, 5, 5, 9, 9] }]);
});

test("your own lines are yours to take back; nobody clears the canvas for everyone", () => {
  const room = new Room();
  room.handle(henry, ink("l1", [1, 1]), 0);
  room.handle(henry, { t: "end", id: "l1" }, 0);
  room.handle(finn, ink("f1", [2, 2]), 0);
  assert.equal(room.handle(finn, { t: "undo", id: "l1" }, 0)[0][1].why, "nothing to take back");
  assert.deepEqual(room.handle(henry, { t: "undo", id: "l1" }, 0), [["all", { t: "undo", id: "l1", by: "Henry" }]]);
  assert.deepEqual(room.handle(finn, { t: "clear" }, 0), [["me", { t: "error", why: "not a message" }]]);
  assert.equal(room.points, 1);
});

test("a line that never got here is gone; a BMO that leaves has its line finished", () => {
  const room = new Room();
  assert.deepEqual(room.handle(henry, { t: "end", id: "zz" }, 0), [["me", { t: "gone", id: "zz" }]]);
  room.join({ ...finn });
  room.handle(finn, ink("f1", [2, 2]), 0);
  assert.equal(room.leave(finn)[0][1].t, "done");
  assert.equal(room.lines.length, 1);
});

test("a long line stops at its limit", () => {
  const room = new Room();
  const piece = Array(2 * MAX_PIECE).fill(3);
  for (let i = 0; i < MAX_LINE / MAX_PIECE; i++) assert.equal(room.handle(henry, ink("l1", piece), i)[0][0], "others");
  assert.equal(room.handle(henry, ink("l1", [1, 1]), 99)[0][1].why, "that line is long enough");
});

test("a full canvas takes off its oldest lines, a few at a time, to make room", () => {
  const old = (i, points) => ({ id: `old${i}`, by: "Jake", c: 1, s: 1, p: Array(2 * points).fill(1), owner: "j".repeat(32) });
  const room = new Room("", Array.from({ length: MAX_POINTS / 100 }, (_, i) => old(i, 100)));   // full of points
  assert.equal(room.points, MAX_POINTS);
  const sent = room.handle(henry, ink("l1", [5, 5]), 0);
  const gone = sent.filter(([, m]) => m.t === "gone").map(([to, m]) => [to, m.id]);
  assert.deepEqual(gone, [["all", "old0"], ["all", "old1"], ["all", "old2"]]);   // room for it, and 200 to spare
  assert.equal(sent.at(-1)[1].t, "ink");
  assert.ok(room.points + SPARE_POINTS <= MAX_POINTS);
  assert.ok(!room.handle(henry, ink("l1", [6, 6]), 0.1).some(([, m]) => m.t === "gone"));   // not with every piece
  const lines = new Room("", Array.from({ length: MAX_LINES }, (_, i) => old(i, 1)));            // full of lines
  assert.equal(lines.handle(finn, ink("f1", [5, 5]), 0).filter(([, m]) => m.t === "gone").length, 11);
});

test("a room is its oldest member's, and goes to the next oldest with their name", () => {
  const room = new Room("room1");
  assert.equal(room.name, "");
  assert.deepEqual(room.join({ ...henry }).slice(0, 2), [["me", { t: "welcome", id: "room1", you: "henry" }],
    ["all", { t: "people", room: "Henry's room", people: [{ id: "henry", name: "Henry" }] }]]);
  room.join({ ...finn });
  assert.deepEqual(room.leave(henry), [["all", { t: "people", room: "Finn's room",
    people: [{ id: "finn", name: "Finn" }] }]]);
  assert.deepEqual(room.leave(finn), []);   // the last one: the room's to be deleted
  assert.equal(room.members.length, 0);
});

test("after a hand-off everyone keeps their place", () => {
  const room = new Room("room1", [], ["finn", "henry"]);
  room.join({ ...henry });
  room.join({ ...finn });
  assert.equal(room.name, "Finn's room");
});
