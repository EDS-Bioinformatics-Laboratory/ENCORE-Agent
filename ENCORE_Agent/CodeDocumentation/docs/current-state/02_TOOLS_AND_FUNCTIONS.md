# Tools and functions: Version 1 baseline

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. Git commit and branch: unavailable in this folder. This inventory describes the inspected source. It does not describe planned behavior. Use the linked source for exact signatures and line numbers. The writing uses short sentences and stable technical names. It is not certified ASD-STE100 text.

## How to read this inventory

**Agent actions** are `read_pdf_page`, `find_doi_candidates`, `crossref_lookup`, and `finish`. The model proposes these names in [`literature_agent.py`](../../../Code/src/encore_agent/agents/literature_agent.py#L10). The harness checks the proposal before [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47) runs it. `find_doi_candidates` and `CrossrefTool.lookup` also exist as Python functions or methods. OpenAlex lookup is **automatic after DOI verification**; it is not an agent action. All other entries below are internal functions, methods, classes, or data types.

Each entry states the input, output, main logic, caller, state change, error behavior, limit, and test evidence. A blank test claim is not proof of coverage. The unit tests use generated PDFs and mocked API replies. They do not certify real-paper quality. Test files are linked at the end of each section.

## Agent actions and paper tools

### [`PdfReaderTool`](../../../Code/src/encore_agent/tools/pdf_reader.py#L38) and [`read_pdf_page`](../../../Code/src/encore_agent/tools/pdf_reader.py#L48) — agent action executor

**Input and output.** `PdfReaderTool(files, max_bytes=30_000_000, max_text_chars=100_000)` stores a `ProjectFiles` reader and two positive integer limits. `read_pdf_page(path, page_number)` takes a project-relative PDF path and a one-based integer. It returns `PdfPage`: path, page number, page count, raw `text`, `normalized_text`, `status`, and `metadata_doi_candidates`. [`PdfPage`](../../../Code/src/encore_agent/tools/pdf_reader.py#L20) is the output type. [`PdfPageError`](../../../Code/src/encore_agent/tools/pdf_reader.py#L30) carries a machine-readable `code`.

**Logic and dependencies.** The method reads bounded bytes through `ProjectFiles`. It checks `%PDF-`, opens `pypdf.PdfReader`, rejects encryption, and checks the page range. It extracts only the selected page in `layout` mode. It removes repeated whitespace within each text line. On page 1, it also reads the PDF `/Subject` field. It reports a metadata DOI only when that DOI matches a first-page Crossmark annotation URL. `status=no_text` means that no extractable text was found. It does not prove the page is blank. The harness calls this method for page reads, DOI searches, and Crossref actions. It logs page reads and errors. It does not write the PDF.

**Errors and limits.** It rejects invalid pages, non-PDF headers, corrupt or encrypted PDFs, excessive bytes, and excessive extracted text. It returns no truncated page evidence. There is no OCR or process isolation. A compressed PDF can use more memory than its byte limit suggests. Layout extraction loses some visual context; Cao's standalone first-page DOI is one observed example. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py), [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`find_doi_candidates`](../../../Code/src/encore_agent/tools/paper_metadata.py#L62) — agent action logic and helper

**Input and output.** It takes a positive `page_number: int` and extracted `text: str`. It returns a list of [`DoiCandidate`](../../../Code/src/encore_agent/tools/paper_metadata.py#L51) objects. Each item has `doi`, DOI `url`, `page`, and a local `quote`.

**Logic and dependencies.** [`DOI_PATTERN`](../../../Code/src/encore_agent/tools/paper_metadata.py#L59) looks for `10.` plus 4–9 digits, `/`, and a non-space suffix. The negative lookbehind rejects a DOI embedded after a word character or dot. The function removes terminal `.,;:` and unmatched closing `)` or `]`. It removes duplicates without regard to case. It takes at most 80 characters before and after each match for the quote. `run_literature_step` calls it for a model DOI-search action and to check a proposed DOI before Crossref. `get_allowed_actions` also calls it on pages already read. It changes no file or durable state.

**Errors and limits.** Invalid argument types or page numbers raise `ValueError`. A match is only a string candidate. A reference DOI can match. A DOI in a link or image can be missed. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97) — automatic identity gate

**Input and output.** It takes a page number, extracted text, and a DOI. It returns `{status, context, page_number}`. `status` is `verified` or `needs_review`. `context` is `publisher_metadata`, `reference`, or `ambiguous`.

**Logic and dependencies.** For each line with the DOI, it checks whether the preceding text indicates a references section or citation. It then checks nearby lines for a `DOI` or `digital object identifier` label followed by the DOI. On pages 1–3, it also accepts specified `Article https://doi.org/...` forms. If every occurrence is in accepted publisher metadata, the result is `verified`. A bare DOI, a cited DOI, or mixed contexts yield `needs_review`. `run_literature_step` calls this function after a successful Crossref response. It can override this text result when the page-1 PDF `/Subject` DOI matches a Crossmark annotation. No title, author, or year match is required by this gate.

**Errors and limits.** Invalid page/text arguments raise `ValueError`. The function uses extracted text order, not page coordinates. A first-page DOI at the top right can be `ambiguous` if extraction gives only a bare URL. It does not read the PDF itself and does not write state. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py). The Cao case in the local saved investigation is an observed false ambiguity.

### [`compare_crossref_to_pdf`](../../../Code/src/encore_agent/tools/paper_metadata.py#L137) — diagnostic helper

**Input and output.** It takes a Crossref record and a map from page numbers to extracted text. It returns [`CitationComparison`](../../../Code/src/encore_agent/tools/paper_metadata.py#L90): `status`, field `checks`, `missing_authors`, and `notes`.

**Logic and dependencies.** It folds Unicode case and punctuation with [`_comparison_text`](../../../Code/src/encore_agent/tools/paper_metadata.py#L131). It checks DOI, title, every Crossref author name, journal name, volume, issue, pages, and article number against supplied page text. An issue must occur in issue notation, not as an arbitrary digit. It also checks whether Crossref's APA citation contains an article number. `candidate_match` requires DOI, full title, and all authors to be found. Other findings yield `needs_review`. `run_literature_step` stores the comparison for review. The current completion gate does **not** require `candidate_match`.

**Errors and limits.** Bad input shapes or a DOI mismatch inside the Crossref record raise `ValueError`. An absent string on supplied pages is `not_found`, not proof of a metadata error. Publication date and OA need other checks. The older Python baseline still uses `candidate_match` in its own selector, so it is not aligned with the current provenance gate. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`CrossrefTool`](../../../Code/src/encore_agent/tools/crossref.py#L36), [`_get`](../../../Code/src/encore_agent/tools/crossref.py#L45), and [`lookup`](../../../Code/src/encore_agent/tools/crossref.py#L65) — agent action executor

**Input and output.** The constructor accepts an optional `EventLog`, a positive timeout (default 10 seconds), and an injectable HTTP opener. `_get(url, accept, max_bytes)` returns bounded response bytes. `lookup(doi)` requires a bare DOI and returns [`CrossrefResult`](../../../Code/src/encore_agent/tools/crossref.py#L23): `doi`, `apa_citation`, and selected `metadata` fields.

**Logic and dependencies.** `lookup` checks DOI syntax and percent-encodes it for the Crossref Works URL. `_get` sends one request for JSON metadata with a 2,000,000-byte limit. It sends a second request to `/transform` for APA text with a 100,000-byte limit. It checks that the returned DOI equals the requested DOI without regard to case. It keeps only [`METADATA_FIELDS`](../../../Code/src/encore_agent/tools/crossref.py#L29). `run_literature_step` calls `lookup` only after Python finds the proposed DOI on the selected PDF page. The lookup writes a small log event but no research file.

**Errors and limits.** [`CrossrefError`](../../../Code/src/encore_agent/tools/crossref.py#L17) carries codes for invalid DOI, HTTP errors, rate limits, network errors, large replies, DOI mismatch, and bad data. There is no automatic retry or cache. Crossref resolution proves the DOI exists, not that it belongs to this PDF. Tests: [`test_crossref.py`](../../../Code/tests/test_crossref.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`OpenAlexTool`](../../../Code/src/encore_agent/tools/openalex.py#L24), [`lookup`](../../../Code/src/encore_agent/tools/openalex.py#L33), and [`unknown_access`](../../../Code/src/encore_agent/tools/openalex.py#L20) — automatic OA tool

**Input and output.** The constructor accepts an optional log, a positive timeout (default 10 seconds), and an injectable HTTP opener. `lookup(doi)` returns [`OpenAccessResult`](../../../Code/src/encore_agent/tools/openalex.py#L13): `status`, `oa_type`, `oa_url`, and `source=OpenAlex`. `unknown_access()` returns all unknown fields and no URL.

**Logic and dependencies.** `run_literature_step` calls OpenAlex only when DOI provenance is `verified`. `lookup` requests `/works/doi:<DOI>` and reads at most 2,000,000 bytes. It checks the returned DOI. It maps `is_oa=true` to `open_access` and `is_oa=false` to `closed_access`. It keeps an allowed provider OA type or sets `oa_type=unknown`. For open works, it prefers `best_oa_location.pdf_url`, then its landing URL, then `open_access.oa_url`. URLs must have an HTTP(S) scheme and host. It logs the result.

**Errors and limits.** A missing DOI, 404, network failure, invalid reply, missing `is_oa`, or DOI mismatch returns `unknown`; it does not throw a normal lookup failure to the agent. `closed_access` means OpenAlex reported `is_oa=false`. It is not proof that no accessible copy exists. No license inference is used. Tests: [`test_openalex.py`](../../../Code/tests/test_openalex.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### `finish` — agent action

The model proposes `finish` with empty arguments. [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178) permits it only when [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py#L129) includes it. [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47) then returns a finished step with no observation. [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) derives missing fields from checked records, not from the model's list. It returns `finished` when none remain; otherwise it returns `incomplete`. Repeated disallowed finish proposals yield `blocked`. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

## Model selector and Python harness

### [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L57), [`_validate_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L119), and [`ActionSelectionError`](../../../Code/src/encore_agent/agents/literature_agent.py#L53)

**Input and output.** `choose_next_action(evidence, opener=urlopen, timeout=30, usage_sink=None)` takes a JSON-serializable evidence dictionary. It returns one four-field action proposal: `action`, `arguments`, `reason`, and `missing_fields`. The configurable opener supports mock tests. `_validate_action(choice)` checks this shape and returns the choice or raises `ActionSelectionError`.

**Logic and dependencies.** The selector reads `NEBIUS_API_KEY` from the process environment. It calls Nebius Chat Completions with model `openai/gpt-oss-120b`, the fixed `SYSTEM_PROMPT`, the evidence JSON, and a `json_schema` response format. It reads a bounded response, extracts the message content, decodes JSON, and calls `_validate_action`. The validator requires exactly four fields, a known action, exact argument keys and types, a nonempty reason of at most 300 characters, and a unique known-field list. A page read must name a missing field. A DOI lookup needs a bare DOI and positive page. The selector runs no PDF or API tool.

**Caller, state, errors, limits, tests.** `run_literature_investigation` calls the selector through a guard. The model request is capped at 20,000 evidence characters. A malformed model reply gets one retry inside `choose_next_action`. A disallowed but well-formed action gets at most one corrective decision in the harness. HTTP or network failures raise `ActionSelectionError`; the harness can return `blocked`. `usage_sink` can receive token counts, but the watcher does not persist them. Tests: [`test_literature_agent.py`](../../../Code/tests/test_literature_agent.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`choose_next_action_baseline`](../../../Code/src/encore_agent/agents/literature_agent.py#L153) and nested `choice` helper

This is a deterministic comparison selector. It takes compact evidence and returns the same proposal shape. Its nested `choice` helper creates that dictionary. It reads the first two pages, searches them for DOI candidates, tries up to two lookups, and finishes if diagnostic comparison reaches `candidate_match`. It changes no state and makes no network call by itself. The harness can reject its choice when current policy differs. The Literature watcher uses the Nebius selector by default. Tests: [`test_literature_agent.py`](../../../Code/tests/test_literature_agent.py). The manual comparison runner in `manual_compare_literature.py` (no longer present) makes live external calls and was not run in this audit.

### [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py#L129), [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178), and [`_literature_missing_fields`](../../../Code/src/encore_agent/harness/runtime.py#L200)

**Input and output.** `get_allowed_actions(state)` takes full history, page count, read and lookup counters, and budgets. It returns action names with exact allowed page numbers or DOI/page pairs. `_proposal_error(choice, allowed)` returns `None` for an allowed proposal or a rejection code. `_literature_missing_fields(history)` returns a list of unresolved record fields.

**Logic.** If history contains a verified DOI, policy permits only `finish`. Otherwise it collects DOI candidates from read pages, removes previously checked DOI/page pairs, excludes text DOIs in references, and offers up to 20 lookup candidates. It offers DOI search on read but unsearched pages. It offers an unread page from physical pages 1–3 when no candidate remains or lookup budget is exhausted. If no action remains, it permits incomplete `finish`. `_proposal_error` checks action membership and exact argument choices before any tool runs. `_literature_missing_fields` uses the latest verified Crossref record and its OpenAlex result. It checks title, authors, publication date, journal and position, DOI, APA text, and access status. It does not trust model-reported missing fields.

**Caller, state, errors, limits, tests.** The investigation loop calls all three. They do not write files. Unsupported DOI, repeated page, premature finish, and invalid page requests are rejected. A DOI that stays ambiguous does not count as verified. The policy's counter named `page_reads` rises after every observed non-finish action; this can consume the nominal page-read budget during DOI searches and Crossref lookups. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`_model_observation`](../../../Code/src/encore_agent/harness/runtime.py#L229)

This helper takes one executed step and returns a compact model observation. Page text is capped at 2,500 characters. DOI search results are capped at 10 candidates. APA text is capped at 1,500 characters. Crossref fields and up to 10 authors are included. It adds truncation flags. The investigation loop calls it before the next model decision. It changes in-memory context only. A long first observation can still exceed the later 18,000-character context cap. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47)

**Input and output.** It takes a project root, PDF path, evidence, a selector, and optional injected Crossref/OpenAlex tools. It returns `{choice, status, observation}` for one action.

**Logic.** It checks the PDF path and evidence. It asks the selector for one action and logs the selected action. For `read_pdf_page`, it reads the requested page and returns at most 12,000 characters of normalized text. For `find_doi_candidates`, it reads the page, combines text and matching PDF-metadata candidates, and returns at most 20 candidates. For `crossref_lookup`, it reads the page again, checks that the proposed DOI occurs on it, calls Crossref, checks provenance, makes a diagnostic comparison, and calls OpenAlex only if provenance is verified. For `finish`, it returns no observation. The harness loop, not this function alone, applies state-dependent policy.

**State, errors, tests.** It writes log events and may create `.agent/` directories through `Storage.initialize`. It does not move PDFs. Invalid file paths, action arguments, or unsupported DOI proposals raise `ValueError`. PDF and external-tool errors can propagate. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260), nested `guarded_selector`, [`_ActionRejected`](../../../Code/src/encore_agent/harness/runtime.py#L124), [`_ActionBudgetReached`](../../../Code/src/encore_agent/harness/runtime.py#L120)

**Input and output.** It takes root, PDF path, optional initial evidence, selector and tool injections, event sink, and budgets. Defaults are six steps, four nominal page reads, and two Crossref lookups. It returns status, full action history, counters, missing fields, and sometimes a reason.

**Logic.** It validates budgets and a 4,000-character initial-evidence limit. It reads at most 30,000,000 PDF bytes and gets the page count. Each turn computes allowed actions, gives a compact context to the selector, and validates the proposal before tool execution. `guarded_selector` permits one correction after a malformed or disallowed proposal. The loop executes one step, updates history, and keeps model context under 18,000 characters by dropping older observations. On accepted `finish`, it derives missing fields from the checked record. It returns `finished` or `incomplete`. Repeated bad proposals or Crossref errors return `blocked`. If six steps run without finish, it returns `limit_reached`.

**State, errors, limits, tests.** It initializes `.agent/`, logs file/tool events, and emits optional terminal events. It does not save an investigation record; the watcher does that. It does not automatically convert complete evidence into a finish action. `_ActionRejected` stores a rejection code. `_ActionBudgetReached` is defined but has no active call site in the inspected code. A PDF parse or context-size error can raise instead of returning a status. Tests: [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py), [`test_foundation.py`](../../../Code/tests/test_foundation.py).

## Monitoring, records, and file operations

### [`scan_project`](../../../Code/src/encore_agent/monitoring/scanner.py#L11), [`classify`](../../../Code/src/encore_agent/encore/structure.py#L23), and [`is_experiment`](../../../Code/src/encore_agent/encore/structure.py#L30)

`scan_project(access, log, relative_root=Path('.'))` walks a project subtree. It returns file paths, sizes, modification times, categories, experiment folders, skipped entries, errors, and a `complete` flag. It sorts entries and rejects linked or special files through `ProjectAccess` and stat checks. It logs observed files and errors. `classify(path)` uses folder names and file extensions to assign a heuristic category. `is_experiment(path)` recognizes an immediate child of an `experiments` folder. The `scan` command, `watch_pdfs`, and Literature monitor call the scanner. A scan reads metadata, not file content. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`reconcile_pdfs`](../../../Code/src/encore_agent/monitoring/scanner.py#L52)

This helper takes a complete scan report and a prior watch-state dictionary or `None`. It returns a new state plus added and removed PDF path lists. It compares path, byte size, and modification time. It retains pending additions and missing-file events until a later acknowledgement. It migrates a version-1 bookmark state to version 2. An incomplete scan or malformed state raises `ValueError`. `watch_pdfs` calls it; the Literature monitor uses different state logic. It changes no file by itself. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`scan`](../../../Code/src/encore_agent/harness/runtime.py#L27) and [`watch_pdfs`](../../../Code/src/encore_agent/harness/runtime.py#L367)

`scan(root)` creates access, storage, and log objects; runs `scan_project`; saves a unique scan JSON and `scans/latest.json`; logs start/end/failure; and returns the report. `watch_pdfs(root, interval=60)` repeatedly calls `scan_project` and `reconcile_pdfs`. It saves `literature/watch_state.json` and prints stable additions and removals. The CLI starts both. `watch_pdfs` does not investigate papers or update `Paper_Metadata.md`. It rejects invalid intervals and bad state. The CLI catches Ctrl+C. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536)

**Input and output.** It takes root, interval, optional `now_ns`, Literature folder path, injectable dispatcher, and event sink. It returns a list of processed-event summaries. Default `literature_dir` is `Literature`.

**Logic.** It checks that the folder exists and initializes `.agent/`. It reads or creates `literature/monitor_state.json`. It rejects an existing `Paper_Metadata.md` without the agent marker. It resumes pending filing, then rebuilds the index. It scans only the selected Literature subtree. On first start, it records existing PDFs as `ignored`. Later, it ignores non-PDF and temporary names. It waits until size and modification time stay stable for one interval. It then checks `%PDF-`, a trailing `%%EOF`, and PDF parseability. It hashes the bytes with SHA-256. A saved digest normally prevents another investigation. Otherwise it emits `PAPER_ADDED`, runs the dispatcher, checks that the file did not change, saves an investigation JSON record, updates monitor state, attempts filing, and updates the Markdown index.

**Errors and limits.** A failed investigation becomes a saved `blocked` result when the dispatcher raises `OSError` or `ValueError`. The outer per-file handler logs other file errors and continues. File changes during investigation are not saved as completed work. The full-file read limit is 30,000,000 bytes. The first-start inventory rule means an existing PDF is not automatically investigated. The monitor does not delete Markdown records when a PDF disappears. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`watch_literature`](../../../Code/src/encore_agent/harness/runtime.py#L681) and nested `announce`

`watch_literature(root, interval=60, literature_dir='Literature', poll=..., sleep=..., output=...)` starts continuous polling in the current process. Its nested `announce(event, details)` prints `PAPER_ADDED`, action proposals, and rejections. The outer function prints DOI verification, OpenAlex status, final task status, and filed path from each poll result. It sleeps one interval after each poll. Ctrl+C prints a stop message. An invalid folder or interval raises. The CLI calls it. The injected poll, sleep, and output functions support offline tests. It has no background-service lifecycle. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L407), [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413), and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470)

`_verified_paper(result)` searches the saved history backward and returns the latest Crossref record with `verification.status=verified`, or `None`. It does not require the overall investigation to be `finished`. `_write_paper_index(access, literature_dir, state)` rebuilds `Paper_Metadata.md` from every processed record. It requires the agent marker if the file exists. Verified records get Crossref fields, Vancouver-style citation, OpenAlex data, and current path. Other records get `Unknown` and investigation status. It writes a temporary UTF-8 file, calls `fsync`, then replaces the old index. It does not edit researcher-authored README files.

`_file_verified_paper(access, storage, log, literature_dir, name)` acts only on a `finished` record with a verified DOI and known OA status. It selects `Open Access` or `Closed Access`, adds the SHA-256 digest to the destination filename, checks collision and content identity, moves the PDF with `os.rename`, updates the saved source path, and logs filing. A saved `filing_target` supports retry after a partial failure. An existing destination causes `FileExistsError`; a changed PDF or hard link causes `ValueError`. The poller calls these helpers at startup and after each investigation. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`retry_failed_literature`](../../../Code/src/encore_agent/harness/runtime.py#L509)

This CLI helper takes root and Literature folder path. It loads monitor state and checks each saved processed record. It marks records with `blocked`, `incomplete`, or `limit_reached` for one watcher retry if their PDF still exists inside the Literature folder. It writes `monitor_state.json` and returns the selected paths. It does not erase the old records or index. Invalid monitor state or missing folder raises `ValueError`. A filing test calls it in [`test_foundation.py`](../../../Code/tests/test_foundation.py#L401); broader retry behavior still needs focused tests.

## Storage, boundaries, logging, and CLI

### [`ProjectAccess`](../../../Code/src/encore_agent/harness/permissions.py#L10), [`path`](../../../Code/src/encore_agent/harness/permissions.py#L16), [`state_path`](../../../Code/src/encore_agent/harness/permissions.py#L29), and [`ProjectAccessError`](../../../Code/src/encore_agent/harness/permissions.py#L6)

The constructor resolves an existing directory as the project root. `path(relative='.')` rejects absolute paths, drive paths, `..`, symlinks, junctions, and paths that resolve outside the root. It returns a `Path`. `state_path(relative)` applies the same checks below `.agent/`. These methods do not write files. The scanner, tools, storage, and runtime call them before file access. They provide an application boundary, not protection against concurrent hostile path replacement. Invalid paths raise `ProjectAccessError`; missing paths can raise filesystem errors. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`ProjectFiles`](../../../Code/src/encore_agent/tools/project_files.py#L5), [`read_bytes`](../../../Code/src/encore_agent/tools/project_files.py#L9), and [`read_text`](../../../Code/src/encore_agent/tools/project_files.py#L29)

The constructor stores `ProjectAccess` and `EventLog`. `read_bytes(relative, max_bytes=20_000_000)` checks the resolved path, regular-file type, hard-link count, and size. It reads bounded bytes and logs path, byte count, and mode. `read_text(relative, max_bytes=1_000_000)` does its own bounded read, decodes UTF-8, and returns text. Tools and the watcher call these methods. They do not change the source file. Oversize, linked, invalid, or missing files raise rather than returning partial contents. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`Storage`](../../../Code/src/encore_agent/memory/storage.py#L11), [`initialize`](../../../Code/src/encore_agent/memory/storage.py#L15), and [`write_json`](../../../Code/src/encore_agent/memory/storage.py#L31)

The constructor stores `ProjectAccess`. `initialize()` checks all managed paths, creates `.agent/` subdirectories, and seeds `state.json`, `experiment_lineage.json`, and `research_knowledge_map.json` only when absent. `write_json(name, value)` writes a UTF-8 temporary file in `.agent/`, flushes and calls `fsync`, then replaces the target. The runtime and monitors call these methods. Serialization or filesystem errors propagate. This storage has no schema migration for every record type, no retention limit, and no multi-process transaction. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

### [`utc_now`](../../../Code/src/encore_agent/harness/logging.py#L9), [`EventLog`](../../../Code/src/encore_agent/harness/logging.py#L13), and [`record`](../../../Code/src/encore_agent/harness/logging.py#L17)

`utc_now()` returns an ISO UTC timestamp. `EventLog(access)` stores the project boundary. `record(event, **details)` appends one JSON line to `.agent/logs/events.jsonl`. It rejects a hard-linked log. Callers supply event names and details. File contents are not normally logged, but paths and identifiers are. There is no rotation or retention policy. Filesystem and JSON errors propagate. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py).

### [`cli.main`](../../../Code/src/encore_agent/cli.py#L9) and module entry point

`main(argv=None)` parses `scan`, `watch-pdfs`, `watch-literature`, `retry-failed-literature`, and `investigate`. It calls the matching runtime function and returns an exit code. Scan and investigate can print JSON; investigate otherwise prints a short action trace. Common `OSError` and `ValueError` errors print to stderr and return 1. An incomplete scan or non-finished investigation can return 2. [`__main__.py`](../../../Code/src/encore_agent/__main__.py) calls `main()` for `python -m encore_agent`. [`pyproject.toml`](../../../Code/pyproject.toml) defines the installed `encore-agent` command. Tests: [`test_foundation.py`](../../../Code/tests/test_foundation.py).

## Other metadata functions and data types

The following functions support metadata drafts or legacy APA sections. They are present in the source, but the current Literature monitor builds its index through `_write_paper_index`. Do not assume that these helpers run during each watched-paper investigation.

| Function or type | Input, output, logic, caller, state, error, and test evidence |
| --- | --- |
| [`Evidence`](../../../Code/src/encore_agent/tools/paper_metadata.py#L18), [`PublicationDate`](../../../Code/src/encore_agent/tools/paper_metadata.py#L23), [`PaperMetadata`](../../../Code/src/encore_agent/tools/paper_metadata.py#L29) | Typed dictionaries for a draft title, authors, publication date, page quotes, and conflicts. They have no runtime methods or state change. `validate_metadata` and `render_markdown` consume them. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`ValidationResult`](../../../Code/src/encore_agent/tools/paper_metadata.py#L38), [`valid`](../../../Code/src/encore_agent/tools/paper_metadata.py#L43) | Immutable errors and missing-field tuples. `valid` is true when errors are empty, even when fields are missing. It does not give a Jev judgment. Caller: `render_markdown` and tests. No state change. |
| [`_nonempty_text`](../../../Code/src/encore_agent/tools/paper_metadata.py#L226) | Takes any object; returns true only for a nonblank string. Caller: draft validation. No state change. |
| [`_valid_date`](../../../Code/src/encore_agent/tools/paper_metadata.py#L230) | Takes any object; checks exact keys `value`, `precision`, `type`, a valid calendar date, and stated precision. Returns Boolean. Caller: draft validation. No state change. |
| [`validate_metadata`](../../../Code/src/encore_agent/tools/paper_metadata.py#L249) | Takes a candidate object and a map of numbered page text. Returns `ValidationResult`. Checks exact fields, value types, supporting quote lists, valid page references, and quote presence after whitespace collapse. It does not judge semantic relevance or author completeness. Caller: `render_markdown` and tests. No write. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`_markdown_text`](../../../Code/src/encore_agent/tools/paper_metadata.py#L309) | Takes text and returns one-line HTML/Markdown-safe text. It escapes HTML, backslashes, backticks, asterisks, and brackets. Caller: index and draft renderers. No write. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`format_vancouver_citation`](../../../Code/src/encore_agent/tools/paper_metadata.py#L318) | Takes a verified Crossref-style record and returns a Vancouver-style string. It uses family names and given-name initials, the first six authors plus `et al` when needed, journal short title when available, date, volume, issue, page or article number, and DOI URL. Invalid DOI raises `ValueError`. Caller: `_write_paper_index`. No direct write. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`render_markdown`](../../../Code/src/encore_agent/tools/paper_metadata.py#L352) | Takes `PaperMetadata`, page text, and PDF path. Validates structure, then returns a single-paper review draft with evidence and unresolved fields. It writes no file. Current watcher does not call it. Bad metadata raises `ValueError`. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`_paper_id`](../../../Code/src/encore_agent/tools/paper_metadata.py#L389) | Takes a project-relative PDF path and returns SHA-256 of its UTF-8 path. Rejects traversal, drives, non-PDF paths, and unsafe characters. Callers: APA section helpers. No write. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`render_apa_section`](../../../Code/src/encore_agent/tools/paper_metadata.py#L399) | Takes APA text, source path, byte size, and modified time. Returns one marked Markdown section. It validates citation and nonnegative file signature. Current index writer does not call it. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |
| [`parse_apa_sections`](../../../Code/src/encore_agent/tools/paper_metadata.py#L413) | Takes Markdown and returns a map of valid marked sections. It checks matching begin/end IDs, source path, and citation. Malformed or duplicate sections raise `ValueError`. Current watcher does not call it. Tests: [`test_paper_import.py`](../../../Code/tests/test_paper_import.py). |

## Verification status

The offline suite ran during the read-only audit: 92 tests ran, 2 skipped. No live Nebius, Crossref, or OpenAlex request ran. This documentation-only step did not run the tests again. Source files, configuration, and research records were not changed.
