"""Projects that start from a template (2026-12-12): "new firmware project
called Kiln Timer" or "new 3D print project called Bracket" starts with notes whose blank "Name:: " lines become facts
once filled in (systems/inline_fields.py), a TASKS.md, and for firmware a starter sketch. A folder of the owner's own
in ~/.bemo/templates (any name) works the same way: its files are copied in, with {{name}} and {{date}} filled."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import re
import shutil

BUILT_IN = {
    "firmware": {
        "notes.md": "# {{name}}\n\nStarted {{date}}.\n\n## Hardware\n\nBoard:: \nSensors:: \nPower supply:: \n\n"
                    "## Settings\n\nBaud rate:: 115200\n\n## Notes\n\n",
        "TASKS.md": "# Tasks\n\n- [ ] Pick the board and sensors\n- [ ] Wire it up on the bench\n"
                    "- [ ] First sketch compiles and runs\n",
        "src/main.ino": "// {{name}}: started {{date}}\n\nvoid setup() {\n  Serial.begin(115200);\n}\n\nvoid loop() {\n}\n",
    },
    "3d print": {
        "notes.md": "# {{name}}\n\nStarted {{date}}.\n\n## Print settings\n\nMaterial:: \nNozzle:: \nLayer height:: \n"
                    "Infill:: \n\n## Fit and tolerances\n\nClearance:: \n\n## Notes\n\n",
        "TASKS.md": "# Tasks\n\n- [ ] Measure the parts it fits\n- [ ] Model it\n- [ ] Test print\n",
    },
    "electronics": {
        "notes.md": "# {{name}}\n\nStarted {{date}}.\n\n## Power\n\nSupply voltage:: \nMax current:: \n\n## Notes\n\n",
        "TASKS.md": "# Tasks\n\n- [ ] Draw the circuit\n- [ ] Order the parts\n- [ ] Build and test\n",
        "parts.csv": "part,qty,price,link\n",
    },
}
# What the owner may call each one aloud.
NAMES = {"firmware": "firmware", "arduino": "firmware", "esp32": "firmware", "esp 32": "firmware",
         "microcontroller": "firmware", "3d print": "3d print", "3d printing": "3d print", "3d printed": "3d print",
         "three d print": "3d print", "print": "3d print", "electronics": "electronics", "circuit": "electronics",
         "electrical": "electronics"}


def own_templates(root: Path) -> dict:
    """{name: folder} for the owner's templates in `root` (~/.bemo/templates)."""
    root = Path(root)
    return {p.name.lower().replace("-", " ").replace("_", " "): p for p in sorted(root.iterdir()) if p.is_dir()} \
        if root.is_dir() else {}


def which(said: str, root: Path) -> str | None:
    """The template a spoken name means, or None."""
    said = re.sub(r"\s+", " ", said.lower().replace("-", " ")).strip()
    mine = own_templates(root)
    if said in mine:
        return said
    return NAMES.get(said)


def apply(template: str, workspace: Path, name: str, root: Path, today: date | None = None) -> list[str]:
    """Writes the template's files into a new project's workspace (never over a file already there). The files."""
    today = today or date.today()
    fill = lambda text: text.replace("{{name}}", name).replace("{{date}}", today.isoformat())
    written = []
    mine = own_templates(root).get(template)
    if mine is not None:
        for source in sorted(mine.rglob("*")):
            if not source.is_file():
                continue
            target = Path(workspace) / source.relative_to(mine)
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                target.write_text(fill(source.read_text(encoding="utf-8")), encoding="utf-8")
            except UnicodeDecodeError:
                shutil.copy2(source, target)
            else:
                shutil.copymode(source, target)
            written.append(target.relative_to(workspace).as_posix())
        return written
    for relative, text in BUILT_IN[template].items():
        target = Path(workspace) / relative
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(fill(text), encoding="utf-8")
        written.append(relative)
    return written
