// The drawing chat's rules (roadmap #6, 2026-12-22), shared by the relay (worker.js) and its tests.
// A message is one finished drawing, as in a handheld drawing chat: strokes in a small palette on a 256x192 panel.
// systems/drawing_chat.py keeps the same rules on BMO's side; change both together.

export const WIDTH = 256;
export const HEIGHT = 192;
export const COLORS = 8;            // palette indexes 0-7
export const ROOMS = ["A", "B", "C", "D"];
export const MAX_STROKES = 300;
export const MAX_POINTS = 8000;     // every stroke's points together
export const MAX_BYTES = 64 * 1024;
export const HISTORY = 30;          // drawings a newcomer sees
export const PER_MINUTE = 8;        // drawings one key may send a minute

export function cleanName(name) {
  const text = String(name ?? "").replace(/[^\p{L}\p{N} _.-]/gu, "").trim().slice(0, 16);
  return text || "BMO friend";
}

// A drawing as it may go to everyone, or null when it breaks a rule.
export function cleanDrawing(message) {
  if (!message || message.t !== "draw" || !Array.isArray(message.strokes)) return null;
  if (message.strokes.length === 0 || message.strokes.length > MAX_STROKES) return null;
  let points = 0;
  const strokes = [];
  for (const stroke of message.strokes) {
    if (!stroke || !Array.isArray(stroke.p) || stroke.p.length < 2 || stroke.p.length % 2) return null;
    const color = stroke.c, size = stroke.s;
    if (!Number.isInteger(color) || color < 0 || color >= COLORS) return null;
    if (!Number.isInteger(size) || size < 1 || size > 8) return null;
    points += stroke.p.length / 2;
    if (points > MAX_POINTS) return null;
    for (let i = 0; i < stroke.p.length; i += 2) {
      const x = stroke.p[i], y = stroke.p[i + 1];
      if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 || x >= WIDTH || y >= HEIGHT) return null;
    }
    strokes.push({ c: color, s: size, p: stroke.p });
  }
  const id = String(message.id ?? "").slice(0, 40);
  return { t: "draw", id, strokes };
}

// Sends allowed in a sliding minute; `now` in milliseconds.
export class RateLimit {
  constructor(perMinute = PER_MINUTE) {
    this.perMinute = perMinute;
    this.times = [];
  }
  allow(now) {
    this.times = this.times.filter((t) => now - t < 60_000);
    if (this.times.length >= this.perMinute) return false;
    this.times.push(now);
    return true;
  }
}

export function keepHistory(history, drawing) {
  const kept = [...history, drawing];
  return kept.slice(Math.max(0, kept.length - HISTORY));
}
