"""Page-tool tests with real in-memory PDFs and temporary project files."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, RectangleObject

from encore_agent.harness.permissions import ProjectAccess, ProjectAccessError
from encore_agent.tools.pdf_reader import PdfPageError, PdfReaderTool
from encore_agent.tools.project_files import ProjectFiles
from encore_agent.tools.paper_metadata import check_doi_provenance


def pdf_bytes(texts, encrypted=False):
    """Generate actual PDF syntax to exercise parsing, rather than mock it."""
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = stream
    if encrypted:
        writer.encrypt("test-password", algorithm="RC4-128")
    output = io.BytesIO()
    writer.write(output)
    writer.close()
    return output.getvalue()


class PdfReaderTests(unittest.TestCase):
    def test_structured_evidence_keeps_info_xmp_and_doi_provenance(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 400 740 Td (https://doi.org/10.1000/main) Tj "
                        b"-300 -500 Td (1. Smith A. doi:10.1000/cited) Tj ET")
        page[NameObject("/Contents")] = stream
        writer.add_metadata({"/Title": "Raw title", "/Author": "Raw author",
                             "/Subject": "doi:10.1000/main"})
        xmp = DecodedStreamObject()
        xmp.set_data(b'<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/">'
                     b'<prism:doi>10.1000/main</prism:doi></x:xmpmeta>')
        xmp[NameObject("/Type")] = NameObject("/Metadata")
        xmp[NameObject("/Subtype")] = NameObject("/XML")
        writer._root_object[NameObject("/Metadata")] = writer._add_object(xmp)
        with (self.root / "evidence.pdf").open("wb") as output:
            writer.write(output)
        writer.close()

        result = self.tool.read_pdf_evidence("evidence.pdf")
        self.assertEqual(result["pdf_info"]["/Title"], "Raw title")
        self.assertEqual(result["pdf_info"]["/Author"], "Raw author")
        self.assertIn("<prism:doi>10.1000/main</prism:doi>", result["xmp"]["raw_xml"])
        self.assertEqual(result["pages"][0]["page_number"], 1)
        self.assertIn("https://doi.org/10.1000/main", result["pages"][0]["text"])
        self.assertEqual(result["blocks"][0]["id"], "p1-b0001")
        self.assertEqual(result["blocks"][0]["anchor"], [400.0, 740.0])
        self.assertEqual(result["blocks"][0]["font"]["base_font"], "/Helvetica")
        self.assertEqual(result["blocks"][0]["bbox_kind"], "estimated_from_text_anchor")
        page_dois = [item for item in result["doi_occurrences"] if item["source"] == "page_text"]
        self.assertEqual({item["doi"] for item in page_dois}, {"10.1000/main", "10.1000/cited"})
        main = next(item for item in page_dois if item["doi"] == "10.1000/main")
        cited = next(item for item in page_dois if item["doi"] == "10.1000/cited")
        self.assertEqual(main["original_text"], "https://doi.org/10.1000/main")
        self.assertEqual(main["anchor"], [400.0, 740.0])
        self.assertTrue(main["context_indicators"]["uncertain"])
        self.assertTrue(cited["context_indicators"]["citation_like_block"])
        self.assertFalse(cited["context_indicators"]["uncertain"])
        self.assertTrue(any(item["source"] == "xmp" and item["doi"] == "10.1000/main"
                            for item in result["doi_occurrences"]))

    def test_structured_evidence_missing_metadata_and_selected_pages(self):
        result = self.tool.read_pdf_evidence("paper.pdf", (1, 3))
        self.assertEqual([page["page_number"] for page in result["pages"]], [1, 3])
        self.assertEqual(result["pages"][1]["status"], "no_text")
        self.assertIsNone(result["xmp"]["raw_xml"])
        self.assertEqual(result["doi_occurrences"], [])
        self.assertNotIn("Published online", "".join(page["text"] for page in result["pages"]))

    def test_structured_evidence_reference_heading_and_annotation(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 72 700 Td (References) Tj "
                        b"0 -30 Td (https://doi.org/10.1000/cited) Tj ET")
        page[NameObject("/Contents")] = stream
        writer.add_uri(0, "https://doi.org/10.1000/linked", RectangleObject([50, 50, 150, 70]))
        with (self.root / "references.pdf").open("wb") as output:
            writer.write(output)
        writer.close()

        result = self.tool.read_pdf_evidence("references.pdf")
        cited = next(item for item in result["doi_occurrences"] if item["doi"] == "10.1000/cited")
        linked = next(item for item in result["doi_occurrences"] if item["doi"] == "10.1000/linked")
        self.assertTrue(cited["context_indicators"]["reference_heading_before"])
        self.assertFalse(cited["context_indicators"]["uncertain"])
        self.assertEqual(linked["source"], "page_annotation")
        self.assertEqual(linked["bbox"], [50.0, 50.0, 150.0, 70.0])
        self.assertEqual(linked["bbox_kind"], "annotation_rectangle")

    def test_structured_evidence_large_pdf_is_bounded(self):
        data = pdf_bytes(["first page doi:10.1000/first"] + ["later page doi:10.1000/later"] * 30)
        (self.root / "large.pdf").write_bytes(data)
        result = self.tool.read_pdf_evidence("large.pdf")
        self.assertEqual(result["page_count"], 31)
        self.assertEqual(len(result["pages"]), 1)
        self.assertEqual({item["doi"] for item in result["doi_occurrences"]}, {"10.1000/first"})
        with self.assertRaises(PdfPageError) as caught:
            self.tool.read_pdf_evidence("large.pdf", (1, 2, 3, 4))
        self.assertEqual(caught.exception.code, "invalid_request")
        with self.assertRaises(ValueError):
            PdfReaderTool(self.files, max_bytes=len(data) - 1).read_pdf_evidence("large.pdf")
        with self.assertRaises(PdfPageError) as caught:
            PdfReaderTool(self.files, max_text_chars=8).read_pdf_evidence("large.pdf")
        self.assertEqual(caught.exception.code, "text_limit")

    def test_structured_evidence_bounds_compressed_xmp(self):
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        xmp = DecodedStreamObject()
        xmp.set_data(b'<x:xmpmeta xmlns:x="adobe:ns:meta/">' + b'A' * 5000 + b'</x:xmpmeta>')
        encoded = xmp.flate_encode()
        encoded[NameObject("/Type")] = NameObject("/Metadata")
        encoded[NameObject("/Subtype")] = NameObject("/XML")
        writer._root_object[NameObject("/Metadata")] = writer._add_object(encoded)
        with (self.root / "compressed.pdf").open("wb") as output:
            writer.write(output)
        writer.close()
        with self.assertRaises(PdfPageError) as caught:
            self.tool.read_pdf_evidence("compressed.pdf", max_xmp_bytes=500)
        self.assertEqual(caught.exception.code, "metadata_limit")

    def test_matching_pdf_subject_and_crossmark_link_supply_doi_candidate(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        contents = DecodedStreamObject()
        contents.set_data(b"")
        page[NameObject("/Contents")] = contents
        writer.add_metadata({"/Subject": "Journal article doi:10.1000/main"})
        writer.add_uri(0, "https://crossmark.crossref.org/dialog/?doi=10.1000/main&domain=pdf",
                       RectangleObject([0, 0, 50, 20]))
        with (self.root / "doi.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        page = self.tool.read_pdf_page("doi.pdf", 1)
        self.assertEqual(page["metadata_doi_candidates"][0]["doi"], "10.1000/main")

    def test_mismatched_pdf_subject_and_crossmark_link_do_not_supply_doi(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        contents = DecodedStreamObject()
        contents.set_data(b"")
        page[NameObject("/Contents")] = contents
        writer.add_metadata({"/Subject": "Journal article doi:10.1000/main"})
        writer.add_uri(0, "https://crossmark.crossref.org/dialog/?doi=10.1000/other&domain=pdf",
                       RectangleObject([0, 0, 50, 20]))
        with (self.root / "doi.pdf").open("wb") as stream:
            writer.write(stream)
        writer.close()
        self.assertEqual(self.tool.read_pdf_page("doi.pdf", 1)["metadata_doi_candidates"], [])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = Mock()
        self.files = ProjectFiles(ProjectAccess(self.root), self.log)
        self.tool = PdfReaderTool(self.files)
        self.data = pdf_bytes(["Example paper Alice Smith", "Published online March 2024", ""])
        (self.root / "paper.pdf").write_bytes(self.data)

    def assert_pdf_error(self, code, callback):
        with self.assertRaises(PdfPageError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)

    def test_reader_can_extract_page_two_without_page_one(self):
        result = self.tool.read_pdf_page("paper.pdf", 2)
        self.assertEqual(result["page_number"], 2)
        self.assertEqual(result["page_count"], 3)
        self.assertEqual(result["status"], "ok")
        self.assertIn("Published online March 2024", result["text"])
        self.assertIn("Published online March 2024", result["normalized_text"])
        self.assertNotIn("Alice Smith", result["text"])
        self.assertIn("Alice Smith", self.tool.read_pdf_page("paper.pdf", 1)["text"])
        self.assertEqual((self.root / "paper.pdf").read_bytes(), self.data)


    def test_reference_and_bare_doi_are_not_verified(self):
        for text, context in (("References DOI 10.1000/other.", "reference"),
                              ("Smith, A. (2020). Cited paper. DOI 10.1000/other.", "reference"),
                              ("https://doi.org/10.1000/other", "ambiguous")):
            with self.subTest(text=text):
                result = check_doi_provenance(1, text, "10.1000/other")
                self.assertEqual(result["status"], "needs_review")
                self.assertEqual(result["context"], context)




    def test_blank_page_is_no_text_not_automatic_ocr_claim(self):
        result = self.tool.read_pdf_page("paper.pdf", 3)
        self.assertEqual(result["status"], "no_text")
        self.assertEqual(result["normalized_text"], "")

    def test_invalid_page_numbers(self):
        for page in [0, -1, True, "1", 1.5]:
            with self.subTest(page=page):
                self.assert_pdf_error("invalid_page", lambda: self.tool.read_pdf_page("paper.pdf", page))
        self.assert_pdf_error("page_out_of_range", lambda: self.tool.read_pdf_page("paper.pdf", 4))

    def test_file_boundary_and_missing_files(self):
        for path in ["../outside.pdf", str(self.root / "paper.pdf")]:
            with self.subTest(path=path), self.assertRaises(ProjectAccessError):
                self.tool.read_pdf_page(path, 1)
        with self.assertRaises(ProjectAccessError):
            self.tool.read_pdf_page("missing.pdf", 1)

    def test_limits_do_not_return_truncated_evidence(self):
        self.assertEqual(self.files.read_bytes("paper.pdf", len(self.data)), self.data)
        with self.assertRaisesRegex(ValueError, "read limit"):
            PdfReaderTool(self.files, max_bytes=len(self.data) - 1).read_pdf_page("paper.pdf", 1)
        self.assert_pdf_error("text_limit", lambda: PdfReaderTool(self.files, max_text_chars=5).read_pdf_page("paper.pdf", 1))
        for limit in [0, -1, True, "100"]:
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                PdfReaderTool(self.files, max_bytes=limit)

    def test_hard_link_is_rejected(self):
        os.link(self.root / "paper.pdf", self.root / "linked.pdf")
        with self.assertRaises(ProjectAccessError):
            self.tool.read_pdf_page("linked.pdf", 1)

    def test_symlink_is_rejected(self):
        try:
            (self.root / "linked.pdf").symlink_to(self.root / "paper.pdf")
        except OSError:
            self.skipTest("Symbolic-link creation is not permitted")
        with self.assertRaises(ProjectAccessError):
            self.tool.read_pdf_page("linked.pdf", 1)

    def test_non_pdf_and_corrupt_pdf(self):
        (self.root / "fake.pdf").write_bytes(b"not a PDF")
        self.assert_pdf_error("invalid_pdf", lambda: self.tool.read_pdf_page("fake.pdf", 1))
        (self.root / "broken.pdf").write_bytes(b"%PDF-1.7\n%%EOF\n")
        self.assert_pdf_error("unreadable_pdf", lambda: self.tool.read_pdf_page("broken.pdf", 1))

    def test_encrypted_pdf(self):
        (self.root / "locked.pdf").write_bytes(pdf_bytes(["Secret"], encrypted=True))
        self.assert_pdf_error("encrypted_pdf", lambda: self.tool.read_pdf_page("locked.pdf", 1))

    def test_logs_contain_metadata_but_not_page_text(self):
        self.tool.read_pdf_page("paper.pdf", 1)
        self.assert_pdf_error("page_out_of_range", lambda: self.tool.read_pdf_page("paper.pdf", 4))
        calls = str(self.log.record.call_args_list)
        self.assertIn("pdf_page_read", calls)
        self.assertIn("pdf_page_error", calls)
        self.assertNotIn("Alice Smith", calls)


if __name__ == "__main__":
    unittest.main()
