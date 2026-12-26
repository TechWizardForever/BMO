"""Canonical Bemo voice-command catalog.

This module is intentionally dependency-light so the deterministic voice layer,
the permanent Supervisor, tests, and every model profile can all consume the
same command catalog without maintaining separate copies.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

COMMAND_CATALOG_VERSION = "1.16"
CANONICAL_WAKE_PHRASE = "Hey Bemo"
CANONICAL_SLEEP_PHRASE = "go to sleep"


class VoiceSessionGate:
    """Pure wake-prefix gate used by Bemo's deterministic voice layer.

    The microphone/STT layer continues local transcription so the wake trigger
    can be detected. Normal commands begin with a configured wake alias: either
    "Hey Bemo" or Bemo/BMO by itself. A bare wake may authorize exactly one
    immediate unprefixed follow-up; unrelated background speech still never
    reaches the LLM or persistence.
    """

    def __init__(self, *, wake_aliases=("hey bemo",), timeout_seconds=90.0, followup_seconds=12.0):
        self.wake_aliases = tuple(str(x).strip() for x in wake_aliases if str(x).strip())
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.followup_seconds = max(1.0, float(followup_seconds))
        self.awake = False
        self.last_activity_monotonic = 0.0
        self.followup_armed_until = 0.0

    @staticmethod
    def _normalize_spaces(text: str) -> str:
        return re.sub(r"\s+", " ", str(text).strip())

    @staticmethod
    def _phonetic_wake_match(cleaned: str):
        """Match common Whisper spellings of the invented name Bemo.

        The extra fuzzy spellings remain restricted to forms beginning with
        ``Hey``. Bare-name wake support comes only from the explicit alias list
        (Bemo/Beemo/BMO), avoiding broad phrase matching.
        """
        return re.match(
            r"^\s*hey[\s,.:;!\-]+(?:"
            r"bemo|beemo|bmo|"
            r"be{2,}\s*[- ]?\s*mo|"
            r"b\s*[- ]?\s*mo|"
            r"p\s*[- ]?\s*mo|"
            # Whisper's spellings of the owner's "Hey BMO" said straight into a command (bench on the
            # owner's own recordings, 2026-10-19: 8 of 45 phrases lost to these). Only after "Hey".
            r"bima|beema|beemow|bemow|b\s*-?\s*mount|d\s*-?\s*mo|b\.\s*m\.\s*o\.?"
            r")\b[\s,.:;!\-]*",
            cleaned,
            flags=re.IGNORECASE,
        )

    def _strip_wake(self, cleaned: str) -> tuple[bool, str]:
        # First accept the canonical configured forms exactly.
        for phrase in self.wake_aliases:
            match = re.match(
                rf"^\s*{re.escape(phrase)}\b[\s,.:;!?\-]*",
                cleaned,
                flags=re.IGNORECASE,
            )
            if match:
                return True, cleaned[match.end():].strip()

        # Then tolerate the small set of phonetic spellings that Whisper
        # commonly emits for the invented name Bemo.
        match = self._phonetic_wake_match(cleaned)
        if match:
            return True, cleaned[match.end():].strip()
        # Whisper turns a quick "Hey BMO" into "A Bemo" / "Uh, BMO" (live
        # 2026-10-18: "A Bemo close volume control." reached the Main Brain).
        # "He Bemo switched to coding." (live 2026-10-19) kept the name in the command.
        # "Big Bemo Play Jimmy Neutron Season 1 Episode 1" (live 2026-10-22) went to Main, which said "Playing...";
        # "Heed Bemo Play Arietti" (live 2026-10-28) did the same. Any short word starting with h is Whisper's "Hey"
        # (he, hi, hay, hit, heed, head, he'd, hello).
        match = re.match(r"^\s*(?:a|uh|ah|eh|oh|um|okay|ok|big|h[a-z']{0,4})[\s,.]+(?:bemo|beemo|bmo)\b[\s,.:;!\-]*",
                         cleaned, flags=re.IGNORECASE)
        if match:
            return True, cleaned[match.end():].strip()
        # The two run together into one word: "Ybemo, go to sleep." (live 2026-12-14), "Abemo", "Hibemo", "Heybemo".
        # Only the sounds Whisper runs into the name, so a made-up word isn't taken for it.
        match = re.match(r"^\s*(?:y|a|ah|h|hi|hey|he|uh|ay|oy|i|e)(?:bemo|beemo|bmo)\b[\s,.:;!\-]*", cleaned,
                         flags=re.IGNORECASE)
        if match:
            return True, cleaned[match.end():].strip()
        return False, cleaned

    # Words that only ever appear in Bemo's name, its wake phrase, or Whisper's
    # truncated tail of it ("Hey B"). A remainder made solely of these is a wake,
    # never a command. Ordinary words such as "be" or "more" are deliberately
    # absent so "Hey BMO, be more careful" still reaches the model.
    _WAKE_RESIDUE = re.compile(r"^(?:hey|hay|bemo|beemo|bmo|b|mo|bee+mo|be+-?mo)$", re.IGNORECASE)

    @classmethod
    def _is_wake_residue(cls, text: str) -> bool:
        tokens = re.findall(r"[a-z'\-]+", str(text or "").lower())
        if not tokens:   # "Hey BMO?" or "Hey BMO..." went to his brain as the request "?" (the Windows test, 2026-12-25)
            return not re.search(r"[0-9]", str(text or ""))
        return all(cls._WAKE_RESIDUE.match(token) for token in tokens)

    def parse(self, text: str, *, preserve_lines=False) -> tuple[bool, str]:
        """Return (woke, command) without changing session state.

        Every adjacent wake form is consumed, however many Whisper produced.
        A remainder that is only wake-name residue counts as wake-only ('').
        """
        cleaned = str(text) if preserve_lines else self._normalize_spaces(text)
        woke, remainder = self._strip_wake(cleaned)
        if not woke:
            return False, cleaned
        while remainder:
            another, following = self._strip_wake(remainder)
            # Each strip consumes characters, so this always terminates.
            if not another or len(following) >= len(remainder):
                break
            remainder = following
        if self._is_wake_residue(remainder):
            remainder = ""
        return True, remainder

    def weak_wake(self, text: str, weak=("hey people", "he'd be more", "he'd be most", "it'd be most")) -> bool:
        """True when what woke him is only everyday words Whisper sometimes makes of "Hey BMO" ("He'd be most switched to
        Maine", live 2026-10-19), with no real "Hey BMO" after them: room talk starts that way too (hunt 2026-12-16)."""
        cleaned = self._normalize_spaces(text)
        for phrase in weak:
            found = re.match(rf"^\s*{re.escape(phrase)}\b[\s,.:;!\-]*", cleaned, flags=re.IGNORECASE)
            if found:
                return not self.parse(cleaned[found.end():])[0]
        return False

    # Only for answering a question BMO just asked: the start of "Hey BMO" is
    # often clipped when the owner answers right as BMO stops talking (live
    # 2026-10-18: "Yemo Yes", "Nemo Yes"). Never used to wake BMO.
    _CLIPPED_WAKE = re.compile(r"^\s*(?:[a-z]{0,2}[ei]+e*mo|b+e*mo|p+mo|k?bmo|e?mo)\b[\s,.:;!\-]*", re.IGNORECASE)

    def clipped_wake(self, text: str) -> tuple[bool, str]:
        """(True, rest) for a wake whose first sound was cut off; else parse()."""
        woke, remainder = self.parse(text)
        if woke:
            return True, remainder
        match = self._CLIPPED_WAKE.match(self._normalize_spaces(text))
        if match and match.end() < len(self._normalize_spaces(text)):
            return True, self._normalize_spaces(text)[match.end():].strip()
        return False, self._normalize_spaces(text)

    def has_wake_prefix(self, text: str) -> bool:
        cleaned = self._normalize_spaces(text)
        woke, _ = self._strip_wake(cleaned)
        return woke

    def is_active(self, *, now=None) -> bool:
        if not self.awake:
            return False
        now = time.monotonic() if now is None else float(now)
        if now - self.last_activity_monotonic > self.timeout_seconds:
            self.sleep()
            return False
        return True

    def wake(self, *, now=None) -> None:
        self.awake = True
        self.last_activity_monotonic = time.monotonic() if now is None else float(now)

    def sleep(self) -> None:
        self.awake = False
        self.last_activity_monotonic = 0.0
        self.followup_armed_until = 0.0

    def apply(self, text: str, *, now=None, started_at=None) -> str | None:
        """Return an accepted command, '' for wake-only, or None otherwise.

        A normal command needs an explicit wake alias such as "Hey Bemo" or
        "Bemo"/"BMO". A wake with no remainder arms exactly one immediate
        unprefixed follow-up, which helps when Whisper hears the name separately
        from the rest of a long sentence.
        """
        cleaned = self._normalize_spaces(text)
        if not cleaned:
            return None
        now = time.monotonic() if now is None else float(now)
        # A prolonged capture can contain many calls of BMO's name. Treat ALL
        # adjacent recognized wake forms as one wake, never as words for the
        # Main Brain to argue about or learn from. (v1.28.7 stopped after 32
        # and passed the rest of a hallucinated loop to Coding.)
        woke, remainder = self.parse(cleaned)
        if woke:
            self.wake(now=now)
            if remainder:
                self.followup_armed_until = 0.0
                return remainder
            self.followup_armed_until = now + self.followup_seconds
            return ""

        # Only a preceding *bare* wake can authorize an unprefixed follow-up,
        # and only once within a short deterministic window. The window is
        # judged by when the user STARTED speaking: a 15 s follow-up that began
        # in time used to expire before Whisper finished (v1.28.8 live test).
        started = now if started_at is None else float(started_at)
        if self.is_active(now=now) and self.followup_armed_until >= started:
            self.followup_armed_until = 0.0
            self.last_activity_monotonic = now
            return cleaned
        return None


@dataclass(frozen=True)
class VoiceCommand:
    category: str
    syntax: str
    description: str


# The set phrases BMO always handles himself, before any brain sees them. VOICE_COMMANDS.md is made from this list
# (markdown_catalog) and is the printable command list on GitHub (2026-10-28: plain words, one line each,
# grouped by what they're for). Placeholders are <like this>; "a|b" and "a / b" mean either one.
VOICE_COMMANDS: tuple[VoiceCommand, ...] = (
    VoiceCommand("Talking to BMO", "Hey Bemo / Bemo / BMO", "Wakes BMO. You can say just his name, wait for him, and then say the command."),
    VoiceCommand("Talking to BMO", "Hey Bemo, yes / no", "Answers BMO when he asks before doing something. No works on its own; yes needs Hey BMO."),
    VoiceCommand("Talking to BMO", "Hey Bemo, go to sleep / shutdown yourself", "His eyes close, Zzz's float up, and he goes to standby. He still hears Hey BMO, which starts him again. \"Go to bed\", \"time for bed\", \"nap time\", \"go to sleep for now\", \"it's bedtime\", \"go into sleep mode\", \"go on standby\", \"good night, BMO\" and \"Hey BMO, good night\" work too, and a plain \"shut down\" or \"turn off BMO\" is shutdown yourself."),
    VoiceCommand("Talking to BMO", "Hey Bemo, repeat what you just said", "He says his last answer again, word for word. \"Say that again\", \"repeat that\", \"what did you say?\", \"I didn't catch that\" and \"sorry, what?\" work too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, repeat after me <words>", "He says exactly those words, nothing added. \"Repeat exactly what I say\" works too; say \"repeat after me\" on its own and he says \"Go ahead\" and waits for the words."),
    VoiceCommand("Talking to BMO", "Hey Bemo, help / what can you do? / list commands", "The help center on BMO's screen: every subject, numbered. Say a subject or a number to see its commands and what each does, then scroll down, back (or \"home\"), or close. These work without Hey BMO while it's up. \"What can I say?\", \"what else can you do?\", \"show me the commands\" and \"help center\" work too. Right after he's answered you, \"what can you do?\" without Hey BMO is just part of the conversation. If a movie or game has the screen, he says a summary instead."),
    VoiceCommand("Talking to BMO", "Hey Bemo, weather commands / help with the weather", "Goes straight to one subject's commands. Any subject works: \"movie commands\", \"timer commands\", \"commands for the sky\", \"what can I say about my projects?\""),
    VoiceCommand("Talking to BMO", "Hey Bemo, what time is it? / what's the date?", "From this computer's clock. \"Tell me the time\", \"do you know what time it is?\", \"how late is it?\", \"what day of the week is it?\" and \"what year is it?\" work too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, what hardware am I on?", "What this computer has: processor, memory, graphics, free disk space, sound and screen. \"What computer are you running on?\" and \"what processor do you have?\" work too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, what version are you?", "Says which version of BMO this is."),
    VoiceCommand("Talking to BMO", "Hey Bemo, what's the date tomorrow?", "Tomorrow's day and date. \"What day is it tomorrow?\" works too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, what time is it in <town>?", "The time there now, and the day when it's a different one."),
    VoiceCommand("Talking to BMO", "Hey Bemo, how hot is the CPU?", "The processor's temperature. \"Are you overheating?\" and \"how hot are you?\" work too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, how much disk space is left?", "Free space on the main drive. \"How much storage do I have?\" works too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, who made you?", "Tech Wizard made him, and every brain knows it. \"Who created you?\" and \"who's your creator?\" work too."),
    VoiceCommand("Talking to BMO", "Hey Bemo, what can you do on this computer?", "What works on this computer, what doesn't, and why."),

    VoiceCommand("Movies and shows", "Hey Bemo, what am I watching?", "The movie or episode that's on. \"What's playing?\" and \"what episode is this?\" work too."),
    VoiceCommand("Movies and shows", "Hey Bemo, show my movies", "Your movies and shows on BMO's screen, each with a picture and its name. A show has one tile. \"Let's watch a movie\", \"I want to watch something\" and \"it's movie night\" show them too."),
    VoiceCommand("Movies and shows", "Hey Bemo, scroll down / scroll up", "Next or previous page of the movies or games on the screen; \"next\", \"more\" and \"back\" work too. No need for Hey BMO while they're showing."),
    VoiceCommand("Movies and shows", "Hey Bemo, play number <n>", "Plays that number from the movies or games on the screen; \"the third one\" or just \"three\" works too, and \"pick one for me\", \"play a random one\" or \"surprise me\" picks one at random (with the music up, they shuffle it, and \"play all\" plays the songs in order). No need for Hey BMO while they're showing."),
    VoiceCommand("Movies and shows", "Hey Bemo, close the library", "Puts BMO's face back. Plain \"close\" works too, and it closes by itself after 3 minutes."),
    VoiceCommand("Movies and shows", "Hey Bemo, play <movie or show>", "Plays it full screen, in English when there's a choice. A movie picks up where you stopped it; a show carries on from the last episode you watched. \"Watch\", \"put on\" and \"I want to watch\" work too."),
    VoiceCommand("Movies and shows", "Hey Bemo, how many episodes are in <show>?", "Counted from your own files, season by season. \"How many seasons does <show> have?\" and \"how many episodes in season 2 of <show>?\" work too."),
    VoiceCommand("Movies and shows", "Hey Bemo, continue watching", "The last thing you were watching, from where you stopped. \"Pick up where I left off\" and, with nothing on, \"play the next episode\" work too, and \"what was I watching?\" says what it was."),
    VoiceCommand("Movies and shows", "Hey Bemo, play <show> season <n> episode <n>", "That episode, then the rest of the season. \"The first episode of <show>\" and \"season 2 of <show>\" work too."),
    VoiceCommand("Movies and shows", "Hey Bemo, restart / play <movie> from the beginning", "Starts over. Say restart while it's playing, or ask for it from the beginning to start fresh."),
    VoiceCommand("Movies and shows", "Hey Bemo, pause / resume", "While something is playing; \"hold on\" or \"wait a second\" pauses too, and \"keep going\" carries on. Movie and game commands always need Hey BMO, so the movie's own voices can't give them."),
    VoiceCommand("Movies and shows", "Hey Bemo, next episode / previous episode", "While a show is playing."),
    VoiceCommand("Movies and shows", "Hey Bemo, skip / rewind / skip ahead 30 seconds / go back 2 minutes", "Skip goes 30 seconds ahead and rewind 10 seconds back, or say how far. \"What did he say?\" goes back 10 seconds."),
    VoiceCommand("Movies and shows", "Hey Bemo, stop / stop the show / close <title> / turn it off", "Closes the player and brings BMO's face back; \"that's enough\" and \"I'm done watching\" work too. He remembers where you stopped."),
    VoiceCommand("Movies and shows", "Hey Bemo, go to <time>", "Goes to that point in what's playing, like \"go to 10 minutes\" or \"skip to the 30 minute mark\". \"Go to 1:30\", \"go to an hour and a half\" and \"go to the end\" work too. \"Jump ahead 10\" and \"back 15 seconds\" move from where it is."),
    VoiceCommand("Movies and shows", "Hey Bemo, how long is left?", "Time left in what's playing. \"How much time is left in the movie?\" and \"how much is left?\" work too; \"how long is this movie?\" says its whole length."),
    VoiceCommand("Movies and shows", "Hey Bemo, how many movies do I have?", "Counted from your files. \"How many shows do I have?\" and \"how many songs do I have?\" work too."),
    VoiceCommand("Movies and shows", "Hey Bemo, play the last episode of <show>", "The newest episode you have of that show."),

    VoiceCommand("Games", "Hey Bemo, show my games", "Opens the game library (ES-DE), a full-screen menu you pick a game from with a controller; \"close games\" closes it. \"My games\", \"game library\" and \"let's play a game\" open it too. Without ES-DE, a carousel on his face."),
    VoiceCommand("Games", "Hey Bemo, play <game>", "Starts the game; \"let's play\", \"fire up\" and \"start\" work too. Controllers that are plugged in are players 1 to 4; with none, the keyboard is player 1."),
    VoiceCommand("Games", "Hey Bemo, close the game", "Closes the game. While a game is on, a plain \"close\" or \"quit\" does too, and \"what game is this?\" says which one is on."),
    VoiceCommand("Games", "Hey Bemo, boot games", "Opens the full game menu (ES-DE), which works with a controller."),
    VoiceCommand("Games", "Hey Bemo, list games", "How many games BMO has. \"How many games do I have?\" works too."),
    VoiceCommand("Games", "Hey Bemo, import games from USB", "Copies the GameCube games from a USB stick into BMO's games. The stick stays as it was."),
    VoiceCommand("Games", "Hey Bemo, rescan games", "Looks for new games in BMO's games folder."),

    VoiceCommand("Music", "Hey Bemo, show my music", "A carousel of your songs, A to Z by artist (or by the song's name when it has none), with the album cover when there is one. \"Next\" or \"back\" moves, \"play this one\" plays it and the songs after it, and \"shuffle\" plays them all mixed up, without Hey BMO. A controller works too: A plays, Y shuffles, B closes. \"My music\", \"my songs\" and \"what can I listen to?\" work too."),
    VoiceCommand("Music", "Hey Bemo, play music / shuffle my music", "All your songs, A to Z or shuffled. \"Mix it up\", \"put it on shuffle\", \"play something random\", \"play something\", \"play me a song\" and \"surprise me\" shuffle too; \"play me some music\", \"turn the music on\" and \"I want to listen to music\" play it. Music notes bounce on the screen while it plays. It goes quiet while you talk to him, and stops when he goes to sleep."),
    VoiceCommand("Music", "Hey Bemo, play <song or artist>", "A song or an artist from your music by its name, like \"play Bohemian Rhapsody\", \"play songs by Queen\", \"play something by Queen\", \"play Queen songs\" or \"play the Beatles\". \"Play it again\" starts the song that's on over; \"play a movie\" shows your movies."),
    VoiceCommand("Music", "Hey Bemo, next song / previous song", "Skips forward or back one song. \"Skip this song\", \"play a different song\", \"I don't like this song\", \"go back one song\" and \"the song before\" work too."),
    VoiceCommand("Music", "Hey Bemo, rewind / fast forward", "Moves within the song that's on: back 10 seconds or ahead 30, or say how far, like \"skip ahead a minute\" or \"go back 20 seconds\". \"Go to 2 minutes\" goes to that point, and \"start over\" or \"restart the song\" goes back to its start."),
    VoiceCommand("Music", "Hey Bemo, pause the music / resume the music / stop the music", "\"Turn the music off\", \"music off\", \"close the music\" and \"that's enough music\" stop it too. With music on and no video, a plain \"pause\", \"stop\", \"turn it off\" or \"next\" works too."),
    VoiceCommand("Music", "Hey Bemo, what song is this?", "The name of the song that's playing. \"Who's singing?\", \"who's this by?\", \"what's this song called?\" and \"what are we listening to?\" work too."),
    VoiceCommand("Music", "Hey Bemo, turn the music up / down", "The computer's volume, as for a movie. \"Louder\", \"crank it up\", \"the music's too loud\" and \"turn it down a notch\" work too. While a song plays, say Hey BMO first every time, so the song's own words can't set anything off."),
    VoiceCommand("Radio", "Hey Bemo, play <style> radio", "The best-liked stations of that style, like jazz, 80s, classic rock, news or country. \"Play some jazz\", \"put on jazz music\" and \"play the news\" work too. Needs the internet."),
    VoiceCommand("Radio", "Hey Bemo, put on NPR / play <station> radio", "A station by its name, like NPR, KEXP or BBC Radio 1."),
    VoiceCommand("Radio", "Hey Bemo, play the radio", "The last station you listened to, or the most popular ones if you haven't played one yet. \"Turn the radio on\", \"put the radio on\" and \"radio on\" work too."),
    VoiceCommand("Radio", "Hey Bemo, next station", "Another station of the same kind. \"Change the station\", \"different station\", \"skip this station\" and \"I don't like this station\" work too; while the radio plays, a plain \"next\", \"something else\" or \"try another one\" does it."),
    VoiceCommand("Radio", "Hey Bemo, previous station", "Back to the station before. \"Last station\" and \"go back a station\" work too; while the radio plays, a plain \"previous\" does it."),
    VoiceCommand("Radio", "Hey Bemo, what station is this?", "The station's name and what it plays. While it plays, \"what is this?\" does too, and \"turn the radio up\" or down changes the volume."),
    VoiceCommand("Radio", "Hey Bemo, save this station / play my stations", "Keeps the station that's playing, and plays your saved ones. \"What stations do I have?\" names them."),
    VoiceCommand("Radio", "Hey Bemo, pause the radio / radio off", "Pauses it, or turns it off. Going to sleep turns it off too."),
    VoiceCommand("Downloads and USB sticks", "Hey Bemo, sort my downloads", "Finds the games, movies, shows and music in your Downloads folder and says what he found. Say Hey BMO, yes, and he moves them where they go: songs to your Music folder, in their album folders. Anything still downloading is left alone."),
    VoiceCommand("Downloads and USB sticks", "Hey Bemo, eject the USB", "Makes the USB stick safe to pull out. He only says so once it really has let go. \"Is it safe to remove the USB?\" and \"can I take out the USB?\" do it too."),
    VoiceCommand("Downloads and USB sticks", "Hey Bemo, sort my USB", "The same for a USB stick: games, movies, shows and music on it are copied where they go after you say yes. The stick stays as it is. \"Import the movies from the USB\", \"import my music from the USB\" and \"what's on the USB?\" work too."),

    VoiceCommand("Timers and reminders", "Hey Bemo, set a timer for <time>", "Like \"set a pasta timer for 8 minutes\". \"Set the timer for 5 minutes\", \"start a 3 minute timer\", \"an hour thirty\", \"half a minute\" and \"a quarter of an hour\" work too. It rings with a chime and BMO's voice, even while he's asleep."),
    VoiceCommand("Timers and reminders", "Hey Bemo, remind me <when> to <something>", "Like \"remind me in 20 minutes to check the oven\", \"remind me on Friday at 3 to order filament\" or \"remind me tomorrow morning to call Sam\". Dates and \"a week from Friday\" work too, and so do \"in 20 minutes remind me to...\", \"remember to...\", \"don't forget to...\" and \"set a reminder\". Without a time or a what, he asks for it; \"never mind\" lets it go. One time only: he can't repeat them yet. He says it back so you know he got it."),
    VoiceCommand("Timers and reminders", "Hey Bemo, how much time is left?", "Time left on each timer. \"When does my timer go off?\", \"how much time on the pizza timer?\", \"is there a timer running?\" and \"how many timers do I have?\" work too, and \"cancel my timers\" cancels them all. \"What reminders do I have?\", \"what are my reminders?\", \"when is my next reminder?\" and \"what's on my schedule?\" list your reminders."),
    VoiceCommand("Timers and reminders", "Hey Bemo, set an alarm for <time>", "Rings at that time with a chime and BMO's voice, once a minute for five minutes, even while he's asleep. In the morning unless you say otherwise. \"Wake me up at 7\" works too; without a time he asks for it."),
    VoiceCommand("Timers and reminders", "Hey Bemo, stop the alarm / snooze", "While it rings, a plain \"stop\", \"I'm up\", \"turn it off\", \"stop ringing\" or \"be quiet\" stops it, and \"snooze\" gives 9 more minutes (or say how many, like \"give me five more minutes\"). \"Cancel the alarm\", \"turn the alarm off\", \"what alarms do I have?\", \"what are my alarms?\" and \"how long until my alarm?\" work any time."),
    VoiceCommand("Timers and reminders", "Hey Bemo, cancel the timer", "Or \"cancel the pasta timer\", \"cancel all timers\", \"cancel the reminder to water the basil\"."),

    VoiceCommand("Remembering things", "Hey Bemo, remember that <something>", "Saved word for word, like \"remember that my sister's birthday is May 3rd\". Every brain knows it from then on."),
    VoiceCommand("Remembering things", "Hey Bemo, my name is <name>", "He remembers your name and uses it now and then. \"Call me\", \"you can call me\" and \"I go by\" work too. \"What's my name?\" checks it, and \"forget my name\" removes it."),
    VoiceCommand("Remembering things", "Hey Bemo, what do you remember about me?", "BMO reads back what you asked him to remember."),
    VoiceCommand("Remembering things", "Hey Bemo, forget that <something>", "Removes that note. \"Forget everything about me\" asks first."),

    VoiceCommand("Weather", "Hey Bemo, set my weather location to <town>", "Turns the weather on for your town. He checks the town with you before saving it. \"Set my location to <town>\" and \"my city is <town>\" work too."),
    VoiceCommand("Weather", "Hey Bemo, what's the weather?", "The weather now, said out loud and on BMO's screen as a little weather station: temperature, feels like, wind, gusts, humidity, pressure, UV, sunrise and sunset, and the next 12 hours. \"Weather\", \"the forecast\", \"current conditions\", \"what's the temperature?\", \"weather station\" and \"do I need an umbrella?\" work too."),
    VoiceCommand("Weather", "Hey Bemo, what's the weather tomorrow / on Friday / Friday and Saturday / this weekend?", "Those days, with a window for each."),
    VoiceCommand("Weather", "Hey Bemo, what's the weather on November 8th?", "That date, said out loud and on the screen. \"The forecast for the 8th\", \"the 8th of November\", \"11/8\", \"November 8th through the 10th\", \"in five days\", \"a week from Friday\" and \"will it rain on November 8th?\" work too, and you can add a town: \"November 8th in Salem, Oregon\". The forecast reaches about two weeks. Past that he says when to ask again."),
    VoiceCommand("Weather", "Hey Bemo, seven day forecast / this week's forecast / next week's forecast / forecast for the next three days", "A box for each day, with a moving picture of its sky, high and low, chance of rain and wind. \"How's the week looking?\" and \"how's the weekend looking?\" work too."),
    VoiceCommand("Weather", "Hey Bemo, long term forecast", "All the days he can get, up to 16. Past about a week, treat it as a rough guide. \"Extended forecast\", \"two week forecast\", \"long range forecast\" and \"weather outlook\" work too."),
    VoiceCommand("Weather", "Hey Bemo, show me the radar", "The rain radar for your area, playing the last hour so you can see what's moving in. Lower 48 states only. \"The radar\", \"doppler\", \"weather map\", \"rain map\", \"where's the rain?\" and \"what's moving in?\" work too."),
    VoiceCommand("Weather", "scroll down / scroll up / close", "While a weather window is up, without Hey BMO. \"Close the radar\", \"close the forecast\", \"turn it off\" and \"that's enough\" work too, and \"what about tomorrow?\" or a day's name gives that day's weather. A short forecast goes back to his face by itself after a minute, a longer one or the radar after three."),
    VoiceCommand("Weather", "Hey Bemo, any weather alerts?", "Alerts from the National Weather Service for your town, United States only, said out loud and on the screen. \"Any severe weather?\", \"is there a tornado warning?\" and \"any flood watches?\" work too, and you can add a town: \"any weather alerts in Salem, Oregon?\""),
    VoiceCommand("Weather", "Hey Bemo, turn on weather alerts", "BMO warns you out loud, even while he sleeps. A warning that needs action now, like a tornado warning, comes right away, day or night, even over a movie. Watches and slower warnings wait for 8 AM to 11 PM and no movie or game. He says each once, and again only if it gets more dangerous. It isn't a replacement for a weather radio. \"Turn weather alerts on\" and \"warn me if there's severe weather\" work too."),
    VoiceCommand("Weather", "Hey Bemo, turn off weather alerts", "No more of those. \"Cancel weather alerts\" and \"stop telling me about the weather\" work too."),
    VoiceCommand("Weather", "Hey Bemo, do you remember the weather earlier?", "The last weather report he gave you, and when."),
    VoiceCommand("Weather", "Hey Bemo, forget my weather location", "Removes your town. \"Forget my location\" works too."),
    VoiceCommand("Weather", "Hey Bemo, when is sunset?", "Sunset or sunrise, today's or the next one. Add a day or a town: \"when is sunrise tomorrow\", \"when is sunset in Paris\"."),
    VoiceCommand("Weather", "Hey Bemo, is it raining?", "One question, one answer: \"what's the humidity?\", \"what's the UV index?\", \"how windy is it?\", \"how much rain will we get?\", \"will it freeze tonight?\"."),
    VoiceCommand("Weather", "Hey Bemo, what's the weather on Christmas?", "Holidays work as dates: Christmas Eve, New Year's Eve and Day, Thanksgiving, Halloween, Valentine's Day and the Fourth of July."),
    VoiceCommand("The sky", "Hey Bemo, what's in the sky tonight?", "The moon, the planets you can see and where to look, the space station if it passes, the clouds, and the next big event. \"What planets can I see?\", \"the night sky\", \"what's overhead?\", \"stargazing\" and \"where's Mars?\" work too."),
    VoiceCommand("The sky", "Hey Bemo, what phase is the moon?", "The moon on BMO's screen, with how much is lit, when it rises and sets, and the next full and new moon. \"The moon\", \"moon phase\", \"is the moon full?\" and \"next full moon\" work too."),
    VoiceCommand("The sky", "Hey Bemo, when does the space station pass over?", "The passes you can see in the next five days, and a little space station on the screen. \"Where is the ISS?\", \"the space station\", \"next ISS pass\" and \"can I see the space station?\" work too."),
    VoiceCommand("The sky", "Hey Bemo, any space events coming up?", "Eclipses you can see from here, meteor showers and planets close together, with a little animation for each. Scroll up and down, or close. \"What's happening in space?\" and \"anything happening in the sky?\" work too. \"Show me space news\" and \"did I miss the Geminids?\" work too."),
    VoiceCommand("The sky", "Hey Bemo, when's the next eclipse / next meteor shower?", "Just those. \"Eclipse\", \"meteor shower\" and \"any shooting stars?\" work too. \"Any chance of northern lights?\" or \"the aurora\" checks for a solar storm strong enough to reach you."),
    VoiceCommand("The sky", "Hey Bemo, what about the Leonids?", "When that meteor shower peaks, and how many to expect. Any shower on his list works: Quadrantids, Lyrids, Eta and Delta Aquariids, Perseids, Orionids, Leonids, Geminids and Ursids."),
    VoiceCommand("The sky", "Hey Bemo, what's the weather for the meteor shower?", "The forecast for the night it peaks, with how cloudy it looks. If it's too far out, he says when to ask again. \"Will it be clear for the Leonids?\", \"is it going to be cloudy for the eclipse?\" and \"the weather for the Geminids in Salem\" work too."),
    VoiceCommand("The sky", "Hey Bemo, turn on space alerts", "BMO says out loud when the space station is about to pass over and when something big is on in the sky, even while he sleeps, between 8 AM and 11 PM. No alert if it's overcast or a movie or game is on. \"Turn space alerts on\" works too. \"Tell me when the space station passes\" could mean either, so he asks: alerts, or just the next pass? Say \"turn them on\" or \"just the next pass\"."),
    VoiceCommand("The sky", "Hey Bemo, turn off space alerts", "No more of those. \"Cancel space alerts\" and \"stop telling me about the space station\" work too."),

    VoiceCommand("Sound", "Hey Bemo, volume up|down / louder / quieter", "Changes the volume by 10. Add \"a little\" for 5 or \"a lot\" for 20. \"I can barely hear you\", \"speak louder\", \"talk quieter\" and \"lower your voice\" work too."),
    VoiceCommand("Sound", "Hey Bemo, set the volume to <percent>", "An exact level. A big jump, or going over 85, asks first."),
    VoiceCommand("Sound", "Hey Bemo, mute / unmute", "All of the computer's sound off or back on, BMO's voice too. \"Mute the TV\", \"mute the music\", \"turn the sound back on\" and \"is it muted?\" work too."),
    VoiceCommand("Sound", "Hey Bemo, what's the volume?", "The level, and where the sound is going."),
    VoiceCommand("Sound", "Hey Bemo, switch sound to <output>", "Sound through the TV, the speakers, or another device by its name."),

    VoiceCommand("Screen and text", "Hey Bemo, turn down the screen brightness", "Dims the picture 20% at a time, never below 30%; \"turn up the brightness\", \"dim the screen\", \"the screen is too bright\", \"it's too bright\", \"brightness 70 percent\" and \"turn the brightness all the way down\" work too. It stays that way after a restart."),
    VoiceCommand("Screen and text", "Hey Bemo, make the text bigger|smaller", "Text size one step at a time. Then say keep it, bigger, smaller or cancel; if you say nothing it goes back after 30 seconds. \"I can't read the text\" and \"the words are too small\" make it bigger too."),
    VoiceCommand("Screen and text", "Hey Bemo, make the mouse pointer bigger|smaller", "The same, for the mouse pointer. \"Make the mouse bigger\" and \"bigger cursor\" work too."),
    VoiceCommand("Screen and text", "Hey Bemo, hide|show the panel", "Hides the taskbar until the mouse goes there, or shows it again."),
    VoiceCommand("Screen and text", "Hey Bemo, normal text size / normal pointer size", "Back to the usual size."),
    VoiceCommand("Screen and text", "Hey Bemo, calibrate the screen", "Fits the desktop on an old TV or monitor. Say smaller, bigger, move left, the left side is cut off, keep it or cancel; no Hey BMO needed until it's done. \"Make the picture bigger\" and \"the picture is too big\" start it too."),
    VoiceCommand("Screen and text", "Hey Bemo, display status", "The screen's resolution and how much is trimmed off each edge."),
    VoiceCommand("Screen and text", "Hey Bemo, list screen resolutions", "The resolutions this screen can do."),
    VoiceCommand("Screen and text", "Hey Bemo, test screen resolution <width> by <height>", "Tries a resolution. It goes back by itself unless you approve it."),
    VoiceCommand("Screen and text", "Hey Bemo, test screen crop <pixels> pixels", "Trims every edge, for a TV that cuts off the picture."),
    VoiceCommand("Screen and text", "Hey Bemo, test <edge> crop <pixels> pixels", "Trims one edge: left, right, top or bottom."),
    VoiceCommand("Screen and text", "Hey Bemo, reset screen crop", "Tries the screen with nothing trimmed."),
    VoiceCommand("Screen and text", "Hey Bemo, approve display changes", "Keeps the resolution or trim you're trying."),
    VoiceCommand("Screen and text", "Hey Bemo, reject display changes", "Goes back to how it was."),

    VoiceCommand("Apps", "Hey Bemo, open <app>", "Opens an app by its name, like Calculator or Firefox. If he isn't sure which one you mean, he asks. \"Open downloads\", \"open documents\", \"open my pictures folder\" and \"what's in my downloads?\" open that folder."),
    VoiceCommand("Apps", "Hey Bemo, switch to <app>", "Brings that app to the front."),
    VoiceCommand("Apps", "Hey Bemo, close <app>", "Closes the app. If it has unsaved work, he tells you instead."),
    VoiceCommand("Apps", "Hey Bemo, press <button> in <app>", "Presses a button by its name; \"press 6, then equals\" does more than one. He asks once before changing anything in an app."),
    VoiceCommand("Apps", "Hey Bemo, switch to the <name> tab in <app>", "Opens that tab."),
    VoiceCommand("Apps", "Hey Bemo, turn <setting> on|off in <app>", "Flips a switch or tick box."),
    VoiceCommand("Apps", "Hey Bemo, what can I press in <app>?", "The buttons and settings he can see in it."),
    VoiceCommand("Apps", "Hey Bemo, <task> in <app>", "A job with several steps, like \"show hidden files in Thunar\". He tells you the plan first, and always asks before deleting or closing without saving."),
    VoiceCommand("Apps", "Hey Bemo, list apps", "The apps BMO runs himself: the games and the movie player."),
    VoiceCommand("Apps", "Hey Bemo, open the frame editor", "His pixel-art editor: draw his face and his desktop pet, or your own characters. \"Open the face editor\", \"open the pixel editor\", \"edit your face\" and \"make a new character\" work too, and it's in your desktop's app menu as BMO Frame Editor. Close it from its own window, which asks first if a drawing isn't saved."),
    VoiceCommand("Apps", "Hey Bemo, show the desktop pet", "A little BMO who stays on top of your desktop. He also comes out by himself while BMO's face is minimized or behind another app, and goes away when it's back or when BMO goes to sleep. \"Open the desktop pet\", \"bring out the pet\" and \"pet mode\" work too, and it's in your desktop's app menu as BMO Desktop Pet."),
    VoiceCommand("Apps", "Hey Bemo, hide the desktop pet", "Puts the desktop pet away. \"Put the pet away\", \"close the desktop pet\" and \"pet mode off\" work too."),

    VoiceCommand("Computer control", "Hey Bemo, disable computer control / enable computer control", "Stops, or lets again, BMO's brains using the computer on their own."),
    VoiceCommand("Computer control", "Hey Bemo, computer control status", "Whether it's on, and if anything is waiting for your OK."),
    VoiceCommand("Computer control", "Hey Bemo, confirm computer action", "Lets BMO go ahead with what he asked to do."),
    VoiceCommand("Computer control", "Hey Bemo, confirm critical computer action", "The same, for something that can't be undone."),
    VoiceCommand("Computer control", "Hey Bemo, cancel computer action", "Stops what he asked to do."),

    VoiceCommand("Brains", "Hey Bemo, current model", "Which brain BMO is using."),
    VoiceCommand("Brains", "Hey Bemo, list models", "All of BMO's brains."),
    VoiceCommand("Brains", "Hey Bemo, switch to <profile> model", "Changes brain, like \"switch to coding model\". It takes about 15 seconds, with a game to play while you wait."),
    VoiceCommand("Brains", "Hey Bemo, ask <specialist> to <task>", "Gives one job to another brain, then comes back."),

    VoiceCommand("3D parts", "Hey Bemo, show me the shapes", "The six basic shapes BMO builds parts from, turning on his screen for a minute."),
    VoiceCommand("3D parts", "Hey Bemo, make a <part>", "A simple part to 3D print, like \"make a 20 millimeter cube with an 8 millimeter hole through the middle\". Saved in the BMO-3D folder; docs/3D_PARTS.md has more."),
    VoiceCommand("3D parts", "Hey Bemo, make it <number> millimeters tall", "Changes one size of the last part: tall, wide, deep, thick, across, the hole or the walls. The earlier one is kept."),

    VoiceCommand("Projects", "Hey Bemo, list projects", "Your projects."),
    VoiceCommand("Projects", "Hey Bemo, project mode", "Your projects in a sidebar, and the open one's own chat beside it: everything you say or type there goes in it, and he gets its last few messages back. Click a project, or say switch to and its name or number. Said, it always starts with Hey BMO; typed, it never needs it. Esc or \"chat mode\" goes back to his face. Typing, Tab takes the grey suggestion. The list's arrow folds it away for more room, and a long list scrolls. \"Open workbench\", \"project area\" and \"show my projects\" work too."),
    VoiceCommand("Projects", "bring in [file] from downloads", "Copies it into the open project, and it goes with your next message, typed or said; pictures go to the Vision brain. \"The newest download\", \"everything from my desktop\" and any folder by name work too, and so does dropping a file on his screen in project mode. Always a copy: the original stays. Click its x above the typing box to leave it off the message."),
    VoiceCommand("Projects", "compact the chat", "In project mode: folds the older chat into the project's running notes, keeping the newest messages. BMO warns at 70% full, and at 80% (answers a third slower) does it himself; typing, brain switching and talking wait until he's done. Closing a big project tidies it up first, so it opens quickly next time. In chat mode it's compacted in memory only, and not kept after he sleeps. \"Tidy up the chat\" and typing /compact work too."),
    VoiceCommand("Projects", "move this chat into a project", "In chat mode (the face): makes a new project with this conversation and opens it in project mode, where everything is kept. \"Save this chat as a project called Bird House\" and \"make this a project\" work too. Chat mode keeps nothing after BMO sleeps; when a chat gets long he offers this, or to compact it."),
    VoiceCommand("Projects", "show the notes", "In project mode: the running notes auto-compact keeps of the older chat, in place of the chat; \"go back\" or Esc for the chat. The chat scrolls back with the mouse wheel, Page Up or the bar at its right, as far as the last compact wall, which has a short summary; click it for the notes too."),
    VoiceCommand("Projects", "voice off / voice on", "In project mode: answers only as text in the chat, or said out loud too. Click Voice on / Voice off at the top right too. \"Text only\", \"turn your voice off\" and \"speak out loud\" work too. The face always talks."),
    VoiceCommand("Projects", "auto brains / manual brains", "In project mode. On Auto, BMO switches to the brain the work needs without asking, says so, and keeps it loaded for your next message. On Manual only you change it: click the brain menu at the top right, or say \"use the coding brain\", and if another brain would do better he says which. Click Auto or Manual at the top right too. \"Brains on auto\", \"let me pick the brains\" and \"pick the brains for me\" work too."),
    VoiceCommand("Projects", "delete number 2 / delete project <name>", "With your project list up. He says its name and how many files it has, and it takes \"Hey BMO, yes\". \"No\", or saying nothing, keeps it. It goes to the Trash, so you can get it back from there. \"Remove\", \"trash\" and \"get rid of\" work too. Said with the list closed, he puts it up, asks about that one straight away, and goes back to his face after."),
    VoiceCommand("Projects", "Hey Bemo, current project", "The project that's open. \"What am I working on?\" works too."),
    VoiceCommand("Projects", "Hey Bemo, create project <name>", "Makes a new project and opens it. \"New project called Bird House\" and \"start a project called Bird House\" work too; \"new firmware project called Kiln Timer\" (or 3D print, electronics, or your own in .bemo/templates) starts with files."),
    VoiceCommand("Projects", "Hey Bemo, install the coding tools", "Adds the languages and packages coding jobs use (JavaScript, Go, Rust, Java, Qt and more) if any are missing, after the administrator prompt. Updates add them by themselves; this is for when that prompt was missed. \"Add the coding tools\" works too."),
    VoiceCommand("Projects", "Hey Bemo, open project <name>", "Opens a project. It stays open until you close it or he sleeps or restarts."),
    VoiceCommand("Projects", "Hey Bemo, close project", "Closes the project."),
    VoiceCommand("Projects", "Hey Bemo, import project from USB", "Copies a project from a USB stick, checks it, and opens it."),
    VoiceCommand("Projects", "Hey Bemo, import files into current project", "Copies files from a USB stick into the open project. Nothing already there is replaced."),
    VoiceCommand("Projects", "Hey Bemo, export <file-or-folder> to USB", "Copies files from the open project to a USB stick and checks them."),
    VoiceCommand("Projects", "Hey Bemo, export project", "Copies the whole open project to a USB stick and checks it."),
    VoiceCommand("Projects", "Hey Bemo, reindex project", "Looks through the project's files again."),
    VoiceCommand("Projects", "Hey Bemo, save project snapshot", "Saves the project as it is now, so you can go back to it."),
    VoiceCommand("Projects", "Hey Bemo, undo last Bemo change", "Undoes the last change BMO made to the project, when he can tell exactly what it was."),
    VoiceCommand("Projects", "Hey Bemo, remember for this project <note>", "Adds a note to the project."),
    VoiceCommand("Projects", "Hey Bemo, log a bench test", "In project mode: a form for a measurement (name, value, units, setup, conditions), kept apart from the project's settled facts. Said in one go, \"log a bench test, name intake fan, value 23.8, units volts\" saves it without the form, and anything left out stays blank. \"Save that as a project fact\" opens the form for a fact, with his last answer as its source; \"show project facts\" and \"show project references\" list them."),
    VoiceCommand("Projects", "Hey Bemo, what's due?", "Tasks with due dates in your projects' notes, overdue first. \"Any overdue tasks?\", \"what's due today?\", \"what's on my plate?\", \"is anything due tomorrow?\" and \"what do I need to do this week?\" work too. \"Add a task to order filament by Friday\" puts one in the open project's TASKS.md; \"list my tasks\" and \"mark the filament task done\" too."),
    VoiceCommand("Projects", "Hey Bemo, what did we do yesterday?", "What happened on your projects that day: exchanges, files and facts. \"Today\", \"this week\", \"last week\" and \"on Friday\" work too, and \"on the heat pump\" picks one project. \"Give me a recap of yesterday\" too."),
    VoiceCommand("Projects", "Hey Bemo, list the measurements over 20 volts", "In project mode: facts, measurements and old values picked by number, unit or day. \"Which facts are in millimeters?\" and \"what changed this week?\" work too."),
    VoiceCommand("Projects", "Hey Bemo, take a memo", "Saves what you say as a note in the open project's memos folder. \"End memo\" ends it; after about 3 seconds of quiet he asks \"Are you done?\", and Hey BMO, yes saves it while Hey BMO, no lets you go on. \"Record a memo\", \"new memo\", \"take a note\" and \"start dictating\" work too; \"save the memo\", \"stop dictating\" or Esc end it too."),
    VoiceCommand("Projects", "Hey Bemo, how has the intake fan changed?", "In project mode: a measurement's readings, first to last, highest and lowest. \"How is the intake fan trending?\" too; \"chart the intake fan\" or \"show me a chart of the intake fan\" draws it."),
    VoiceCommand("Projects", "Hey Bemo, what changed in plan.md today?", "In project mode, from BMO's snapshots. \"Show the history of notes.md\" too, and \"put back yesterday's plan.md\" asks for Hey BMO, yes, and can be undone. \"The notes file\" works for a name too."),
    VoiceCommand("Projects", "Hey Bemo, save that as a prompt called <name>", "Keeps your last message, word for word, as your own command; \"run my parts list\" or \"run the parts list\" sends it again. They're files in .bemo/prompts you can edit."),
    VoiceCommand("Projects", "Hey Bemo, what do you remember about this project?", "Reads the project's notes back, word for word."),
    VoiceCommand("Projects", "Hey Bemo, what did we do on this project?", "The last three things done on the open project: which brain, what changed and whether the checks passed. \"Where did we leave off?\" and \"catch me up\" work too."),
    VoiceCommand("Projects", "Hey Bemo, make a plan for <goal>", "A brain writes the steps and says which brain does each. Say Hey BMO, yes, to keep it as PLAN.md in the project, a file you can edit yourself."),
    VoiceCommand("Projects", "Hey Bemo, what's next?", "The next step of the open project's plan. \"Where are we on the plan?\" says how many are done; \"read the plan\" reads them all."),
    VoiceCommand("Projects", "Hey Bemo, work on the next step", "Loads the brain the step needs and has it do that step, with the plan and the project's recent work, then checks it (its tests, compiling, or a 3D part's checks) and ticks it off if it passes. Keeping the plan was your yes for its brain switches; changing files and running code still ask. \"Do step 3\" picks one."),
    VoiceCommand("Projects", "Hey Bemo, keep going", "After BMO says he's stopped working on a coding job by himself: the same job carries on, with its files and checks. \"Continue\", \"carry on\" and \"finish the job\" too."),
    VoiceCommand("Projects", "Hey Bemo, mark step <n> done", "Ticks a step off. \"Skip step 3\" and \"undo step 2\" work too."),
    VoiceCommand("Projects", "Hey Bemo, put the project on hold", "Marks it on hold; \"mark the project done\" and \"take the project off hold\" work the same way, with \"the project\", its name, or \"number 2\" while the project list is up. The list shows each one's status and when it was last worked on, newest first."),
    VoiceCommand("Projects", "Hey Bemo, rename the project to <name>", "Changes the name BMO says and shows; its folder stays as it is. Double-clicking a project in the list, or clicking the open one's name at the top, renames it too."),
    VoiceCommand("Projects", "Hey Bemo, show this project / show the plan", "The projects screen with the open project's conversation; \"show the plan\" puts its steps there instead, ticked off with the brain each needs, with the latest work and the newest files, and \"go back\" (no Hey BMO needed) brings the conversation back. \"Show project <name>\" switches to that one."),
    VoiceCommand("Projects", "switch to <name> / next project", "With the projects screen up, without Hey BMO: opens that project beside the list. \"Go to\", \"let's work on\", \"number 2\" and \"previous project\" work too."),
    VoiceCommand("Projects", "Hey Bemo, add a step <step>", "Adds a step at the end of the plan; \"add a coding step ...\" gives it to Coding."),

    VoiceCommand("BMO himself", "Hey Bemo, reboot yourself / reload yourself", "Restarts BMO. The computer stays on. \"Reboot\", \"reload\" and \"restart BMO\" work too."),
    VoiceCommand("BMO himself", "Hey Bemo, run the speed test", "Finds the fastest settings for this computer. Takes about ten minutes, so he asks first; say Hey BMO, yes. A stopwatch shows on his face, he can't hear you until it's done, and he uses the winner. It tests BMO, not the internet."),
    VoiceCommand("BMO himself", "Hey Bemo, check for updates", "Looks for a new version of BMO. To install it, say Hey BMO, yes. \"Update yourself\", \"install updates\", \"update BMO\" and \"are you up to date?\" work too."),
    VoiceCommand("BMO himself", "Hey Bemo, how are the downloads?", "How far along BMO's brain downloads are, after a new install."),
    VoiceCommand("BMO himself", "Hey Bemo, learn my voice", "Say Hey BMO six times and talk for ten seconds, so he wakes up for your voice."),
    VoiceCommand("BMO himself", "Hey Bemo, voice status", "Which voice BMO is using."),
    VoiceCommand("BMO himself", "Hey Bemo, test voice", "BMO says a short test sentence."),
    VoiceCommand("BMO himself", "Hey Bemo, text mode", "The conversation as text, in place of BMO's face. \"Switch to text\" and \"show the text\" work too."),
    VoiceCommand("BMO himself", "type on his keyboard", "A box opens at the bottom of his screen and Enter sends it, as if you'd said Hey BMO first. Talking still works and leaves the box alone. It hides 15 seconds after your last key and keeps what you typed for the next key. A typed yes or no answers his questions. Esc hides it; Up brings back what you sent."),
    VoiceCommand("BMO himself", "Hey Bemo, show your face / come back", "Brings BMO's face to the front, on top of other windows. Nothing gets closed."),
    VoiceCommand("BMO himself", "Hey Bemo, face mode", "BMO's face again, with his voice on. \"Switch to face\" and \"hide the text\" work too."),
    VoiceCommand("BMO himself", "Hey Bemo, TTS off / TTS on", "In text mode, turns his spoken answers off or back on."),
    VoiceCommand("BMO himself", "Hey Bemo, captions on|off", "What BMO says shows at the bottom of his screen while he says it. \"Turn on captions\", \"subtitles on\" (with no movie on) and \"show what you're saying\" work too. Stays on after a restart."),
    VoiceCommand("BMO himself", "Hey Bemo, interface status", "Whether he's showing his face or text, and if his voice is on."),
    VoiceCommand("BMO himself", "Hey Bemo, system status", "What's running and which brain is on."),
    VoiceCommand("BMO himself", "Hey Bemo, backup Bemo to USB", "Saves a backup of BMO on a USB stick, and checks it."),
    VoiceCommand("BMO himself", "Hey Bemo, enable Bemo autostart / disable Bemo autostart", "Whether BMO starts when you log in to the computer."),
    VoiceCommand("BMO himself", "Hey Bemo, Bemo autostart status", "Whether BMO starts when you log in."),
    VoiceCommand("BMO himself", "Hey Bemo, screensaver status", "Which screensaver is on, or whether they're ready."),
    VoiceCommand("BMO himself", "Hey Bemo, turn on the screensaver", "BMO Lite only: his screensaver, off until you say this, then it comes on only while his face fills a second monitor, like a CRT beside your own screen, never over your work. \"Turn off the screensaver\" stops it; \"screensaver on\" and \"enable the screensaver\" work too."),
    VoiceCommand("BMO himself", "Hey Bemo, active task", "What BMO was in the middle of."),
    VoiceCommand("BMO himself", "Hey Bemo, resume task", "Carries on with it."),
)


def categories() -> tuple[str, ...]:
    seen: list[str] = []
    for item in VOICE_COMMANDS:
        if item.category not in seen:
            seen.append(item.category)
    return tuple(seen)


def commands_for_category(category: str) -> tuple[VoiceCommand, ...]:
    return tuple(item for item in VOICE_COMMANDS if item.category == category)


def compact_spoken_summary() -> str:
    """What "Hey BMO, list commands" says; the printable list is VOICE_COMMANDS.md."""
    return (
        "Say Hey BMO first, then what you want. I can show your movies and games and play them, sort your "
        "downloads, set timers and reminders, remember things for you, check the weather, change the volume, the "
        "text size and the screen, open and use apps, switch brains, make 3D parts, and look after your projects. "
        "The full list is VOICE_COMMANDS, on my GitHub page."
    )


def model_command_catalog() -> str:
    """The catalog as plain lines, for local docs and the UI."""
    lines = [
        "BEMO VOICE COMMAND CATALOG",
        "These fixed phrases are handled by Bemo's deterministic local voice layer before an LLM turn. Do not invent additional fixed command phrases.",
        f"Canonical wake phrase: {CANONICAL_WAKE_PHRASE}. The names Bemo, Beemo, and BMO are also accepted wake aliases. No end word such as 'over' is required.",
        "A wake alias may prefix a command directly; a wake-only name arms exactly one immediate unprefixed follow-up.",
        "Lifecycle commands that reload or shut down Bemo require an explicit Hey Bemo on that turn.",
    ]
    for category in categories():
        forms = "; ".join(item.syntax for item in commands_for_category(category))
        lines.append(f"{category}: {forms}")
    return "\n".join(lines)


def printed_phrase(syntax: str) -> str:
    """How a phrase is printed: without "Hey Bemo," (the page says it once), BMO spelled BMO, [your words]."""
    text = re.sub(r"^Hey Bemo, ", "", syntax)
    text = "Hey BMO / BMO" if text == "Hey Bemo / Bemo / BMO" else text.replace("Bemo", "BMO")
    text = re.sub(r"<([^>]+)>", lambda m: "[" + m.group(1).replace("-", " ") + "]", text)
    return re.sub(r"\s*\|\s*", " / ", text)


def markdown_catalog() -> str:
    """VOICE_COMMANDS.md: the command list to print, a table per section."""
    lines = [
        "# BMO voice commands",
        "",
        "Start every command with **Hey BMO**, like \"Hey BMO, what's the weather?\" You can also say \"Hey BMO\" on "
        "its own, wait for him, and then say the command.",
        "",
        "Words in [square brackets] are yours to fill in. A slash means you can say either one.",
        "",
        "These are the set phrases BMO always handles the same way. The movie, game and library ones also work "
        "said other ways, like \"put on Ponyo\", \"hold on\" or \"the third one\". For anything else, just ask him "
        "in your own words.",
        "",
    ]
    for category in categories():
        lines += [f"## {category}", "", "| Say | What it does |", "|---|---|"]
        for item in commands_for_category(category):
            description = re.sub(r"<([^>]+)>", r"[\1]", item.description.replace("|", "/"))
            lines.append(f"| **{printed_phrase(item.syntax)}** | {description} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
