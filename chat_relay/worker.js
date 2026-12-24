// BMO's drawing chat relay (roadmap #6, 2026-12-22; one shared canvas, and rooms named after people, since 2026-12-23):
// a Cloudflare Worker with one Durable Object per room, using WebSocket hibernation, so an idle room costs nothing. A
// room is opened by joining a new id. It's its oldest member's ("Henry's room"), keeps its finished lines in SQLite (a
// full canvas takes its oldest off), and is deleted when its last member leaves. The Lobby lists the rooms open now.
// Rules: protocol.js. Deploy: README.md in this folder.
//
//   POST /key             a key for one BMO (a few per internet address a day)
//   GET  /rooms?key=K     the rooms open now: {"rooms": [{"id", "room", "people"}]}
//   GET  /room/ID?key=K   the room ID (8 to 24 letters and digits), as a WebSocket; a new ID opens a room
//   POST /admin/off       turn a key off (header "Authorization: Bearer <ADMIN_TOKEN>", body {"key": "..."})
import { DurableObject } from "cloudflare:workers";
import { Room as Canvas, cleanId, cleanName, cleanToken, MAX_BYTES, MAX_PEOPLE, ME, OTHERS } from "./protocol.js";

const KEYS_PER_ADDRESS_A_DAY = 5;
const A_DAY = 24 * 3600 * 1000;

function keys(env) {
  return env.KEYS.get(env.KEYS.idFromName("keys"));
}

function lobby(env) {
  return env.LOBBY.get(env.LOBBY.idFromName("lobby"));
}

async function known(env, key) {
  const answer = await keys(env).fetch(`https://keys/check?key=${encodeURIComponent(key || "")}`);
  return answer.status === 200;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/key" && request.method === "POST") {
      const address = request.headers.get("CF-Connecting-IP") || "unknown";
      return keys(env).fetch(`https://keys/issue?address=${encodeURIComponent(address)}`);
    }
    if (url.pathname === "/admin/off" && request.method === "POST") {
      if (!env.ADMIN_TOKEN || request.headers.get("Authorization") !== `Bearer ${env.ADMIN_TOKEN}`) {
        return new Response("No", { status: 403 });
      }
      const { key } = await request.json().catch(() => ({}));
      return keys(env).fetch(`https://keys/off?key=${encodeURIComponent(String(key || ""))}`);
    }
    if (url.pathname === "/rooms" && request.method === "GET") {
      if (!(await known(env, url.searchParams.get("key")))) return new Response("Unknown key", { status: 403 });
      return lobby(env).fetch("https://lobby/list");
    }
    const room = url.pathname.match(/^\/room\/([A-Za-z0-9]{8,24})$/);
    if (room) {
      if (request.headers.get("Upgrade") !== "websocket") return new Response("WebSocket only", { status: 426 });
      if (!(await known(env, url.searchParams.get("key")))) return new Response("Unknown key", { status: 403 });
      return env.ROOMS.get(env.ROOMS.idFromName(room[1])).fetch(request);
    }
    return new Response("BMO's drawing chat", { status: 200 });
  },
};

// Every key, and how many each internet address got today.
export class Keys extends DurableObject {
  async fetch(request) {
    const url = new URL(request.url);
    const storage = this.ctx.storage;
    if (url.pathname === "/issue") {
      const counter = `made:${url.searchParams.get("address")}:${new Date().toISOString().slice(0, 10)}`;
      const made = (await storage.get(counter)) || 0;
      if (made >= KEYS_PER_ADDRESS_A_DAY) return Response.json({ error: "too many keys today" }, { status: 429 });
      const key = crypto.randomUUID().replaceAll("-", "");
      await storage.put({ [`key:${key}`]: { on: true, made: Date.now() }, [counter]: made + 1 });
      return Response.json({ key });
    }
    if (url.pathname === "/check") {
      const found = await storage.get(`key:${url.searchParams.get("key")}`);
      return new Response(null, { status: found && found.on ? 200 : 403 });
    }
    if (url.pathname === "/off") {
      const name = `key:${url.searchParams.get("key")}`;
      const found = await storage.get(name);
      if (!found) return new Response("No such key", { status: 404 });
      await storage.put(name, { ...found, on: false });
      return new Response("Off");
    }
    return new Response("Not here", { status: 404 });
  }
}

// The rooms open now, as each room last said: room:ID -> {room, people, at}. One not heard from in a day is dropped.
export class Lobby extends DurableObject {
  async fetch(request) {
    const url = new URL(request.url);
    const storage = this.ctx.storage;
    if (url.pathname === "/set") {
      const { id, room, people } = await request.json();
      if (people > 0) await storage.put(`room:${id}`, { room, people, at: Date.now() });
      else await storage.delete(`room:${id}`);
      return new Response("OK");
    }
    if (url.pathname === "/list") {
      const rooms = [];
      for (const [name, value] of await storage.list({ prefix: "room:" })) {
        if (Date.now() - value.at > A_DAY) await storage.delete(name);
        else rooms.push({ id: name.slice("room:".length), room: value.room, people: value.people });
      }
      return Response.json({ rooms });
    }
    return new Response("Not here", { status: 404 });
  }
}

// One room: who's in it and its canvas (protocol.js's Room), its finished lines kept in SQLite. Who's in it lives on the
// WebSockets themselves, so it lasts while the room sleeps; lines being drawn and the budgets start again after.
export class Room extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS lines (n INTEGER PRIMARY KEY, id TEXT NOT NULL, line TEXT NOT NULL)");
    const kept = [];
    for (const row of this.sql.exec("SELECT line FROM lines ORDER BY n")) {
      try {
        kept.push(JSON.parse(row.line));
      } catch {
        // a broken one is left out (the canvas's rules check the rest)
      }
    }
    const members = ctx.getWebSockets().map((ws) => ws.deserializeAttachment() || {}).filter((who) => who.name);
    this.canvas = new Canvas(members.length ? members[0].room : "", kept);
    for (const who of members.sort((a, b) => a.seq - b.seq)) this.canvas.members.push(who);
    this.joined = 0;
  }

  async fetch(request) {
    const url = new URL(request.url);
    this.canvas.id = url.pathname.split("/").pop();
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server);
    const conn = crypto.randomUUID().replaceAll("-", "");
    server.serializeAttachment({ key: url.searchParams.get("key"), conn, room: this.canvas.id, name: null });
    return new Response(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, data) {
    if (typeof data !== "string" || data.length > MAX_BYTES) return this.tell(ws, { t: "error", why: "too big" });
    let message;
    try {
      message = JSON.parse(data);
    } catch {
      return this.tell(ws, { t: "error", why: "not a message" });
    }
    const who = ws.deserializeAttachment() || {};
    if (!who.name) {
      if (this.canvas.members.length >= MAX_PEOPLE) {
        this.tell(ws, { t: "error", why: "the room is full" });
        return ws.close(1008, "the room is full");
      }
      if (!message || message.t !== "hello") return this.tell(ws, { t: "error", why: "say hello first" });
      const wanted = cleanId(message.id);
      who.id = wanted && !this.canvas.members.some((m) => m.id === wanted) ? wanted : who.conn.slice(0, 8);
      who.name = cleanName(message.name);
      who.token = cleanToken(message.token) || who.conn;
      this.joined = (this.joined + 1) % 1000;
      who.seq = Date.now() * 1000 + this.joined;
      ws.serializeAttachment(who);
      this.deliver(ws, this.canvas.join(who));
      return this.list();
    }
    this.deliver(ws, this.canvas.handle(who, message, Date.now() / 1000));
  }

  async webSocketClose(ws) {
    const who = ws.deserializeAttachment() || {};
    if (!who.name) return;
    this.deliver(ws, this.canvas.leave(who));
    if (!this.canvas.members.length) {   // nobody left: the room's deleted (the owner, 2026-12-23)
      this.sql.exec("DELETE FROM lines");
      this.canvas = new Canvas(who.room);
    }
    return this.list();
  }

  // The lobby's list, with this room as it is now (no one in it: off the list).
  async list() {
    await lobby(this.env).fetch("https://lobby/set", {
      method: "POST",
      body: JSON.stringify({ id: this.canvas.id, room: this.canvas.name, people: this.canvas.members.length }),
    });
  }

  // Sends what a move gave, keeping the finished lines in step on the disk.
  deliver(ws, sends) {
    for (const [to, message] of sends) {
      if (message.t === "done") {
        const { id, by, c, s, p, owner } = this.canvas.finished(message.id);
        this.sql.exec("INSERT INTO lines (id, line) VALUES (?, ?)", id, JSON.stringify({ id, by, c, s, p, owner }));
      } else if (message.t === "undo" || message.t === "gone") {
        this.sql.exec("DELETE FROM lines WHERE id = ?", message.id);
      }
      if (to === ME) this.tell(ws, message);
      else this.everyone(message, to === OTHERS ? ws : null);
    }
  }

  tell(ws, message) {
    try {
      ws.send(JSON.stringify(message));
    } catch {
      // gone already
    }
  }

  everyone(message, except) {
    const here = new Set(this.canvas.members.map((m) => m.conn));
    for (const socket of this.ctx.getWebSockets()) {
      if (socket !== except && here.has((socket.deserializeAttachment() || {}).conn)) this.tell(socket, message);
    }
  }
}
