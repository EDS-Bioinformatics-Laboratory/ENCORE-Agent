"""Mocked structured Nebius decisions; no paid API requests."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pypdf import PdfReader, PdfWriter

from encore_agent.agents.literature_agent import ActionSelectionError, choose_structured_decision
from encore_agent.harness.contracts import CrossrefRecord, PDFEvidence, PaperIdentity
from encore_agent.harness.permissions import ProjectAccess
from encore_agent.harness.runtime import (poll_literature_once,
                                          _structured_decision_context,
                                          run_structured_literature_investigation)
from encore_agent.tools.doi_verification import verify_doi_evidence
from encore_agent.tools.crossref import CrossrefError
from encore_agent.tools.pdf_reader import PdfReaderTool
from encore_agent.tools.project_files import ProjectFiles
from tests.test_doi_verification import pdf_bytes


REF = {"source": "page_text", "page_number": 1, "block_id": "p1-b0001"}


def decision(kind, data):
    return {"kind": kind, "data": data}


def tool(action, arguments):
    return decision("tool", {"action": action, "arguments": arguments})


def identity(title="A Study", authors=None):
    if authors is None:
        authors = ["Alice Smith"]
    return decision("paper_identity", {"title": title, "authors": authors,
        "title_evidence_ids": ["p1-b0001"] if title else [],
        "author_evidence_ids": ["p1-b0001"] if authors else []})


def stored_identity(title="A Study", authors=None):
    if authors is None:
        authors = ["Alice Smith"]
    return {"title": title, "authors": authors,
            "title_evidence": [REF] if title else [],
            "author_evidence": [REF] if authors else []}


def crossref_record(doi):
    return {"doi": doi, "apa_citation": "Smith, A. (2024). A Study.",
            "metadata": {"DOI": doi, "title": ["A Study"],
                         "author": [{"given": "Alice", "family": "Smith"}]}}


def two_page_pdf(first, second):
    writer = PdfWriter()
    for text in (first, second):
        writer.add_page(PdfReader(io.BytesIO(pdf_bytes(text))).pages[0])
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def multi_page_pdf(*texts):
    writer = PdfWriter()
    for text in texts:
        writer.add_page(PdfReader(io.BytesIO(pdf_bytes(text))).pages[0])
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class StructuredAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith DOI: 10.1000/wrong DOI: 10.1000/right"]))

    def run_decisions(self, choices, *, crossref=None):
        calls = []
        iterator = iter(choices)
        def select(context):
            calls.append(context)
            try:
                return next(iterator)
            except StopIteration as exc:
                raise AssertionError(f"Mock decisions exhausted: {context.get('rejected_proposal')}") from exc
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=select,
            crossref_tool=crossref or Mock(), max_steps=8)
        return result, calls

    def test_crossref_lookup_creates_python_verification(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual([step["action"] for step in result["history"]],
                         ["analyze_pdf", "paper_identity", "crossref_lookup", "finish"])
        self.assertEqual(result["paper_identity"]["title"], "A Study")
        self.assertEqual(result["verifications"][0]["candidate_doi"], "10.1000/right")
        self.assertIn("crossref_lookup", calls[2]["allowed_actions"])
        self.assertEqual(result["status"], "finished")
        self.assertTrue(list((self.root / ".agent/literature").glob("structured-*.json")))

    def test_model_chooses_new_tools_and_receives_each_result(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        crossref.search_by_title.return_value = {"query": "A Study", "hits": [
            {"doi": "10.1000/possible", "title": "A Study"}]}
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}),
            tool("extract_explicit_doi", {}), identity(),
            tool("search_doi_by_metadata", {"title": "A Study", "limit": 2}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertIn("extract_explicit_doi", calls[1]["allowed_actions"])
        self.assertEqual(calls[2]["recent_history"][-1]["action"], "extract_explicit_doi")
        self.assertIn("search_doi_by_metadata", calls[3]["allowed_actions"])
        self.assertEqual(calls[4]["recent_history"][-1]["hits"][0]["doi"], "10.1000/possible")
        crossref.search_by_title.assert_called_once_with("A Study", limit=2)

    def test_model_selects_both_libraries_and_existing_tools(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        schema = {"type": "object", "properties": {"query": {"type": "string"}},
                  "required": ["query"]}
        libraries = {"zotero": [{"name": "zotero_search_items", "schema": schema}],
                     "mendeley": [{"name": "mendeley_search_library", "schema": schema}]}
        with patch("encore_agent.harness.runtime.discover_tools", return_value=libraries), \
             patch("encore_agent.harness.runtime.call_library_tool", side_effect=[
                 {"ok": True, "text": "Zotero result", "truncated": False},
                 {"ok": False, "error": "server_unavailable"}]):
            result, calls = self.run_decisions([
                tool("analyze_pdf", {"page_numbers": [1]}),
                tool("library_mcp", {"server": "zotero", "tool": "zotero_search_items",
                                     "arguments": {"query": "A Study"}}),
                tool("library_mcp", {"server": "mendeley", "tool": "mendeley_search_library",
                                     "arguments": {"query": "A Study"}}),
                identity(), tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
                tool("finish", {}),
            ], crossref=crossref)
        self.assertEqual(set(calls[1]["allowed_actions"]["library_mcp"]), {"zotero", "mendeley"})
        self.assertEqual(calls[2]["recent_history"][-1]["observation"]["text"], "Zotero result")
        self.assertNotIn("mendeley", calls[3]["allowed_actions"]["library_mcp"])
        self.assertEqual(result["status"], "finished")

    def test_model_can_select_library_mcp_function(self):
        response = nebius_call("library_mcp", {"action": "library_mcp", "arguments": {
            "server": "mendeley", "tool": "mendeley_get_by_doi", "arguments": {"doi": "10.1000/test"}}})
        opener = Mock(return_value=io.BytesIO(json.dumps(response).encode()))
        with patch.dict(os.environ, {"NEBIUS_API_KEY": "test"}):
            decision = choose_structured_decision({"allowed_actions": {"library_mcp": {}}}, opener=opener)
        self.assertEqual(decision["data"]["arguments"]["tool"], "mendeley_get_by_doi")

    def test_nebius_can_select_each_new_registered_tool(self):
        for action, arguments in [("extract_explicit_doi", {}),
                                  ("search_doi_by_metadata", {"title": "A Study", "limit": 2})]:
            with self.subTest(action=action):
                response = nebius_call(action, {"action": action, "arguments": arguments})
                opener = Mock(return_value=io.BytesIO(json.dumps(response).encode()))
                with patch.dict(os.environ, {"NEBIUS_API_KEY": "test"}):
                    decision = choose_structured_decision({"allowed_actions": {action: {}}}, opener=opener)
                self.assertEqual(decision["data"]["action"], action)

    def test_missing_authors_leave_doi_unresolved(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        choices = [tool("analyze_pdf", {"page_numbers": [1]}),
                   decision("paper_identity", {"title": "A Study", "authors": None,
                           "title_evidence_ids": ["p1-b0001"], "author_evidence_ids": []}),
                   tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
                   tool("finish", {})]
        result, calls = self.run_decisions(choices, crossref=crossref)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["verifications"][0]["status"], "unresolved")
        self.assertIn("first_author_evidence_missing", result["verifications"][0]["reasons"])

    def test_author_evidence_ids_are_optional_for_known_authors(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}),
            decision("paper_identity", {"title": "A Study", "authors": ["Alice Smith"],
                                        "title_evidence_ids": ["p1-b0001"]}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(result["status"], "finished")
        self.assertEqual(result["verifications"][0]["status"], "verified")
        self.assertEqual(result["paper_identity"]["author_evidence"], [])

    def test_ambiguous_title_cannot_trigger_title_search(self):
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}),
            decision("paper_identity", {"title": None, "authors": ["Alice Smith"],
                                         "title_evidence_ids": [], "author_evidence_ids": ["p1-b0001"]}),
            tool("search_doi_by_metadata", {"title": "A Study"}),
            tool("finish", {}),
        ])
        self.assertNotIn("search_doi_by_metadata", calls[2]["allowed_actions"])
        self.assertIsNone(result["paper_identity"]["title"])
        self.assertEqual(result["status"], "incomplete")

    def test_cao_identity_is_not_offered_again_after_acceptance(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(), identity(),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertNotIn("paper_identity", calls[2]["allowed_submissions"])
        self.assertIn("rejected_proposal", calls[3])
        self.assertEqual([step["action"] for step in result["history"]].count("paper_identity"), 1)
        self.assertNotEqual(result["status"], "blocked")

    def test_kleshchevnikov_crossref_conflict_does_not_require_comparison(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith https://doi.org/10.1000/right"]))
        crossref = Mock()
        crossref.lookup.return_value = {**crossref_record("10.1000/right"),
                                         "metadata": {**crossref_record("10.1000/right")["metadata"],
                                                      "title": ["Different Study"]}}
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertNotIn("doi_comparison", calls[3]["allowed_submissions"])
        self.assertIn("finish", calls[3]["allowed_actions"])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["verifications"][0]["status"], "mismatched")

    def test_rejected_identity_can_be_corrected_without_new_pdf_read(self):
        bad = decision("paper_identity", {"title": "A Study", "authors": ["Alice Smith"],
                                          "title_evidence_ids": ["p1-b9999"],
                                          "author_evidence_ids": ["p1-b0001"]})
        choices = iter([tool("analyze_pdf", {"page_numbers": [1]}), bad, identity()])
        calls = []
        def select(context):
            calls.append(context)
            return next(choices)
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=select, max_steps=2)
        self.assertIn("paper_identity", calls[2]["allowed_submissions"])
        self.assertEqual(result["paper_identity"]["title"], "A Study")

    def test_new_pdf_page_allows_identity_correction(self):
        (self.root / "paper.pdf").write_bytes(two_page_pdf(
            "A Study Alice Smith https://doi.org/10.1000/right", "A Revised Study Alice Smith"))
        choices = iter([tool("analyze_pdf", {"page_numbers": [1]}), identity(),
                        tool("analyze_pdf", {"page_numbers": [2]}),
                        decision("paper_identity", {"title": "A Revised Study",
                            "authors": ["Alice Smith"], "title_evidence_ids": ["p2-b0001"],
                            "author_evidence_ids": ["p2-b0001"]})])
        calls = []
        def select(context):
            calls.append(context)
            return next(choices)
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=select, max_steps=4)
        self.assertNotIn("paper_identity", calls[2]["allowed_submissions"])
        self.assertIn("paper_identity", calls[3]["allowed_submissions"])
        self.assertEqual(result["paper_identity"]["title"], "A Revised Study")

    def test_identity_submission_refreshes_earlier_crossref_verification(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        choices = iter([tool("analyze_pdf", {"page_numbers": [1]}),
                        tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
                        identity(), tool("finish", {})])
        calls = []
        def select(context):
            calls.append(context)
            return next(choices)
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=select,
            crossref_tool=crossref, max_steps=4)
        self.assertEqual(calls[2]["verifications"][0]["status"], "unresolved")
        self.assertEqual(result["verifications"][0]["status"], "verified")
        self.assertEqual(result["status"], "finished")

    def test_wrong_first_doi_then_alternative_candidate(self):
        crossref = Mock()
        crossref.lookup.side_effect = lambda doi: crossref_record(doi)
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("crossref_lookup", {"doi": "10.1000/wrong", "page_number": 1}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(crossref.lookup.call_count, 2)
        self.assertEqual(len(result["verifications"]), 2)
        self.assertEqual(calls[3]["allowed_actions"]["crossref_lookup"][0]["doi"],
                         "10.1000/right")

    def test_full_page_inspection_is_not_offered_twice(self):
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}),
            tool("inspect_pdf_evidence", {"page_number": 1}),
            tool("finish", {}),
        ])
        self.assertEqual(result["status"], "incomplete")
        self.assertNotIn("inspect_pdf_evidence", calls[2]["allowed_actions"])

    def test_prominent_late_title_blocks_reach_decision_context(self):
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), tool("finish", {})])
        state = result["state"]
        pdf = state["pdf_evidence"]
        sample = pdf["blocks"][0]
        for number in range(2, 76):
            block = {**sample, "id": f"p1-b{number:04d}", "text": f"Other text {number}",
                     "font": {**sample["font"], "size_points_estimate": 8.0}}
            if number in (74, 75):
                block["text"] = f"Article title line {number}"
                block["font"]["size_points_estimate"] = 24.0
            pdf["blocks"].append(block)
            pdf["pages"][0]["block_ids"].append(block["id"])
        visible = {block["id"] for block in _structured_decision_context(state)["pdf_blocks"]}
        self.assertIn("p1-b0074", visible)
        self.assertIn("p1-b0075", visible)
        self.assertLessEqual(len(visible), 35)

    def test_invalid_identity_refs_get_one_corrective_attempt(self):
        bad = decision("paper_identity", {"title": "Invented", "authors": ["Alice Smith"],
                                          "title_evidence_ids": ["p1-b9999"],
                                          "author_evidence_ids": ["p1-b0001"]})
        result, calls = self.run_decisions([tool("analyze_pdf", {"page_numbers": [1]}), bad, bad])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(calls), 3)
        self.assertIsNone(result["paper_identity"])

    def test_identity_ids_resolve_to_extracted_page_and_block(self):
        proposals = iter([tool("analyze_pdf", {"page_numbers": [1]}), identity()])
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=lambda context: next(proposals), max_steps=2)
        reference = result["paper_identity"]["title_evidence"][0]
        self.assertEqual(reference["source"], "page_text")
        self.assertEqual(reference["block_id"], "p1-b0001")
        block = next(block for block in result["state"]["pdf_evidence"]["blocks"]
                     if block["id"] == reference["block_id"])
        self.assertEqual(reference["page_number"], block["page_number"])
        self.assertEqual(result["paper_identity"]["author_evidence"],
                         result["paper_identity"]["title_evidence"])

    def test_missing_evidence_and_invalid_author_type_are_rejected(self):
        for bad in [
            {"title": "A Study", "authors": ["Alice Smith"],
             "title_evidence_ids": [], "author_evidence_ids": ["p1-b0001"]},
            {"title": "A Study", "authors": "Alice Smith",
             "title_evidence_ids": ["p1-b0001"], "author_evidence_ids": ["p1-b0001"]},
        ]:
            with self.subTest(bad=bad):
                proposal = decision("paper_identity", bad)
                result, _ = self.run_decisions([
                    tool("analyze_pdf", {"page_numbers": [1]}), proposal, proposal])
                self.assertEqual(result["status"], "blocked")
                self.assertIsNone(result["paper_identity"])

    def test_single_clear_doi_is_independently_verified(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith https://doi.org/10.1000/right"]))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(result["outcome"], "verified")
        self.assertEqual(result["status"], "finished")
        self.assertEqual(result["verifications"][0]["reasons"], [])
        self.assertTrue((self.root / "paper.pdf").exists())

    def test_chen_vandereyken_li_do_not_submit_doi_evidence_objects(self):
        for paper in ("Chen", "Vandereyken", "Li"):
            with self.subTest(paper=paper):
                (self.root / "paper.pdf").write_bytes(pdf_bytes(
                    "A Study Alice Smith https://doi.org/10.1000/right"))
                crossref = Mock()
                crossref.lookup.return_value = crossref_record("10.1000/right")
                result, calls = self.run_decisions([
                    tool("analyze_pdf", {"page_numbers": [1]}), identity(),
                    tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
                    tool("finish", {}),
                ], crossref=crossref)
                self.assertEqual(result["outcome"], "verified")
                self.assertEqual(result["verifications"][0]["status"], "verified")
                self.assertTrue(all("doi_comparison" not in call["allowed_submissions"]
                                    for call in calls))

    def test_crossref_title_conflict_remains_unresolved(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith https://doi.org/10.1000/right"]))
        crossref = Mock()
        crossref.lookup.return_value = {**crossref_record("10.1000/right"),
                                         "metadata": {**crossref_record("10.1000/right")["metadata"],
                                                      "title": ["An Unrelated Article"]}}
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(result["outcome"], "unresolved")
        self.assertEqual(result["verifications"][0]["status"], "mismatched")
        self.assertIn("crossref_title_conflict", result["verifications"][0]["reasons"])

    def test_wrong_doi_and_explicit_pdf_metadata_conflict(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith https://doi.org/10.1000/right"]))
        pdf = PDFEvidence.model_validate(PdfReaderTool(ProjectFiles(
            ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        claimed = PaperIdentity.model_validate(stored_identity())
        wrong_record = CrossrefRecord.model_validate(crossref_record("10.1000/wrong"))
        result = verify_doi_evidence(pdf, claimed, wrong_record, "10.1000/right")
        self.assertEqual(result.status, "mismatched")
        self.assertIn("crossref_doi_mismatch", result.reasons)
        evidence = pdf.model_dump()
        evidence["doi_occurrences"].append({
            "doi": "10.1000/other", "original_text": "10.1000/other",
            "source": "pdf_info", "page_number": None, "block_id": None,
            "anchor": None, "anchor_kind": None, "bbox": None, "bbox_kind": None,
            "field": "/DOI", "surrounding_text": "10.1000/other",
            "context_indicators": {"reference_heading_before": False,
                                   "citation_like_block": False, "uncertain": True}})
        conflicted = verify_doi_evidence(PDFEvidence.model_validate(evidence), claimed,
            CrossrefRecord.model_validate(crossref_record("10.1000/right")), "10.1000/right")
        self.assertIn("conflicting_explicit_pdf_doi", conflicted.reasons)

    def test_existing_block_does_not_prove_invented_title(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith https://doi.org/10.1000/right"]))
        pdf = PDFEvidence.model_validate(PdfReaderTool(ProjectFiles(
            ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        claimed = PaperIdentity.model_validate(stored_identity(
            title="A Different Study", authors=["Bob Jones"]))
        result = verify_doi_evidence(pdf, claimed,
            CrossrefRecord.model_validate(crossref_record("10.1000/right")), "10.1000/right")
        self.assertIn("title_not_supported_by_pdf_blocks", result.reasons)

    def test_repeated_invalid_finish_records_rejections(self):
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("finish", {}), tool("finish", {}),
        ])
        self.assertEqual(result["outcome"], "unresolved")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(result["state"]["rejections"]), 2)
        self.assertEqual(result["reason"], "no_progress")
        hashes = [item["proposal_hash"] for item in result["state"]["rejections"]]
        self.assertEqual(hashes[0], hashes[1])
        self.assertEqual(result["state"]["proposal_attempts"][hashes[0]], 2)
        self.assertNotIn("finish", calls[2]["allowed_actions"])
        self.assertTrue(list((self.root / ".agent/literature").glob("structured-*.json")))

    def test_budget_exhaustion_saves_partial_record(self):
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=lambda context:
            tool("analyze_pdf", {"page_numbers": [1]}), max_steps=1)
        self.assertEqual(result["outcome"], "unresolved")
        self.assertEqual(result["status"], "limit_reached")
        self.assertEqual(len(result["history"]), 1)
        record = next((self.root / ".agent/literature").glob("structured-*.json"))
        self.assertEqual(json.loads(record.read_text())["status"], "limit_reached")

    def test_no_doi_finishes_without_title_search(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(["A Study Alice Smith"]))
        crossref = Mock()
        crossref.search_by_title.return_value = {"query": "A Study", "hits": [
            {"doi": "10.1000/possible", "title": "A Study"}]}
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertIn("finish", calls[2]["allowed_actions"])
        self.assertEqual(calls[2]["allowed_submissions"], ["tool"])
        self.assertEqual(result["outcome"], "no_doi")
        self.assertEqual(result["status"], "finished")
        self.assertIsNone(result["doi"])
        self.assertIsNone(result["history"][-1]["observation"]["verified_doi"])
        self.assertEqual(result["verifications"], [])
        self.assertEqual(result["paper_identity"]["authors"], ["Alice Smith"])
        crossref.search_by_title.assert_not_called()

    def test_title_on_page_one_does_not_prevent_later_page_analysis(self):
        (self.root / "paper.pdf").write_bytes(two_page_pdf(
            "A Study Alice Smith", "DOI: 10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [2]}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 2}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertIn("analyze_pdf", calls[2]["allowed_actions"])
        self.assertEqual(result["verifications"][0]["status"], "unresolved")
        self.assertIn("doi_provenance_ambiguous", result["verifications"][0]["reasons"])
        self.assertEqual(result["status"], "incomplete")

    def test_model_can_select_last_page_without_reading_intermediate_pages(self):
        (self.root / "paper.pdf").write_bytes(multi_page_pdf(
            "A Study Alice Smith", "Page two", "Page three", "DOI: 10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [4]}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 4}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(calls[2]["allowed_actions"]["analyze_pdf"]["page_numbers"]["max"], 4)
        self.assertEqual((calls[0]["remaining_decisions"], calls[0]["remaining_pdf_pages"]), (8, 3))
        self.assertEqual((calls[2]["remaining_decisions"], calls[2]["remaining_pdf_pages"]), (6, 2))
        self.assertEqual(calls[2]["analyzed_pages"], [1])
        self.assertEqual(calls[3]["analyzed_pages"], [1, 4])
        self.assertEqual(calls[3]["remaining_pdf_pages"], 1)
        self.assertEqual([page["page_number"] for page in result["state"]["pdf_evidence"]["pages"]], [1, 4])
        self.assertEqual(result["state"]["ranked_dois"][0]["doi"], "10.1000/right")
        self.assertEqual(result["outcome"], "unresolved")

    def test_last_page_citation_with_title_and_author_verifies_doi(self):
        (self.root / "paper.pdf").write_bytes(multi_page_pdf(
            "A Study Alice Smith", "Page two", "Page three",
            "Citation: Smith A. A Study. doi:10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [4]}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 4}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(result["status"], "finished")
        verification = result["verifications"][0]
        self.assertEqual(verification["status"], "verified")
        self.assertTrue(any(ref["page_number"] == 4 and ref["block_id"]
                            for ref in verification["evidence"]))

    def test_external_doi_verifies_only_after_independent_pdf_citation(self):
        (self.root / "paper.pdf").write_bytes(two_page_pdf(
            "A Study Alice Smith", "Citation: Smith A. A Study. doi:10.1000/right"))
        crossref = Mock()
        crossref.search_by_title.return_value = {"query": "A Study", "hits": [
            {"doi": "10.1000/right", "title": "A Study"}]}
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("search_doi_by_metadata", {"title": "A Study"}),
            tool("crossref_lookup", {"doi": "10.1000/right"}),
            tool("analyze_pdf", {"page_numbers": [2]}), tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(calls[4]["verifications"][0]["status"], "unresolved")
        self.assertEqual(result["outcome"], "verified")
        self.assertTrue(any(ref["page_number"] == 2 for ref in result["verifications"][0]["evidence"]))

    def test_later_citation_requires_matching_title_and_first_author(self):
        for citation in ("Citation: Jones B. A Study. doi:10.1000/right",
                         "Citation: Smith A. Different Article. doi:10.1000/right"):
            with self.subTest(citation=citation):
                (self.root / "paper.pdf").write_bytes(two_page_pdf("A Study Alice Smith", citation))
                crossref = Mock()
                crossref.lookup.return_value = crossref_record("10.1000/right")
                result, _ = self.run_decisions([
                    tool("analyze_pdf", {"page_numbers": [1]}), identity(),
                    tool("analyze_pdf", {"page_numbers": [2]}),
                    tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 2}),
                    tool("finish", {}),
                ], crossref=crossref)
                self.assertEqual(result["verifications"][0]["status"], "unresolved")
                self.assertIn("doi_provenance_ambiguous", result["verifications"][0]["reasons"])

    def test_crossref_search_candidate_without_pdf_doi_remains_unresolved(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes("A Study Alice Smith"))
        crossref = Mock()
        crossref.search_by_title.return_value = {"query": "A Study", "hits": [
            {"doi": "10.1000/right", "title": "A Study"}]}
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("search_doi_by_metadata", {"title": "A Study"}),
            tool("crossref_lookup", {"doi": "10.1000/right"}), tool("finish", {}),
        ], crossref=crossref)
        self.assertIn({"doi": "10.1000/right"}, calls[3]["allowed_actions"]["crossref_lookup"])
        verification = result["verifications"][0]
        self.assertEqual(verification["status"], "unresolved")
        self.assertIn("doi_not_in_pdf_evidence", verification["reasons"])
        lookup = next(step for step in result["history"] if step["action"] == "crossref_lookup")
        self.assertIsNone(lookup["observation"]["evidence_page"])
        self.assertEqual(lookup["observation"]["candidate_sources"][0]["action"], "search_doi_by_metadata")
        self.assertEqual(result["status"], "incomplete")

    def test_external_verification_is_saved_with_pdf_journal_provenance(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes("A Study Alice Smith Journal: Science"))
        crossref = Mock()
        crossref.search_by_title.return_value = {"query": "A Study", "hits": [
            {"doi": "10.1000/right", "title": "A Study"}]}
        record = crossref_record("10.1000/right")
        record["metadata"]["container-title"] = ["Science"]
        crossref.lookup.return_value = record
        claim = identity()["data"]
        claim.update(journal="Science", journal_evidence_ids=["p1-b0001"])
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), decision("paper_identity", claim),
            tool("search_doi_by_metadata", {"title": "A Study"}),
            tool("crossref_lookup", {"doi": "10.1000/right"}), tool("finish", {})], crossref=crossref)
        self.assertEqual(result["status"], "finished")
        self.assertEqual(result["outcome"], "verified_external")
        self.assertEqual(result["history"][-1]["observation"]["verification"]["method"], "external_metadata")

    def test_mcp_candidate_can_be_investigated_without_fabricated_pdf_evidence(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes("A Study Alice Smith"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        libraries = {"zotero": [{"name": "zotero_search_items", "schema": {"properties": {}}}]}
        with patch("encore_agent.harness.runtime.discover_tools", return_value=libraries), \
             patch("encore_agent.harness.runtime.call_library_tool", return_value={
                 "ok": True, "text": json.dumps({"doi": "10.1000/right"}), "truncated": False}):
            result, _ = self.run_decisions([
                tool("analyze_pdf", {"page_numbers": [1]}), identity(),
                tool("library_mcp", {"server": "zotero", "tool": "zotero_search_items", "arguments": {}}),
                tool("crossref_lookup", {"doi": "10.1000/right"}), tool("finish", {}),
            ], crossref=crossref)
        self.assertIn("doi_not_in_pdf_evidence", result["verifications"][0]["reasons"])
        lookup = next(step for step in result["history"] if step["action"] == "crossref_lookup")
        self.assertEqual(lookup["observation"]["candidate_sources"][0]["server"], "zotero")
        self.assertIsNone(lookup["observation"]["evidence_page"])
        self.assertEqual(result["outcome"], "unresolved")

    def test_reference_only_doi_is_not_verified(self):
        (self.root / "paper.pdf").write_bytes(two_page_pdf(
            "A Study Alice Smith", "References\n1. Citation: Smith A. A Study. doi: 10.1000/right"))
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [2]}), tool("extract_explicit_doi", {}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 2}),
            tool("finish", {}),
        ], crossref=crossref)
        self.assertEqual(result["verifications"][0]["status"], "unresolved")
        self.assertIn("doi_only_in_reference_or_unrelated_context", result["verifications"][0]["reasons"])
        self.assertEqual(result["status"], "incomplete")

    def test_no_doi_requires_all_pages_and_unread_pages_remain_unresolved(self):
        (self.root / "paper.pdf").write_bytes(two_page_pdf("A Study Alice Smith", "Methods"))
        early, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(), tool("finish", {})])
        self.assertEqual(early["outcome"], "unresolved")
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [2]}), tool("finish", {})])
        self.assertEqual(result["outcome"], "no_doi")
        self.assertIsNone(result["doi"])

    def test_no_doi_in_three_selected_pages_of_longer_pdf_is_unresolved(self):
        (self.root / "paper.pdf").write_bytes(multi_page_pdf(
            "A Study Alice Smith", "Page two", "Page three", "Page four"))
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [4, 2]}), tool("finish", {})])
        self.assertEqual(result["outcome"], "unresolved")
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "PDF page budget exhausted with unread pages")

    def test_model_may_still_choose_two_intermediate_pages(self):
        (self.root / "paper.pdf").write_bytes(multi_page_pdf(
            "A Study Alice Smith", "Page two", "Page three", "Page four"))
        result, calls = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("analyze_pdf", {"page_numbers": [2, 3]}), tool("finish", {})])
        self.assertEqual(calls[2]["remaining_pdf_pages"], 2)
        self.assertEqual(calls[3]["remaining_pdf_pages"], 0)
        self.assertEqual([p["page_number"] for p in result["state"]["pdf_evidence"]["pages"]], [1, 2, 3])
        self.assertEqual(result["outcome"], "unresolved")

    def test_repeated_model_failure_is_technical_failure(self):
        def unavailable(context):
            raise ActionSelectionError("Could not reach Nebius")
        result = run_structured_literature_investigation(
            str(self.root), "paper.pdf", selector=unavailable)
        self.assertEqual(result["outcome"], "technical_failure")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(result["state"]["rejections"]), 2)

    def test_crossref_outage_is_technical_failure_with_partial_state(self):
        crossref = Mock()
        crossref.lookup.side_effect = CrossrefError("network_error", "Could not reach Crossref")
        result, _ = self.run_decisions([
            tool("analyze_pdf", {"page_numbers": [1]}), identity(),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
            tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
        ], crossref=crossref)
        self.assertEqual(result["outcome"], "technical_failure")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(crossref.lookup.call_count, 2)
        self.assertEqual(len(result["history"]), 2)

    def test_pdf_event_dispatches_structured_loop_and_writes_ris(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right"))
        literature = self.root / "Literature"
        literature.mkdir()
        poll_literature_once(str(self.root), interval=1, now_ns=0)
        (literature / "paper.pdf").write_bytes((self.root / "paper.pdf").read_bytes())
        poll_literature_once(str(self.root), interval=1, now_ns=1_000_000_000)
        choices = iter([tool("analyze_pdf", {"page_numbers": [1]}), identity(),
                        tool("crossref_lookup", {"doi": "10.1000/right", "page_number": 1}),
                        tool("finish", {})])
        crossref = Mock()
        crossref.lookup.return_value = crossref_record("10.1000/right")
        def dispatcher(root, path):
            return run_structured_literature_investigation(
                root, path, selector=lambda context: next(choices), crossref_tool=crossref)
        with patch("encore_agent.harness.runtime.OpenAlexTool.lookup", return_value={
                "status": "unknown", "oa_type": "unknown", "oa_url": None, "source": "OpenAlex"}):
            results = poll_literature_once(str(self.root), interval=1, now_ns=2_000_000_000,
                                           dispatcher=dispatcher)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["result"]["paper_identity"]["title"], "A Study")
        ris = (literature / "Paper_Metadata.ris").read_text(encoding="utf-8")
        self.assertIn("10.1000/right", ris)
        self.assertFalse((literature / "Paper_Metadata.md").exists())
        self.assertTrue((literature / "paper.pdf").exists())

    @patch.dict(os.environ, {"NEBIUS_API_KEY": "test-key"})
    def test_nebius_uses_existing_model_and_typed_functions_with_one_retry(self):
        requests = []
        replies = [nebius_call("analyze_pdf", "bad json"),
                   nebius_call("analyze_pdf", {"action": "analyze_pdf",
                                                "arguments": {"page_numbers": [1]}})]
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            return io.BytesIO(json.dumps(replies.pop(0)).encode())
        selected = choose_structured_decision({"allowed_actions": {"analyze_pdf": {}}}, opener=opener)
        self.assertEqual(selected["data"]["action"], "analyze_pdf")
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["model"], "openai/gpt-oss-120b")
        self.assertEqual(requests[0]["tool_choice"], "required")
        self.assertEqual(requests[0]["tools"][0]["function"]["parameters"]["type"], "object")
        self.assertIn("invalid_json", requests[1]["messages"][-1]["content"])


def nebius_call(name, arguments, *, finish_reason="tool_calls", usage=None):
    return {"choices": [{"finish_reason": finish_reason, "message": {"tool_calls": [{
        "type": "function", "function": {"name": name, "arguments":
        arguments if isinstance(arguments, str) else json.dumps(arguments)}}]}}],
        "usage": usage or {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12}}


class NebiusStructuredResponseTests(unittest.TestCase):
    def run_replies(self, context, replies):
        requests, events = [], []
        queue = list(replies)
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            return io.BytesIO(json.dumps(queue.pop(0)).encode())
        with patch.dict(os.environ, {"NEBIUS_API_KEY": "test-key"}):
            try:
                result = choose_structured_decision(context, opener=opener,
                                                     telemetry_sink=events.append)
                return result, requests, events
            except ActionSelectionError as exc:
                return exc, requests, events

    def test_valid_tool_and_identity(self):
        cases = [
            ({"allowed_actions": {"analyze_pdf": {}}, "allowed_submissions": ["tool"]},
             nebius_call("analyze_pdf", {"action": "analyze_pdf", "arguments": {"page_numbers": [1]}}), "tool"),
            ({"allowed_actions": {}, "allowed_submissions": ["paper_identity"]},
             nebius_call("submit_paper_identity", identity()["data"]), "paper_identity"),
        ]
        for context, reply, kind in cases:
            with self.subTest(kind=kind):
                result, requests, events = self.run_replies(context, [reply])
                self.assertEqual(result["kind"], kind)
                self.assertEqual(len(requests), 1)
                self.assertEqual(events[0]["event"], "nebius_request")
                self.assertTrue(any(item["event"] == "nebius_usage" for item in events))

    def test_skill_descriptions_and_budgets_reach_model_request(self):
        context = {"allowed_actions": {"analyze_pdf": {}, "inspect_pdf_evidence": {},
                                      "search_doi_by_metadata": {}},
                   "allowed_submissions": ["tool"], "remaining_decisions": 4,
                   "remaining_pdf_pages": 1, "analyzed_pages": [1, 3]}
        result, requests, _ = self.run_replies(context, [nebius_call(
            "analyze_pdf", {"action": "analyze_pdf", "arguments": {"page_numbers": [6]}})])
        self.assertEqual(result["data"]["arguments"]["page_numbers"], [6])
        request = requests[0]
        system_message = request["messages"][0]
        self.assertEqual(system_message["role"], "system")
        skill = system_message["content"].split("# DOI Investigation", 1)[1]
        self.assertIn("`submit_paper_identity`", skill)
        self.assertNotIn("`paper_identity`", skill)
        self.assertIn("last page", skill)
        self.assertEqual(json.loads(request["messages"][1]["content"]), context)
        functions = {tool["function"]["name"]: tool["function"] for tool in request["tools"]}
        self.assertIn("unread", functions["analyze_pdf"]["description"])
        self.assertIn("already analyzed", functions["inspect_pdf_evidence"]["description"])
        self.assertIn("integer", functions["search_doi_by_metadata"]["description"])
        from encore_agent.harness.contracts import AnalyzeAction, InspectAction, MetadataSearchAction
        for name, model in (("analyze_pdf", AnalyzeAction), ("inspect_pdf_evidence", InspectAction),
                            ("search_doi_by_metadata", MetadataSearchAction)):
            self.assertEqual(functions[name]["parameters"], model.model_json_schema())

    def test_skill_does_not_force_last_page_or_prevent_batch_selection(self):
        context = {"allowed_actions": {"analyze_pdf": {"page_numbers": {
            "min": 1, "max": 6, "exclude": [1], "remaining": 2}}},
            "allowed_submissions": ["tool"], "remaining_decisions": 5,
            "remaining_pdf_pages": 2, "pdf_page_count": 6, "analyzed_pages": [1]}
        for pages in ([2, 3], [6]):
            with self.subTest(pages=pages):
                result, _, _ = self.run_replies(context, [nebius_call("analyze_pdf", {
                    "action": "analyze_pdf", "arguments": {"page_numbers": pages}})])
                self.assertEqual(result["data"]["arguments"]["page_numbers"], pages)

    def test_search_limit_remains_strictly_validated(self):
        context = {"allowed_actions": {"search_doi_by_metadata": {}}, "allowed_submissions": ["tool"]}
        for value in ("5", 6, {"min": 1, "max": 5}):
            with self.subTest(value=value):
                invalid = nebius_call("search_doi_by_metadata", {"action": "search_doi_by_metadata",
                    "arguments": {"title": "A Study", "limit": value}})
                result, _, _ = self.run_replies(context, [invalid, invalid])
                self.assertIsInstance(result, ActionSelectionError)

    def test_identity_schema_only_accepts_block_id_arrays(self):
        context = {"allowed_actions": {}, "allowed_submissions": ["paper_identity"]}
        result, requests, _ = self.run_replies(context, [
            nebius_call("submit_paper_identity", identity()["data"])])
        self.assertEqual(result["kind"], "paper_identity")
        parameters = requests[0]["tools"][0]["function"]["parameters"]
        self.assertIn("title_evidence_ids", parameters["properties"])
        self.assertNotIn("title_evidence", parameters["properties"])

    def test_equivalent_page_arguments_are_normalized(self):
        for name, arguments, expected in [
            ("analyze_pdf", {"page_number": "1"}, {"page_numbers": [1]}),
            ("inspect_pdf_evidence", {"page_numbers": ["1"]}, {"page_number": 1,
                                                                "block_id": None, "region": None}),
            ("crossref_lookup", {"page_numbers": ["1"],
                                 "doi": "https://doi.org/10.1000/right"},
             {"page_number": 1, "doi": "10.1000/right"}),
        ]:
            with self.subTest(name=name):
                context = {"allowed_actions": {name: {}}, "allowed_submissions": ["tool"]}
                result, requests, _ = self.run_replies(context, [
                    nebius_call(name, {"action": name, "arguments": arguments})])
                self.assertEqual(len(requests), 1)
                self.assertEqual(result["data"]["arguments"], expected)

    def test_ambiguous_pages_and_unsupported_arguments_get_corrective_feedback(self):
        context = {"allowed_actions": {"inspect_pdf_evidence": {}},
                   "allowed_submissions": ["tool"]}
        bad = {"action": "inspect_pdf_evidence", "arguments": {"page_numbers": [1, 2]}}
        good = {"action": "inspect_pdf_evidence", "arguments": {"page_number": 1}}
        result, requests, _ = self.run_replies(context, [
            nebius_call("inspect_pdf_evidence", bad),
            nebius_call("inspect_pdf_evidence", good)])
        self.assertEqual(result["kind"], "tool")
        self.assertIn("exactly one page", requests[1]["messages"][-1]["content"])
        bad = {"action": "inspect_pdf_evidence", "arguments": {"page_number": 1,
                                                                 "candidates": []}}
        result, requests, _ = self.run_replies(context, [
            nebius_call("inspect_pdf_evidence", bad),
            nebius_call("inspect_pdf_evidence", good)])
        self.assertEqual(result["kind"], "tool")
        self.assertIn("Remove this unsupported field", requests[1]["messages"][-1]["content"])

    def test_doi_url_normalization_does_not_weaken_doi_validation(self):
        context = {"allowed_actions": {"crossref_lookup": {}}, "allowed_submissions": ["tool"]}
        for doi in ("https://doi.org/10.1000/right?other=1", "https://example.org/10.1000/right"):
            with self.subTest(doi=doi):
                bad = {"action": "crossref_lookup", "arguments": {"page_number": 1,
                                                                  "doi": doi}}
                result, requests, _ = self.run_replies(context, [
                    nebius_call("crossref_lookup", bad), nebius_call("crossref_lookup", bad)])
                self.assertIsInstance(result, ActionSelectionError)
                self.assertEqual(len(requests), 2)

    def test_conflicting_page_aliases_are_not_normalized(self):
        context = {"allowed_actions": {"inspect_pdf_evidence": {}},
                   "allowed_submissions": ["tool"]}
        bad = {"action": "inspect_pdf_evidence",
               "arguments": {"page_number": 1, "page_numbers": [2]}}
        result, requests, _ = self.run_replies(context, [
            nebius_call("inspect_pdf_evidence", bad),
            nebius_call("inspect_pdf_evidence", bad)])
        self.assertIsInstance(result, ActionSelectionError)
        self.assertIn("use only page_number", requests[1]["messages"][-1]["content"])

    def test_missing_field_and_incorrect_type_are_sanitized(self):
        context = {"allowed_actions": {"analyze_pdf": {}}, "allowed_submissions": ["tool"]}
        for bad, expected in [({"arguments": {"page_numbers": [1]}}, "missing"),
                              ({"action": "analyze_pdf", "arguments": {"page_numbers": "one"}}, "list_type")]:
            with self.subTest(expected=expected):
                good = {"action": "analyze_pdf", "arguments": {"page_numbers": [1]}}
                result, requests, events = self.run_replies(context, [
                    nebius_call("analyze_pdf", bad), nebius_call("analyze_pdf", good)])
                self.assertEqual(result["kind"], "tool")
                failure = next(item for item in events if item["event"] == "nebius_validation_failed")
                self.assertIn(expected, str(failure["errors"]))
                self.assertNotIn("one", str(failure))
                self.assertIn("schema_validation", requests[1]["messages"][-1]["content"])

    def test_malformed_truncated_and_repeated_failures_stop(self):
        context = {"allowed_actions": {"analyze_pdf": {}}, "allowed_submissions": ["tool"]}
        bad = nebius_call("analyze_pdf", "{")
        for first in [bad, nebius_call("analyze_pdf", {"action": "analyze_pdf",
                     "arguments": {"page_numbers": [1]}}, finish_reason="length")]:
            with self.subTest(first=first["choices"][0]["finish_reason"]):
                result, requests, events = self.run_replies(context, [first, bad])
                self.assertIsInstance(result, ActionSelectionError)
                self.assertEqual(len(requests), 2)
                self.assertEqual(len([e for e in events if e["event"] == "nebius_validation_failed"]), 2)


if __name__ == "__main__":
    unittest.main()
