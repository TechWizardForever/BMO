"""3D parts: methods of BMO's Chat (systems/chat.py), moved here whole on 2026-12-22
so chat.py is no longer one 16,000-line file. Chat inherits this class; it is imported by chat.py only."""
import config
import json
import re
import time
from loguru import logger
from pathlib import Path
from systems.chat import State


class CadPart:
    @staticmethod
    def _part_change_setting(shape, target, word):
        """The setting a size change means for this shape, or None when it is unclear (then the brain decides)."""
        if target in ("hole", "holes"):
            return "hole_diameter" if word in (None, "wide", "across", "in diameter") else None
        if target in ("wall", "walls"):
            return "wall" if word in (None, "thick") else None
        if shape == "text":
            return {"wide": "plate_width", "long": "plate_width", "deep": "plate_depth"}.get(word)
        if word in ("tall", "high", "thick"):
            return "diameter" if shape == "sphere" else "height"
        if word in ("wide", "across", "in diameter"):
            return {"block": "width", "cone": "bottom_diameter"}.get(shape, "diameter")
        if word in ("deep", "long"):
            return "depth" if shape == "block" else None
        return None

    def _part_needs_engineering(self, request):
        """A part BMO couldn't read, asked of a brain that can't make parts. First he checks he heard it right: he says
        what he heard and asks again, since Whisper mishears now and then (2026-10-23 it heard "an 8mm cube hole").
        Only a second unreadable try gets the offer
        of the Engineering brain. Never Main: live the same day it said "I'll generate the 3D model file now" twice
        and made nothing."""
        from systems import part_requests
        words = part_requests.unread_words(request)
        place = (f"I couldn't place the word {words[0]}" if len(words) == 1
                 else f"I couldn't place the words {', '.join(words[:3])}" if words
                 else "I couldn't read all of it")
        first_try = time.monotonic() - float(self._unread_part_at) > 120
        logger.info("3D not read by BMO ({} unplaced words, {} try)", len(words), "first" if first_try else "second")
        if first_try:
            self._unread_part_at = time.monotonic()
            heard = str(request or "").strip().rstrip(".!?")
            return self._say_local(request, f"I heard: {heard}. {place}. Did I hear you right? Say the part again.")
        self._unread_part_at = 0.0
        self.state = State.RESPONDING
        self.speak(f"I heard it the same way, and {place.replace('I couldn', 'I still couldn', 1)}. "
                   "The Engineering brain can try it, which takes a few minutes.")
        ok, why = self._switch_profile("engineering")
        if ok:
            self.respond(request)
        elif why == "USER_DECLINED_MODEL_SWITCH":
            self._say_local(request, "Okay. Say the part another way, with its sizes, like: a 20 millimeter cube "
                                     "with an 8 millimeter hole through the middle.")
        else:
            self._say_local(request, why)

    def _say_part_result(self, request, output, failed):
        line = self._part_saved_line(output)
        if not line:
            why = re.sub(r"^Tool error: \w+: ", "", str(output)).split(" Fix the source")[0]
            why = re.split(r"\. \w+ takes: ", why)[0]
            line = f"{failed}: {why}."
        self._say_local(request, line)

    def _quick_part_change(self, request):
        # Any brain: BMO changes the number himself. The last part counts for an hour.
        text = re.sub(r"\.(?!\d)", " ", re.sub(r"[^a-z0-9. ]+", " ", str(request or "").lower()))
        match = self._PART_CHANGE.match(re.sub(r"\s+", " ", text).strip())
        if not match:
            return False
        part = getattr(self.engineering_toolkit, "last_part", None)
        if not part or time.monotonic() - float(part.get("at", 0)) >= 3600:
            # After a sleep or restart: the newest part saved with its settings in the last hour.
            part = self.engineering_toolkit.latest_part(self._parts_folder())
        if not part or time.monotonic() - float(part.get("at", 0)) >= 3600:
            # Live 2026-10-23 this went to Main, which said "updated" and made nothing.
            return self._say_local(request, "There's no part to change yet. Ask for the part first, like: make a "
                                            "20 millimeter cube with an 8 millimeter hole through the middle.")
        key = self._part_change_setting(part["shape"], match.group(1), match.group(3))
        if not key:
            return False
        number = float(match.group(2))
        settings = dict(part["settings"])
        settings[key] = int(number) if number.is_integer() else number
        logger.info("3D quick change: {} {} -> {}", part["shape"], key, settings[key])
        self._say_part_result(request, self._make_part(part["shape"], settings, part["name"]),
                              "I couldn't make that change")
        return True

    @staticmethod
    def _part_saved_line(output):
        """BMO's own words once a part passed its checks, or None (2026-10-23: waiting for a brain to say
        "saved" took two more minutes)."""
        try:
            made = json.loads(output)
        except (TypeError, ValueError):
            return None
        if not isinstance(made, dict) or not made.get("stl_path"):
            return None
        stl = Path(made["stl_path"])
        size = " by ".join(f"{float(v):g}" for v in made.get("size_mm") or [])
        holes = int(made.get("through_holes") or 0)
        hole_words = "" if not holes else " with one hole through it" if holes == 1 else f" with {holes} holes through it"
        project = stl.parent.parent  # projects/<slug>/workspace/models (live 2026-10-23 it said "workspace")
        project = project.parent if project.name == "workspace" else project
        where = ("your BMO-3D folder" if stl.parent == Path(config.CAD_OUTPUT_DIR).expanduser()
                 else f"the {project.name} project's models folder")
        name = stl.stem.replace('-', ' ').replace('_', ' ')
        return (f"Done! {name[:1].upper() + name[1:]} measures {size} millimeters{hole_words}, "
                f"checked and saved in {where}.")
