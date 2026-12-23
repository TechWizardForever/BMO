"""Movie and game libraries on BMO's screen (2026-10-28): "Hey BMO, show my movies" / "show my games".

Tiles with a picture and the name under it, numbered, eight to a page; a plain numbered list when nothing has a
picture. "scroll down" / "scroll up" turn the page and "play number 3" plays that one; while a library is open
these and "close" work without "Hey BMO" (like pause and play during a movie). It closes on its own after a few
minutes without a word, and when something starts playing.

Pictures, first found: a poster next to the movie ("Spirited Away.jpg", "Spirited Away-poster.jpg", or
poster/folder/cover in a folder holding just that movie; for a show, in its folder), a game's cover from ES-DE's
media folder or next to the ROM; else, for movies and shows, a still from the video itself, taken once with
ffmpegthumbnailer (or ffmpeg) and kept in ~/.bemo/library-stills. Every tile shows its name too (2026-10-28).

"Hey BMO, show my projects" (2026-11-02) uses the same screen as a plain list: "down" / "up" and "close" the
same way, and "open number 2" opens that project.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

from systems import media

PICTURE_TYPES = (".jpg", ".jpeg", ".png", ".webp")
FOLDER_PICTURES = ("poster", "folder", "cover", "show")
GAME_MEDIA = ("covers", "3dboxes", "miximages", "titlescreens", "screenshots")
GRID_PAGE, LIST_PAGE = 8, 10
# A 480-pixel JPEG this small is a solid colour or nearly (measured 2026-10-28: any solid colour ~1 KB, a title
# card or a fade ~3.4 KB, real scenes 13 KB and up), so BMO tries a later spot (never a solid colour).
MIN_STILL_BYTES = 8000
STILL_SPOTS = ("15%", "30%", "45%", "60%")
IDLE_CLOSE_SECONDS = 180.0


@dataclass(frozen=True)
class Item:
    title: str
    kind: str                       # "movie", "show", "game" or "project"
    key: str                        # what playing it takes: the movie's path, the show's name, the ROM's path; a
                                    # project's slug
    picture: Path | None = None
    still_from: Path | None = None  # a video to take a still from when there's no picture
    data: dict | None = None        # a day's numbers on a weather screen


def _sort_key(title: str) -> str:
    return re.sub(r"^(?:the|a|an)\s+", "", title.lower())


def _picture_named(folder: Path, stems) -> Path | None:
    for stem in stems:
        for kind in PICTURE_TYPES:
            for name in (stem + kind, stem + kind.upper()):
                if (folder / name).is_file():
                    return folder / name
    return None


def movie_picture(path: Path, videos_in_folder: int) -> Path | None:
    found = _picture_named(path.parent, (path.stem, f"{path.stem}-poster", f"{path.stem}.poster"))
    if found is None and videos_in_folder == 1:  # a folder for this one movie
        found = _picture_named(path.parent, FOLDER_PICTURES)
    return found


def show_picture(episodes: list[media.Video]) -> Path | None:
    folder = episodes[0].path.parent
    for place in (folder, folder.parent):  # the episode's folder, or the show's when that one is "Season 1"
        found = _picture_named(place, FOLDER_PICTURES)
        if found:
            return found
    return None


def movie_items(folders) -> list[Item]:
    """Every movie, and one tile per show; by name, ignoring a leading "The"."""
    videos = media.library(folders)
    per_folder: dict[Path, int] = {}
    for video in videos:
        per_folder[video.path.parent] = per_folder.get(video.path.parent, 0) + 1
    items = [Item(v.title, "movie", str(v.path), movie_picture(v.path, per_folder[v.path.parent]), v.path)
             for v in videos if not v.show]
    for show in sorted({v.show for v in videos if v.show}):
        episodes = media.episodes_of(show, videos)
        regular = [v for v in episodes if v.season] or episodes
        items.append(Item(media.short_show(show), "show", show, show_picture(episodes), regular[0].path))
    return sorted(items, key=lambda item: _sort_key(item.title))


def game_items(game_library) -> list[Item]:
    """Every game in BMO's GameCube folder, with its cover when ES-DE (or the folder) has one."""
    items = []
    for game in game_library.scan():
        rom = Path(game.path)
        try:
            relative = rom.relative_to(game_library.gamecube_dir).with_suffix("")
        except ValueError:
            relative = Path(rom.stem)
        picture = _picture_named(rom.parent, (rom.stem,))
        for kind in GAME_MEDIA:
            if picture:
                break
            folder = game_library.artwork_dir / "gc" / kind / relative.parent
            picture = _picture_named(folder, (relative.name,))
        items.append(Item(game.title, "game", str(rom), picture))
    return sorted(items, key=lambda item: _sort_key(item.title))


def music_items(folders, covers: Path | None = None) -> list[Item]:
    """Every song in the music folders (systems/music.py), A to Z by artist, with the cover inside the song (saved in
    `covers`) or its album folder's."""
    from systems import music
    return [Item(music.title(path), "song", str(path), music.cover_file(path, covers)) for path in music.songs(folders)]


def _when(at: str | None, now=None) -> str:
    """'today', 'yesterday', 'Tuesday' within the week, else 'Nov 30'."""
    from datetime import datetime
    try:
        then = datetime.fromisoformat(str(at))
    except (TypeError, ValueError):
        return ""
    then = then.astimezone() if then.tzinfo else then
    now = now or datetime.now(then.tzinfo)
    days = (now.date() - then.date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 7:
        return then.strftime("%A")
    return f"{then.strftime('%b')} {then.day}"


def project_items(projects, now=None) -> list[Item]:
    """Every saved project by name (from ProjectManager.list_projects), the open one marked, the one worked on last
    first (workbench W5); beside each, its status when it isn't active and when it was last worked on."""
    from datetime import datetime, timezone

    def worked(project):
        try:
            return datetime.fromisoformat(str(project.get("last_worked_at"))).astimezone(timezone.utc)
        except (TypeError, ValueError):
            return datetime.min.replace(tzinfo=timezone.utc)
    items = []
    by_name = sorted(projects, key=lambda p: _sort_key(str(p.get("name") or p["slug"])))
    for project in sorted(by_name, key=worked, reverse=True):  # stable: the same time goes A to Z
        status = project.get("status") or "active"
        when = _when(project.get("last_worked_at"), now)
        note = ", ".join(part for part in (status if status != "active" else "", when) if part)
        items.append(Item(str(project.get("name") or project["slug"]) + (" (open)" if project.get("active") else ""),
                          "project", project["slug"], data={"note": note} if note else None))
    return items


# --- Stills from the videos ----------------------------------------------------------------------------

def still_path(video: Path, folder: Path) -> Path:
    try:
        size = video.stat().st_size
    except OSError:
        size = 0
    return Path(folder) / (hashlib.sha1(f"{video}|{size}".encode()).hexdigest()[:20] + ".jpg")


def make_still(video: Path, out: Path, run=subprocess.run, which=shutil.which) -> bool:
    """One frame, 480 pixels wide, from 15 % into the video; a later spot when that one is a solid colour, a title
    card or a fade (the most detailed one tried is kept). True when a picture was made."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp, best = out.with_suffix(".part.jpg"), out.with_suffix(".best.jpg")
    best.unlink(missing_ok=True)
    for n, spot in enumerate(STILL_SPOTS):
        if which("ffmpegthumbnailer"):
            command = ["ffmpegthumbnailer", "-i", str(video), "-o", str(tmp), "-s", "480", "-t", spot, "-q", "8"]
        elif which("ffmpeg"):
            command = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", str(300 + 600 * n), "-i", str(video),
                       "-frames:v", "1", "-vf", "scale=480:-2", str(tmp)]
        else:
            return False
        try:
            done = run(command, capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired):
            break
        if done.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            break
        if not best.is_file() or tmp.stat().st_size > best.stat().st_size:
            tmp.replace(best)
        if best.stat().st_size >= MIN_STILL_BYTES:
            break
    tmp.unlink(missing_ok=True)
    if not best.is_file():
        return False
    best.replace(out)
    return True


def with_stills(items: list[Item], folder: Path) -> list[Item]:
    """The stills already made, as pictures."""
    out = []
    for item in items:
        if item.picture is None and item.still_from is not None:
            still = still_path(item.still_from, folder)
            if still.is_file():
                item = replace(item, picture=still)
        out.append(item)
    return out


def make_stills(view: "LibraryView", items: list[Item], folder: Path, *, make=make_still, stop=lambda: False) -> int:
    """The missing stills, the page on screen first; each one shows up on its tile as it is made."""
    wanted = [item for item in items if item.picture is None and item.still_from is not None]
    first = view.page_keys()
    wanted.sort(key=lambda item: item.key not in first)
    made = 0
    for item in wanted:
        if stop():
            break
        still = still_path(item.still_from, folder)
        if still.is_file() or make(item.still_from, still):
            view.set_picture(item.key, still)
            made += 1
    return made


# --- What's on the screen ------------------------------------------------------------------------------

class LibraryView:
    """Thread-safe: the chat side opens, scrolls and closes it; the renderer draws snapshot()."""

    def __init__(self, clock=time.monotonic):
        self._lock = threading.Lock()
        self._clock = clock
        self.kind: str | None = None
        self.items: list[Item] = []
        self.top = 0
        self.per_page = GRID_PAGE
        self.grid = True
        self.extra: dict = {}  # what a weather screen shows besides its days
        self.carousel = False  # one at a time, with its neighbours beside it (the games, 2026-11-15)
        self._idle_close = IDLE_CLOSE_SECONDS
        self._touched = 0.0
        self.generation = 0

    @property
    def active(self) -> bool:
        with self._lock:
            if self.kind and self._clock() - self._touched > self._idle_close:
                self.kind = None  # nobody has said anything for a while: BMO's face comes back
            return self.kind is not None

    def open(self, kind: str, items: list[Item], grid: bool | None = None, *, per_page: int | None = None,
             extra: dict | None = None, idle_close: float = IDLE_CLOSE_SECONDS, carousel: bool = False,
             keep_workbench: bool = False) -> bool:
        with self._lock:
            if keep_workbench and self.kind == "projects":
                return False
            self.kind, self.items, self.top = kind, list(items), 0
            self.carousel = bool(carousel)
            if carousel:
                grid, per_page = False, 1
            self.grid = any(i.picture or i.still_from for i in items) if grid is None else grid
            self.per_page = per_page or (GRID_PAGE if self.grid else LIST_PAGE)
            self.extra, self._idle_close = dict(extra or {}), float(idle_close)
            self._touched = self._clock()
            self.generation += 1
            return True

    def close(self) -> bool:
        with self._lock:
            was, self.kind = self.kind is not None, None
            self.generation += 1
            return was

    def scroll(self, pages: int) -> bool:
        """Turn the page; False when there is nothing more that way."""
        with self._lock:
            self._touched = self._clock()
            last = max(0, (len(self.items) - 1) // self.per_page * self.per_page)
            new = min(last, max(0, self.top + pages * self.per_page))
            moved, self.top = new != self.top, new
            return moved

    def to_top(self) -> None:
        with self._lock:
            self.top, self._touched = 0, self._clock()

    def to_bottom(self) -> None:
        with self._lock:
            self.top = max(0, (len(self.items) - 1) // self.per_page * self.per_page)
            self._touched = self._clock()

    def item(self, number: int) -> Item | None:
        with self._lock:
            self._touched = self._clock()
            return self.items[number - 1] if 1 <= number <= len(self.items) else None

    def page_keys(self) -> set[str]:
        with self._lock:
            return {item.key for item in self.items[self.top:self.top + self.per_page]}

    def set_picture(self, key: str, picture: Path) -> None:
        with self._lock:
            self.items = [replace(i, picture=picture) if i.key == key and i.picture is None else i
                          for i in self.items]

    def update_extra(self, generation: int, **values) -> bool:
        """From a background job: False when this screen has closed or changed since it started."""
        with self._lock:
            if generation != self.generation:
                return False
            self.extra.update(values)
            return True

    def snapshot(self) -> dict | None:
        if not self.active:
            return None
        with self._lock:
            page = self.items[self.top:self.top + self.per_page]
            nearby = range(max(0, self.top - 3), min(len(self.items), self.top + 4)) if self.carousel else ()
            return {"kind": self.kind, "grid": self.grid, "total": len(self.items), "first": self.top + 1,
                    "extra": dict(self.extra), "carousel": self.carousel,
                    "nearby": [{"number": n + 1, "title": self.items[n].title,
                                "picture": str(self.items[n].picture) if self.items[n].picture else None} for n in nearby],
                    "tiles": [{"number": self.top + i + 1, "title": item.title, "kind": item.kind, "key": item.key,
                               "picture": str(item.picture) if item.picture else None, "data": item.data}
                              for i, item in enumerate(page)]}


# --- What was said -------------------------------------------------------------------------------------
# Many ways to say each (2026-10-28); systems/media_phrases.clean() has already dropped "Hey BMO", "can you",
# "I want to", "please" and the rest, and put Whisper's "Clothes" / "Say number one" right.

# "open games" / "open the game library" stay the ES-DE game frontend (its app names), and "list games" stays the
# spoken count, so those two verbs need "my" / "the movies".
# Project mode's names (2026-12-09), with Whisper's "mood", "mod" and "work bench".
# What Whisper writes for "mode" (live 2026-12-12: "Project Mound." went to the brain as a question).
_MODE = r"(?:mode|mood|mod|modes|mound|mold|molds|mould|mowed|moat|mote|moe|mo|node|made|mud|moade|mall|mole|mount|mounts)"
_WORKBENCH = (r"(?:(?:projects?|project s|projector|prodject|productivity|work) " + _MODE + r"|"
              r"(?:workbench|work bench|work bunch|word bench)(?: mode)?|projects? (?:area|screen|page|view|workspace))")
_WHAT = (r"(?P<what>movies?|films?|shows?|tv shows?|videos?|movie library|movies and shows|shows and movies|cartoons|"
         r"movie list|games?|game library|gamecube games|video games|game list|projects|project list|project folders?|"
         r"music|music library|songs|song list|my songs|tunes|playlist)")
_OPEN = re.compile(
    r"^(?:(?:show|bring up|pull up|see|browse|go to|let me see|give me|display|check out|look at)(?: me)?"
    r"(?: (?:my|the|our|all the|all my|all of my|all our|all of the))?\s*" + _WHAT +
    r"(?: library| list| collection| menu)?|"
    r"(?:list|open|open up) (?:my|all my|all the|our|all of my) " + _WHAT.replace("<what>", "<what2>") + r"|"
    r"open(?: up)?(?: (?:the|our|my))?\s*(?P<opened>movies|films|shows|tv shows|movie library|movie list|video library|"
    r"projects|project list|movie menu|movies menu|video menu|show menu|music menu|song menu|songs menu|project menu|"
    r"projects menu)|"
    r"what (?P<asked>movies|games|shows|films|cartoons|videos|projects|music|songs) (?:do (?:i|we) have|are there|have (?:i|we) got|"
    r"can (?:i|we) (?:watch|play)|are on here|have you got|do you have)|"
    r"what (?:can|could|should) (?:i|we) (?P<listen>listen to)|"
    r"what (?:can|could|should) (?:i|we) (?P<verb>watch|play)|whats there to (?P<verb2>watch|play)|"
    r"what is there to (?P<verb3>watch|play)|(?:my|our) (?P<mine>movies|games|shows|movie list|game list|projects|"
    r"project list|project folders?|music|songs|music library|playlist)|(?:the )?(?P<bare>projects|project list|project folders?)|"
    # More ways in to the games (2026-11-17). Not "open the game library": that's the games app's own name.
    r"(?P<games>(?:the |my )?(?:games|game library|game list|game menu|gamecube games|video games)|"
    r"(?:play|pick|choose|start|find|lets play) (?:a|some|me a) (?:game|video game)s?|(?:its )?game time|"
    r"(?:show me |tell me )?what games (?:we have|i have|you have|there are|weve got|ive got))|"
    # "Let's watch a movie", "I want to watch something" (hunt 2026-12-22: Main took them): the movies to pick from.
    r"(?P<watching>(?:watch|see|find|pick|choose|put on) (?:a|some|me a|me some) (?:movie|film|show|cartoon|tv show)s?|"
    r"watch (?:something|anything|something good|some tv|tv|a little tv)|(?:its )?movie (?:time|night))|"
    # One "project" only after "my": "show me the project" is the open one.
    r"(?:show|bring up|pull up|see|let me see|display)(?: me)? (?:my|all my|all of my) (?P<one>project)|"
    # Project mode by its other names (2026-12-09): "project mode", "open workbench", "the project area".
    r"(?P<workbench>(?:(?:open|open up|enter|start|go to|go into|get into|switch to|change to|turn on|activate|show|"
    r"show me|bring up|pull up|take me to|put me in|back to|go back to|lets go to|lets do|time for) )?"
    r"(?:the |my |your )?" + _WORKBENCH + r"))$")
_NUMBER_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                 "sixteen seventeen eighteen nineteen twenty").split()
_ORDINALS = ("zeroth first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
             "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth").split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}
_TENTHS = {"thirtieth": 30, "fortieth": 40, "fiftieth": 50}


def _plain(text: str) -> str:
    from systems.media_phrases import clean
    return clean(text)


def open_request(text: str) -> str | None:
    """'movies', 'games', 'projects' or 'music' for "show my movies" / "what can I watch" / "let me see my games" / "my projects"."""
    from systems.media_phrases import first
    from systems.sound_alikes import put_right
    found = first(put_right(text), _OPEN.match)
    if not found:
        return None
    if found.group("listen"):
        return "music"
    if found.group("games"):
        return "games"
    if found.group("watching"):
        return "movies"
    if found.group("verb") or found.group("verb2") or found.group("verb3"):
        return "games" if "play" in (found.group("verb"), found.group("verb2"), found.group("verb3")) else "movies"
    if found.group("one") or found.group("workbench"):
        return "projects"
    what = (found.group("what") or found.group("what2") or found.group("opened") or found.group("asked")
            or found.group("mine") or found.group("bare"))
    if what.startswith("project"):
        return "projects"
    if what.startswith(("music", "song", "my song", "tune", "playlist")):
        return "music"
    return "games" if what.startswith(("game", "video game")) else "movies"


def _one_word_number(word: str) -> int | None:
    if re.fullmatch(r"\d+(?:st|nd|rd|th)?", word):
        return int(re.match(r"\d+", word).group())
    for table in (_NUMBER_WORDS, _ORDINALS):
        if word in table:
            return table.index(word)
    return _TENS.get(word) or _TENTHS.get(word) or {"to": 2, "too": 2, "for": 4}.get(word)


# What Whisper writes for a number said after "number" (2026-11-24 command check: "play number tree" launched a game)
_NUMBER_SOUNDS = {"won": "one", "wan": "one", "tree": "three", "free": "three", "tea": "three", "fore": "four",
                  "fur": "four", "fife": "five", "sick": "six", "sex": "six", "seben": "seven", "ate": "eight",
                  "nein": "nine", "tin": "ten"}


def _number_sounds(text: str) -> str:
    return re.sub(r"\b(number|numero) (" + "|".join(_NUMBER_SOUNDS) + r")\b",
                  lambda m: f"{m.group(1)} {_NUMBER_SOUNDS[m.group(2)]}", text, flags=re.IGNORECASE)


def spoken_number(text: str) -> int | None:
    """'3', '3rd', 'three', 'third', 'twenty one', 'twenty first' -> the number ("one second" is not one)."""
    words = text.split()
    if len(words) == 1:
        return _one_word_number(words[0]) or None
    if len(words) == 2 and words[0] in _TENS:
        unit = _one_word_number(words[1])
        if unit and unit < 10:
            return _TENS[words[0]] + unit
    return None


_SCROLL_DOWN = re.compile(
    r"^(?:(?:scroll|page|go|move|swipe|flip)(?: it)? )?(?:down|forward|ahead|further|onward)(?: (?:a|one) page| some| more| a bit)?$|"
    r"^(?:next|the next|another) (?:page|ones|bunch|set|screen|lot)$|^(?:show(?: me)? )?(?:more|some more|the rest)"
    r"(?: (?:movies|games|shows|of them))?$|^keep (?:going|scrolling)$|^scroll$|^next$|^more please$|"
    r"^what else(?: is there| do (?:i|we) have| have (?:i|we) got)?$|^anything else$|^(?:turn|flip) the page$|"
    r"^scroll (?:town|dawn)$")
# Side to side, for the games carousel (2026-11-15); in a list they turn the page the same way.
_RIGHT = re.compile(r"^(?:(?:scroll|go|move|swipe|slide|turn)(?: it)? )?(?:to the )?right(?: one| a bit| once)?$|"
                    r"^(?:the )?next (?:one|game)$|^(?:show me )?(?:the )?one (?:after|on the right)$")
_LEFT = re.compile(r"^(?:(?:scroll|go|move|swipe|slide|turn)(?: it)? )?(?:to the )?left(?: one| a bit| once)?$|"
                   r"^(?:the )?(?:previous|last|other) (?:one|game)$|^(?:show me )?(?:the )?one (?:before|on the left)$")
# The one in the middle of the carousel.
_THIS_ONE = re.compile(r"^(?:(?:play|start|launch|load|open|pick|choose|select|boot|fire up|i(?:ll| will) (?:play|take))"
                       r" )?(?:this|that|it|this one|that one|this game|that game|this song|that song|this track|that track|the one in the middle|"
                       r"the middle one)$")
# Shuffle, while the music is on the screen (2026-11-17).
_SHUFFLE_HERE = re.compile(r"^(?:shuffle|shovel|shuffled|mix (?:it|them) up|shuffle (?:it|them|all|everything|these|the list)"
                           r"(?: up)?|play (?:it|them|these|everything|all of them) (?:on shuffle|shuffled|randomly)|random)$")
_SCROLL_UP = re.compile(
    r"^scroll (?:app|op)$|"
    r"^(?:(?:scroll|page|go|move|swipe|flip)(?: it)? )?(?:up|back|backward|backwards)(?: (?:a|one) page| up| a bit)?$|"
    r"^(?:previous|the previous) (?:page|ones|bunch|set|screen)$|^go back up$|^previous$|^back up$|"
    r"^(?:go )?back a page$")
_TOP = re.compile(r"^(?:scroll|go|move|jump)(?: it| this)? all the way (?:up|to the top|back up)$|"
                  r"^(?:go |scroll |jump |back |take me )?(?:to )?the (?:top|start|beginning|first page)"
                  r"(?: of the list)?$|^top$|^back to the top$|^first page$|^start of the list$")
_BOTTOM = re.compile(r"^(?:go |scroll |jump |take me )?(?:to )?the (?:bottom|end|last page)(?: of the list)?$|"
                     r"^(?:scroll|go|move|jump)(?: it| this)? all the way (?:down|to the bottom|to the end)$|"  # re-check 2026-12-15
                     r"^(?:bottom|last page|end of the list)$")
_ON_SCREEN = (r"weather|forecast|weather station|weather radar|rain radar|radar map|weather map|rain map|radar|doppler|map|"
              r"night sky|sky|moon phase|moon|space station|station|events|planets|stars")
_CLOSE = re.compile(
    r"^(?:close|hide|exit|quit|leave|dismiss|put away)(?: (?:it|this|that|the|my))?"
    r"(?: (?:list|library|movies|games|carousel|game carousel|shows|movie library|game library|movie list|game list|projects|project list|"
    r"project folders|screen|menu|thing|window|weather alerts?|weather warnings?|alerts?|warnings?|help|help center|help menu|"
    r"commands|command list|subjects|" + _WORKBENCH + r"|" + _ON_SCREEN + r"))?(?: away)?$|"
    # Back to his face from project mode (2026-12-09): the owner calls the face "chat mode".
    r"^(?:(?:go |switch |change |get )?(?:back )?(?:to )?(?:the )?(?:chat|chats|chad|chap|shat) " + _MODE + r"|"
    r"(?:go )?back to (?:chatting|chat)|"
    r"(?:turn off|end|stop) " + _WORKBENCH + r")$|"
    # "Turn off the weather alerts" means stop them, so turning off isn't a way to close their screen.
    r"^(?:get rid of|take away) (?:the |my )?(?:weather )?(?:alerts?|warnings?)$|"
    # These also mean other things ("turn off the screen", "turn off the sound"), so they name what's showing.
    r"^(?:get rid of|take away|shut off|turn off)(?: (?:it|this|that)| (?:the |my )?(?:" + _ON_SCREEN + r"))$|"
    r"^(?:take|turn|shut) (?:it|this|that) (?:away|off)$|^(?:thats )?enough$|"
    # The games carousel (2026-11-17). "Close my games" reaches here as "close the game", which chat._closes_carousel
    # takes only with the carousel up and no game running.
    r"^(?:put|take) (?:the |my )?(?:games|game library|game list|carousel) away$|"
    r"^(?:get rid of|take away) (?:the |my )?(?:games|game library|game list|carousel)$|^(?:im |i am |were )?done (?:with the games|playing)$|"
    r"^(?:im |i am |were |we are |all )?done$|^never ?mind$|^forget it$|^(?:thats|that is) (?:all|it)$|"
    r"^no thanks?(?: you)?$|^nothing$|^none(?: of (?:them|these|those))?$|^not (?:now|right now)$|^go away$|"
    r"^put it away$|^(?:go )?back to (?:your|the|bmos?|my) face$|^show (?:your|me your) face$|"
    # More ways (hunt 2026-12-22): "home", "I'm finished", "I don't want any of these"
    r"^(?:go |back )?home$|^(?:im |i am |were |we are |all )?finished$|^i (?:dont|do not) want any of (?:them|these|those)$")
# "play number 3", "number three", "the third one", "I'll take 5", "let's do 2", "go with four", and a plain "three"
_PLAY_NUMBER = re.compile(
    r"^(?:(?:play|watch|start|open|pick|choose|select|put on|launch|load|show me|go with|do|give me|try|"
    r"take|have|ill take|i will take|ill have|i want|how about|what about)(?: the one)?(?: (?:number|no|item))? |number |no |item )?"
    r"(?:the )?(?P<n>.+?)(?: please)?$")


_DELETING = r"(?:delete|deletes|deleted(?= (?:number|project)\b)|remove|removes|trash|erase|scrap|get rid of|throw away|throw out)"
_DELETE = re.compile(rf"^{_DELETING} (?P<what>.+)$")
_DELETE_THIS = re.compile(r"^(?:it|this|that|project|(?:this|that|the|my|the open) project)$")
# Named as a project, so it means one anywhere, not "delete this file from my project" or a file called anything else.
_NAMES_A_PROJECT = re.compile(r"^(?:the |my |this |that )?(?:\w+ ){0,4}project$|^(?:the |my )?project (?:called |named )?(?:\w+ ){0,4}\w+$")
_NOT_A_PROJECT = re.compile(r"\b(?:from|in|of|to|on|at|files?|folders?)\b")


def delete_request(text: str) -> dict | None:
    """"Delete number 2" -> {"number": 2}, "delete project garden" -> {"name": "garden"}, "delete it" -> {"this": True}, each
    with "says_project" when it names a project outright. Only reads the words: the list and a yes decide what happens."""
    from systems.media_phrases import first
    from systems.sound_alikes import put_right

    def read(said):
        found = _DELETE.match(said)
        if not found:
            return None
        what = found.group("what")
        says_project = bool(_NAMES_A_PROJECT.match(what)) and not _NOT_A_PROJECT.search(what)
        if _DELETE_THIS.match(what):
            return {"this": True, "says_project": says_project}
        words = re.sub(r"^(?:the |my )?(?:project )?(?:(?:number|no) )?(?:the )?", "", what)
        if words.endswith(" one") and words.split()[-2] in _ORDINALS:
            words = words[:-4]  # "the third one"
        number = spoken_number(words)
        if number:
            return {"number": number, "says_project": says_project}
        name = re.sub(r" project$", "", re.sub(r"^(?:the |my )?(?:project )?(?:called |named )?", "", what))
        return {"name": name, "says_project": says_project} if name else None
    return first(put_right(text), read)


def command(text: str) -> tuple[str, int] | None:
    """For an open library: ('down', 0), ('up', 0), ('top', 0), ('bottom', 0), ('close', 0), ('play', n), ('here', 0)
    for the one in the middle of the carousel, or ('shuffle', 0) for the music."""
    from systems.media_phrases import first
    from systems.sound_alikes import put_right
    return first(_number_sounds(put_right(text)), _command)


def _command(said: str) -> tuple[str, int] | None:
    if _RIGHT.match(said):
        return "down", 0
    if _LEFT.match(said):
        return "up", 0
    if _THIS_ONE.match(said) and said not in ("this", "that", "it"):
        return "here", 0
    if _SHUFFLE_HERE.match(said):
        return "shuffle", 0
    if _SCROLL_DOWN.match(said):
        return "down", 0
    if _SCROLL_UP.match(said):
        return "up", 0
    if _TOP.match(said):
        return "top", 0
    if _BOTTOM.match(said):
        return "bottom", 0
    if _CLOSE.match(said):
        return "close", 0
    found = _PLAY_NUMBER.match(said)
    if found:
        said_number = found.group("n")
        if said_number.endswith(" one") and said_number.split()[-2] in _ORDINALS:
            said_number = said_number[:-4]  # "the third one"; "twenty one" stays 21
        number = spoken_number(said_number)
        if number:
            return "play", number
    return None
