
"""Standalone unit tests for independent DOI verification."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from io import BytesIO
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    RectangleObject,
)

from encore_agent.harness.contracts import (
    CrossrefRecord,
    PDFEvidence,
    PaperIdentity,
)
from encore_agent.harness.permissions import ProjectAccess
from encore_agent.tools.doi_verification import verify_doi_evidence
from encore_agent.tools.pdf_reader import PdfReaderTool
from encore_agent.tools.project_files import ProjectFiles


REF = {
    "source": "page_text",
    "page_number": 1,
    "block_id": "p1-b0001",
}


def pdf_bytes(text: str | list[str], metadata: dict[str, str] | None = None,
              crossmark_doi: str | None = None) -> bytes:
    if isinstance(text, list):
        text = "\n".join(text)
    """Create a one-page PDF with extractable text using pypdf."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if metadata:
        writer.add_metadata(metadata)

    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })

    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): writer._add_object(font),
        }),
    })

    escaped = (
        text.replace("\\", "\\\\")
            .replace("(", "\\(")
            .replace(")", "\\)")
    )

    stream = DecodedStreamObject()
    stream.set_data(
        f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    )
    page[NameObject("/Contents")] = writer._add_object(stream)
    if crossmark_doi:
        writer.add_uri(0, f"https://crossmark.crossref.org/dialog/?doi={crossmark_doi}&domain=pdf",
                       RectangleObject([480, 700, 555, 720]))

    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def identity(title="A Study", authors=None):
    if authors is None:
        authors = ["Alice Smith"]
    return {
        "title": title,
        "authors": authors,
        "title_evidence": [REF],
        "author_evidence": [REF],
    }


def crossref_record(doi="10.1000/right", title="A Study"):
    return {
        "doi": doi,
        "apa_citation": "Smith, A. (2024). A Study.",
        "metadata": {
            "DOI": doi,
            "title": [title],
            "author": [{"given": "Alice", "family": "Smith"}],
        },
    }


class DOIVerificationTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

        (self.root / "paper.pdf").write_bytes(
            pdf_bytes("A Study Alice Smith https://doi.org/10.1000/right")
        )

        self.pdf = PDFEvidence.model_validate(
            PdfReaderTool(
                ProjectFiles(ProjectAccess(self.root), Mock())
            ).read_pdf_evidence("paper.pdf")
        )

        self.claimed = PaperIdentity.model_validate(identity())
    def verify(self, *, pdf=None, claimed=None, doi="10.1000/right", record=None):
        return verify_doi_evidence(
            pdf if pdf is not None else self.pdf,
            claimed if claimed is not None else self.claimed,
            record if record is not None else CrossrefRecord.model_validate(
                crossref_record()
            ),
            doi,
        )

    def later_page(self, lines, *, reference=False):
        evidence = self.pdf.model_dump()
        template = evidence["blocks"][0]
        blocks = []
        for index, (text, y) in enumerate(lines, 1):
            block = deepcopy(template)
            block.update(id=f"p2-b{index:04d}", page_number=2, text=text,
                         anchor=[72.0, float(y)], bbox=[72.0, float(y), 200.0, float(y + 10)])
            blocks.append(block)
        evidence["page_count"] = 2
        evidence["pages"].append({"page_number": 2, "text": "\n".join(text for text, _ in lines),
                                  "status": "ok", "width": 612.0, "height": 792.0,
                                  "block_ids": [block["id"] for block in blocks]})
        evidence["blocks"].extend(blocks)
        doi_block = next(block for block in blocks if "10.1000/right" in block["text"])
        occurrence = deepcopy(evidence["doi_occurrences"][0])
        occurrence.update(page_number=2, block_id=doi_block["id"],
                          original_text="10.1000/right", surrounding_text=doi_block["text"],
                          anchor=doi_block["anchor"], bbox=doi_block["bbox"])
        occurrence["context_indicators"]["reference_heading_before"] = reference
        evidence["doi_occurrences"] = [occurrence]
        return PDFEvidence.model_validate(evidence)

    def test_last_page_bibliographic_header_in_reverse_block_order(self):
        pdf = self.later_page([("Study", 612), ("A", 622), ("Alice Smith", 599),
                               ("DOI: 10.1000/right", 545), ("12", 553), ("Science", 553)])
        data = crossref_record()
        data["metadata"]["container-title"] = ["Science"]
        result = self.verify(pdf=pdf, record=CrossrefRecord.model_validate(data))
        self.assertEqual(result.status, "verified")
        self.assertTrue({"p2-b0001", "p2-b0002", "p2-b0003", "p2-b0004", "p2-b0006"}
                        <= {ref.block_id for ref in result.evidence if ref.page_number == 2})

    def test_unlabelled_bibliographic_section_requires_matching_details(self):
        data = crossref_record()
        data["metadata"]["container-title"] = ["Science"]
        for lines, status in [
            ([("A Study Alice Smith Science DOI: 10.1000/right", 600)], "verified"),
            ([("Another Title Alice Smith Science DOI: 10.1000/right", 600)], "unresolved"),
            ([("A Study Bob Jones Science DOI: 10.1000/right", 600)], "unresolved"),
            ([("A Study Alice Smith Different Journal DOI: 10.1000/right", 600)], "unresolved"),
            ([("Supplementary A Study Alice Smith Science DOI: 10.1000/right", 600)], "unresolved"),
            ([("1. A Study Alice Smith Science DOI: 10.1000/right", 600)], "unresolved"),
        ]:
            with self.subTest(lines=lines):
                self.assertEqual(self.verify(pdf=self.later_page(lines),
                    record=CrossrefRecord.model_validate(data)).status, status)
        data["metadata"]["author"] = [{"given": "Bob", "family": "Jones"}]
        pdf = self.later_page([("A Study Alice Smith Science DOI: 10.1000/right", 600)])
        self.assertEqual(self.verify(pdf=pdf, record=CrossrefRecord.model_validate(data)).status, "mismatched")

    def test_matching_reference_only_is_not_verified(self):
        data = crossref_record()
        data["metadata"]["container-title"] = ["Science"]
        pdf = self.later_page([("A Study Alice Smith Science DOI: 10.1000/right", 600)], reference=True)
        result = self.verify(pdf=pdf, record=CrossrefRecord.model_validate(data))
        self.assertEqual(result.status, "unresolved")
        self.assertIn("doi_only_in_reference_or_unrelated_context", result.reasons)

    def test_valid_doi_is_verified(self):
        result = self.verify()

        self.assertEqual(result.status, "verified")
        self.assertEqual(result.reasons, [])

    def test_external_verification_requires_independent_year_or_journal(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes("A Study Alice Smith Published: 2024 Journal: Science"))
        pdf = PDFEvidence.model_validate(PdfReaderTool(
            ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        data = crossref_record()
        data["metadata"].update({"published": {"date-parts": [[2024]]}, "container-title": ["Science"]})
        for field, value in (("publication_year", 2024), ("journal", "Science")):
            with self.subTest(field=field):
                claim = identity()
                claim[field] = value
                claim[field + "_evidence"] = [REF]
                result = self.verify(pdf=pdf, claimed=PaperIdentity.model_validate(claim),
                                     record=CrossrefRecord.model_validate(data))
                self.assertEqual(result.status, "verified_external")
                self.assertEqual(result.method, "external_metadata")
                self.assertIn("first_author", result.matched_fields)
                self.assertIn("year" if field == "publication_year" else "journal", result.matched_fields)
        missing = self.verify(pdf=pdf, record=CrossrefRecord.model_validate(data))
        self.assertEqual(missing.status, "unresolved")

    def test_external_rejects_conflicting_and_unbacked_metadata(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes("A Study Alice Smith Published: 2024 Journal: Science"))
        pdf = PDFEvidence.model_validate(PdfReaderTool(
            ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        claim = identity()
        claim.update(publication_year=2024, publication_year_evidence=[REF], journal="Science", journal_evidence=[REF])
        base = crossref_record()
        base["metadata"].update({"published": {"date-parts": [[2024]]}, "container-title": ["Science"]})
        for field, value in (("title", ["Unrelated paper"]), ("author", [{"given": "Bob", "family": "Jones"}]),
                             ("published", {"date-parts": [[2020]]}), ("container-title", ["Nature"])):
            with self.subTest(field=field):
                data = {**base, "metadata": {**base["metadata"], field: value}}
                result = self.verify(pdf=pdf, claimed=PaperIdentity.model_validate(claim),
                                     record=CrossrefRecord.model_validate(data))
                self.assertEqual(result.status, "mismatched")
                self.assertTrue(result.conflicting_evidence or field == "title")
        claim["publication_year"] = 2020
        result = self.verify(pdf=pdf, claimed=PaperIdentity.model_validate(claim), record=CrossrefRecord.model_validate(base))
        self.assertEqual(result.status, "unresolved")
        self.assertIn("pdf_year_evidence_missing", result.reasons)

    def test_reference_only_doi_needs_independent_metadata(self):
        writer = PdfWriter()
        for text in ("A Study Alice Smith Published: 2024", "References\n1. Smith A. doi:10.1000/right"):
            writer.add_page(PdfReader(BytesIO(pdf_bytes(text))).pages[0])
        with (self.root / "paper.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        pdf = PDFEvidence.model_validate(PdfReaderTool(
            ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf", (1, 2)))
        data = crossref_record()
        data["metadata"]["published"] = {"date-parts": [[2024]]}
        record = CrossrefRecord.model_validate(data)
        self.assertEqual(self.verify(pdf=pdf, record=record).status, "unresolved")
        claim = identity()
        claim.update(publication_year=2024, publication_year_evidence=[REF])
        self.assertEqual(self.verify(pdf=pdf, claimed=PaperIdentity.model_validate(claim), record=record).status,
                         "verified_external")

    def test_slide_seq_inventory_can_use_first_page_journal_evidence(self):
        papers = list((Path(__file__).resolve().parents[4] / "SamplePapers").glob("Rodriques-2019-Slide-seq*.pdf"))
        if not papers:
            self.skipTest("Slide-seq sample PDF not available")
        files = Mock()
        files.read_bytes.return_value = papers[0].read_bytes()
        data = PdfReaderTool(files).read_pdf_evidence("paper.pdf", (1,), scan_all_dois=True)
        inventory = data.pop("doi_inventory")
        doi = "10.1126/science.aaw1219"
        self.assertTrue(any(item["doi"] == doi and item["page_number"] == 6 for item in inventory))
        title = "Slide-seq: A scalable technology for measuring genome-wide expression at high spatial resolution"
        ref = lambda block: {"source": "page_text", "page_number": 1, "block_id": block}
        claim = PaperIdentity.model_validate({"title": title, "authors": ["Samuel G. Rodriques"],
            "title_evidence": [ref("p1-b0002"), ref("p1-b0003"), ref("p1-b0004")],
            "author_evidence": [ref("p1-b0005")], "journal": "Science", "journal_evidence": [ref("p1-b0277")]})
        record = crossref_record(doi=doi, title=title)
        record["metadata"].update({"author": [{"given": "Samuel G.", "family": "Rodriques"}],
                                   "container-title": ["Science"]})
        result = self.verify(pdf=PDFEvidence.model_validate(data), claimed=claim, doi=doi,
                             record=CrossrefRecord.model_validate(record))
        self.assertEqual(result.status, "verified_external")
        self.assertIn("journal", result.matched_fields)

    def test_crossref_doi_mismatch(self):
        wrong_record = CrossrefRecord.model_validate(
            crossref_record(doi="10.1000/wrong")
        )

        result = self.verify(record=wrong_record)

        self.assertEqual(result.status, "mismatched")
        self.assertIn("crossref_doi_mismatch", result.reasons)

    def test_conflicting_explicit_pdf_doi(self):
        evidence = self.pdf.model_dump()

        evidence["doi_occurrences"].append({
            "doi": "10.1000/other",
            "original_text": "10.1000/other",
            "source": "pdf_info",
            "page_number": None,
            "block_id": None,
            "anchor": None,
            "anchor_kind": None,
            "bbox": None,
            "bbox_kind": None,
            "field": "/DOI",
            "surrounding_text": "10.1000/other",
            "context_indicators": {
                "reference_heading_before": False,
                "citation_like_block": False,
                "uncertain": True,
            },
        })

        modified_pdf = PDFEvidence.model_validate(evidence)
        result = self.verify(pdf=modified_pdf)

        self.assertEqual(result.status, "mismatched")
        self.assertIn("conflicting_explicit_pdf_doi", result.reasons)

    def test_invented_title_is_not_supported_by_pdf_blocks(self):
        claimed = PaperIdentity.model_validate(
            identity(title="A Different Study", authors=["Bob Jones"])
        )

        result = self.verify(claimed=claimed)

        self.assertEqual(result.status, "unresolved")
        self.assertIn("title_not_supported_by_pdf_blocks", result.reasons)

    def test_cao_li_and_kleshchevnikov_without_author_blocks(self):
        cases = [
            ("Cao", "Integrated analysis of multimodal single-cell data with structural similarity",
             "Yingxin Cao, J i eW u", "Yingxin Cao", "10.1093/nar/gkac781", None, "verified"),
            ("Li", "Benchmarking spatial and single-cell transcriptomics integration methods",
             "Bin Li1,7, Xinfeng Y ao1", "Bin Li", "10.1038/s41592-022-01480-9",
             {"/Author": "Bin Li"}, "verified"),
            ("Kleshchevnikov", "Cell2location maps fine-grained cell types in spatial transcriptomics",
             "Vitalii Kleshchevnikov, T ong Li", "Vitalii Kleshchevnikov",
             "10.1038/s41587-021-01139-4",
             {"/Author": "Vitalii Kleshchevnikov",
              "/Subject": "Nature Biotechnology, doi:10.1038/s41587-021-01139-4"}, "unresolved"),
        ]
        for label, title, author_text, first_author, doi, metadata, expected in cases:
            with self.subTest(paper=label):
                text = f"{title} {author_text}"
                if label != "Kleshchevnikov":
                    text += f" https://doi.org/{doi}"
                (self.root / "paper.pdf").write_bytes(pdf_bytes(text, metadata))
                pdf = PDFEvidence.model_validate(PdfReaderTool(
                    ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
                given, family = first_author.split(" ", 1)
                record_data = crossref_record(doi=doi, title=title)
                record_data["metadata"]["author"] = [{"given": given, "family": family}]
                claimed = PaperIdentity.model_validate({
                    "title": title, "authors": [first_author], "title_evidence": [REF]})
                result = self.verify(pdf=pdf, claimed=claimed,
                                     record=CrossrefRecord.model_validate(record_data), doi=doi)
                self.assertEqual(result.status, expected)
                self.assertNotIn("authors_not_supported_by_pdf_blocks", result.reasons)
                if label == "Kleshchevnikov":
                    self.assertIn("doi_provenance_ambiguous", result.reasons)
                else:
                    self.assertEqual(result.reasons, [])

    def test_kleshchevnikov_subject_and_crossmark_verify_without_doi_overextension(self):
        doi = "10.1038/s41587-021-01139-4"
        title = "Cell2location maps fine-grained cell types in spatial transcriptomics"
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            title + " Vitalii Kleshchevnikov",
            {"/Author": "Vitalii Kleshchevnikov",
             "/Subject": "Nature Biotechnology, doi:" + doi}, doi))
        pdf = PDFEvidence.model_validate(PdfReaderTool(
            ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        self.assertEqual({item.doi for item in pdf.doi_occurrences}, {doi})
        self.assertTrue(any(item.source == "page_annotation"
                            and item.surrounding_text.endswith("&domain=pdf")
                            for item in pdf.doi_occurrences))
        record = crossref_record(doi=doi, title=title)
        record["metadata"]["author"] = [{"given": "Vitalii", "family": "Kleshchevnikov"}]
        claimed = PaperIdentity.model_validate({
            "title": title, "authors": ["Vitalii Kleshchevnikov"], "title_evidence": [REF]})
        result = self.verify(pdf=pdf, claimed=claimed, doi=doi,
                             record=CrossrefRecord.model_validate(record))
        self.assertEqual(result.status, "verified")

    def test_crossmark_without_matching_pdf_subject_remains_ambiguous(self):
        doi = "10.1038/s41587-021-01139-4"
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith", None, doi))
        pdf = PDFEvidence.model_validate(PdfReaderTool(
            ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        record = CrossrefRecord.model_validate(crossref_record(doi=doi))
        result = self.verify(pdf=pdf, doi=doi, record=record)
        self.assertEqual(result.status, "unresolved")
        self.assertIn("doi_provenance_ambiguous", result.reasons)

    def test_corroborated_pdf_author_metadata_conflicts_with_crossref(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(
            "A Study Alice Smith https://doi.org/10.1000/right",
            {"/Author": "Alice Smith"}))
        pdf = PDFEvidence.model_validate(PdfReaderTool(
            ProjectFiles(ProjectAccess(self.root), Mock())).read_pdf_evidence("paper.pdf"))
        record_data = crossref_record()
        record_data["metadata"]["author"] = [{"given": "Bob", "family": "Jones"}]
        result = self.verify(pdf=pdf,
                             record=CrossrefRecord.model_validate(record_data))
        self.assertEqual(result.status, "mismatched")
        self.assertIn("crossref_author_conflict", result.reasons)

    def test_crossref_title_conflict(self):
        wrong_title = CrossrefRecord.model_validate(
            crossref_record(title="An Unrelated Article")
        )

        result = self.verify(record=wrong_title)

        self.assertEqual(result.status, "mismatched")
        self.assertIn("crossref_title_conflict", result.reasons)


if __name__ == "__main__":
    unittest.main()
