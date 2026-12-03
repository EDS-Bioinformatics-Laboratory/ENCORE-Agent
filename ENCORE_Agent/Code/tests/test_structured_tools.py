"""Step 5 tool execution boundary; network calls are mocked."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from unittest.mock import patch

from encore_agent.harness.permissions import ProjectAccessError
from encore_agent.harness.runtime import execute_literature_tool, get_allowed_tool_actions
from encore_agent.harness.runtime import _structured_decision_context
from encore_agent.tools.crossref import CrossrefTool
from encore_agent.tools.library_mcp import call_tool as call_library_tool, discover_tools
from encore_agent.tools.pdf_reader import PdfReaderTool
from tests.test_pdf_reader import pdf_bytes


class StructuredToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "paper.pdf").write_bytes(pdf_bytes(["DOI: 10.1000/main", "Second page"]))

    def execute(self, state, action, arguments, **kwargs):
        return execute_literature_tool(str(self.root), "paper.pdf", state,
                                       {"action": action, "arguments": arguments}, **kwargs)

    def test_analysis_inspection_and_state_policy(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        self.assertEqual(state["ranked_dois"][0]["doi"], "10.1000/main")
        self.assertIn("inspect_pdf_evidence", get_allowed_tool_actions(state))
        inspected = self.execute(state, "inspect_pdf_evidence", {"page_number": 1})
        self.assertEqual(inspected["observation"]["doi_occurrences"][0]["doi"], "10.1000/main")
        extended = self.execute(state, "analyze_pdf", {"page_numbers": [2]})["state"]
        self.assertEqual([page["page_number"] for page in extended["pdf_evidence"]["pages"]], [1, 2])

    def test_full_pdf_inventory_preserves_budget_and_does_not_verify(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes([
            "A Study Alice Smith", "References\n1. Smith A. doi:10.1000/reference",
            "No DOI here", "DOI: 10.1000/final DOI: 10.1000/final"]))
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        self.assertEqual([page["page_number"] for page in state["pdf_evidence"]["pages"]], [1])
        final = [item for item in state["doi_inventory"] if item["doi"] == "10.1000/final"]
        self.assertEqual(len(final), 2)
        self.assertTrue(all(item["page_number"] == 4 and item["block_id"] for item in final))
        reference = next(item for item in state["doi_inventory"] if item["doi"] == "10.1000/reference")
        self.assertTrue(reference["context_indicators"]["reference_heading_before"])
        context = _structured_decision_context(state)
        self.assertEqual(context["remaining_pdf_pages"], 2)
        self.assertEqual(len([item for item in context["doi_inventory"] if item["doi"] == "10.1000/final"]), 1)
        self.assertIn({"doi": "10.1000/final", "page_number": 4},
                      context["allowed_actions"]["crossref_lookup"])
        self.assertFalse(state.get("verifications"))
        self.assertEqual(state["ranked_dois"], [])
        crossref = Mock()
        crossref.lookup.return_value = {"doi": "10.1000/final", "apa_citation": "Example.",
                                        "metadata": {"DOI": "10.1000/final"}}
        looked_up = self.execute(state, "crossref_lookup", {"doi": "10.1000/final", "page_number": 4},
                                 crossref_tool=crossref)
        self.assertEqual(looked_up["observation"]["candidate_sources"][0]["page_number"], 4)
        self.assertFalse(looked_up["state"].get("verifications"))
        with patch.object(PdfReaderTool, "read_pdf_evidence") as reader:
            self.execute(state, "extract_explicit_doi", {})
            reader.assert_not_called()

    def test_additional_analysis_extracts_only_new_pages(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        original = PdfReaderTool.read_pdf_evidence
        with patch.object(PdfReaderTool, "read_pdf_evidence", autospec=True, side_effect=original) as reader:
            result = self.execute(state, "analyze_pdf", {"page_numbers": [2]})
        self.assertEqual(reader.call_args.args[2], (2,))
        self.assertFalse(reader.call_args.kwargs["require_first_page"])
        self.assertEqual([page["page_number"] for page in result["state"]["pdf_evidence"]["pages"]], [1, 2])

    def test_rejects_invalid_actions_pages_regions_and_paths(self):
        for proposal in ({"action": "delete_file", "arguments": {}},
                         {"action": "analyze_pdf", "arguments": {"page_numbers": [0]}},
                         {"action": "analyze_pdf", "arguments": {"path": "../other.pdf"}},
                         {"action": "inspect_pdf_evidence", "arguments": {"page_number": 1}}):
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                execute_literature_tool(str(self.root), "paper.pdf", {}, proposal)
        with self.assertRaises(ProjectAccessError):
            execute_literature_tool(str(self.root), "../outside.pdf", {},
                                    {"action": "analyze_pdf", "arguments": {"page_numbers": [1]}})
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        for arguments in ({"page_number": 3}, {"page_number": 1, "region": [0, 0, 900, 900]},
                          {"page_number": 1, "block_id": "p2-b0001"}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.execute(state, "inspect_pdf_evidence", arguments)

    def test_crossref_requires_pdf_evidence_and_valid_output(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        crossref = Mock()
        with self.assertRaisesRegex(ValueError, "not supported"):
            self.execute(state, "crossref_lookup", {"doi": "10.1000/other", "page_number": 1},
                         crossref_tool=crossref)
        crossref.lookup.assert_not_called()
        crossref.lookup.return_value = {"doi": "10.1000/main", "apa_citation": "A. Author.",
                                        "metadata": {"DOI": "10.1000/main"}}
        result = self.execute(state, "crossref_lookup",
                              {"doi": "10.1000/main", "page_number": 1},
                              crossref_tool=crossref)
        self.assertEqual(result["observation"]["record"]["doi"], "10.1000/main")
        self.assertNotIn("crossref_lookup", get_allowed_tool_actions(result["state"]))
        crossref.lookup.return_value = {"doi": "bad", "apa_citation": "A. Author.", "metadata": {}}
        with self.assertRaises(ValueError):
            self.execute(state, "crossref_lookup", {"doi": "10.1000/main", "page_number": 1},
                         crossref_tool=crossref)

    def test_cached_ranking_cannot_authorize_unsupported_doi(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        forged = {**state["ranked_dois"][0], "doi": "10.1000/forged"}
        state["ranked_dois"] = [forged]
        crossref = Mock()
        with self.assertRaises(ValueError):
            self.execute(state, "crossref_lookup", {"doi": "10.1000/forged", "page_number": 1},
                         crossref_tool=crossref)
        crossref.lookup.assert_not_called()

    def test_retry_limits_and_malformed_pdf_output(self):
        with patch("encore_agent.harness.runtime.PdfReaderTool.read_pdf_evidence",
                   return_value={"pages": "malformed"}):
            with self.assertRaises(ValueError):
                self.execute({}, "analyze_pdf", {"page_numbers": [1]})
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        state["history"] += [{"action": "inspect_pdf_evidence", "arguments": {"page_number": 1}}
                             for _ in range(4)]
        with self.assertRaisesRegex(ValueError, "not allowed"):
            self.execute(state, "inspect_pdf_evidence", {"page_number": 1})
        state["history"] += [{"action": "search_doi_by_metadata", "arguments": {"title": "x"}}
                             for _ in range(4)]
        self.assertEqual(list(get_allowed_tool_actions(state)), ["finish"])
        stopped = self.execute(state, "finish", {})
        self.assertEqual(stopped["status"], "incomplete")
        self.assertIsNone(stopped["observation"]["verified_doi"])

    def test_title_search_is_candidate_only_and_bounded(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        state["paper_identity"] = {"title": "A test paper", "authors": None}
        crossref = Mock()
        with self.assertRaises(ValueError):
            self.execute(state, "search_doi_by_metadata", {"title": "Different title"},
                         crossref_tool=crossref)
        crossref.search_by_title.assert_not_called()
        crossref.search_by_title.return_value = {"query": "A test paper", "hits": [
            {"doi": "10.1000/possible", "title": "A test paper"}]}
        result = self.execute(state, "search_doi_by_metadata", {"title": "A test paper"},
                              crossref_tool=crossref)
        self.assertEqual(result["observation"]["hits"][0]["doi"], "10.1000/possible")
        self.assertNotIn("search_doi_by_metadata", get_allowed_tool_actions(result["state"]))
        crossref.search_by_title.return_value = {"query": "A test paper", "hits": [
            {"doi": "invalid", "title": "A test paper"}]}
        with self.assertRaises(ValueError):
            self.execute(state, "search_doi_by_metadata", {"title": "A test paper"},
                         crossref_tool=crossref)

    def test_explicit_doi_uses_cached_evidence_and_keeps_all_occurrences(self):
        (self.root / "paper.pdf").write_bytes(pdf_bytes(["DOI: 10.1000/main and 10.1000/main."]))
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        with patch("encore_agent.harness.runtime.PdfReaderTool.read_pdf_evidence") as reader:
            result = self.execute(state, "extract_explicit_doi", {})
        reader.assert_not_called()
        candidates = result["observation"]["candidates"]
        self.assertEqual([item["doi"] for item in candidates], ["10.1000/main"])
        self.assertEqual(len(candidates[0]["occurrences"]), 2)
        self.assertTrue(all(item["page_number"] == 1 for item in candidates[0]["occurrences"]))
        self.assertNotIn("extract_explicit_doi", get_allowed_tool_actions(result["state"]))

    def test_metadata_search_respects_limit_and_never_verifies_candidates(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        state["paper_identity"] = {"title": "A test paper", "authors": None}
        crossref = Mock()
        crossref.search_by_title.return_value = {"query": "A test paper", "hits": [
            {"doi": "10.1000/possible", "title": "A test paper"}]}
        result = self.execute(state, "search_doi_by_metadata", {"title": "A test paper", "limit": 2},
                              crossref_tool=crossref)
        crossref.search_by_title.assert_called_once_with("A test paper", limit=2)
        self.assertEqual(result["observation"]["hits"][0]["doi"], "10.1000/possible")
        self.assertNotIn("verifications", result["state"])
        with self.assertRaises(ValueError):
            self.execute(state, "search_doi_by_metadata", {"title": "A test paper", "limit": 6},
                         crossref_tool=crossref)

    def test_split_doi_keeps_original_text_and_reference_context(self):
        state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
        evidence = state["pdf_evidence"]
        evidence["blocks"][0]["text"] = "1. Smith A. doi: 10.1000/\n  split."
        evidence["doi_occurrences"] = []
        result = self.execute(state, "extract_explicit_doi", {})
        occurrence = result["observation"]["candidates"][0]["occurrences"][0]
        self.assertEqual(occurrence["doi"], "10.1000/split")
        self.assertEqual(occurrence["original_text"], "10.1000/\n  split.")
        self.assertEqual(occurrence["block_id"], evidence["blocks"][0]["id"])
        self.assertTrue(occurrence["context_indicators"]["citation_like_block"])
        self.assertIn({"doi": "10.1000/split", "page_number": 1},
                      get_allowed_tool_actions(result["state"])["crossref_lookup"])

    def test_crossref_search_request_is_small_and_encoded(self):
        requests = []
        def opener(request, timeout):
            requests.append(request.full_url)
            response = Mock()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.read.return_value = json.dumps({"message": {"items": [
                {"DOI": "10.1000/possible", "title": ["A & B"]}]}}).encode()
            return response
        result = CrossrefTool(opener=opener).search_by_title("A & B")
        self.assertEqual(result["hits"][0]["doi"], "10.1000/possible")
        self.assertIn("rows=5", requests[0])
        self.assertIn("query.bibliographic=A+%26+B", requests[0])

    def test_zotero_mcp_read_only_discovery_and_dispatch(self):
        try:
            from mcp.server import MCPServer
        except ImportError:
            self.skipTest("optional MCP SDK is not installed")
        server = MCPServer("test-zotero")
        calls = []

        @server.tool(name="zotero_search_items")
        def search(query: str) -> str:
            calls.append(query)
            return "Found " + query

        @server.tool(name="zotero_delete_item")
        def delete(item_key: str) -> str:
            raise AssertionError("A write tool must never run")

        @server.tool(name="zotero_get_annotations")
        def annotations(title: str) -> str:
            return "annotation " + title

        with patch.dict(os.environ, {"ENCORE_ZOTERO_MCP_COMMAND": "configured"}), \
             patch("encore_agent.tools.library_mcp._server_parameters", return_value=server):
            available = discover_tools()
            self.assertEqual({item["name"] for item in available["zotero"]},
                             {"zotero_search_items", "zotero_get_annotations"})
            state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
            state["mcp_tools"] = available
            result = self.execute(state, "library_mcp", {"server": "zotero", "tool": "zotero_search_items",
                                                        "arguments": {"query": "paper"}})
            self.assertTrue(result["observation"]["ok"])
            self.assertIn("paper", result["observation"]["text"])
            self.assertEqual(calls, ["paper"])
            annotation = call_library_tool(available, "zotero", "zotero_get_annotations", {"title": "A"})
            self.assertIn("annotation A", annotation["text"])
            with self.assertRaisesRegex(ValueError, "not permitted"):
                call_library_tool(available, "zotero", "zotero_delete_item", {"item_key": "x"})
            with self.assertRaisesRegex(ValueError, "schema"):
                call_library_tool(available, "zotero", "zotero_search_items", {"query": 2})

    def test_mendeley_mcp_is_independent_and_rejects_writes(self):
        try:
            from mcp.server import MCPServer
        except ImportError:
            self.skipTest("optional MCP SDK is not installed")
        server = MCPServer("test-mendeley")

        @server.tool(name="mendeley_get_by_doi")
        def by_doi(doi: str) -> str:
            return "Found " + doi

        @server.tool(name="mendeley_delete_document")
        def delete(document_id: str) -> str:
            raise AssertionError("A write tool must never run")

        @server.tool(name="mendeley_get_document_text")
        def document_text(document_id: str) -> str:
            return "text " + document_id + "x" * 5000

        @server.tool(name="mendeley_get_annotations")
        def annotations(document_id: str) -> str:
            return "annotation " + document_id

        with patch.dict(os.environ, {"ENCORE_MENDELEY_MCP_COMMAND": "configured"}, clear=True), \
             patch("encore_agent.tools.library_mcp._server_parameters", return_value=server):
            available = discover_tools()
            self.assertEqual(set(available), {"mendeley"})
            state = self.execute({}, "analyze_pdf", {"page_numbers": [1]})["state"]
            state["mcp_tools"] = available
            result = self.execute(state, "library_mcp", {"server": "mendeley", "tool": "mendeley_get_by_doi",
                                                        "arguments": {"doi": "10.1000/example"}})
            self.assertTrue(result["observation"]["ok"])
            self.assertIn("10.1000/example", result["observation"]["text"])
            text_result = call_library_tool(available, "mendeley", "mendeley_get_document_text",
                                            {"document_id": "A"})
            self.assertTrue(text_result["truncated"])
            self.assertEqual(len(text_result["text"]), 4000)
            notes = call_library_tool(available, "mendeley", "mendeley_get_annotations", {"document_id": "A"})
            self.assertIn("annotation A", notes["text"])
            with self.assertRaisesRegex(ValueError, "not permitted"):
                call_library_tool(available, "mendeley", "mendeley_delete_document", {"document_id": "x"})

    def test_configured_stdio_server_and_unavailable_server(self):
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest("optional MCP SDK is not installed")
        script = self.root / "server.py"
        script.write_text('from mcp.server import MCPServer\n'
                          'server = MCPServer("test")\n'
                          '@server.tool(name="zotero_get_item_metadata")\n'
                          'def metadata(item_key: str) -> str:\n'
                          '    return "metadata " + item_key\n'
                          'if __name__ == "__main__":\n'
                          '    server.run()\n', encoding="utf-8")
        with patch.dict(os.environ, {"ENCORE_ZOTERO_MCP_COMMAND": sys.executable,
                                    "ENCORE_ZOTERO_MCP_ARGS": json.dumps([str(script)]),
                                    "ENCORE_MENDELEY_MCP_COMMAND": "missing-encore-test-server"}):
            available = discover_tools()
            self.assertEqual(set(available), {"zotero"})
            result = call_library_tool(available, "zotero", "zotero_get_item_metadata", {"item_key": "X"})
            self.assertTrue(result["ok"])
            self.assertIn("metadata X", result["text"])


if __name__ == "__main__":
    unittest.main()
