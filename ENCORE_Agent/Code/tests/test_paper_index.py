"""Offline tests for the RIS index and its existing-record preservation."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from encore_agent.harness.permissions import ProjectAccess
from encore_agent.memory.storage import Storage
from encore_agent.tools.paper_index import _write_paper_index


class PaperIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "Literature").mkdir()
        self.access = ProjectAccess(self.root)
        self.storage = Storage(self.access)
        self.storage.initialize()
        self.state = {"processed": {}, "markdown_sections": [{"digest": "old", "status": "finished"}]}
        self.ris = self.root / "Literature/Paper_Metadata.ris"

    def save_paper(self, digest, *, doi="10.1000/example", title="Original", pdf="Literature/paper.pdf"):
        paper = {"doi": doi, "apa_citation": "Example citation", "metadata": {
            "DOI": doi, "title": [title], "author": [{"family": "Smith", "given": "Alice"}],
            "published": {"date-parts": [[2024]]}, "container-title": ["Journal"]}}
        result = {"status": "finished", "outcome": "verified", "history": [{"action": "finish",
            "observation": {"status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi}, "crossref_record": paper}}]}
        name = f"literature/{digest}.json"
        self.storage.write_json(name, {"source_pdf": pdf, "sha256": digest, "investigation": result})
        self.state["processed"][digest] = name

    def write(self):
        _write_paper_index(self.access, "Literature", self.state)

    def test_creates_ris_despite_markdown_section_mismatch(self):
        markdown = self.root / "Literature/Paper_Metadata.md"
        markdown.write_bytes(b"Researcher notes\r\n## Keep\r\n")
        self.save_paper("a" * 64)
        self.write()
        self.assertEqual(markdown.read_bytes(), b"Researcher notes\r\n## Keep\r\n")
        self.assertIn("DO  - 10.1000/example", self.ris.read_text(encoding="utf-8"))
        self.assertEqual(self.state["markdown_sections"][0]["digest"], "old")

    def test_updates_metadata_and_path_and_backs_up_previous_ris(self):
        digest = "a" * 64
        self.save_paper(digest)
        self.write()
        before = self.ris.read_bytes()
        self.save_paper(digest, title="Corrected", pdf="Literature/Open Access/paper.pdf")
        self.write()
        text = self.ris.read_text(encoding="utf-8")
        self.assertIn("TI  - Corrected", text)
        self.assertNotIn("TI  - Original", text)
        self.assertIn("N1  - ENCORE-PDF: Literature/Open Access/paper.pdf", text)
        self.assertEqual((self.root / "Literature/Paper_Metadata.ris.bak").read_bytes(), before)
        self.assertEqual(text.count("ER  -"), 1)

    def test_existing_ris_entries_and_custom_notes_survive(self):
        existing = ("TY  - JOUR\nTI  - Old\nDO  - 10.1000/example\nN1  - Researcher's note\nER  -\n\n"
                    "TY  - BOOK\nTI  - External book\nID  - external-1\nER  -\n")
        self.ris.write_text(existing, encoding="utf-8")
        self.save_paper("a" * 64)
        self.write()
        text = self.ris.read_text(encoding="utf-8")
        self.assertIn("N1  - Researcher's note", text)
        self.assertIn("TI  - External book", text)
        self.assertIn("ID  - external-1", text)
        self.assertEqual(text.count("DO  - 10.1000/example"), 1)
        self.assertEqual((self.root / "Literature/Paper_Metadata.ris.bak").read_text(encoding="utf-8"), existing)
        self.write()
        self.assertEqual(self.ris.read_text(encoding="utf-8"), text)

    def test_same_doi_and_repeated_writes_do_not_duplicate_entries(self):
        self.save_paper("a" * 64, pdf="Literature/one.pdf")
        self.save_paper("b" * 64, pdf="Literature/two.pdf")
        self.write()
        self.write()
        text = self.ris.read_text(encoding="utf-8")
        self.assertEqual(text.count("DO  - 10.1000/example"), 1)
        self.assertIn("ENCORE-PDF: Literature/one.pdf", text)
        self.assertIn("ENCORE-PDF: Literature/two.pdf", text)

    def test_external_status_with_wrong_verification_method_is_not_indexed(self):
        digest = "a" * 64
        self.save_paper(digest)
        path = self.access.state_path(self.state["processed"][digest])
        record = json.loads(path.read_text(encoding="utf-8"))
        investigation = record["investigation"]
        investigation["outcome"] = "verified_external"
        observation = investigation["history"][-1]["observation"]
        observation["status"] = "verified_external"
        observation["verification"].update(status="verified_external", method="pdf_doi")
        self.storage.write_json(self.state["processed"][digest], record)
        self.write()
        self.assertNotIn("DO  - 10.1000/example", self.ris.read_text(encoding="utf-8"))

    def test_no_doi_uses_hash_and_preserves_existing_record(self):
        digest = "c" * 64
        name = f"literature/{digest}.json"
        result = {"status": "finished", "outcome": "no_doi",
                  "paper_identity": {"title": "Supplement", "authors": ["Alice Smith"]}}
        self.storage.write_json(name, {"source_pdf": "Literature/supplement.pdf", "investigation": result})
        self.state["processed"][digest] = name
        self.ris.write_text("TY  - GEN\nTI  - Supplement\nAU  - Alice Smith\nN1  - Keep\nER  -\n", encoding="utf-8")
        self.write()
        result["paper_identity"]["title"] = "Supplement corrected"
        self.storage.write_json(name, {"source_pdf": "Literature/supplement.pdf", "investigation": result})
        self.write()
        text = self.ris.read_text(encoding="utf-8")
        self.assertEqual(text.count("ER  -"), 1)
        self.assertIn("TI  - Supplement corrected", text)
        self.assertIn("N1  - Keep", text)
        self.assertNotIn("DO  -", text)

    def test_malformed_ris_is_not_overwritten(self):
        original = b"TY  - JOUR\nTI  - unfinished\n"
        self.ris.write_bytes(original)
        self.save_paper("a" * 64)
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(self.ris.read_bytes(), original)

    def test_failed_replacement_preserves_original_and_backup(self):
        self.save_paper("a" * 64)
        self.write()
        before = self.ris.read_bytes()
        self.save_paper("a" * 64, title="Corrected")
        replace = os.replace
        def fail_target(source, destination):
            if destination == self.ris:
                raise OSError("simulated failure")
            return replace(source, destination)
        with patch("encore_agent.tools.paper_index.os.replace", side_effect=fail_target):
            with self.assertRaises(OSError):
                self.write()
        self.assertEqual(self.ris.read_bytes(), before)
        self.assertEqual((self.root / "Literature/Paper_Metadata.ris.bak").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
