# PDF workflow: Version 1

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. This document traces a new PDF through the current Literature monitor. It uses short sentences and stable technical names. It is not certified ASD-STE100 text.

## Start the monitor

The researcher runs `encore-agent watch-literature PROJECT --literature-dir LITERATURE_FOLDER`. The folder path is relative to `PROJECT`; its default is `Literature`. The command runs in the PowerShell process. It polls every 60 seconds by default and stops on Ctrl+C. The CLI calls [`watch_literature`](../../../Code/src/encore_agent/harness/runtime.py#L681). That function calls [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) on each poll. The `watch-pdfs` command is separate; it logs additions and removals but does not start an investigation. See [`cli.main`](../../../Code/src/encore_agent/cli.py#L9) and [`watch_pdfs`](../../../Code/src/encore_agent/harness/runtime.py#L367).

On the first poll, the Literature monitor records the PDFs that already exist as an ignored startup inventory. It does not emit `PAPER_ADDED` for those files. To investigate an already saved `blocked`, `incomplete`, or `limit_reached` paper, the researcher can run `retry-failed-literature`, then keep the monitor running. See [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) and [`retry_failed_literature`](../../../Code/src/encore_agent/harness/runtime.py#L509).

## Sequence for a newly added PDF

```mermaid
sequenceDiagram
    actor R as Researcher
    participant W as Literature monitor
    participant S as Scanner and state
    participant H as Python harness
    participant M as Nebius model
    participant P as PDF and DOI tools
    participant C as Crossref
    participant O as OpenAlex
    participant D as Durable records
    R->>W: Add PDF to Literature folder
    W->>S: Poll selected folder
    S-->>W: Stable file signature
    W->>P: Check PDF and calculate SHA-256
    W->>D: Check saved content hash
    alt No saved record or explicit retry
        W->>H: PAPER_ADDED and dispatch investigation
        loop At most six observed steps
            H->>H: Get allowed actions
            H->>M: Send prompt, allowed actions, compact history
            M-->>H: Propose one action
            H->>H: Check action and arguments
            alt Allowed page or DOI search
                H->>P: Read selected page or find DOI candidates
                P-->>H: Bounded observation
            else Allowed Crossref lookup
                H->>P: Check DOI on selected page
                H->>C: Get metadata and APA citation
                C-->>H: Crossref record
                H->>H: Check DOI provenance
                opt DOI verified
                    H->>O: Get OA classification
                    O-->>H: OA result or unknown
                end
            else Finish allowed
                H->>H: Derive missing fields and final status
            else Action rejected
                H->>M: One corrective decision request
            end
        end
        H-->>W: Finished, incomplete, blocked, or limit_reached
        W->>D: Save investigation JSON and monitor state
        opt Finished, verified DOI, and known OA
            W->>W: Move PDF to OA folder and update saved path
        end
        W->>D: Rebuild agent-owned Paper_Metadata.md
    else Content hash already processed
        W->>W: Skip another investigation
    end
```

The diagram condenses several checks. The exact order and error handling are in [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536), [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260), and [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47).

## Responsible function at each step

| Step | Current behavior | Function |
| --- | --- | --- |
| 1. New file enters the folder | The monitor looks only below the selected Literature path. It ignores non-PDF and temporary names. | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| 2. Detect and wait | The scanner records size and modification time. A file must keep its signature for one polling interval. The monitor checks `%PDF-`, trailing `%%EOF`, and `pypdf` parseability. | [`scan_project`](../../../Code/src/encore_agent/monitoring/scanner.py#L11), [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| 3. Prevent duplicates | The monitor hashes the full PDF. A saved `.agent/literature/<sha256>.json` normally stops another investigation. | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| 4. Dispatch | The monitor logs and emits `PAPER_ADDED`. It calls the investigation dispatcher. | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| 5. Build model context | The harness sends initial evidence, compact history, allowed actions, omitted-observation count, and remaining steps. | [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260), [`_model_observation`](../../../Code/src/encore_agent/harness/runtime.py#L229) |
| 6. Select and check action | Nebius proposes an action. Python checks its shape and exact allowed arguments before it executes anything. | [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57), [`_validate_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L119), [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178) |
| 7. Run tool | Python reads a page, finds DOI candidates, gets Crossref metadata, or accepts finish. After verified DOI provenance, Python gets OpenAlex data. | [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47) |
| 8. Update evidence | The full step enters history. A shorter observation enters the next model context. | [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) |
| 9. Stop | An accepted finish gives `finished` or `incomplete`. Repeated bad actions or a Crossref error can give `blocked`. Six observed steps without finish give `limit_reached`. | [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) |
| 10. Save record | The monitor writes a digest-named JSON record, then updates `monitor_state.json`. | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536), [`Storage.write_json`](../../../Code/src/encore_agent/memory/storage.py#L31) |
| 11. File PDF | Only a finished result with verified DOI and known OA status moves to `Open Access/` or `Closed Access/`. The saved current path changes after the move. | [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470) |
| 12. Write Markdown | The monitor rebuilds its own `Paper_Metadata.md` from saved JSON records. It refuses to replace an unmarked researcher-owned file. | [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413) |

## Alternative paths

**Completed.** Python accepts `finish` and finds no missing field. The watcher saves the result. Known OpenAlex OA status can cause filing. A saved Avila Cobos 2020 record shows this path. See [`_literature_missing_fields`](../../../Code/src/encore_agent/harness/runtime.py#L200) and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470).

**Incomplete.** Python accepts `finish` but finds missing fields. It saves the result and leaves the PDF in place. The saved Chen 2022 preprint has verified DOI, but journal position and OA status remain missing. See [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260).

**Blocked.** Two rejected model proposals, a failed Crossref action, or an action-selection error can block the task. The watcher still saves a blocked record and can write an `Unknown` Markdown section. It does not file the PDF. The saved Li 2022 and Kleshchevnikov 2022 records show verified metadata with a blocked task. See [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) and [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413).

**No own DOI or ambiguous DOI.** Python does not invent a DOI. A supplementary PDF can remain unresolved. A bare first-page DOI can remain `needs_review`, even when Crossref resolves it. The saved Cao 2022 record shows this ambiguity. See [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97).

**API or file failure.** OpenAlex lookup normally returns `unknown` on failure; this can make the result incomplete. Crossref errors can block the task. An incomplete or changed file is not saved as successfully processed. A file that exceeds the 30 MB read limit logs an error and remains unprocessed. See [`OpenAlexTool.lookup`](../../../Code/src/encore_agent/tools/openalex.py#L33), [`CrossrefTool.lookup`](../../../Code/src/encore_agent/tools/crossref.py#L65), and [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536).

The Literature monitor does not remove a Markdown record when a PDF is deleted. The separate `watch-pdfs` command can report missing PDFs, but it does not reconcile the Literature index. See [`watch_pdfs`](../../../Code/src/encore_agent/harness/runtime.py#L367) and [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413).
