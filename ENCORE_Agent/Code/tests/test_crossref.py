import io
import json
import unittest
from urllib.error import HTTPError, URLError
from unittest.mock import Mock

from encore_agent.tools.crossref import CrossrefError, CrossrefTool


DOI = "10.1186/s13059-019-1874-1"
MESSAGE = {
    "DOI": DOI, "title": ["Normalization and variance stabilization"],
    "author": [{"given": "Christoph", "family": "Hafemeister"}],
    "container-title": ["Genome Biology"], "volume": "20", "article-number": "296",
    "published-online": {"date-parts": [[2019, 12, 23]]},
}


class CrossrefTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.log = Mock()

    def opener(self, request, timeout):
        self.requests.append((request, timeout))
        if request.full_url.endswith("/transform"):
            return io.BytesIO(b"Hafemeister, C., & Satija, R. (2019). Example. Genome Biology.")
        return io.BytesIO(json.dumps({"message": MESSAGE}).encode())

    def test_fetches_metadata_and_apa_citation(self):
        result = CrossrefTool(self.log, opener=self.opener).lookup(DOI)
        self.assertEqual(result["doi"], DOI)
        self.assertIn("Hafemeister", result["apa_citation"])
        self.assertEqual(result["metadata"]["volume"], "20")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0][0].full_url,
                         "https://api.crossref.org/v1/works/" + DOI)
        self.assertIn("style=apa", self.requests[1][0].get_header("Accept"))
        self.assertEqual(self.requests[0][1], 10)
        self.assertNotIn("abstract", result["metadata"])
        self.log.record.assert_called_once_with("crossref_lookup", doi=DOI, status="ok")

    def test_invalid_doi_never_reaches_network(self):
        tool = CrossrefTool(opener=self.opener)
        for value in [None, "", "https://doi.org/10.1000/abc", "10.1000/", "abc"]:
            with self.subTest(value=value), self.assertRaises(CrossrefError) as caught:
                tool.lookup(value)
            self.assertEqual(caught.exception.code, "invalid_doi")
        self.assertEqual(self.requests, [])

    def test_http_errors_have_actionable_codes(self):
        for status, code in [(404, "not_found"), (429, "rate_limited"), (403, "forbidden")]:
            def fail(request, timeout):
                raise HTTPError(request.full_url, status, "failed", None, None)
            with self.subTest(status=status), self.assertRaises(CrossrefError) as caught:
                CrossrefTool(opener=fail).lookup(DOI)
            self.assertEqual(caught.exception.code, code)

    def test_network_and_invalid_responses(self):
        def offline(request, timeout):
            raise URLError("offline")
        with self.assertRaises(CrossrefError) as caught:
            CrossrefTool(opener=offline).lookup(DOI)
        self.assertEqual(caught.exception.code, "network_error")
        def bad_json(request, timeout):
            return io.BytesIO(b"not json")
        with self.assertRaises(CrossrefError) as caught:
            CrossrefTool(opener=bad_json).lookup(DOI)
        self.assertEqual(caught.exception.code, "invalid_response")

    def test_doi_mismatch_and_empty_citation(self):
        def wrong(request, timeout):
            return io.BytesIO(json.dumps({"message": {"DOI": "10.1000/other"}}).encode())
        with self.assertRaises(CrossrefError) as caught:
            CrossrefTool(opener=wrong).lookup(DOI)
        self.assertEqual(caught.exception.code, "doi_mismatch")
        def empty(request, timeout):
            if request.full_url.endswith("/transform"):
                return io.BytesIO(b"  ")
            return io.BytesIO(json.dumps({"message": MESSAGE}).encode())
        with self.assertRaises(CrossrefError) as caught:
            CrossrefTool(opener=empty).lookup(DOI)
        self.assertEqual(caught.exception.code, "invalid_response")

    def test_response_limit_and_doi_escaping(self):
        def huge(request, timeout):
            return io.BytesIO(b"x" * 2_000_002)
        with self.assertRaises(CrossrefError) as caught:
            CrossrefTool(opener=huge).lookup(DOI)
        self.assertEqual(caught.exception.code, "response_too_large")
        escaped = "10.1000/a?b"
        def missing(request, timeout):
            self.assertIn("a%3Fb", request.full_url)
            raise HTTPError(request.full_url, 404, "missing", None, None)
        with self.assertRaises(CrossrefError):
            CrossrefTool(opener=missing).lookup(escaped)


if __name__ == "__main__":
    unittest.main()
