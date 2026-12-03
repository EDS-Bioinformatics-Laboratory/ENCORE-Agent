"""Deterministic prioritization of structured PDF DOI evidence."""

import logging
import unittest
from pathlib import Path
from unittest.mock import Mock

from pydantic import ValidationError

from encore_agent.harness.contracts import DOICandidate, RankedDOI
from encore_agent.harness.permissions import ProjectAccess
from encore_agent.tools.doi_ranking import rank_doi_candidates
from encore_agent.tools.pdf_reader import PdfReaderTool
from encore_agent.tools.project_files import ProjectFiles
from tests.evidence_fixtures import example_evidence
from encore_agent.tools.doi_ranking import _factors

def occurrence(doi, *, source="page_text", page=1, block="p1-b0001",
               text=None, field=None, y=700.0, reference=False, citation=False):
    return {
        "doi": doi, "original_text": text or doi, "source": source,
        "page_number": page if source in ("page_text", "page_annotation") else None,
        "block_id": block if source == "page_text" else None,
        "anchor": [400.0, y] if source == "page_text" else None,
        "anchor_kind": "estimated_within_block" if source == "page_text" else None,
        "bbox": None, "bbox_kind": None, "field": field,
        "surrounding_text": text or doi,
        "context_indicators": {"reference_heading_before": reference,
                               "citation_like_block": citation,
                               "uncertain": not (reference or citation)},
    }


class RankingTests(unittest.TestCase):
    def test_deduplicates_without_losing_occurrences_and_ranks_multiple(self):
        evidence = example_evidence()
        evidence["doi_occurrences"] = [
            occurrence("10.1234/main", text="https://doi.org/10.1234/main"),
            occurrence("10.1234/main", source="xmp", page=None, block=None,
                       field="{prism}doi"),
            occurrence("10.1234/cited", reference=True),
        ]
        ranked = rank_doi_candidates(evidence)
        self.assertEqual([item.doi for item in ranked], ["10.1234/main"])
        self.assertEqual(len(ranked[0].occurrences), 2)
        self.assertIn("independent_source_types (+10)", ranked[0].factors)
        self.assertEqual(RankedDOI.model_validate_json(ranked[0].model_dump_json()), ranked[0])
        self.assertEqual(DOICandidate.model_validate(ranked[0].occurrences[0].model_dump()).rank, 1)

    def test_positional_scores(self):
    
        page_heights = {1: 800.0, 2: 800.0, 3: 800.0}

        cases = [
            # (page, y-coordinate, expected score)
            (1, 760.0, 90),  # Header
            (1, 400.0, 80),  # First-page body
            (1, 40.0, 90),   # Footer
            (2, 400.0, 50),  # Second-page body
            (3, 400.0, 10),  # Later-page body
        ]

        for page, y, expected in cases:
            with self.subTest(page=page, y=y):
                item = DOICandidate.model_validate(
                    occurrence(
                    "10.1234/example",
                    page=page,
                    block=f"p{page}-b0001",
                    y=y,
                )
                )

                score, factors = _factors(item, page_heights)

                self.assertEqual(score, expected)
                self.assertEqual(len(factors), 1)

    def test_conflicting_metadata_is_flagged_not_resolved(self):
        evidence = example_evidence()
        evidence["doi_occurrences"] = [
            occurrence("10.1234/one", source="xmp", field="{prism}doi"),
            occurrence("10.1234/two", source="pdf_info", field="/DOI"),
        ]
        ranked = rank_doi_candidates(evidence)
        self.assertEqual(len(ranked), 2)
        self.assertTrue(all("conflicting_explicit_metadata_dois" in row.warnings for row in ranked))

    def test_reference_doi_is_excluded(self):
        evidence = example_evidence()
        evidence["doi_occurrences"] = [
            occurrence("10.1234/reference", reference=True),
            occurrence("10.1234/main"),
        ]
        ranked = rank_doi_candidates(evidence)
        self.assertEqual(ranked[0].doi, "10.1234/main")
        self.assertEqual(len(ranked), 1)

    def test_later_page_and_invalid_input(self):
        evidence = example_evidence()
        evidence["pages"].append({"page_number": 2, "text": "10.1234/later", "status": "ok",
                                  "width": 612.0, "height": 792.0, "block_ids": ["p2-b0001"]})
        evidence["blocks"].append({**evidence["blocks"][0], "id": "p2-b0001",
                                   "page_number": 2})
        evidence["doi_occurrences"] = [occurrence("10.1234/first"),
                                       occurrence("10.1234/later", page=2, block="p2-b0001")]
        self.assertEqual(rank_doi_candidates(evidence)[0].doi, "10.1234/first")
        evidence["doi_occurrences"][0]["doi"] = "invalid"
        with self.assertRaises(ValidationError):
            rank_doi_candidates(evidence)

    def test_cao_standalone_first_page_doi_when_local_pdf_available(self):
        sample = Path(__file__).resolve().parents[4] / "SamplePapers"
        paper = next(sample.rglob("Cao-2022-*.pdf"), None)
        if paper is None:
            self.skipTest("Local Cao PDF is not available")
        previous = logging.getLogger("pypdf").level
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        try:
            files = ProjectFiles(ProjectAccess(sample), Mock())
            evidence = PdfReaderTool(files).read_pdf_evidence(paper.relative_to(sample).as_posix())
        finally:
            logging.getLogger("pypdf").setLevel(previous)
        ranked = rank_doi_candidates(evidence)
        cao = next(item for item in ranked if item.doi == "10.1093/nar/gkac781")
        self.assertEqual(cao.rank, 1)
        self.assertTrue(any(item.page_number == 1 and item.anchor is not None
                            for item in cao.occurrences))
        self.assertTrue(any("first_page" in factor or "metadata" in factor
                            for factor in cao.factors))

    def test_first_page_doi_ordering(self):
        evidence = example_evidence()

        evidence["doi_occurrences"] = [
            occurrence("10.1234/first", y=500.0),
            occurrence("10.1234/second", y=400.0),
            occurrence("10.1234/third", y=300.0),
        ]

        ranked = rank_doi_candidates(evidence)

        scores = {
            item.doi: item.score
            for item in ranked
        }

        self.assertEqual(scores["10.1234/first"], 80)
        self.assertEqual(scores["10.1234/second"], 70)
        self.assertEqual(scores["10.1234/third"], 60)


if __name__ == "__main__":
    unittest.main()
