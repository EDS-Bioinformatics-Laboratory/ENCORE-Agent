---
name: doi-investigation
description: Investigate and verify academic paper DOIs through PDF evidence, Crossref metadata, and available literature tools.
---

# DOI Investigation

## Goal
Identify the DOI belonging to the current PDF, verify its identity using reliable evidence, and avoid unnecessary investigation steps.

## Investigation Strategy

- Review the paper identity, full-PDF DOI inventory, candidate ranking, existing evidence, and remaining budgets before choosing an action.
- Treat ranked DOIs as candidates, not verified results. Compare their provenance and relevance before selecting one.
- Prefer existing evidence over repeated searches or PDF reads.
- Use the available tools adaptively. No fixed tool sequence is required.

## Tool Selection

- `analyze_pdf`: Read selected pages when additional detailed evidence is necessary. Prioritize informative pages within the remaining page budget.
- `inspect_pdf_evidence`: Examine specific blocks or regions of previously analyzed pages. Do not use it to access unread pages.
- `extract_explicit_doi`: Extract DOI occurrences from analyzed evidence when additional DOI details are needed. Avoid duplicating information already available in the full-PDF inventory.
- `search_doi_by_metadata`: Search for DOI candidates using the PDF-derived paper title when existing candidates are absent or uncertain.
- `crossref_lookup`: Retrieve publication metadata for selected DOI candidates and support verification.
- `library_mcp`: Use available read-only literature tools when they can resolve missing or conflicting information.
- `submit_paper_identity`: Submit or correct the paper identity using PDF-backed title, author, and available publication evidence.
- `finish`: End the investigation when verification succeeds or meaningful progress is no longer possible.

## Evidence and Verification

- Distinguish DOI discovery from DOI verification.
- Match Crossref records against independently extracted PDF evidence.
- Check the title, first author, and available publication year or journal.
- Distinguish the paper's own DOI from DOIs in references, supplementary material, or unrelated citations.
- A DOI supported by direct PDF evidence may be `verified`.
- A DOI supported by matching PDF identity and independent publication metadata may be `verified_external`, even when its own DOI is not directly confirmed in PDF evidence.
- Never assume a candidate is valid solely because it is highly ranked or returned by Crossref.
- Do not invent missing metadata or treat external metadata as PDF-derived evidence.

## Budget and Progress

- Use `remaining_decisions`, `remaining_pdf_pages`, and `allowed_actions` before selecting a tool.
- Full-PDF DOI discovery is separate from detailed page analysis. Do not reread pages simply to repeat the full-document scan.
- When additional PDF evidence is needed, consider informative locations, including the last page where publication details may appear. Choose pages based on evidence value and remaining budget; do not follow a fixed page order.
- Avoid repeated tool calls, unchanged identity submissions, and searches that provide no new evidence.
- Follow tool schemas and use only permitted argument values.

## Completion

- Finish when the verifier confirms `verified` or `verified_external`.
- If evidence is missing, conflicting, or insufficient, report the uncertainty rather than forcing verification.
- Do not continue investigating without a reasonable expectation of obtaining new evidence.
- Leave OA classification, RIS writing, and PDF filing to the Python post-processing pipeline.
