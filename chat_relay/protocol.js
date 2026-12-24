// The drawing chat's rules (roadmap #6, 2026-12-22; one shared canvas, and rooms named after people, since 2026-12-23),
// for the relay (worker.js) and its tests. Friends' BMOs draw together on one 256x192 canvas: a line goes out in pieces
// while it's drawn ("ink") and is finished when the pen lifts ("end"); a finished line goes back to everyone as "done"
// with all its points, so every canvas has the same lines in the same order. Nobody can clear it for everyone (the
// owner, 2026-12-23); a full canvas takes its oldest lines off a few at a time ("gone"). A room is its oldest member's
// ("Henry's room"); when they leave it's the next oldest's, with their name ("people"); empty, it's deleted.
// systems/drawing_chat.py keeps the same rules on BMO's side (its Room is this Room); change both together.
// tests/test_drawing_chat.py makes the same moves in both and compares.

export const WIDTH = 256;
export const HEIGHT = 192;
export const COLORS = 8;            // palette indexes 0-7
export const MAX_PIECE = 200;       // points in one piece of ink
export const MAX_LINE = 2000;       // points in one line
export const MAX_LINES = 2000;      // lines on one canvas, finished or being drawn
export const MAX_POINTS = 60000;    // points on one canvas
export const MAX_PEOPLE = 16;       // in one room
export const MAX_BYTES = 8 * 1024;  // one message to the relay
// A full canvas takes off its oldest lines until what's coming fits with this much to spare: a few lines every so often.
export const SPARE_POINTS = 200;
export const SPARE_LINES = 10;
// Each BMO's budgets: so many at once, then so many a second. A BMO sends 20 pieces a second while drawing.
export const BUDGETS = { ink: [60, 30], line: [30, 3], undo: [10, 2] };
export const ALL = "all", OTHERS = "others", ME = "me";   // who a message from the room goes to

const ID = /^[A-Za-z0-9_-]{1,24}$/;
const TOKEN = /^[A-Za-z0-9]{16,64}$/;

export function cleanName(name) {
  const text = String(name ?? "").replace(/[^\p{L}\p{N} _.-]/gu, "").trim().slice(0, 16);
  return text || "BMO friend";
}

export const cleanId = (value) => (typeof value === "string" && ID.test(value) ? value : null);
export const cleanToken = (value) => (typeof value === "string" && TOKEN.test(value) ? value : null);

// A line's id, color, size and points, when they keep to the rules, or null.
function clean(message, most) {
  if (!message || typeof message !== "object") return null;
  const id = cleanId(message.id), color = message.c, size = message.s, p = message.p;
  if (id === null || !Number.isInteger(color) || !Number.isInteger(size) || !Array.isArray(p)) return null;
  if (color < 0 || color >= COLORS || size < 1 || size > 8 || p.length < 2 || p.length > 2 * most || p.length % 2) {
    return null;
  }
  for (let i = 0; i < p.length; i += 2) {
    const x = p[i], y = p[i + 1];
    if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 || x >= WIDTH || y >= HEIGHT) return null;
  }
  return { id, c: color, s: size, p: [...p] };
}

// A piece of a line as it may go to the relay, or null when it breaks a rule.
export function cleanInk(message) {
  const kept = message && message.t === "ink" ? clean(message, MAX_PIECE) : null;
  return kept ? { t: "ink", ...kept } : null;
}

const error = (why, id) => (id ? { t: "error", why, id } : { t: "error", why });
const done = (line) => ({ t: "done", id: line.id, by: line.by, c: line.c, s: line.s, p: [...line.p] });
const count = (line) => line.p.length / 2;

// So many at once, then so many a second (a token bucket). `now` in seconds.
export class Budget {
  constructor(size, perSecond) {
    this.size = size;
    this.perSecond = perSecond;
    this.left = size;
    this.then = null;
  }
  take(now) {
    if (this.then !== null) this.left = Math.min(this.size, this.left + Math.max(0, now - this.then) * this.perSecond);
    this.then = now;
    if (this.left < 1) return false;
    this.left -= 1;
    return true;
  }
}

// One room's canvas as the relay keeps it, and the rules. Each move gives what to send, as [to, message] pairs: to ALL,
// OTHERS (all but the mover) or ME. A member: {name, token (whose finished lines), conn (this connection: whose lines
// being drawn), key (whose budgets: the relay key)}.
// One room as the relay keeps it: who's in it, the oldest first (the room is theirs and has their name), its canvas,
// and the rules. Each move gives what to send, as [to, message] pairs: to ALL, OTHERS (all but the mover) or ME. A
// member: {id (its BMO's own, shown to the others), name, token (whose finished lines), conn (this connection: whose
// lines being drawn), key (whose budgets: the relay key), seq (when it came in, given here when the relay hasn't)}.
// rank: the members' ids from before a hand-off (at home), oldest first, so they keep their places.
export class Room {
  constructor(id = "", lines = [], rank = []) {
    this.id = id;
    this.lines = [];
    this.wet = new Map();     // id -> a line being drawn
    this.budgets = new Map();
    this.points = 0;
    this.members = [];
    this.seq = 0;
    this.rank = new Map(rank.map((memberId, i) => [memberId, i]));
    const seen = new Set();
    for (const line of Array.isArray(lines) ? lines : []) {   // finished lines kept from before
      const kept = clean(line, MAX_LINE);
      if (!kept || cleanToken(line.owner) === null || seen.has(kept.id) || this.lines.length >= MAX_LINES ||
          this.points + count(kept) > MAX_POINTS) continue;
      seen.add(kept.id);
      this.lines.push({ ...kept, by: cleanName(line.by), owner: line.owner });
      this.points += count(kept);
    }
  }

  get name() {
    return this.members.length ? `${this.members[0].name}'s room` : "";
  }

  people() {
    return { t: "people", room: this.name, people: this.members.map((m) => ({ id: m.id, name: m.name })) };
  }

  place(member) {
    return [this.rank.has(member.id) ? this.rank.get(member.id) : this.rank.size, member.seq];
  }

  // A BMO coming in, in its place by when it came (or by its place before a hand-off): it's told the room's id, its
  // own, and the whole canvas, and everyone who's here now.
  join(member) {
    if (member.seq === undefined) member.seq = ++this.seq;
    const [rank, seq] = this.place(member);
    let at = this.members.findIndex((m) => {
      const [r, s] = this.place(m);
      return r > rank || (r === rank && s > seq);
    });
    if (at < 0) at = this.members.length;
    this.members.splice(at, 0, member);
    return [[ME, { t: "welcome", id: this.id, you: member.id }], [ALL, this.people()]]
      .concat(this.replay().map((line) => [ME, line]));
  }

  finished(id) {
    return this.lines.find((line) => line.id === id) || null;
  }

  spend(member, kind, now) {
    if (!this.budgets.has(member.key)) this.budgets.set(member.key, {});
    const budgets = this.budgets.get(member.key);
    if (!budgets[kind]) budgets[kind] = new Budget(...BUDGETS[kind]);
    return budgets[kind].take(now);
  }

  finish(line) {
    this.wet.delete(line.id);
    const { id, by, c, s, p, owner } = line;
    this.lines.push({ id, by, c, s, p, owner });
    return [[ALL, done(line)]];
  }

  // When points and lines more don't fit, the oldest finished lines come off for everyone until they do, with spare.
  makeRoom(points, lines) {
    if (this.points + points <= MAX_POINTS && this.lines.length + this.wet.size + lines <= MAX_LINES) return [];
    const sends = [];
    while (this.lines.length && (this.points + points + SPARE_POINTS > MAX_POINTS ||
                                 this.lines.length + this.wet.size + lines + SPARE_LINES > MAX_LINES)) {
      const oldest = this.lines.shift();
      this.points -= count(oldest);
      sends.push([ALL, { t: "gone", id: oldest.id }]);
    }
    return sends;
  }

  handle(member, message, now) {
    const kind = message && typeof message === "object" ? message.t : null;
    if (kind === "ink") return this.ink(member, message, now);
    const id = kind === "end" || kind === "undo" ? cleanId(message.id) : null;
    if (kind === "end") {
      const line = this.wet.get(id);
      if (line && line.conn === member.conn) return this.finish(line);
      if (!line && id && !this.finished(id)) return [[ME, { t: "gone", id }]];   // refused, or the relay restarted
      return [];
    }
    if (kind === "undo") {
      const line = id ? this.finished(id) : null;
      if (!line || line.owner !== member.token) return [[ME, error("nothing to take back", id)]];
      if (!this.spend(member, "undo", now)) return [[ME, error("slow down", id)]];
      this.lines.splice(this.lines.indexOf(line), 1);
      this.points -= count(line);
      return [[ALL, { t: "undo", id, by: member.name }]];
    }
    return [[ME, error("not a message")]];
  }

  ink(member, message, now) {
    const piece = cleanInk(message);
    if (!piece) return [[ME, error("that line breaks a rule", cleanId(message.id))]];
    let line = this.wet.get(piece.id);
    if (line && line.conn !== member.conn) return [[ME, error("that line isn't yours", piece.id)]];
    if (!line && this.finished(piece.id)) return [[ME, error("that line is finished", piece.id)]];
    if (!this.spend(member, "ink", now)) return [[ME, error("slow down", piece.id)]];
    let sends = [];
    if (!line) {
      for (const before of [...this.wet.values()].filter((w) => w.conn === member.conn)) {
        sends = sends.concat(this.finish(before));   // one line at a time each: a new one finishes the one before
      }
      if (!this.spend(member, "line", now)) return sends.concat([[ME, error("slow down", piece.id)]]);
      sends = sends.concat(this.makeRoom(piece.p.length / 2, 1));
      if (this.lines.length + this.wet.size >= MAX_LINES || this.points >= MAX_POINTS) {
        return sends.concat([[ME, error("the canvas is full", piece.id)]]);   // only lines being drawn on it
      }
      line = { id: piece.id, by: member.name, c: piece.c, s: piece.s, p: [], owner: member.token, conn: member.conn };
      this.wet.set(line.id, line);
    } else {
      sends = sends.concat(this.makeRoom(piece.p.length / 2, 0));
    }
    const room = Math.min(MAX_LINE - count(line), MAX_POINTS - this.points);
    const points = piece.p.slice(0, 2 * Math.max(0, room));
    if (points.length) {
      line.p.push(...points);
      this.points += points.length / 2;
      sends.push([OTHERS, { t: "ink", id: line.id, by: line.by, c: line.c, s: line.s, p: points }]);
    }
    if (points.length < piece.p.length) {
      const why = this.points >= MAX_POINTS ? "the canvas is full" : "that line is long enough";
      sends.push([ME, error(why, line.id)]);
    }
    return sends;
  }

  // A BMO gone: what it was drawing is finished as it is, and when it was the oldest, the room is the next oldest's
  // now, with their name. With nobody left the room is to be deleted (members empty).
  leave(member) {
    if (!this.members.some((m) => m.conn === member.conn)) return [];
    this.members = this.members.filter((m) => m.conn !== member.conn);
    let sends = [];
    for (const line of [...this.wet.values()].filter((w) => w.conn === member.conn)) sends = sends.concat(this.finish(line));
    return this.members.length ? sends.concat([[ALL, this.people()]]) : sends;
  }

  // The canvas for one who's just come in: every finished line, then the ones being drawn.
  replay() {
    return this.lines.map(done).concat([...this.wet.values()].map((w) => (
      { t: "ink", id: w.id, by: w.by, c: w.c, s: w.s, p: [...w.p] })));
  }
}
