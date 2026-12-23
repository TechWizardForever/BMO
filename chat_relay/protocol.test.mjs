// node --test chat_relay/   (Node 18+)
import test from "node:test";
import assert from "node:assert/strict";
import { cleanDrawing, cleanName, RateLimit, keepHistory, HISTORY, WIDTH } from "./protocol.js";

const stroke = (p, c = 1, s = 2) => ({ c, s, p });

test("a drawing within the rules goes through, trimmed to what's needed", () => {
  const out = cleanDrawing({ t: "draw", id: "x1", strokes: [stroke([0, 0, 10, 10])], extra: "dropped" });
  assert.deepEqual(out, { t: "draw", id: "x1", strokes: [{ c: 1, s: 2, p: [0, 0, 10, 10] }] });
});

test("anything off the panel, out of the palette or too big is refused", () => {
  for (const bad of [
    { t: "draw", strokes: [] },
    { t: "draw", strokes: [stroke([WIDTH, 0])] },
    { t: "draw", strokes: [stroke([0, -1])] },
    { t: "draw", strokes: [stroke([0, 0, 1])] },
    { t: "draw", strokes: [stroke([0.5, 0])] },
    { t: "draw", strokes: [stroke([0, 0], 8)] },
    { t: "draw", strokes: [stroke([0, 0], 1, 9)] },
    { t: "draw", strokes: Array(301).fill(stroke([0, 0])) },
    { t: "draw", strokes: [stroke(Array(16002).fill(1))] },
    { t: "chat", strokes: [stroke([0, 0])] },
    null,
  ]) assert.equal(cleanDrawing(bad), null, JSON.stringify(bad)?.slice(0, 60));
});

test("names are short and plain", () => {
  assert.equal(cleanName("Henry <script>"), "Henry script");
  assert.equal(cleanName(""), "BMO friend");
  assert.equal(cleanName("x".repeat(40)).length, 16);
});

test("eight drawings a minute each", () => {
  const limit = new RateLimit();
  for (let i = 0; i < 8; i++) assert.ok(limit.allow(1000 * i));
  assert.equal(limit.allow(9000), false);
  assert.ok(limit.allow(61_000));
});

test("a newcomer sees the last thirty", () => {
  let history = [];
  for (let i = 0; i < 40; i++) history = keepHistory(history, { id: String(i) });
  assert.equal(history.length, HISTORY);
  assert.equal(history[0].id, "10");
});
