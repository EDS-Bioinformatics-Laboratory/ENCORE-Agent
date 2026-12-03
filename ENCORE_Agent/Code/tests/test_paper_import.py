"""Step-one contract tests: handwritten text, no PDFs, APIs, or file writes."""

import copy
import unittest

from encore_agent.tools.paper_metadata import (
    compare_crossref_to_pdf, find_doi_candidates, parse_apa_sections,
    format_vancouver_citation, render_apa_section, render_markdown, validate_metadata,
)


class MetadataTests(unittest.TestCase):
    def test_vancouver_citation_uses_short_journal_and_six_authors(self):
        authors = [{"given": "Alice Beth", "family": f"Smith{i}"} for i in range(7)]
        record = {"doi": "10.1000/example", "metadata": {
            "title": ["Example paper"], "author": authors,
            "container-title": ["Example Journal"], "short-container-title": ["Ex J"],
            "published": {"date-parts": [[2024, 3, 5]]},
            "volume": "14", "issue": "2", "page": "145-151"}}
        citation = format_vancouver_citation(record)
        self.assertEqual(citation, ("Smith0 AB, Smith1 AB, Smith2 AB, Smith3 AB, "
                                    "Smith4 AB, Smith5 AB, et al. Example paper. Ex J. "
                                    "2024;14(2):145-151. https://doi.org/10.1000/example"))

    def setUp(self):
        self.pages = {1: "Example paper\nAlice Smith; Bob Jones\nPublished online: March 2024"}
        self.metadata = {
            "title": "Example paper", "authors": ["Alice Smith", "Bob Jones"],
            "publication_date": {"value": "2024-03", "precision": "month", "type": "online"},
            "evidence": {
                "title": [{"page": 1, "quote": "Example paper"}],
                "authors": [{"page": 1, "quote": "Alice Smith; Bob Jones"}],
                "publication_date": [{"page": 1, "quote": "Published online: March 2024"}],
            },
            "conflicts": [],
        }

    def test_complete_structure_is_valid_without_claiming_semantic_approval(self):
        result = validate_metadata(self.metadata, self.pages)
        self.assertTrue(result.valid)
        self.assertEqual(result.missing_fields, ())
        draft = render_markdown(self.metadata, self.pages, "literature/paper.pdf")
        self.assertIn("Review status: Needs review", draft)
        self.assertIn("Jev judgment: Not evaluated", draft)
        self.assertIn("- Published: 2024-03", draft)

    def test_missing_date_is_a_valid_partial_draft(self):
        self.metadata["publication_date"] = None
        self.metadata["evidence"]["publication_date"] = []
        result = validate_metadata(self.metadata, self.pages)
        self.assertTrue(result.valid)
        self.assertEqual(result.missing_fields, ("publication_date",))
        self.assertIn("- Published: Unknown", render_markdown(self.metadata, self.pages, "paper.pdf"))

    def test_date_precision_and_calendar(self):
        for value, precision, expected in [
            ("2024", "year", True), ("2024-02", "month", True),
            ("2024-02-29", "day", True), ("2023-02-29", "day", False),
            ("2024-02-30", "day", False), ("0000", "year", False),
            ("2024-13", "month", False), ("2024-03", "day", False),
        ]:
            with self.subTest(value=value):
                self.metadata["publication_date"].update(value=value, precision=precision)
                self.assertEqual(validate_metadata(self.metadata, self.pages).valid, expected)

    def test_missing_and_invented_evidence(self):
        self.metadata["evidence"]["title"] = []
        self.assertFalse(validate_metadata(self.metadata, self.pages).valid)
        self.metadata["evidence"]["title"] = [{"page": 1, "quote": "Invented title"}]
        self.assertFalse(validate_metadata(self.metadata, self.pages).valid)
        with self.assertRaises(ValueError):
            render_markdown(self.metadata, self.pages, "paper.pdf")

    def test_quote_whitespace_and_page_references(self):
        self.metadata["evidence"]["title"][0]["quote"] = "Example\n  paper"
        self.assertTrue(validate_metadata(self.metadata, self.pages).valid)
        for page in [0, 2, True, "1"]:
            with self.subTest(page=page):
                self.metadata["evidence"]["title"][0]["page"] = page
                self.assertFalse(validate_metadata(self.metadata, self.pages).valid)

    def test_invalid_shapes_return_errors(self):
        cases = [None, [], {}, {**self.metadata, "complete": True}]
        for field, value in [("authors", "Alice"), ("title", " "), ("conflicts", "none"),
                             ("evidence", []), ("publication_date", {"value": "2024"})]:
            cases.append({**self.metadata, field: value})
        for candidate in cases:
            with self.subTest(candidate=candidate):
                self.assertFalse(validate_metadata(candidate, self.pages).valid)

    def test_acceptance_date_semantics_are_reserved_for_jev(self):
        self.pages[1] += "\nAccepted: March 2024"
        self.metadata["evidence"]["publication_date"][0]["quote"] = "Accepted: March 2024"
        # The quote exists, but only semantic review can reject the model's label.
        self.assertTrue(validate_metadata(self.metadata, self.pages).valid)

    def test_conflicts_remain_visible_and_input_is_not_mutated(self):
        self.metadata["conflicts"] = ["Two different publication dates found"]
        before = copy.deepcopy(self.metadata)
        draft = render_markdown(self.metadata, self.pages, "paper.pdf")
        self.assertIn("Conflict: Two different publication dates found", draft)
        self.assertEqual(self.metadata, before)

    def test_untrusted_text_cannot_create_markdown_structure(self):
        self.metadata["title"] = "<script>\n# Heading [click](https://example.com)"
        self.pages[1] += "\n" + self.metadata["title"]
        self.metadata["evidence"]["title"][0]["quote"] = self.metadata["title"]
        draft = render_markdown(self.metadata, self.pages, "paper.pdf")
        self.assertNotIn("<script>", draft)
        self.assertNotIn("\n# Heading", draft)
        self.assertNotIn("[click](", draft)

    def test_doi_candidates_preserve_page_and_context(self):
        text = ("Paper DOI: https://doi.org/10.1186/s13059-019-1874-1.\n"
                "References: 10.1038/s42003-020-01247-y; "
                "10.1038/s42003-020-01247-y")
        found = find_doi_candidates(1, text)
        self.assertEqual([item["doi"] for item in found],
                         ["10.1186/s13059-019-1874-1", "10.1038/s42003-020-01247-y"])
        self.assertEqual(found[0]["url"], "https://doi.org/10.1186/s13059-019-1874-1")
        self.assertEqual(found[0]["page"], 1)
        self.assertIn("Paper DOI:", found[0]["quote"])
        self.assertIn(found[0]["doi"], found[0]["quote"])

    def test_doi_punctuation_and_invalid_input(self):
        found = find_doi_candidates(2, "(10.1000/example(1)). More at 10.1000/other).")
        self.assertEqual([item["doi"] for item in found], ["10.1000/example(1)", "10.1000/other"])
        self.assertEqual(find_doi_candidates(1, "No DOI here"), [])
        for page, text in [(0, "10.1000/abc"), (True, "10.1000/abc"), (1, None)]:
            with self.subTest(page=page, text=text), self.assertRaises(ValueError):
                find_doi_candidates(page, text)

    def test_crossref_fields_match_page_but_apa_can_omit_article_number(self):
        record = {
            "doi": "10.1186/s13059-019-1874-1",
            "apa_citation": "Hafemeister, C., & Satija, R. (2019). Example. Genome Biology, 20(1).",
            "metadata": {
                "DOI": "10.1186/s13059-019-1874-1",
                "title": ["Normalization and variance stabilization"],
                "author": [{"given": "Christoph", "family": "Hafemeister"},
                           {"given": "Rahul", "family": "Satija"}],
                "container-title": ["Genome Biology"], "volume": "20", "issue": "1",
                "article-number": "296",
            },
        }
        pages = {1: "Genome Biology (2019) 20:296\n"
                    "https://doi.org/10.1186/s13059-019-1874-1\n"
                    "Normalization and variance stabilization\n"
                    "Christoph Hafemeister and Rahul Satija"}
        result = compare_crossref_to_pdf(record, pages)
        self.assertEqual(result["status"], "candidate_match")
        self.assertEqual(result["checks"]["article_number"], "found")
        self.assertEqual(result["checks"]["issue"], "not_found")
        self.assertEqual(result["checks"]["article_number_in_apa"], "not_found")
        self.assertIn("omits its article number", " ".join(result["notes"]))

    def test_reference_doi_does_not_pass_title_and_author_checks(self):
        record = {"doi": "10.1000/cited", "apa_citation": "Cited paper (2020).",
                  "metadata": {"DOI": "10.1000/cited", "title": ["Cited paper"],
                               "author": [{"given": "Other", "family": "Author"}]}}
        pages = {1: "Actual paper by Alice Smith. Reference: 10.1000/cited"}
        result = compare_crossref_to_pdf(record, pages)
        self.assertEqual(result["checks"]["doi"], "found")
        self.assertEqual(result["checks"]["title"], "not_found")
        self.assertEqual(result["status"], "needs_review")

    def test_crossref_comparison_requires_valid_inputs(self):
        record = {"doi": "10.1000/test", "apa_citation": "Example.",
                  "metadata": {"DOI": "10.1000/other"}}
        with self.assertRaises(ValueError):
            compare_crossref_to_pdf(record, {1: "Example 10.1000/test"})
        with self.assertRaises(ValueError):
            compare_crossref_to_pdf({}, {1: "Example"})
        with self.assertRaises(ValueError):
            compare_crossref_to_pdf({"doi": "10.1000/test", "apa_citation": "Example.", "metadata": {}}, {})

    def test_apa_sections_are_identifiable_inside_shared_markdown(self):
        citation = "Smith, A., & Jones, B. (2024). Example. Journal, 4, 10–12. https://doi.org/10.1000/test"
        section = render_apa_section(citation, "Papers/example.pdf", 120, 456)
        shared = "# Literature\n\nResearcher notes remain here.\n\n" + section
        parsed = parse_apa_sections(shared)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(next(iter(parsed.values())), {
            "source_pdf": "Papers/example.pdf", "size_bytes": 120,
            "modified_ns": 456, "citation": citation,
        })
        self.assertIn("&amp;", section)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            parse_apa_sections(shared + section)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            parse_apa_sections(section.splitlines()[0])

    def test_apa_section_rejects_unsafe_source_paths(self):
        for path in ("../paper.pdf", "C:/paper.pdf", "paper.txt", "paper.pdf\nextra"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                render_apa_section("Example citation", path, 1, 2)


if __name__ == "__main__":
    unittest.main()
