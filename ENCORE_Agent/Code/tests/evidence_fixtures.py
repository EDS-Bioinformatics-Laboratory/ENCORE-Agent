def example_evidence():
    """Match the dictionary returned by PdfReaderTool.read_pdf_evidence()."""
    return {
        "path": "Literature/example.pdf", "page_count": 2,
        "pdf_info": {"/Title": "Example"},
        "xmp": {"raw_xml": None, "raw_xml_base64": None, "fields": []},
        "pages": [{"page_number": 1, "text": "DOI: 10.1234/example",
                   "status": "ok", "width": 612.0, "height": 792.0,
                   "block_ids": ["p1-b0001"]}],
        "blocks": [{"id": "p1-b0001", "page_number": 1,
                    "text": "DOI: 10.1234/example", "anchor": [50.0, 700.0],
                    "bbox": [50.0, 700.0, 160.0, 712.0],
                    "bbox_kind": "estimated_from_text_anchor",
                    "font": {"base_font": "Helvetica", "size_points_estimate": 12.0}}],
        "doi_occurrences": [{"doi": "10.1234/example", "original_text": "10.1234/example",
                             "source": "page_text", "page_number": 1,
                             "block_id": "p1-b0001", "anchor": [50.0, 700.0],
                             "anchor_kind": "estimated_within_block",
                             "bbox": [50.0, 700.0, 160.0, 712.0],
                             "bbox_kind": "estimated_from_text_anchor", "field": None,
                             "surrounding_text": "DOI: 10.1234/example",
                             "context_indicators": {
                                 "reference_heading_before": False,
                                 "citation_like_block": False, "uncertain": True}}],
        "coordinate_system": "PDF points, origin at bottom left",
    }