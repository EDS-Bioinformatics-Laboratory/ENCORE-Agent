# Data and persistence: Version 1

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. The structures below come from the inspected Python code and local saved records. Example values are illustrative; they are not new project data.

## Storage map

| Path in selected project | Data and owner | Restart behavior | Source |
| --- | --- | --- | --- |
| `.agent/state.json` | Schema version and project root; `Storage` seed | Kept if present | [`Storage.initialize`](../../../Code/src/encore_agent/memory/storage.py#L15) |
| `.agent/experiment_lineage.json`, `.agent/research_knowledge_map.json` | Empty seeded nodes and edges; no active scientific writer | Kept if present | [`Storage.initialize`](../../../Code/src/encore_agent/memory/storage.py#L15) |
| `.agent/scans/<id>.json`, `.agent/scans/latest.json` | Full inventory reports | Saved across runs; latest is replaced | [`scan`](../../../Code/src/encore_agent/harness/runtime.py#L27) |
| `.agent/literature/watch_state.json` | State for the separate `watch-pdfs` command | Saved across restarts | [`watch_pdfs`](../../../Code/src/encore_agent/harness/runtime.py#L367), [`reconcile_pdfs`](../../../Code/src/encore_agent/monitoring/scanner.py#L52) |
| `.agent/literature/monitor_state.json` | Literature monitor observations, processed hashes, ignored startup files, retries | Saved across restarts | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| `.agent/literature/<sha256>.json` | One saved investigation per PDF content hash | Saved across restarts | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) |
| `.agent/logs/events.jsonl` | Append-only JSON event lines | Saved across restarts; no rotation | [`EventLog.record`](../../../Code/src/encore_agent/harness/logging.py#L17) |
| `<Literature>/Paper_Metadata.md` | Agent-owned index of saved records | Rebuilt from saved JSON | [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413) |
| `<Literature>/Open Access/`, `<Literature>/Closed Access/` | Filed PDFs with digest-suffixed names | Files stay after monitor stops | [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470) |

`Storage.write_json` writes a temporary file, flushes it, calls `fsync`, then replaces the JSON target. The Markdown writer uses a similar temporary-file replacement. This protects an individual file write. It does not make the PDF move, JSON update, and Markdown update one transaction. See [`Storage.write_json`](../../../Code/src/encore_agent/memory/storage.py#L31), [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413), and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470).

## Investigation state in memory

[`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260) keeps `history`, compact model observations, omitted-observation count, `page_reads`, and `crossref_lookups`. Each history step has `choice`, `status`, and `observation`. The initial evidence must be a dictionary of at most 4,000 serialized characters. The context sent to the model contains `initial`, compact `history`, `older_observations_omitted`, `allowed_actions`, and `remaining_steps`. `run_literature_step` also adds `source_pdf` before calling the selector. The full history is returned; the compact history is only model context.

An investigation result has `status`, `history`, `page_reads`, `crossref_lookups`, and `missing_fields`. Blocked results can also have `reason`. Status can be `finished`, `incomplete`, `blocked`, or `limit_reached`. In this code, `page_reads` increases after every observed non-finish action, even a DOI search or Crossref lookup. Do not interpret it as a count of distinct PDF pages. See [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py#L260).

## Model proposal

The model returns one object with exactly four keys:

```json
{
  "action": "crossref_lookup",
  "arguments": {"doi": "10.1234/example", "page_number": 1},
  "reason": "Check this DOI against Crossref.",
  "missing_fields": ["doi"]
}
```

This is a **model proposal**, not a verified fact. Python checks the schema, the action arguments, and the state-dependent allowed set. The model's `missing_fields` list is not the final record of missing data. See [`_validate_action`](../../../Code/src/encore_agent/agents/literature_agent.py#L119), [`_proposal_error`](../../../Code/src/encore_agent/harness/runtime.py#L178), and [`_literature_missing_fields`](../../../Code/src/encore_agent/harness/runtime.py#L200).

## DOI evidence and bibliographic record

[`find_doi_candidates`](../../../Code/src/encore_agent/tools/paper_metadata.py#L62) returns items with `doi`, `url`, one-based `page`, and a nearby `quote`. [`PdfReaderTool.read_pdf_page`](../../../Code/src/encore_agent/tools/pdf_reader.py#L48) can add `metadata_doi_candidates` when PDF subject and first-page Crossmark annotation agree. A candidate is an observation, not paper identity.

After Crossref lookup, `verification` has `status`, `context`, and `page_number`. `verified` means the DOI passed the current lightweight provenance policy and Crossref resolved the same DOI. `needs_review` means the text or metadata context did not establish paper identity. `comparison` holds diagnostic title, author, and journal checks; `candidate_match` is not required for completion. See [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py#L47), [`check_doi_provenance`](../../../Code/src/encore_agent/tools/paper_metadata.py#L97), and [`compare_crossref_to_pdf`](../../../Code/src/encore_agent/tools/paper_metadata.py#L137).

[`CrossrefTool.lookup`](../../../Code/src/encore_agent/tools/crossref.py#L65) returns `doi`, `apa_citation`, and a selected `metadata` object. Selected fields include title, authors, container title, publication dates, volume, issue, pages, article number, type, and license. This is **external-source metadata**. It can be incomplete or incorrect. The APA citation is Crossref's formatted text. The Markdown index also creates a Vancouver-style citation from these fields. See [`METADATA_FIELDS`](../../../Code/src/encore_agent/tools/crossref.py#L29) and [`format_vancouver_citation`](../../../Code/src/encore_agent/tools/paper_metadata.py#L318).

[`OpenAlexTool.lookup`](../../../Code/src/encore_agent/tools/openalex.py#L33) returns `status`, `oa_type`, `oa_url`, and `source=OpenAlex`. `status` is `open_access`, `closed_access`, or `unknown`. The OA type is one of gold, green, hybrid, bronze, diamond, closed, or unknown. A provider `is_oa=false` maps to `closed_access`. This is an **OpenAlex classification**, not proof that no accessible copy exists anywhere. Missing DOI, missing provider record, or lookup failure yields `unknown`. The model does not set these fields.

The [`PaperMetadata`](../../../Code/src/encore_agent/tools/paper_metadata.py#L29) draft type has title, authors, publication date, page quotes, and conflicts. [`validate_metadata`](../../../Code/src/encore_agent/tools/paper_metadata.py#L249) checks structure and quote presence. [`render_markdown`](../../../Code/src/encore_agent/tools/paper_metadata.py#L352) can format a draft. The current Literature monitor does **not** use this draft type to build its shared index. Jev is named in its draft output, but no Jev call runs in the inspected code.

## Saved Literature monitor state

The monitor state is a version-1 JSON object with `observed`, `processed`, `ignored`, and `retry`. `observed` maps a PDF path to a signature `[size_bytes, modified_ns]` and `first_seen_ns`. `processed` maps a SHA-256 content hash to a record path. `ignored` holds signatures for PDFs present at first start. `retry` marks selected digests for one new investigation. See [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536).

The monitor waits for a stable signature across one polling interval. It checks PDF header, trailer, and parseability before dispatch. After investigation, it checks the file signature and hash again. A saved content hash normally prevents another investigation after restart. A changed file has a new hash and can become new work. An agent-moved file retains the saved hash, so it does not start another investigation. Existing PDFs at the first monitor start are ignored until changed or explicitly retried where applicable. See [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536).

A saved record contains `schema_version`, `source_pdf`, `sha256`, `investigated_at`, and `investigation`. A successful filing can add `filing_target` and update `source_pdf` to the new path. The record name is the content hash, so a second copy with the same bytes refers to the same investigation. This is a content bookmark, not a paper-identity database. See [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536) and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470).

## Markdown and logs

The shared Markdown file starts with `<!-- ENCORE AGENT-MANAGED PAPER METADATA v1 -->`. The writer refuses an existing file without that marker. For each `processed` record, it writes either a Crossref-based bibliographic section or an `Unknown` section. A verified record can appear even if its task status is blocked; `_verified_paper` looks at verification, while filing also requires `finished`. This difference explains why a saved paper can have bibliographic data in Markdown but remain outside the OA folders. The writer uses the saved `source_pdf` for `Current PDF`. See [`_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L407), [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413), and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py#L470).

Each event-log line contains UTC `time`, an `event` name, and caller-supplied details. Examples include file reads, PDF page reads, Crossref and OpenAlex lookups, `PAPER_ADDED`, rejected actions, saved investigations, and filing errors. The log normally stores paths, identifiers, counts, and codes. It does not store full page text. It has no retention or rotation rule. The monitor does not remove saved records or Markdown sections when a PDF disappears. See [`EventLog.record`](../../../Code/src/encore_agent/harness/logging.py#L17), [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py#L536), and [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py#L413).
