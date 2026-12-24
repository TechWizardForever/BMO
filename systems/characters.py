"""Characters for BMO's face and pet (roadmap #3, 2026-12-23, the owner: "save multiple characters").

A character is everything the face draws (six eyes and ten mouth shapes, the ones systems/render.py loads), the face
color behind them, and the desktop pet's frames. BMO himself is the built-in one, read from the repo's sprites (never
changed here: copy him to make your own). Your characters live in BMO's data folder:

    ~/.bemo/characters/<slug>/character.json   name, face color
                              face/<part>.png  the face's parts (names as render.py loads them)
                              pet/<frame>.png  the pet (frames.json gives their order and speed)

Which character the face shows is kept in ~/.bemo/face.json; without one, or when the chosen character is missing a
part, the face is BMO's own, exactly as before. The desktop pet is the chosen character's too, once its pet has
something drawn in it. Characters travel as .zip files (export, import), checked on the way
in: only these files, PNGs that open, sizes kept small.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from systems import pixel_frames as pf
from systems import safe_files

BMO = "bmo"
EYE, MOUTH = (80, 80), (200, 200)
# The face's parts: (file name, what it is). The order is how the editor lists them.
EYES = (("Left_Eye_Open", "Left eye, open"), ("Left_Eye_Closed", "Left eye, closed"),
        ("Eye_Half_Open_Left", "Left eye, half open"), ("Right_Eye_Open", "Right eye, open"),
        ("Right_Eye_Closed", "Right eye, closed"), ("Eye_Half_Open_Right", "Right eye, half open"))
MOUTHS = (("Mouth_Small", "Mouth, resting"), ("BMP", "Mouth for M, B, P"), ("AE", "Mouth for A, E, I"),
          ("CD_GK_NS_TX_YZ", "Mouth for C, D, G, K, N, S, T, X, Y, Z"), ("F", "Mouth for F, V"),
          ("L", "Mouth for L"), ("O", "Mouth for O, U"), ("QW", "Mouth for Q, W"), ("R", "Mouth for R"),
          ("TH", "Mouth for TH"))
FACE_PARTS = EYES + MOUTHS
PART_NAMES = {name: label for name, label in FACE_PARTS}
PART_SIZE = {name: (EYE if name in dict(EYES) else MOUTH) for name, _ in FACE_PARTS}
# render.py's MOUTH_FRAMES order (the mouth picked while BMO talks is an index into it)
RENDER_MOUTHS = ("BMP", "Mouth_Small", "AE", "CD_GK_NS_TX_YZ", "F", "L", "O", "QW", "R", "TH")
PET_FRAMES = ("idle", "blink", "talk-1", "talk-2", "talk-3", "sleep", "wave")  # desktop_pet.py shows them
PET_SIZE = (36, 40)  # BMO's own pet's frames (sprites/pet)
FACE_COLOR = (163, 230, 202)
# A face 1280 x 720, as render.py lays it out at scale 1: the sprites drawn twice their size
LAYOUT = {"size": (1280, 720), "left_eye": (420, 280), "right_eye": (860, 280), "mouth": (640, 490), "zoom": 2}
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES, MAX_SIDE = 120, 4 * 1024 * 1024, 48 * 1024 * 1024, 1024
FACE_EXTRAS = ("Mouth_Down",)   # in BMO's own set, not used by the face today
_SLUG = re.compile(r"[^a-z0-9]+")
_GOOD_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


@dataclass
class Character:
    slug: str
    name: str
    folder: Path        # face/ and pet/ are inside (for BMO: the repo's sprites, read-only)
    face_color: tuple
    builtin: bool = False

    @property
    def face(self) -> Path:
        return self.folder if self.builtin else self.folder / "face"

    @property
    def pet(self) -> Path:
        return self.folder / "pet"


def clean_name(name: str) -> str:
    text = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
    if not text or not re.fullmatch(r"[\w .,'!?&()-]+", text):
        raise ValueError("a name is letters, numbers, spaces and simple punctuation, up to 40 of them")
    return text


def _color(value, default=FACE_COLOR) -> tuple:
    try:
        r, g, b = (int(v) for v in list(value)[:3])
        return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))
    except (TypeError, ValueError):
        return default


class Library:
    def __init__(self, root: Path, builtin: Path):
        self.root, self.builtin = Path(root), Path(builtin)

    # --- reading -----------------------------------------------------------------------------------------

    def _read(self, folder: Path) -> Character | None:
        try:
            info = json.loads((folder / "character.json").read_text(encoding="utf-8"))
            return Character(folder.name, clean_name(info.get("name") or folder.name), folder,
                             _color(info.get("face_color")))
        except (OSError, ValueError, AttributeError):
            return None

    def characters(self) -> list[Character]:
        found = []
        if self.root.is_dir():
            for folder in sorted(self.root.iterdir()):
                if folder.is_dir() and not folder.name.startswith("."):
                    character = self._read(folder)
                    if character is not None:
                        found.append(character)
        found.sort(key=lambda c: c.name.lower())
        return [self.bmo(), *found]

    def bmo(self) -> Character:
        return Character(BMO, "BMO", self.builtin, FACE_COLOR, builtin=True)

    def get(self, slug: str) -> Character | None:
        if slug == BMO:
            return self.bmo()
        if not _GOOD_SLUG.fullmatch(str(slug or "")):
            return None
        folder = self.root / str(slug)
        return self._read(folder) if folder.is_dir() else None

    def missing_face_parts(self, slug: str) -> list[str]:
        """The parts the face needs that this character hasn't got: missing, at a size the face can't use, cut short, or
        with nothing drawn in them yet (a blank face on BMO would show nothing at all)."""
        character = self.get(slug)
        if character is None:
            return [name for name, _ in FACE_PARTS]
        missing = []
        for name, _ in FACE_PARTS:
            path = character.face / f"{name}.png"
            try:
                with Image.open(path) as image:
                    image.load()  # all of it: a picture cut short reads its size and then fails
                    if image.size != PART_SIZE[name] or not image.convert("RGBA").getchannel("A").getbbox():
                        missing.append(name)
            except (OSError, ValueError, Image.DecompressionBombError):
                missing.append(name)
        return missing

    def preview(self, slug: str, width: int = 320) -> Image.Image:
        """The face at rest, eyes open and mouth closed, `width` wide (16:9)."""
        character = self.get(slug) or self.bmo()
        size = LAYOUT["size"]
        face = Image.new("RGBA", size, (*character.face_color, 255))
        for name, centre in (("Left_Eye_Open", LAYOUT["left_eye"]), ("Right_Eye_Open", LAYOUT["right_eye"]),
                             ("Mouth_Small", LAYOUT["mouth"])):
            try:
                with Image.open(character.face / f"{name}.png") as part:
                    part = part.convert("RGBA").resize((part.width * LAYOUT["zoom"], part.height * LAYOUT["zoom"]),
                                                       Image.Resampling.NEAREST)
            except OSError:
                continue
            face.alpha_composite(part, (centre[0] - part.width // 2, centre[1] - part.height // 2))
        return face.resize((width, width * size[1] // size[0]), Image.Resampling.BOX)

    # --- changing ----------------------------------------------------------------------------------------

    def _free_slug(self, name: str) -> str:
        base = _SLUG.sub("-", name.lower()).strip("-")[:30] or "character"
        if base == BMO:
            base = "bmo-copy"
        slug, number = base, 2
        while (self.root / slug).exists():
            slug, number = f"{base}-{number}", number + 1
        return slug

    def _write_info(self, folder: Path, name: str, face_color) -> None:
        safe_files.write_json(folder / "character.json", {"name": name, "face_color": list(_color(face_color)),
                                                          "kind": "bmo-character", "version": 1,
                                                          "changed": time.strftime("%Y-%m-%d %H:%M")})

    def create(self, name: str, *, like: str | None = BMO) -> Character:
        """A new character: a copy of `like` (BMO by default) or, with like=None, blank parts at the right sizes."""
        name = clean_name(name)
        source = self.get(like) if like else None
        if like and source is None:
            raise ValueError(f"there's no character {like!r} to copy")
        folder = self.root / self._free_slug(name)
        (folder / "face").mkdir(parents=True)
        (folder / "pet").mkdir()
        if source is not None:
            for part, _ in FACE_PARTS:
                if (source.face / f"{part}.png").is_file():
                    shutil.copy2(source.face / f"{part}.png", folder / "face" / f"{part}.png")
            if source.pet.is_dir():
                for item in source.pet.iterdir():
                    if item.suffix in (".png", ".json") and item.is_file():
                        shutil.copy2(item, folder / "pet" / item.name)
        else:
            for part, _ in FACE_PARTS:
                pf.blank(PART_SIZE[part]).save(folder / "face" / f"{part}.png")
            pets = pf.FrameSet(folder=folder / "pet", fps=6.0, order_changed=True)
            for frame in PET_FRAMES:
                pets.add(name=frame, size=PET_SIZE)
            pets.save()
        self._write_info(folder, name, source.face_color if source is not None else FACE_COLOR)
        return self._read(folder)

    def rename(self, slug: str, name: str) -> Character:
        character = self.get(slug)
        if character is None or character.builtin:
            raise ValueError("BMO's own character can't be renamed: copy him first")
        self._write_info(character.folder, clean_name(name), character.face_color)
        return self._read(character.folder)

    def set_face_color(self, slug: str, color) -> Character:
        character = self.get(slug)
        if character is None or character.builtin:
            raise ValueError("BMO's own character can't be changed: copy him first")
        self._write_info(character.folder, character.name, color)
        return self._read(character.folder)

    def delete(self, slug: str) -> Path:
        """Moved aside to .deleted (not destroyed), so a slip of the hand can be undone by moving it back."""
        character = self.get(slug)
        if character is None or character.builtin:
            raise ValueError("BMO's own character can't be deleted")
        bin_ = self.root / ".deleted"
        bin_.mkdir(parents=True, exist_ok=True)
        target = bin_ / f"{character.slug}-{time.strftime('%Y%m%d-%H%M%S')}"
        character.folder.rename(target)
        return target

    # --- moving between PCs -------------------------------------------------------------------------------

    def export_zip(self, slug: str, target: Path) -> Path:
        character = self.get(slug)
        if character is None:
            raise ValueError(f"there's no character {slug!r}")
        target = Path(target)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("character.json", json.dumps({"name": character.name,
                                                           "face_color": list(character.face_color),
                                                           "kind": "bmo-character", "version": 1}, indent=1))
            for part, _ in FACE_PARTS:
                if (character.face / f"{part}.png").is_file():
                    archive.write(character.face / f"{part}.png", f"face/{part}.png")
            if character.pet.is_dir():
                for item in sorted(character.pet.iterdir()):
                    if item.is_file() and (item.suffix == ".png" or item.name == pf.ORDER_FILE):
                        archive.write(item, f"pet/{item.name}")
        safe_files.write_bytes(target, out.getvalue())
        return target

    def import_zip(self, path: Path) -> Character:
        """A character from a .zip made by export_zip (or by hand in the same shape); refused whole when anything in
        it isn't a character's file."""
        with zipfile.ZipFile(path) as archive:
            entries = [e for e in archive.infolist() if not e.is_dir()]
            if not entries or len(entries) > MAX_FILES:
                raise ValueError("that isn't a character's file")
            if sum(e.file_size for e in entries) > MAX_TOTAL_BYTES or any(e.file_size > MAX_FILE_BYTES for e in entries):
                raise ValueError("that character is too big")
            files = {}
            for entry in entries:
                found = re.fullmatch(r"(?:(face|pet)/)?([A-Za-z0-9][A-Za-z0-9 _.-]{0,63})", entry.filename)
                if not found:
                    raise ValueError(f"{entry.filename!r} isn't a character's file")
                where, name = found.group(1), found.group(2)
                known_face = where == "face" and name[:-4] in (*PART_NAMES, *FACE_EXTRAS) and name.endswith(".png")
                known_pet = where == "pet" and (name.endswith(".png") or name == pf.ORDER_FILE)
                if not (known_face or known_pet or where is None and name == "character.json"):
                    raise ValueError(f"{entry.filename!r} isn't a character's file")
                data = archive.read(entry)
                if name.endswith(".png"):
                    pf.safe_name(name)
                    try:
                        with Image.open(io.BytesIO(data)) as image:
                            image.verify()
                        with Image.open(io.BytesIO(data)) as image:
                            if max(image.size) > MAX_SIDE:
                                raise ValueError(f"{name} is bigger than {MAX_SIDE} pixels")
                    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
                        raise ValueError(f"{name} isn't a picture") from error
                files[entry.filename] = data
        if "character.json" not in files:
            raise ValueError("that isn't a character's file (no character.json)")
        info = json.loads(files.pop("character.json").decode("utf-8"))
        name = clean_name(info.get("name") or "Imported")
        folder = self.root / self._free_slug(name)
        (folder / "face").mkdir(parents=True)
        (folder / "pet").mkdir()
        for relative, data in files.items():
            (folder / relative).write_bytes(data)
        self._write_info(folder, name, info.get("face_color"))
        return self._read(folder)


# --- which character the face shows ----------------------------------------------------------------------

def chosen_face(data: Path) -> str:
    try:
        return str(json.loads((Path(data) / "face.json").read_text(encoding="utf-8")).get("character") or BMO)
    except (OSError, ValueError, AttributeError):
        return BMO


def choose_face(data: Path, slug: str) -> None:
    safe_files.write_json(Path(data) / "face.json", {"character": str(slug or BMO)})


def face_sources(data: Path, builtin: Path) -> tuple[Path, tuple, str]:
    """(folder of the face's parts, face color, the character's slug) for render.py: the chosen character when every
    part is there, drawn, at the face's sizes, else BMO's own, exactly as before."""
    library = Library(Path(data) / "characters", builtin)
    slug = chosen_face(data)
    if slug != BMO and not library.missing_face_parts(slug):
        character = library.get(slug)
        return character.face, character.face_color, slug
    return Path(builtin), FACE_COLOR, BMO


def pet_source(data: Path, builtin: Path) -> Path:
    """The desktop pet's frames: the pet of the character on BMO's face when every one of its frames opens and one has
    something drawn in it, else BMO's own pet."""
    _, _, slug = face_sources(data, builtin)
    character = Library(Path(data) / "characters", builtin).get(slug) if slug != BMO else None
    if character is not None:
        try:
            frames = pf.FrameSet.load(character.pet)
        except (OSError, ValueError, Image.DecompressionBombError):
            frames = None
        if frames is not None and any(image.getchannel("A").getbbox() for image in frames.images.values()):
            return character.pet
    return Path(builtin) / "pet"
