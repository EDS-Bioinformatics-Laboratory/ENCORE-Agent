import os
import stat
from collections import Counter
from pathlib import Path

from encore_agent.encore.structure import EXCLUDED_DIRECTORIES, classify, is_experiment
from encore_agent.harness.logging import EventLog, utc_now
from encore_agent.harness.permissions import ProjectAccess


def scan_project(access: ProjectAccess, log: EventLog,
                 relative_root: Path = Path(".")) -> dict:
    files, experiments, skipped, errors = [], [], [], []
    pending = [relative_root]
    while pending:
        relative = pending.pop()
        try:
            with os.scandir(access.path(relative)) as entries:
                children = sorted(entries, key=lambda entry: entry.name.lower())
            for entry in children:
                child = relative / entry.name
                name = child.as_posix()
                try:
                    path = access.path(child)
                    metadata = path.lstat()
                    if stat.S_ISDIR(metadata.st_mode):
                        if entry.name.lower() in EXCLUDED_DIRECTORIES:
                            skipped.append({"path": name, "reason": "excluded directory"})
                            continue
                        if is_experiment(child):
                            experiments.append(name)
                        pending.append(child)
                    elif stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1:
                        files.append({"path": name, "category": classify(child),
                                      "size_bytes": metadata.st_size, "modified_ns": metadata.st_mtime_ns})
                        log.record("file_observed", path=name)
                    else:
                        skipped.append({"path": name, "reason": "special or hard-linked file"})
                except (OSError, ValueError) as exc:
                    errors.append({"path": name, "error": str(exc)})
                    log.record("scan_entry_error", path=name, error=str(exc))
        except (OSError, ValueError) as exc:
            errors.append({"path": relative.as_posix(), "error": str(exc)})
            log.record("scan_directory_error", path=relative.as_posix(), error=str(exc))
    files.sort(key=lambda item: item["path"])
    return {"schema_version": 1, "scanned_at": utc_now(), "project_root": str(access.root),
            "complete": not errors, "classification": "heuristic", "experiments": sorted(experiments),
            "counts": dict(sorted(Counter(item["category"] for item in files).items())),
            "files": files, "skipped": skipped, "errors": errors}


def reconcile_pdfs(report: dict, previous: dict | None) -> tuple[dict, list[str], list[str]]:
    """Update durable PDF bookmarks and emit stable addition/deletion events.

    Pending additions and missing-file events remain in state until a later
    Markdown update acknowledges them. Only complete scans may change state.
    """
    if not report["complete"]:
        raise ValueError("Cannot update PDF watch state from an incomplete scan")
    current = {item["path"]: [item["size_bytes"], item["modified_ns"]]
               for item in report["files"] if item["path"].lower().endswith(".pdf")}
    if previous is None:
        return {"schema_version": 2, "observed": current, "announced": {},
                "pending": current.copy(), "missing": {}, "absent_once": {}}, [], []
    if not isinstance(previous, dict) or not isinstance(previous.get("observed"), dict):
        raise ValueError("Invalid PDF watch state")
    if previous.get("schema_version") == 1 and isinstance(previous.get("reported"), dict):
        # The old inventory tracked sightings, not completed Markdown records.
        # Treat all PDFs as unfinished when upgrading it.
        previous = {"schema_version": 2, "observed": previous["observed"],
                    "announced": {}, "pending": current.copy(), "missing": {}, "absent_once": {}}
    if (previous.get("schema_version") != 2 or any(
        not isinstance(previous.get(key), dict)
        for key in ("announced", "pending", "missing", "absent_once")
    )):
        raise ValueError("Invalid PDF watch state")
    observed = previous["observed"]
    announced = previous["announced"]
    additions = sorted(path for path, signature in current.items()
                       if observed.get(path) == signature and announced.get(path) != signature)
    next_announced = {path: signature for path, signature in current.items()
                      if announced.get(path) == signature or path in additions}
    pending = {path: signature for path, signature in previous["pending"].items()
               if current.get(path) == signature}
    for path, signature in current.items():
        if observed.get(path) != signature:
            pending[path] = signature
    absent_once = {path: signature for path, signature in previous["absent_once"].items()
                   if path not in current and path not in previous["missing"]}
    deletions = sorted(absent_once)
    absent_once.update({path: signature for path, signature in observed.items()
                        if path not in current and path not in previous["missing"]})
    missing = {path: signature for path, signature in previous["missing"].items()
               if path not in current}
    missing.update({path: absent_once.pop(path) for path in deletions})
    return {"schema_version": 2, "observed": current, "announced": next_announced,
            "pending": pending, "missing": missing, "absent_once": absent_once}, additions, deletions
