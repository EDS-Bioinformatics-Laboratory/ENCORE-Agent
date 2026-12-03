import contextlib
import io
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError

from encore_agent.cli import main
from encore_agent.harness.logging import EventLog
from encore_agent.harness.permissions import ProjectAccess, ProjectAccessError
from encore_agent.harness.runtime import (
    investigate_literature, poll_literature_once, retry_failed_literature, run_structured_literature_investigation, scan, watch_literature,
)
from encore_agent.memory.storage import Storage
from encore_agent.monitoring.scanner import reconcile_pdfs
from encore_agent.tools.project_files import ProjectFiles


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()

    def put(self, name, content="example"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_scan_classifies_and_preserves_memory(self):
        self.put("experiments/E01/data/sample.csv")
        self.put("experiments/E01/results/table.csv")
        self.put("scripts/analysis.py")
        self.put("literature/article.pdf")
        self.put(".venv/ignored.py")
        report = scan(str(self.root))
        self.assertTrue(report["complete"])
        self.assertEqual(report["experiments"], ["experiments/E01"])
        self.assertEqual(report["counts"], {"code": 1, "data": 1, "literature": 1, "results": 1})
        memory = self.put(".agent/experiment_lineage.json", '{"custom": true}')
        second = scan(str(self.root))
        self.assertEqual(report["files"], second["files"])
        self.assertEqual(memory.read_text(), '{"custom": true}')
        self.assertEqual(len(list((self.root / ".agent/scans").glob("*.json"))), 3)
        events = [json.loads(line) for line in (self.root / ".agent/logs/events.jsonl").read_text().splitlines()]
        self.assertEqual(sum(event["event"] == "scan_finished" for event in events), 2)

    def test_boundary_rejects_traversal_and_absolute_paths(self):
        access = ProjectAccess(self.root)
        for path in ["../outside.txt", "data/../../outside.txt", str(self.root / "file")]:
            with self.subTest(path=path), self.assertRaises(ProjectAccessError):
                access.path(path)

    def test_invalid_root_does_not_get_created(self):
        missing = self.root / "missing"
        with self.assertRaises(FileNotFoundError):
            scan(str(missing))
        self.assertFalse(missing.exists())

    def test_read_tool_limit_and_audit(self):
        self.put("notes.txt", "hello")
        access = ProjectAccess(self.root)
        Storage(access).initialize()
        files = ProjectFiles(access, EventLog(access))
        self.assertEqual(files.read_text("notes.txt"), "hello")
        with self.assertRaises(ValueError):
            files.read_text("notes.txt", max_bytes=2)
        with self.assertRaises(ProjectAccessError):
            files.read_text("../outside")
        events = (self.root / ".agent/logs/events.jsonl").read_text()
        self.assertIn('"file_read"', events)
        self.assertIn('"file_read_error"', events)
        self.assertNotIn("hello", events)

    def test_linked_storage_rejected(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        try:
            (self.root / ".agent").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Symbolic-link creation is not permitted")
        with self.assertRaises(ProjectAccessError):
            scan(str(self.root))
        self.assertEqual(list(outside.iterdir()), [])

    def test_hard_link_is_not_read(self):
        original = Path(self.temp.name) / "secret.txt"
        original.write_text("secret")
        try:
            os.link(original, self.root / "linked.txt")
        except OSError:
            self.skipTest("Hard links unavailable")
        report = scan(str(self.root))
        self.assertEqual(report["files"], [])
        access = ProjectAccess(self.root)
        with self.assertRaises(ProjectAccessError):
            ProjectFiles(access, EventLog(access)).read_text("linked.txt")

    def test_cli_json_and_error_status(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["scan", str(self.root), "--json"]), 0)
        self.assertTrue(json.loads(output.getvalue())["complete"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["scan", str(self.root / "missing")]), 1)

    def test_cli_investigate_summarizes_without_printing_page_text(self):
        result = {"status": "finished", "history": [
            {"action": "analyze_pdf", "arguments": {"page_numbers": [1]},
             "observation": {"text": "Private paper text"}},
            {"action": "finish", "arguments": {}, "observation": None}]}
        task = {"investigation": result, "stages": {"overall": "completed", "ris_update": "updated"}}
        output = io.StringIO()
        with patch("encore_agent.cli.investigate_literature", return_value=task) as run:
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["investigate", str(self.root), "paper.pdf"]), 0)
        run.assert_called_once_with(str(self.root), "paper.pdf")
        self.assertIn("Status: finished", output.getvalue())
        self.assertIn("analyze_pdf", output.getvalue())
        self.assertNotIn("Private paper text", output.getvalue())
        output = io.StringIO()
        with patch("encore_agent.cli.investigate_literature", return_value={"investigation": {**result, "status": "limit_reached"}, "stages": {"overall": "incomplete"}}):
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["investigate", str(self.root), "paper.pdf", "--json"]), 2)
        self.assertEqual(json.loads(output.getvalue())["investigation"]["status"], "limit_reached")
        with patch("encore_agent.cli.investigate_literature", return_value=task) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["investigate-structured", str(self.root), "paper.pdf"]), 0)
        run.assert_called_once_with(str(self.root), "paper.pdf")

    def test_direct_investigation_classifies_files_and_updates_ris_without_duplicates(self):
        paper = self.root / "Literature" / "paper.pdf"
        paper.parent.mkdir()
        paper.write_bytes(b"%PDF-example")
        doi = "10.1000/example"
        record = {"doi": doi, "apa_citation": "Example citation", "metadata": {
            "DOI": doi, "title": ["Example"], "author": [{"family": "Smith", "given": "Alice"}]}}
        result = {"status": "finished", "outcome": "verified", "history": [{"action": "finish",
            "arguments": {}, "observation": {"status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi}, "crossref_record": record}}]}
        oa = {"status": "open_access", "oa_type": "gold", "oa_url": None, "source": "OpenAlex"}
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
             patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa):
            task = investigate_literature(str(self.root), "Literature/paper.pdf")
            self.assertEqual(task["stages"]["overall"], "completed")
            self.assertEqual(task["stages"]["access_classification"], "open_access")
            self.assertEqual(task["stages"]["ris_update"], "updated")
            filed = task["stages"]["current_pdf"]
            self.assertTrue((self.root / filed).is_file())
            second = investigate_literature(str(self.root), filed)
        self.assertEqual(second["stages"]["current_pdf"], filed)
        self.assertEqual(second["stages"]["overall"], "completed")
        self.assertEqual(second["stages"]["ris_update"], "unchanged")
        ris = (paper.parent / "Paper_Metadata.ris").read_text(encoding="utf-8")
        self.assertEqual(ris.count("DO  - " + doi), 1)
        self.assertIn("ENCORE-PDF: " + filed, ris)
        saved = json.loads((self.root / ".agent" / second["record"]).read_text(encoding="utf-8"))
        self.assertEqual(len(saved["previous_investigations"]), 1)
        state = json.loads((self.root / ".agent/literature/monitor_state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["processed"][saved["sha256"]], second["record"])
        self.assertEqual(state["schema_version"], 1)

    def test_external_verification_direct_and_watcher_share_postprocessing(self):
        doi = "10.1000/external"
        verification = {"status": "verified_external", "candidate_doi": doi, "method": "external_metadata",
            "matched_fields": ["title", "first_author", "journal"],
            "evidence": [{"source": "page_text", "page_number": 1, "block_id": "p1-b0001", "field": None}],
            "conflicting_evidence": [], "reasons": ["doi_not_in_pdf_evidence"]}
        paper_record = {"doi": doi, "apa_citation": "Example.", "metadata": {
            "DOI": doi, "title": ["A Study"], "author": [{"family": "Smith", "given": "Alice"}]}}
        result = {"status": "finished", "outcome": "verified_external", "history": [{"action": "finish",
            "arguments": {}, "observation": {"status": "verified_external", "verified_doi": doi,
                "verification": verification, "crossref_record": paper_record}}]}
        oa = {"status": "open_access", "oa_type": "gold", "oa_url": None, "source": "OpenAlex"}
        for mode in ("direct", "watcher"):
            with self.subTest(mode=mode):
                root = self.root / mode
                literature = root / "Literature"
                literature.mkdir(parents=True)
                ris = literature / "Paper_Metadata.ris"
                old_ris = "TY  - JOUR\nDO  - 10.1000/external\nN1  - Research note\nER  -\n"
                ris.write_text(old_ris, encoding="utf-8")
                if mode == "watcher":
                    poll_literature_once(str(root), interval=1, now_ns=0)
                writer = PdfWriter()
                writer.add_blank_page(width=612, height=792)
                with (literature / "paper.pdf").open("wb") as stream:
                    writer.write(stream)
                writer.close()
                with patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa) as lookup:
                    if mode == "direct":
                        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result):
                            task = investigate_literature(str(root), "Literature/paper.pdf")
                    else:
                        dispatch = lambda root, path: result
                        poll_literature_once(str(root), interval=1, now_ns=1_000_000_000, dispatcher=dispatch)
                        task = poll_literature_once(str(root), interval=1, now_ns=2_000_000_000, dispatcher=dispatch)[0]
                lookup.assert_called_once_with(doi)
                self.assertEqual(task["stages"]["doi_verification"], "verified_external")
                self.assertEqual(task["stages"]["access_classification"], "open_access")
                self.assertEqual(task["stages"]["pdf_filing"], "not_required")
                self.assertEqual(task["stages"]["ris_update"], "updated")
                self.assertEqual(task["stages"]["overall"], "completed")
                self.assertTrue((literature / "paper.pdf").exists())
                self.assertFalse((literature / "Open Access").exists())
                text = ris.read_text(encoding="utf-8")
                self.assertIn("N1  - Research note", text)
                self.assertEqual(text.count("DO  - " + doi), 1)
                line = next(line for line in text.splitlines() if line.startswith("N1  - ENCORE-VERIFICATION: "))
                provenance = json.loads(line.split(": ", 1)[1])
                self.assertEqual(provenance["status"], "verified_external")
                self.assertEqual(provenance["method"], "external_metadata")
                self.assertEqual(provenance["evidence"], verification["evidence"])
                self.assertEqual(provenance["matched_fields"], verification["matched_fields"])
                self.assertEqual((literature / "Paper_Metadata.ris.bak").read_text(encoding="utf-8"), old_ris)
                saved = json.loads((root / ".agent" / task["record"]).read_text(encoding="utf-8"))
                self.assertEqual(saved["investigation"]["history"][-1]["observation"]["verification"], verification)
                if mode == "direct":
                    with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
                         patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa):
                        again = investigate_literature(str(root), "Literature/paper.pdf")
                    self.assertEqual(again["stages"]["ris_update"], "unchanged")
                    self.assertEqual(again["stages"]["overall"], "completed")
                    with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
                         patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa), \
                         patch("encore_agent.harness.runtime._write_paper_index", side_effect=OSError("failure")):
                        failed = investigate_literature(str(root), "Literature/paper.pdf")
                    self.assertEqual(failed["stages"]["ris_update"], "failed")
                    self.assertEqual(failed["stages"]["overall"], "incomplete")
                    ris.write_text("\n".join(line for line in ris.read_text(encoding="utf-8").splitlines()
                                             if not line.startswith("N1  - ENCORE-VERIFICATION:")) + "\n", encoding="utf-8")
                    with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
                         patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa), \
                         patch("encore_agent.harness.runtime._write_paper_index", return_value=None):
                        skipped = investigate_literature(str(root), "Literature/paper.pdf")
                    self.assertEqual(skipped["stages"]["ris_update"], "skipped")
                    self.assertEqual(skipped["stages"]["overall"], "incomplete")
                    unknown = {"status": "unknown", "oa_type": "unknown", "oa_url": None, "source": "OpenAlex"}
                    with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
                         patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=unknown):
                        unresolved = investigate_literature(str(root), "Literature/paper.pdf")
                    self.assertEqual(unresolved["stages"]["pdf_filing"], "not_required")
                    self.assertEqual(unresolved["stages"]["access_classification"], "unknown")
                    self.assertEqual(unresolved["stages"]["overall"], "incomplete")

    def test_direct_investigation_preserves_updated_watcher_state(self):
        paper = self.root / "Literature" / "paper.pdf"
        paper.parent.mkdir()
        paper.write_bytes(b"%PDF-example")
        storage = Storage(ProjectAccess(self.root))
        storage.initialize()
        other = "literature/other.json"
        storage.write_json(other, {"investigation": {"status": "blocked"}})
        state = {"schema_version": 1, "observed": {"other.pdf": {"signature": [1, 2]}},
                 "processed": {"other": other}, "retry": {"other": True},
                 "ignored": {"other.pdf": [1, 2]}, "auto_retry_attempts": {"other": 1}, "custom": "keep"}
        storage.write_json("literature/monitor_state.json", state)
        doi = "10.1000/example"
        record = {"doi": doi, "apa_citation": "Citation", "metadata": {"DOI": doi, "title": ["Example"]}}
        result = {"status": "finished", "outcome": "verified", "history": [{"action": "finish",
            "observation": {"status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi}, "crossref_record": record}}]}
        def investigate(root, path):
            state["custom"] = "updated during investigation"
            storage.write_json("literature/monitor_state.json", state)
            return result
        oa = {"status": "unknown", "oa_type": "unknown", "oa_url": None, "source": "OpenAlex"}
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", side_effect=investigate), \
             patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa):
            task = investigate_literature(str(self.root), "Literature/paper.pdf")
        saved = json.loads((self.root / ".agent/literature/monitor_state.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["custom"], "updated during investigation")
        for key in ("observed", "ignored", "retry", "auto_retry_attempts"):
            self.assertEqual(saved[key], state[key])
        self.assertEqual(saved["processed"]["other"], other)
        self.assertIn(task["record"], saved["processed"].values())

    def test_direct_investigation_reports_skipped_when_ris_entry_missing(self):
        paper = self.root / "Literature" / "paper.pdf"
        paper.parent.mkdir()
        paper.write_bytes(b"%PDF-example")
        (paper.parent / "Paper_Metadata.ris").write_text("TY  - JOUR\nDO  - 10.1000/other\nER  -\n", encoding="utf-8")
        doi = "10.1000/example"
        record = {"doi": doi, "apa_citation": "Citation", "metadata": {"DOI": doi, "title": ["Example"]}}
        result = {"status": "finished", "outcome": "verified", "history": [{"action": "finish",
            "observation": {"status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi}, "crossref_record": record}}]}
        oa = {"status": "open_access", "oa_type": "gold", "oa_url": None, "source": "OpenAlex"}
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
             patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa), \
             patch("encore_agent.harness.runtime._write_paper_index", return_value=None):
            task = investigate_literature(str(self.root), "Literature/paper.pdf")
        self.assertEqual(task["stages"]["ris_update"], "skipped")
        self.assertEqual(task["stages"]["overall"], "incomplete")

    def test_direct_investigation_reports_unknown_access_and_ris_failure(self):
        paper = self.root / "Literature" / "paper.pdf"
        paper.parent.mkdir()
        paper.write_bytes(b"%PDF-example")
        doi = "10.1000/example"
        record = {"doi": doi, "apa_citation": "Example citation", "metadata": {"DOI": doi, "title": ["Example"]}}
        result = {"status": "finished", "outcome": "verified", "history": [{"action": "finish",
            "arguments": {}, "observation": {"status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi}, "crossref_record": record}}]}
        oa = {"status": "unknown", "oa_type": "unknown", "oa_url": None, "source": "OpenAlex"}
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
             patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa), \
             patch("encore_agent.harness.runtime._write_paper_index", side_effect=OSError("failure")):
            task = investigate_literature(str(self.root), "Literature/paper.pdf")
        self.assertEqual(task["stages"]["investigation"], "finished")
        self.assertEqual(task["stages"]["access_classification"], "unknown")
        self.assertEqual(task["stages"]["ris_update"], "failed")
        self.assertEqual(task["stages"]["overall"], "incomplete")
        self.assertTrue(paper.exists())
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result), \
             patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value=oa):
            task = investigate_literature(str(self.root), "Literature/paper.pdf")
        self.assertEqual(task["stages"]["ris_update"], "updated")
        self.assertEqual(task["stages"]["access_classification"], "unknown")
        self.assertEqual(task["stages"]["overall"], "incomplete")

    def test_direct_unverified_investigation_does_not_run_postprocessing(self):
        paper = self.root / "paper.pdf"
        paper.write_bytes(b"%PDF-example")
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation",
                   return_value={"status": "incomplete", "outcome": "unresolved", "history": []}), \
             patch("encore_agent.harness.runtime.OpenAlexTool.lookup") as lookup:
            task = investigate_literature(str(self.root), "paper.pdf")
        lookup.assert_not_called()
        self.assertEqual(task["stages"]["overall"], "incomplete")
        self.assertEqual(task["stages"]["ris_update"], "not_attempted")

    def test_watcher_default_dispatches_structured_investigation(self):
        literature = self.root / "Literature"
        literature.mkdir()
        poll_literature_once(str(self.root), interval=1, now_ns=0)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with (literature / "new.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        result = {"status": "blocked", "outcome": "unresolved", "history": []}
        with patch("encore_agent.harness.runtime.run_structured_literature_investigation", return_value=result) as run:
            poll_literature_once(str(self.root), interval=1, now_ns=1_000_000_000)
            dispatched = poll_literature_once(str(self.root), interval=1, now_ns=2_000_000_000)
        run.assert_called_once_with(str(self.root), "Literature/new.pdf", event_sink=None)
        self.assertEqual(dispatched[0]["result"], result)

    def test_watcher_cli_accepts_default_and_structured_alias(self):
        with patch("encore_agent.cli.watch_literature") as watch:
            self.assertEqual(main(["watch-literature", str(self.root)]), 0)
            watch.assert_called_with(str(self.root), interval=60, literature_dir="Literature")
            self.assertEqual(main(["watch-literature", str(self.root), "--structured"]), 0)
            watch.assert_called_with(str(self.root), interval=60, literature_dir="Literature", structured=True)

    def test_pdf_bookmarks_and_confirmed_inventory_events(self):
        report = {"complete": True, "files": [
            {"path": "papers/existing.pdf", "size_bytes": 100, "modified_ns": 1}]}
        state, new, removed = reconcile_pdfs(report, None)
        self.assertEqual((new, removed), ([], []))
        self.assertIn("papers/existing.pdf", state["pending"])
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(new, ["papers/existing.pdf"])
        report["files"].append({"path": "papers/new.PDF", "size_bytes": 10, "modified_ns": 2})
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(new, [])
        self.assertIn("papers/new.PDF", state["pending"])
        report["files"][1]["size_bytes"] = 20
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(new, [])
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(new, ["papers/new.PDF"])
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual((new, removed), ([], []))
        report["files"].pop()
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(removed, [])
        report["files"].append({"path": "papers/new.PDF", "size_bytes": 20, "modified_ns": 2})
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(removed, [])
        report["files"].pop()
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(removed, [])
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(removed, ["papers/new.PDF"])
        self.assertIn("papers/new.PDF", state["missing"])
        self.assertNotIn("papers/new.PDF", state["pending"])
        state, new, removed = reconcile_pdfs(report, state)
        self.assertEqual(removed, [])
        with self.assertRaises(ValueError):
            reconcile_pdfs({"complete": False, "files": []}, state)

    def test_literature_event_dispatches_once_and_survives_restart(self):
        literature = self.root / "Literature"
        literature.mkdir()
        self.assertEqual(poll_literature_once(str(self.root), interval=2, now_ns=0,
                                              dispatcher=lambda root, path: None), [])
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with (literature / "new.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        self.put("Literature/notes.txt", "ignore")
        self.put("Literature/.copy.pdf", "temporary")
        self.put("Literature/paper.part.pdf", "temporary")
        dispatched = []
        events = []
        def dispatch(root, path):
            dispatched.append((root, path))
            return {"status": "finished", "history": [], "page_reads": 0,
                    "crossref_lookups": 0, "missing_fields": []}
        sink = lambda event, details: events.append((event, details))
        self.assertEqual(poll_literature_once(str(self.root), interval=2, now_ns=1_000_000_000,
                                              dispatcher=dispatch, event_sink=sink), [])
        result = poll_literature_once(str(self.root), interval=2, now_ns=3_000_000_000,
                                      dispatcher=dispatch, event_sink=sink)
        self.assertEqual(dispatched, [(str(self.root), "Literature/new.pdf")])
        self.assertEqual([event for event, _ in events], ["PAPER_ADDED"])
        self.assertEqual(result[0]["result"]["status"], "finished")
        self.assertTrue((self.root / ".agent" / result[0]["record"]).is_file())
        self.assertEqual(poll_literature_once(str(self.root), interval=2, now_ns=4_000_000_000,
                                              dispatcher=dispatch), [])
        (literature / "renamed.pdf").write_bytes((literature / "new.pdf").read_bytes())
        outside = self.root / "Other"
        outside.mkdir()
        (outside / "outside.pdf").write_bytes((literature / "new.pdf").read_bytes())
        poll_literature_once(str(self.root), interval=2, now_ns=5_000_000_000,
                             dispatcher=dispatch)
        self.assertEqual(poll_literature_once(str(self.root), interval=2,
                                              now_ns=7_000_000_000, dispatcher=dispatch), [])
        self.assertEqual(dispatched, [(str(self.root), "Literature/new.pdf")])

    def test_completed_pdf_skips_parser_after_poll_and_restart_but_modified_pdf_runs(self):
        literature = self.root / "Literature"
        literature.mkdir()
        poll_literature_once(str(self.root), interval=1, now_ns=0)
        paper = literature / "study.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with paper.open("wb") as stream:
            writer.write(stream)
        writer.close()
        calls = []
        def dispatch(root, path):
            calls.append(path)
            return {"status": "finished", "history": []}
        poll_literature_once(str(self.root), interval=1, now_ns=1_000_000_000,
                             dispatcher=dispatch)
        with patch("encore_agent.harness.runtime.PdfReader", wraps=PdfReader) as parser:
            poll_literature_once(str(self.root), interval=1, now_ns=2_000_000_000,
                                 dispatcher=dispatch)
            self.assertEqual(parser.call_count, 1)
        with patch("encore_agent.harness.runtime.PdfReader", side_effect=AssertionError(
                "Unchanged PDF was parsed")):
            poll_literature_once(str(self.root), interval=1, now_ns=3_000_000_000,
                                 dispatcher=dispatch)
            poll_literature_once(str(self.root), interval=1, now_ns=4_000_000_000,
                                 dispatcher=dispatch)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.add_metadata({"/Title": "Revised"})
        with paper.open("wb") as stream:
            writer.write(stream)
        writer.close()
        poll_literature_once(str(self.root), interval=1, now_ns=5_000_000_000,
                             dispatcher=dispatch)
        poll_literature_once(str(self.root), interval=1, now_ns=6_000_000_000,
                             dispatcher=dispatch)
        self.assertEqual(calls, ["Literature/study.pdf", "Literature/study.pdf"])

    def test_explicit_retry_parses_unchanged_pdf_and_parser_errors_are_logged(self):
        literature = self.root / "Literature"
        literature.mkdir()
        poll_literature_once(str(self.root), interval=1, now_ns=0)
        paper = literature / "study.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with paper.open("wb") as stream:
            writer.write(stream)
        writer.close()
        calls = []
        def dispatch(root, path):
            calls.append(path)
            return {"status": "blocked" if len(calls) == 1 else "finished", "history": []}
        poll_literature_once(str(self.root), interval=1, now_ns=1_000_000_000,
                             dispatcher=dispatch)
        poll_literature_once(str(self.root), interval=1, now_ns=2_000_000_000,
                             dispatcher=dispatch)
        self.assertEqual(retry_failed_literature(str(self.root), pdf_path="Literature/study.pdf"),
                         ["Literature/study.pdf"])
        with patch("encore_agent.harness.runtime.PdfReader", side_effect=PyPdfError(
                "fixture parser failure")) as parser:
            self.assertEqual(poll_literature_once(str(self.root), interval=1,
                                                  now_ns=3_000_000_000,
                                                  dispatcher=dispatch), [])
            parser.assert_called_once()
        events = (self.root / ".agent/logs/events.jsonl").read_text(encoding="utf-8")
        self.assertIn('"event": "paper_monitor_error"', events)
        def warned_reader(data):
            logging.getLogger("pypdf").warning("fixture parser warning")
            return PdfReader(data)
        with patch("encore_agent.harness.runtime.PdfReader", side_effect=warned_reader), \
                self.assertLogs("pypdf", level="WARNING") as warnings:
            poll_literature_once(str(self.root), interval=1, now_ns=4_000_000_000,
                                 dispatcher=dispatch)
        self.assertIn("fixture parser warning", warnings.output[0])
        self.assertEqual(calls, ["Literature/study.pdf", "Literature/study.pdf"])

    def test_incomplete_copy_waits_for_complete_stable_pdf(self):
        literature = self.root / "Literature"
        literature.mkdir()
        poll_literature_once(str(self.root), interval=2, now_ns=0,
                             dispatcher=lambda root, path: None)
        paper = literature / "copy.pdf"
        paper.write_bytes(b"%PDF-1.7\nunfinished")
        dispatched = []
        def dispatch(root, path):
            dispatched.append(path)
            return {"status": "incomplete", "history": [], "page_reads": 0,
                    "crossref_lookups": 0, "missing_fields": ["doi"]}
        self.assertEqual(poll_literature_once(str(self.root), interval=2, now_ns=1_000_000_000,
                                              dispatcher=dispatch), [])
        self.assertEqual(poll_literature_once(str(self.root), interval=2, now_ns=3_000_000_000,
                                              dispatcher=dispatch), [])
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with paper.open("wb") as stream:
            writer.write(stream)
        writer.close()
        self.assertEqual(poll_literature_once(str(self.root), interval=2, now_ns=4_000_000_000,
                                              dispatcher=dispatch), [])
        self.assertEqual(len(poll_literature_once(str(self.root), interval=2,
                                                  now_ns=6_000_000_000, dispatcher=dispatch)), 1)
        self.assertEqual(dispatched, ["Literature/copy.pdf"])

    def test_existing_pdf_is_startup_inventory_not_new_event(self):
        literature = self.root / "Literature"
        literature.mkdir()
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with (literature / "existing.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        dispatched = []
        def dispatch(root, path):
            dispatched.append(path)
            return {"status": "finished", "history": [], "page_reads": 0,
                    "crossref_lookups": 0, "missing_fields": []}
        for now in (0, 1_000_000_000, 2_000_000_000):
            self.assertEqual(poll_literature_once(str(self.root), interval=1,
                                                  now_ns=now, dispatcher=dispatch), [])
        self.assertEqual(dispatched, [])

    def test_nested_literature_folder_stays_inside_selected_project(self):
        literature = self.root / "ProjectDocumentation" / "Literature"
        literature.mkdir(parents=True)
        poll_literature_once(str(self.root), interval=1, now_ns=0,
                             literature_dir="ProjectDocumentation/Literature",
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with (literature / "nested.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        dispatched = []
        def dispatch(root, path):
            dispatched.append(path)
            return {"status": "finished", "history": [], "page_reads": 0,
                    "crossref_lookups": 0, "missing_fields": []}
        for now in (1_000_000_000, 2_000_000_000):
            poll_literature_once(str(self.root), interval=1, now_ns=now,
                                 literature_dir="ProjectDocumentation/Literature",
                                 dispatcher=dispatch)
        self.assertEqual(dispatched, ["ProjectDocumentation/Literature/nested.pdf"])
        with self.assertRaises(ProjectAccessError):
            poll_literature_once(str(self.root), literature_dir="../outside",
                                 dispatcher=dispatch)

    def test_literature_watcher_handles_dispatch_error_and_ctrl_c(self):
        (self.root / "Literature").mkdir()
        poll_literature_once(str(self.root), interval=1, now_ns=0,
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with (self.root / "Literature/fail.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        def fail(root, path):
            raise OSError("API unavailable")
        poll_literature_once(str(self.root), interval=1, now_ns=1_000_000_000, dispatcher=fail)
        result = poll_literature_once(str(self.root), interval=1, now_ns=2_000_000_000,
                                      dispatcher=fail)
        self.assertEqual(result[0]["result"]["status"], "blocked")
        self.assertEqual(result[0]["result"]["reason"], "OSError")
        outputs = []
        def fake_poll(root, *, interval, literature_dir, event_sink):
            event_sink("PAPER_ADDED", {"path": "Literature/fail.pdf"})
            event_sink("ACTION_PROPOSED", {"action": "read_pdf_page", "arguments": {"page_number": 9}})
            event_sink("ACTION_REJECTED", {"action": "read_pdf_page", "code": "page_not_allowed"})
            return [{"record": "literature/example.json", "result": {"status": "blocked", "history": []}}]
        watch_literature(str(self.root), interval=1, poll=fake_poll,
                         sleep=lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt),
                         output=outputs.append)
        self.assertIn("PAPER_ADDED: Literature/fail.pdf", outputs)
        self.assertIn("  proposed: read_pdf_page {'page_number': 9}", outputs)
        self.assertIn("  rejected: read_pdf_page (page_not_allowed)", outputs)
        self.assertIn("  status: blocked; record: .agent/literature/example.json", outputs)
        self.assertIn("Stopped watching Literature.", outputs)

    def test_pdf_event_routes_through_real_investigation_harness(self):
        literature = self.root / "Literature"
        literature.mkdir()
        poll_literature_once(str(self.root), interval=1, now_ns=0,
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        with (literature / "new.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        def investigate(root, path):
            return run_structured_literature_investigation(root, path, selector=lambda context: {
                "kind": "tool", "data": {"action": "analyze_pdf", "arguments": {"page_numbers": [999]}},
            })
        poll_literature_once(str(self.root), interval=1, now_ns=1_000_000_000,
                             dispatcher=investigate)
        dispatched = poll_literature_once(str(self.root), interval=1,
                                          now_ns=2_000_000_000, dispatcher=investigate)
        self.assertEqual(dispatched[0]["result"]["status"], "blocked")
        self.assertEqual(dispatched[0]["result"]["reason"], "no_progress")
        saved = json.loads((self.root / ".agent" / dispatched[0]["record"]).read_text())
        self.assertEqual(saved["investigation"]["status"], "blocked")

    def test_verified_openalex_result_files_pdf_and_updates_index_once(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0,
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        source = literature / "study.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        writer.close()
        paper = {"doi": "10.1234/example", "apa_citation": "Smith, A. (2024). Example. Journal, 2, 1–4.",
                 "metadata": {"title": ["Example"], "author": [{"given": "Alice", "family": "Smith"}],
                              "published": {"date-parts": [[2024]]}, "container-title": ["Journal"],
                              "volume": "2", "page": "1-4"},
                 "open_access": {"status": "open_access", "oa_type": "gold", "oa_url": None,
                                 "source": "OpenAlex"}}
        result = {"status": "finished", "history": [{"choice": {"action": "crossref_lookup"},
                   "observation": {"record": paper, "verification": {"status": "verified"},
                                   "comparison": {"status": "candidate_match"}}}],
                  "missing_fields": []}
        calls = []
        def dispatch(root, path):
            calls.append(path)
            return result
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=dispatch)
        output = poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                                      now_ns=2_000_000_000, dispatcher=dispatch)
        self.assertEqual(calls, ["SamplePapers/study.pdf"])
        record = json.loads((self.root / ".agent" / output[0]["record"]).read_text())
        filed = self.root / record["source_pdf"]
        self.assertEqual(filed.parent.name, "Open Access")
        self.assertTrue(filed.is_file())
        self.assertFalse(source.exists())
        ris = (literature / "Paper_Metadata.ris").read_text(encoding="utf-8")
        self.assertIn("TY  - JOUR", ris)
        self.assertIn("TI  - Example", ris)
        self.assertIn("AU  - Smith, Alice", ris)
        self.assertIn("PY  - 2024", ris)
        self.assertIn("JO  - Journal", ris)
        self.assertIn("VL  - 2", ris)
        self.assertIn("SP  - 1", ris)
        self.assertIn("EP  - 4", ris)
        self.assertIn("DO  - 10.1234/example", ris)
        self.assertIn("N1  - ENCORE-PDF: SamplePapers/Open Access/", ris)
        self.assertEqual(ris.count("ER  -"), 1)
        index = literature / "Paper_Metadata.md"
        edited = b"Researcher-owned Markdown\n"
        index.write_bytes(edited)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=3_000_000_000, dispatcher=dispatch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(index.read_bytes(), edited)
        self.assertEqual((literature / "Paper_Metadata.ris").read_text(encoding="utf-8").count("ER  -"), 1)

    def test_unknown_and_failed_investigations_do_not_move_pdfs(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0,
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        source = literature / "unknown.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        writer.close()
        result = {"status": "incomplete", "history": [], "missing_fields": ["access_status"]}
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=lambda root, path: result)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=2_000_000_000, dispatcher=lambda root, path: result)
        self.assertTrue(source.is_file())
        self.assertFalse((literature / "Closed Access").exists())
        calls = []
        def dispatch(root, path):
            calls.append(path)
            return result
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=3_000_000_000, dispatcher=dispatch)
        self.assertEqual(calls, ["SamplePapers/unknown.pdf"])
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=4_000_000_000, dispatcher=dispatch)
        self.assertEqual(len(calls), 1)
        index = literature / "Paper_Metadata.md"
        index.write_text("Researcher note\n", encoding="utf-8")
        self.assertEqual(retry_failed_literature(str(self.root), literature_dir="SamplePapers"),
                         ["SamplePapers/unknown.pdf"])
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=5_000_000_000, dispatcher=dispatch)
        self.assertEqual(len(calls), 2)
        self.assertEqual(index.read_text(encoding="utf-8"), "Researcher note\n")
        self.assertNotIn("unknown.pdf", (literature / "Paper_Metadata.ris").read_text(encoding="utf-8"))

    def test_finished_no_doi_keeps_identity_in_index_without_moving_pdf(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0,
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        source = literature / "supplement.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        writer.close()
        result = {"status": "finished", "outcome": "no_doi",
                  "paper_identity": {"title": "Supplementary Methods",
                                     "authors": ["Vitalii Kleshchevnikov"]},
                  "history": [{"action": "finish", "observation": {
                      "status": "no_doi", "verified_doi": None}}]}
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=lambda root, path: result)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=2_000_000_000, dispatcher=lambda root, path: result)
        self.assertFalse((literature / "Paper_Metadata.md").exists())
        ris = (literature / "Paper_Metadata.ris").read_text(encoding="utf-8")
        self.assertIn("TY  - GEN", ris)
        self.assertIn("TI  - Supplementary Methods", ris)
        self.assertIn("AU  - Vitalii Kleshchevnikov", ris)
        self.assertNotIn("DO  -", ris)
        self.assertEqual(ris.count("ER  -"), 1)
        self.assertTrue(source.is_file())

    def test_researcher_markdown_is_untouched_when_new_paper_is_added(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.add_metadata({"/Title": "first"})
        with (literature / "first.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        def dispatch(root, path):
            title = Path(path).stem.title()
            return {"status": "finished", "outcome": "no_doi", "doi": None,
                    "paper_identity": {"title": title, "authors": ["Alice Smith"]},
                    "history": [{"action": "finish", "observation": {
                        "status": "no_doi", "verified_doi": None}}]}
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=dispatch)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=2_000_000_000, dispatcher=dispatch)
        index = literature / "Paper_Metadata.md"
        edited = b"# Researcher notes\r\n## First\r\n- Keep exactly\r\n"
        index.write_bytes(edited)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.add_metadata({"/Title": "second"})
        with (literature / "second.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=3_000_000_000, dispatcher=dispatch)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=4_000_000_000, dispatcher=dispatch)
        updated = index.read_bytes()
        self.assertEqual(updated, edited)
        self.assertEqual((literature / "Paper_Metadata.ris").read_text().count("ER  -"), 2)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=5_000_000_000, dispatcher=dispatch)
        self.assertEqual(index.read_bytes(), updated)

    def test_blocked_pdf_retries_once_without_content_change_and_keeps_history(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        source = literature / "study.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        writer.close()
        calls = []
        def dispatch(root, path):
            calls.append(path)
            return {"status": "blocked", "outcome": "technical_failure",
                    "history": [{"action": "attempt", "arguments": {}, "observation": None}]}
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=dispatch)
        first = poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                                     now_ns=2_000_000_000, dispatcher=dispatch)
        original = json.loads((self.root / ".agent" / first[0]["record"]).read_text())
        self.assertEqual(original["investigation"]["status"], "blocked")
        # A new poll simulates a watcher restart: the unchanged PDF remains eligible once.
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=3_000_000_000, dispatcher=dispatch)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=4_000_000_000, dispatcher=dispatch)
        self.assertEqual(len(calls), 2)
        saved = json.loads((self.root / ".agent" / first[0]["record"]).read_text())
        self.assertEqual(saved["previous_investigations"], [original["investigation"]])
        self.assertNotIn("study", (literature / "Paper_Metadata.ris").read_text())

    def test_explicit_single_pdf_retry_updates_record_and_ris(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0)
        for name in ("study", "other"):
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            writer.add_metadata({"/Title": name})
            with (literature / f"{name}.pdf").open("wb") as stream:
                writer.write(stream)
            writer.close()
        blocked = {"status": "blocked", "outcome": "technical_failure", "history": []}
        def fail(root, path):
            return blocked
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=fail)
        first = poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                                     now_ns=2_000_000_000, dispatcher=fail)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=3_000_000_000, dispatcher=fail)
        records = {Path(item["path"]).stem: item["record"] for item in first}
        other_before = (self.root / ".agent" / records["other"]).read_bytes()
        calls = []
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=4_000_000_000,
                             dispatcher=lambda root, path: calls.append(path))
        self.assertEqual(calls, [])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main(["retry-failed-literature", str(self.root),
                         "--literature-dir", "SamplePapers", "--pdf", "SamplePapers/study.pdf"])
        self.assertEqual(code, 0)
        self.assertIn("SamplePapers/study.pdf", output.getvalue())
        state_path = self.root / ".agent/literature/monitor_state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        study_digest = Path(records["study"]).stem
        other_digest = Path(records["other"]).stem
        self.assertTrue(state["retry"][study_digest])
        self.assertNotIn(other_digest, state["retry"])
        self.assertEqual(state["auto_retry_attempts"][study_digest], 1)

        doi = "10.1234/example"
        paper = {"doi": doi, "apa_citation": "Example citation.",
                 "metadata": {"title": ["Example"], "author": [{"given": "Alice", "family": "Smith"}],
                              "published": {"date-parts": [[2024]]}, "container-title": ["Journal"],
                              "volume": "2", "page": "1-4"}}
        completed = {"status": "finished", "outcome": "verified", "history": [
            {"action": "finish", "arguments": {}, "observation": {
                "status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi},
                "crossref_record": paper}}]}
        def succeed(root, path):
            calls.append(path)
            return completed
        with patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value={
                "status": "unknown", "oa_type": "unknown", "oa_url": None,
                "source": "OpenAlex"}):
            result = poll_literature_once(str(self.root), literature_dir="SamplePapers",
                                          interval=1, now_ns=5_000_000_000, dispatcher=succeed)
        self.assertEqual(calls, ["SamplePapers/study.pdf"])
        self.assertEqual(result[0]["result"]["status"], "finished")
        saved = json.loads((self.root / ".agent" / records["study"]).read_text(encoding="utf-8"))
        self.assertEqual(saved["investigation"]["status"], "finished")
        self.assertEqual([item["status"] for item in saved["previous_investigations"]],
                         ["blocked", "blocked"])
        self.assertEqual((self.root / ".agent" / records["other"]).read_bytes(), other_before)
        self.assertNotIn(study_digest, json.loads(state_path.read_text())["retry"])
        ris = (literature / "Paper_Metadata.ris").read_text(encoding="utf-8")
        self.assertEqual(ris.count("TI  - Example"), 1)
        self.assertIn("DO  - 10.1234/example", ris)
        with self.assertRaisesRegex(ValueError, "no unfinished saved investigation"):
            retry_failed_literature(str(self.root), literature_dir="SamplePapers",
                                    pdf_path="SamplePapers/study.pdf")

    def test_verified_structured_result_updates_index_without_llm_call(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        source = literature / "study.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        writer.close()
        doi = "10.1234/example"
        paper = {"doi": doi, "apa_citation": "Example citation.",
                 "metadata": {"title": ["Example"], "author": [{"given": "Alice", "family": "Smith"}],
                              "published": {"date-parts": [[2024]]}, "container-title": ["Journal"],
                              "volume": "2", "page": "1-4"}}
        result = {"status": "finished", "outcome": "verified", "history": [
            {"action": "finish", "arguments": {}, "observation": {
                "status": "verified", "verified_doi": doi,
                "verification": {"status": "verified", "candidate_doi": doi},
                "crossref_record": paper}}]}
        with patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value={
                "status": "open_access", "oa_type": "gold", "oa_url": None,
                "source": "OpenAlex"}) as lookup:
            poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                                 now_ns=1_000_000_000, dispatcher=lambda root, path: result)
            output = poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                                          now_ns=2_000_000_000,
                                          dispatcher=lambda root, path: result)
            poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                                 now_ns=3_000_000_000, dispatcher=lambda root, path: result)
        lookup.assert_called_once_with(doi)
        self.assertEqual(output[0]["result"]["status"], "finished")
        ris = (literature / "Paper_Metadata.ris").read_text(encoding="utf-8")
        self.assertIn("DO  - 10.1234/example", ris)
        self.assertEqual(ris.count("TI  - Example"), 1)
        self.assertFalse(source.exists())

    def test_filing_collision_is_preserved_and_retried_without_reinvestigation(self):
        literature = self.root / "SamplePapers"
        literature.mkdir()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1, now_ns=0,
                             dispatcher=lambda root, path: None)
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        source = literature / "collision.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        writer.close()
        import hashlib
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        target = literature / "Closed Access" / f"collision-{digest}.pdf"
        target.parent.mkdir()
        target.write_bytes(b"someone else's file")
        paper = {"doi": "10.1234/example", "apa_citation": "Example citation.",
                 "metadata": {"title": ["Example"], "author": [{"family": "Smith"}],
                              "published": {"date-parts": [[2024]]}, "container-title": ["Journal"],
                              "volume": "2"},
                 "open_access": {"status": "closed_access", "oa_type": "closed",
                                 "oa_url": None, "source": "OpenAlex"}}
        result = {"status": "finished", "history": [{"choice": {"action": "crossref_lookup"},
                   "observation": {"record": paper, "verification": {"status": "verified"},
                                   "comparison": {"status": "candidate_match"}}}],
                  "missing_fields": []}
        calls = []
        def dispatch(root, path):
            calls.append(path)
            return result
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=1_000_000_000, dispatcher=dispatch)
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=2_000_000_000, dispatcher=dispatch)
        self.assertTrue(source.exists())
        self.assertEqual(target.read_bytes(), b"someone else's file")
        record = json.loads((self.root / ".agent/literature" / f"{digest}.json").read_text())
        self.assertEqual(record["source_pdf"], "SamplePapers/collision.pdf")
        target.unlink()
        poll_literature_once(str(self.root), literature_dir="SamplePapers", interval=1,
                             now_ns=3_000_000_000, dispatcher=dispatch)
        self.assertEqual(calls, ["SamplePapers/collision.pdf"])
        self.assertTrue(target.exists())
        self.assertFalse(source.exists())
        record = json.loads((self.root / ".agent/literature" / f"{digest}.json").read_text())
        self.assertEqual(record["source_pdf"], f"SamplePapers/Closed Access/collision-{digest}.pdf")


if __name__ == "__main__":
    unittest.main()
