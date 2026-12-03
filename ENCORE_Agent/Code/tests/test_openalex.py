import io
import json
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

from encore_agent.tools.openalex import OpenAlexTool


DOI = "10.1000/main"


class OpenAlexTests(unittest.TestCase):
    def setUp(self):
        self.log = Mock()
        self.requests = []

    def tool_for(self, work):
        def opener(request, timeout):
            self.requests.append((request, timeout))
            return io.BytesIO(json.dumps(work).encode())
        return OpenAlexTool(self.log, opener=opener)

    def test_open_access_prefers_pdf_url_and_uses_provider_type(self):
        tool = self.tool_for({"doi": "https://doi.org/10.1000/main",
                              "open_access": {"is_oa": True, "oa_status": "gold",
                                              "oa_url": "https://example.org/other"},
                              "best_oa_location": {"pdf_url": "https://example.org/paper.pdf",
                                                   "landing_page_url": "https://example.org/paper"}})
        self.assertEqual(tool.lookup(DOI), {"status": "open_access", "oa_type": "gold",
                                            "oa_url": "https://example.org/paper.pdf",
                                            "source": "OpenAlex"})
        self.assertEqual(self.requests[0][0].full_url,
                         "https://api.openalex.org/works/doi:10.1000/main")
        self.assertEqual(self.requests[0][1], 10)

    def test_closed_is_explicitly_from_is_oa_false(self):
        result = self.tool_for({"doi": "https://doi.org/10.1000/main",
                                "open_access": {"is_oa": False, "oa_status": "closed"}}).lookup(DOI)
        self.assertEqual(result["status"], "closed_access")
        self.assertEqual(result["oa_type"], "closed")
        self.assertIsNone(result["oa_url"])

    def test_missing_or_invalid_oa_does_not_mean_closed(self):
        for work in ({"doi": "https://doi.org/10.1000/main", "open_access": {}},
                     {"doi": "https://doi.org/10.1000/other", "open_access": {"is_oa": False}},
                     {"doi": "https://doi.org/10.1000/main", "open_access": {"is_oa": "false"}}):
            with self.subTest(work=work):
                self.assertEqual(self.tool_for(work).lookup(DOI)["status"], "unknown")

    def test_missing_doi_and_failures_return_unknown(self):
        tool = self.tool_for({})
        self.assertEqual(tool.lookup(None)["status"], "unknown")
        self.assertEqual(self.requests, [])
        def missing(request, timeout):
            raise HTTPError(request.full_url, 404, "missing", None, None)
        def offline(request, timeout):
            raise URLError("offline")
        for opener in (missing, offline, lambda request, timeout: io.BytesIO(b"bad json")):
            with self.subTest(opener=opener):
                self.assertEqual(OpenAlexTool(self.log, opener=opener).lookup(DOI)["status"], "unknown")

    def test_url_fallback_and_response_limit(self):
        result = self.tool_for({"doi": "https://doi.org/10.1000/main",
                                "open_access": {"is_oa": True, "oa_status": "green"},
                                "best_oa_location": {"landing_page_url": "https://example.org/paper"}}).lookup(DOI)
        self.assertEqual(result["oa_url"], "https://example.org/paper")
        huge = lambda request, timeout: io.BytesIO(b"x" * 2_000_001)
        self.assertEqual(OpenAlexTool(opener=huge).lookup(DOI)["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
