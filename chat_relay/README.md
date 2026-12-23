# BMO's drawing chat relay

The relay friends' BMOs draw to each other through: a Cloudflare Worker with one Durable Object per room (A-D),
using WebSocket hibernation. Drawings pass through it, and each room keeps its last 30 for whoever joins next;
nothing else is kept. The rules are in `protocol.js` (BMO's side keeps the same ones in `systems/drawing_chat.py`).

- `POST /key`: a key for one BMO, at most 5 per internet address a day.
- `GET /room/A?key=KEY`: the room, as a WebSocket. Unknown or switched-off keys are refused.
- `POST /admin/off` with `Authorization: Bearer ADMIN_TOKEN` and `{"key": "..."}`: switch a key off.
- Each key may send 8 drawings a minute; a drawing is at most 300 lines and 8,000 points, 64 KB.

## Putting it on Cloudflare

Cloudflare's free plan covers a few friends. Past its daily limit, the chat stops until midnight UTC; it never
bills. The free address is NAME.workers.dev; a domain of your own (about $10 a year) adds edge rate limiting.

    npm install -g wrangler          # Cloudflare's tool (a download)
    cd chat_relay
    wrangler login                   # your Cloudflare account, in the browser
    wrangler secret put ADMIN_TOKEN  # any long random text, kept to switch keys off
    wrangler deploy                  # prints the address, e.g. https://bmo-drawing-chat.NAME.workers.dev

Then on each BMO: `.venv/bin/python drawing_chat_app.py --relay wss://bmo-drawing-chat.NAME.workers.dev`

Test before turning on Bot Fight Mode: BMO isn't a browser.

## Without Cloudflare

`drawing_chat_app.py --serve` runs the same relay on one PC at home (port 8765, no keys), and other BMOs at home
join with `--relay ws://THAT-PC:8765`.

## Tests

`node --test chat_relay/` checks the rules (Node 18+); `tests/test_drawing_chat.py` runs two BMOs through the local
relay and checks both sides keep the same rules.
