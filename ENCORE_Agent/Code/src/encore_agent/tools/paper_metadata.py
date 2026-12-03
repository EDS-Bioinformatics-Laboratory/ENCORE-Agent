"""Paper metadata contract and mechanical checks; no model calls or file writes.

Unknown title/date use None; unknown authors use an empty list. Evidence quotes
are checked against 1-based page text. Passing validation does not establish
semantic correctness, author completeness, or researcher approval.
"""

import html
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import PurePosixPath
from typing import Literal, TypedDict


class Evidence(TypedDict):
    page: int
    quote: str


class PublicationDate(TypedDict):
    value: str
    precision: Literal["year", "month", "day"]
    type: Literal["online", "issue", "unspecified"]


class PaperMetadata(TypedDict):
    title: str | None
    authors: list[str]
    publication_date: PublicationDate | None
    evidence: dict[str, list[Evidence]]
    conflicts: list[str]


@dataclass(frozen=True)
class ValidationResult:
    errors: tuple[str, ...]
    missing_fields: tuple[str, ...]

    @property
    def valid(self) -> bool:
        """Structurally valid, possibly incomplete; this is NOT a Jev judgment."""
        return not self.errors


FIELDS = ("title", "authors", "publication_date")


class DoiCandidate(TypedDict):
    doi: str
    url: str
    page: int
    quote: str


# Find candidates, not the paper's identity: reference lists can contain DOIs too.
DOI_PATTERN = re.compile(r"(?<![\w.])10\.[0-9]{4,9}/[^\s<>\"'{}]+", re.IGNORECASE)


def find_doi_candidates(page_number: int, text: str) -> list[DoiCandidate]:
    """Find DOI-like strings in one extracted PDF page, with local evidence.

    A trailing unmatched parenthesis is treated as punctuation; balanced
    parentheses inside a DOI are preserved. A later Crossref lookup and PDF
    comparison must decide whether any candidate belongs to this paper.
    """
    if type(page_number) is not int or page_number < 1 or not isinstance(text, str):
        raise ValueError("Expected a positive page number and extracted page text")
    found: list[DoiCandidate] = []
    seen: set[str] = set()
    for match in DOI_PATTERN.finditer(text):
        doi = match.group().rstrip(".,;:")
        while doi.endswith(")") and doi.count(")") > doi.count("("):
            doi = doi[:-1]
        while doi.endswith("]") and doi.count("]") > doi.count("["):
            doi = doi[:-1]
        doi = doi.rstrip(".,;:")
        if not doi.split("/", 1)[1] or doi.lower() in seen:
            continue
        seen.add(doi.lower())
        start = max(0, match.start() - 80)
        end = min(len(text), match.start() + len(doi) + 80)
        found.append({"doi": doi, "url": f"https://doi.org/{doi}",
                      "page": page_number, "quote": text[start:end].strip()})
    return found


class CitationComparison(TypedDict):
    status: Literal["candidate_match", "needs_review"]
    checks: dict[str, Literal["found", "not_found", "not_available"]]
    missing_authors: list[str]
    notes: list[str]


def check_doi_provenance(page_number: int, text: str, doi: str) -> dict:
    """Classify local PDF context; a bare DOI or cited DOI is not paper identity."""
    if type(page_number) is not int or page_number < 1 or not isinstance(text, str):
        raise ValueError("Expected a numbered PDF page")
    lines = text.splitlines()
    matches = []
    for index, line in enumerate(lines):
        if not any(item["doi"].casefold() == doi.casefold()
                   for item in find_doi_candidates(page_number, line)):
            continue
        nearby = " ".join(lines[max(0, index - 1):index + 2])
        before = " ".join(lines[max(0, index - 2):index + 1])
        reference = bool(re.search(r"\b(references|bibliography|cited references)\b",
                                   text[:text.find(line)] + line.split(doi, 1)[0], re.I))
        citation = bool(re.match(r"\s*(?:\[\d+\]|\d+\.)\s+[A-Z]", line)
                        or re.search(r"\b[A-Z][a-z]+,\s*[A-Z].*\([12][0-9]{3}[a-z]?\)", line))
        if reference or citation:
            matches.append("reference")
        elif page_number <= 3 and re.search(
            r"\b(?:doi|digital object identifier)\s*[:=]?\s*(?:https?://doi\.org/)?"
            + re.escape(doi), nearby, re.I
        ):
            matches.append("publisher_metadata")
        elif page_number <= 3 and re.search(r"\barticle\s+https?://doi\.org/" + re.escape(doi), before, re.I):
            matches.append("publisher_metadata")
        elif page_number <= 3 and re.search(r"\barticles?\s+https?://doi\.org\s*/\s*" + re.escape(doi), before, re.I):
            matches.append("publisher_metadata")
        else:
            matches.append("ambiguous")
    status = "verified" if matches and set(matches) == {"publisher_metadata"} else "needs_review"
    return {"status": status, "context": matches[0] if len(set(matches)) == 1 else "ambiguous",
            "page_number": page_number}


def _comparison_text(value: str) -> str:
    """Fold case and punctuation while retaining word boundaries."""
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", value).split())


def compare_crossref_to_pdf(record: dict, pages: dict[int, str]) -> CitationComparison:
    """Check whether Crossref fields occur in supplied PDF page text.

    This is a conservative mechanical check. An absent string is not proof of
    disagreement: another page, font encoding, or a different spelling may
    explain it. A match is only a candidate match, never final approval.
    """
    if not isinstance(record, dict) or not isinstance(record.get("metadata"), dict):
        raise ValueError("Expected a Crossref lookup result")
    if not isinstance(pages, dict) or not pages or any(
        type(page) is not int or page < 1 or not isinstance(text, str)
        for page, text in pages.items()
    ):
        raise ValueError("Expected one or more numbered PDF page texts")
    metadata = record["metadata"]
    pdf_text = _comparison_text("\n".join(pages[page] for page in sorted(pages)))
    citation = record.get("apa_citation")
    if not isinstance(citation, str):
        raise ValueError("Expected an APA citation")
    checks: dict[str, Literal["found", "not_found", "not_available"]] = {}
    notes: list[str] = []

    def check(field: str, value: object) -> None:
        if not isinstance(value, str) or not value.strip():
            checks[field] = "not_available"
        else:
            needle = _comparison_text(value)
            checks[field] = "found" if needle and needle in pdf_text else "not_found"

    doi = record.get("doi")
    if isinstance(doi, str) and isinstance(metadata.get("DOI"), str) and doi.casefold() != metadata["DOI"].casefold():
        raise ValueError("Crossref record and metadata have different DOIs")
    if not isinstance(doi, str):
        raise ValueError("Expected a Crossref DOI")
    candidates = {item["doi"].casefold() for page, text in pages.items()
                  for item in find_doi_candidates(page, text)}
    checks["doi"] = "found" if doi.casefold() in candidates else "not_found"

    for field, key in (("title", "title"), ("journal", "container-title")):
        values = metadata.get(key)
        check(field, values[0] if isinstance(values, list) and values else None)
    for field, key in (("volume", "volume"), ("issue", "issue"),
                       ("pages", "page"), ("article_number", "article-number")):
        check(field, metadata.get(key))
    # A one-digit issue can also occur at the end of a DOI. Require journal
    # notation instead of accepting that unrelated occurrence as evidence.
    issue, volume = metadata.get("issue"), metadata.get("volume")
    if isinstance(issue, str) and issue.strip():
        issue_pattern = re.escape(issue)
        forms = [rf"\b(?:issue|no\.?|number)\s*{issue_pattern}\b"]
        if isinstance(volume, str) and volume.strip():
            forms.append(rf"\b{re.escape(volume)}\s*\(\s*{issue_pattern}\s*\)")
        checks["issue"] = "found" if any(re.search(form, "\n".join(pages.values()), re.IGNORECASE)
                                           for form in forms) else "not_found"

    authors = metadata.get("author")
    missing_authors: list[str] = []
    if not isinstance(authors, list) or not authors:
        checks["authors"] = "not_available"
    else:
        for author in authors:
            if not isinstance(author, dict):
                raise ValueError("Invalid Crossref author")
            name = " ".join(part for part in (author.get("given"), author.get("family"))
                            if isinstance(part, str) and part.strip())
            if not name or _comparison_text(name) not in pdf_text:
                missing_authors.append(name or "unnamed author")
        checks["authors"] = "not_found" if missing_authors else "found"

    article_number = metadata.get("article-number")
    if isinstance(article_number, str) and article_number.strip():
        citation_text = _comparison_text(citation)
        checks["article_number_in_apa"] = (
            "found" if re.search(rf"(?<!\w){re.escape(_comparison_text(article_number))}(?!\w)", citation_text)
            else "not_found"
        )
        if checks["article_number_in_apa"] == "not_found":
            notes.append("Crossref's APA citation omits its article number.")
    else:
        checks["article_number_in_apa"] = "not_available"
    if any(checks[field] != "found" for field in ("doi", "title", "authors")):
        notes.append("DOI, full title, and all authors were not all found in the supplied PDF pages.")
    if any(checks[field] == "not_found" for field in ("journal", "volume", "issue", "pages", "article_number")):
        notes.append("Some journal-location fields were not found in the supplied PDF pages.")
    notes.append("Publication dates and access status require separate evidence checks.")
    status = "candidate_match" if all(checks[field] == "found" for field in ("doi", "title", "authors")) else "needs_review"
    return {"status": status, "checks": checks, "missing_authors": missing_authors, "notes": notes}


def _nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_date(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != {"value", "precision", "type"}:
        return False
    if value["type"] not in ("online", "issue", "unspecified"):
        return False
    patterns = {"year": r"[0-9]{4}", "month": r"[0-9]{4}-[0-9]{2}",
                "day": r"[0-9]{4}-[0-9]{2}-[0-9]{2}"}
    precision, text = value["precision"], value["value"]
    if not isinstance(precision, str) or precision not in patterns:
        return False
    if not isinstance(text, str) or not re.fullmatch(patterns[precision], text):
        return False
    try:
        date.fromisoformat(text + {"year": "-01-01", "month": "-01", "day": ""}[precision])
    except ValueError:
        return False
    return True


def validate_metadata(candidate: object, pages: dict[int, str]) -> ValidationResult:
    """Check decoded model JSON without coercion or silently repairing values.

    pages must contain the locally extracted text for referenced pages. Quotes
    are matched case-sensitively after collapsing whitespace only. A matching
    quote can still be irrelevant: that semantic question belongs to Jev.
    """
    if not isinstance(candidate, dict):
        return ValidationResult(("Metadata must be an object.",), ())
    errors, missing = [], []
    if set(candidate) != {*FIELDS, "evidence", "conflicts"}:
        errors.append("Expected exactly title, authors, publication_date, evidence, conflicts.")

    title = candidate.get("title")
    if title is None:
        missing.append("title")
    elif not _nonempty_text(title):
        errors.append("title must be nonempty text or null.")

    authors = candidate.get("authors")
    if not isinstance(authors, list) or any(not _nonempty_text(name) for name in authors):
        errors.append("authors must be a list of nonempty names; use [] when unknown.")
    elif not authors:
        missing.append("authors")

    published = candidate.get("publication_date")
    if published is None:
        missing.append("publication_date")
    elif not _valid_date(published):
        errors.append("publication_date needs a valid date, matching precision, and online/issue/unspecified type.")

    conflicts = candidate.get("conflicts")
    if not isinstance(conflicts, list) or any(not _nonempty_text(item) for item in conflicts):
        errors.append("conflicts must be a list of nonempty descriptions.")

    evidence = candidate.get("evidence")
    if not isinstance(evidence, dict) or set(evidence) != set(FIELDS):
        errors.append("evidence must contain title, authors, and publication_date lists.")
        return ValidationResult(tuple(errors), tuple(missing))
    for field in FIELDS:
        quotes = evidence[field]
        if not isinstance(quotes, list):
            errors.append(f"evidence.{field} must be a list.")
            continue
        if field not in missing and not quotes:
            errors.append(f"{field} requires supporting evidence.")
        for quote in quotes:
            if not isinstance(quote, dict) or set(quote) != {"page", "quote"}:
                errors.append(f"evidence.{field} requires page and quote.")
                continue
            page, text = quote["page"], quote["quote"]
            if type(page) is not int or page < 1 or page not in pages:
                errors.append(f"evidence.{field} references an unavailable page.")
            elif not _nonempty_text(text):
                errors.append(f"evidence.{field} needs a nonempty quote.")
            elif " ".join(text.split()) not in " ".join(pages[page].split()):
                errors.append(f"evidence.{field} quote does not occur on page {page}.")
    return ValidationResult(tuple(errors), tuple(missing))


def _markdown_text(text: str) -> str:
    """Keep extracted text on one line and prevent Markdown/HTML injection."""
    text = html.escape(" ".join(text.split()), quote=False)
    for character, entity in (("\\", "&#92;"), ("`", "&#96;"), ("*", "&#42;"),
                              ("[", "&#91;"), ("]", "&#93;")):
        text = text.replace(character, entity)
    return text


def format_vancouver_citation(record: dict) -> str:
    """Format verified Crossref fields as a Vancouver-style journal reference."""
    metadata = record["metadata"]
    authors = []
    for author in metadata.get("author", []):
        family = " ".join(str(author.get("family") or "").split())
        given = str(author.get("given") or "")
        initials = "".join(part[0].upper() for part in re.split(r"[\s.\-]+", given) if part)
        if family:
            authors.append(f"{family} {initials}".strip())
    author_text = ", ".join(authors[:6]) if authors else "Unknown authors"
    if len(authors) > 6:
        author_text += ", et al"
    title = (metadata.get("title") or ["Unknown title"])[0].strip().rstrip(".")
    journal = (metadata.get("short-container-title") or metadata.get("container-title")
               or ["Unknown journal"])[0].strip().rstrip(".")
    published = next((metadata[key] for key in ("published", "published-online", "published-print", "issued")
                      if isinstance(metadata.get(key), dict)), {})
    date_parts = published.get("date-parts") or [[]]
    year = str(date_parts[0][0]) if date_parts[0] else "Unknown year"
    volume = str(metadata.get("volume") or "").strip()
    issue = str(metadata.get("issue") or "").strip()
    pages = str(metadata.get("page") or metadata.get("article-number") or "").strip()
    location = year + (f";{volume}" if volume else "")
    if issue and volume:
        location += f"({issue})"
    if pages:
        location += f":{pages}" if volume else f":{pages}"
    doi = record["doi"]
    if not isinstance(doi, str) or not DOI_PATTERN.fullmatch(doi):
        raise ValueError("Expected a verified DOI")
    return f"{author_text}. {title}. {journal}. {location}. https://doi.org/{doi}"


def render_markdown(metadata: PaperMetadata, pages: dict[int, str], source_pdf: str) -> str:
    """Return a review draft; callers will handle persistence in a later step."""
    result = validate_metadata(metadata, pages)
    if not result.valid:
        raise ValueError("Invalid metadata: " + " ".join(result.errors))
    if not _nonempty_text(source_pdf):
        raise ValueError("source_pdf must be nonempty text.")
    published = metadata["publication_date"]
    lines = ["# Paper record", "", f"- Title: {_markdown_text(metadata['title'] or 'Unknown')}",
             "- Authors:"]
    lines.extend(f"  - {_markdown_text(name)}" for name in metadata["authors"] or ["Unknown"])
    lines.extend([
        f"- Published: {published['value'] if published else 'Unknown'}",
        f"- Date precision: {published['precision'] if published else 'Unknown'}",
        f"- Publication date type: {published['type'] if published else 'Unknown'}",
        f"- Source PDF: {_markdown_text(source_pdf)}",
        "- Review status: Needs review", "- Jev judgment: Not evaluated",
        "", "## Evidence",
    ])
    for field in FIELDS:
        for item in metadata["evidence"][field]:
            lines.append(f"- {field}, page {item['page']}: {_markdown_text(item['quote'])}")
    if not any(metadata["evidence"].values()):
        lines.append("- None available.")
    lines.extend(["", "## Review notes"])
    if result.missing_fields:
        lines.append("- Missing fields: " + ", ".join(result.missing_fields))
    lines.extend(f"- Conflict: {_markdown_text(item)}" for item in metadata["conflicts"])
    lines.append("- Python checks structure and quote presence only; semantic review is pending.")
    return "\n".join(lines) + "\n"


_BEGIN = re.compile(r"<!-- ENCORE-PAPER BEGIN id=([0-9a-f]{64}) size=([0-9]+) mtime=([0-9]+) -->")
_SOURCE = re.compile(r"<!-- ENCORE-PAPER SOURCE (.*?) -->")
_END = re.compile(r"<!-- ENCORE-PAPER END id=([0-9a-f]{64}) -->")


def _paper_id(source_pdf: str) -> str:
    if (not isinstance(source_pdf, str) or not source_pdf or "\\" in source_pdf
            or any(ord(character) < 32 for character in source_pdf)
            or ":" in source_pdf.split("/", 1)[0]
            or source_pdf.startswith("/") or any(part in ("", ".", "..") for part in source_pdf.split("/"))
            or PurePosixPath(source_pdf).suffix.lower() != ".pdf"):
        raise ValueError("source_pdf must be a project-relative PDF path")
    return hashlib.sha256(source_pdf.encode("utf-8")).hexdigest()


def render_apa_section(citation: str, source_pdf: str, size_bytes: int, modified_ns: int) -> str:
    """Format one managed section; the APA citation must come from Crossref."""
    paper_id = _paper_id(source_pdf)
    if (not isinstance(citation, str) or not citation.strip()
            or type(size_bytes) is not int or size_bytes < 0
            or type(modified_ns) is not int or modified_ns < 0):
        raise ValueError("Expected a citation and nonnegative PDF file signature")
    visible_citation = html.escape(" ".join(citation.split()), quote=False)
    return (f"<!-- ENCORE-PAPER BEGIN id={paper_id} size={size_bytes} mtime={modified_ns} -->\n"
            f"<!-- ENCORE-PAPER SOURCE {html.escape(source_pdf, quote=True)} -->\n"
            f"{visible_citation}\n"
            f"<!-- ENCORE-PAPER END id={paper_id} -->\n")


def parse_apa_sections(markdown: str) -> dict[str, dict]:
    """Find managed sections without treating other Markdown as agent-owned."""
    if not isinstance(markdown, str):
        raise ValueError("Expected Markdown text")
    lines = markdown.splitlines()
    records = {}
    index = 0
    while index < len(lines):
        begin = _BEGIN.fullmatch(lines[index])
        if begin:
            if index + 3 >= len(lines):
                raise ValueError("Incomplete ENCORE paper section")
            source = _SOURCE.fullmatch(lines[index + 1])
            end = _END.fullmatch(lines[index + 3])
            if not source or not end or end[1] != begin[1]:
                raise ValueError("Malformed ENCORE paper section")
            path = html.unescape(source[1])
            if _paper_id(path) != begin[1] or begin[1] in records:
                raise ValueError("Duplicate or mismatched ENCORE paper identifier")
            citation = lines[index + 2]
            if not citation.strip() or citation.startswith("<!-- ENCORE-PAPER"):
                raise ValueError("Missing APA citation")
            records[begin[1]] = {"source_pdf": path, "size_bytes": int(begin[2]),
                                 "modified_ns": int(begin[3]), "citation": html.unescape(citation)}
            index += 4
        elif lines[index].startswith("<!-- ENCORE-PAPER"):
            raise ValueError("Unmatched ENCORE paper marker")
        else:
            index += 1
    return records
