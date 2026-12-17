"""Deterministic guard for obvious repeated-word Whisper hallucinations.

The guard deliberately avoids audio-energy heuristics: short real wake phrases
and quiet speech must still be accepted. It only rejects textual repetition
patterns that are overwhelmingly unlikely to be deliberate commands.
"""
from __future__ import annotations

from collections import Counter
import re

_COMMON_WHISPER_LOOP_WORDS = {
    "okay", "ok", "thanks", "thank", "bye", "hello", "yeah", "yes",
}


def is_runaway_repetition(text: str) -> bool:
    """Reject obvious one-word/phrase loops without blocking normal repetition."""
    words = re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", str(text or "").lower())
    n = len(words)
    if not n:
        return False

    counts = Counter(words)
    top_word, top_count = counts.most_common(1)[0]

    # The exact failure observed on the target machine is Whisper emitting
    # 'Okay. Okay. Okay...' in silence. Catch even short versions of that loop.
    if n >= 3 and len(counts) == 1 and top_word in _COMMON_WHISPER_LOOP_WORDS:
        return True

    # General one-word runaway loops need stronger evidence so normal speech
    # such as 'no no no, don't do that' remains valid.
    if n >= 6 and top_count >= 6 and top_count / n >= 0.75:
        return True

    # Whisper can repeat multi-word phrases too (e.g. 'Thank you very much').
    # Three identical consecutive phrases covering >=90% is enough evidence.
    # Include longer phrases too; v1.28.5 observed Whisper looping the seven-word
    # sentence "The name Bemo is pronounced Bee-mo" from its old initial prompt.
    for width in range(2, 13):
        if n < width * 3:
            continue
        repeated = 0
        first = words[:width]
        for i in range(0, n - width + 1, width):
            if words[i : i + width] != first:
                break
            repeated += width
        if repeated >= 3 * width and repeated / n >= 0.90:
            return True

    # v1.28.7 live failure: a 1.95 s capture became 140 words of
    # 'Beemo Hey BMO Bemo Hey BMO ...'. The loop started off-phase and changed
    # period mid-stream, so the index-0 check above missed it. Long transcripts
    # built from a handful of distinct words are never real commands.
    if n >= 16 and len(counts) / n <= 0.20:
        return True

    # Phase-independent loop: any n-gram repeated back-to-back that covers
    # most of the transcript, wherever it starts.
    for width in range(1, 13):
        if n < width * 4:
            break
        best = 0
        for start in range(width):
            run = width
            for i in range(start + width, n - width + 1, width):
                if words[i : i + width] == words[i - width : i]:
                    run += width
                    best = max(best, run)
                else:
                    run = width
        if n >= 8 and best >= max(4 * width, 6) and best / n >= 0.60:
            return True
    return False


def implausible_speech_rate(text: str, audio_seconds: float, *, max_words_per_second: float = 6.0, min_words: int = 10) -> bool:
    """True when the transcript has far more words than the audio could hold.

    Fast human speech is about 4 words/s. The v1.28.7 hallucination was 72
    words/s. Short phrases are exempt so 'Hey BMO, yes' in half a second passes.
    """
    words = re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", str(text or "").lower())
    if len(words) < int(min_words):
        return False
    return len(words) / max(float(audio_seconds or 0.0), 0.5) > float(max_words_per_second)


def output_is_looping(text: str, *, window_words: int = 80) -> bool:
    """True when the newest model output is one phrase repeated over and over.

    v1.28.7 Coding spent 99 s copying a hallucinated 'Hey BMO Bemo ...' loop
    into a tool call. Real prose and code use far more distinct words than a
    loop, so only the most recent window is checked.
    """
    words = re.findall(r"[a-z0-9_]+", str(text or "").lower())[-int(window_words):]
    if len(words) < int(window_words):
        return False
    return len(set(words)) / len(words) <= 0.12


class ThinkingWatch:
    """Watches a brain's hidden thinking as it streams and says when it's going round in circles (the owner, 2026-12-15:
    catch loops, never cap reasoning). Each piece is looked at once, so it costs the same however long the thinking
    runs (it used to re-read all of it every 64 pieces).

    Two signs: one phrase over and over (under 5% distinct words in the last 400), or the same passage again and again
    (at least half of the last 20 to 60 finished sentences seen before among them). A sentence repeated now and then
    over a long think is fine."""

    WORDS, DISTINCT = 400, 0.05
    SENTENCES, MIN_SENTENCES, REPEATED = 60, 20, 0.5
    MIN_CHARS = 3000

    def __init__(self):
        from collections import Counter, deque
        self.chars = 0
        self._partial_word = ""
        self._partial_sentence = ""
        self._words = deque()
        self._word_counts = Counter()
        self._sentences = deque()
        self._sentence_counts = Counter()
        self._repeats = 0  # sentences in the window that appeared earlier in it

    def _add_word(self, word):
        self._words.append(word)
        self._word_counts[word] += 1
        if len(self._words) > self.WORDS:
            old = self._words.popleft()
            self._word_counts[old] -= 1
            if not self._word_counts[old]:
                del self._word_counts[old]

    def _add_sentence(self, sentence):
        key = " ".join(sentence.lower().split())  # numbers kept: "Step 1 ... Step 2 ..." is a plan moving on
        if len(key) < 25:
            return
        if self._sentence_counts[key]:
            self._repeats += 1
        self._sentence_counts[key] += 1
        self._sentences.append((key, self._sentence_counts[key] > 1))
        if len(self._sentences) > self.SENTENCES:
            old, was_repeat = self._sentences.popleft()
            self._sentence_counts[old] -= 1
            if not self._sentence_counts[old]:
                del self._sentence_counts[old]
            if was_repeat:
                self._repeats -= 1

    def feed(self, piece: str) -> bool:
        """Take the next piece of thinking; True once it's looping."""
        piece = str(piece or "")
        self.chars += len(piece)
        text = self._partial_word + piece.lower()
        words = re.findall(r"[a-z0-9_]+|[^a-z0-9_]", text)
        self._partial_word = words.pop() if words and re.fullmatch(r"[a-z0-9_]+", words[-1]) else ""
        for word in words:
            if re.fullmatch(r"[a-z0-9_]+", word):
                self._add_word(word)
        sentences = re.split(r"(?<=[.!?\n])", self._partial_sentence + piece)
        self._partial_sentence = sentences.pop() if sentences else ""
        for sentence in sentences:
            self._add_sentence(sentence)
        return self.looping()

    def numbers(self) -> str:
        """How it stands, in numbers only, for the log (the thinking itself is never logged)."""
        distinct = len(self._word_counts) / len(self._words) if self._words else 1.0
        return f"{distinct:.2f} distinct words, {self._repeats} of {len(self._sentences)} sentences repeated"

    def looping(self) -> bool:
        if self.chars < self.MIN_CHARS:
            return False
        if len(self._words) >= self.WORDS and len(self._word_counts) / len(self._words) <= self.DISTINCT:
            return True
        return (len(self._sentences) >= self.MIN_SENTENCES
                and self._repeats >= self.REPEATED * len(self._sentences))


def thinking_is_looping(text: str) -> bool:
    """The same judgement on a whole piece of thinking at once (for tests and checks)."""
    watch = ThinkingWatch()
    looping = False
    for start in range(0, len(str(text or "")), 200):
        looping = watch.feed(str(text)[start:start + 200]) or looping
    return looping
