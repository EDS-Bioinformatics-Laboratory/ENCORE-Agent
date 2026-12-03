"""Maintain the RIS index from durable literature records."""

import json
import os
import re
import tempfile
from pathlib import Path

from encore_agent.harness.contracts import CrossrefRecord
from encore_agent.harness.permissions import ProjectAccess
from encore_agent.tools.openalex import unknown_access


def _verified_paper(result: dict) -> dict | None:
    if result.get("status") == "finished" and result.get("outcome") in ("verified", "verified_external"):
        completed = next((step.get("observation") for step in reversed(result.get("history", []))
                          if step.get("action") == "finish"), None)
        if (completed and completed.get("status") == result["outcome"]
                and completed.get("verification", {}).get("status") == result["outcome"]
                and (result["outcome"] != "verified_external"
                     or completed["verification"].get("method") == "external_metadata")
                and completed.get("verified_doi") == completed["verification"].get("candidate_doi")
                and completed.get("crossref_record", {}).get("doi") == completed["verified_doi"]):
            return {**CrossrefRecord.model_validate(completed["crossref_record"]).model_dump(),
                    "open_access": result.get("open_access", unknown_access()),
                    "verification": completed["verification"]}
        return None
    return next((step["observation"]["record"] for step in reversed(result.get("history", []))
                 if step.get("choice", {}).get("action") == "crossref_lookup"
                 and step["observation"].get("verification", {}).get("status") == "verified"), None)


def _ris_fields(text: str) -> list[list[str]]:
    """Read complete RIS records; reject malformed input before writing."""
    entries = []
    current = None
    for line in text.splitlines():
        if line.startswith("TY  - "):
            if current is not None:
                raise ValueError("RIS contains an unfinished record")
            current = [line]
        elif line.startswith("ER  -"):
            if current is None or line.strip() != "ER  -":
                raise ValueError("RIS has an unexpected record terminator")
            entries.append(current)
            current = None
        elif current is not None:
            current.append(line)
        elif line.strip():
            raise ValueError("RIS contains text outside a record")
    if current is not None:
        raise ValueError("RIS contains an unfinished record")
    return entries


def _verification_note(digest: str, verification: dict) -> str:
    provenance = {"sha256": digest, **{key: verification.get(key) for key in
        ("status", "method", "matched_fields", "evidence", "conflicting_evidence")}}
    return "N1  - ENCORE-VERIFICATION: " + json.dumps(provenance, ensure_ascii=True, separators=(",", ":"))


def _write_paper_index(access: ProjectAccess, literature_dir: str, state: dict) -> None:
    """Merge saved papers into RIS while preserving other records and fields."""
    target = access.path(Path(literature_dir) / "Paper_Metadata.ris")
    backup = access.path(Path(literature_dir) / "Paper_Metadata.ris.bak")
    for path in (target, backup):
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError("Paper RIS path is not a regular file")
    previous = target.read_bytes() if target.exists() else None
    entries = _ris_fields(previous.decode("utf-8")) if previous is not None else []
    if not state["processed"] and previous is not None:
        return

    def clean(value):
        return " ".join(str(value).split())

    def values(entry, tag):
        return [line[6:].strip() for line in entry if line.startswith(tag + "  - ")]

    # A DOI identifies a publication. The content hash identifies a PDF when no DOI exists.
    generated = {}
    for digest, name in sorted(state["processed"].items()):
        record = json.loads(access.state_path(name).read_text(encoding="utf-8"))
        investigation = record["investigation"]
        if investigation.get("status") != "finished":
            continue
        paper = _verified_paper(investigation)
        if paper is None and investigation.get("outcome") != "no_doi":
            continue
        metadata = paper["metadata"] if paper else {}
        identity = investigation.get("paper_identity") or {}
        doi = paper["doi"].casefold() if paper else None
        title = (metadata.get("title") or [None])[0] if paper else identity.get("title")
        authors = metadata.get("author", []) if paper else identity.get("authors") or []
        key = ("doi", doi) if doi else ("hash", digest)
        lines = ["TY  - JOUR" if metadata.get("type") == "journal-article" or metadata.get("container-title")
                 else "TY  - GEN"]
        if title:
            lines.append(f"TI  - {clean(title)}")
        for author in authors:
            name = (", ".join(filter(None, (author.get("family"), author.get("given"))))
                    if isinstance(author, dict) else author)
            if name:
                lines.append(f"AU  - {clean(name)}")
        published = next((metadata[item] for item in ("published", "published-online", "published-print")
                          if metadata.get(item)), {})
        dates = published.get("date-parts", [[]])
        if dates and dates[0]:
            lines.append(f"PY  - {clean(dates[0][0])}")
        journal = (metadata.get("container-title") or [None])[0]
        if journal:
            lines.append(f"JO  - {clean(journal)}")
        for item, tag in (("volume", "VL"), ("issue", "IS")):
            if metadata.get(item):
                lines.append(f"{tag}  - {clean(metadata[item])}")
        pages = metadata.get("page") or metadata.get("article-number")
        if pages:
            start, separator, end = re.sub(r"[–—]", "-", clean(pages)).partition("-")
            lines.append(f"SP  - {start}")
            if separator and end:
                lines.append(f"EP  - {end}")
        if doi:
            lines.extend([f"DO  - {doi}", f"UR  - https://doi.org/{doi}"])
        markers = [f"N1  - ENCORE-SHA256: {digest}", f"N1  - ENCORE-PDF: {clean(record['source_pdf'])}"]
        if paper and paper.get("verification"):
            markers.append(_verification_note(digest, paper["verification"]))
        if key in generated:
            generated[key].extend(markers)
        else:
            generated[key] = lines + markers

    managed_tags = {"TY", "TI", "AU", "PY", "JO", "VL", "IS", "SP", "EP", "DO"}
    for key, lines in generated.items():
        doi = key[1] if key[0] == "doi" else None
        digests = set(values(lines, "N1"))
        title = values(lines, "TI")
        authors = [clean(value).casefold() for value in values(lines, "AU")]
        matches = []
        for index, entry in enumerate(entries):
            old_dois = [re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.casefold())
                        for value in values(entry, "DO")]
            old_notes = set(values(entry, "N1"))
            by_hash = bool({value for value in digests if value.startswith("ENCORE-SHA256:")} & old_notes)
            by_doi = bool(doi and doi in old_dois)
            legacy_identity = (not doi and not old_dois and not any(
                value.startswith("ENCORE-SHA256:") for value in old_notes)
                and title and values(entry, "TI") and clean(title[0]).casefold() == clean(values(entry, "TI")[0]).casefold()
                and authors == [clean(value).casefold() for value in values(entry, "AU")])
            if by_hash or by_doi or legacy_identity:
                matches.append(index)
        if not doi and len(matches) > 1:
            raise ValueError("Cannot safely match an ambiguous RIS record without a DOI")
        extras = []
        for index in matches:
            keep_continuation = False
            for line in entries[index]:
                match = re.match(r"^([A-Z0-9]{2})  - ", line)
                if match:
                    tag = match.group(1)
                    keep_continuation = (tag not in managed_tags
                        and not (tag == "UR" and line[6:].strip().lower().startswith(("https://doi.org/", "http://doi.org/")))
                        and not (tag == "N1" and line[6:].strip().startswith(("ENCORE-SHA256:", "ENCORE-PDF:", "ENCORE-VERIFICATION:"))))
                if keep_continuation and line not in extras:
                    extras.append(line)
        merged = lines + extras
        if matches:
            entries[matches[0]] = merged
            for index in reversed(matches[1:]):
                entries.pop(index)
        else:
            entries.append(merged)

    rendered = ("\n\n".join("\n".join([*entry, "ER  -"]) for entry in entries)
                + ("\n" if entries else "")).encode("utf-8")
    if previous == rendered:
        return
    for path, data in ((backup, previous), (target, rendered)):
        if data is None:
            continue
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".tmp-paper-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
