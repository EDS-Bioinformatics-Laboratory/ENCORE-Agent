"""Versioned JSON storage; existing researcher memory is preserved."""

import json
import os
import tempfile
from pathlib import Path

from encore_agent.harness.permissions import ProjectAccess


class Storage:
    def __init__(self, access: ProjectAccess):
        self.access = access

    def initialize(self) -> None:
        # Preflight every managed path before making changes.
        directories = [".", "logs", "scans", "experiments", "journals", "drafts", "literature", "agents"]
        seeds = {
            "state.json": {"schema_version": 1, "project_root": str(self.access.root)},
            "experiment_lineage.json": {"schema_version": 1, "nodes": [], "edges": []},
            "research_knowledge_map.json": {"schema_version": 1, "nodes": [], "edges": []},
        }
        for name in directories + list(seeds) + ["logs/events.jsonl"]:
            self.access.state_path(name)
        for name in directories:
            self.access.state_path(name).mkdir(parents=True, exist_ok=True)
        for name, initial in seeds.items():
            if not self.access.state_path(name).exists():
                self.write_json(name, initial)

    def write_json(self, name: str, value: dict) -> None:
        target = self.access.state_path(name)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                             prefix=".tmp-", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(value, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.access.state_path(name))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
