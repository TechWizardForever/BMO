"""Movies and shows by voice (2026-10-20): "play Spirited Away", "play Jimmy Neutron season 2 episode 3",
"pause", "resume", "next episode", "skip ahead 30 seconds", "stop the movie".

The library is the Videos folder (MEDIA_DIRS). Videos play in Celluloid, Mint's player, full screen with English
audio first (the Ghibli files carry English and Japanese). Control goes through MPRIS, the standard D-Bus media
interface, with gdbus: nothing extra to install. Linux only (systems/adapters boundary).

Shows: a file named "... - S02E03 - Title ..." is season 2, episode 3; "S01E02-E03" covers both. Playing an
episode queues the rest of its season, so "next episode" moves on; the last episode played of each show is
remembered (~/.bemo/media.json), so "play Jimmy Neutron" carries on where it left off.

Where you stopped (2026-10-28): the player saves its place when it closes (mpv's watch-later files, in BMO's own
folder), and the next "play" picks up there; "restart" / "play <title> from the beginning" starts over. While the
player is open BMO notes which file is on (watch()), so a show carries on from the episode last watched even
after the player moved on to the next one by itself: that episode again if it was stopped part way, else the next.
"""
from __future__ import annotations

import difflib
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import unquote
from dataclasses import dataclass, field
from pathlib import Path
from systems import safe_files
from systems.quiet_failures import noted
from systems import programs

try:
    import numpy as np
except ImportError:  # the media module is also read without BMO's environment
    np = None

VIDEO_TYPES = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".wmv", ".mpg", ".mpeg"}
# Full player volume every time; the computer's volume sets how loud. Celluloid otherwise starts at the volume it
# was closed at: 0 after a test, 25 % after a stop said while BMO had it turned down (live 2026-10-28).
PLAYER = ["celluloid", "--mpv-fs=yes", "--mpv-alang=eng,en,english", "--mpv-sid=no", "--mpv-volume=100"]


# Plain mpv (2026-12-23) where there's no Celluloid: Celluloid is mpv inside, so the options are the same, without
# Celluloid's --mpv- in front. BMO steers it through mpv's own control socket (MpvPlayer).
MPV = ["mpv", "--fs=yes", "--alang=eng,en,english", "--sid=no", "--volume=100", "--force-window=yes"]


def player_installed(which=shutil.which) -> bool:
    """BMO's movie player is on this PC: Mint has Celluloid, other Linux may not (2026-12-22, the other-Linux
    audit); plain mpv does as well (2026-12-23)."""
    return bool(which(PLAYER[0]) or which(MPV[0]))


def make_player(watch_later: Path | None = None, socket_path: Path | None = None, which=shutil.which, env=None,
                os_name: str = os.name):
    """BMO's movie player: Celluloid where it's installed (Mint has it, and nothing changes there), else plain mpv.
    BEMO_MOVIE_PLAYER=mpv or celluloid picks one. On Windows always mpv (2026-12-23): its installer puts mpv beside BMO,
    and there's no Celluloid there."""
    wanted = str((os.environ if env is None else env).get("BEMO_MOVIE_PLAYER", "")).strip().lower()
    if os_name != "nt" and wanted != "mpv" and (wanted == "celluloid" or which(PLAYER[0]) or not which(MPV[0])):
        return Player(watch_later=watch_later)
    return MpvPlayer(watch_later=watch_later, socket_path=socket_path)
_EPISODE = re.compile(r"\bS(\d{1,2})E(\d{1,3})(?:-?E(\d{1,3}))?\b", re.I)
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
            "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "ninety": 90, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
            "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "a": 1, "an": 1, "to": 2, "too": 2, "for": 4}


def words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text).lower().replace("'", "")))


@dataclass
class Video:
    path: Path
    title: str                      # "Spirited Away" / episode title
    show: str = ""                  # "The Adventures of Jimmy Neutron Boy Genius" for episodes
    season: int | None = None
    episodes: tuple = field(default_factory=tuple)

    @property
    def spoken(self) -> str:
        if self.show:
            eps = (f"episodes {self.episodes[0]} and {self.episodes[1]}" if len(self.episodes) > 1
                   else f"episode {self.episodes[0]}")
            return f"{short_show(self.show)}, season {self.season}, {eps}"
        return self.title


def short_show(show: str) -> str:
    return re.sub(r"^the adventures of ", "", show, flags=re.I).split(" Boy Genius")[0]


def describe(path: Path) -> Video:
    name = path.stem
    found = _EPISODE.search(name)
    if found:
        show = name[:found.start()].strip(" -._")
        rest = name[found.end():].strip(" -._")
        title = re.sub(r"\s*\((?:\d{3,4}p|[^)]*x26[45])[^)]*\)\s*$", "", rest).strip()
        eps = tuple(int(x) for x in (found.group(2), found.group(3)) if x)
        return Video(path, title or name, show=show.replace(".", " ").strip(), season=int(found.group(1)), episodes=eps)
    parts = re.split(r"[._ ]+", name)
    title = []
    for part in parts:
        if re.fullmatch(r"(?:19|20)\d\d", part) and title:
            break
        if re.fullmatch(r"\d{3,4}p|x26[45]|bdrip|webrip|bluray|dvdrip|hdtv", part, re.I):
            break
        title.append(part)
    return Video(path, " ".join(title) or name)


# Only these folders under Videos hold BMO's movies and shows, the ones "sort my downloads" fills (2026-12-03: a
# clip the owner exported straight into Videos showed up in the movie menu).
LIBRARY_FOLDERS = ("movies", "tv shows")


def _library_roots(folder: Path) -> list[Path]:
    if folder.name.lower() in LIBRARY_FOLDERS:
        return [folder]  # given the Movies or TV Shows folder itself
    return [child for child in sorted(folder.iterdir()) if child.is_dir() and child.name.lower() in LIBRARY_FOLDERS]


def library(folders) -> list[Video]:
    """The movies and shows in the Movies and TV Shows folders of each folder given; anything else is ignored."""
    found = []
    for folder in folders:
        folder = Path(folder).expanduser()
        if not folder.is_dir():
            continue
        for root in _library_roots(folder):
            for path in sorted(root.rglob("*")):
                if path.suffix.lower() in VIDEO_TYPES and path.is_file():
                    found.append(describe(path))
    return found


def _number(word: str | None) -> int | None:
    if word is None:
        return None
    digits = re.fullmatch(r"(\d+)(?:st|nd|rd|th)?", word)
    return int(digits.group(1)) if digits else _NUMBERS.get(word)


def _episode_phrase(said: str) -> str:
    """'the first episode of jimmy neutron' / 'episode 3 of season 2 of jimmy neutron' / 'season 2 of jimmy
    neutron' -> 'jimmy neutron season N episode N' (live 2026-10-20: "play the first episode of Jimmy Neutron")."""
    said = re.sub(r"\bs ?(\d{1,2}) ?e ?(\d{1,3})\b", r"season \1 episode \2", said)  # "s2e3", "s 2 e 3"
    # "the next episode of jimmy neutron": the show, carried on from the last one watched (2026-11-24)
    said = re.sub(r"^(?:the )?next episode (?:of|from) ", "", said)
    found = re.match(r"^(?:the )?(\w+) episode (?:of season (\w+) )?(?:of|from) (.+)$", said)
    if found and _number(found.group(1)):
        return f"{found.group(3)} season {found.group(2) or 1} episode {found.group(1)}"
    found = re.match(r"^episode (\w+) (?:of season (\w+) )?(?:of|from) (.+)$", said)
    if found:
        return f"{found.group(3)} season {found.group(2) or 1} episode {found.group(1)}"
    found = re.match(r"^(?:the )?(?:(\w+) season|season (\w+)) (?:of|from) (.+)$", said)
    if found:
        return f"{found.group(3)} season {found.group(1) or found.group(2)} episode 1"
    return said


def find(query: str, videos: list[Video], last_played: dict | None = None, resumable=None) -> Video | None:
    """The video meant by what was said after "play", or None. resumable(path): True when that file was stopped
    part way (a show then carries on with that episode rather than the next one)."""
    said = words(query)
    said = re.sub(r"^(?:the movie|the film|the show|an episode of|some|a bit of)\s+", "", said)
    # "the last episode of Twin Peaks" (2026-12-15: it went to the game launcher)
    last = re.match(r"^(?:the )?(?:last|latest|final|newest|most recent) episode (?:of|from) ", said)
    if last:
        said = said[last.end():]
    said = _episode_phrase(said)
    season = re.search(r"\bseason (\w+)", said)
    episode = re.search(r"\bepisode (\w+)", said)
    name = re.sub(r"\b(?:season|episode) \w+", " ", said)
    name = re.sub(r"\b(?:the next|next) episode\b|\bfrom the (?:start|beginning)\b", " ", name).strip()
    if not name:
        return None
    best, best_score = None, 0.0
    for video in videos:
        for candidate in filter(None, (words(video.show), words(short_show(video.show)) if video.show else "",
                                       words(video.title))):
            if set(name.split()) <= set(candidate.split()):
                score = 1.0 + len(name) / max(1, len(candidate))
            else:
                score = difflib.SequenceMatcher(None, name, candidate).ratio()
            if score > best_score:
                best, best_score = video, score
    if best is None or best_score < 0.75:
        return None
    if not best.show:
        return best
    episodes = episodes_of(best.show, videos)
    if last:
        regular = [v for v in episodes if v.season] or episodes
        return regular[-1]
    if season or episode:
        want_season = _number(season.group(1)) if season else None
        want_episode = _number(episode.group(1)) if episode else 1
        for video in episodes:
            if (want_season is None or video.season == want_season) and want_episode in video.episodes:
                return video
        return None
    return show_episode(episodes, last_played, resumable)


def show_episode(episodes: list[Video], last_played: dict | None = None, resumable=None) -> Video:
    """Where a show carries on: the episode last watched if it was stopped part way, else the one after it;
    the first regular episode for a show not watched yet. `episodes` in order."""
    last = (last_played or {}).get(episodes[0].show)
    paths = [str(v.path) for v in episodes]
    if last in paths:
        at = paths.index(last)
        if resumable is not None and resumable(Path(last)):
            return episodes[at]
        if at + 1 < len(paths):
            return episodes[at + 1]
    regular = [v for v in episodes if v.season and v.season > 0]
    return (regular or episodes)[0]


_COUNT = re.compile(r"^(?:hey \w+ )?(?:so |and |um |okay |ok )?how many (?P<what>episodes|seasons|eps)\b"
                    r"(?: (?:are|is) there| do (?:i|we|you) have| have (?:i|we) got| are| is)?"
                    r"(?: (?:in|of|for|does|did) (?:season (?P<season>\w+) (?:of|in) )?)?(?P<name>.+?)"
                    r"(?: (?:have|has|got|in my library|in the library|do (?:i|we) have|are there|is there))?$")


def count_question(text: str, videos: list[Video]) -> str | None:
    """'How many episodes are in Twin Peaks?' answered from the files themselves, or None when it isn't one or the
    show isn't there (live 2026-12-14: Main said 29 episodes in three seasons; the library has 48)."""
    found = _COUNT.match(words(text))
    if not found:
        return None
    name = found.group("name")
    season_said = found.group("season")
    inner = re.search(r"\b(?:in )?season (\w+)$", name)
    if inner and not season_said:
        season_said, name = inner.group(1), name[:inner.start()].strip()
    name = re.sub(r"^(?:the show|the series|my show)\s+", "", name).strip()
    shows = {v.show for v in videos if v.show}
    best, best_score = None, 0.0
    for show in shows:
        for candidate in (words(show), words(short_show(show))):
            if name and set(name.split()) <= set(candidate.split()):
                score = 1.0
            else:
                score = difflib.SequenceMatcher(None, name, candidate).ratio()
            if score > best_score:
                best, best_score = show, score
    if best is None or best_score < 0.75:
        return None
    episodes = {(v.season, e) for v in videos if v.show == best for e in v.episodes}
    seasons = sorted({s for s, _ in episodes if s})
    spoken = short_show(best)
    if season_said:
        season = _number(season_said)
        here = sorted(e for s, e in episodes if s == season)
        if not here:
            return f"I don't have season {season} of {spoken}. I have season{'s' if len(seasons) != 1 else ''} " \
                   f"{', '.join(map(str, seasons))}."
        return f"I have {len(here)} episode{'s' if len(here) != 1 else ''} of season {season} of {spoken}."
    per = ", ".join(f"season {s}: {sum(1 for x, _ in episodes if x == s)}" for s in seasons)
    specials = sum(1 for s, _ in episodes if not s)
    if specials:  # season 0 is the specials
        per += f", and {specials} special{'s' if specials != 1 else ''}"
    if found.group("what") == "seasons":
        return f"I have {len(seasons)} season{'s' if len(seasons) != 1 else ''} of {spoken}: {per}."
    return f"I have {len(episodes)} episodes of {spoken}, in {len(seasons)} season{'s' if len(seasons) != 1 else ''}: {per}."


# Only about the owner's own (re-check 2026-12-15: "how many movies are there in Harry Potter" got the library count).
_LIBRARY_COUNT = re.compile(r"^\W*(?:so |and |okay |ok )?how many (?P<what>movies|films|shows|tv shows|series|videos|songs|tracks)"
                            r"(?: (?:do (?:i|we|you) have|have (?:i|we|you) got|are (?:in|on) (?:my|the|your) (?:library|computer|list)|"
                            r"are there in (?:my|the|your) library|(?:do|have) (?:i|we) (?:own|got)))?\W*$", re.I)


def library_count(text: str, videos: list[Video], songs: int | None = None) -> str | None:
    """'How many movies do I have?' from the files (2026-12-15: it went to Main, who doesn't see the library)."""
    from systems.grounding import without_politeness
    found = _LIBRARY_COUNT.search(without_politeness(text))  # "how many movies do I have, please"
    if not found:
        return None
    what = found.group("what").lower()
    if what in ("songs", "tracks"):
        return None if songs is None else f"You have {songs} song{'s' if songs != 1 else ''}."
    movies = sum(1 for v in videos if not v.show)
    shows = len({v.show for v in videos if v.show})
    if what in ("shows", "tv shows", "series"):
        return f"You have {shows} show{'s' if shows != 1 else ''}."
    return f"You have {movies} movie{'s' if movies != 1 else ''} and {shows} show{'s' if shows != 1 else ''}."


def episodes_of(show: str, videos: list[Video]) -> list[Video]:
    return sorted((v for v in videos if v.show == show), key=lambda v: (v.season, v.episodes))


def queue_for(video: Video, videos: list[Video]) -> list[Path]:
    """The video, then the rest of its season (so "next episode" works)."""
    if not video.show:
        return [video.path]
    season = sorted((v for v in videos if v.show == video.show and v.season == video.season),
                    key=lambda v: v.episodes)
    paths = [v.path for v in season]
    return paths[paths.index(video.path):] if video.path in paths else [video.path]


class Player:
    """Celluloid through MPRIS (gdbus). watch_later: the folder where the player saves its place on closing."""

    def __init__(self, run=programs.run, popen=programs.popen, watch_later: Path | None = None):
        self._run, self._popen = run, popen
        self.watch_later = Path(watch_later) if watch_later else None

    def _gdbus(self, *args, timeout=5):
        return self._run(["gdbus", "call", "--session", *args], capture_output=True, text=True, timeout=timeout,
                         check=False)

    def bus_name(self) -> str | None:
        """BMO's own player (Celluloid), never another one. Live 2026-12-22: with the owner's YouTube video playing in
        Chrome and music on, "rewind the movie two minutes" moved the YouTube video back and said "Okay."."""
        done = self._gdbus("--dest", "org.freedesktop.DBus", "--object-path", "/org/freedesktop/DBus",
                           "--method", "org.freedesktop.DBus.ListNames")
        names = re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", done.stdout or "")
        return next((n for n in names if "celluloid" in n.lower()), None)

    def running(self) -> bool:
        return self.bus_name() is not None

    def bmo_player_open(self) -> bool:
        """BMO's own player (Celluloid) is open. A browser tab is a media player too (live 2026-10-21: a Chrome
        window made BMO think a video was on), but it isn't BMO's movie."""
        return "celluloid" in (self.bus_name() or "").lower()

    def play_files(self, paths: list[Path], from_start: bool = False) -> None:
        command = list(PLAYER)
        if self.watch_later:
            self.watch_later.mkdir(parents=True, exist_ok=True)
            # Only the place is saved: the volume was too, turned down for "Hey BMO" (live 2026-10-28).
            command += ["--mpv-save-position-on-quit=yes", "--mpv-watch-later-options=start",
                        f"--mpv-watch-later-directory={self.watch_later}"]
            if from_start:
                command.append("--mpv-resume-playback=no")
            for path in paths:
                keep_only_position(path, self.watch_later)
        self._popen([*command, *[str(p) for p in paths]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)

    def _property(self, name: str, prop: str) -> str:
        return self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                           "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", prop).stdout or ""

    def now_playing(self) -> tuple[Path, float, float | None] | None:
        """(file, seconds in, length in seconds) of what BMO's player has on, or None."""
        name = self.bus_name()
        if not name or "celluloid" not in name.lower():
            return None
        meta = self._property(name, "Metadata")
        url = re.search(r"'xesam:url': <'file://([^']+)'>", meta)
        if not url:
            # Celluloid leaves the player's url empty and its length 0 for some files (live 2026-12-17: a Jimmy Neutron
            # episode; "what am I watching", "go to" and "how long is left" all failed). Its track list has the file.
            track = re.search(r"'mpris:trackid': <objectpath '([^']+)'>", meta)
            listed = self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                                 "org.mpris.MediaPlayer2.TrackList.GetTracksMetadata", f"['{track.group(1)}']"
                                 ).stdout if track else ""
            url = re.search(r"'xesam:uri': <'file://([^']+)'>", listed or "")
        if not url:
            return None
        path = Path(unquote(url.group(1)))
        length = re.search(r"'mpris:length': <(?:int64|uint64)? ?(\d+)>", meta)
        seconds = int(length.group(1)) / 1e6 if length and int(length.group(1)) > 0 else self._length(path)
        position = re.search(r"<(?:int64 )?(-?\d+)>", self._property(name, "Position"))
        return path, max(0.0, int(position.group(1)) / 1e6) if position else 0.0, seconds

    def _length(self, path: Path) -> float | None:
        """A video's length from the file itself, when the player doesn't say (kept per file)."""
        lengths = self.__dict__.setdefault("_lengths", {})
        if path not in lengths:
            try:
                done = self._run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0",
                                  str(path)], capture_output=True, text=True, timeout=10, check=False)
                lengths[path] = float(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None
            except (OSError, ValueError, subprocess.TimeoutExpired):
                lengths[path] = None
        return lengths[path]

    def restart(self) -> bool:
        """Back to the start of what's on (a big backwards Seek is ignored by Celluloid: tried 2026-10-28)."""
        name = self.bus_name()
        if not name:
            return False
        track = re.search(r"'mpris:trackid': <objectpath '([^']+)'>", self._property(name, "Metadata"))
        if not track:
            return False
        return self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                           "org.mpris.MediaPlayer2.Player.SetPosition", f"objectpath '{track.group(1)}'",
                           "int64 0").returncode == 0

    def control(self, method: str, *args: str) -> bool:
        name = self.bus_name()
        if not name:
            return False
        done = self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2",
                           "--method", f"org.mpris.MediaPlayer2.Player.{method}", *args)
        return done.returncode == 0

    def quit(self) -> bool:
        """Close the player (MPRIS Quit), so BMO's face is back."""
        name = self.bus_name()
        if not name:
            return False
        return self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2",
                           "--method", "org.mpris.MediaPlayer2.Quit").returncode == 0

    def status(self) -> str | None:
        """'Playing', 'Paused', 'Stopped', or None without a player."""
        name = self.bus_name()
        if not name:
            return None
        done = self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                           "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
        found = re.search(r"'(Playing|Paused|Stopped)'", done.stdout or "")
        return found.group(1) if found else None

    def volume(self) -> float | None:
        name = self.bus_name()
        if not name:
            return None
        done = self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                           "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", "Volume")
        found = re.search(r"<([0-9.]+)>", done.stdout or "")
        return float(found.group(1)) if found else None

    def set_volume(self, value: float) -> bool:
        name = self.bus_name()
        if not name:
            return False
        return self._gdbus("--dest", name, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                           "org.freedesktop.DBus.Properties.Set", "org.mpris.MediaPlayer2.Player", "Volume",
                           f"<{max(0.0, min(1.5, value)):.3f}>").returncode == 0

    def seek(self, seconds: float) -> bool:
        # Typed: gdbus takes a bare "-10000000" for an option and refuses the call, so going back never worked
        # (live 2026-10-28: "what did he say?").
        return self.control("Seek", f"int64 {int(seconds * 1_000_000)}")


class MpvPlayer(Player):
    """Plain mpv, steered through its JSON control socket (2026-12-23): for a PC without Celluloid, and the way
    Windows Lite steers it, where the socket is a named pipe. Whatever answers on BMO's own socket is the player he
    started, never a browser's video or another mpv."""

    def __init__(self, run=programs.run, popen=programs.popen, watch_later: Path | None = None,
                 socket_path: Path | str | None = None, timeout: float = 1.0):
        super().__init__(run, popen, watch_later)
        if os.name == "nt":  # a pipe's name is for the whole PC, so his has the user's name in it
            self.socket_path = str(socket_path or rf"\\.\pipe\bemo-mpv-{getpass.getuser()}")
        else:
            runtime = os.environ.get("XDG_RUNTIME_DIR") or str(Path.home() / ".cache")
            self.socket_path = Path(socket_path or Path(runtime) / "bemo-mpv.sock")
        self.timeout = timeout
        self._request = 0

    def _ask(self, *command):
        """mpv's answer to one command; OSError when no mpv answers or it refuses the command."""
        self._request += 1
        wanted = self._request
        line = json.dumps({"command": list(command), "request_id": wanted}).encode() + b"\n"
        if os.name == "nt":
            return self._ask_pipe(line, wanted)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
            link.settimeout(self.timeout)
            link.connect(str(self.socket_path))
            link.sendall(line)
            return self._answer(lambda: link.recv(65536), wanted)

    @staticmethod
    def _answer(read, wanted: int):
        buffer = b""
        while True:
            chunk = read()
            if not chunk:
                raise OSError("mpv closed its socket")
            buffer += chunk
            while b"\n" in buffer:  # its own events (pause, seek) come on the same socket
                line, buffer = buffer.split(b"\n", 1)
                try:
                    reply = json.loads(line or b"{}")
                except ValueError:
                    continue
                if reply.get("request_id") == wanted:
                    if reply.get("error") != "success":
                        raise OSError(f"mpv: {reply.get('error')}")
                    return reply.get("data")

    def _ask_pipe(self, line: bytes, wanted: int):
        """Windows: mpv listens on a named pipe, opened like a file. A pipe can't be read with a time limit, so it's
        read on a thread that's let go when mpv hasn't answered in time (the read ends when mpv does)."""
        pipe = open(self.socket_path, "r+b", buffering=0)  # OSError when there's no mpv with it open
        result = {}

        def talk():
            try:
                pipe.write(line)
                result["data"] = self._answer(lambda: pipe.read(65536), wanted)
            except OSError as error:
                result["error"] = error

        worker = threading.Thread(target=talk, daemon=True)
        worker.start()
        worker.join(self.timeout)
        if worker.is_alive():
            raise OSError("mpv didn't answer")
        pipe.close()
        if "error" in result:
            raise result["error"]
        return result.get("data")

    def _get(self, name: str):
        try:
            return self._ask("get_property", name)
        except OSError:
            return None

    def _did(self, *command) -> bool:
        try:
            self._ask(*command)
            return True
        except OSError:
            return False

    def bus_name(self) -> str | None:
        return "mpv" if self.running() else None

    def running(self) -> bool:
        return self._get("pid") is not None

    def bmo_player_open(self) -> bool:
        return self.running()

    def play_files(self, paths: list[Path], from_start: bool = False) -> None:
        if self.running():
            self._did("quit")  # one player: the new movie takes its place, as Celluloid's does
        if os.name != "nt":  # a socket file; on Windows a pipe, which mpv makes itself
            self.socket_path.parent.mkdir(parents=True, exist_ok=True)
            self.socket_path.unlink(missing_ok=True)
        command = [*MPV, f"--input-ipc-server={self.socket_path}"]
        if self.watch_later:
            self.watch_later.mkdir(parents=True, exist_ok=True)
            command += ["--save-position-on-quit=yes", "--watch-later-options=start",
                        f"--watch-later-directory={self.watch_later}"]
            if from_start:
                command.append("--resume-playback=no")
            for path in paths:
                keep_only_position(path, self.watch_later)
        self._popen([*command, "--", *[str(p) for p in paths]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)

    def now_playing(self) -> tuple[Path, float, float | None] | None:
        path = self._get("path")
        if not path:
            return None
        path = Path(path)
        if not path.is_absolute():
            path = Path(self._get("working-directory") or "/") / path
        position = self._get("time-pos")
        length = self._get("duration")
        return (path, max(0.0, float(position or 0.0)),
                float(length) if length and float(length) > 0 else self._length(path))

    def restart(self) -> bool:
        return self._did("seek", 0, "absolute")

    def control(self, method: str, *args: str) -> bool:
        if method == "Seek":  # MPRIS's microseconds, as "int64 -10000000" (the number, not the 64 of int64)
            found = re.findall(r"-?\d+", " ".join(args))
            return bool(found) and self.seek(int(found[-1]) / 1_000_000)
        steps = {"Play": ("set_property", "pause", False), "Pause": ("set_property", "pause", True),
                 "PlayPause": ("cycle", "pause"), "Next": ("playlist-next",), "Previous": ("playlist-prev",),
                 "Stop": ("quit",)}
        return method in steps and self._did(*steps[method])

    def quit(self) -> bool:
        if not self.running():
            return False
        if self._did("quit"):
            return True
        return not self.running()  # it may close before it answers

    def status(self) -> str | None:
        if not self.running():
            return None
        if self._get("idle-active"):
            return "Stopped"
        return "Paused" if self._get("pause") else "Playing"

    def volume(self) -> float | None:
        level = self._get("volume")
        return float(level) / 100 if level is not None else None  # MPRIS's scale: 1.0 is full

    def set_volume(self, value: float) -> bool:
        return self._did("set_property", "volume", round(max(0.0, min(1.5, value)) * 100, 1))

    def seek(self, seconds: float) -> bool:
        return self._did("seek", float(seconds), "relative")


_THING = r"(?:movie|video|show|episode|film|player|media player|celluloid|playback|playing|tv|cartoon|thing)"
_OBJ = r"(?: (?:it|this|that|(?:the|this|that|my) " + _THING + r"|" + _THING + r"))?"
_A_BIT = r"(?: (?:a (?:bit|little|little bit|second|sec|moment|minute)|for a (?:bit|second|sec|moment|minute)))?"
# Many ways to say each (2026-10-28: not just one exact phrase). Checked in this order.
_CONTROL = (
    ("Restart", re.compile(
        r"^(?:restart" + _OBJ + r"|start over|begin again|start" + _OBJ + r" over|"
        r"(?:go|rewind|skip|jump|take it) (?:back )?to the (?:start|beginning|top)|back to the (?:start|beginning|top)|"
        r"(?:start|play|watch)" + _OBJ + r"(?: again)? from the (?:start|beginning|top)|"
        r"from the (?:start|beginning|top)" + _OBJ + r")$")),
    ("Pause", re.compile(
        r"^(?:pause|hold on|hold up|hold it|hang on|wait|freeze|one (?:second|sec|moment|minute)|"
        r"(?:stop|pause) for a (?:second|sec|moment|minute|bit)|give me a (?:second|sec|moment|minute))"
        + _OBJ + _A_BIT + r"$")),
    ("Play", re.compile(
        r"^(?:resume|unpause|continue|keep (?:playing|going|watching)|go on|carry on|play|start it again|start again|"
        r"start it back up|press play|hit play|let it play|back on|go ahead)" + _OBJ + r"$")),
    ("Stop", re.compile(
        r"^(?:stop|close|quit|exit|end|turn off|shut off|kill|stop watching|stop playing)" + _OBJ + r"(?: now| again)?$|"
        r"^(?:stop|close|turn|shut|switch) (?:it|this|that|the " + _THING + r") off$|"
        r"^(?:im|were|i am|we are) done(?: watching)?" + _OBJ + r"$|^(?:thats|that is) enough$|^enough$|"
        r"^no more (?:movies?|shows?|tv|cartoons?|watching)$|^turn off the tv$|^close the player$|"
        r"^(?:stop|turn off|close) everything$|^turn everything off$")),  # hunt 2026-12-22
    ("Next", re.compile(
        r"^(?:next|next (?:episode|one|please)|"
        r"(?:play|start|put on|go to|skip to|move on to|move to|on to) the next(?: (?:episode|one))?|"
        r"skip(?: (?:this|the))? episode|the next (?:one|episode)|another (?:one|episode)|"
        r"play another(?: (?:one|episode))?|next show|move on)$")),
    ("Previous", re.compile(
        r"^(?:previous|previous (?:episode|one)|last episode|the (?:episode|one) before|(?:go )?back (?:one|an?) episode|"
        r"(?:play|go to|start|put on|go back to) the (?:previous|last) (?:episode|one)|the previous (?:episode|one))$")),
    ("Seek+", re.compile(
        r"^(?:skip|skip (?:ahead|forward)|fast forward|forward|jump (?:ahead|forward)|go (?:ahead|forward)|"
        r"move (?:ahead|forward)|fast forward (?:it|(?:the|this) (?:movie|show|episode|video|film|cartoon)))"
        r"(?: a (?:bit|little|little bit))?$")),
    ("Seek-", re.compile(
        r"^(?:rewind|go back|back up|skip back(?:wards?)?|jump back|go backwards?|rewind (?:it|that)|"
        r"rewind (?:the|this) (?:movie|show|episode|video|film|cartoon)|"
        r"what did (?:he|she|they|it) (?:just )?say|say that again|replay that|play that again|i missed that|"
        r"run (?:it|that) back)(?: a (?:bit|little|little bit))?$")),
)
_SEEK = re.compile(r"^(?:skip|jump|go|fast forward|forward|rewind|go back|back up|move|seek|skip back|jump back)"
                   r"(?: (ahead|forward|back|backward|backwards))?(?: by| about| like)? (?P<amount>.+?) "
                   r"(seconds?|secs?|minutes?|mins?|hours?)(?: (ahead|forward|back|backward|backwards))?$")
_VERB_FORMS = {"stops": "stop", "stopped": "stop", "stopping": "stop", "clothes": "close", "closed": "close",
               "closes": "close", "pauses": "pause", "paused": "pause", "skips": "skip", "skipped": "skip"}
SKIP_SECONDS, BACK_SECONDS = 30.0, 10.0
# "Go to 10 minutes" is a place in the movie, not a jump (2026-12-15: "to" was heard as "two", so it jumped 12 minutes
# ahead, and "go to 1 hour" 3 hours ahead).
_POSITION = re.compile(r"^(?:go|jump|skip|seek|fast forward|move|take it|take me|rewind|go back|skip back|jump back)"
                       r"(?: (?:ahead|forward|back|backward|backwards|right))? to(?: the)? (?:(?P<hours>\S+) hours?(?: and)? )?"
                       r"(?:(?P<amount>\S+(?: \S+)?) (?P<unit>seconds?|secs?|minutes?|mins?|hours?))?(?: mark| point| in)?$")
# Two units in one jump (the owner's "fast forward an hour and eleven minutes", 2026-12): read as a duration.
_SEEK_LONG = re.compile(r"^(?P<verb>skip|jump|go|fast forward|forward|rewind|go back|back up|move|seek|skip back|jump back)"
                        r"(?: (?P<dir>ahead|forward|back|backward|backwards))?(?: by)? "
                        r"(?P<dur>\S+ (?:hours?|minutes?)(?: and| ,)? (?:a half|\S+ (?:minutes?|seconds?)))"
                        r"(?: (?P<dir2>ahead|forward|back|backward|backwards))?$")
# A number with no unit is seconds: "jump ahead 10", "forward 30", "back 15" (2026-12-15).
# Without a unit only as a number written in digits, 5 or more (re-check 2026-12-15: "skip two" jumped 2 seconds).
_SEEK_BARE = re.compile(r"^(?P<verb>skip|jump|go|fast forward|forward|rewind|go back|back up|back|move|seek|skip back|jump back)"
                        r"(?: (?P<dir>ahead|forward|back|backward|backwards))?(?: by)? (?:(?P<digits>\d+)|"
                        r"(?P<amount>\d+|[a-z]+(?: [a-z]+)?) (?P<unit>seconds?|secs?|minutes?|mins?|hours?))$")


_GO_TO = r"^(?:go|jump|skip|seek|fast forward|move|take it|take me|rewind|go back|skip back|jump back)(?: (?:ahead|forward|back|backward|backwards|right))? to(?: the)? "


def _halves(said: str) -> str:
    """"An hour and a half", "2 and a half minutes", "half an hour" as one amount ("1point5 hours") (hunt 2026-12-16)."""
    said = re.sub(r"\bhalf an? hour\b", "30 minutes", said)

    def half(number, unit, whole):
        amount = _amount(number)
        return f"{amount + 0.5:g}".replace(".", "point") + f" {unit}" if amount else whole
    said = re.sub(r"\b(\S+) (hours?|minutes?|mins?|seconds?) and a half\b", lambda m: half(m[1], m[2], m[0]), said)
    return re.sub(r"\b(\S+) and a half (hours?|minutes?|mins?|seconds?)\b", lambda m: half(m[1], m[2], m[0]), said)


END = float("inf")  # "go to the end": the player's last minute


def position_command(text: str) -> float | None:
    """The place asked for in "go to 10 minutes", "jump to 1 hour 20 minutes", "go to 1:30", in seconds; END for "go to
    the end"; else None."""
    from systems.media_phrases import variants
    clock = re.search(r"\b(?:go|jump|skip|seek|move|take me|fast forward|rewind)(?: (?:ahead|forward|back|right))? to(?: the)? "
                      r"(\d{1,2}):(\d{2})(?::(\d{2}))?\b", str(text or ""), re.I)
    if clock:  # as a player shows it: "1:30" is a minute and a half, "1:30:00" an hour and a half (hunt 2026-12-16)
        parts = [int(n) for n in clock.groups() if n is not None]
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2] if len(parts) == 3 else parts[0] * 60 + parts[1])
    for said in variants(text):
        plain = _halves(_plain(said))
        if re.fullmatch(_GO_TO + r"(?:very )?end(?: of (?:it|the (?:movie|show|episode|film|video)))?", plain):
            return END
        found = _POSITION.match(plain)
        if not found or not (found.group("amount") or found.group("hours")):
            continue
        total = 0.0
        if found.group("hours"):
            hours = _amount(found.group("hours"))
            if hours is None:
                continue
            total += hours * 3600
        if found.group("amount"):
            amount = _amount(found.group("amount"))
            if amount is None:
                continue
            unit = found.group("unit")
            total += amount * (3600 if unit.startswith("hour") else 60 if unit.startswith("min") else 1)
        return total
    return None


def _plain(text: str) -> str:
    """The words without "Hey BMO" (misheard too), fillers, politeness or "we must", with Whisper's usual mishearings
    put right (systems/media_phrases.py; live 2026-10-20 to 10-28)."""
    from systems.media_phrases import clean
    said = re.sub(r"^\W*(?:he|hey|hi|hit|a)\s+be\s+my\b[\s,.!]*", "", str(text), flags=re.I)  # "He be my pause."
    said = clean(said)
    said = re.sub(r"^(?:(?:we|you|i)\s+(?:must|need to|should|have to|want to|gotta|got to))\s+", "", said)
    return " ".join(_VERB_FORMS.get(w, w) for w in _with_smaller_unit(said).split())


_ONES = r"(?:one|two|three|four|five|six|seven|eight|nine)"
_NUMBER_WORDS = (rf"(?:\d{{1,2}}|(?:twenty|thirty|forty|fifty) {_ONES}|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
                 rf"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|{_ONES})")


def _with_smaller_unit(said: str) -> str:
    """"Rewind one minute thirty", "go to one hour twenty" (hunt 2026-12-22): the smaller unit left off the end."""
    said = re.sub(rf"^(.*\b(?:hours?|hrs?)) ({_NUMBER_WORDS})$", r"\1 \2 minutes", said)
    return re.sub(rf"^(.*\b(?:minutes?|mins?)) ({_NUMBER_WORDS})$", r"\1 \2 seconds", said)


def _amount(text: str) -> float | None:
    """'30', 'thirty', 'twenty five', 'a', 'half a', 'a couple of', 'a few' -> a number."""
    text = text.strip()
    special = {"a": 1, "an": 1, "one": 1, "half a": 0.5, "half an": 0.5, "a half": 0.5, "a couple": 2,
               "a couple of": 2, "couple": 2, "couple of": 2, "a few": 3, "few": 3}
    if text in special:
        return float(special[text])
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    if re.fullmatch(r"\d+point\d+", text):
        return float(text.replace("point", "."))
    total = 0
    for word in text.split():
        value = _number(word)
        if value is None:
            return None
        total += value
    return float(total) or None


def control_command(text: str, titles=()) -> tuple[str, float] | None:
    """('Pause', 0) / ('Seek', -30.0) for a player command, else None (a stray first word is tried without)."""
    from systems.media_phrases import variants
    for said in variants(text):
        found = _control(" ".join(_VERB_FORMS.get(w, w) for w in _with_smaller_unit(re.sub(
            r"^(?:(?:we|you|i)\s+(?:must|need to|should|have to|want to|gotta|got to))\s+", "", _halves(said))).split()), titles)
        if found:
            return found
    return None


def _control(said: str, titles=()) -> tuple[str, float] | None:
    """`titles`: names of what's in the library, so "stop Jimmy Neutron" / "close Spirited Away" close the player."""
    for method, pattern in _CONTROL:
        if pattern.match(said):
            if method == "Seek+":
                return "Seek", SKIP_SECONDS
            if method == "Seek-":
                return "Seek", -BACK_SECONDS
            return method, 0.0
    if _POSITION.match(said) and position_command(said) is not None:
        return None  # a place in the movie: position_command's
    long_jump = _SEEK_LONG.match(said)
    if long_jump:
        from systems.reminders import duration_seconds, plain
        seconds = duration_seconds(plain(long_jump.group("dur")))
        if seconds:
            backwards = (long_jump.group("verb") in ("rewind", "go back", "back up", "skip back", "jump back") or
                         (long_jump.group("dir") or long_jump.group("dir2") or "").startswith("back"))
            return "Seek", -float(seconds) if backwards else float(seconds)
    bare = _SEEK_BARE.match(said)
    if bare and bare.group("digits") and int(bare.group("digits")) < 5:
        bare = None
    if bare and not _SEEK.match(said):
        amount = _amount(bare.group("digits") or bare.group("amount"))
        if amount and not re.fullmatch(r"(?:the|a|it|this|that|one|episode|song)", bare.group("amount") or "x"):
            unit = bare.group("unit") or "seconds"
            seconds = amount * (3600 if unit.startswith("hour") else 60 if unit.startswith("min") else 1)
            backwards = (bare.group("dir") or "").startswith("back") or bare.group("verb") in (
                "rewind", "go back", "back up", "back", "skip back", "jump back")
            return "Seek", -float(seconds) if backwards else float(seconds)
    found = _SEEK.match(said)
    if found:
        amount = _amount(found.group("amount"))
        if amount:
            unit = found.group(3)
            seconds = amount * (3600 if unit.startswith("hour") else 60 if unit.startswith("min") else 1)
            direction = found.group(1) or found.group(4) or ""
            backwards = direction.startswith("back") or said.startswith(
                ("rewind", "go back", "back up", "skip back", "jump back"))
            return "Seek", -float(seconds) if backwards else float(seconds)
    closing = re.match(r"^(?:stop|close|quit|exit|end|turn off)\s+(?:watching\s+)?(.+)$", said)
    if closing and titles:
        name = closing.group(1)
        for title in titles:
            candidate = words(title)
            if candidate and (set(name.split()) <= set(candidate.split())
                              or difflib.SequenceMatcher(None, name, candidate).ratio() >= 0.75):
                return "Stop", 0.0
    return None


# Ways in to playing a title (2026-10-28); systems/media_phrases.clean() has already dropped "can you", "I want
# to", "let's" and the rest. A title still has to match a movie or show here.
_PLAY = re.compile(
    r"^(?:play|watch|put on|throw on|turn on|pull up|bring up|load|load up|queue up|start|start up|restart|open|open up|"
    r"see|show me|continue|resume|keep watching|pick up|go back to|finish|go watch|play me|watch me)\s+(?P<what>.+)$")
_PLAY_TAIL = re.compile(r"\s+(?:on (?:the )?(?:tv|screen|telly)|where (?:i|we) left off|from where (?:i|we) (?:left off|stopped)|"
                        r"where (?:i|we) stopped|for a (?:bit|while)|tonight|for the kids?)$")
_FROM_START = re.compile(r"\s+(?:over(?: from the (?:start|beginning))?|(?:again )?from the (?:start|beginning))$")


def play_request(text: str) -> str | None:
    """What was asked for after "play" / "watch" / "put on" / "I want to watch"...; BMO plays it only if it matches
    a movie or show he has (find), so the broad verbs are safe."""
    from systems.media_phrases import first
    found = first(text, _PLAY.match)
    if not found:
        return None
    what = _PLAY_TAIL.sub("", _FROM_START.sub("", found.group("what")))
    return what or None


_WHAT_ON = re.compile(r"^(?:what(?: is|s) (?:this|playing|on|this playing|on now)|what am i watching|what are we watching|"
                      r"what (?:movie|show|episode|film|cartoon) is (?:this|that|on|playing)|"
                      r"whats this (?:movie|show|episode|film)|what (?:episode|season) (?:is this|am i on|are we on)|"
                      r"which (?:episode|movie|show) is this|whats the name of this (?:movie|show|episode))$")


# What Whisper writes for "pause" and "play" over a movie's sound (live 2026-11-28: "Buzz" for "pause", "Today the
# movie" for "play the movie", both refused). Only while a video is on, and only the two harmless commands.
_SOUNDS_LIKE_PAUSE = {"buzz", "buzzed", "bus", "paws", "pause it", "pose", "pos", "pas", "pass", "purse", "pours",
                      "posse", "pals", "paws it", "pose it", "pass it", "paused", "pauses", "pausing", "bars", "boss"}
_SOUNDS_LIKE_PLAY = {"lay", "clay", "plate", "pray", "blay", "flay", "played", "plays", "plane", "playing", "play it",
                     "lay it", "pray it", "presume", "assume", "resumed", "resumes", "zoom", "today"}
_CONTROL_PHRASES = ("pause", "pause the movie", "pause the show", "play", "play the movie", "play the show",
                    "resume", "resume the movie", "keep going")


def sounds_like_control(text: str) -> str | None:
    """'pause' or 'play' for a short sentence that sounds like one while a video is on, else None."""
    import difflib
    from systems.media_phrases import clean
    said = clean(text)
    if not said or len(said.split()) > 4:
        return None
    if len(set(said.split())) == 1:
        said = said.split()[0]  # "Buzz Buzz": said twice over the movie
    if said in _SOUNDS_LIKE_PAUSE:
        return "pause"
    if said in _SOUNDS_LIKE_PLAY:
        return "play"
    best = max(_CONTROL_PHRASES, key=lambda phrase: difflib.SequenceMatcher(None, said, phrase).ratio())
    if difflib.SequenceMatcher(None, said, best).ratio() >= 0.75:
        return "pause" if best.startswith("pause") else "play"
    return None


_TIME_LEFT = re.compile(r"^(?:how (?:much time|much|long)(?: is| s)? (?:left|remaining)(?: (?:in|on) (?:the |this )?"
                        r"(?:movie|show|episode|film|video))?|how long until (?:the |this |it )?(?:movie|show|episode|film|video|it)?"
                        r" ?(?:is )?(?:over|done|ends?|finishes)|how long (?:is|s) (?:left|it got left)|whens it over|when does it end)$")
_SUBTITLES = re.compile(r"\b(?:subtitles?|subs|closed captions?|captions?)\b")


def time_left_request(text: str) -> bool:
    """'How long is left', 'how much time is left in the movie' while a video plays (2026-12-15: timers took it)."""
    return bool(_TIME_LEFT.match(_plain(text)))


# "How long is this movie?" (hunt 2026-12-22: "I'll answer that once the movie is off", with its length right there).
_LENGTH = re.compile(r"^how long is (?:the|this|that) (?:movie|show|episode|film|video|cartoon)(?: in total| altogether)?$|"
                     r"^how long (?:does|will) (?:it|(?:the|this|that) (?:movie|show|episode|film|video|cartoon)) (?:last|run|go)"
                     r"(?: for)?$|^whats? (?:is )?the (?:length|running time|run time|runtime) of (?:the|this) (?:movie|show|episode|"
                     r"film|video)$")


def length_request(text: str) -> bool:
    return bool(_LENGTH.match(_plain(text)))


# "Where are we in the movie?", "how far in are we?" (hunt 2026-12-22: "I don't have GPS").
# "Were we in the movie" / "where we in the movie" for "where are we in the movie" (made up with a voice and BMO's
# Whisper, 2026-12-22): only asked while one plays.
_WHERE_IN = re.compile(r"^(?:where are we in|were we in|where we in|where am i in|how far (?:are we|am i) (?:in|into)) (?:the |this )?"
                       r"(?:movie|show|episode|film|video|cartoon)$|^how far in (?:are we|am i|is it)$|^how far (?:into|in) "
                       r"(?:the |this )?(?:movie|show|episode|film|video|cartoon) (?:are we|am i)$")


def where_in_request(text: str) -> bool:
    # The words as said: the usual tidying takes "in the movie" off the end ("skip ahead a minute in the song")
    said = " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower().replace("'", "")))
    return bool(_WHERE_IN.match(re.sub(r"^(?:hey )?(?:bmo|bemo|beemo) ", "", said)))


def subtitles_request(text: str) -> bool:
    return bool(_SUBTITLES.search(_plain(text)))


def what_on_request(text: str) -> bool:
    """'what am I watching?' / 'what's playing?' / 'what episode is this?' (2026-11-24 command check)."""
    from systems.media_phrases import first
    return bool(first(text, _WHAT_ON.match))


def from_start(text: str) -> bool:
    """'restart Spirited Away' / 'play Spirited Away from the beginning' / 'start Ponyo over'."""
    from systems.media_phrases import clean
    said = clean(text)
    return bool(re.match(r"^restart\s", said) or
                (_PLAY.match(said) and _FROM_START.search(said)))


# --- Where you stopped ---------------------------------------------------------------------------------

def saved_position(path: Path, folder: Path | None) -> float | None:
    """Seconds into `path` where the player was closed, from mpv's watch-later file (named by the MD5 of the
    path as given to the player); None when it was finished or never stopped part way."""
    if not folder:
        return None
    try:
        text = (Path(folder) / hashlib.md5(str(path).encode()).hexdigest().upper()).read_text()
    except OSError:
        return None
    found = re.search(r"^start=([\d.]+)", text, re.M)
    return float(found.group(1)) if found else None


def keep_only_position(path: Path, folder: Path | None) -> None:
    """A saved place from before 2026-10-28 also held the volume (25 % when stopped right after "Hey BMO"); mpv would
    bring it back, so only the start line stays."""
    if not folder:
        return
    entry = Path(folder) / hashlib.md5(str(path).encode()).hexdigest().upper()
    try:
        lines = entry.read_text().splitlines()
    except OSError:
        return
    kept = [line for line in lines if line.startswith("start=")]
    if kept != lines:
        safe_files.write_text(entry, "".join(line + "\n" for line in kept))


def forget_position(path: Path, folder: Path | None) -> None:
    if folder:
        (Path(folder) / hashlib.md5(str(path).encode()).hexdigest().upper()).unlink(missing_ok=True)


def near_end(position: float, length: float | None) -> bool:
    """Into the credits: the last 3 minutes, or the last 5 % of a long movie."""
    return bool(length) and length - position <= max(180.0, length * 0.05)


def spoken_time(seconds: float) -> str:
    hours, minutes = int(seconds // 3600), int(seconds % 3600 // 60)
    if not hours and not minutes:
        return f"{int(seconds)} seconds"
    parts = ([f"{hours} hour{'s' if hours != 1 else ''}"] if hours else []) + \
        ([f"{minutes} minute{'s' if minutes != 1 else ''}"] if minutes else [])
    return " ".join(parts)


def watch(player: "Player", memory: "LastPlayed", *, every: float = 5.0, sleep=time.sleep, wait_for: float = 60.0,
          stop=lambda: False):
    """While BMO's player is open: note what's on and its length every few seconds (memory.watched). Ends when the
    player closes, if it never showed up within `wait_for` seconds, or when stop() (a newer play took over)."""
    seen, waited, last = False, 0.0, None
    while not stop():
        try:
            now = player.now_playing()
        except Exception:
            noted("media.watch")
            now = None
        if now is None:
            if seen and not player.running():
                return
            if not seen and waited >= wait_for:
                return
        else:
            seen = True
            if now[0] != last or now[2]:
                memory.watched(*now)
                last = now[0]
        sleep(every)
        waited += every


class LastPlayed:
    """~/.bemo/media.json: the last episode watched of each show, and how long each video is (for "near the end")."""
    def __init__(self, path: Path):
        self.path = Path(path)

    def _all(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(self.path)

    def load(self) -> dict:
        return dict(self._all().get("last_played") or {})

    def length(self, path: Path) -> float | None:
        return (self._all().get("lengths") or {}).get(str(path))

    def last(self) -> str | None:
        """The last thing that was on, movie or episode ("continue watching")."""
        return self._all().get("last")

    def remember(self, video: Video) -> None:
        data = self._all()
        data["last"] = str(video.path)
        if video.show:
            data.setdefault("last_played", {})[video.show] = str(video.path)
        self._save(data)

    def watched(self, path: Path, position: float = 0.0, length: float | None = None) -> None:
        data = self._all()
        video = describe(Path(path))
        changed = False
        if video.show and (data.get("last_played") or {}).get(video.show) != str(path):
            data.setdefault("last_played", {})[video.show] = str(path)
            changed = True
        if data.get("last") != str(path):
            data["last"] = str(path)
            changed = True
        if length and (data.get("lengths") or {}).get(str(path)) != round(length, 1):
            data.setdefault("lengths", {})[str(path)] = round(length, 1)
            changed = True
        if changed:
            self._save(data)


class Ducker:
    """Turns the movie down the moment "Hey BMO" is heard (2026-10-20: commands got lost under the movie).

    Movie dialogue is speech too, so ducking on any voice would pump all through the film; this listens for the
    wake phrase itself, on the live audio while BMO captures a phrase, and turns the player to DUCK_TO of its
    volume. restore() puts it back (BMO calls it when he listens again, after his answer).

    The scorer should be the owner's voice check when "learn my voice" was done (2026-10-31: movie dialogue fooled the
    plain detector 4 times in 15 minutes at a score of 1.0, the voice check 0 times, and it still caught 9 of the
    owner's 10 recorded wakes). Without one, a false alarm holds ducking off for a while (hold_off)."""
    DUCK_TO = 0.25
    THRESHOLD = 0.5   # a wrong duck only makes the movie quieter for a moment

    def __init__(self, player, scorer, clock=time.monotonic):
        self.player, self.scorer = player, scorer   # scorer: callable(int16 frame of 1280 samples) -> score
        self.original = None
        self.quiet_until = 0.0
        self._clock = clock
        self._buffer = np.zeros(0, dtype=np.int16) if np is not None else None

    @property
    def ducked(self) -> bool:
        return self.original is not None

    def feed(self, raw: bytes, rate: int, width: int) -> None:
        if self.ducked or width != 2 or self._clock() < self.quiet_until:
            return
        samples = np.frombuffer(raw, dtype="<i2")
        if rate != 16000:
            from scipy.signal import resample_poly
            samples = resample_poly(samples.astype(np.float32), 16000, rate).astype(np.int16)
        self._buffer = np.concatenate([self._buffer, samples])
        while len(self._buffer) >= 1280 and not self.ducked:
            frame, self._buffer = self._buffer[:1280], self._buffer[1280:]
            score = self.scorer(frame)
            if score >= self.THRESHOLD:
                self.duck(score)

    log = staticmethod(lambda *args: None)

    def hold_off(self, seconds: float) -> None:
        """No ducking for a while: the last one was the movie's own sound."""
        self.restore()
        self.quiet_until = self._clock() + float(seconds)

    def duck(self, score: float | None = None) -> None:
        volume = self.player.volume()
        if volume is None:
            self.log("MEDIA duck: the player didn't report its volume")
            return
        self.original = volume
        ok = self.player.set_volume(volume * self.DUCK_TO)
        heard = f" (score {score:.2f})" if score is not None else ""
        self.log(f"MEDIA duck on Hey BMO{heard}: volume {volume:.2f} -> {volume * self.DUCK_TO:.2f} "
                 f"({'ok' if ok else 'refused'})")

    def restore(self) -> None:
        if self.ducked:
            ok = self.player.set_volume(self.original)
            self.log(f"MEDIA volume restored to {self.original:.2f} ({'ok' if ok else 'refused'})")
            self.original = None
