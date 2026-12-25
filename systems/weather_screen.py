"""BMO's weather screens (2026-11-02): a mini weather station for one day, little animated boxes for several, and
the radar loop. Plain shapes that stay crisp on a CRT; everything sits at least 6% in from the edges, because a tube cuts
off more than that near its corners. A number the service didn't send shows as a dash, never a guess.
"""
from __future__ import annotations

import math

import pygame

from systems import radar as radar_data

TEXT, DIM, HEAD, WARM, COOL = (205, 236, 228), (96, 150, 140), (108, 245, 206), (255, 196, 110), (130, 190, 255)
LEVEL_COLORS = {"urgent": (255, 86, 74), "serious": (255, 196, 110), "notice": (130, 190, 255)}
BOX, EDGE, RAIN_BAR = (6, 30, 16), (28, 96, 44), (70, 150, 240)
SUN, CLOUD, DARK_CLOUD, DROP, SNOW, BOLT, FOG, MOON = ((255, 214, 90), (205, 216, 222), (120, 132, 142),
                                                       (90, 170, 250), (235, 245, 255), (255, 240, 120),
                                                       (150, 165, 165), (222, 226, 200))
MARGIN = 0.06
RADAR_FRAME_SECONDS = 0.7
RADAR_LAST_FRAME_HOLD = 3  # the latest picture stays up longest


def dash(value, unit="") -> str:
    return "--" if value is None or value == "" else f"{value}{unit}"


# --- The little animations ------------------------------------------------------------------------------

def _tone(color, k):
    return tuple(max(0, min(255, int(c * k))) for c in color)


def _sun(screen, x, y, r, now):
    for n in range(8):  # long and short rays in turn, slowly turning
        angle = now * 0.5 + n * math.pi / 4
        inner, outer = r * 1.25, r * ((1.75 if n % 2 else 1.5) + 0.1 * math.sin(now * 2 + n))
        pygame.draw.line(screen, SUN, (x + math.cos(angle) * inner, y + math.sin(angle) * inner),
                         (x + math.cos(angle) * outer, y + math.sin(angle) * outer), max(1, int(r / 4)))
    pygame.draw.circle(screen, _tone(SUN, 0.86), (int(x), int(y)), int(r))
    pygame.draw.circle(screen, SUN, (int(x - r * 0.1), int(y - r * 0.1)), int(r * 0.82))
    pygame.draw.circle(screen, (255, 244, 190), (int(x - r * 0.35), int(y - r * 0.35)), max(1, int(r * 0.3)))


def _moon(screen, x, y, r, back):
    from systems.sky_screen import draw_moon  # the sky screens' moon, as a crescent
    draw_moon(screen, (x, y), r, 0.18, lit=MOON, dark=back[:3] if len(back) > 3 else back)


def _cloud(screen, x, y, size, color):
    """Three puffs and a flat base, lit from above: a highlight on top, a shadow underneath."""
    r = max(2, int(size * 0.26))
    puffs = ((-0.28, 0.04, r), (0.0, -0.1, int(r * 1.3)), (0.3, 0.05, r))
    shadow, light = _tone(color, 0.72), _tone(color, 1.12)
    for dx, dy, radius in puffs:
        pygame.draw.circle(screen, shadow, (int(x + dx * size), int(y + dy * size + r * 0.25)), radius)
    pygame.draw.rect(screen, shadow, (int(x - size * 0.42), int(y + r * 0.25), int(size * 0.84), r))
    for dx, dy, radius in puffs:
        pygame.draw.circle(screen, color, (int(x + dx * size), int(y + dy * size)), radius)
    pygame.draw.rect(screen, color, (int(x - size * 0.42), int(y), int(size * 0.84), int(r * 0.85)))
    for dx, dy, radius in puffs:
        pygame.draw.circle(screen, light, (int(x + dx * size - radius * 0.3), int(y + dy * size - radius * 0.35)),
                           max(1, int(radius * 0.45)))


def _falling(screen, rect, count, speed, now, seed, draw):
    for n in range(count):
        spot = (n * 0.618 + seed * 0.37) % 1.0
        fall = (now * speed + n * 0.381 + seed * 0.13) % 1.0
        draw(screen, rect.left + spot * rect.width, rect.top + fall * rect.height, n)


def draw_icon(screen, kind, rect, now, seed=0, *, night=False, back=BOX):
    """A sky about the size of rect: the sun turns, clouds drift, rain and snow fall, lightning flashes. Drawn on a small
    grid and scaled up without smoothing, so it's real pixel art that stays crisp on a CRT (2026-11-15)."""
    size = min(rect.width, rect.height)
    if size < 8:
        return
    cells = max(16, min(40, size // 4))
    grid = pygame.Surface((cells, cells), pygame.SRCALPHA)
    _draw_sky(grid, kind, grid.get_rect(), now, seed, night=night, back=back)
    picture = pygame.transform.scale(grid, (size, size))
    screen.blit(picture, picture.get_rect(center=rect.center))


def _draw_sky(screen, kind, rect, now, seed=0, *, night=False, back=BOX):
    now += seed * 1.7
    size = min(rect.width, rect.height)
    x, y = rect.centerx, rect.centery
    drift = math.sin(now * 0.6) * size * 0.05
    weight = max(1, size // 34)
    below = pygame.Rect(rect.left + size // 10, y + size // 8, rect.width - size // 5, max(4, rect.bottom - y - size // 8))

    def drop(s, px, py, n):
        pygame.draw.line(s, _tone(DROP, 0.75), (px, py), (px - weight, py + max(2, size // 11)), weight)
        s.fill(DROP, (int(px - weight), int(py + max(2, size // 11)), weight, weight))

    def flake(s, px, py, n):
        px += math.sin(now * 1.5 + n) * size * 0.04
        arm = max(1, size // 40)
        s.fill(SNOW, (int(px) - arm, int(py), arm * 3, arm))
        s.fill(SNOW, (int(px), int(py) - arm, arm, arm * 3))

    if kind == "clear":
        (_moon(screen, x, y, size * 0.26, back) if night else _sun(screen, x, y, size * 0.24, now))
    elif kind == "partly":
        (_moon(screen, x - size * 0.16, y - size * 0.14, size * 0.2, back) if night
         else _sun(screen, x - size * 0.16, y - size * 0.14, size * 0.18, now))
        _cloud(screen, x + size * 0.08 + drift, y + size * 0.1, size * 0.72, CLOUD)
    elif kind == "cloudy":
        _cloud(screen, x - size * 0.14 - drift, y - size * 0.12, size * 0.6, DARK_CLOUD)
        _cloud(screen, x + size * 0.08 + drift, y + size * 0.08, size * 0.76, CLOUD)
    elif kind == "fog":
        for n in range(4):
            slide = math.sin(now * 0.7 + n * 1.4) * size * 0.1
            line_y = y - size * 0.22 + n * size * 0.15
            for k in range(-4, 5):  # broken bands, thinning at their ends
                if (k + n) % 3 or abs(k) < 3:
                    seg = size * 0.08
                    pygame.draw.line(screen, FOG if abs(k) < 3 else _tone(FOG, 0.7), (x + k * seg + slide, line_y),
                                     (x + (k + 0.8) * seg + slide, line_y), max(1, size // 14))
    else:
        if kind in ("rain", "light rain", "storm", "ice"):
            count = {"light rain": 5, "rain": 10, "storm": 12, "ice": 6}[kind]
            _falling(screen, below, count, 1.1 if kind != "light rain" else 0.8, now, seed, drop)
        if kind in ("snow", "ice"):
            _falling(screen, below, 9 if kind == "snow" else 5, 0.3, now, seed + 3, flake)
        if kind == "storm" and (now % 4.0) < 0.25:
            top_x, top_y = x, y + size * 0.05
            bolt = [(top_x, top_y), (top_x - size * 0.1, top_y + size * 0.2), (top_x + size * 0.03, top_y + size * 0.2),
                    (top_x - size * 0.08, top_y + size * 0.42)]
            pygame.draw.lines(screen, BOLT, False, bolt, max(2, size // 14))
            pygame.draw.lines(screen, (255, 255, 240), False, bolt, max(1, size // 30))
        _cloud(screen, x + drift, y - size * 0.1, size * 0.8, DARK_CLOUD if kind in ("rain", "storm") else CLOUD)


# --- Pieces ---------------------------------------------------------------------------------------------

def _box(screen, rect):
    pygame.draw.rect(screen, BOX, rect)
    pygame.draw.rect(screen, EDGE, rect, 1)


def _text(screen, font, text, color, **where):
    surface = font.render(str(text), True, color)
    place = surface.get_rect(**where)
    screen.blit(surface, place)
    return place


def _fitted(font, text, room):
    text = str(text)
    while text and font.size(text)[0] > room:
        text = text[:-1]
    return text.rstrip()


def _bar(screen, rect, share, color):
    pygame.draw.rect(screen, (3, 16, 8), rect)
    if share:
        filled = rect.copy()
        filled.width = max(1, int(rect.width * min(1.0, share)))
        pygame.draw.rect(screen, color, filled)
    pygame.draw.rect(screen, EDGE, rect, 1)


def _reading(screen, rect, label, value, label_font, value_font):
    _box(screen, rect)
    _text(screen, label_font, label, DIM, midtop=(rect.centerx, rect.top + 3))
    _text(screen, value_font, _fitted(value_font, value, rect.width - 6), TEXT,
          midbottom=(rect.centerx, rect.bottom - 3))


def _frame(renderer, heading, note, hint, now, fonts):
    """The green grid, the heading and the line of what to say. Returns the room left, drifting against burn-in."""
    screen = renderer._app._screen
    w, h = renderer._app.SCREEN_WIDTH, renderer._app.SCREEN_HEIGHT
    title_font, row_font, small_font = fonts
    renderer._green_grid(now, speed=0.25)
    dx, dy = int(math.sin(now / 37.0) * 3), int(math.cos(now / 53.0) * 2)
    area = pygame.Rect(int(w * MARGIN) + dx, int(h * MARGIN) + dy, int(w * (1 - 2 * MARGIN)), int(h * (1 - 2 * MARGIN)))
    if hasattr(renderer, "_above_typing"):   # typing: the whole screen above the box (2026-12-24)
        area.height = max(int(h * 0.3), renderer._above_typing(area.bottom, int(h * 0.01)) - area.top)
    # The title wins: the note on the right gets what the title leaves, or goes when that's too little.
    spare = area.width - title_font.size(heading)[0] - area.width // 40
    words = str(note or "").split()
    while words and small_font.size(" ".join(words))[0] > min(spare, area.width * 0.36):
        words.pop()  # whole words only: "OPEN-METEO", not "OPEN-METEO 3:0"
    note = " ".join(words)
    if note and small_font.size(note)[0] < area.width * 0.12:
        note = ""
    room = area.width - (small_font.size(note)[0] + area.width // 40 if note else 0)
    title = _text(screen, title_font, _fitted(title_font, heading, room), HEAD, topleft=area.topleft)
    if note:
        _text(screen, small_font, note, DIM, bottomright=(area.right, title.bottom))
    line = _text(screen, small_font, hint, WARM, midbottom=(area.centerx, area.bottom))
    return pygame.Rect(area.left, title.bottom + int(h * 0.015), area.width, line.top - title.bottom - int(h * 0.03))


# --- The several-days boxes -----------------------------------------------------------------------------

def _day_box(screen, rect, day, now, seed, span, fonts):
    _title, row_font, small_font = fonts
    _box(screen, rect)
    line = small_font.get_linesize()
    pad = max(3, rect.width // 28)
    _text(screen, row_font, _fitted(row_font, day["name"], rect.width - 2 * pad), HEAD, midtop=(rect.centerx, rect.top + pad))
    top = rect.top + pad + row_font.get_linesize()
    _text(screen, small_font, day["date"], DIM, midtop=(rect.centerx, top))
    top += line
    # Exactly what the numbers below use, so the picture gets the rest (bigger letters, 2026-11-24).
    track_h, bar_h = max(2, line // 4), max(3, line // 3)
    numbers = pad // 2 + row_font.get_linesize() + 1 + track_h + 2 + line + bar_h + 2 + line + pad // 2
    room = pygame.Rect(rect.left + pad, top, rect.width - 2 * pad, rect.bottom - top - numbers)
    draw_icon(screen, day["kind"], room, now, seed)
    y = room.bottom + pad // 2
    high = _text(screen, row_font, f"HI {dash(day['high'])}", WARM, topright=(rect.centerx - 2, y))
    _text(screen, row_font, f"LO {dash(day['low'])}", COOL, topleft=(rect.centerx + 2, y))
    y = high.bottom + 1
    low_all, high_all = span
    if day["high"] is not None and day["low"] is not None and high_all > low_all:  # this day against the others
        track = pygame.Rect(rect.left + pad, y, rect.width - 2 * pad, track_h)
        pygame.draw.rect(screen, (3, 16, 8), track)
        left = track.left + (day["low"] - low_all) / (high_all - low_all) * track.width
        right = track.left + (day["high"] - low_all) / (high_all - low_all) * track.width
        pygame.draw.rect(screen, WARM, (int(left), track.top, max(2, int(right - left)), track.height))
    y += track_h + 2
    _text(screen, small_font, _fitted(small_font, f"RAIN {dash(day['rain'], '%')}", rect.width - 2 * pad), TEXT,
          midtop=(rect.centerx, y))
    y += line
    bar = pygame.Rect(rect.left + pad, y, rect.width - 2 * pad, bar_h)
    _bar(screen, bar, (day["rain"] or 0) / 100.0, RAIN_BAR)
    wind = f"{dash(day['wind'])} {day['wind_from']}".strip()
    _text(screen, small_font, _fitted(small_font, f"WIND {wind}", rect.width - 2 * pad), DIM,
          midtop=(rect.centerx, bar.bottom + 2))


def _render_days(renderer, lib, now, fonts):
    screen = renderer._app._screen
    tiles, total, first = lib.get("tiles") or [], int(lib.get("total") or 0), int(lib.get("first") or 1)
    extra = lib.get("extra") or {}
    note = f"{first}-{first + len(tiles) - 1} of {total}" if total > len(tiles) else extra.get("source", "")
    hint = "Say: scroll down, scroll up, or close" if total > len(tiles) else "Say: close"
    area = _frame(renderer, f"WEATHER {extra.get('place', '')}".strip(), note, hint, now, fonts)
    count = len(tiles)
    columns = count if count <= 4 else 4
    rows = 1 if count <= 4 else 2
    gap = max(4, area.width // 90)
    width = (area.width - gap * (columns - 1)) // max(1, columns)
    height = (area.height - gap * (rows - 1)) // rows
    days = [tile["data"] for tile in tiles]
    known = [d[key] for d in (extra.get("all_days") or days) for key in ("high", "low") if d[key] is not None]
    span = (min(known), max(known)) if known else (0, 0)
    for n, day in enumerate(days):
        rect = pygame.Rect(area.left + (n % columns) * (width + gap), area.top + (n // columns) * (height + gap), width, height)
        _day_box(screen, rect, day, now, tiles[n]["number"], span, fonts)


# --- One day: the mini weather station ------------------------------------------------------------------

def _hour_strip(screen, rect, rows, fonts):
    _title, _row, small_font = fonts
    _box(screen, rect)
    if not rows:
        return
    line = small_font.get_linesize()
    width = rect.width / len(rows)
    rain_word = _text(screen, small_font, "RAIN %", (80, 130, 200), topright=(rect.right - 4, rect.top + 2))
    _text(screen, small_font, "TEMP", WARM, topright=(rain_word.left - 8, rect.top + 2))
    temps = [row["temp"] for row in rows if row["temp"] is not None]
    low, high = (min(temps), max(temps)) if temps else (0, 1)
    top = rect.top + line + 3
    bottom = rect.bottom - line - 3
    points = []
    for n, row in enumerate(rows):
        x = rect.left + width * (n + 0.5)
        if n % 2 == 0:
            _text(screen, small_font, row["hour"], DIM, midbottom=(x, rect.bottom - 2))
        if row["rain"]:
            tall = int((bottom - top) * row["rain"] / 100)
            pygame.draw.rect(screen, (28, 70, 120), (int(x - width * 0.32), bottom - tall, max(2, int(width * 0.64)), tall))
        if row["temp"] is not None:
            y = bottom - 4 - (row["temp"] - low) / max(1, high - low) * (bottom - top - 8)
            points.append((x, y))
            if n % 2 == 0:
                _text(screen, small_font, row["temp"], WARM, midbottom=(x, max(rect.top + line + 1, y - 2)))
    if len(points) > 1:
        pygame.draw.lines(screen, WARM, False, points, max(1, rect.height // 50))


def _render_station(renderer, lib, now, fonts):
    screen = renderer._app._screen
    h = renderer._app.SCREEN_HEIGHT
    extra = lib.get("extra") or {}
    tile = (lib.get("tiles") or [{}])[0]
    day = tile.get("data") or {}
    current = extra.get("current")
    area = _frame(renderer, f"{day.get('name', '')} {extra.get('place', '')}".strip().upper(),
                  extra.get("source", ""), "Say: close", now, fonts)
    _title, row_font, small_font = fonts
    gap = max(4, area.width // 100)
    strip_height = int(area.height * 0.26)
    strip = pygame.Rect(area.left, area.bottom - strip_height, area.width, strip_height)
    top_height = area.height - strip_height - gap
    left = pygame.Rect(area.left, area.top, int(area.width * 0.36), top_height)
    _box(screen, left)
    big = _big_font(renderer, h)
    # The lines under the picture come first; the picture gets what's left (the bigger letters pushed
    # "RAIN" past the box, 2026-11-24).
    small_line, row_line = small_font.get_linesize(), row_font.get_linesize()
    lines_height = big.get_height() + small_line + 2 + row_line + 2 + small_line + small_line // 2 + 8
    icon_height = max(0, min(int(top_height * 0.5), top_height - 6 - lines_height))
    icon = pygame.Rect(left.left + 4, left.top + 4, left.width - 8, icon_height)
    kind = current["kind"] if current else day.get("kind")
    draw_icon(screen, kind, icon, now, 0, night=bool(current and current.get("night")))
    y = icon.bottom + 2
    main = dash(current["temp"] if current else day.get("high"))
    number = _text(screen, big, main, TEXT if current else WARM, midtop=(left.centerx, y))
    pygame.draw.circle(screen, TEXT if current else WARM, (number.right + big.get_height() // 7, number.top + big.get_height() // 5),
                       max(2, big.get_height() // 10), max(1, big.get_height() // 22))  # the pixel font has no degree sign
    y = number.bottom
    sky = current["sky"] if current else day.get("sky", "")
    _text(screen, small_font, _fitted(small_font, sky.upper(), left.width - 8), TEXT, midtop=(left.centerx, y))
    y += small_font.get_linesize() + 2
    high = _text(screen, row_font, f"HI {dash(day.get('high'))}", WARM, topright=(left.centerx - 4, y))
    _text(screen, row_font, f"LO {dash(day.get('low'))}", COOL, topleft=(left.centerx + 4, y))
    y = high.bottom + 2
    rain = day.get("rain")
    _text(screen, small_font, f"RAIN {dash(rain, '%')}", TEXT, midtop=(left.centerx, y))
    y += small_font.get_linesize()
    if y + 4 < left.bottom:
        _bar(screen, pygame.Rect(left.left + 8, y, left.width - 16, max(3, min(left.bottom - y - 4, small_font.get_linesize() // 2))),
             (rain or 0) / 100.0, RAIN_BAR)
    wind_day = f"{dash(day.get('wind'))} {day.get('wind_from', '')}".strip()
    if current:
        wind_now = f"{dash(current['wind'])} {current['wind_from']}".strip()
        readings = (("FEELS", dash(current["feels"])), ("WIND", wind_now), ("GUSTS", dash(current["gust"])),
                    ("HUMIDITY", dash(current["humidity"], "%")), ("DEW PT", dash(current["dew"])),
                    ("PRESSURE", dash(current["pressure"])), ("CLOUDS", dash(current["clouds"], "%")),
                    ("VISIBLE", dash(current["visibility"])), ("UV NOW", dash(current["uv"])),
                    ("UV MAX", dash(day.get("uv"))), ("SUNRISE", dash(day.get("sunrise"))), ("SUNSET", dash(day.get("sunset"))))
    else:
        readings = (("WIND", wind_day), ("GUSTS", dash(day.get("gust"))), ("RAIN AMT", dash(day.get("precip"))),
                    ("SNOW AMT", dash(day.get("snow"))), ("UV MAX", dash(day.get("uv"))), ("DATE", dash(day.get("date"))),
                    ("SUNRISE", dash(day.get("sunrise"))), ("SUNSET", dash(day.get("sunset"))))
    columns = 3 if len(readings) > 9 or len(readings) % 3 == 0 else 2
    rows = math.ceil(len(readings) / columns)
    grid = pygame.Rect(left.right + gap, area.top, area.right - left.right - gap, top_height)
    width = (grid.width - gap * (columns - 1)) // columns
    height = (grid.height - gap * (rows - 1)) // rows
    for n, (label, value) in enumerate(readings):
        rect = pygame.Rect(grid.left + (n % columns) * (width + gap), grid.top + (n // columns) * (height + gap), width, height)
        _reading(screen, rect, label, value, small_font, row_font)
    _hour_strip(screen, strip, extra.get("hours") or [], fonts)


def _big_font(renderer, h):
    cache = getattr(renderer, "_weather_big_font", None)
    if not cache or cache[0] != h:
        from systems.render import ui_font
        cache = (h, ui_font(max(24, h // 9), bold=True))
        renderer._weather_big_font = cache
    return cache[1]


# --- The radar ------------------------------------------------------------------------------------------

def _scaled_frames(renderer, radar, size):
    """The pictures scaled once for this screen."""
    cache = getattr(renderer, "_radar_scaled", None)
    frames = radar.get("frames") or []
    if not cache or cache[0] is not frames or cache[1] != size or len(cache[2]) != len(frames):
        scaled = [(age, pygame.transform.smoothscale(picture, size)) for age, picture in frames]
        cache = (frames, size, scaled)
        renderer._radar_scaled = cache
    return cache[2]


def render_radar(renderer, lib, now, fonts):
    screen = renderer._app._screen
    extra = lib.get("extra") or {}
    radar = extra.get("radar") or {}
    area = _frame(renderer, f"RADAR {extra.get('place', '')}".strip(), "", "Say: close", now, fonts)
    _title, row_font, small_font = fonts
    line = small_font.get_linesize()
    room = pygame.Rect(area.left, area.top, area.width, area.height - line - 2)
    credit_y = room.bottom + 1
    _text(screen, small_font, _fitted(small_font, radar_data.CREDIT, area.width), DIM, midtop=(area.centerx, credit_y))
    frames = radar.get("frames") or []
    if not frames:
        words = "LOADING THE RADAR..." if extra.get("loading") else "NO RADAR RIGHT NOW"
        _text(screen, row_font, words, TEXT, center=room.center)
        return
    width, height = radar["size"]
    scale = min(room.width / width, room.height / height)
    size = (int(width * scale), int(height * scale))
    picture_rect = pygame.Rect(0, 0, *size)
    picture_rect.center = room.center
    pictures = _scaled_frames(renderer, radar, size)
    steps = len(pictures) + RADAR_LAST_FRAME_HOLD
    step = int(now / RADAR_FRAME_SECONDS) % steps
    age, picture = pictures[min(step, len(pictures) - 1)]
    screen.blit(picture, picture_rect)
    pygame.draw.rect(screen, EDGE, picture_rect.inflate(2, 2), 1)
    x = picture_rect.left + int(radar["marker"][0] * scale)
    y = picture_rect.top + int(radar["marker"][1] * scale)
    radius = max(5, int(height * scale * 0.012))
    pygame.draw.circle(screen, (255, 255, 255), (x, y), radius + int(2 + 2 * math.sin(now * 3)), 1)
    pygame.draw.circle(screen, (255, 80, 80), (x, y), max(2, radius // 2))
    label = "NOW" if not age else f"{age} MIN AGO"
    tag = _text(screen, row_font, label, WARM if not age else TEXT, topleft=(picture_rect.left + 6, picture_rect.top + 6))
    # how far through the hour the loop is
    bar = pygame.Rect(tag.left, tag.bottom + 2, picture_rect.width // 4, max(3, line // 3))
    _bar(screen, bar, (min(step, len(pictures) - 1) + 1) / len(pictures), WARM)
    ramp = ((70, 150, 240), (40, 200, 90), (250, 225, 60), (250, 140, 40), (230, 40, 40))
    slot = (small_font.size("LIGHT")[0] + small_font.size("HEAVY")[0] + 10) // len(ramp)
    legend_right = picture_rect.right - 6
    legend_left = legend_right - slot * len(ramp)
    legend_top = picture_rect.top + 6 + line
    for n, color in enumerate(ramp):
        pygame.draw.rect(screen, color, (legend_left + n * slot, legend_top, slot, max(4, line // 2)))
    _text(screen, small_font, "LIGHT", TEXT, bottomleft=(legend_left, legend_top - 1))
    _text(screen, small_font, "HEAVY", TEXT, bottomright=(legend_right, legend_top - 1))


# --- Severe weather alerts -------------------------------------------------------------------------------

def _wrapped(font, text, room, lines):
    """Up to `lines` lines that fit; a sentence that runs past them ends in dots."""
    rows, row = [], ""
    for word in str(text).split():
        trial = f"{row} {word}".strip()
        if font.size(trial)[0] <= room:
            row = trial
        else:
            rows.append(row)
            row = word
    if row:
        rows.append(row)
    if len(rows) > lines:
        rows = rows[:lines]
        rows[-1] = _fitted(font, rows[-1], room - font.size("...")[0]) + "..."
    return rows


def _alert_box(screen, rect, card, now, fonts):
    _, row_font, small_font = fonts
    color = LEVEL_COLORS.get(card.get("level"), COOL)
    _box(screen, rect)
    pad = max(6, rect.height // 12)
    stripe = pygame.Rect(rect.left, rect.top, max(6, rect.width // 80), rect.height)
    pulsing = card.get("level") == "urgent" and math.sin(now * 5) < -0.2  # only the stripe: the words stay easy to read
    pygame.draw.rect(screen, (150, 50, 44) if pulsing else color, stripe)
    left = stripe.right + pad
    room = rect.right - left - pad
    place = _text(screen, row_font, _fitted(row_font, card.get("event", "").upper(), room), color, topleft=(left, rect.top + pad))
    y = place.bottom + 2
    if card.get("until"):
        y = _text(screen, small_font, _fitted(small_font, card["until"].upper(), room), TEXT, topleft=(left, y)).bottom + 2
    line = small_font.get_linesize()
    for row in _wrapped(small_font, card.get("instruction") or card.get("area", ""), room, max(1, (rect.bottom - pad - y) // line)):
        y = _text(screen, small_font, row, TEXT if card.get("level") != "notice" else DIM, topleft=(left, y)).bottom


def _render_alerts(renderer, lib, now, fonts):
    screen = renderer._app._screen
    tiles, total, first = lib.get("tiles") or [], int(lib.get("total") or 0), int(lib.get("first") or 1)
    extra = lib.get("extra") or {}
    note = f"{first}-{first + len(tiles) - 1} of {total}" if total > len(tiles) else extra.get("source", "")
    hint = "Say: scroll down, scroll up, or close" if total > len(tiles) else "Say: close"
    area = _frame(renderer, f"ALERTS {extra.get('place', '')}".strip(), note, hint, now, fonts)
    if not tiles:
        _text(screen, fonts[0], _fitted(fonts[0], "NO ACTIVE ALERTS", area.width), HEAD, center=area.center)
        return
    gap = max(4, area.height // 40)
    rows = max(len(tiles), 1)
    height = (area.height - gap * (rows - 1)) // rows if len(tiles) >= 3 else min(area.height // 2, (area.height - gap) // rows)
    for n, tile in enumerate(tiles):
        _alert_box(screen, pygame.Rect(area.left, area.top + n * (height + gap), area.width, height), tile["data"], now, fonts)


def _warning_strip(renderer, event, now, fonts):
    """A serious alert in effect shows on every weather screen, over the line of what to say."""
    screen = renderer._app._screen
    w, h = renderer._app.SCREEN_WIDTH, renderer._app.SCREEN_HEIGHT
    small_font = fonts[2]
    text = f"{event} IN EFFECT".upper()
    height = small_font.get_linesize() + 6
    strip = pygame.Rect(int(w * MARGIN), int(h * (1 - MARGIN)) - height + 2, int(w * (1 - 2 * MARGIN)), height)
    pygame.draw.rect(screen, (190, 44, 38) if math.sin(now * 4) > -0.4 else (120, 30, 26), strip)
    _text(screen, small_font, _fitted(small_font, text, strip.width - 8), (255, 240, 230), center=strip.center)


def render(renderer, lib, now):
    """The screen for an open weather view."""
    fonts = renderer._setup_fonts(renderer._app.SCREEN_HEIGHT)
    extra = lib.get("extra") or {}
    if lib.get("kind") == "radar":
        render_radar(renderer, lib, now, fonts)
    elif extra.get("alerts"):
        _render_alerts(renderer, lib, now, fonts)
    elif extra.get("station"):
        _render_station(renderer, lib, now, fonts)
    else:
        _render_days(renderer, lib, now, fonts)
    if extra.get("warning"):
        _warning_strip(renderer, extra["warning"], now, fonts)
