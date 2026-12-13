"""Editable local model profiles and measured compaction suggestions."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time


def normalize(raw):
    name = " ".join(str(raw.get("name", "")).split())
    model = str(raw.get("model", "")).strip()
    role = raw.get("role", "normal")
    if not name or not model or role not in ("normal", "coding", "engineering"):
        raise ValueError("Specify a name, installed model, and Main, Coding, or Engineering role.")
    key = "local-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if key == "local-":
        raise ValueError("The profile name needs a letter or number.")
    context = int(raw.get("context_tokens", 8192))
    reply = int(raw.get("reply_reserve", 1536))
    trigger = int(raw.get("trigger_tokens", context - reply))
    warning = float(raw.get("warning_fraction", 0.70))
    target = float(raw.get("target_fraction", 0.20))
    if not (2048 <= context <= 131072 and 128 <= reply < context and 512 <= trigger <= context - reply):
        raise ValueError("The compaction trigger must fit inside the context after reserving reply tokens.")
    if not 0 < target < warning < 0.80:
        raise ValueError("Set the post-compaction target below the warning point, and the warning below 0.80.")
    return key, {"name": name, "model": model, "role": role, "context_tokens": context, "reply_reserve": reply,
                 "trigger_tokens": trigger, "warning_fraction": warning, "target_fraction": target}


def profile(settings, roles):
    base = roles[settings["role"]]
    return {**base, "role": settings["role"], "model": settings["model"], "menu_name": settings["name"],
            "aliases": (settings["name"],),
            "qualification": "local", "route_signals": False, "num_ctx": settings["context_tokens"],
            "num_predict": settings["reply_reserve"], "reply_reserve": settings["reply_reserve"],
            "compaction_trigger": settings["trigger_tokens"], "compact_warning": settings["warning_fraction"],
            "compact_target": settings["target_fraction"]}


def configure(directory, roles):
    for path in sorted(Path(directory).glob("local-*.json")):
        try:
            key, settings = normalize(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if key == path.stem:
            roles[key] = profile(settings, roles)


def save(directory, settings):
    from systems.projects import _atomic_write_json
    key, normalized = normalize(settings)
    path = Path(directory) / f"{key}.json"
    _atomic_write_json(path, normalized)
    return key, path, normalized


def suggested_trigger(samples, context, reserve, slowdown=0.33):
    """Where generation falls to (1 - slowdown) of the fresh speed: between the two samples it falls between, not at
    the next sample (2026-12-12), capped by the context minus the reply room. With whether it was measured."""
    ceiling = context - reserve
    if not samples or not samples[0]["generation_tps"]:
        raise ValueError("The model did not return a measurable fresh generation baseline.")
    floor = samples[0]["generation_tps"] * (1.0 - slowdown)
    for before, sample in zip(samples, samples[1:]):
        if 0 < sample["generation_tps"] <= floor:
            drop = before["generation_tps"] - sample["generation_tps"]
            share = (before["generation_tps"] - floor) / drop if drop > 0 else 1.0
            at = before["prompt_tokens"] + share * (sample["prompt_tokens"] - before["prompt_tokens"])
            return min(ceiling, max(512, int(round(at / 64) * 64))), True
    return ceiling, False


def benchmark(chat, model, system_prompt, transcript, context, reserve):
    """Measure actual prompt and decode rates with one warm model and several distinct prompts."""
    ceiling = context - reserve
    transcript = str(transcript).strip()
    source = transcript or "The workshop is comparing record layouts for a small shelf and its labeled parts."
    samples = []
    # Characters per token of this text, from what the brain counted. Guessed at 2.6, the filler ran about 5, so the
    # biggest prompt reached 6,223 tokens of a planned 12,000 and never got to where Main slows (live 2026-12-12).
    per_token = 2.6
    for fraction in (0, 0.28, 0.52, 0.78):
        chars = int(ceiling * fraction * per_token)
        background = ((source + "\n") * (chars // (len(source) + 1) + 1))[:chars]
        messages = [{"role": "system", "content": f"Benchmark sample {fraction:.2f}.\n{system_prompt}"}]
        if background:
            messages.append({"role": "user", "content": "Project transcript for the benchmark:\n" + background})
            messages.append({"role": "assistant", "content": "Recorded the project transcript."})
        messages.append({"role": "user", "content": "Write a 250-word description of organizing a workbench. Use prose."})
        start = time.monotonic()
        reply = chat(model=model, messages=messages, stream=False, keep_alive="2m",
                     options={"num_ctx": context, "num_predict": 96, "temperature": 0, "seed": 487})
        count = int(reply.eval_count or 0)
        duration = int(reply.eval_duration or 0) / 1e9
        samples.append({"prompt_tokens": int(reply.prompt_eval_count or 0),
                        "prefill_seconds": int(reply.prompt_eval_duration or 0) / 1e9,
                        "generated_tokens": count, "generation_tps": count / duration if duration else 0,
                        "load_seconds": int(reply.load_duration or 0) / 1e9,
                        "wall_seconds": time.monotonic() - start})
        added = samples[-1]["prompt_tokens"] - samples[0]["prompt_tokens"]
        if background and added > 0:
            per_token = len(background) / added
    trigger, measured = suggested_trigger(samples, context, reserve)
    return {"model": model, "context_tokens": context, "reply_reserve": reserve, "samples": samples,
            "suggested_trigger": trigger, "threshold_observed": measured,
            "largest_measured": max(sample["prompt_tokens"] for sample in samples),
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def save_benchmark(directory, key, result):
    from systems.projects import _atomic_write_json
    directory = Path(directory)
    path = directory / "benchmarks" / f"{key}.json"
    _atomic_write_json(path, result)
    samples = result["samples"]
    try:
        from matplotlib.figure import Figure
    except ImportError:
        return path
    figure = Figure(figsize=(7, 4), layout="constrained")
    axis = figure.subplots()
    axis.plot([sample["prompt_tokens"] for sample in samples], [sample["generation_tps"] for sample in samples], "o-")
    axis.set(xlabel="Prompt tokens", ylabel="Generated tokens per second", title=result["model"])
    axis.axvline(result["suggested_trigger"], linestyle="--", color="gray")
    axis.grid(alpha=0.2)
    figure.savefig(path.with_suffix(".png"), dpi=150)
    return path
