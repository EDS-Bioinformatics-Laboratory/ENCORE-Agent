# Literature data contracts (Step 3)

The models in `src/encore_agent/harness/contracts.py` validate the *shape* of
literature evidence and proposed decisions. They do not establish that a DOI
belongs to a paper, that a title is correct, or that an action is allowed in
the current investigation state. The existing harness still makes those
checks. Step 3 does not connect these models to the agent loop.

| Contract | Intended producer and use |
| --- | --- |
| `PDFEvidence` | Internal Python output from `PdfReaderTool.read_pdf_evidence()`; contains PDF Info, XMP, selected pages, text blocks, and DOI occurrences. |
| `DOICandidate` | Internal Python representation of one DOI occurrence. It is not a verified paper DOI. |
| `RankedDOI` | Internal Python ranking result from `rank_doi_candidates(...)`: one normalized DOI, its rank, score, factors, warnings, and every original occurrence. |
| `EvidenceReference` | Shared pointer to an Info/XMP field, a stable text block ID such as `p1-b0001`, or a page annotation. |
| `PaperIdentity` | Intended future LLM structured output for title and authors with evidence references. Unknown values are `null`. |
| `AgentAction` | Intended future LLM structured output. A discriminated union enforces action-specific arguments. The runtime must still check allowed actions. |
| `DOIComparison` | Intended future LLM structured output for an optional identity assessment. Its assessment is not DOI verification. |
| `DOIVerification` | Internal Python evidence decision, with status, reasons, and PDF references. |
| `InvestigationResult` | Internal Python summary of identity status, DOI, evidence, unresolved issues, and completion reason. It does not replace the persisted Literature Record. |
| `ToolAction` | Step 5 structured-tool proposal. Its discriminated union covers `analyze_pdf`, `inspect_pdf_evidence`, `crossref_lookup`, `search_crossref_by_title`, and `finish`. It is not connected to the current LLM selector. |
| `CrossrefRecord`, `TitleSearchResult` | Internal validation for DOI lookup and bounded title-search tool responses. Search hits are candidates only. |

All models support `model_validate(...)`, `model_dump_json()`, and
`model_json_schema()`. `AgentAction.model_validate(...)` accepts the current
action response shape (`action`, `arguments`, `reason`, `missing_fields`) and
rejects extra or malformed arguments. `PDFEvidence.model_validate(...)`
accepts the current structured PDF reader dictionary. Existing saved
investigation records keep their current format; no migration is required.

The block ID format identifies a block within one extraction result. It is not
a permanent reference across PDF edits or different extraction settings.

`rank_doi_candidates(...)` in `tools/doi_ranking.py` validates structured PDF
evidence, groups occurrences by normalized DOI, and sorts groups by their best
local evidence. It rewards explicit DOI metadata fields, first-page article
context, standalone DOI URLs, upper-page coordinates, and corroboration across
source types. It penalizes reference, citation, supplementary, and later-page
context. Each factor names its point contribution. A metadata conflict is
reported as a warning; the ranking does not resolve it. Scores are relative
priorities, **not probabilities or verification decisions**. Extracted block
coordinates are estimates, so position is supporting evidence only.

Step 5 adds `get_allowed_tool_actions(state)` and
`execute_literature_tool(root, pdf_path, state, proposal)` in `harness/runtime.py`.
The caller supplies the project-relative PDF path; actions cannot supply or
change it. The executor validates the action, checks state-dependent choices
and budgets, runs one tool, validates its output, and returns the observation
with a new state dictionary. It reads only through `ProjectAccess` and logs
under `.agent/`. A DOI lookup is allowed only for an occurrence in the
structured PDF evidence; cached ranking alone cannot authorize it. Crossref
title-search hits do not establish PDF identity. `finish` produces an
incomplete result until a later phase connects verified identity and
completion policy. The existing four-action LLM loop is unchanged.

Step 6 adds `run_structured_literature_investigation(...)`. It uses the same
Nebius endpoint, key environment variable, and GPT-OSS model as the legacy
selector. Its JSON Schema response wrapper names a decision kind; Pydantic
validates the nested tool action, `PaperIdentity`, or `DOIComparison`. Python
also checks that cited block IDs exist and that a compared DOI has a prior
Crossref lookup. Those checks do not prove the title, authors, or DOI match.
The loop permits one corrective proposal after a rejected action and caps the
investigation at eight decisions. It saves an audit record under
`.agent/literature/structured-*.json`.

The CLI exposes `investigate-structured PROJECT PDF` and
`watch-literature PROJECT --structured`. The structured watcher uses the
existing PDF event detector. The agent-managed `Paper_Metadata.md` layout is
unchanged and displays Unknown for this trial; the structured result does not
trigger PDF filing.

Step 7 adds `verify_doi_evidence(...)` in `tools/doi_verification.py`. It
requires a Crossref DOI match, a traceable PDF occurrence in likely article
context, existing cited blocks, PDF text that supports the extracted title
and author surnames, and compatible Crossref title and author metadata. It
does not require a literal `DOI:` label. Multiple explicit metadata DOIs,
reference-only occurrences, inconsistent metadata, or LLM-reported conflicts
leave the candidate unresolved. Tolerant text comparison can still miss unusual
name or title layouts; verified results remain subject to researcher review.

The structured runtime now records `verified`, `unresolved`, or
`technical_failure` in `outcome`, with reasons, verifications, rejected
proposals, action-attempt counts, and proposal hashes in the same `.agent/`
record. It saves progress before and after actions, limits repeated calls, and
detects repeated no-progress proposals. It permits another PDF DOI candidate
or one title search when useful, and permits unresolved completion when the
evidence cannot establish identity. This does not change the legacy OA lookup,
filing rules, or Markdown renderer.
