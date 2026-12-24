"""What BMO remembers: personal facts, notes, memos and the chat's history: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import ollama
import re
import threading
from loguru import logger
from pathlib import Path
from systems.context_policy import compact_history
from systems.chat import State


class MemoryPart:
    def _personal_notes(self):
        from systems.personal_memory import PersonalNotes
        return PersonalNotes(config.PERSONAL_NOTES_PATH, creator=getattr(config, "BMO_CREATOR", ""))

    def _handle_personal_memory(self, command):
        """General memory (2026-10-24): BMO saves, reads back and forgets the owner's own words himself."""
        from systems import personal_memory
        asked = personal_memory.parse(command)
        if asked is None:
            return False
        notes = self._personal_notes()
        action = asked["action"]
        logger.info("MEMORY {} ({} notes before)", action, len(notes.notes()))
        if action == "creator":
            return self._say_local(command, f"{notes.creator or 'Tech Wizard'} made me, right here on this computer.")
        if action == "name":
            known = notes.name()
            notes.set_name(asked["name"])
            if known.lower() == asked["name"].lower():
                return self._say_local(command, f"I know, {asked['name']}! I won't forget.")
            return self._say_local(command, f"Nice to meet you, {asked['name']}! I'll remember that.")
        if action == "ask_name":
            known = notes.name()
            return self._say_local(command, f"You're {known}!" if known else
                                   "I don't know your name yet. Say, Hey BMO, my name is, and then your name.")
        if action == "forget_name":
            known = notes.name()
            notes.set_name(None)
            return self._say_local(command, "Okay, I forgot your name." if known else "I didn't know your name anyway.")
        if action == "add":
            note = notes.add(asked["note"])
            return self._say_local(command, f"Got it. I'll remember that {personal_memory.second_person(note['text'])}.")
        if action == "list":
            return self._say_local(command, personal_memory.spoken_list(notes.notes()))
        if action == "forget":
            gone = notes.forget(asked["what"])
            if gone is None:
                return self._say_local(command, "I couldn't find that in what I remember. Say, Hey BMO, what do you "
                                                "remember about me, to hear it all.")
            return self._say_local(command, f"Okay, I forgot that {personal_memory.second_person(gone['text'])}.")
        count = len(notes.notes())
        if not count:
            return self._say_local(command, "There's nothing to forget; you haven't asked me to remember anything.")
        if not self._confirm_by_voice(f"Forget all {count} things you asked me to remember? Say yes or no.",
                                      tag="FORGET_ALL", target="notes"):
            return self._say_local(command, "Okay, I'll keep them.")
        notes.forget_all()
        return self._say_local(command, "Done. I forgot everything you asked me to remember.")

    def _record_message(self, role, content):
        """Persist the full message immediately, keep only a bounded RAM copy. Chat mode (no project) keeps it for this
        session only (the owner's call, 2026-12-10): it's gone when BMO sleeps or shuts down, unless moved into a
        project ("move this chat into a project")."""
        project_slug = self._project_for_message(role, content)
        if project_slug or getattr(config, "CHAT_MODE_KEEPS", True):
            project_id = self._project_chat_scope(project_slug)["project_id"] if project_slug else None
            message_id = self.memory_store.add_message(
                session_id=self.session_id,
                role=role,
                content=content,
                project_slug=project_slug,
                project_id=project_id,
                model_profile=self.active_profile_name,
                model_name=self.active_model,
            )
        else:
            self._session_only_id = int(getattr(self, "_session_only_id", 0)) - 1  # ids of its own, never the store's
            message_id = self._session_only_id
        if message_id:
            prompt_content = str(content)
            project_mode = self._project_mode()
            if project_mode and role == "assistant":
                from systems.compaction import tidy_text
                prompt_content = tidy_text(prompt_content, named_only=True, saved=self._code_saved_check())
            limit = int(config.PROJECT_MESSAGE_CHAR_LIMIT if project_mode else config.RECENT_MESSAGE_CHAR_LIMIT)
            if role == "user":
                # A program pasted into the typing box stays whole for the next turns too, as far as the brain's room
                # allows (2026-12-13: after its first answer, the brain saw only its start and end), on his face too.
                from systems.typing_box import MAX_CHARS
                limit = max(limit, MAX_CHARS)
            if len(prompt_content) > limit and message_id < 0:
                # Chat mode keeps no archive: the whole of it stays here, for a move into a project (review
                # 2026-12-12: the end of a long reply was lost when the chat became a project).
                self.__dict__.setdefault("_session_full", {})[message_id] = str(content)
            if len(prompt_content) > limit:
                # The start and the end (2026-12-13): a long answer's conclusion comes last, and it's what the next
                # turn needs; the middle is in the archive.
                tail = limit * 2 // 5
                # Said as it is: the brain can't read BMO's archive (2026-12-13).
                prompt_content = (
                    prompt_content[:limit - tail]
                    + f"\n[... {len(prompt_content) - limit:,} characters from the middle were left out here ...]\n"
                    + prompt_content[-tail:]
                )
            self.chat_history.append({"role": role, "content": prompt_content})
            self.chat_history_ids.append(int(message_id))
            # Keep the cache prefix append-only across most turns, then
            # compact in whole batches. Never drop one oldest turn per reply.
            # Outside project mode (auto-compact keeps that chat), trim after an answer when the next exchange would
            # overflow, down to HISTORY_TRIM_TO, and read the new prompt while the owner is quiet: the turn after a
            # trim waited for the brain to read the whole chat again (logs since Oct 15: median 9.1 s, others 0.9 s).
            # On ik_llama.cpp chat mode isn't trimmed ahead: when it's full BMO asks first (_offer_move_or_compact).
            ahead = role == "assistant" and not self._project_mode() and not config.ENGINE_READY
            room, most = self._chat_room(), self._chat_max_messages()
            # Where the brain's count decides (project mode, and chat mode on ik_llama.cpp), no message is ever dropped
            # for its characters: the tidy-ups at each brain's limit in tokens keep the chat in bounds (the owner's
            # call, 2026-12-10).
            counted = self._counted_by_tokens()
            removed = compact_history(
                self.chat_history,
                max_messages=most - (2 if ahead else 0),
                char_budget=(10 ** 12 if counted else int(room * (config.HISTORY_TRIM_AHEAD if ahead else 1.0))),
                batch=config.HISTORY_COMPACTION_BATCH,
                to_messages=int(most * config.HISTORY_TRIM_TO),
                to_chars=int(room * config.HISTORY_TRIM_TO),
            )
            if removed:
                del self.chat_history_ids[:removed]
                logger.info("CONTEXT compacted {} older active-session messages; archive preserved", removed)
                if ahead:
                    self._warm_runtime_prompt(background=True)
            with self._visual_lock:
                self._display_log.append({"role": str(role), "content": str(content)})
                self._display_log = self._display_log[-10:]
                if str(role) == "user":
                    # Said and now kept: the live copy goes (2026-12-09: two requests in one breath, or a message
                    # with files, are kept differently from how they were heard, and showed twice in project mode).
                    self._live_user_text = ""
                if str(role) == "assistant":
                    self._live_assistant_text = ""
            if project_slug:
                self._refresh_project_page()
        return message_id

    def _handle_fact_question(self, command):
        """"List the measurements over 20 volts", "what changed this week": from the open project's facts."""
        if not self._project_mode() or not self.project_manager.active_slug:
            return False
        from systems import fact_query
        said = self._heard(command)
        query = fact_query.parse(said)
        if query is None:
            return False
        if query.get("kind") == "changed" and not query.get("when") and not fact_query._about_words(query):
            return False  # a bare "what changed" is about the files (2026-12-15: it said "No changes match that")
        self._sync_file_fields(self.project_manager.active_slug)
        facts = self.project_manager.project_facts(self.project_manager.active_slug, include_superseded=True)
        if not fact_query.names_a_fact(facts, query):
            return False  # "show me the history of the Roman Empire": nothing here is about that
        return self._say_local(command, fact_query.answer(facts, said))

    @classmethod
    def _is_memo_end(cls, text):
        return bool(cls._MEMO_END.match(cls._heard(cls._MEMO_WAKE.sub("", str(text or "")))))

    def _handle_memo(self, command):
        """"Take a memo" (2026-12-12): everything said until "end memo", or a
        long quiet, transcribed here as it comes, and saved as a note in the open project (memos/), else BMO's own."""
        said = self._heard(command)
        if not self._MEMO_START.match(said):
            return False
        source = self._active_microphone
        if source is None:
            return self._say_local(command, "I can't hear a microphone, so I can't take a memo.")
        self.state = State.RESPONDING
        loaded = {}
        loader = threading.Thread(target=lambda: loaded.update(model=self._memo_whisper()), daemon=True)
        loader.start()  # while he says go ahead
        self.speak("Go ahead.")  # the owner's wording (12-12): "end memo", Esc or a 3 s quiet end it
        loader.join()
        usual = getattr(self, "stt", None)
        if loaded.get("model") is not None:
            self.stt = loaded["model"]
        try:
            pieces = self._take_memo(source)
        finally:
            self.stt = usual  # commands are heard with the usual model again; the memo one is let go
            if loaded.pop("model", None) is not None:
                self._give_back_memory()
        words = self._memo_join(pieces)
        if not words:
            return self._say_local(command, "I didn't hear anything, so there's no memo.")
        from datetime import datetime
        stamp = datetime.now()
        pm = self.project_manager
        folder = (pm.active_workspace if pm.active_slug else Path(config.DATA_ROOT)) / "memos"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{stamp.strftime('%Y-%m-%d-%H%M%S')}.md"
        number = 2
        while path.exists():  # two memos a second apart never overwrite each other (review 2026-12-12)
            path = folder / f"{stamp.strftime('%Y-%m-%d-%H%M%S')}-{number}.md"
            number += 1
        from systems.projects import _atomic_write_text
        _atomic_write_text(path, f"# Memo, {stamp.strftime('%B %d, %Y, %I:%M %p')}\n\n{words}\n")
        if pm.active_slug:
            pm.index_project(pm.active_slug, now=True)
        where = f"in {(pm.active_metadata() or {}).get('name', 'the project')}'s memos" if pm.active_slug else "in my memos"
        logger.info("MEMO saved: {} words", len(words.split()))  # its words stay out of the log
        count = len(words.split())
        return self._say_local(command, f"Saved your memo, {count} word{'s' if count != 1 else ''}, {where}.")

    @staticmethod
    def _memo_join(pieces):
        """The phrases as one text, with the full stop Whisper leaves off a phrase that ends a sentence (live 12-12:
        "…Tuesday the 16th Order a 40 amp breaker…"): one goes in when the next phrase starts with a capital, as a new
        sentence does, and at the end. "…breaker" then "and 25 feet…" is one sentence; "I" could be either, so not then."""
        pieces = [str(piece).strip() for piece in pieces if str(piece).strip()]
        out = []
        for index, piece in enumerate(pieces):
            following = pieces[index + 1] if index + 1 < len(pieces) else None
            ends_sentence = following is None or (following[0].isupper() and not re.match(r"I\b", following))
            if ends_sentence and piece[-1] not in ".!?,;:":
                piece += "."
            out.append(piece)
        return " ".join(out)

    def _memo_words(self, text):
        """(the words for the memo, whether it ends here). "Hey BMO" is never the memo's, and "end memo" ends it at the
        end of a phrase too: "and 25 feet of line set. End memo." came as one phrase (live 2026-12-12)."""
        text = self._MEMO_WAKE.sub("", str(text or "").strip()).strip()
        if not text:
            return "", False
        if self._is_memo_end(text):
            return "", True
        sentences = re.split(r"(?<=[.!?])\s+", text)
        if len(sentences) > 1 and self._is_memo_end(sentences[-1]):
            return " ".join(sentences[:-1]).strip(), True
        trailing = self._MEMO_END_TRAILING.search(text)
        if trailing:
            words = text[:trailing.start()].rstrip(" ,")
            if len(words.split()) <= 3:
                return "", True  # "Hate the moe, end the moe": a misheard "Hey BMO" or an "okay", not the memo's
            return (words + "." if words[-1] not in ".!?" else words), True
        return text, False

    @staticmethod
    def _give_back_memory():
        """After the memo model goes: without this the process keeps about 550 MB of it (measured 2026-12-12; 30-65 MB
        left with it). glibc only; elsewhere nothing happens."""
        import ctypes
        import gc
        gc.collect()
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except (OSError, AttributeError):
            pass

    @staticmethod
    def _memo_whisper():
        """config.MEMO_STT_MODEL if it's on this computer (never downloaded here), else None: the usual model."""
        name = str(getattr(config, "MEMO_STT_MODEL", "") or "").strip()
        if not name or name == config.STT_MODEL:
            return None
        try:
            from faster_whisper import WhisperModel
            return WhisperModel(name, device=config.STT_DEVICE, compute_type=config.STT_COMPUTE_TYPE,
                                cpu_threads=config.STT_CPU_THREADS, num_workers=1, local_files_only=True)
        except Exception as exc:
            logger.info("MEMO Whisper {} isn't on this computer ({}); using {}", name, type(exc).__name__, config.STT_MODEL)
            return None

    def _notes_through(self):
        self._running_notes()  # the open project's, loaded if they aren't yet
        return int((getattr(self, "_notes", None) or {}).get("through") or 0)

    # --- Auto-compact for project chats (2026-12-09, systems/compaction.py) ---------------------------------------
    def _load_running_notes(self, slug):
        from systems import compaction
        folder = self.project_manager.project_dir(slug) if slug else None
        text, through = compaction.load_notes(folder) if folder else ("", 0)
        self._notes = {"slug": slug, "text": text, "through": through}

    def _running_notes(self):
        """The open project's running notes, or "". In chat mode, that chat's own (kept until BMO sleeps)."""
        if not self.project_manager.active_slug:
            return str(getattr(self, "_chat_notes", "") or "")
        notes = getattr(self, "_notes", None)
        if not notes or notes.get("slug") != self.project_manager.active_slug:
            self._load_running_notes(self.project_manager.active_slug)
        return self._notes["text"]

    def _history_guard(self):
        lock = self._history_lock
        if lock is None:
            lock = self._history_lock = threading.RLock()
        return lock

    def _summarize_old_history_if_needed(self):
        """Advance the compact summary in small batches; never delete raw history."""
        if not self.chat_history_ids:
            return
        # Recent messages stay verbatim in RAM. Only messages older than that
        # window are eligible to roll into the compact summary.
        before_id = int(self.chat_history_ids[0]) - 1
        if before_id <= self.conversation_summary_cursor:
            return
        batch = self.memory_store.messages_after(
            self.conversation_summary_cursor,
            limit=config.SUMMARY_ARCHIVE_BATCH_MESSAGES,
            before_id=before_id,
        )
        if len(batch) < config.SUMMARY_ARCHIVE_BATCH_MESSAGES:
            return

        transcript = "\n".join(
            f"{message['role']}: {message['content']}" for message in batch
        )
        summary_prompt = (
            f"Existing memory:\n{self.conversation_summary or '(none)'}\n\n"
            f"Next archived conversation batch:\n{transcript}\n\n"
            "Update the durable long-term memory without an arbitrary word limit. Keep it compact by "
            "deduplicating, not by dropping still-useful facts. Prefer structured headings for durable "
            "preferences, ongoing projects, decisions, unresolved tasks, and important context. Preserve "
            "earlier important memory unless it is explicitly superseded. Do not invent anything."
        )
        try:
            response = ollama.chat(
                model=self.active_model,
                stream=False,
                messages=[
                    {"role": "system", "content": "Create compact factual long-term memory."},
                    {"role": "user", "content": summary_prompt},
                ],
                options=self._ollama_options(summary=True),
                keep_alive=self._keep_alive(),
                **self._think_switch(),
            )
            summary = self._response_content(response).strip()
            if summary:
                cursor = int(batch[-1]["id"])
                self.memory_store.set_conversation_summary(summary, cursor)
                self.conversation_summary = summary
                self.conversation_summary_cursor = cursor
        except Exception:
            logger.exception("Could not update persistent conversation summary")

    def _update_project_memory_if_needed(self):
        slug = self.project_manager.active_slug
        if not slug:
            return
        cursor = self.project_manager.project_summary_cursor(slug)
        batch = self.memory_store.messages_after(
            cursor,
            limit=config.PROJECT_SUMMARY_BATCH_MESSAGES,
            project_slug=slug,
            **self._project_chat_scope(slug),
        )
        if len(batch) < config.PROJECT_SUMMARY_BATCH_MESSAGES:
            return

        existing = self.project_manager.project_memory(slug).strip()
        current_facts = self.project_manager.current_facts_text(slug).strip()
        transcript = "\n".join(
            f"{message['role']}: {message['content']}" for message in batch
        )
        prompt = (
            f"Existing project memory:\n{existing or '(none)'}\n\n"
            f"Authoritative current fact ledger:\n{current_facts or '(none)'}\n\n"
            f"New project-linked conversation:\n{transcript}\n\n"
            "Rewrite the durable project memory with these exact top-level sections: Current State; Locked "
            "Decisions; Requirements and Constraints; Known Issues; Important Files and Assets; Pending Work; "
            "Historical / Superseded. There is no small word limit: preserve useful durable detail and "
            "deduplicate instead of truncating. Current facts override conflicting older conversation. Move "
            "outdated decisions/state into Historical / Superseded rather than leaving them in current sections. "
            "Drop chit-chat and temporary speculation. Do not invent anything."
        )
        try:
            response = ollama.chat(
                model=self.active_model,
                stream=False,
                messages=[
                    {"role": "system", "content": "Maintain structured factual project memory with explicit current vs superseded state."},
                    {"role": "user", "content": prompt},
                ],
                options=self._ollama_options(summary=True),
                keep_alive=self._keep_alive(),
                **self._think_switch(),
            )
            memory = self._response_content(response).strip()
            if memory:
                metadata = self.project_manager.active_metadata() or {}
                name = metadata.get("name", slug)
                self.project_manager.set_project_memory(
                    f"# Project Memory: {name}\n\n{memory}\n", slug
                )
                self.project_manager.set_project_summary_cursor(int(batch[-1]["id"]), slug)
        except Exception:
            logger.exception("Could not update persistent project memory")
