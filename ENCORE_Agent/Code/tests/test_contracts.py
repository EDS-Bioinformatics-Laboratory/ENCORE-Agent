"""Structural contract checks; no LLM or network calls."""

import json
import unittest

from pydantic import ValidationError

from encore_agent.harness.contracts import (
    ToolAction, DOICandidate, EvidenceReference,
    InvestigationResult, PDFEvidence, PaperIdentity,
)


def example_evidence():
    """Match the dictionary returned by PdfReaderTool.read_pdf_evidence()."""
    return {
        "path": "Literature/example.pdf", "page_count": 2,
        "pdf_info": {"/Title": "Example"},
        "xmp": {"raw_xml": None, "raw_xml_base64": None, "fields": []},
        "pages": [{"page_number": 1, "text": "DOI: 10.1234/example",
                   "status": "ok", "width": 612.0, "height": 792.0,
                   "block_ids": ["p1-b0001"]}],
        "blocks": [{"id": "p1-b0001", "page_number": 1,
                    "text": "DOI: 10.1234/example", "anchor": [50.0, 700.0],
                    "bbox": [50.0, 700.0, 160.0, 712.0],
                    "bbox_kind": "estimated_from_text_anchor",
                    "font": {"base_font": "Helvetica", "size_points_estimate": 12.0}}],
        "doi_occurrences": [{"doi": "10.1234/example", "original_text": "10.1234/example",
                             "source": "page_text", "page_number": 1,
                             "block_id": "p1-b0001", "anchor": [50.0, 700.0],
                             "anchor_kind": "estimated_within_block",
                             "bbox": [50.0, 700.0, 160.0, 712.0],
                             "bbox_kind": "estimated_from_text_anchor", "field": None,
                             "surrounding_text": "DOI: 10.1234/example",
                             "context_indicators": {
                                 "reference_heading_before": False,
                                 "citation_like_block": False, "uncertain": True}}],
        "coordinate_system": "PDF points, origin at bottom left",
    }


class ContractTests(unittest.TestCase):
    def test_pdf_evidence_accepts_existing_tool_shape_and_serializes(self):
        evidence = PDFEvidence.model_validate(example_evidence())
        self.assertEqual(evidence.blocks[0].id, "p1-b0001")
        self.assertEqual(json.loads(evidence.model_dump_json())["doi_occurrences"][0]["doi"],
                         "10.1234/example")
        self.assertIn("$defs", PDFEvidence.model_json_schema())

    def test_pdf_evidence_rejects_broken_references(self):
        evidence = example_evidence()
        evidence["blocks"][0]["id"] = "p2-b0001"
        with self.assertRaises(ValidationError):
            PDFEvidence.model_validate(evidence)
        evidence = example_evidence()
        evidence["pages"].append(evidence["pages"][0].copy())
        with self.assertRaises(ValidationError):
            PDFEvidence.model_validate(evidence)

    def test_doi_candidate_rejects_malformed_doi_and_preserves_raw_text(self):
        candidate = example_evidence()["doi_occurrences"][0]
        candidate["doi"] = "10.1234/EXAMPLE"
        candidate["original_text"] = "https://doi.org/10.1234/EXAMPLE"
        parsed = DOICandidate.model_validate(candidate)
        self.assertEqual(parsed.doi, "10.1234/example")
        self.assertEqual(parsed.original_text, "https://doi.org/10.1234/EXAMPLE")
        for invalid in ("https://doi.org/10.1234/example", "10.1234/example.", "not-a-doi"):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                DOICandidate.model_validate({**candidate, "doi": invalid})

    def test_evidence_reference_format_and_location(self):
        valid = EvidenceReference(source="page_text", page_number=1, block_id="p1-b0001")
        self.assertEqual(valid.block_id, "p1-b0001")
        for bad in ({"source": "page_text", "page_number": 2, "block_id": "p1-b0001"},
                    {"source": "page_text", "page_number": 1, "block_id": "block-1"},
                    {"source": "pdf_info", "page_number": 1, "field": "/Title"}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                EvidenceReference.model_validate(bad)

    def test_nullable_identity(self):
        self.assertIsNone(PaperIdentity.model_validate({}).title)
        with self.assertRaises(ValidationError):
            PaperIdentity(authors=[])

    def test_discriminated_actions_reject_wrong_arguments_and_extra_fields(self):
        action = ToolAction.model_validate({"action": "crossref_lookup",
                                             "arguments": {"doi": "10.1234/example",
                                                           "page_number": 1}})
        self.assertEqual(action.root.action, "crossref_lookup")
        self.assertEqual(json.loads(action.model_dump_json())["arguments"]["doi"],
                         "10.1234/example")
        external = ToolAction.model_validate({"action": "crossref_lookup",
                                              "arguments": {"doi": "10.1234/example"}})
        self.assertIsNone(external.root.arguments.page_number)
        self.assertIn("discriminator", json.dumps(ToolAction.model_json_schema()))
        for bad in (
            {"action": "inspect_pdf_evidence", "arguments": {"page_number": 0}},
            {"action": "inspect_pdf_evidence", "arguments": {"page_number": True}},
            {"action": "inspect_pdf_evidence", "arguments": {"doi": "10.1234/example"}},
            {"action": "finish", "arguments": {"page_number": 1}},
            {"action": "crossref_lookup", "arguments": {"page_number": 1}},
            {"action": "delete_file", "arguments": {}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ToolAction.model_validate(bad)

    def test_investigation_result_round_trip(self):
        result = InvestigationResult(source_pdf="Literature/example.pdf", status="unresolved",
                                     verified_doi=None, unresolved_issues=["DOI is in a reference"],
                                     completion_reason="Evidence remains ambiguous")
        self.assertEqual(InvestigationResult.model_validate_json(result.model_dump_json()), result)
        self.assertIn("properties", InvestigationResult.model_json_schema())


if __name__ == "__main__":
    unittest.main()
