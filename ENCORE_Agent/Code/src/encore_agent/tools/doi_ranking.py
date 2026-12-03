"""Deterministic DOI prioritization; ranking never verifies paper identity."""

import re

from encore_agent.harness.contracts import DOICandidate, PDFEvidence, RankedDOI

_REPOSITORY_PREFIXES = (
    "10.5281/",  # Zenodo
    "10.6084/",  # figshare
    "10.5061/",  # Dryad
    "10.17605/", # OSF
    "10.7303/",  # Synapse
)

def _eligible(item: DOICandidate) -> bool:
    """Whether an occurrence can represent the article DOI."""
    if item.context_indicators.reference_heading_before:
        return False

    if item.context_indicators.citation_like_block:
        return False

    if item.doi.startswith(_REPOSITORY_PREFIXES):
        return False

    return True

_DOI_FIELD = re.compile(
    r"(?:^|[^a-z])(?:doi|digital.object.identifier)(?:$|[^a-z])",
    re.I,
)

_UNRELATED = re.compile(
    r"\b(?:supplement(?:ary|al)?|related article|cited article|previous work)\b",
    re.I,
)

def _is_header_footer(
    item: DOICandidate,
    page_heights: dict[int, float],
) -> bool:
    if (
        item.page_number is None
        or item.anchor is None
        or item.page_number not in page_heights
    ):
        return False

    height = page_heights[item.page_number]

    if height <= 0:
        return False

    y = item.anchor[1]

    return y >= height * 0.9 or y <= height * 0.1
    
def _factors(
    item: DOICandidate,
    page_heights: dict[int, float],
    earlier_page1_dois: int = 0,
    last_page_number: int | None = None,
) -> tuple[int, list[str]]:
    
    factors = []
    score = 0

    def add(label: str, points: int):
        nonlocal score
        score += points
        factors.append(f"{label} ({points:+d})")

    is_header_footer = _is_header_footer(item, page_heights)
    
    # Assign one primary positional score
    if item.source in ("xmp", "pdf_info"):
        if _DOI_FIELD.search(item.field or ""):
            add(
                "explicit_metadata_doi",
                100 if item.source == "xmp" else 95
            )
        else:
            add("other_metadata_field", 45)

    elif is_header_footer:
        add("header_or_footer", 90)

    elif item.page_number == 1:
        penalty = earlier_page1_dois * 10
        add("first_page", max(0, 80 - penalty))

    elif item.page_number == 2:
        add("second_page", 50)

    elif (
        last_page_number is not None
        and last_page_number > 2
        and item.page_number == last_page_number
        and item.anchor is not None
        and item.page_number in page_heights
        and item.anchor[1] <= page_heights[item.page_number] * 0.1
    ):
        add("last_page_end", 30)

    else:
        add("later_page", 10)

    return score, factors
# def _factors(item: DOICandidate, page_heights: dict[int, float]) -> tuple[int, list[str]]:
#     factors: list[str] = []
#     score = 0

#     def add(label: str, points: int) -> None:
#         nonlocal score
#         score += points
#         factors.append(f"{label} ({points:+d})")

#     if item.source in ("xmp", "pdf_info"):
#         if _DOI_FIELD.search(item.field or ""):
#             add("explicit_metadata_doi_field", 100 if item.source == "xmp" else 95)
#         else:
#             add("other_metadata_field", 45)
#     elif item.page_number == 1:
#         add("first_page", 50)
#         if item.source == "page_text":
#             if _DOI_FIELD.search(item.surrounding_text[:80]):
#                 add("local_doi_label", 20)
#             if _STANDALONE_URL.fullmatch(item.surrounding_text.strip()):
#                 add("standalone_doi_url", 25)
#             height = page_heights[1]
#             if item.anchor and item.anchor[1] >= 0.65 * height:
#                 add("upper_page_position_estimated", 15)
#         else:
#             add("first_page_annotation", 5)
#     else:
#         add("later_page", max(5, 25 - 5 * ((item.page_number or 2) - 2)))

#     context = item.context_indicators
#     if context.reference_heading_before:
#         add("reference_section", -100)
#     if context.citation_like_block:
#         add("citation_like_block", -70)
#     if _UNRELATED.search((item.surrounding_text or "") + " " + (item.field or "")):
#         add("supplementary_or_unrelated_context", -55)
#     if context.uncertain:
#         factors.append("context_uncertain (0)")
#     return score, factors


def rank_doi_candidates(evidence: PDFEvidence | dict,) -> list[RankedDOI]:
    """Group eligible DOI occurrences and rank by strongest evidence.

    The output is a queue for review or later tools, never a verified DOI.
    Ties use the normalized DOI for stable ordering.
    No source text is changed.
    """
    pdf = PDFEvidence.model_validate(evidence)
    last_page_number = pdf.page_count

    page_heights = {
        page.page_number: page.height
        for page in pdf.pages
    }

    groups: dict[str, list[tuple[DOICandidate, int, list[str]]]] = {}
    metadata_dois: set[str] = set()

    # Count earlier eligible first-page body DOI occurrences.
    earlier_page1_dois = 0

    # Step 1: Score and group eligible DOI occurrences.
    for occurrence in pdf.doi_occurrences:
        if not _eligible(occurrence):
            continue

        score, factors = _factors(
            occurrence,
            page_heights,
            earlier_page1_dois,
            last_page_number,
        )
        # Increment only for first-page body text.
        # Metadata, header/footer, and excluded references do not count.
        if (
            occurrence.source == "page_text"
            and occurrence.page_number == 1
            and not _is_header_footer(occurrence, page_heights)
        ):
            earlier_page1_dois += 1

        groups.setdefault(occurrence.doi, []).append(
            (occurrence, score, factors)
        )

        # Track explicitly declared metadata DOIs.
        if (
            occurrence.source in ("xmp", "pdf_info")
            and _DOI_FIELD.search(occurrence.field or "")
        ):
            metadata_dois.add(occurrence.doi)

    # Step 2: Calculate the final score for each unique DOI.
    scored = []

    for doi, items in groups.items():
        # Use the strongest occurrence.
        best = max(points for _, points, _ in items)

        # Small bonus for independent evidence source types.
        sources = {item.source for item, _, _ in items}
        bonus = 10 if len(sources) > 1 else 0

        # Keep factors from the strongest occurrence.
        factors = list(
            next(
                parts
                for _, points, parts in items
                if points == best
            )
        )

        if bonus:
            factors.append("independent_source_types (+10)")

        warnings = []

        if len(metadata_dois) > 1:
            warnings.append("conflicting_explicit_metadata_dois")

        if all(
            item.context_indicators.uncertain
            for item, _, _ in items
        ):
            warnings.append("context_uncertain")

        scored.append(
            (doi, best + bonus, factors, warnings, items)
        )

    # Step 3: Sort by score, using DOI for deterministic ties.
    scored.sort(key=lambda row: (-row[1], row[0]))

    # Step 4: Return ranked DOI candidates.
    return [
        RankedDOI(
            doi=doi,
            rank=rank,
            score=score,
            factors=factors,
            warnings=warnings,
            occurrences=[
                item.model_copy(
                    update={
                        "rank": rank,
                        "score": max(
                            0.0,
                            min(1.0, points / 125),
                        ),
                    }
                )
                for item, points, _ in items
            ],
        )
        for rank, (doi, score, factors, warnings, items)
        in enumerate(scored, 1)
    ]
