"""Hearing: the microphone, Whisper, the wake words and what was said: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import numpy as np
import re
import speech_recognition as sr
import threading
import time
from loguru import logger
from pathlib import Path
from systems.apps import spoken_app_name
from systems.quiet_failures import noted
from systems.stt_guard import implausible_speech_rate
from systems.stt_guard import is_runaway_repetition
from voice_commands import VoiceSessionGate
from systems.chat import State



def reopen_microphone(source) -> None:
    """The same speech_recognition Microphone with a new PortAudio and stream, which finds the device anew."""
    old_stream, old_audio = getattr(source, "stream", None), getattr(source, "audio", None)
    for closing in (getattr(old_stream, "close", None), getattr(old_audio, "terminate", None)):
        if closing is not None:
            try:
                closing()
            except Exception:   # a stream whose device has gone may not close cleanly
                noted("hearing.reopen_microphone")
    audio = source.pyaudio_module.PyAudio()
    try:
        raw = audio.open(input_device_index=source.device_index, channels=1, format=source.format,
                         rate=source.SAMPLE_RATE, frames_per_buffer=source.CHUNK, input=True)
    except Exception:
        audio.terminate()
        raise
    source.audio, source.stream = audio, sr.Microphone.MicrophoneStream(raw)

class HearingPart:
    def _heard_speech_start(self):
        self._tracer().heard("speech_start")
        if self._armed():
            self._woken = True  # speech after "Hey BMO": the ear stays while he takes it in

    def _heard_wake(self):
        self._woken = True  # "Hey BMO" heard live, mid-phrase
        self._music_quiet("hold")  # quiet so he hears the rest

    def _warm_listening(self):
        """Load what the first listen needs before he says he's ready (2026-11-01: green, but the first "Hey BMO"
        didn't count). It used to load after the microphone came back on, so the start of a quick "Hey BMO" was lost."""
        started = time.monotonic()
        try:
            live = self._live_wake()
            if live is not None:
                live.reset()
                live.feed(bytes(2 * 4096), int(config.STT_SAMPLE_RATE), 2)  # silence: the watcher's own models load
                live.reset()
                live.source._load()
            rate = int(config.STT_SAMPLE_RATE)
            self._transcribe_local(sr.AudioData(bytes(2 * rate), rate, 2))  # Whisper's first run and its hotwords
        except Exception:
            logger.exception("Could not warm up listening; it will load when he first listens")
        logger.info("LATENCY listening warm-up {:.2f}s", time.monotonic() - started)

    def _live_wake(self):
        """The live "Hey BMO" watcher for the ear (systems/wakeword.LiveWake); a new one after "learn my voice"."""
        try:
            from systems.wakeword import LiveWake, detector
            source = detector(config)
        except Exception:
            logger.exception("Live wake watch unavailable")
            return None
        live = self._live_wake_watch
        if source is None:
            return None
        if live is None or live.source is not source:
            live = self._live_wake_watch = LiveWake(source, self._heard_wake)
        return live

    @staticmethod
    def _heard_announcement(heard):
        """A timer, reminder, alarm or alert the Supervisor is saying, heard by the microphone (hunt 2026-12-16)."""
        try:
            from systems import announcing
            if announcing.heard_own(heard):
                logger.info("VOICE heard the Supervisor's announcement ({} words); not a request", len(str(heard).split()))
                return True
        except Exception:
            logger.exception("Could not check for an announcement")
        return False

    def _weak_wake_request(self, request):
        """After "hey people", "he'd be more" or "it'd be most" alone: BMO's own commands, nothing for a brain."""
        request = self._as_said(request)
        if self._update_input_locked() or (self._game_or_video_open() and not self._watching_command(request)):
            return
        try:
            if not self._handle_local_command(request):
                logger.info("VOICE woken by everyday words, and not a command of BMO's: nothing done")
        except Exception:
            logger.exception("A request failed; BMO keeps listening")

    def _open_answer_followup(self):
        """After BMO has answered (speech has finished playing), one follow-up within a few seconds needs no
        "Hey BMO" (decided 2026-10-19: repeats without it were ignored)."""
        seconds = float(getattr(config, "VOICE_ANSWER_FOLLOWUP_SECONDS", 0) or 0)
        if seconds <= 0 or self.stop_event.is_set():
            return
        if self._game_or_video_open():
            return  # the game's or movie's own sound would count as the follow-up (live 2026-10-20)
        if self._music_playing():
            return  # so would a song's words (2026-11-17)
        if self._project_mode():
            return  # in the workbench speech always needs "Hey BMO"; typing never does (the owner's call, 2026-12-10)
        self.voice_gate.wake()
        # Never shorter than a window an offer already opened ("say detailed scan": 20 s).
        self.voice_gate.followup_armed_until = max(self.voice_gate.followup_armed_until, time.monotonic() + seconds)
        self._answer_followup_open = True

    @classmethod
    def _as_said(cls, request):
        """A spoken request without what Whisper left at its start ("So, play the radio." -> "play the radio.")."""
        text = cls._SAID_LEAD.sub("", str(request))
        text = re.sub(r"^sent (an?|the|my) ", r"set \1 ", text, flags=re.I)
        text = re.sub(r"^opened (?=\w)", "open ", text, flags=re.I)
        from systems.sound_alikes import whole_sentence  # Whisper's whole-sentence mishearings (2026-12-22)
        return whole_sentence(text) or text.strip() or str(request)

    def _calibrate_microphone(self, source):
        if config.AMBIENT_CALIBRATION_SECONDS <= 0:
            return
        logger.info("Calibrating microphone noise floor")
        self.rec.adjust_for_ambient_noise(
            source, duration=config.AMBIENT_CALIBRATION_SECONDS
        )
        # Keep soft initial wake words from being clipped after a noisy ambient
        # calibration. Extra background captures are harmless because the
        # deterministic wake gate discards them before they reach any model.
        self.rec.energy_threshold = min(
            float(self.rec.energy_threshold),
            float(getattr(config, "MIC_ENERGY_THRESHOLD_MAX", self.rec.energy_threshold)),
        )
        logger.info("Microphone energy threshold: {:.0f}", self.rec.energy_threshold)

    def _microphone_back(self, source, exc, tries: int = 5, wait: float = 1.0) -> bool:
        """The microphone opened again after its stream failed under him, PortAudio's error: Windows moved a USB
        microphone to another port ("Unanticipated host error"), and his face used to end with it (the Windows test,
        2026-12-25). False when it isn't that, or it won't open again: then he restarts as before."""
        code = getattr(exc, "errno", None)
        if not isinstance(code, int) or not -10000 <= code <= -9970 or self.stop_event.is_set():
            return False
        logger.warning("MIC stream failed ({}); opening the default microphone again", code)
        for attempt in range(1, tries + 1):
            if self.stop_event.wait(wait):
                return False
            try:
                reopen_microphone(source)
            except Exception:
                noted("hearing._microphone_back")
                continue
            self._mic_capture_suspended = False
            endpointer = getattr(self, "_endpointer", None)
            if endpointer is not None:
                endpointer.reset()
            logger.info("MIC opened again (try {})", attempt)
            return True
        return False

    def _microphone_stream(self, source):
        stream = getattr(source, "stream", None)
        raw = getattr(stream, "pyaudio_stream", None)
        if raw is None:
            raise RuntimeError("Microphone has no controllable PortAudio capture stream")
        return raw

    def _suspend_microphone_capture(self, source):
        """Physically suspend input; Whisper never processes audio during a reply."""
        if self._mic_capture_suspended:
            return
        raw = self._microphone_stream(source)
        raw.stop_stream()  # Pause the actual input device, not just the STT gate.
        self._mic_capture_suspended = True
        logger.debug("VOICE capture PAUSED; generation and playback cannot buffer new speech")

    def _resume_microphone_capture(self, source):
        if not self._mic_capture_suspended:
            return
        raw = self._microphone_stream(source)
        raw.start_stream()
        # A stopped PortAudio stream should drop its old data. Drain a bounded
        # number of any residual frames before the next fresh recording.
        discarded = 0
        for _ in range(16):
            available = int(raw.get_read_available())
            if available <= 0:
                break
            count = min(available, 4096)
            raw.read(count, exception_on_overflow=False)
            discarded += count
        self._mic_capture_suspended = False
        endpointer = getattr(self, "_endpointer", None)
        if endpointer is not None:
            endpointer.reset()
        logger.debug("VOICE capture RESUMED, discarded {} stale input frames", discarded)

    def listen(self, source, take_typed=False, show=True):
        """What was said next (None when nobody spoke in about a second). With take_typed, a message from the typing
        box comes back first, as a Typed string; only the main loop and yes/no questions take them. show=False: the
        face keeps what it shows (BMO listens while he tidies up the chat)."""
        if self._update_input_locked():
            self._suspend_microphone_capture(source)
            return None
        # Listening means the previous turn is over; a cancel never carries over.
        if self.cancel_turn_event is not None:
            self.cancel_turn_event.clear()
        if take_typed:
            typed = self._take_typed()
            if typed is not None:
                self._suspend_microphone_capture(source)  # as after a phrase: nothing buffers while he answers
                return typed
        try:
            self._resume_microphone_capture(source)
        except OSError as exc:
            if not self._microphone_back(source, exc):
                raise
        if show:
            self.state = State.LISTENING
        self._woken = False
        self._tracer().listen_started()
        listen_started = time.monotonic()
        waiting_for_answer = time.monotonic() < float(getattr(self, "_awaiting_answer_until", 0.0) or 0.0)
        self._last_capture_started = listen_started
        heard = False
        ducker = self._movie_ducker()  # the movie goes back up here, after BMO's answer
        try:
            endpointer = getattr(self, "_endpointer", None)
            if endpointer is not None:
                live = self._live_wake()
                if live is not None:
                    live.reset()
                feeds = [feed for feed in (ducker.feed if ducker is not None else None,
                                           live.feed if live is not None else None) if feed is not None]
                endpointer.on_audio = (lambda raw, rate, width: [feed(raw, rate, width) for feed in feeds]
                                       ) if feeds else None
                endpointer.on_speech_start = self._heard_speech_start
                endpointer.stop_waiting = (lambda: bool(self._typed_inbox())) if take_typed else None
                audio = endpointer.capture(source)
                if audio is None:
                    peak = float(endpointer.last_stats.get("peak_voice_prob", 0.0))
                    if peak >= 0.3:
                        # Possibly a quiet or clipped start; shows up when BMO
                        # seems not to have heard someone.
                        logger.debug("VOICE near miss: peak voice prob {:.2f} (a phrase starts at {:.2f})",
                                     peak, config.STT_VAD_START_THRESHOLD)
                    typed = self._take_typed() if take_typed else None
                    if typed is not None:
                        self._suspend_microphone_capture(source)
                    return typed
                stats = endpointer.last_stats
                logger.debug("VOICE phrase {:.2f}s, ended: {}, peak voice prob {:.2f}",
                             stats.get("phrase_seconds", 0.0), stats.get("end_reason"), stats.get("peak_voice_prob", 0.0))
            else:
                audio = self.rec.listen(
                    source,
                    timeout=config.LISTEN_TIMEOUT,
                    phrase_time_limit=config.PHRASE_TIME_LIMIT,
                )
            heard = True
        except sr.WaitTimeoutError:
            return None
        except OSError as exc:
            if self._microphone_back(source, exc):
                return None   # nothing heard this time; he listens again on the microphone opened anew
            raise
        finally:
            # Pause before Whisper inference starts. This also covers failed
            # transcription, rejected wakes, and model approval turns. When
            # nobody spoke, keep the stream running so the next check loses no
            # audio between 1-second listening cycles.
            if heard or self.stop_event.is_set():
                self._suspend_microphone_capture(source)

        captured_at = time.monotonic()
        self._tracer().heard("speech_end")
        try:
            text = self._transcribe_local(audio)
            text = self._recover_dropped_wake(audio, text, listen_started)
            text = self._wakeword_rescue(audio, text)
            self._tracer().heard("stt_done")
            if waiting_for_answer:
                self._tracer().approval(time.monotonic() - listen_started)  # the owner's time, not the machine's
            # Words only once they are a request to BMO ("Heard accepted speech"); room speech is not BMO's to
            # keep (audit 2026-10-24: 616 lines of it in a week's journal). Standby already logs only its size.
            logger.debug(
                "Speech timing: capture={:.2f}s stt={:.2f}s total={:.2f}s words={} wake={}",
                captured_at - listen_started,
                time.monotonic() - captured_at,
                time.monotonic() - listen_started,
                len(str(text or "").split()),
                bool(text) and self.voice_gate.has_wake_prefix(text),
            )
            return text
        except Exception:
            logger.exception("Local speech recognition failed")
            return None

    def _stt_hotwords(self):
        """'Bemo' plus installed file managers whose names Whisper can't spell (cached).

        Kept to file managers on purpose: an A/B with five brand names did not
        hear them better and made background noise hallucinate.
        """
        if getattr(self, "_stt_hotword_text", None) is None:
            words = str(getattr(config, "STT_HOTWORDS", "") or "").split()
            self._stt_app_hotwords = set()
            if str(getattr(config, "STT_APP_HOTWORDS", "") or "").strip().lower() == "auto" and self.stt is not None:
                try:
                    catalog, _probe = self._app_tools()
                    tokenizer = self.stt.hf_tokenizer
                    for entry in catalog.entries() if catalog else []:
                        name = spoken_app_name(entry)
                        if ("file manager" in (entry.generic_name or "").lower() and len(name.split()) == 1
                                and len(tokenizer.encode(" " + name, add_special_tokens=False).ids) >= 3
                                and name not in words):
                            words.append(name)
                            self._stt_app_hotwords.add(name.lower())
                except Exception:
                    logger.exception("Could not add app names to the STT hotwords; using the configured ones")
            elif str(getattr(config, "STT_APP_HOTWORDS", "") or "").strip().lower() not in ("", "auto"):
                extra = str(config.STT_APP_HOTWORDS).split()
                words += extra
                self._stt_app_hotwords = {w.lower() for w in extra}
            self._stt_hotword_text = " ".join(words[:4])
            logger.info("STT hotwords: {!r}", self._stt_hotword_text)
        return self._stt_hotword_text

    def _transcribe_local(self, audio, *, head_seconds=None):
        """Transcribe SpeechRecognition AudioData with faster-whisper locally.

        head_seconds transcribes only the start of the capture (wake re-check).
        """
        raw = audio.get_raw_data(
            convert_rate=config.STT_SAMPLE_RATE,
            convert_width=2,
        )
        if head_seconds:
            raw = raw[: int(float(head_seconds) * config.STT_SAMPLE_RATE) * 2]
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            return None
        audio_seconds = samples.size / float(config.STT_SAMPLE_RATE)

        transcribe_kwargs = dict(
            language=config.STT_LANGUAGE,
            beam_size=config.STT_BEAM_SIZE,
            temperature=0.0,
            initial_prompt=getattr(config, "STT_INITIAL_PROMPT", None),
            vad_filter=bool(getattr(config, "STT_VAD_FILTER", False)),
            vad_parameters=(
                {"min_silence_duration_ms": config.STT_MIN_SILENCE_MS}
                if bool(getattr(config, "STT_VAD_FILTER", False))
                else None
            ),
            condition_on_previous_text=False,
            # Bound decoding to what this much audio could contain, so a
            # repetition loop ends early instead of filling 448 tokens.
            max_new_tokens=int(min(
                config.STT_MAX_NEW_TOKENS_CAP,
                32 + audio_seconds * config.STT_MAX_TOKENS_PER_AUDIO_SECOND,
            )),
        )
        hotwords = self._stt_hotwords()
        if hotwords:
            transcribe_kwargs["hotwords"] = hotwords
        # One at a time: a memo writes its phrases down on a thread of its own while "are you done?" is heard here.
        with self.__dict__.setdefault("_stt_lock", threading.Lock()):
            try:
                segments, _ = self.stt.transcribe(samples, **transcribe_kwargs)
            except TypeError as exc:
                # Older faster-whisper builds may not expose hotwords. Preserve the
                # rest of the wake improvements instead of breaking STT startup.
                if "hotwords" not in str(exc):
                    raise
                transcribe_kwargs.pop("hotwords", None)
                segments, _ = self.stt.transcribe(samples, **transcribe_kwargs)
            segments = list(segments)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        if not text:
            return None
        max_ratio = max((float(getattr(s, "compression_ratio", 0.0) or 0.0) for s in segments), default=0.0)
        reason = None
        extra = set(getattr(self, "_stt_app_hotwords", ()))
        echo = self._hint_echo(text, extra)
        if echo is not None:
            # Whisper wrote its own hint over a movie: "Bemo Thun", "Bemo Thunar you find the valley in danger"
            # (live 2026-11-28, four false wakes in one film). Nobody says "Bemo Thunar": it isn't a wake.
            logger.warning("STT dropped the hotword hint Whisper wrote at the start ({} words left)", len(echo.split()))
            if not echo:
                return None
            text = echo
        heard = re.findall(r"[a-z]+", text.lower())
        if config.STT_FILTER_REPETITION_LOOPS and is_runaway_repetition(text):
            reason = "repetition loop"
        elif extra and heard and set(heard) <= {w.lower() for w in hotwords.split()} and set(heard) & extra:
            # On noise Whisper can echo its own hint ("Bemo Thunar", A/B 2026-10-18).
            reason = "only the hotword hint"
        elif implausible_speech_rate(text, audio_seconds, max_words_per_second=config.STT_MAX_WORDS_PER_SECOND):
            reason = "too many words for the audio length"
        elif max_ratio > float(config.STT_MAX_COMPRESSION_RATIO):
            reason = "Whisper compression ratio too high"
        if reason:
            logger.warning(
                "STT rejected ({}): audio={:.2f}s words={} compression={:.2f}",
                reason, audio_seconds, len(text.split()), max_ratio,
            )
            self._save_rejected_stt_audio(raw, reason)
            if VoiceSessionGate._is_wake_residue(text):
                # Only Bemo's name, however garbled or repeated: someone is
                # calling him. A bare wake is always safe; it never reaches a model.
                logger.info("STT rejected text was only wake names; treating it as one wake")
                return config.CANONICAL_WAKE_PHRASE
            return None
        return text

    @staticmethod
    def _hint_echo(text, app_hotwords):
        """What's left when `text` starts with Whisper echoing its hint (BMO's name, then the start of an app hotword
        such as "Thun" for Thunar); None when it doesn't."""
        names = [w.lower() for w in app_hotwords if len(w) >= 4]
        if not names:
            return None
        starts = "|".join(re.escape(name[:4]) + r"\w*" for name in names)
        found = re.match(rf"^\W*(?:hey\W+)?(?:bemo|beemo|bmo)\W+(?:{starts})\b\W*", text, re.IGNORECASE)
        return text[found.end():].strip() if found else None

    def _recover_dropped_wake(self, audio, text, started):
        """Whisper sometimes drops a leading "Hey BMO" from a long recording.

        Live test 2026-10-18: "Hey BMO, I'm thinking about building a shelf..."
        (14 s) came back without the name, three times. If the full text has no
        wake and no follow-up is armed, re-transcribe only the first seconds;
        a short clip keeps the name. Only a real wake heard there is accepted.
        """
        seconds = float(getattr(config, "STT_WAKE_HEAD_SECONDS", 0) or 0)
        if not text or seconds <= 0 or self.voice_gate.has_wake_prefix(text):
            return text
        duration = len(audio.get_raw_data(convert_rate=config.STT_SAMPLE_RATE, convert_width=2)) / 2 / config.STT_SAMPLE_RATE
        armed_until = self.voice_gate.followup_armed_until
        if armed_until and armed_until >= started:
            return text
        if duration < seconds + 1.0:
            # Short commands too ("Hey BMO, detailed scan" came back as "Detailed scan." three times,
            # live 2026-10-19): the first ~1.5 s holds the name; an extra ~0.3 s of transcription.
            if duration < 1.6:
                return text
            seconds = min(1.6, duration - 0.4)
        head = self._transcribe_local(audio, head_seconds=seconds)
        if head and self.voice_gate.has_wake_prefix(head):
            logger.info("STT recovered a wake word Whisper dropped from a {:.1f}s capture (head={!r})", duration, head[:40])
            return f"{config.CANONICAL_WAKE_PHRASE}, {text}"
        return text

    def _wakeword_rescue(self, audio, text):
        """BMO's own detector heard "Hey BMO" where Whisper's text has no wake: transcribe only what came
        after it, so the command arrives clean ("Pidmino switch to main" -> "Hey BMO, switch to main")."""
        if text and self.voice_gate.has_wake_prefix(text):
            return text
        from systems.wakeword import detector
        found = detector(config)
        if found is None:
            return text
        raw = audio.get_raw_data(convert_rate=config.STT_SAMPLE_RATE, convert_width=2)
        try:
            hit = found.heard(raw)
        except Exception:
            logger.exception("Wake-word detector failed; using Whisper only")
            return text
        if hit is None:
            return text
        # 0.3 s before the detector's crossing gave the cleanest commands on the owner's recordings.
        rest = raw[max(0, hit.end_sample - int(0.3 * config.STT_SAMPLE_RATE)) * 2:]
        command = ""
        if len(rest) >= int(0.4 * config.STT_SAMPLE_RATE) * 2:
            command = (self._transcribe_local(sr.AudioData(rest, config.STT_SAMPLE_RATE, 2)) or "").strip()
        logger.info("WAKEWORD heard Hey BMO (score {:.2f}); Whisper had {} words; command {!r}", hit.score,
                    len(str(text or "").split()), command)
        return f"{config.CANONICAL_WAKE_PHRASE}, {command}" if command else config.CANONICAL_WAKE_PHRASE

    def _save_rejected_stt_audio(self, raw_pcm16, reason):
        """Keep a few rejected captures locally so hallucination causes can be studied."""
        keep = int(getattr(config, "STT_SAVE_REJECTED_AUDIO", 0) or 0)
        if keep <= 0:
            return
        try:
            import wave
            folder = Path(config.STT_REJECTED_AUDIO_DIR)
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            slug = re.sub(r"[^a-z]+", "-", reason.lower()).strip("-")
            with wave.open(str(folder / f"{stamp}-{slug}.wav"), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(int(config.STT_SAMPLE_RATE))
                handle.writeframes(raw_pcm16)
            for old in sorted(folder.glob("*.wav"))[:-keep]:
                old.unlink(missing_ok=True)
        except Exception:
            logger.exception("Could not save rejected STT audio")

    def _didnt_catch_switch(self, command):
        """A switch command for a brain that nothing understood gets "I didn't catch that" (decided
        2026-10-19), not Main, which plays along without switching."""
        from systems.voice_intents import looks_like_switch
        names = {self._normalize_command_text(str(alias)) for name, profile in config.MODEL_PROFILES.items()
                 for alias in (name, *profile.get("aliases", ()))}
        if not looks_like_switch(command, names):
            return False
        response = "I didn't catch that. Say, for example, switch to coding, or switch to main."
        self.state = State.RESPONDING
        self.speak(response)
        self._archive_local_exchange(command, response)
        logger.info("VOICE didn't catch a switch command: {!r}", command)
        return True

    def _capture_phrase(self, source, stop_waiting=None):
        """One spoken phrase as audio, not written down (None after about a second of nobody speaking), with the
        microphone left running so the next phrase is heard from its first word."""
        self._resume_microphone_capture(source)
        self.state = State.LISTENING
        endpointer = getattr(self, "_endpointer", None)
        if endpointer is None:
            try:
                return self.rec.listen(source, timeout=config.LISTEN_TIMEOUT, phrase_time_limit=config.PHRASE_TIME_LIMIT)
            except sr.WaitTimeoutError:
                return None
        endpointer.on_audio = endpointer.on_speech_start = None
        endpointer.stop_waiting = stop_waiting
        return endpointer.capture(source)
