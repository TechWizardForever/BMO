"""Local project fact evidence and portable Markdown snapshots."""
from __future__ import annotations

import os
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from systems.compaction import load_notes
from systems.projects import _atomic_write_json, _atomic_write_text


_REFERENCE_TYPES = {".md", ".txt", ".rst", ".csv", ".tsv", ".log"}
_COMMON = {"about", "could", "from", "have", "please", "project", "should", "that", "their", "this", "what", "where",
           "which", "with", "would"}


def _project_exists(projects, slug):
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(slug or "")) and projects._metadata_path(slug).is_file())


def project_links(projects, slug):
    if not _project_exists(projects, slug):
        return []
    try:
        records = json.loads((projects.project_dir(slug) / "links.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    required = {"id", "title", "kind", "saved_at"}
    return [row for row in records if isinstance(row, dict) and required <= row.keys()] if isinstance(records, list) else []


def _add_link(projects, slug, record):
    if not _project_exists(projects, slug):
        raise FileNotFoundError("This project no longer exists.")
    target = record.get("target")
    if target and _project_exists(projects, target):
        # Which project it was: a project made later under the same name gets the same ID once this one is in the Trash.
        metadata = projects._read_metadata(target)
        if not metadata.get("project_id"):  # a project from before IDs gets one now, so this link is as sure as any
            metadata = {**metadata, "project_id": uuid4().hex}
            projects._write_metadata(target, metadata)
        record = {**record, "target_created": metadata.get("created_at", ""), "target_id": metadata.get("project_id", ""),
                  "source_name": metadata.get("name") or target}
    links = project_links(projects, slug)
    for old in links:
        # Marked for hand-offs or not, it's the same reference (bug hunt 2026-12-13: a second copy was saved).
        if ({key: value for key, value in old.items() if key not in {"id", "saved_at", "source_name", "target_id",
                                                                       "handoff"}}
                == {key: value for key, value in record.items() if key not in {"source_name", "target_id", "handoff"}}):
            return old
    new = {**record, "id": uuid4().hex, "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _atomic_write_json(projects.project_dir(slug) / "links.json", [*links, new])
    return new


def _same_source(projects, record):
    """Whether the project a record links to is still the one it was linked to (records from before 2026-12-12 don't
    say, and are taken as it)."""
    target = record.get("target")
    if not target:
        return True
    if not _project_exists(projects, target):
        return False
    metadata = projects._read_metadata(target)
    if record.get("target_id") and metadata.get("project_id"):
        # Its own ID: the creation time is to the second, so a project trashed and remade in the same second matched
        # (review 2026-12-12).
        return metadata["project_id"] == record["target_id"]
    created = record.get("target_created")
    return not created or metadata.get("created_at") == created


def _source_label(projects, record):
    """Where a linked passage came from, also once its project is gone."""
    target = record.get("target")
    if target and _same_source(projects, record):
        return projects._read_metadata(target).get("name", target)
    if target:
        return f"{record.get('source_name') or target} (that project is gone)"
    return record.get("url", "captured evidence")


def _passage(path, heading):
    if path.suffix.casefold() not in _REFERENCE_TYPES:
        return ""
    with path.open(encoding="utf-8", errors="replace") as handle:
        text = handle.read(524288)
    if heading:
        # A "## Calibration" inside a ``` or ~~~ example is not a heading (bug hunt 2026-12-13: a pin captured the
        # example's 99 V instead of the section's 5 V).
        fences = [(m.start(), m.end()) for m in re.finditer(r"(?ms)^[ \t]{0,3}(```|~~~).*?(?:^[ \t]{0,3}\1[^\n]*$|\Z)",
                                                             text)]
        headers = [m for m in re.finditer(r"(?m)^(#{1,6})[ \t]+(.+?)[ \t]*$", text)
                   if not any(start < m.start() < end for start, end in fences)]
        for index, header in enumerate(headers):
            if header[2].strip(" #").casefold() == heading.casefold():
                end = next((item.start() for item in headers[index + 1:] if len(item[1]) <= len(header[1])), len(text))
                text = text[header.start():end]
                break
        else:
            raise ValueError(f"No Markdown heading called {heading}.")
    return text.strip()[:6000]


def link_file(projects, slug, target, name, *, heading="", pin=False):
    path = source_file(projects, target, name)
    heading = heading.strip()
    excerpt = _passage(path, heading)
    record = {"kind": "file", "target": target, "path": path.relative_to(projects._workspace(target).resolve()).as_posix(),
              "title": heading or path.name, "section": heading}
    if pin:
        if not excerpt:
            raise ValueError("Use a text file or capture an excerpt to pin a revision.")
        record.update(excerpt=excerpt, revision=hashlib.sha256(excerpt.encode()).hexdigest())
    return _add_link(projects, slug, record)


def link_fact(projects, slug, target, fact_id, *, mentioned_in=""):
    if not _project_exists(projects, target):
        raise FileNotFoundError("The source project no longer exists.")
    fact = next((item for item in projects.project_facts(target, include_superseded=True)
                 if item.get("id") == fact_id), None)
    if not fact:
        raise ValueError("Choose an existing project fact.")
    record = {"kind": "fact", "target": target, "fact_id": fact_id, "title": fact["key"]}
    if mentioned_in:
        path = source_file(projects, slug, mentioned_in)
        record["mentioned_in"] = path.relative_to(projects._workspace(slug).resolve()).as_posix()
    return _add_link(projects, slug, record)


def capture_reference(projects, slug, title, excerpt, *, location="", section=""):
    title, excerpt, location = title.strip(), excerpt.strip(), location.strip()
    if not title or not excerpt:
        raise ValueError("Give the source a title and paste the evidence to capture.")
    record = {"kind": "excerpt", "title": title, "excerpt": excerpt[:12000], "section": section.strip()}
    if location:
        parsed = urlsplit(location)
        if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
            record["url"] = location
        else:
            path = source_file(projects, slug, location)
            record.update(target=slug, path=path.relative_to(projects._workspace(slug).resolve()).as_posix())
    return _add_link(projects, slug, record)


def bookmark_search(projects, slug, query):
    if not query.strip():
        raise ValueError("Enter a search to bookmark.")
    return _add_link(projects, slug, {"kind": "search", "title": query.strip(), "query": query.strip()})


def backlinks(projects, target, *, fact_id="", path=""):
    matches = []
    for project in projects.list_projects():
        slug = project["slug"]
        for link in project_links(projects, slug):
            if link.get("target") == target and _same_source(projects, link) and (
                    (fact_id and link.get("fact_id") == fact_id) or (path and link.get("path") == path)):
                matches.append({"project": project["name"], "slug": slug, "link": link})
    return matches


def suggested_mentions(projects, slug, name, alias=""):
    """Suggest workspace text matches for review. Saving the link requires a separate action."""
    terms = {projects._fact_key(value) for value in (name, alias) if projects._fact_key(value)}
    paths = set()
    for term in terms:
        for row in projects.search_project(term, slug=slug, limit=10):
            # Normalized the way the term was, so "rail α" matches (bug hunt 2026-12-13: an ASCII-only filter
            # dropped every letter outside a-z).
            normalized = " ".join(projects._fact_key(word) for word in row["content"].split() if projects._fact_key(word))
            if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", normalized):
                paths.add(row["path"])
    return sorted(paths)[:8]


def set_handoff_bookmark(projects, slug, record_id, enabled):
    records = project_links(projects, slug)
    for record in records:
        if record["id"] == record_id and record["kind"] != "search":
            if enabled:
                record["handoff"] = True
            else:
                record.pop("handoff", None)
            _atomic_write_json(projects.project_dir(slug) / "links.json", records)
            return
    raise ValueError("Choose a fact or reference bookmark.")


def handoff_bookmarks(projects, slug):
    lines = []
    for record in project_links(projects, slug):
        if record.get("handoff"):
            try:
                excerpt = reference_content(projects, record)
            except (OSError, ValueError):
                continue
            if excerpt:
                lines.append(f"{record['title']}: {' '.join(excerpt.split())[:280]}")
                if len(lines) == 3:
                    break
    return "Owner-selected handoff bookmarks (source excerpts):\n" + "\n".join(lines) if lines else ""


def reference_content(projects, record):
    """The captured passage or the current explicitly linked record."""
    if "excerpt" in record:
        return record["excerpt"]
    if not _same_source(projects, record):
        raise FileNotFoundError("The linked project is gone.")
    if record.get("kind") == "file":
        return _passage(source_file(projects, record["target"], record["path"]), record.get("section", ""))
    if record.get("kind") == "fact":
        for fact in projects.project_facts(record["target"], include_superseded=True):
            if fact.get("id") == record["fact_id"]:
                value = f"{fact['value']} {fact.get('units', '')}".rstrip()
                return f"{fact['key']}: {value} ({fact['status']})"
    return ""


def linked_context(projects, slug, query, *, limit=1000):
    """Offer explicitly linked evidence relevant to this turn within a separate small budget."""
    terms = set(re.findall(r"[\w-]{4,}", str(query).casefold())) - _COMMON
    if not terms or limit < 150:
        return ""
    best = []
    for record in project_links(projects, slug):
        if record.get("kind") == "search":
            continue
        title = record.get("title", "")
        keys = set(re.findall(r"[\w-]{4,}", title.casefold()))
        if not terms & keys:
            continue
        try:
            text = reference_content(projects, record)
        except (OSError, ValueError):
            continue
        if text:
            source = _source_label(projects, record)
            if record.get("revision"):
                source += " (pinned revision)"
            best.append((len(terms & keys), f"{title} — {source}\n{text[:650]}"))
    best.sort(reverse=True)
    if not best:
        return ""
    return ("Linked reference excerpts (historical evidence; current project facts take precedence):\n"
            + "\n\n".join(piece for _, piece in best[:2]))[:limit]


def source_file(projects, slug, name):
    """A file inside the project's workspace, including when the input is a relative path."""
    if not _project_exists(projects, slug):
        raise FileNotFoundError("The source project no longer exists.")
    workspace = projects._workspace(slug).resolve()
    path = (workspace / name).resolve()
    if not path.is_relative_to(workspace) or not path.is_file():
        raise ValueError("Choose an existing file in this project.")
    return path


def source_message(projects, store, slug, message_id):
    if store is None:
        return None
    metadata = projects._read_metadata(slug)
    import_key = metadata.get("chat_import_key")
    rows = store.messages_after(message_id - 1, before_id=message_id, limit=1,
                               project_slug=slug, project_id=import_key or metadata.get("project_id"),
                               since=None if import_key else metadata.get("created_at"))
    return rows[0] if rows else None


def _line(value):
    return " ".join(str(value or "").split()).replace("<", "&lt;").replace(">", "&gt;")


def export_markdown(projects, store, slug, destination):
    """Export the current project records and their history to a standalone Markdown file."""
    destination = Path(destination)
    if not projects._metadata_path(slug).is_file():
        raise FileNotFoundError("This project no longer exists.")
    metadata = projects._read_metadata(slug)
    # The saved ID when there is one; older projects have none, and the folder name is said as that (bug hunt
    # 2026-12-13: the slug was labeled as the ID).
    identity = (f"Project ID: `{_line(metadata['project_id'])}`" if metadata.get("project_id")
                else f"Project folder: `{_line(slug)}`")
    lines = [f"# {_line(metadata.get('name') or slug)}", "", identity,
             f"Status: {_line(metadata.get('status') or 'active')}", ""]
    facts = projects.project_facts(slug, include_superseded=True)
    fields = ("units", "category", "status", "setup", "conditions", "created_at")
    for heading, status in (("Current facts", "current"), ("Recorded measurements", "recorded"),
                            ("Fact history", "superseded")):
        lines.extend((f"## {heading}", ""))
        for fact in facts:
            if fact.get("status") != status:
                continue
            fact_id = _line(fact.get("id"))
            lines.extend((f'<a id="fact-{fact_id}"></a>', f"### {_line(fact.get('key'))}", "",
                          f"- Value: {_line(fact.get('value'))}"))
            for field in fields:
                if fact.get(field):
                    lines.append(f"- {field.replace('_', ' ').capitalize()}: {_line(fact[field])}")
            for item in fact.get("supersedes") or ():
                lines.append(f"- Previous value: [fact {item}](#fact-{item})")
            if fact.get("superseded_by"):
                item = fact["superseded_by"]
                lines.append(f"- Superseded by: [fact {item}](#fact-{item})")
            evidence = fact.get("evidence") or {}
            if evidence.get("path"):
                name = str(evidence["path"])
                try:
                    target = source_file(projects, slug, name)
                except (OSError, ValueError):
                    lines.append(f"- Source file: {_line(name)} (unavailable)")
                else:
                    relative = quote(os.path.relpath(target, destination.parent.resolve()))
                    lines.append(f"- Source file: [open file]({relative})")
            elif evidence.get("message_id"):
                message_id = int(evidence["message_id"])
                message = source_message(projects, store, slug, message_id)
                lines.append(f"- Source: archived chat message {message_id}")
                if message:
                    lines.extend(("", *("> " + line for line in str(message["content"]).splitlines())))
            elif evidence.get("reference_id"):
                source = next((item for item in project_links(projects, slug)
                               if item["id"] == evidence["reference_id"]), None)
                if source:
                    lines.append(f"- Source excerpt: [open reference](#reference-{source['id']})")
            elif fact.get("source"):
                lines.append(f"- Source: {_line(fact['source'])}")
            lines.append("")
    notes, _ = load_notes(projects.project_dir(slug))
    for heading, content in (("Running notes", notes), ("Project memory", projects.project_memory(slug))):
        if str(content or "").strip():
            lines.extend((f"## {heading}", "", str(content).strip(), ""))
    links = project_links(projects, slug)
    if links:
        lines.extend(("## References and bookmarks", ""))
        for link in links:
            lines.append(f'<a id="reference-{link["id"]}"></a>')
            lines.append(f"### {_line(link.get('title'))}")
            if link.get("revision"):
                lines.append(f"- Pinned excerpt revision: `{link['revision']}`")
            if link.get("section"):
                lines.append(f"- Section: {_line(link['section'])}")
            if link.get("target") and link.get("target") != slug:
                lines.append(f"- From project: {_line(_source_label(projects, link))}")
            if link.get("path"):
                try:
                    if not _same_source(projects, link):
                        raise FileNotFoundError(link["path"])
                    path = source_file(projects, link.get("target"), link["path"])
                except (OSError, ValueError):
                    lines.append("- Source file unavailable")
                else:
                    relative = quote(os.path.relpath(path, destination.parent.resolve()))
                    lines.append(f"- [Open source file]({relative})")
            if link.get("url"):
                url = quote(str(link["url"]), safe=":/?#@%=&+-._~")
                lines.append(f"- [Open source page]({url})")
            try:
                content = reference_content(projects, link)
            except (OSError, ValueError):
                content = ""
            if content:
                lines.extend(("", *("> " + line for line in content.splitlines())))
            lines.append("")
    _atomic_write_text(destination, "\n".join(lines).rstrip() + "\n")
    return destination
