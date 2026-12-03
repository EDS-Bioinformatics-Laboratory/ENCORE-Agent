"""Fetch one Crossref work and its APA citation using a DOI.

This tool retrieves publisher-deposited metadata. It does not decide whether
the DOI belongs to the PDF or whether the citation is scientifically correct.
"""

import json
from typing import Callable, TypedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from encore_agent.harness.logging import EventLog
from encore_agent.tools.paper_metadata import DOI_PATTERN


class CrossrefError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class CrossrefResult(TypedDict):
    doi: str
    apa_citation: str
    metadata: dict


METADATA_FIELDS = (
    "DOI", "title", "author", "container-title", "short-container-title", "published", "published-online",
    "published-print", "issued", "volume", "issue", "page", "article-number",
    "type", "license",
)


class CrossrefTool:
    def __init__(self, log: EventLog | None = None, *, timeout: float = 10,
                 opener: Callable = urlopen):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds")
        self.log = log
        self.timeout = timeout
        self.opener = opener

    def _get(self, url: str, accept: str, max_bytes: int) -> bytes:
        request = Request(url, headers={
            "Accept": accept,
            "User-Agent": "ENCORE-Agent/0.1 (research citation lookup)",
        })
        try:
            with self.opener(request, timeout=self.timeout) as response:
                data = response.read(max_bytes + 1)
        except HTTPError as exc:
            codes = {403: "forbidden", 404: "not_found", 429: "rate_limited"}
            code = exc.code
            exc.close()
            raise CrossrefError(codes.get(code, "http_error"),
                                f"Crossref returned HTTP {code}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise CrossrefError("network_error", "Could not reach Crossref") from exc
        if len(data) > max_bytes:
            raise CrossrefError("response_too_large", "Crossref response exceeds the size limit")
        return data

    def lookup(self, doi: str) -> CrossrefResult:
        """Return Crossref fields and its APA citation for one bare DOI."""
        if not isinstance(doi, str) or len(doi) > 255 or not DOI_PATTERN.fullmatch(doi):
            raise CrossrefError("invalid_doi", "Expected a bare DOI such as 10.1038/example")
        encoded = quote(doi, safe="/")
        base = f"https://api.crossref.org/v1/works/{encoded}"
        try:
            raw = self._get(base, "application/json", 2_000_000)
            try:
                message = json.loads(raw)["message"]
                if not isinstance(message, dict) or not isinstance(message.get("DOI"), str):
                    raise ValueError("Missing DOI in Crossref record")
            except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise CrossrefError("invalid_response", "Crossref returned invalid metadata") from exc
            if message["DOI"].casefold() != doi.casefold():
                raise CrossrefError("doi_mismatch", "Crossref returned a different DOI")
            raw_citation = self._get(
                base + "/transform", "text/x-bibliography; style=apa; locale=en-US", 100_000
            )
            try:
                citation = raw_citation.decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise CrossrefError("invalid_response", "Crossref returned non-UTF-8 citation text") from exc
            if not citation:
                raise CrossrefError("invalid_response", "Crossref returned an empty APA citation")
            result: CrossrefResult = {
                "doi": message["DOI"],
                "apa_citation": citation,
                "metadata": {key: message[key] for key in METADATA_FIELDS if key in message},
            }
            if self.log:
                self.log.record("crossref_lookup", doi=doi, status="ok")
            return result
        except CrossrefError as exc:
            if self.log:
                self.log.record("crossref_lookup", doi=doi, status="error", code=exc.code)
            raise

    def search_by_title(self, title: str, *, limit: int = 5) -> dict:
        """Retrieve up to five possible works; search hits do not verify identity."""
        if not isinstance(title, str) or not title.strip() or len(title) > 300:
            raise CrossrefError("invalid_title", "Expected a title of at most 300 characters")
        if type(limit) is not int or not 1 <= limit <= 5:
            raise CrossrefError("invalid_limit", "Expected a limit between 1 and 5")
        url = "https://api.crossref.org/v1/works?" + urlencode({
            "query.bibliographic": title.strip(), "rows": limit, "select": "DOI,title"})
        raw = self._get(url, "application/json", 100_000)
        try:
            items = json.loads(raw)["message"]["items"]
            if not isinstance(items, list):
                raise ValueError("Expected Crossref items")
            hits = []
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("DOI"), str):
                    continue
                titles = item.get("title")
                if isinstance(titles, list) and titles and isinstance(titles[0], str):
                    hits.append({"doi": item["DOI"], "title": titles[0]})
            return {"query": title.strip(), "hits": hits[:limit]}
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise CrossrefError("invalid_response", "Crossref returned invalid title-search results") from exc
