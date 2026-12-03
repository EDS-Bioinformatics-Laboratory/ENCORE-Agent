"""An agent-selectable page reader, not a sequential processing workflow.

Reads bounded PDF bytes locally and extracts only the requested page's text.
Input and output limits are not an OS sandbox or a parser CPU/memory limit:
compressed PDF streams can expand substantially during parsing. Use trusted
local PDFs until process isolation is added. No OCR or password handling yet.
"""

from io import BytesIO
import base64
import math
import re
import zlib
from typing import Literal, TypedDict
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from encore_agent.tools.project_files import ProjectFiles
from encore_agent.tools.paper_metadata import DOI_PATTERN, find_doi_candidates
from encore_agent.harness.contracts import DOICandidate, PDFEvidence


def extract_explicit_doi(evidence: dict) -> list[dict]:
    """Group extracted DOI occurrences without reading the PDF again."""
    pdf = PDFEvidence.model_validate(evidence)
    occurrences = list(pdf.doi_occurrences)
    # A line break immediately after the DOI separator cannot be part of a DOI.
    # Keep the original block text and mark the reconstructed candidate uncertain.
    prior_by_page = {}
    for block in pdf.blocks:
        prior = prior_by_page.get(block.page_number, "")
        for match in re.finditer(r"(?i)10\.[0-9]{4,9}/[ \t]*\r?\n[ \t]*[^\s<>\"'{}]+", block.text):
            raw = match.group()
            normalized = re.sub(r"[ \t]*\r?\n[ \t]*", "", raw)
            found = find_doi_candidates(block.page_number, normalized)
            if not found:
                continue
            occurrences.append(DOICandidate.model_validate({
                "doi": found[0]["doi"], "original_text": raw,
                "source": "page_text", "page_number": block.page_number,
                "block_id": block.id, "anchor": block.anchor,
                "anchor_kind": "estimated_within_block", "bbox": block.bbox,
                "bbox_kind": "estimated_from_text_anchor",
                "surrounding_text": block.text,
                "context_indicators": {
                    "reference_heading_before": bool(re.search(
                        r"(?im)^\s*(?:references|bibliography)\s*$", prior + block.text[:match.start()])),
                    "citation_like_block": bool(re.match(r"\s*(?:\[\d+\]|\d+\.)\s+[A-Z]", block.text)),
                    "uncertain": True},
            }))
        prior_by_page[block.page_number] = prior + block.text
    grouped = {}
    for item in occurrences:
        grouped.setdefault(item.doi, []).append(item.model_dump())
    return [{"doi": doi, "occurrences": items} for doi, items in grouped.items()]


class PdfPage(TypedDict):
    path: str
    page_number: int
    page_count: int
    text: str
    normalized_text: str
    status: Literal["ok", "no_text"]
    metadata_doi_candidates: list[dict]


class PdfPageError(ValueError):
    """A predictable tool error; code can be exposed to the future agent."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class PdfReaderTool:
    def __init__(self, files: ProjectFiles, *, max_bytes: int = 30_000_000,
                 max_text_chars: int = 100_000):
        for value in (max_bytes, max_text_chars):
            if type(value) is not int or value <= 0:
                raise ValueError("PDF read limits must be positive integers")
        self.files = files
        self.max_bytes = max_bytes
        self.max_text_chars = max_text_chars

    def read_pdf_page(self, path: str, page_number: int) -> PdfPage:
        """Read a 1-based physical page chosen by the caller; never auto-advance.

        File access errors retain ProjectFiles' exception types. PDF-specific
        failures use PdfPageError. no_text means no extractable text, which can
        mean a blank or image-only page; it does not prove that OCR is needed.
        """
        reader = None
        try:
            if type(page_number) is not int or page_number < 1:
                raise PdfPageError("invalid_page", "page_number must be an integer starting at 1")
            data = self.files.read_bytes(path, self.max_bytes)
            if not data.startswith(b"%PDF-"):
                raise PdfPageError("invalid_pdf", "File does not start with a PDF header")
            try:
                reader = PdfReader(BytesIO(data))
                if reader.is_encrypted:
                    raise PdfPageError("encrypted_pdf", "Encrypted PDFs are not supported yet")
                count = len(reader.pages)
                if page_number > count:
                    raise PdfPageError("page_out_of_range", f"Requested page {page_number}; PDF has {count} pages")
                # Layout mode uses glyph positions to recover spaces that the
                # PDF's text stream may omit between words.
                text = reader.pages[page_number - 1].extract_text(extraction_mode="layout") or ""
                metadata_candidates = []
                if page_number == 1:
                    subject = str((reader.metadata or {}).get("/Subject") or "")[:1000]
                    subject_dois = {item["doi"].casefold(): item["doi"]
                                    for item in find_doi_candidates(1, subject)}
                    for reference in reader.pages[0].get("/Annots") or []:
                        try:
                            annotation = reference.get_object()
                            action = annotation.get("/A")
                            uri = str(action.get("/URI") or "")[:2000] if action else ""
                        except (AttributeError, KeyError, TypeError, ValueError, PyPdfError):
                            continue
                        parsed = urlparse(uri)
                        if parsed.hostname != "crossmark.crossref.org" or parsed.path != "/dialog/":
                            continue
                        for doi in parse_qs(parsed.query).get("doi", []):
                            if len(metadata_candidates) < 5 and doi.casefold() in subject_dois and not any(
                                item["doi"].casefold() == doi.casefold() for item in metadata_candidates
                            ):
                                metadata_candidates.append({"doi": subject_dois[doi.casefold()],
                                                            "page": 1, "source": "pdf_subject_and_crossmark"})
            except PdfPageError:
                raise
            except (PyPdfError, ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
                raise PdfPageError("unreadable_pdf", "PDF could not be parsed or its page text extracted") from exc
            if len(text) > self.max_text_chars:
                raise PdfPageError("text_limit", "Page text exceeds the configured character limit; no text was truncated")
            # Keep the original extraction for review; send compact lines to
            # models and use them for whitespace-tolerant evidence checks.
            normalized_text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
            result: PdfPage = {"path": path, "page_number": page_number, "page_count": count,
                               "text": text, "normalized_text": normalized_text,
                               "status": "ok" if normalized_text else "no_text",
                               "metadata_doi_candidates": metadata_candidates}
            self.files.log.record("pdf_page_read", path=path, page_number=page_number,
                                  page_count=count, characters=len(text), status=result["status"])
            return result
        except (OSError, ValueError) as exc:
            self.files.log.record("pdf_page_error", path=str(path), page_number=page_number,
                                  code=getattr(exc, "code", "file_access_error"))
            raise
        finally:
            if reader is not None:
                reader.close()

    def read_pdf_evidence(self, path: str, page_numbers: tuple[int, ...] = (1,),
                          *, max_pages: int = 3, max_blocks: int = 5000,
                          max_xmp_bytes: int = 256_000, require_first_page: bool = True,
                          scan_all_dois: bool = False) -> dict:
        """Return source-backed PDF evidence without deciding title or authors.

        Coordinates use PDF points from the page's bottom-left origin. Text
        anchors come from pypdf's matrices; bounding boxes are estimates.
        """
        if (not isinstance(page_numbers, tuple) or not page_numbers
                or any(type(number) is not int or number < 1 for number in page_numbers)
                or len(set(page_numbers)) != len(page_numbers)
                or (require_first_page and 1 not in page_numbers)
                or type(require_first_page) is not bool or type(max_pages) is not int or max_pages < 1
                or len(page_numbers) > max_pages or type(max_blocks) is not int or max_blocks < 1
                or type(max_xmp_bytes) is not int or max_xmp_bytes < 1):
            raise PdfPageError("invalid_request", "Request page 1 and at most max_pages distinct positive pages")

        reader = None
        try:
            data = self.files.read_bytes(path, self.max_bytes)
            if not data.startswith(b"%PDF-"):
                raise PdfPageError("invalid_pdf", "File does not start with a PDF header")
            try:
                reader = PdfReader(BytesIO(data))
                if reader.is_encrypted:
                    raise PdfPageError("encrypted_pdf", "Encrypted PDFs are not supported yet")
                count = len(reader.pages)
                if scan_all_dois and count > 500:
                    raise PdfPageError("page_limit", "Full DOI scan exceeds 500 pages")
                if max(page_numbers) > count:
                    raise PdfPageError("page_out_of_range", f"PDF has {count} pages")

                info = {}
                for key, value in (reader.metadata or {}).items():
                    value_text = str(value)
                    if len(value_text) > 10_000:
                        raise PdfPageError("metadata_limit", "PDF Info value exceeds the limit")
                    info[str(key)] = value_text
                if sum(len(key) + len(value) for key, value in info.items()) > max_xmp_bytes:
                    raise PdfPageError("metadata_limit", "PDF Info exceeds the limit")

                xmp_raw = None
                xmp_fields = []
                xmp_object = reader.trailer["/Root"].get("/Metadata")
                if xmp_object is not None:
                    stream = xmp_object.get_object()
                    if int(stream.get("/Length", 0)) > max_xmp_bytes:
                        raise PdfPageError("metadata_limit", "XMP stream exceeds the limit")
                    filters = stream.get("/Filter")
                    if filters is None:
                        xmp_raw = stream.get_data()
                    elif str(filters) == "/FlateDecode":
                        # Bound decompression. pypdf's get_data() has no output limit.
                        compressed = stream._data
                        if len(compressed) > max_xmp_bytes:
                            raise PdfPageError("metadata_limit", "Compressed XMP exceeds the limit")
                        params = stream.get("/DecodeParms")
                        if params and int(params.get("/Predictor", 1)) != 1:
                            raise PdfPageError("unsupported_xmp_filter", "XMP predictor is not supported")
                        inflater = zlib.decompressobj()
                        xmp_raw = inflater.decompress(compressed, max_xmp_bytes + 1)
                        if not inflater.eof or inflater.unconsumed_tail:
                            raise PdfPageError("metadata_limit", "Decoded XMP exceeds the limit")
                    else:
                        raise PdfPageError("unsupported_xmp_filter", "XMP filter is not supported")
                    if len(xmp_raw) > max_xmp_bytes:
                        raise PdfPageError("metadata_limit", "Decoded XMP exceeds the limit")
                    try:
                        root = ElementTree.fromstring(xmp_raw)
                    except ElementTree.ParseError:
                        root = None
                    if root is not None:
                        for element in root.iter():
                            if element.text and element.text.strip():
                                xmp_fields.append({"field": element.tag, "text": element.text})
                            for key, value in element.attrib.items():
                                xmp_fields.append({"field": f"{element.tag}@{key}", "text": value})

                blocks = []
                pages = []
                occurrences = []
                inventory = []

                def add_occurrences(source: str, text: str, *, page: int | None = None,
                                    block: dict | None = None, field: str | None = None,
                                    prior_text: str = "", annotation_bbox: list[float] | None = None) -> None:
                    search_text = text
                    if source == "page_annotation":
                        parsed = urlparse(text)
                        host = (parsed.hostname or "").lower()
                        if host in ("doi.org", "dx.doi.org"):
                            search_text = parsed.path.lstrip("/")
                        elif host == "crossmark.crossref.org" and parsed.path == "/dialog/":
                            values = parse_qs(parsed.query).get("doi", [])
                            search_text = values[0] if len(values) == 1 else ""
                        else:
                            search_text = parsed.path
                    for match in DOI_PATTERN.finditer(search_text):
                        doi = match.group().rstrip(".,;:")
                        while doi.endswith(")") and doi.count(")") > doi.count("("):
                            doi = doi[:-1]
                        while doi.endswith("]") and doi.count("]") > doi.count("["):
                            doi = doi[:-1]
                        if not doi.split("/", 1)[1]:
                            continue
                        start = match.start()
                        prefix = re.search(r"(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)$",
                                           text[max(0, start - 40):start], re.I)
                        matched_start = start - (len(prefix.group()) if prefix else 0)
                        original = search_text[matched_start:start + len(doi)]
                        surrounding = (text if source == "page_annotation" else
                                       text[max(0, matched_start - 80):min(len(text), match.end() + 80)])
                        reference = bool(re.search(r"(?im)^\s*(?:references|bibliography)\s*$",
                                                   prior_text + text[:start]))
                        citation = bool(re.match(r"\s*(?:\[\d+\]|\d+\.)\s+[A-Z]", text))
                        indicators = {"reference_heading_before": reference,
                                      "citation_like_block": citation,
                                      "uncertain": not (reference or citation)}
                        bbox = None
                        anchor = None
                        if block is not None:
                            # pypdf gives the block origin, not per-glyph boxes.
                            # Keep the exact block anchor and mark DOI coordinates estimated.
                            char_width = block["font"]["size_points_estimate"] * 0.5
                            offset = char_width * matched_start
                            anchor = [block["anchor"][0] + offset, block["anchor"][1]]
                            bbox = [anchor[0], anchor[1],
                                    anchor[0] + char_width * len(original),
                                    anchor[1] + block["font"]["size_points_estimate"]]
                        elif annotation_bbox is not None:
                            bbox = annotation_bbox
                        occurrence = {"doi": doi.casefold(), "original_text": original,
                                            "page_number": page, "block_id": block["id"] if block else None,
                                            "anchor": anchor,
                                            "anchor_kind": "estimated_within_block" if block else None,
                                            "bbox": bbox,
                                            "bbox_kind": ("estimated_from_text_anchor" if block else
                                                          "annotation_rectangle" if annotation_bbox else None),
                                            "source": source, "field": field,
                                            "surrounding_text": surrounding,
                                            "context_indicators": indicators}
                        occurrences.append(occurrence)
                        if scan_all_dois and len(doi) <= 255:
                            inventory.append({key: occurrence[key] for key in (
                                "doi", "page_number", "block_id", "source", "field", "context_indicators")})
                            inventory[-1]["surrounding_text"] = surrounding[:200]
                            if len(inventory) > 2000:
                                raise PdfPageError("doi_limit", "Full DOI scan exceeds 2000 occurrences")

                for key, value in info.items():
                    add_occurrences("pdf_info", value, field=key)
                for item in xmp_fields:
                    add_occurrences("xmp", item["text"], field=item["field"])

                for page_number in (range(1, count + 1) if scan_all_dois else page_numbers):
                    occurrence_start = len(occurrences)
                    page = reader.pages[page_number - 1]
                    page_blocks = []
                    page_chars = 0
                    prior_chunks = []

                    def visit(text, cm, tm, font, font_size):
                        nonlocal page_chars
                        if not text or not text.strip():
                            return
                        page_chars += len(text)
                        if page_chars > self.max_text_chars:
                            raise PdfPageError("text_limit", "Page text exceeds the limit")
                        if len(page_blocks) >= max_blocks:
                            raise PdfPageError("block_limit", "Page has too many text blocks")
                        # Multiply the text origin by the current transformation matrix.
                        x = float(tm[4] * cm[0] + tm[5] * cm[2] + cm[4])
                        y = float(tm[4] * cm[1] + tm[5] * cm[3] + cm[5])
                        if not (math.isfinite(x) and math.isfinite(y)):
                            raise PdfPageError("unreadable_pdf", "Invalid text coordinates")
                        scale = math.hypot(tm[0] * cm[0] + tm[1] * cm[2],
                                           tm[0] * cm[1] + tm[1] * cm[3])
                        size = abs(float(font_size) * scale)
                        width = size * 0.5 * len(text.rstrip("\r\n"))
                        block = {"id": f"p{page_number}-b{len(page_blocks) + 1:04d}",
                                 "page_number": page_number, "text": text,
                                 "anchor": [x, y], "bbox": [x, y, x + width, y + size],
                                 "bbox_kind": "estimated_from_text_anchor",
                                 "font": {"base_font": str(font.get("/BaseFont")) if font else None,
                                          "size_points_estimate": size}}
                        page_blocks.append(block)
                        add_occurrences("page_text", text, page=page_number, block=block,
                                        prior_text="".join(prior_chunks))
                        prior_chunks.append(text)

                    text = page.extract_text(extraction_mode="plain", visitor_text=visit) or ""
                    if len(text) > self.max_text_chars:
                        raise PdfPageError("text_limit", "Page text exceeds the limit")
                    for reference in (page.get("/Annots") or [])[:100]:
                        try:
                            annotation = reference.get_object()
                            action = annotation.get("/A")
                            uri = str(action.get("/URI") or "")[:2000] if action else ""
                            rect = annotation.get("/Rect")
                            rectangle = [float(value) for value in rect] if rect and len(rect) == 4 else None
                        except (AttributeError, KeyError, TypeError, ValueError, PyPdfError):
                            continue
                        if uri:
                            add_occurrences("page_annotation", uri, page=page_number,
                                            annotation_bbox=rectangle)
                    if page_number not in page_numbers:
                        del occurrences[occurrence_start:]
                        continue
                    blocks.extend(page_blocks)
                    pages.append({"page_number": page_number, "text": text,
                                  "status": "ok" if text.strip() else "no_text",
                                  "width": float(page.mediabox.width),
                                  "height": float(page.mediabox.height),
                                  "block_ids": [block["id"] for block in page_blocks]})
            except PdfPageError:
                raise
            except (PyPdfError, ValueError, TypeError, KeyError, IndexError, RecursionError, zlib.error) as exc:
                raise PdfPageError("unreadable_pdf", "PDF evidence could not be extracted") from exc

            result = {"path": path, "page_count": count, "pages": pages,
                      "blocks": blocks, "doi_occurrences": occurrences,
                      "pdf_info": info,
                      "xmp": {"raw_xml": xmp_raw.decode("utf-8", errors="replace") if xmp_raw is not None else None,
                              "raw_xml_base64": base64.b64encode(xmp_raw).decode("ascii") if xmp_raw is not None else None,
                              "fields": xmp_fields},
                      "coordinate_system": "PDF points, origin at bottom left"}
            if scan_all_dois:
                result["doi_inventory"] = inventory
            self.files.log.record("pdf_evidence_read", path=path, pages=list(page_numbers),
                                  blocks=len(blocks), doi_occurrences=len(occurrences))
            return result
        except (OSError, ValueError) as exc:
            self.files.log.record("pdf_evidence_error", path=str(path),
                                  code=getattr(exc, "code", "file_access_error"))
            raise
        finally:
            if reader is not None:
                reader.close()
