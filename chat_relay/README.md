# BMO's drawing chat relay

The relay friends' BMOs draw together through: a Cloudflare Worker with one Durable Object per room, using WebSocket
hibernation. Everyone in a room draws on one shared canvas and sees the others' lines while they're drawn. A room is
its oldest member's: it's called after the one who opened it ("Henry's room"), and when they leave it's the next
oldest's and takes their name. When the last one leaves, the room is deleted with its picture. Nobody can clear a
canvas for everyone; when it's full, its oldest lines come off a few at a time to make room. Nothing else is kept. The
rules are in `protocol.js` (BMO's side keeps the same ones in `systems/drawing_chat.py`).

- `POST /key`: a key for one BMO, at most 5 per internet address a day.
- `GET /rooms?key=KEY`: the rooms open now, `{"rooms": [{"id", "room", "people"}]}`.
- `GET /room/ID?key=KEY`: the room ID (8 to 24 letters and digits), as a WebSocket; a new ID opens a new room.
  Unknown or switched-off keys are refused.
- `POST /admin/off` with `Authorization: Bearer ADMIN_TOKEN` and `{"key": "..."}`: switch a key off.
- Who's in a room goes to everyone as `people`, the oldest first, with the room's name.
- A line goes out in pieces while it's drawn (`ink`, up to 200 points each) and is finished when the pen lifts (`end`);
  the relay sends it back to everyone whole (`done`), so every canvas has the same lines in the same order. `undo`
  takes back one of your own lines. A full canvas takes off its oldest lines for everyone (`gone`).
- A line is at most 2,000 points, a canvas 2,000 lines and 60,000 points, a room 16 BMOs. Each key may send 30
  pieces a second, start 3 lines a second and take back 2 a second (more for a moment).

## Putting it on Cloudflare

Cloudflare's free plan covers a few friends. Past its daily limit, the chat stops until midnight UTC; it never
bills. The free address is NAME.workers.dev; a domain of your own (about $10 a year) adds edge rate limiting.

    npm install -g wrangler          # Cloudflare's tool (a download)
    cd chat_relay
    wrangler login                   # your Cloudflare account, in the browser
    wrangler secret put ADMIN_TOKEN  # any long random text, kept to switch keys off
    wrangler deploy                  # prints the address, e.g. https://bmo-drawing-chat.NAME.workers.dev

Then on each BMO: `.venv/bin/python drawing_chat_app.py --relay wss://bmo-drawing-chat.NAME.workers.dev` once. After
that its rooms are in the chat's list with the ones at home, and the rooms that BMO opens are opened there.

Test before turning on Bot Fight Mode: BMO isn't a browser.

## Without Cloudflare

At home no relay on the internet is needed. The drawing chat from the app menu asks the home network which rooms
other BMOs have open and lists them; a room opened at home runs on the PC of its oldest member (port 8765 when it's
free, no keys). When that member leaves, the next oldest's BMO opens the room on its own PC with its copy of the
picture, and the others find it there. `drawing_chat_app.py --serve` opens a room straight away, and
`--relay ws://THAT-PC:8765` joins one by its address.

## Tests

`node --test chat_relay/` checks the rules (Node 18+). `tests/test_drawing_chat.py` makes the same moves through both
sides' rules and compares what they send, and runs BMOs drawing together through a room at home;
`tests/test_drawing_chat_app.py` passes a room along between real windows.
