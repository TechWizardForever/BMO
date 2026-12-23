"""Words read off pictures and scanned pages, kept so they're read only once (2026-12-12),
each file's text cached as a small JSON file. A screenshot or a photo of a label attached in a
project gives any brain its words, not only the Vision brain; the same file again, or a question about it later,
costs nothing. Tesseract is part of BMO's install; with no Tesseract there are simply no words."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
from systems.quiet_failures import noted

CACHE_DIR = "ocr-cache"  # in the project's folder: <sha256>.json {"words": ..., "note": ...}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
MIN_WORDS = 3  # fewer real words than this off a picture is a photo, not text
SURE_ENOUGH = 2.0  # Tesseract's orientation confidence needed to turn a page
CONFIDENT_READ = 75.0  # a mean word confidence this high: it's the right way up


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def upright_turn(image) -> int:
    """Degrees to turn a page the right way up; 0 unless Tesseract is fairly sure. A short all-capitals label came
    back "upside down" with 0.00 confidence and was read as nothing (2026-12-12); a real upside-down label read 8.3."""
    import pytesseract
    try:
        osd = pytesseract.image_to_osd(image, timeout=20)
        turn = int(re.search(r"Rotate: (\d+)", osd).group(1))
        sure = float(re.search(r"Orientation confidence: ([\d.]+)", osd).group(1))
    except Exception:  # too little text to tell which way is up
        noted("ocr_cache.upright_turn")
        return 0
    return turn if sure >= SURE_ENOUGH else 0


def _reading(image, angle: int) -> tuple[str, float]:
    """(words, Tesseract's mean word confidence 0..100) with the page turned `angle` degrees."""
    import pytesseract
    turned = image.rotate(-angle, expand=True) if angle else image
    data = pytesseract.image_to_data(turned, timeout=30, output_type=pytesseract.Output.DICT)
    sure, lines = [], {}
    for word, conf, block, par, line in zip(data["text"], data["conf"], data["block_num"], data["par_num"],
                                            data["line_num"]):
        if str(word).strip() and float(conf) >= 0:
            sure.append(float(conf))
            lines.setdefault((block, par, line), []).append(str(word).strip())
    words = "\n".join(" ".join(parts) for _key, parts in sorted(lines.items()))
    return words, (sum(sure) / len(sure) if sure else 0.0)


def upright_words(image) -> str:
    """A page's words the right way up: as Tesseract is sure it lies; else as it is, unless Tesseract reads it much
    more surely turned. Text read upside down comes out as junk it isn't sure of (2026-12-12 samples: a short label
    the orientation check got wrong at 0.00 confidence, and an upside-down label it couldn't tell)."""
    turn = upright_turn(image)
    if turn:
        return _reading(image, turn)[0]
    words, sure = _reading(image, 0)
    if sure >= CONFIDENT_READ:
        return words
    for angle in (180, 90, 270):
        other, other_sure = _reading(image, angle)
        if other_sure > sure + 15:
            words, sure = other, other_sure
    return words


def image_words(path: Path) -> str:
    """The words in a picture, or "" (none, too few to be text, or no Tesseract)."""
    if shutil.which("tesseract") is None:
        return ""
    try:
        from PIL import Image
        with Image.open(path) as image:
            image.load()
            words = upright_words(image.convert("RGB"))
    except Exception:
        noted("ocr_cache.image_words")
        return ""
    real = re.findall(r"[A-Za-z]{2,}|\d+", words)
    return words if len(real) >= MIN_WORDS else ""


def cached(path: Path, cache_root: Path | None, read) -> str:
    """`read(path)`'s answer for this file's exact bytes, from the cache when it was read before."""
    path = Path(path)
    if cache_root is None:
        return read(path)
    try:
        key = _digest(path)
    except OSError:
        return read(path)
    entry = Path(cache_root) / CACHE_DIR / f"{key}.json"
    try:
        return json.loads(entry.read_text(encoding="utf-8"))["words"]
    except (OSError, ValueError, KeyError):
        pass
    words = read(path)
    try:
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(json.dumps({"words": words, "name": path.name}), encoding="utf-8")
    except OSError:
        pass
    return words
