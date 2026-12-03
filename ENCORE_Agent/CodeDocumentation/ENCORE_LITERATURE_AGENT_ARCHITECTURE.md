# ENCORE Literature Agent: current architecture and agentic design

This report describes the code inspected on 27 October 2026. It separates implemented behavior from architectural assessment. It does not describe a planned multi-agent system. The wording uses short sentences and direct verbs in the style requested for ASD-STE100. It is not a certified ASD-STE100 document.

## 1. System overview

The Literature Agent investigates research PDFs in one selected project folder. It extracts PDF evidence, asks a Nebius model to select investigation actions, checks DOI claims against PDF evidence and Crossref data, and saves the result. The watcher can make Markdown and RIS indexes from saved records. It can also file a verified PDF under `Open Access/` or `Closed Access/` when OpenAlex supplies a known status.

The researcher starts a CLI command, selects the project and Literature folder, adds PDFs, reviews results, edits finished Markdown sections, and requests a retry for an unfinished paper when necessary. The watcher runs until the researcher stops it with Ctrl+C. There is no dashboard, autonomous process launcher, researcher approval screen, or semantic research memory in this implementation.

The model selects a tool or submits a paper identity. Python selects the allowed actions, executes tools, verifies a DOI, classifies access from OpenAlex, writes files, and moves PDFs. The model cannot use a tool to write or move a file.

```mermaid
flowchart LR
    R[Researcher and CLI] --> W[Watcher in runtime.py]
    W --> P[PDF scan and content hash]
    P --> I[Structured investigation loop]
    I --> C[Allowed-action policy and contracts]
    C --> L[Nebius function call]
    L --> C
    C --> T[PDF, Crossref, and title-search tools]
    T --> V[Python DOI verifier]
    V --> I
    I --> S[JSON investigation record]
    S --> O[OpenAlex lookup and PDF filing]
    S --> X[Markdown and RIS writer]
    O --> X
    W --> S
```

**Routing limit:** `watch-literature --structured` selects the structured loop. The default `watch-literature` route calls `run_literature_investigation()`, whose default selector is the retired `choose_next_action()` stub. `investigate-structured` uses the structured loop; `investigate` uses the retired route. See [`cli.py`](../Code/src/encore_agent/cli.py), [`watch_literature()`](../Code/src/encore_agent/harness/runtime.py), and [`choose_next_action()`](../Code/src/encore_agent/harness/runtime.py). This is a current code defect, not an intended architecture feature.

## 2. Current components

| Component and code | What it receives and produces | Caller and next component | Agent role |
|---|---|---|---|
| CLI: `cli.py:main()` | Project path, command options; terminal output and exit code | Calls `watch_literature()`, `run_structured_literature_investigation()`, `retry_failed_literature()`, or scan commands | Researcher entry point |
| Watcher: `runtime.py:watch_literature()`, `poll_literature_once()`; `monitoring/scanner.py:scan_project()` | Folder inventory, size, modification time, content hash; PDF events and durable watcher state | Polls the folder, then dispatches one selected PDF to an investigation | Event trigger; Python selects *when* to start, not the model |
| Structured loop: `runtime.py:run_structured_literature_investigation()` | PDF path and model decisions; action history, identity, verification, status | Calls the decision layer and tool executor; saves progress with `Storage` | Main observation–decision–action loop |
| Decision layer: `agents/literature_agent.py:choose_structured_decision()`, `_available_tools()`, `_validate_decision()` | Bounded context and allowed functions; one validated function call or identity submission | Called by the structured loop; calls the Nebius Chat Completions endpoint | Model chooses among permitted actions |
| Policy and execution: `runtime.py:get_allowed_tool_actions()`, `execute_literature_tool()`, `_structured_finish_allowed()` | Validated state and proposed action; structured observation or rejection | Called by the loop; calls PDF and Crossref tools | Python guard and tool dispatcher |
| Contracts: `harness/contracts.py` | Pydantic models for PDF evidence, identity, actions, provider records, and results | Used by the decision layer, executor, verifier, and loop | Checks data shape; does not prove scientific claims |
| Project boundary: `harness/permissions.py:ProjectAccess`; `tools/project_files.py:ProjectFiles` | Project-relative path; checked path and bounded file data | Used by tools, watcher, and storage | Stops paths outside the selected root and linked paths; it is not an OS sandbox |
| PDF evidence: `tools/pdf_reader.py:PdfReaderTool.read_pdf_evidence()` | Selected pages and PDF bytes; Info, XMP, text blocks, page coordinates, DOI occurrences | Called by `execute_literature_tool()` for `analyze_pdf` | Deterministic extraction; no title or author judgment |
| DOI queue: `tools/doi_ranking.py:rank_doi_candidates()` | DOI occurrences; ranked DOI values with factors and provenance | Called after PDF analysis and by action policy | Offers candidates; ranking does not verify a DOI |
| DOI verification: `tools/doi_verification.py:verify_doi_evidence()` | PDF evidence, submitted identity, Crossref record, candidate DOI; verified, mismatched, or unresolved result with reasons | Called by `runtime.py:_refresh_structured_verifications()` | Independent Python check of provenance and title consistency |
| Provider tools: `tools/crossref.py:CrossrefTool`; `tools/openalex.py:OpenAlexTool` | DOI or title; bibliographic data, title-search hits, APA response, or OA status | Crossref runs during investigation; OpenAlex runs after a verified finished record | External data retrieval; OpenAlex alone supplies OA classification |
| Persistence: `memory/storage.py:Storage`, `harness/logging.py:EventLog` | State dictionaries and event details; atomic JSON files and append-only JSONL events | Called by the loop, watcher, and writer | Durable operational state and technical log |
| Output and filing: `tools/paper_index.py:_write_paper_index()`, `runtime.py:_file_verified_paper()` | Saved JSON records; `Paper_Metadata.md`, `Paper_Metadata.ris`, and classified PDF path | Called by the watcher after saved or recovered work | Deterministic output and file move; no model-authored write |

The active structured tool names are `analyze_pdf`, `inspect_pdf_evidence`, `crossref_lookup`, `search_crossref_by_title`, and `finish`. The model can also call `submit_paper_identity`. The contracts for these functions are in `contracts.py`; the function registry is in `literature_agent.py`.

## 3. End-to-end execution

1. The researcher starts `watch-literature` with `--structured` and selects `--literature-dir` if the folder is not named `Literature`. The watcher polls that folder. Its first run treats PDFs already present as inventory. Later runs detect a stable new or changed PDF. It compares size and modification time, uses a cached hash for an unchanged signature, and checks PDF completeness before dispatch.
2. `poll_literature_once()` checks the hash-keyed record, its status, and retry flags. It skips a finished record. It permits one automatic retry of a blocked or incomplete record. `retry-failed-literature` can set an explicit retry flag. The watcher does not call the model for a saved finished paper merely to rebuild an output file.
3. `run_structured_literature_investigation()` creates an in-memory state and a `structured-*.json` progress record. It builds a bounded model context from current identity, ranked DOI values, recent actions, selected text blocks, and allowed actions. The first permitted tool is page-1 `analyze_pdf`.
4. `choose_structured_decision()` offers only allowed function schemas to Nebius and requests one function call. It validates the returned JSON with the corresponding Pydantic contract. It makes at most one corrective provider request for a malformed function call. The harness also makes at most one corrective decision attempt for a rejected proposal.
5. The model may read selected PDF pages, inspect evidence, choose a PDF-supported DOI for Crossref, search Crossref by title, submit a title and authors with existing block IDs, or propose `finish`. `execute_literature_tool()` checks the project path, action policy, argument values, page bounds, and DOI evidence before it calls a tool. `_resolve_paper_identity()` turns selected block IDs into references to actual PDF blocks. A title needs valid PDF block evidence.
6. After a successful Crossref lookup, `_refresh_structured_verifications()` calls `verify_doi_evidence()`. The verifier checks the returned DOI, PDF DOI provenance, the cited title blocks, and PDF-title-to-Crossref-title consistency. It records reasons for a mismatch or unresolved result. A title-search hit does not verify a DOI. Author data can provide a conflict signal, but an author block is not a mandatory DOI gate.
7. Python permits `finish` under `_structured_finish_allowed()`. A verified DOI gives `finished` and `verified` after an accepted finish action. If analyzed evidence has no DOI and a title is present, the current loop can give `finished` and `no_doi`, with `doi: null`. Unresolved evidence gives an incomplete result. Two rejected proposals can give `blocked`; eight decision turns can give `limit_reached`. The loop saves progress after material steps and rejections.
8. The watcher saves the result in `.agent/literature/<SHA-256>.json`. An explicit or automatic retry keeps earlier investigations in `previous_investigations`. For a verified finished result, `_file_verified_paper()` obtains OpenAlex status and moves a PDF only when that status is `open_access` or `closed_access`. It checks the hash and destination before a move. `unknown` papers stay in place.
9. `_write_paper_index()` reads saved records. It updates unfinished Markdown sections, preserves finished sections as written, and exports finished bibliographic records to RIS. It omits `DO` when no DOI exists. The watcher logs output errors and continues.

```mermaid
sequenceDiagram
    actor Researcher
    participant Watcher as Watcher / poll_literature_once
    participant Runtime as Structured runtime
    participant LLM as Nebius model
    participant Tools as PDF / Crossref tools
    participant Store as .agent JSON and log
    participant Output as OpenAlex / index / filing
    Researcher->>Watcher: Start watcher; add PDF
    Watcher->>Watcher: Check stability, hash, and retry state
    Watcher->>Runtime: Dispatch PDF path
    Runtime->>Store: Save initial progress
    loop Up to 8 decision turns
        Runtime->>Runtime: Derive permitted actions and context
        Runtime->>LLM: Offer permitted functions
        LLM-->>Runtime: One function call or identity submission
        Runtime->>Runtime: Validate schema, policy, and evidence IDs
        Runtime->>Tools: Execute accepted tool
        Tools-->>Runtime: Structured observation
        Runtime->>Runtime: Recheck DOI when evidence permits
        Runtime->>Store: Save history, status, and usage
    end
    Runtime-->>Watcher: Finished, incomplete, blocked, or limit reached
    Watcher->>Store: Save hash-keyed durable record
    Watcher->>Output: Obtain OA result; file eligible PDF
    Watcher->>Output: Generate Markdown and RIS from saved records
    Output-->>Researcher: Saved result for review
```

## 4. Agentic design patterns

The word *agentic* here means that a model chooses an action from current observations. It does not mean that all parts of the application reason or plan.

| Pattern | Implemented? | Where in code | How it works | Limitations |
|---|---|---|---|---|
| Tool use and function calling | Implemented | `literature_agent.py:_available_tools()`, `choose_structured_decision()`; `runtime.py:execute_literature_tool()` | Nebius returns one typed function call. Python runs an accepted tool. | Fixed registry and project-specific tools. The model cannot add tools. |
| Observation–decision–action loop | Implemented | `runtime.py:run_structured_literature_investigation()` | Each observation updates state; the next context lets the model select another action. | One paper per loop and an eight-turn limit. |
| ReAct-style reasoning | Partially implemented | `STRUCTURED_PROMPT`, recent history in `_structured_decision_context()` | The model can select another action after it sees tool output. | There is no required, recorded reasoning trace or explicit thought/act/observe protocol. |
| Planning | Partially implemented | `get_allowed_tool_actions()` and model action selection | The model chooses the next step from eligible actions. | No durable multi-step plan or plan revision. The policy narrows choices. |
| Reflection or self-correction | Partially implemented | `choose_structured_decision()` retry; loop rejection feedback | Validation feedback permits a corrected function call or proposal. | This repairs form and policy errors. It is not a general review of scientific conclusions. |
| Guardrails | Implemented | `ProjectAccess`, Pydantic contracts, action policy, verifier, budgets | Python checks path, action, arguments, evidence, and DOI identity. | Application checks do not isolate PDF parsing at OS level. |
| Agent state management | Implemented | Structured loop `state`, `save_progress()` | State holds history, identity, candidates, verification, attempts, rejection counts, and usage. | The loop starts a new state for each investigation; it does not resume from a saved action checkpoint. |
| Persistent memory | Partially implemented | `.agent/literature/*.json`, watcher `monitor_state.json` | Saved records prevent duplicate work and support output regeneration. | This is operational memory and history, not semantic retrieval across papers. |
| Event-driven triggering | Partially implemented | `watch_literature()`, `poll_literature_once()` | Polling produces a `PAPER_ADDED` event and starts one investigation. | It is not a filesystem event subscription; it runs only while the command runs. |
| Human in the loop | Partially implemented | CLI, explicit retry, editable finished Markdown | A researcher starts, stops, reviews, and retries work. | No approval gate before OA-based file moves; no interactive review of each interpretation. |
| Error recovery | Partially implemented | Provider retry, decision correction, watcher retry flags, filing replay | The system limits retries and can replay filing from saved records. | Some completed or unknown states have no automatic recovery path; investigation checkpoints are not resumed. |
| Separation of reasoning and execution | Implemented | `literature_agent.py` versus `runtime.py` and tools | Nebius proposes; Python validates, verifies, persists, and files. | Context construction and policy are still coupled to Literature Agent state. |

The model controls the next investigation action and selects title evidence IDs. The watcher, DOI verifier, OA lookup, index writer, and file move are conventional Python workflows. The agent can select an alternative DOI or inspect more evidence, but it cannot override Python verification.

## 5. Harness design and maturity

| Harness concern | Current implementation | Maturity and limit |
|---|---|---|
| Event routing | `watch_literature()` calls `poll_literature_once()`; the poll dispatches a stable PDF | Functional polling, but the structured route needs `--structured`; the default route is retired. |
| Tool registry and execution | `TOOL_ACTIONS`, `SUBMISSIONS`, and `execute_literature_tool()` | Typed, fixed registry; useful for this agent, but not a shared generic dispatcher. |
| Permissions and action constraints | `ProjectAccess`, `ProjectFiles`, `get_allowed_tool_actions()`, `ToolAction` | Checks project-relative paths, linked paths, page limits, DOI arguments, and state-dependent actions. It is not a process sandbox. |
| State and persistence | Structured loop state, `Storage.write_json()`, hash-keyed watcher records | Atomic JSON writes and saved history. There is no resume from the last model action after interruption. |
| Budgets | Eight structured turns, one corrective decision attempt, bounded page reads and Crossref attempts | Prevents an unbounded decision loop. It can also stop an investigation with unresolved evidence. |
| Validation and verification | Pydantic contracts, `_resolve_paper_identity()`, `verify_doi_evidence()` | Separates valid JSON from factual DOI support. Title comparison is tolerant and still needs case-based review. |
| Logging | `EventLog.record()`, model usage and rejection events, watcher terminal events | Technical JSONL log and saved history. Terminal output shows selected events; there is no dashboard. |
| Recovery | One automatic retry for unfinished hash, explicit retry flag, filing replay | Useful after some failures; no general checkpoint replay or permanent remedy for a saved `unknown` OA result. |

`ProjectAccess`, `ProjectFiles`, `Storage`, and `EventLog` could support another ENCORE agent. The action policy, decision context, DOI contracts, PDF tools, watcher state, and index writer are specific to literature work. Reuse of the complete harness by a future Experiment Agent would require careful separation of these domain rules. A generic agent framework is not necessary for the current system.

## 6. Strengths and known limitations

**Strengths.** The model cannot write files. Action and data contracts are explicit. DOI ranking does not count as verification. The Python verifier records reasons. The watcher uses content hashes, safe destination checks, saved investigation history, and deterministic output generation. Most tool behavior can be tested with mocked providers.

**Architectural limits.** Polling needs a running process. The model receives a bounded selection of PDF blocks, so it may need further inspection. The current system has no semantic memory, cross-paper reasoning, or OS-level PDF parser isolation. External model, Crossref, and OpenAlex availability can delay an investigation. These limits do not prove a defect in one paper's result.

**Known issues from the prior audit.** F1: the Markdown writer matches sections by position, so a reorder can misassociate edits. F2: `no_doi` can follow a page-1 read although a later page has a DOI. F3: a saved OpenAlex `unknown` result is not retried. F4: PDFs present at the first watcher start stay in inventory until their file signature changes. F5: Markdown and RIS are replaced in separate operations. These findings remain unresolved. The default watcher and `investigate` routing defect described in Section 1 is an additional observed code path issue.

## 7. Potential refinements

These are proposals only. No item is implemented by this report.

### A. Correctness and reliability

| Priority | Current implementation and limit | Smallest proposed change; affected code | Benefit and trade-off |
|---|---|---|---|
| Now | Markdown sections are paired with hashes by order (F1). | Check that each preserved section still points to its saved paper before writing; change `paper_index.py`. | Stops silent misassociation. A researcher who edits the identifying path may get a clear write error. Full arbitrary reorder support would need a per-section ID and a separate migration decision. |
| Now | A title and no DOI on selected pages can lead to `no_doi` (F2). | Make the no-DOI finish rule depend on the existing bounded page search; change `get_allowed_tool_actions()` and finish logic in `runtime.py`. | Reduces false no-DOI results. It can use more page reads and tokens. |
| Now | Default CLI and watcher routes call a retired selector. | Route the existing entry points to the structured loop, or require `--structured` with a clear CLI error; change `cli.py` and/or `runtime.py`. | Prevents a runtime failure on a new PDF. The change must preserve existing evaluation entry points deliberately. |
| Later | An OpenAlex `unknown` result remains in a finished record (F3). | Retry only saved `unknown` results with a persistent limit in the existing filing pass; change `runtime.py`. | Repairs temporary provider failures. Adds bounded external requests. |
| Later | Markdown and RIS writes are separate (F5). | First validate the failure case and recovery path in `paper_index.py`; add a targeted consistency check if needed. | Can reduce output drift. A multi-file transaction would add complexity and is not the first choice. |

### B. Agent and harness

| Priority | Current implementation and limit | Smallest proposed change; affected code | Benefit and trade-off |
|---|---|---|---|
| Later | The model can make repeated valid but unhelpful choices until its budget ends. | Use existing history and verification reasons to hide actions that cannot add evidence; change `get_allowed_tool_actions()` and `_structured_decision_context()` only after a concrete failing case. | Saves calls and reduces blocked results. Overly strict gating could remove a useful recovery action. |
| Later | Progress is saved, but a stopped structured loop starts a new investigation. | Define whether interrupted investigations need checkpoint resume; if yes, load and validate the saved `state` in the existing loop. | Avoids repeated paid work. Resume needs source-hash and schema checks. Do not add it without a measured need. |
| Optional | Terminal output and JSONL events are separate views. | Show a compact final reason and record path in the existing watcher output. | Easier review. Avoid printing full PDF text, secrets, or raw model replies. |
| Optional | Human review uses files and CLI, with no approval gate for filing. | Add a review gate only if researchers need it before a move; keep the present Python OA classification. | Gives more control. It slows automatic filing and needs a stored approval state. |

### C. Architectural refinements

| Priority | Current implementation and limit | Smallest proposed change; affected code | Benefit and trade-off |
|---|---|---|---|
| Later | The runtime owns both investigation and watcher coordination. | Move a responsibility only when a change needs it; keep the existing `paper_index.py` boundary. | Reduces coupled edits. Splitting files solely by length would add navigation cost. |
| Optional | Literature-specific action names and state shape sit beside reusable storage and permission code. | Document the small reusable boundary before another agent uses it; do not add a general framework now. | Helps future reuse without duplicate infrastructure. A premature common interface could restrict both agents. |
| Optional | The first watcher run treats existing PDFs as inventory (F4). | Add an explicit import option if users need startup processing; keep the present default until that choice is made. | Avoids silent bulk model calls. Adds one user-facing choice. |

## 8. Final assessment

The current Literature Agent is a **CLI application with a bounded, model-directed investigation loop**. Its tool selection and evidence-ID selection are genuinely agentic. PDF parsing, DOI verification, OA classification, persistence, index export, and filing are deterministic workflows. The local harness is sufficient for one literature agent, but it is not yet a general ENCORE agent platform.

The three most valuable refinements are: protect the association between edited sections and saved paper records; make the no-DOI decision depend on a bounded search; and correct the default CLI and watcher route. Each change can use the existing modules. Further agent abstractions should wait until a second concrete use case requires them.
