"""A little feeling in BMO's voice (2026-12-22, the owner: the brains' words have feeling, but the voice says them all
the same way). Each line BMO speaks gets a mood from its own words and punctuation; Piper then says it a little
faster and livelier (excited, happy) or slower and steadier (sad), and with "pitch" a little higher or lower too.

Off unless config.VOICE_MOOD (BEMO_VOICE_MOOD) is "pace" or "pitch": samples of both are in
BMO-dev-notes/voice-samples for the owner to hear first. The pitch moves without the length changing: the line is
spoken slower by the same amount, then played back faster.
"""
from __future__ import annotations

import re

import numpy as np

# mood: (length_scale, noise_scale, noise_w_scale, pitch); None keeps the voice's own setting
MOODS = {"excited": (0.88, 0.80, 0.95, 1.10), "happy": (0.94, 0.75, 0.90, 1.05), "sad": (1.15, 0.55, 0.60, 0.94),
         "question": (0.98, 0.70, 0.85, 1.03), "calm": (None, None, None, 1.0)}
STYLES = ("off", "pace", "pitch")
_SAD = re.compile(r"\b(?:sorry|sad|oh no|unfortunately|lonely|i miss|miss you|that's hard|i'm afraid|feeling down)\b",
                  re.IGNORECASE)
_EXCITED = re.compile(r"\b(?:wow|whoa|woah|yay|hooray|awesome|amazing|incredible|so cool|coolest|woo+)\b", re.IGNORECASE)
_HAPPY = re.compile(r"\b(?:sure|great|glad|happy|fun|nice|love|yes|hello|hi|hey)\b", re.IGNORECASE)


def mood_of(text: str) -> str:
    said = str(text or "").strip()
    if _SAD.search(said):
        return "sad"
    if _EXCITED.search(said) or said.count("!") >= 2:
        return "excited"
    if said.endswith("?"):
        return "question"
    if said.endswith("!") or _HAPPY.search(said):
        return "happy"
    return "calm"


def settings(mood: str, style: str) -> tuple[dict, float]:
    """Piper's SynthesisConfig values for a mood, and the pitch ratio (1.0 unless the style is "pitch")."""
    length, noise, noise_w, pitch = MOODS.get(mood, MOODS["calm"])
    if style not in ("pace", "pitch"):
        return {}, 1.0
    if style == "pitch" and pitch != 1.0:
        length = (length or 1.0) * pitch   # slower by the ratio, then played back faster by it
    else:
        pitch = 1.0
    values = {"length_scale": length, "noise_scale": noise, "noise_w_scale": noise_w}
    return {k: v for k, v in values.items() if v is not None}, pitch


def repitch(audio: np.ndarray, ratio: float) -> np.ndarray:
    """Played back `ratio` times faster: higher by that much, and shorter by it."""
    if ratio == 1.0 or len(audio) < 2:
        return audio
    positions = np.arange(0, len(audio) - 1, ratio)
    return np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)
