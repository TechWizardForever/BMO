"""Speaking: the voice, the speech pipeline and the mouth: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import numpy as np
import re
import time
from loguru import logger
from pathlib import Path
from systems.piper_streaming import PiperSpeechEngine
from systems.quiet_failures import noted
from systems.chat import State, _StreamingSpeechPipeline


class SpeakingPart:
    def set_tts_enabled(self, enabled: bool) -> bool:
        value = self.interface_settings.set_tts_enabled(enabled)
        self.note_user_activity()
        return value

    def _set_caption(self, text):
        """The sentence BMO is saying now, for captions on his screen (only shown when captions are on)."""
        with self._visual_lock:
            self._caption_text = str(text or "").strip()
            self._caption_started = time.monotonic()

    def _ensure_tts_loaded(self):
        if self.tts is not None:
            return self.tts
        logger.info("Loading TTS model on demand: {}", config.TTS_MODEL)
        self.tts = PiperSpeechEngine(config.PIPER_MODEL_PATH)
        logger.info("Bemo Piper voice loaded and retained: {} ({} Hz)",
                    config.PIPER_MODEL_PATH, self.tts.sample_rate)
        return self.tts

    def _handle_repeat(self, command):
        waiting = self._repeat_waiting
        if waiting:
            self._repeat_waiting = 0.0
            if time.monotonic() < waiting and str(command).strip():
                return self._say_local(command, str(command).strip())  # the words after "repeat after me", alone
        if self._game_or_video_open():
            return False  # "say that again" over a movie goes back in the movie
        plain = re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", str(command).lower())).strip()
        if self._REPEAT_LAST.match(plain):
            last = self._last_spoken or ""
            logger.info("REPEAT last answer ({} words)", len(last.split()))
            return self._say_local(command, last or "I haven't said anything yet.")
        found = self._REPEAT_AFTER.match(str(command).strip())
        if not found:
            return False
        rest, previous = found.group("rest"), None
        while rest != previous:
            previous, rest = rest, self._REPEAT_FILLER.sub("", rest, count=1)
        rest = rest.strip()
        if rest:
            logger.info("REPEAT after the owner ({} words)", len(rest.split()))
            return self._say_local(command, rest)
        # "Repeat after me." on its own: the next thing said, without Hey BMO.
        self._repeat_waiting = time.monotonic() + 20.0
        self._say_local(command, "Go ahead.")
        try:
            self.voice_gate.followup_armed_until = time.monotonic() + 15.0
        except Exception:
            noted("chat._handle_repeat")
            pass
        return True

    @staticmethod
    def _spoken_when(stamp):
        """'at 12:53 PM' today, 'yesterday at 9:05 AM', else 'on October 18 at 3:10 PM'."""
        from datetime import datetime, timedelta
        try:
            moment = datetime.fromisoformat(str(stamp)).astimezone()
        except (TypeError, ValueError):
            return "earlier"
        clock = moment.strftime("%I:%M %p").lstrip("0")
        today = datetime.now().astimezone().date()
        if moment.date() == today:
            return f"at {clock}"
        if moment.date() == today - timedelta(days=1):
            return f"yesterday at {clock}"
        return f"on {moment.strftime('%B')} {moment.day} at {clock}"

    def _handle_captions_command(self, normalized):
        """Captions (2026-11-24): what BMO says, on his screen while he says it. Saved across restarts."""
        phrase = normalized.strip(" .")
        if re.search(r"\b(?:sub ?titles?|captions?)\b", phrase) and self._player().running():
            # With a movie on, "subtitles" means the movie's own, not BMO's captions; "captions" too (hunt 2026-12-22:
            # "turn on captions" over a movie set BMO's, which can't be seen behind it)
            return None
        if self._CAPTIONS_ON.match(phrase):
            on = True
        elif self._CAPTIONS_OFF.match(phrase):
            on = False
        else:
            return None
        self.interface_settings.set_captions(on)
        return ("Captions on. What I say will show at the bottom of my screen." if on
                else "Captions off.")

    def _package_spoken(self, report):
        """What's said about a build: a sentence, never the path or the build log (run 3, 2026-12-15: "Executable built
        at /home/bemo/.cache/..." was read aloud, and a failure would have read up to 4,000 characters of log)."""
        text = str(report or "")
        if text.startswith("exit=0\n") and "Executable built at" in text:
            return self.PACKAGE_BUILT
        if text.startswith("exit=") or "Executable build failed" in text or len(text) > 300:
            return self.PACKAGE_FAILED + self._details_hint()
        return text

    @staticmethod
    def _speakable_action_summary(summary):
        """'Run interpreter/script code: python3 -c 'import x; ...'' is unspeakable (bench
        2026-10-19); a long or quoted command is said by its program name only."""
        head, sep, command = summary.partition(": ")
        if not sep or (len(command) <= 60 and not re.search(r"['\"\n;|&]", command)):
            return summary
        program = Path(command.split()[0].strip("'\"")).name if command.split() else "a"
        return f"{head}: a {program} command"

    def _say_still_thinking(self, waited):
        """A long quiet think gets a word now and then, so he doesn't look frozen. Back to thinking after."""
        said = self._thinking_notices_said
        due = config.THINKING_NOTICE_SECONDS + said * config.THINKING_NOTICE_REPEAT_SECONDS
        if waited < due or self.stop_event.is_set() or not self._voice_on():
            return
        self._thinking_notices_said = said + 1
        notices = config.THINKING_NOTICES
        self.speak(notices[min(said, len(notices) - 1)])
        self.state = State.THINKING

    def _pop_speech_chunks(self, text, *, min_words=1, max_words=None, max_chunks=None):
        """Return natural, low-latency speech chunks and an unfinished tail.

        Piper is much faster than real-time on the target machine, so Bemo does
        not need 30-45 word synthesis blocks. Complete sentences are released as
        soon as practical. A tiny sentence may be combined with the next one, but
        if that would exceed the word ceiling the tiny complete sentence is sent
        by itself instead of splitting the following sentence awkwardly. Long
        unpunctuated text prefers comma/semicolon/colon boundaries before the
        hard word ceiling.
        """
        ready = []
        remaining = str(text or "")
        word_limit = max(1, int(max_words or config.STREAM_CHUNK_MAX_WORDS))
        minimum = max(1, min(int(min_words or 1), word_limit))
        chunk_limit = None if max_chunks is None else max(1, int(max_chunks))

        while True:
            remaining = remaining.lstrip()
            if not remaining:
                break

            chosen = None
            sentence_matches = list(re.finditer(r"[.!?](?:\s|$)", remaining))
            if sentence_matches:
                first_end = sentence_matches[0].end()
                first_words = len(remaining[:first_end].strip().split())
                if minimum <= first_words <= word_limit:
                    chosen = first_end
                elif first_words < minimum:
                    # Combine a very short sentence with following complete
                    # sentences only while the combined phrase stays compact.
                    for match in sentence_matches[1:]:
                        count = len(remaining[:match.end()].strip().split())
                        if minimum <= count <= word_limit:
                            chosen = match.end()
                            break
                        if count > word_limit:
                            # Better to speak the short complete sentence than
                            # cut the next sentence in the middle.
                            chosen = first_end
                            break
                # If the first sentence itself exceeds the ceiling, fall
                # through to natural clause / hard-word splitting below.

            if chosen is not None:
                chunk = remaining[:chosen].strip()
                remaining = remaining[chosen:]
                if chunk:
                    ready.append(chunk)
                if chunk_limit is not None and len(ready) >= chunk_limit:
                    break
                continue

            word_matches = list(re.finditer(r"\S+", remaining))
            if len(word_matches) < word_limit:
                break

            hard_end = word_matches[word_limit - 1].end()
            prefix = remaining[:hard_end]
            natural_end = None
            for match in re.finditer(r"[,;:](?:\s|$)", prefix):
                candidate = prefix[:match.end()].strip()
                if len(candidate.split()) >= minimum:
                    natural_end = match.end()

            split_at = natural_end or hard_end
            chunk = remaining[:split_at].strip()
            remaining = remaining[split_at:]
            if chunk:
                ready.append(chunk)
            if chunk_limit is not None and len(ready) >= chunk_limit:
                break

        return ready, remaining

    # ------------------------------------------------------------------
    # TTS + original sprite lip-sync data
    # ------------------------------------------------------------------
    def speak(self, text, *, display_text=None):
        """Speak one local/system utterance through the same live PCM path."""
        if display_text is not None:
            self._set_live_assistant_text(display_text)
        elif text:
            self._set_live_assistant_text(text)

        if not text or self.stop_event.is_set() or not self._voice_on():
            return
        # Never record Bemo's own voice: idle listening keeps the stream open
        # between checks, so pause it here; the next listen() drains it.
        source = self._active_microphone
        if source is not None:
            try:
                self._suspend_microphone_capture(source)
            except Exception:
                logger.exception("Could not pause the microphone before speaking")
        pipeline = _StreamingSpeechPipeline(self)
        if pipeline.enqueue(str(text)):
            pipeline.finish()

    def _append_lip_sync_pcm(self, audio, sample_rate):
        """Append live PCM analysis frames as they are handed to PortAudio."""
        sample_rate = int(sample_rate)
        data = np.asarray(audio, dtype=np.float32).reshape(-1)
        if data.size == 0:
            return
        if self.wave_samplerate != sample_rate:
            self._reset_lip_sync_stream(sample_rate)

        tail = getattr(self, "_lip_sync_pcm_tail", np.array([], dtype=np.float32))
        if tail.size:
            data = np.concatenate([tail, data])
        frame_size = max(64, int(round(sample_rate / float(config.VALUES_PER_SECOND))))
        frame_count = data.size // frame_size
        consume = frame_count * frame_size
        self._lip_sync_pcm_tail = np.ascontiguousarray(data[consume:])
        self.wave_duration_in_sec += float(consume) / float(sample_rate)

        for offset in range(0, consume, frame_size):
            frame = data[offset : offset + frame_size]
            if frame.size < 2:
                continue
            rms = float(np.sqrt(np.mean(np.square(frame), dtype=np.float64)))
            window = np.hanning(frame.size).astype(np.float32)
            spectrum = np.abs(np.fft.rfft(frame * window)).astype(np.float32)
            scale = max(float(window.sum()) / 2.0, 1e-8)
            spectrum /= scale
            freqs = np.fft.rfftfreq(frame.size, d=1.0 / sample_rate).astype(np.float32)
            self.rms_list.append(rms)
            self.xf_list.append(freqs)
            self.yf_list.append(spectrum)
