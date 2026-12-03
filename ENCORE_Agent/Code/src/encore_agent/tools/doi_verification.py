"""Independent, conservative checks for a proposed paper DOI identity."""

from difflib import SequenceMatcher
import re
import unicodedata
from urllib.parse import parse_qs, urlparse

from encore_agent.harness.contracts import (CrossrefRecord, DOIVerification,
                                           EvidenceReference, PDFEvidence, PaperIdentity)
from encore_agent.tools.paper_metadata import DOI_PATTERN, find_doi_candidates


_DOI_FIELD = re.compile(r"(?:^|[^a-z])(?:doi|digital.object.identifier)(?:$|[^a-z])", re.I)
_UNRELATED = re.compile(r"\b(?:supplement(?:ary|al)?|related article|cited article|previous work)\b", re.I)
_ARTICLE_CITATION = re.compile(r"\b(?:how to cite|cite this (?:article|paper)|article citation|citation|publication details)\b", re.I)


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text).casefold()
    folded = "".join(character for character in folded if not unicodedata.combining(character))
    return re.findall(r"[a-z0-9]+", folded)


def _title_consistent(claim: str, source: str) -> bool:
    expected, actual = _words(claim), _words(source)
    if not expected or not actual:
        return False
    if any(actual[i:i + len(expected)] == expected
           for i in range(len(actual) - len(expected) + 1)):
        return True
    overlap = len(set(expected) & set(actual)) / len(set(expected))
    return overlap >= 0.8 and SequenceMatcher(None, " ".join(expected), " ".join(actual)).ratio() >= 0.72


def _author_family(name: str) -> str:
    words = _words(name)
    return words[-1] if words else ""


def verify_doi_evidence(pdf: PDFEvidence, identity: PaperIdentity,
                        record: CrossrefRecord, doi: str) -> DOIVerification:
    """Verify source provenance and tolerant bibliographic consistency.

    Pydantic checks shapes; this function checks evidence content.
    """
    reasons = []
    blocks = {block.id: block for block in pdf.blocks}
    citation_refs = []
    def reference_block(ref):
        if ref.source != "page_text" or ref.block_id not in blocks:
            return True
        block = blocks[ref.block_id]
        preceding = "\n".join(item.text for item in pdf.blocks
                              if item.page_number == ref.page_number and item.id < ref.block_id)
        return (block.page_number != ref.page_number or bool(_UNRELATED.search(block.text))
                or bool(re.search(r"(?im)^\s*(?:references|bibliography)\s*$", preceding))
                or bool(re.search(r"(?im)^\s*(?:references|bibliography)\s*$", block.text))
                or bool(re.match(r"\s*(?:\[\d+\]|\d+\.)\s+[A-Z]", block.text)))
    if record.doi != doi or record.metadata.get("DOI", "").casefold() != doi:
        reasons.append("crossref_doi_mismatch")
    occurrences = [item for item in pdf.doi_occurrences if item.doi == doi]
    if not occurrences:
        reasons.append("doi_not_in_pdf_evidence")
    explicit = {item.doi for item in pdf.doi_occurrences
                if item.source in ("xmp", "pdf_info") and _DOI_FIELD.search(item.field or "")}
    if len(explicit) > 1 or (explicit and doi not in explicit):
        reasons.append("conflicting_explicit_pdf_doi")
    if any(item.doi != doi and item.page_number == 1 and item.source == "page_text"
           and not item.context_indicators.reference_heading_before
           and not item.context_indicators.citation_like_block
           and not _UNRELATED.search(item.surrounding_text)
           and (item.anchor[1] if item.anchor else item.bbox[3] if item.bbox else 0)
               >= next(page.height for page in pdf.pages if page.page_number == 1) * 0.65
           and len(list(DOI_PATTERN.finditer(item.surrounding_text))) == 1
           for item in pdf.doi_occurrences):
        reasons.append("conflicting_explicit_pdf_doi")
    # Exclude references and unrelated material before checking provenance.
    clean = [item for item in occurrences
             if not item.context_indicators.reference_heading_before
             and not item.context_indicators.citation_like_block
             and not _UNRELATED.search(item.surrounding_text + " " + (item.field or ""))]
    if not clean:
        reasons.append("doi_only_in_reference_or_unrelated_context")
    else:
        heights = {page.page_number: page.height for page in pdf.pages}
        own_context = any(
            (item.source in ("xmp", "pdf_info") and _DOI_FIELD.search(item.field or ""))
            or (item.source == "page_annotation"
                and item.page_number == 1 and item.bbox is not None
                and item.bbox[3] >= heights[1] * 0.65
                and (parsed := urlparse(item.surrounding_text)).hostname == "crossmark.crossref.org"
                and parsed.path == "/dialog/" and parse_qs(parsed.query).get("doi") == [doi]
                and any(other.doi == doi and other.source == "pdf_info"
                        and other.field == "/Subject" for other in occurrences))
            or (item.page_number == 1 and (item.source == "page_text"
                or (item.source == "page_annotation" and item.surrounding_text.startswith((
                    "https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/"))))
                and (item.anchor[1] if item.anchor else
                     item.bbox[3] if item.bbox else 0) >= heights[1] * 0.65
                and len({match.group().rstrip(".,;:").casefold() for match in
                         DOI_PATTERN.finditer(item.surrounding_text)}) == 1)
            for item in clean)
        # A later-page citation must tie the DOI to the paper's title and author.
        if not own_context and identity.title and identity.authors:
            authors = record.metadata.get("author")
            first_author = (authors[0].get("family", "") if isinstance(authors, list)
                            and authors and isinstance(authors[0], dict) else "")
            family = _author_family(first_author)
            if family and family == _author_family(identity.authors[0]):
                for item in clean:
                    if item.source != "page_text" or item.page_number == 1 or item.block_id not in blocks:
                        continue
                    page_blocks = [block for block in pdf.blocks if block.page_number == item.page_number]
                    position = next(index for index, block in enumerate(page_blocks) if block.id == item.block_id)
                    nearby = page_blocks[max(0, position - 6):position + 7]
                    nearby = [block for block in nearby
                              if abs(block.anchor[1] - blocks[item.block_id].anchor[1]) <= 100]
                    text = "\n".join(block.text for block in nearby)
                    offset = text.casefold().find(doi)
                    if offset < 0:
                        continue
                    context = text[max(0, offset - 400):offset + len(doi) + 400]
                    doi_position = context.casefold().find(doi)
                    labels = list(_ARTICLE_CITATION.finditer(context[:doi_position]))
                    citation = (context[labels[-1].start():doi_position + len(doi)] if labels
                                else "\n".join(block.text for block in sorted(
                                    nearby, key=lambda block: (-block.anchor[1], block.anchor[0]))))
                    candidates = {candidate["doi"].casefold() for candidate in
                                  find_doi_candidates(item.page_number, citation)}
                    journal_names = record.metadata.get("container-title") or []
                    if not isinstance(journal_names, list):
                        journal_names = []
                    journal_match = any(isinstance(name, str) and name.strip()
                                        and _title_consistent(name, citation) for name in journal_names)
                    if ((labels or journal_match) and _title_consistent(identity.title, citation) and family in _words(citation)
                            and candidates == {doi} and not _UNRELATED.search(citation)
                            and not re.search(r"(?im)^\s*(?:references|bibliography|\[\d+\]|\d+\.)\s+", citation)):
                        own_context = True
                        citation_refs = [EvidenceReference(source="page_text", page_number=block.page_number,
                                                           block_id=block.id) for block in nearby]
                        break
        if not own_context:
            reasons.append("doi_provenance_ambiguous")

    # Independently check the claimed title against PDF blocks and Crossref.
    crossref_title = ""
    if not identity.title:
        reasons.append("pdf_identity_incomplete")
    else:
        title_blocks = [blocks[ref.block_id].text for ref in identity.title_evidence
                        if not reference_block(ref)]
        if not title_blocks or not _title_consistent(identity.title, " ".join(title_blocks)):
            reasons.append("title_not_supported_by_pdf_blocks")
        titles = record.metadata.get("title")
        crossref_title = titles[0] if isinstance(titles, list) and titles and isinstance(titles[0], str) else ""
        if not crossref_title:
            reasons.append("crossref_title_missing")
        elif not _title_consistent(identity.title, crossref_title):
            reasons.append("crossref_title_conflict")
    first = identity.authors[0] if identity.authors else ""
    family = _author_family(first)
    author_refs = identity.author_evidence or [EvidenceReference(source="page_text", page_number=block.page_number,
                   block_id=block.id) for block in pdf.blocks if block.page_number == 1
                   and family in _words(re.sub(r"(?<=[A-Za-z])\d+(?:,\d+)*", "", block.text))]
    author_text = " ".join(blocks[ref.block_id].text for ref in author_refs if not reference_block(ref))
    first_words = _words(first)
    author_supported = bool(len(first_words) > 1 and _title_consistent(
        first, re.sub(r"(?<=[A-Za-z])\d+(?:,\d+)*", "", author_text)))
    authors = record.metadata.get("author")
    crossref_author = (authors[0] if isinstance(authors, list) and authors
                       and isinstance(authors[0], dict) else {})
    family_value = crossref_author.get("family")
    crossref_family = _author_family(family_value) if isinstance(family_value, str) else ""
    given_value = crossref_author.get("given")
    given_words = _words(given_value) if isinstance(given_value, str) else []
    if not author_supported or not crossref_family:
        reasons.append("first_author_evidence_missing")
    elif (family != crossref_family or (len(first_words) > 1 and given_words
                                        and first_words[0][0] != given_words[0][0])):
        reasons.append("crossref_author_conflict")

    matched = []
    conflicts = []
    auxiliary_match = False
    for value, refs, field in ((identity.publication_year, identity.publication_year_evidence, "year"),
                               (identity.journal, identity.journal_evidence, "journal")):
        if value is None:
            continue
        texts = [blocks[ref.block_id].text for ref in refs if not reference_block(ref)]
        text = " ".join(texts)
        supported = bool(texts and not _UNRELATED.search(text)
                         and not re.search(r"(?im)^\s*(?:references|bibliography|\[\d+\]|\d+\.)\s+", text)
                         and (field != "year" or (re.search(r"(?i)\b(?:published|publication|copyright)\b|©", text)
                              and not re.search(r"(?i)\b(?:received|accepted|downloaded|retrieved)\b", text)))
                         and (str(value) in _words(text) if field == "year" else _title_consistent(str(value), text)))
        if not supported:
            reasons.append(f"pdf_{field}_evidence_missing")
            continue
        if field == "year":
            dates = [record.metadata.get(key) for key in ("published", "published-online", "published-print", "issued")]
            options = {parts[0] for date in dates if isinstance(date, dict)
                       for parts in (date.get("date-parts") or []) if isinstance(parts, list) and parts and type(parts[0]) is int}
            agrees = value in options
        else:
            names = record.metadata.get("container-title")
            options = [name for name in names if isinstance(name, str)] if isinstance(names, list) else []
            agrees = any(_title_consistent(str(value), name) for name in options)
        if options and not agrees:
            reasons.append(f"crossref_{field}_conflict")
            conflicts.extend(refs)
        elif agrees:
            matched.append(field)
            auxiliary_match = True

    all_refs = (identity.title_evidence + identity.author_evidence +
                identity.publication_year_evidence + identity.journal_evidence)
    for ref in all_refs:
        if ref.source != "page_text" or ref.block_id not in blocks or blocks[ref.block_id].page_number != ref.page_number:
            reasons.append("missing_pdf_evidence_block")
            break
    references = []
    seen = set()
    doi_refs = [EvidenceReference(source=item.source, page_number=item.page_number,
                                  block_id=item.block_id, field=item.field)
                for item in occurrences]
    for ref in all_refs + author_refs + doi_refs + citation_refs:
        key = (ref.source, ref.page_number, ref.block_id, ref.field)
        if key not in seen:
            references.append(ref)
            seen.add(key)
    explicit_mismatch = any(reason in reasons for reason in
                            ("crossref_doi_mismatch", "conflicting_explicit_pdf_doi"))
    identity_supported = not any(reason in reasons for reason in
                                 ("pdf_identity_incomplete", "title_not_supported_by_pdf_blocks",
                                  "missing_pdf_evidence_block"))
    metadata_mismatch = identity_supported and any(reason in reasons for reason in
        ("crossref_title_conflict", "crossref_author_conflict", "crossref_year_conflict", "crossref_journal_conflict"))
    provenance_reasons = {"doi_not_in_pdf_evidence", "doi_only_in_reference_or_unrelated_context", "doi_provenance_ambiguous"}
    strong_title = bool(identity.title and crossref_title and SequenceMatcher(
        None, " ".join(_words(identity.title)), " ".join(_words(crossref_title))).ratio() >= 0.88)
    external = (auxiliary_match and strong_title and not explicit_mismatch and not metadata_mismatch
                and not any(reason not in provenance_reasons for reason in reasons))
    status = ("mismatched" if explicit_mismatch or metadata_mismatch else
              "verified" if not reasons else "verified_external" if external else "unresolved")
    if author_supported and family == crossref_family and "crossref_author_conflict" not in reasons:
        matched.append("first_author")
    if identity_supported and crossref_title and "crossref_title_conflict" not in reasons:
        matched.append("title")
    if "crossref_author_conflict" in reasons:
        conflicts.extend(author_refs)
    if "crossref_title_conflict" in reasons:
        conflicts.extend(identity.title_evidence)
    if "conflicting_explicit_pdf_doi" in reasons:
        conflicts.extend(EvidenceReference(source=item.source, page_number=item.page_number,
                         block_id=item.block_id, field=item.field) for item in pdf.doi_occurrences
                         if item.doi != doi and (item.source in ("pdf_info", "xmp")
                         and _DOI_FIELD.search(item.field or "") or item.page_number == 1))
    return DOIVerification(candidate_doi=doi, status=status,
                           reasons=list(dict.fromkeys(reasons)), evidence=references,
                           method="pdf_doi" if status == "verified" else "external_metadata" if status == "verified_external" else None,
                           matched_fields=matched, conflicting_evidence=conflicts)
