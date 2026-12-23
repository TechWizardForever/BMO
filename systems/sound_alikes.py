"""What Whisper may write for the weather, sky and project commands -> what was said (2026-11-03: every command
gets alternates, because Whisper mishears). For matching only; the logs and the brain keep the words as heard.

Each entry needs the words around it to be sure: "the whether", not any "whether" ("tell me whether it matters"), and
"next the clips", not any "clip". Most haven't been heard live yet: they're what these words sound like. Add what the logs
show, and name where it was heard, as systems/voice_intents.py does.
"""
from __future__ import annotations

import re

_FAKE_RADAR = r"(?:raider|radder|rader|ratter|reader)"
_SHOW = r"(?:show|bring up|pull up|see|display|give me|open|check)(?: me)?(?: the| my| our)?"

_TABLE = tuple((re.compile(heard, re.IGNORECASE), meant) for heard, meant in (
    # The weather
    (r"\b(?:for|four|fore|foe)[ -]?cast(?:s)?\b(?! (?:members?|list|and)\b)", "forecast"),
    (r"\bthe (?:whether|wether)\b(?! or\b)", "the weather"),
    (r"\b(what(?:'?s| is)|how(?:'?s| is)|today'?s|tomorrow'?s|long[- ]?term|long[- ]range|extended|weekend) "
     r"(?:whether|wether)\b(?! or\b)", r"\1 weather"),
    (r"\b(?:whether|wether)(?= (?:forecast|report|radar|station|map|outlook|update|alerts?|warnings?)\b)", "weather"),
    # Severe weather alerts
    (r"\bsevere (?:whether|wether)\b", "severe weather"),
    (r"\b(any|is there|are there) several weather\b", r"\1 severe weather"),
    (r"\b(weather) (?:a lurch(?:es)?|a lerts?|allerts?|allergies)\b", r"\1 alerts"),
    (r"^\W*(?:whether|wether)\W*$", "weather"),
    (r"\blong[- ]?(?:turn|tern|terms?|time)(?= (?:forecast|weather|outlook)\b)", "long term"),
    (r"\blonger (?:forecast|outlook)\b", "long term forecast"),
    (r"\b(weather|extended|long term|long range|two[- ]week|2[- ]week|weekly|week'?s|\w+[- ]day) outlook\b", r"\1 forecast"),
    # The movies and shows (2026-11-24 command check)
    (r"^\W*shoe (?=(?:me )?(?:my|the|our) )", "show "),
    (r"\b((?:show|see|open|list)(?: me)? (?:my|the|our|all my)) (?:moves|moovies|moo vies|moovys)\b(?=\W*$)", r"\1 movies"),
    # The radar
    (rf"\b({_SHOW}) {_FAKE_RADAR}(?=\W*$)", r"\1 radar"),
    (rf"\b((?:close|clothes|hide)(?: the)?) {_FAKE_RADAR}(?=\W*$)", r"\1 radar"),
    (rf"\b(weather|rain|storm) {_FAKE_RADAR}\b", r"\1 radar"),
    (r"^\W*(?:the )?(?:raider|radder|rader)\W*$", "radar"),
    (r"\bdoppler(?: radar)?(?=\W*$)", "radar"),
    (r"\bstorm radar\b", "rain radar"),
    (r"\b(?:rain(?:fall)?|storm|precipitation|weather) map\b", "rain radar"),
    (r"\bwhere(?:'?s| is) the (?:rain|storm)(?=(?: right now| now)?\W*$)", "show the rain radar"),
    (r"\bshow(?: me)? the (?:rain|storm)(?=\W*$)", "show the rain radar"),
    (r"^\W*what(?:'?s| is) (?:moving|coming) in\W*$", "show the rain radar"),
    # The sky
    (r"\b(?:spice|face|pace|ice) station\b", "space station"),
    (r"\bspace (?:nation|stations)\b", "space station"),
    (r"\bbase station\b(?=.*\b(?:pass|passes|passing|over|overhead)\b)", "space station"),
    (r"\bmoon(?:'?s)? (?:face|faze|fase|phrase|phases|phase)\b", "moon phase"),
    (r"\b(full|new) noon\b", r"\1 moon"),
    (r"\bmoon (rise|set)\b", r"moon\1"),
    (r"\bthe (?:ski|skies|sky'?s)\b", "the sky"),
    (r"\bnight (?:ski|skies)\b", "night sky"),
    (r"\bstar gazing\b", "stargazing"),
    (r"\bwhat plants\b(?=.*\b(?:tonight|visible|in the sky)\b)", "what planets"),
    (r"\b(next|upcoming|any|another|solar|lunar) (?:the|a|e|ee|i) clips?e?s?\b", r"\1 eclipse"),
    (r"\b(?:e|ee) clips?e?s?\b", "eclipse"),
    (r"\b(partial|total|annular|the|that|next) clips?(?= of the (?:sun|moon)\b)", r"\1 eclipse"),  # heard live 2026-11-03
    (r"\b(solar|lunar) clips?e?s?\b", r"\1 eclipse"),
    (r"\b(?:media|meter|metro|meaty|meteorite|meteoric|metier|meet your|meat your)s? showers?\b", "meteor shower"),
    # "land aids" and "Leonades" heard live 2026-11-03; the rest are what these names sound like.
    (r"\b(?:land aids|leonades|leonides|leonards?|lee on ids|leon ids|lion ids|lionids|leo nids|lee and ids|leonid)(?= (?:meteors?|showers?)\b)", "Leonids"),
    # "Did I miss the Gemini's Meteor Shower?" (live 2026-12-17); only before "meteor", so "I'm a Gemini" stays.
    (r"\b(?:gemini['’]?s|geminis|gemini|gemenids|geminites|jim and ids)(?= (?:meteors?|meteor showers?|showers?)\b)", "Geminids"),
    (r"\b(?:gem in ids|gemini ids|gemini'?s?|jim in ids|gem and ids|geminoids|geminid)(?= (?:meteors?|showers?)\b)", "Geminids"),
    # Without "meteor" after it (made up with a text-to-speech voice and BMO's Whisper, 2026-12-22): only after "did I
    # miss the" and the like.
    (r"\b(did i miss|when (?:are|is)|can i see|will i see|are) the (?:geminets|jiminids|jamminets|germanis|germanets|"
     r"germanids|geminis|gym minutes)\b", r"\1 the Geminids"),
    (r"\b(?:per seeds?|purse ids|percy ids|perseus|perseid|purse aids)(?= (?:meteors?|showers?)\b)", "Perseids"),
    (r"\b(?:orion ids|orion'?s?|orionid)(?= (?:meteors?|showers?)\b)", "Orionids"),
    (r"\b(?:er sids|earth sids|her sids|your sids|ursid)(?= (?:meteors?|showers?)\b)", "Ursids"),
    (r"\b(?:lyrics|lear ids|lie rids|lyrid)(?= (?:meteors?|showers?)\b)", "Lyrids"),
    (r"\b(?:quadrant ids|quadrants?|quadrantid)(?= (?:meteors?|showers?)\b)", "Quadrantids"),
    (r"\b(eta|delta) (?:aquarius|aquarids|aquariid)(?= (?:meteors?|showers?)\b)", r"\1 Aquariids"),
    (r"\bnorther(?:n)? (?:lights?|lites?|lines?|flights?)\b", "northern lights"),
    (r"\b(?:a roar a|auroras|aurora's)\b", "aurora"),
    (r"\b(space|sky) (?:a lurch(?:es)?|a lerts?|allerts?|allergies)\b", r"\1 alerts"),
    (r"\bskype (alerts?)\b", r"sky \1"),
    # Dates, only right before the day
    (r"\b(?:no vember|no member|know vember|novembers)(?= (?:the )?\d)", "November"),
    (r"\b(?:the cember|this ember|dis ember|decembers)(?= (?:the )?\d)", "December"),
    (r"\b(?:sep tember|septembers)(?= (?:the )?\d)", "September"),
    (r"\ba gust(?= (?:the )?\d)", "August"),
    # Deleting from the project list
    (r"^\W*(?:the lead|the leet|de lete|dee lete|dilete|dilute)(?= (?:number|project \w+|the \w+ project|my \w+ project)\b)", "delete"),
    # The project list
    (r"\b(my|our) (?:prospects|products|objects|projex)\b", r"\1 projects"),
    (r"^\W*twitch to\b", "switch to"),  # heard 12-12 (BMO's voice through base.en)
    # The coding brains: "coding" is heard as "coating" again and again (voice test 2026-12-13: "switch to heavy coating")
    (r"\b(heavy|fast|quick|slow|big|careful|heavy duty)[ -](?:coating|coatings|cutting|goading|codeine)\b", r"\1 coding"),
    (r"\b(switch(?:ed)? to|change to|use(?: the)?|go to|load(?: the)?) (?:coating|coatings|cutting)\b(?=(?: (?:brain|mode|model))?\W*$)",
     r"\1 coding"),
    (r"\b(?:coating|coatings) (brain|mode|model)\b", r"coding \1"),
    (r"^\W*(?:be a|need a|knew a|nu a|mule) (?=(?:new )?[a-z0-9 ]+ project (?:called|named|titled)\b)", "new "),  # heard 12-12
    (r"^\W*((?:new|create|make|start)(?: a| an)?(?: new)? [a-z0-9 ]+?) product (?=(?:called|named|titled)\b)", r"\1 project "),  # heard 12-12
    # Tasks, days, facts, trends, file history, memos and saved prompts, the questions answered without a brain
    # (2026-12-12). "heard 12-12": BMO's own voice at three speeds, quiet and with fan noise, through base.en.
    (r"\b(what(?:'?s| s| is)) (?:do|dew|doo|to|two|did|still)(?=(?: (?:today|tomorrow|this week|soon))?\W*$)", r"\1 due"),  # heard 12-12
    (r"\bover (?:due|do)(?= (?:tasks?|tests?|to dos?)\b|\W*$)", "overdue"),
    (r"\b(overdue|late) tests\b", r"\1 tasks"),  # heard 12-12
    (r"^\W*(?:i need|and he|any of) (?=overdue tasks\W*$)", "any "),  # heard 12-12 "I need overdue tests!"
    (r"\b(my|the|open|overdue|any) (?:casks|tusks)\b", r"\1 tasks"),  # heard 12-12 "List my casks"
    (r"\b(?:cast|casks?)(?= (?:done|complete|completed|finished)\W*$)", "task"),  # heard 12-12 "the filament cast done"
    (r"^\W*(?:added|add a|at a|and a|i had) (?:cast|casked|tasked)\b", "add a task"),  # heard 12-12 "Added cast to order…"
    (r"^\W*attached to (?=.+ (?:by|due|before) (?:next )?(?:today|tonight|tomorrow|week|monday|tuesday|wednesday|"
     r"thursday|friday|saturday|sunday)\W*$)", "add a task to "),  # heard 12-12 "Attached to order filament by Friday"
    (r"\bmy (?:digital|d2|d 2|duty|tutu|to-?to) list\b", "my to do list"),  # heard 12-12 "What's on my digital list?" (x3)
    (r"\bto-?dos?\b", "to do"),  # Whisper writes "to-do"; matching keeps the hyphen
    (r"^\W*(?:with|bliss|lift|lest|missed|lisp|lists) (?=(?:me )?(?:my|the|all|our) (?:open )?(?:tasks|to do|"
     r"measurements|readings|facts|bench tests|specs|old values)(?: (?:over|under|above|below|from|since|in|today|"
     r"yesterday|this week|last week)\b.*)?\W*$)", "list "),  # heard 12-12 "With my tasks", not "with the facts we have…"
    (r"^\W*let(?:'?s| s) (?=(?:the|my) (?:measurements?|readings?|facts?|tasks|bench tests?|specs)\b)", "list "),  # heard 12-12
    (r"^\W*(?:list of|list to|liston|listen to) (?=(?:measurements?|readings?|facts?|tasks|bench tests?|specs)\b)",
     "list the "),  # heard 12-12 "List of measurements from yesterday", "Liston measurements"
    (r"^\W*where(?:'?s| s| is) (?=(?:the|my|our) (?:tasks|measurements|readings|facts?|bench tests|specs)\W*$)",
     "what are "),  # heard 12-12 "Where's the facts?", "Where's my tasks?"
    (r"^\W*list effects\W*$", "list the facts"),  # heard 12-12
    (r"^\W*(?:shelly|joey|chilling|showing|shall we|jilly|jelly),? (?=(?:the|my|our) (?:measurements|readings|facts|tasks|"
     r"bench tests|specs)\b)", "show me "),  # heard 12-12 "Shelly the readings", "Joey…", "Chilling…", "Jilly…"
    (r"^\W*(?:shall|should|jell|jill)(?= the (?:history|versions|old versions) of\b)", "show"),  # heard 12-12
    (r"^\W*where (?=(?:are|were) (?:the|my|our) (?:bench tests|measurements|readings|facts|specs|tasks)\W*$|"
     r"have (?:we|i) done\b|did (?:we|i) (?:do|work on|get done)\b)", "what "),  # heard 12-12
    (r"\b(what did (?:we|i) do) (?:with|in) (?=(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b)", r"\1 on "),  # heard 12-12
    (r"^\W*(?:why|well|boy) (?=have we done\b)", "what "),  # heard 12-12 "Why have we done this week?"
    (r"^\W*(?:look|boy) (?=did (?:we|i) (?:do|work on|get done)\b)", "what "),  # heard 12-12 "Look did I work on…"
    (r"^\W*(what (?:did|have) (?:we|i) (?:work|worked|been working) on) the suite\W*$", r"\1 this week"),  # heard 12-12
    (r"^\W*(?:at|and|had|ad|added) a (?=(?:task|to do) to )", "add a "),  # heard 12-12; not "and a to-do list would help"
    (r"^\W*(?:tip|take|stick|tic|tik|tech|ticked) off (?=(?:the )?.+ (?:task|test)\b)", "tick off "),  # heard 12-12
    (r"^\W*marked (?=(?:the )?.+ (?:task|test) (?:done|complete|completed|finished)\b)", "mark "),
    (r"^\W*(?:braff|brof|bruff|graff|graf|grath|brath)(?= )", "graph"),  # heard 12-12
    (r"^\W*(?:sharky|jarky|charky|charkey|sharkey)(?= )", "chart the"),  # heard 12-12
    (r"\b(what(?:'?s| s| is) the) (?:train|tram|tramp|trent|trends|trench)(?= (?:for|of|on)\b)", r"\1 trend"),  # heard 12-12
    (r"\bthe history at\b", "the history of"),  # heard 12-12
    (r"^\W*put (?:that|bag|pack|but|bat) (?=(?:yesterday|last week|this morning)(?:'?s| s)\b)", "put back "),  # heard 12-12
    (r"^\W*(what changed) (?:and|an|on) (?=.+\b(?:today|yesterday|this week)\W*$)", r"\1 in "),  # heard 12-12
    (r"^\W*(?:pick|tick|tape|took|tech|teak) a (?=(?:voice )?memo\W*$)", "take a "),  # heard 12-12
    (r"^\W*(?:start|dark) (?:to teething|it eating|dick tating|dick taking|the tating|dictation|the cheating|"
     r"deteating|to teeting)\W*$", "start dictating"),  # heard 12-12
    (r"^\W*(?:and|an|in|end|end the|bang) (?:memo|memos|mem o|me mo|mimmel|mellow|bemo|lemo|nemo|meno)\W*$", "end memo"),  # heard 12-12; "End Meno" in the owner's voice, live
    (r"^\W*(?:drop|top|talk|stomp|stopped|stock|duck|dr|doctor)\.? (?:the |my )?(?:memo|nemo)\W*$", "stop the memo"),  # heard 12-12
    (r"^\W*(end|stop|finish|finished) (the |my )?demo\W*$", r"\1 \2memo"),  # heard 12-12 "Finish the demo!"
    (r"\b(as|is) (a|the|my) (?:pro|prop|prom|prob|proud|prompts),?(?= (?:call|called|cold|cole|coal|whole|named)\b)",
     r"\1 \2 prompt"),  # heard 12-12
    (r"^\W*(?:see|say|safe|sieve|seen) (?=(?:that|this|it) (?:as|is) (?:a|the|my) (?:prompt|command)\b)", "save "),  # heard 12-12
    (r"^\W*(save (?:that|this|it)) is (?=(?:a|the|my) (?:prompt|command)\b)", r"\1 as "),  # heard 12-12
    (r"\b(prompt|command) (?:call|cold|cole|coal|whole)(?= \w)", r"\1 called"),  # heard 12-12
))


def put_right(text: str) -> str:
    said = str(text or "")
    for heard, meant in _TABLE:
        said = heard.sub(meant, said)
    return said


# Whole sentences Whisper wrote for BMO's commands, heard -> meant (2026-12-22, after the bug hunt): found by having six
# voices of a text-to-speech model say each new command, clean, over room noise and over music, and hearing them with
# BMO's own Whisper (base.en, his settings). Made up that way, not heard from the owner yet. Each one only as the whole
# sentence (without "Hey BMO" and its leftovers, punctuation and apostrophes), and only where it means nothing else:
# Chat._as_said puts a spoken request right before any of his commands, or the brain, sees it.
_WHOLE = tuple((re.compile(heard), meant) for heard, meant in (
    # Going to sleep
    (r"go (?:on |un)?(?:stand|sand) ?(?:by|bye)", "go on standby"),
    (r"going to sleep mode", "go to sleep mode"),
    (r"go into (?:sweet mode|sleep mug)", "go into sleep mode"),
    (r"go to sleep (?:by|bye)", "go to sleep"),
    (r"time for bet(?: please)?", "time for bed please"),
    (r"you can sweep now", "you can sleep now"),
    # Quiet, and saying it again
    (r"stop parking", "stop talking"),
    (r"it didnt hear you", "I didn't hear you"),
    # Text and face mode ("switched to" is Whisper's usual "switch to": it got the brain-switch answer)
    (r"(?:switched|switching) to (text|face)( mode)?", r"switch to \1\2"),
    (r"switch to tex", "switch to text"),
    (r"(?:tex mode|text mo|tex mo|tech smoke)", "text mode"),
    # The screen and the text
    (r"(?:brighten this|breakness) (\d+) ?(?:%|percent)", r"brightness \1 percent"),
    (r"its subrite", "it's too bright"),
    (r"is too (dark|bright)", r"it's too \1"),
    (r"i cant rid the (?:text|tux)", "I can't read the text"),
    # The volume
    (r"(?:un ?nuke|will unmute) the music", "unmute the music"),
    (r"meet the music", "mute the music"),
    (r"lure your voice", "lower your voice"),
    (r"tock quieter", "talk quieter"),
    # The time, alarms, reminders and timers
    (r"what day of week is it", "what day of the week is it"),
    (r"(?:what is|wheres|where is) my next alarm", "when is my next alarm"),
    (r"where are my reminders", "what are my reminders"),
    (r"how much i am on the (\w+(?: \w+)?) timer", r"how much time on the \1 timer"),
    (r"its at a timer for (.+)", r"set a timer for \1"),
    # Stopping them, as six voices and the owner's live check heard it (2026-12-22): "stuck", "cancelled the timer"
    (r"stuck|stock", "stop"),
    (r"(?:(?:k|kay|ok|okay) )?cancell?ed (the|my) (timer|alarm)", r"cancel \1 \2"),
    (r"(?:ill|i ll|will) (cancel|stop|turn off) (the|my) (timer|alarm)", r"\1 \2 \3"),
    (r"kissle my alarm|kids on my alarm", "cancel my alarm"),
    # An emergency: said plainly at once ("call 9, 111", "called an ambulance")
    (r"call 9(?: ?1){2,4}", "call 911"),
    (r"(?:called|call and|call then|call ben|colin) an? ?ambulance", "call an ambulance"),
    (r"(?:call and|call then|call ben|colin) ambulance", "call an ambulance"),
    # His own setup and the computer
    (r"install the (?:coating|coring|code and) tools", "install the coding tools"),
    (r"(?:well|we|you|wheres) start the computer", "restart the computer"),
    (r"is their (?:a )?new version", "is there a new version"),
    (r"whats under usb", "what's on the USB"),
    (r"when a speed test", "run a speed test"),
    # Movies, music and the radio
    (r"its (?:a movie night|moving knight|movie 9)", "it's movie night"),
    (r"whats the last thing i watch", "what's the last thing I watched"),
    (r"turned everything off", "turn everything off"),
    (r"difference song", "different song"),
    (r"defense station", "different station"),
    # "Play me some music" heard as "my name is some music": he kept "Some Music" as the owner's name
    (r"my names? (?:is )?some (music|songs|tunes)", r"play me some \1"),
    # With a list up ("surprised me", "player random one")
    (r"surprised me", "surprise me"),
    (r"player random one", "play a random one"),
    (r"i dont want any of this", "I don't want any of these"),
    (r"unfinished", "I'm finished"),
    # The screen (2026-12-22): Whisper's "Dimm", and six voices' "make this green dinner"
    (r"dimm the screen", "dim the screen"),
    (r"make this green dinner", "make the screen dimmer"),
    # The weather and the sky
    (r"is he going to be sunny", "is it going to be sunny"),
    (r"do i need some screen today", "do I need sunscreen today"),
    (r"(?:well|will we) be windy tomorrow", "will it be windy tomorrow"),
    (r"where do you think that i am", "where do you think I am"),
    (r"show me the planet", "show me the planets"),
    (r"show me space snooze", "show me space news"),
))


def whole_sentence(text: str) -> str | None:
    """What was meant, when the whole sentence is one of Whisper's mishearings in _WHOLE; else None."""
    said = re.sub(r"[^a-z0-9%' ]+", " ", str(text or "").lower().replace("’", "'")).replace("'", "")
    said = re.sub(r"\s+", " ", said).strip()
    for heard, meant in _WHOLE:
        found = heard.fullmatch(said)
        if found:
            return found.expand(meant)
    return None
