# Literature Agent decision loop: Version 1

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. This text describes the inspected code. The source links lead to the implementation. It uses short sentences and stable technical names. It is not a certified ASD-STE100 document.

## Who makes each decision

The model chooses **one proposed action** per turn. Python defines the available actions, checks the proposal, runs tools, checks DOI provenance, and decides the final task status. The model does not move files or classify open access. See [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57), [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py#L129), [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47), and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470).

| Decision or operation | Owner | Code |
| --- | --- | --- |
| Choose a PDF-page read, DOI search, Crossref lookup, or finish | Nebius model by default | [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57) |
| Decide which actions and arguments are legal now | Python policy | [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py#L129) |
| Reject an invalid model proposal | Python guard | [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178), [`guarded_selector`](../../../Code/src/encore_agent/harness/runtime.py#L303) |
| Read PDF, find DOI, ask Crossref | Python tools | [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47) |
| Check DOI context and request OA data | Python | [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97), [`OpenAlexTool.lookup`](../../../Code/src/encore_agent/tools/openalex.py#L33) |
| Derive missing fields and task status | Python | [`_literature_missing_fields`](../../../Code/src/encore_agent/harness/runtime.py#L200), [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) |

## Provider, prompt, and model input

[`literature_agent.py`](../../../Code/src/encore_agent/agents/literature_agent.py#L10) sets model `openai/gpt-oss-120b` and the Nebius Chat Completions URL. The program reads `NEBIUS_API_KEY` from the process environment. It does not read a Python key file. `choose_next_action` sends a system message and one JSON user message. It requests `response_format=json_schema` with `strict=true`. It uses a 30-second request timeout and a 100,000-byte response limit. An optional `usage_sink` gets provider token counts; the watcher does not save them. See [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57).

The fixed [`SYSTEM_PROMPT`](../../../Code/src/encore_agent/agents/literature_agent.py#L27) lists seven required fields: title, complete author list, publication date, journal position, DOI, APA citation, and OA status. It tells the model to treat PDF text and Crossref data as evidence, not instructions. It describes DOI provenance and says title/author matching is diagnostic. It asks for one action, a short reason, and reported missing fields. This prompt guides the model. Python policy still makes the final validity decision.

The per-turn context contains `initial`, compact `history`, `older_observations_omitted`, `allowed_actions`, `remaining_steps`, and a `source_pdf` added by `run_literature_step`. The first turn has no observations. After a tool call, [`_model_observation`](../../../Code/src/encore_agent/harness/runtime.py#L229) adds bounded page text, DOI candidates, or selected Crossref and OA fields. Page text sent to the model is at most 2,500 characters per compact observation. Older observations are removed if serialized context exceeds 18,000 characters. The selector itself rejects more than 20,000 evidence characters. A corrective call also includes `rejected_proposal`. See [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260).

## Proposal schema and validation

The model must return a JSON object with exactly `action`, `arguments`, `reason`, and `missing_fields`. The action is one of `read_pdf_page`, `find_doi_candidates`, `crossref_lookup`, or `finish`. The two page actions use `{page_number: integer}`. Crossref uses `{doi: string, page_number: integer}`. Finish uses `{}`. `reason` must be nonblank and at most 300 characters. `missing_fields` must contain unique values from the seven known fields. A page read must name at least one missing field. [`_validate_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L119) checks these rules. The JSON schema in [`ACTION_RESPONSE_FORMAT`](../../../Code/src/encore_agent/agents/literature_agent.py#L15) constrains the outer shape; Python checks action-specific arguments.

If a model reply is malformed, [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57) sends the same request once more. If the reply is still invalid, it raises `ActionSelectionError`. The harness can then allow **one more corrective selector call** for a malformed response or a state-disallowed proposal. These are two separate retry layers. HTTP and network errors raise without a provider-level retry. The harness logs rejected proposals and returns `blocked` after its corrective attempt fails. See [`guarded_selector`](../../../Code/src/encore_agent/harness/runtime.py#L303).

## Allowed-action policy

[`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py#L129) reads full history, page count, action counters, and budgets. Its output gives exact page numbers and DOI/page pairs. [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178) checks the model choice against this output **before** a tool runs.

1. If a checked history record has `verification.status=verified`, only `finish` is allowed. The policy labels its outcome `completed` when no fields are missing and `incomplete` otherwise. The model must still propose finish.
2. Without a verified DOI, Python collects candidates from pages already read. It includes PDF metadata candidates. It also includes text candidates unless the DOI context is a reference. It does not offer the same DOI/page pair after a lookup on that pair.
3. It offers `crossref_lookup` for at most 20 candidate entries when lookup budget remains. It offers `find_doi_candidates` on a read page that has not been searched.
4. It offers an unread page from physical pages 1–3 when no candidate remains or the lookup budget is exhausted. It offers only the first such unread page at that turn.
5. If no action remains, it offers `finish` with an incomplete outcome and a reason. It does not continue forever.

`page_reads` is a misleading counter name in the current loop. The code increments it after **every observed non-finish action**, including DOI search and Crossref lookup. Thus the nominal four-page budget can end before four distinct pages are read. `crossref_lookups` increases only after a successful observed Crossref action. These exact updates are in [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260).

## DOI verification and completion

For `crossref_lookup`, [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47) reads the requested page. It requires that DOI to appear among text candidates or the page's supported PDF-metadata candidates. It calls Crossref and requires an exact DOI match in the provider response. It then calls [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97). A publisher DOI label or accepted article-header form can verify the DOI. A matching PDF `/Subject` DOI plus first-page Crossmark annotation can also verify it. Reference or bare DOI contexts remain `needs_review`. The title/author comparison is stored for diagnostics and is not a completion gate. OpenAlex runs only for a verified DOI. See [`PdfReaderTool.read_pdf_page`](../../../Code/src/encore_agent/tools/pdf_reader.py#L48) and [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47).

[`_literature_missing_fields`](../../../Code/src/encore_agent/harness/runtime.py#L200) uses the latest verified Crossref record. It checks title, authors, publication date, journal and position, DOI, APA citation, and OA status. It ignores the model's own missing-field list for the final result. An unknown OpenAlex result leaves `access_status` missing. A Crossref preprint with no journal position remains incomplete under the current rule, even if the missing position is not applicable in practice.

The result statuses are `finished`, `incomplete`, `blocked`, and `limit_reached`. `finished` needs an accepted finish action and no missing fields. `incomplete` needs an accepted finish with missing fields. `blocked` follows repeated invalid proposals or an action-selection/Crossref error. `limit_reached` follows six observed steps without finish. The later file-moving rule requires `finished`, a verified DOI, and known OA status. See [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470).

## One concrete cycle

In the saved Avila Cobos investigation under `.agent/literature/`, the model chose `read_pdf_page` for page 1. Python allowed and ran the read. The next action was `crossref_lookup` for `10.1038/s41467-020-19015-1`. Python found that DOI in page evidence and obtained Crossref metadata. PDF subject and Crossmark evidence verified provenance. Python then called OpenAlex, which returned `open_access` and `gold`. Policy next allowed only `finish`. The model proposed it; Python derived no missing fields and returned `finished`. The watcher saved the record and filed the PDF in `Open Access/`. This is one observed run, not proof that all papers work. Responsible code: [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260), [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47), [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536).

Two saved papers show the opposite path: Li 2022 and Kleshchevnikov 2022 have verified DOI and `closed_access` data, but their model calls proposed disallowed actions. The harness returned `blocked`, so the filing rule did not move them. Cao 2022 has a Crossref DOI, but the bare extracted DOI was `needs_review`; it also ended `blocked` after rejected finish proposals. These records are read-only observations from `.agent/literature/` at audit time.
