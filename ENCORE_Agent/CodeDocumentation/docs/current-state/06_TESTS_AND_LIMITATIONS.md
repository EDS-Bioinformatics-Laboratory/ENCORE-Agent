# Tests and limitations: Version 1

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. This review separates tested code, saved observations, and possible risks. It does not treat a unit test as proof of real-paper accuracy.

## Test result and scope

The read-only audit ran `.venv\Scripts\python.exe -m unittest discover -s tests -q`. The result was **92 tests run; 2 skipped; no test failures**. The first sandboxed run failed because Windows denied access to temporary test folders. A rerun outside that sandbox passed. Unit tests used temporary project folders, generated PDFs, injected model replies, and mocked HTTP responses. The audit made no live Nebius, Crossref, or OpenAlex request. See [`tests/`](../../../Code/tests), especially the files below.

| Test file | What it checks | What it does not establish |
| --- | --- | --- |
| [`test_foundation.py`](../../../Code/tests/test_foundation.py) | Folder boundary, scanner, storage, logging, CLI, monitor event dispatch, duplicate prevention, copy stability, restart state, filing, collision handling, Ctrl+C | Reliability on a real network or unattended long-running process |
| [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py) | Generated PDF page reads, DOI provenance, policy rejection, budgets, Crossref/OpenAlex connection, end-to-end filing with mocks | OCR, broad publisher layouts, or scientific correctness of a real article |
| [`test_paper_import.py`](../../../Code/tests/test_paper_import.py) | Metadata draft validation, DOI candidate rules, comparison, Markdown and Vancouver formatting | Jev judgment or full author-list quality in real PDFs |
| [`test_literature_agent.py`](../../../Code/tests/test_literature_agent.py) | Model request shape, action schema checks, malformed-reply retry, baseline choices using mocks | Live Nebius compliance or action quality |
| [`test_crossref.py`](../../../Code/tests/test_crossref.py) | DOI validation, APA and metadata parsing, mocked HTTP and network failures | Live Crossref availability or deposited-data accuracy |
| [`test_openalex.py`](../../../Code/tests/test_openalex.py) | OA mapping, unknown fallback, URL selection, mocked failures | Live OpenAlex coverage or access rights outside OpenAlex |

The two skipped cases are symbolic-link tests that Windows did not permit in that test environment. The tests did not use the four filenames in [`literature_cases.json`](../../../Code/tests/literature_cases.json) during the offline suite. `manual_compare_literature.py` (no longer present) is a separate live integration runner. Its dataset names differ from the current saved `SamplePapers` records. It was not run in this audit.

## Observed saved behavior

These examples come from `.agent/literature/<sha256>.json` records and the agent-owned [sample index](../../../../../SamplePapers/Paper_Metadata.md) at audit time. They are observations from a small local trial.

| Paper | Saved result | What the record shows |
| --- | --- | --- |
| Avila Cobos 2020 | `finished`; filed in `Open Access/` | DOI verified by PDF subject and Crossmark. OpenAlex returned `open_access`, `gold`. |
| Li 2023 | `finished`; filed in `Open Access/` | DOI verified from publisher metadata. OpenAlex returned `open_access`, `gold`. |
| Li 2022 | `blocked`, `action_not_allowed` | DOI verified and OpenAlex returned `closed_access`. Rejected model action prevented `finished` and filing. |
| Kleshchevnikov 2022 | `blocked`, `action_not_allowed` | DOI verified and OpenAlex returned `closed_access`. Rejected model action prevented filing. |
| Cao 2022 | `blocked`, `action_not_allowed` | Crossref resolved its DOI, but the extracted bare DOI context was `ambiguous`; verification remained `needs_review`. |
| Chen 2022 bioRxiv | `incomplete` | DOI verified. Journal position and OpenAlex access status were unknown. |
| Kleshchevnikov supplement | `blocked`, `action_not_allowed` | No DOI was verified. The agent did not invent a parent-paper DOI. |

The sample index can show a verified paper's Crossref fields even when the overall task is blocked. [`_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L407) looks for a verified DOI in history. [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470) additionally requires `status=finished`. This is why some closed-access papers have citations but remain in the intake folder.

## Current budgets and response handling

[`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) defaults to six observed steps, four nominal page reads, and two Crossref lookups. Initial evidence is limited to 4,000 serialized characters. Full model context is compacted below 18,000 characters. The selector rejects more than 20,000 evidence characters. The model receives at most 2,500 page-text characters per compact observation. It gets at most 10 compact DOI candidates or authors. These limits reduce token use but can hide later page evidence. [`_model_observation`](../../../Code/src/encore_agent/harness/runtime.py#L229) implements the compaction.

The `page_reads` counter grows after any observed non-finish action, including a DOI search and Crossref lookup. Therefore, the effective number of distinct pages can be less than four. The model selector can retry one malformed reply. The harness can request one corrective action after an invalid proposal. Both retries are bounded. See [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57) and [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260).

## Failure behavior by trigger

| Trigger | Current code behavior | Source |
| --- | --- | --- |
| PDF has no DOI | The policy can read/search front matter and then allow incomplete finish. The model can still make invalid choices and cause `blocked`. | [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py#L129), [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) |
| DOI occurs in a reference | Provenance is `needs_review`; Python does not accept it as the paper DOI. | [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97) |
| DOI is bare or context is ambiguous | Provenance stays `needs_review`, even after Crossref resolves it. The Cao trial shows this. | [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97) |
| PDF is large, encrypted, corrupt, or still copying | The page reader raises a coded error or the monitor logs that the file is not ready. The monitor does not save a successful investigation. | [`PdfReaderTool.read_pdf_page`](../../../Code/src/encore_agent/tools/pdf_reader.py#L48), [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| Crossref fails | The tool raises `CrossrefError`. The harness returns `blocked` for that investigation. | [`CrossrefTool.lookup`](../../../Code/src/encore_agent/tools/crossref.py#L65), [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) |
| OpenAlex fails or has no OA data | The OA tool returns `unknown`; `access_status` remains missing and the PDF is not filed. | [`OpenAlexTool.lookup`](../../../Code/src/encore_agent/tools/openalex.py#L33), [`_literature_missing_fields`](../../../Code/src/encore_agent/harness/runtime.py#L200) |
| Model proposes invalid action | Python logs the rejection and allows at most one corrective selector call. Another invalid proposal returns `blocked`. | [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178), [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) |
| Watcher restarts | Saved SHA-256 records prevent repeat investigation. Existing files at first start are inventoried and ignored. | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| Processed PDF is deleted | The Literature monitor does not remove its saved record or Markdown section. The separate `watch-pdfs` tool can report missing PDFs. | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536), [`watch_pdfs`](../../../Code/src/encore_agent/harness/runtime.py#L367) |

## Limits that are observed, and risks that are not yet demonstrated

**Observed problems.** Saved trials show false DOI ambiguity for Cao, blocked finish behavior for two verified closed-access papers, and incomplete preprint metadata. The root [README](../../../../../README.md) describes an earlier milestone. The manual dataset has stale file names. These facts can be checked in current code and saved records.

**Implementation limits.** PDF reading has no OCR and no page-coordinate provenance check. The Literature Agent cannot link a supplement to its parent paper. Crossref and OpenAlex requests have timeouts and size limits but no local cache. The watcher does not delete index entries for missing PDFs. It is a foreground PowerShell process, not an application service. No Jev, Laya, RAG, dashboard, or Experiment Agent reasoning loop is implemented. See [`pdf_reader.py`](../../../Code/src/encore_agent/tools/pdf_reader.py), [`runtime.py`](../../../Code/src/encore_agent/harness/runtime.py), and [`experiment_agent.py`](../../../Code/src/encore_agent/agents/experiment_agent.py).

**Possible risks, not established failures.** Concurrent processes could race while they update the same JSON, Markdown, or PDF path. A hostile file replacement could bypass an application-level path check. Large compressed PDF streams can use more memory than the input-byte limit. Long unattended runs can grow the event log without a retention limit. These follow from code structure, but the inspected tests and saved trials do not measure their frequency. See [`ProjectAccess`](../../../Code/src/encore_agent/harness/permissions.py#L10), [`Storage.write_json`](../../../Code/src/encore_agent/memory/storage.py#L31), [`PdfReaderTool.read_pdf_page`](../../../Code/src/encore_agent/tools/pdf_reader.py#L48), and [`EventLog.record`](../../../Code/src/encore_agent/harness/logging.py#L17).
