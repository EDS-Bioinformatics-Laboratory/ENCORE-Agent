"""V2 literature data contracts; no source verification or agent-loop changes.

PDFEvidence and DOICandidate describe Python tool output. PaperIdentity
is an LLM-assisted identity contract.
InvestigationResult is an internal task summary. Validation checks shape and
references, not whether a PDF or provider supports a scientific claim.
"""

from typing import Annotated, Literal

from pydantic import (AfterValidator, BaseModel, ConfigDict, Field, RootModel,
                      StringConstraints, field_validator, model_validator)

from encore_agent.tools.paper_metadata import DOI_PATTERN

def _normalize_doi(value: str) -> str:
    if (len(value) > 255 or not DOI_PATTERN.fullmatch(value)
            or value.endswith((".", ",", ";", ":"))
            or value.count(")") > value.count("(")
            or value.count("]") > value.count("[")):
        raise ValueError("Expected a bare DOI without trailing citation punctuation")
    return value.casefold()


NonBlank = Annotated[str, StringConstraints(strict=True, min_length=1, strip_whitespace=True)]
DOIText = Annotated[str, Field(strict=True, min_length=7, max_length=255),
                    AfterValidator(_normalize_doi)]
BlockID = Annotated[str, StringConstraints(strict=True, pattern=r"^p[1-9][0-9]*-b[0-9]{4,}$")]
EvidenceSource = Literal["pdf_info", "xmp", "page_text", "page_annotation"]
MissingField = Literal["title", "authors", "publication_date", "journal_position",
                       "doi", "apa_citation", "access_status"]


class StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EvidenceReference(StrictContract):
    """A location pointer. It does not prove the cited text is relevant."""

    source: EvidenceSource
    page_number: int | None = Field(default=None, ge=1)
    block_id: BlockID | None = None
    field: NonBlank | None = None

    @model_validator(mode="after")
    def check_location(self):
        if self.source in ("pdf_info", "xmp"):
            if self.field is None or self.page_number is not None or self.block_id is not None:
                raise ValueError("Metadata references need a field and no page or block")
        elif self.source == "page_text":
            if self.page_number is None or self.block_id is None or self.field is not None:
                raise ValueError("Text references need a page and block ID")
            if not self.block_id.startswith(f"p{self.page_number}-b"):
                raise ValueError("Block ID must name the same page")
        elif self.page_number is None or self.block_id is not None or self.field is not None:
            raise ValueError("Annotation references need a page and no block or field")
        return self


Coordinate = Annotated[list[float], Field(min_length=2, max_length=2)]
BoundingBox = Annotated[list[float], Field(min_length=4, max_length=4)]


class FontInfo(StrictContract):
    base_font: str | None = None
    size_points_estimate: float = Field(ge=0)


class TextBlock(StrictContract):
    id: BlockID
    page_number: int = Field(ge=1)
    text: str
    anchor: Coordinate
    bbox: BoundingBox
    bbox_kind: Literal["estimated_from_text_anchor"]
    font: FontInfo

    @model_validator(mode="after")
    def check_page(self):
        if not self.id.startswith(f"p{self.page_number}-b"):
            raise ValueError("Block ID must name the same page")
        return self


class PageEvidence(StrictContract):
    page_number: int = Field(ge=1)
    text: str
    status: Literal["ok", "no_text"]
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    block_ids: list[BlockID]


class XMPMetadata(StrictContract):
    raw_xml: str | None = None
    raw_xml_base64: str | None = None
    fields: list[dict[str, str]] = Field(default_factory=list)


class ContextIndicators(StrictContract):
    reference_heading_before: bool
    citation_like_block: bool
    uncertain: bool


class DOICandidate(StrictContract):
    """A DOI occurrence, not an accepted paper DOI."""

    doi: DOIText
    original_text: NonBlank
    source: EvidenceSource
    page_number: int | None = Field(default=None, ge=1)
    block_id: BlockID | None = None
    anchor: Coordinate | None = None
    anchor_kind: Literal["estimated_within_block"] | None = None
    bbox: BoundingBox | None = None
    bbox_kind: Literal["estimated_from_text_anchor", "annotation_rectangle"] | None = None
    field: NonBlank | None = None
    surrounding_text: str
    context_indicators: ContextIndicators
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)
    rank: int | None = Field(default=None, ge=1)
    score: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def check_source_location(self):
        location = EvidenceReference(source=self.source, page_number=self.page_number,
                                     block_id=self.block_id, field=self.field)
        if self.evidence_refs and location not in self.evidence_refs:
            raise ValueError("Evidence references must include the occurrence location")
        return self


class RankedDOI(StrictContract):
    """One normalized DOI with all occurrences and explainable ranking factors."""

    doi: DOIText
    rank: int = Field(ge=1)
    score: int
    factors: list[NonBlank]
    occurrences: list[DOICandidate] = Field(min_length=1)
    warnings: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_occurrences(self):
        if any(item.doi != self.doi for item in self.occurrences):
            raise ValueError("Every occurrence must have the group's DOI")
        return self


class PDFEvidence(StrictContract):
    """Bounded structured output from PdfReaderTool.read_pdf_evidence."""

    path: NonBlank
    page_count: int = Field(ge=1)
    pdf_info: dict[str, str]
    xmp: XMPMetadata
    pages: list[PageEvidence] = Field(min_length=1)
    blocks: list[TextBlock]
    doi_occurrences: list[DOICandidate]
    coordinate_system: Literal["PDF points, origin at bottom left"]

    @model_validator(mode="after")
    def check_block_references(self):
        blocks = {block.id: block for block in self.blocks}
        if len(blocks) != len(self.blocks):
            raise ValueError("Block IDs must be unique")
        page_numbers = {page.page_number for page in self.pages}
        if len(page_numbers) != len(self.pages):
            raise ValueError("Selected page numbers must be unique")
        if any(number > self.page_count for number in page_numbers):
            raise ValueError("Selected page exceeds the PDF page count")
        for page in self.pages:
            if len(page.block_ids) != len(set(page.block_ids)):
                raise ValueError("Page block IDs must be unique")
            if any(block_id not in blocks or blocks[block_id].page_number != page.page_number
                   for block_id in page.block_ids):
                raise ValueError("Page block IDs must point to blocks on that page")
        if {block.id for block in self.blocks} != {item for page in self.pages for item in page.block_ids}:
            raise ValueError("Every block must belong to a selected page")
        for candidate in self.doi_occurrences:
            if candidate.page_number is not None and candidate.page_number not in page_numbers:
                raise ValueError("DOI page must be among selected pages")
            if candidate.block_id is not None and candidate.block_id not in blocks:
                raise ValueError("DOI block reference is missing")
        return self


class PaperIdentity(StrictContract):
    """Future LLM output; nullable values represent missing information."""

    title: NonBlank | None = None
    authors: list[NonBlank] | None = None
    title_evidence: list[EvidenceReference] = Field(default_factory=list)
    author_evidence: list[EvidenceReference] = Field(default_factory=list)
    publication_year: int | None = Field(default=None, strict=True, ge=1000, le=9999)
    journal: NonBlank | None = None
    publication_year_evidence: list[EvidenceReference] = Field(default_factory=list)
    journal_evidence: list[EvidenceReference] = Field(default_factory=list)

    @field_validator("authors")
    @classmethod
    def known_authors_are_nonempty(cls, authors):
        if authors is not None and not authors:
            raise ValueError("Use null when authors are unknown")
        return authors


class PaperIdentitySubmission(StrictContract):
    """Model-selected block IDs; the harness supplies provenance from PDFEvidence."""

    title: NonBlank | None
    authors: list[NonBlank] | None
    title_evidence_ids: list[BlockID]
    author_evidence_ids: list[BlockID] = Field(default_factory=list)
    publication_year: int | None = Field(default=None, strict=True, ge=1000, le=9999)
    journal: NonBlank | None = None
    publication_year_evidence_ids: list[BlockID] = Field(default_factory=list)
    journal_evidence_ids: list[BlockID] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_evidence_selection(self):
        if self.authors == []:
            raise ValueError("Use null when authors are unknown")
        if (self.title is None) != (not self.title_evidence_ids):
            raise ValueError("Known title needs evidence IDs; unknown title needs none")
        if self.authors is None and self.author_evidence_ids:
            raise ValueError("Unknown authors cannot cite author evidence IDs")
        if (self.publication_year is None) != (not self.publication_year_evidence_ids):
            raise ValueError("Publication year needs evidence IDs")
        if (self.journal is None) != (not self.journal_evidence_ids):
            raise ValueError("Journal needs evidence IDs")
        return self


class PageArguments(StrictContract):
    page_number: int = Field(ge=1)


class CrossrefArguments(StrictContract):
    doi: DOIText
    page_number: int | None = Field(default=None, ge=1)


class FinishArguments(StrictContract):
    pass


class ActionBase(StrictContract):
    reason: NonBlank | None = None
    missing_fields: list[MissingField] = Field(default_factory=list)


# class ReadPageAction(ActionBase):
#     action: Literal["read_pdf_page"]
#     arguments: PageArguments


# class FindDOIAction(ActionBase):
#     action: Literal["find_doi_candidates"]
#     arguments: PageArguments


class CrossrefAction(ActionBase):
    action: Literal["crossref_lookup"]
    arguments: CrossrefArguments


class FinishAction(ActionBase):
    action: Literal["finish"]
    arguments: FinishArguments


# ActionVariant = Annotated[ReadPageAction | FindDOIAction | CrossrefAction | FinishAction,
#                           Field(discriminator="action")]


# class AgentAction(RootModel[ActionVariant]):
#     """Future LLM action contract; runtime policy still checks allowed actions."""

PositivePage = Annotated[int, Field(strict=True, ge=1)]

class AnalyzeArguments(StrictContract):
    page_numbers: list[PositivePage] = Field(
        default_factory=lambda: [1],
        min_length=1,
        max_length=3,
    )

    @field_validator("page_numbers")
    @classmethod
    def unique_pages(cls, pages):
        if len(pages) != len(set(pages)):
            raise ValueError("Duplicate page numbers")
        return pages


class InspectArguments(PageArguments):
    block_id: BlockID | None = None
    region: BoundingBox | None = None

    @model_validator(mode="after")
    def check_selector(self):
        if self.block_id is not None and not self.block_id.startswith(f"p{self.page_number}-b"):
            raise ValueError("Block ID must match the selected page")
        if self.block_id is not None and self.region is not None:
            raise ValueError("Choose either a block ID or a region")
        if self.region is not None and (self.region[0] >= self.region[2]
                                        or self.region[1] >= self.region[3]):
            raise ValueError("Region needs increasing coordinates")
        return self


class TitleSearchArguments(StrictContract):
    title: NonBlank = Field(max_length=300)


class MetadataSearchArguments(TitleSearchArguments):
    limit: int = Field(default=5, strict=True, ge=1, le=5)


class ExtractDOIAction(ActionBase):
    action: Literal["extract_explicit_doi"]
    arguments: FinishArguments


class MetadataSearchAction(ActionBase):
    action: Literal["search_doi_by_metadata"]
    arguments: MetadataSearchArguments


class LibraryMCPArguments(StrictContract):
    server: Literal["zotero", "mendeley"]
    tool: NonBlank
    arguments: dict


class LibraryMCPAction(ActionBase):
    action: Literal["library_mcp"]
    arguments: LibraryMCPArguments


class AnalyzeAction(ActionBase):
    action: Literal["analyze_pdf"]
    arguments: AnalyzeArguments


class InspectAction(ActionBase):
    action: Literal["inspect_pdf_evidence"]
    arguments: InspectArguments


ToolActionVariant = Annotated[AnalyzeAction | InspectAction |
                              ExtractDOIAction | MetadataSearchAction | LibraryMCPAction |
                              CrossrefAction | FinishAction, Field(discriminator="action")]


class ToolAction(RootModel[ToolActionVariant]):
    """Step 5 tool proposal; separate from the unchanged LLM action contract."""


class CrossrefRecord(StrictContract):
    doi: DOIText
    apa_citation: NonBlank
    metadata: dict


class TitleSearchHit(StrictContract):
    doi: DOIText
    title: NonBlank


class TitleSearchResult(StrictContract):
    query: NonBlank
    hits: list[TitleSearchHit] = Field(max_length=5)


class DOIVerification(StrictContract):
    """Python DOI decision with reasons and source evidence."""

    candidate_doi: DOIText
    status: Literal["verified", "verified_external", "mismatched", "unresolved"]
    reasons: list[NonBlank]
    evidence: list[EvidenceReference] = Field(default_factory=list)
    method: Literal["pdf_doi", "external_metadata"] | None = None
    matched_fields: list[NonBlank] = Field(default_factory=list)
    conflicting_evidence: list[EvidenceReference] = Field(default_factory=list)

class InvestigationState(StrictContract):
    source_pdf: str

    pdf_evidence: PDFEvidence | None = None
    paper_identity: PaperIdentity | None = None

    ranked_dois: list[RankedDOI] = Field(default_factory=list)
    crossref_records: dict[str, CrossrefRecord] = Field(default_factory=dict)

    verifications: list[DOIVerification] = Field(default_factory=list)

    history: list[dict] = Field(default_factory=list)

    steps_used: int = 0
    max_steps: int = 8

class InvestigationResult(StrictContract):
    source_pdf: str

    status: Literal["verified", "verified_external", "no_doi", "unresolved", "blocked"]

    verified_doi: DOIText | None = None
    crossref_record: CrossrefRecord | None = None

    verification: DOIVerification | None = None

    unresolved_issues: list[str] = Field(default_factory=list)
    completion_reason: str | None = None
