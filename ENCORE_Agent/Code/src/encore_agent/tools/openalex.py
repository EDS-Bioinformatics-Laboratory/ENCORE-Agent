"""Look up OpenAlex's open-access classification for a verified paper DOI."""

import json
from typing import Callable, Literal, TypedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from encore_agent.harness.logging import EventLog
from encore_agent.tools.paper_metadata import DOI_PATTERN


class OpenAccessResult(TypedDict):
    status: Literal["open_access", "closed_access", "unknown"]
    oa_type: Literal["gold", "green", "hybrid", "bronze", "diamond", "closed", "unknown"]
    oa_url: str | None
    source: Literal["OpenAlex"]


def unknown_access() -> OpenAccessResult:
    return {"status": "unknown", "oa_type": "unknown", "oa_url": None, "source": "OpenAlex"}


class OpenAlexTool:
    def __init__(self, log: EventLog | None = None, *, timeout: float = 10,
                 opener: Callable = urlopen):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds")
        self.log = log
        self.timeout = timeout
        self.opener = opener

    def lookup(self, doi: str | None) -> OpenAccessResult:
        """Return OpenAlex's classification, or unknown if it cannot be established."""
        result = unknown_access()
        code = "missing_doi"
        if isinstance(doi, str) and 0 < len(doi) <= 255 and DOI_PATTERN.fullmatch(doi):
            request = Request(
                f"https://api.openalex.org/works/doi:{quote(doi, safe='/')}",
                headers={"Accept": "application/json", "User-Agent": "ENCORE-Agent/0.1 (OA lookup)"},
            )
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    code = "response_too_large"
                else:
                    work = json.loads(raw)
                    provider_doi = work.get("doi") if isinstance(work, dict) else None
                    if not isinstance(provider_doi, str) or provider_doi.removeprefix("https://doi.org/").casefold() != doi.casefold():
                        code = "doi_mismatch"
                    else:
                        access = work.get("open_access")
                        if not isinstance(access, dict) or type(access.get("is_oa")) is not bool:
                            code = "missing_oa_data"
                        else:
                            is_oa = access["is_oa"]
                            oa_type = access.get("oa_status")
                            allowed = {"gold", "green", "hybrid", "bronze", "diamond"} if is_oa else {"closed"}
                            if oa_type not in allowed:
                                oa_type = "unknown"
                            oa_url = None
                            if is_oa:
                                location = work.get("best_oa_location")
                                candidates = []
                                if isinstance(location, dict):
                                    candidates.extend((location.get("pdf_url"), location.get("landing_page_url")))
                                candidates.append(access.get("oa_url"))
                                oa_url = next((url for url in candidates if isinstance(url, str)
                                               and urlparse(url).scheme in ("http", "https")
                                               and urlparse(url).netloc), None)
                            result = {"status": "open_access" if is_oa else "closed_access",
                                      "oa_type": oa_type, "oa_url": oa_url, "source": "OpenAlex"}
                            code = "ok"
            except HTTPError as exc:
                code = "not_found" if exc.code == 404 else "http_error"
                exc.close()
            except (URLError, TimeoutError, OSError):
                code = "network_error"
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
                code = "invalid_response"
        if self.log:
            self.log.record("openalex_lookup", doi=doi, status=result["status"], code=code)
        return result
