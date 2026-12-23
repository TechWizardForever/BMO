// BMO's drawing chat relay (roadmap #6, 2026-12-22): a Cloudflare Worker with one Durable Object per room (A-D),
// using WebSocket hibernation, so an idle room costs nothing. Drawings pass through here and the last few are kept
// for whoever joins next; nothing else is stored. Rules: protocol.js. Deploy: README.md in this folder.
//
//   POST /key            a key for one BMO (a few per internet address a day)
//   GET  /room/A?key=K   the room, as a WebSocket
//   POST /admin/off      turn a key off (header "Authorization: Bearer <ADMIN_TOKEN>", body {"key": "..."})
import { DurableObject } from "cloudflare:workers";
import { cleanDrawing, cleanName, keepHistory, RateLimit, MAX_BYTES, PER_MINUTE } from "./protocol.js";

const KEYS_PER_ADDRESS_A_DAY = 5;

function keys(env) {
  return env.KEYS.get(env.KEYS.idFromName("keys"));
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
    const room = url.pathname.match(/^\/room\/([A-D])$/);
    if (room) {
      if (request.headers.get("Upgrade") !== "websocket") return new Response("WebSocket only", { status: 426 });
      const key = url.searchParams.get("key") || "";
      const known = await keys(env).fetch(`https://keys/check?key=${encodeURIComponent(key)}`);
      if (known.status !== 200) return new Response("Unknown key", { status: 403 });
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

// One room: who's in it, and the last drawings.
export class Room extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.limits = new Map();   // key -> RateLimit; starts again after the room sleeps, which is fine
  }

  async fetch(request) {
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server);
    server.serializeAttachment({ key: new URL(request.url).searchParams.get("key"), name: null });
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
    if (message.t === "hello") {
      who.name = cleanName(message.name);
      ws.serializeAttachment(who);
      const history = (await this.ctx.storage.get("history")) || [];
      this.tell(ws, { t: "welcome", people: this.people(), history });
      return this.everyone({ t: "join", name: who.name }, ws);
    }
    if (!who.name) return this.tell(ws, { t: "error", why: "say hello first" });
    const drawing = cleanDrawing(message);
    if (!drawing) return this.tell(ws, { t: "error", why: "that drawing breaks a rule" });
    const limit = this.limits.get(who.key) || new RateLimit(PER_MINUTE);
    this.limits.set(who.key, limit);
    if (!limit.allow(Date.now())) return this.tell(ws, { t: "error", why: "slow down" });
    const out = { ...drawing, from: who.name, at: Date.now() };
    await this.ctx.storage.put("history", keepHistory((await this.ctx.storage.get("history")) || [], out));
    this.everyone(out, null);   // the sender too: that's how BMO knows it went through
  }

  async webSocketClose(ws) {
    const who = ws.deserializeAttachment() || {};
    if (who.name) this.everyone({ t: "leave", name: who.name }, ws);
  }

  people() {
    return this.ctx.getWebSockets().map((s) => (s.deserializeAttachment() || {}).name).filter(Boolean);
  }

  tell(ws, message) {
    try {
      ws.send(JSON.stringify(message));
    } catch {
      // gone already
    }
  }

  everyone(message, except) {
    for (const socket of this.ctx.getWebSockets()) if (socket !== except) this.tell(socket, message);
  }
}
