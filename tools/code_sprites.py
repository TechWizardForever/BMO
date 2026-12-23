"""The runner game's obstacles, drawn in code as rows of letters (systems/runner_world.py OBSTACLE_ART), out to PNG
frames for the frame editor and back in (roadmap #3, 2026-12-22).

    .venv/bin/python tools/code_sprites.py export [FOLDER]   sprites/runner by default: block-1.png, bug-1.png, ...
    .venv/bin/python frame_editor.py sprites/runner          change them (only the game's colors count)
    .venv/bin/python tools/code_sprites.py import [FOLDER]   back into runner_world.py, when something changed

A clear pixel is "."; every other pixel must be one of runner_world.COLORS exactly (the import names any that
aren't). A frame added as NAME-3.png becomes that obstacle's third frame.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import pixel_frames as pf  # noqa: E402

SOURCE = ROOT / "systems" / "runner_world.py"
FOLDER = ROOT / "sprites" / "runner"


def _art_node(text: str):
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "OBSTACLE_ART" for t in node.targets):
            return node
    raise SystemExit("OBSTACLE_ART isn't in runner_world.py")


def _colors(text: str) -> dict[str, tuple]:
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "COLORS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit("COLORS isn't in runner_world.py")


def export(folder: Path = FOLDER, source: Path = SOURCE) -> list[str]:
    text = source.read_text(encoding="utf-8")
    art, colors = ast.literal_eval(_art_node(text).value), _colors(text)
    frames = pf.FrameSet(folder=Path(folder))
    for name, shapes in art.items():
        for number, rows in enumerate(shapes, 1):
            image = pf.blank((len(rows[0]), len(rows)))
            for y, row in enumerate(rows):
                for x, cell in enumerate(row):
                    if cell != ".":
                        image.putpixel((x, y), (*colors[cell], 255))
            frame = f"{name}-{number}"
            frames.names.append(frame)
            frames.images[frame] = image
            frames.changed.add(frame)
    frames.order_changed = True
    frames.save()
    return frames.names


def rows_of(image, colors: dict[str, tuple]) -> tuple[str, ...]:
    letter = {tuple(rgb): ch for ch, rgb in colors.items()}
    rows, unknown = [], set()
    for y in range(image.height):
        row = ""
        for x in range(image.width):
            r, g, b, a = image.getpixel((x, y))
            if a < 128:
                row += "."
            elif (r, g, b) in letter:
                row += letter[(r, g, b)]
            else:
                unknown.add((r, g, b))
                row += "?"
        rows.append(row)
    if unknown:
        raise ValueError("colors the game doesn't have: " + ", ".join(f"#{r:02x}{g:02x}{b:02x}" for r, g, b in sorted(unknown)))
    return tuple(rows)


def _source_of(art: dict) -> str:
    """OBSTACLE_ART written out again as it's written by hand: rows wrapped at 118 characters under the first row,
    each frame of several on a line of its own."""
    lines = ["OBSTACLE_ART = {"]
    for name, shapes in art.items():
        start = f"    {json.dumps(name)}: ("
        line = start
        for number, rows in enumerate(shapes):
            quoted = [json.dumps(row) for row in rows]
            quoted[0] = "(" + quoted[0]
            tail = ")," if number < len(shapes) - 1 or len(shapes) == 1 else ")"
            if number:
                lines.append(line)
                line = " " * len(start)
            for i, piece in enumerate(quoted):
                token = piece + ("," if i < len(quoted) - 1 else tail)
                fresh = not line.strip() or line == start
                if not fresh and len(line) + 1 + len(token) > 118:
                    lines.append(line)
                    line = " " * (len(start) + 1) + token
                else:
                    line += token if fresh else " " + token
        lines.append(line + "),")
    lines.append("}")
    return "\n".join(lines)


def import_(folder: Path = FOLDER, source: Path = SOURCE) -> bool:
    """True when runner_world.py was changed."""
    text = source.read_text(encoding="utf-8")
    node, colors = _art_node(text), _colors(text)
    art = ast.literal_eval(node.value)
    frames = pf.FrameSet.load(folder)
    new = {name: list(shapes) for name, shapes in art.items()}
    for frame in frames.names:
        found = re.fullmatch(r"(.+)-(\d+)", frame)
        if not found:
            continue
        name, number = found.group(1), int(found.group(2))
        shapes = new.setdefault(name, [])
        rows = rows_of(frames.images[frame], colors)
        if number <= len(shapes):
            shapes[number - 1] = rows
        elif number == len(shapes) + 1:
            shapes.append(rows)
        else:
            raise ValueError(f"{frame}: frame {number} of {name} comes after {len(shapes)} frames")
    new = {name: tuple(shapes) for name, shapes in new.items()}
    if new == art:
        return False
    lines = text.splitlines()
    out = "\n".join(lines[:node.lineno - 1] + [_source_of(new)] + lines[node.end_lineno:]) + "\n"
    ast.parse(out)
    source.write_text(out, encoding="utf-8")
    return True


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("export", "import"):
        print(__doc__)
        return 2
    folder = Path(argv[1]) if len(argv) > 1 else FOLDER
    if argv[0] == "export":
        print(f"{len(export(folder))} frames in {folder}")
        return 0
    try:
        changed = import_(folder)
    except ValueError as error:
        print(f"Not changed: {error}", file=sys.stderr)
        return 1
    print("runner_world.py changed" if changed else "Nothing changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
