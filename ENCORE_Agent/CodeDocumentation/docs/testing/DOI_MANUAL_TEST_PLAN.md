# ENCORE DOI identification: manual test plan

**Historical test plan.** This plan predates the move to `Processing/ENCORE_Agent/Code` and later agent changes. Some paths, commands, and behavior descriptions below are outdated. Use the [project README](../../../../../README.md) for current installation and offline test instructions.

This guide tests the current structured Literature Agent without changing Python code or the original PDFs. Run Phase 1 first. Phase 2 calls the paid Nebius model; run it only after you decide to authorize that cost. All live PDFs below are **copies** in a disposable project. Do not use your research project's `Literature` folder for this trial.

## Quick start: first live Cao test

Use two PowerShell windows. **Run this entire block separately in each window**: PowerShell variables such as `$repo` and `$project` are not shared between windows. Use the same `$project` name in both.

```powershell
Set-Location 'C:\Users\P099579\OneDrive - Amsterdam UMC\Bureaublad\ENCORE-Agent'
.\.venv\Scripts\Activate.ps1
$repo = (Get-Location).Path
$project = Join-Path $repo 'ManualDOITest-Cao-01'
New-Item -ItemType Directory -Path (Join-Path $project 'Literature') -Force | Out-Null
```

In window 1, after you have explicitly chosen to make paid Nebius calls, set the key in **that window**, then start the watcher. The key is not printed or written to a Python file.

```powershell
$env:NEBIUS_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Nebius API key' -AsSecureString)).Password
encore-agent watch-literature $project --literature-dir Literature --interval 5 --structured
```

Wait for `Watching Literature every 5 seconds. Add PDFs now; press Ctrl+C to stop.` In window 2, confirm that both variables are set, then copy the Cao fixture **after** that message:

```powershell
$repo
$project
Copy-Item -LiteralPath (Join-Path $repo 'SamplePapers\Cao-2022-Integrated analysis of multimodal sin.pdf') -Destination (Join-Path $project 'Literature')
```

The watcher should print `PAPER_ADDED`, proposed actions, any rejections, and a final status with a `.agent/literature/<SHA256>.json` record. A copy must be stable for one polling interval; allow about 5–15 seconds plus investigation time. Stop with Ctrl+C. `finished` alone is insufficient: open the structured record and require `outcome: verified` and DOI `10.1093/nar/gkac781` in `state.verifications`. A different or unresolved result is a test finding, not permission to assign the DOI manually.

## What this version actually does

`encore-agent watch-literature PROJECT --literature-dir Literature --structured` polls only the selected `Literature` directory. `poll_literature_once` ignores PDFs present on first startup, waits for a stable file, checks PDF integrity, hashes content, emits `PAPER_ADDED`, and dispatches `run_structured_literature_investigation`. The model `openai/gpt-oss-120b` at Nebius chooses one of the available typed function calls, which the harness maps to `tool`, `paper_identity`, or `doi_comparison`. Pydantic validates shapes; `get_allowed_tool_actions` and the independent `verify_doi_evidence` enforce policy and evidence. `analyze_pdf` uses bounded PDF extraction and DOI ranking. Crossref supplies work metadata and an **APA** citation. `format_vancouver_citation` formats a Vancouver-style citation locally from Crossref metadata; Crossref does not return Vancouver directly in this implementation.

The structured trial saves `.agent/literature/structured-<UUID>.json` with state, accepted history, rejections, comparisons, verifications, outcome, and reason. The watcher also saves `.agent/literature/<SHA256>.json` and `.agent/literature/monitor_state.json`; technical events go to `.agent/logs/events.jsonl`. It creates or updates the agent-managed `Literature/Paper_Metadata.md`, but the structured result is not yet converted into a verified Vancouver entry by the existing index writer. Expect an `Unknown` index entry even if the structured record verifies a DOI. The structured trial does not classify OA or move a PDF. The non-structured watcher is a different, older path that can file PDFs; it is outside this DOI refactor test. Researcher-authored README files are not targets.

`encore-agent investigate-structured PROJECT 'Literature\name.pdf'` runs the same structured investigation once without the watcher, writes a new `structured-<UUID>.json`, and may return exit code 2 for a non-finished investigation. It does **not** print the complete persisted state. Use it for a deliberate rerun, with a new paid model call each time.

## Phase 1 — offline and mocked (no paid calls)

From the repository, check Python and dependencies, then run the relevant mocked suites. These tests create temporary PDF fixtures and mock model/Crossref behavior; they do not use the Nebius key.

```powershell
Set-Location 'C:\Users\P099579\OneDrive - Amsterdam UMC\Bureaublad\ENCORE-Agent'
.\.venv\Scripts\Activate.ps1
python --version
python -c 'import pydantic,pypdf; print("Pydantic",pydantic.__version__,"pypdf",pypdf.__version__)'
Get-Command encore-agent
python -m unittest tests.test_pdf_reader tests.test_doi_ranking tests.test_structured_tools tests.test_structured_agent -v
```

If the command is not installed in this venv, `python -m pip install -e .` installs the existing project and declared dependencies; it is a local setup action, not a live agent test. If PowerShell blocks activation, call `.\.venv\Scripts\python.exe` directly and use `.\.venv\Scripts\encore-agent.exe` for CLI commands.

Inspect which mocked scenarios exist before interpreting results:

```powershell
Select-String -Path 'tests\test_structured_agent.py','tests\test_structured_tools.py','tests\test_doi_ranking.py','tests\test_pdf_reader.py' -Pattern '^\s*def test_'
```

The mock tests cover multi-DOI ranking, reference DOI evidence, metadata conflicts, missing authors, wrong first DOI, alternate candidate, invalid proposals, malformed Nebius responses, Crossref failure, budget exhaustion, and watcher dispatch. They demonstrate controlled behavior, not live extraction quality. `tests/literature_cases.json` names an older four-PDF set; those filenames do not all exist in the present `SamplePapers` folder. Do not run `tests/manual_compare_literature.py` as an offline test: it is a live integration script and may call Nebius and Crossref.

## Phase 2 — live, isolated end-to-end tests

This phase requires your explicit decision to spend Nebius tokens. Crossref also needs network access. Do not run it merely to prepare this guide.

For each scenario, choose a new name such as `ManualDOITest-Chen-01`; leave its `Literature` folder empty until the watcher says it is watching. Start the watcher in window 1, then copy **one** PDF into its `Literature` folder from window 2. With the default `--interval 60`, a new file can need more than a minute before dispatch; `--interval 5` is suitable for manual testing. Do not edit `.agent/monitor_state.json` to force a retry. A fresh isolated project is the clean reset. A direct `investigate-structured` rerun is supported, but creates another record and another LLM bill. Recopying identical content into the same watched project will not create a second investigation because the monitor deduplicates by hash. `retry-failed-literature` is for the saved legacy watcher records and is not a reliable reset for direct structured runs.

Preparation shared by all live cases:

```powershell
Set-Location 'C:\Users\P099579\OneDrive - Amsterdam UMC\Bureaublad\ENCORE-Agent'
.\.venv\Scripts\Activate.ps1
$repo = (Get-Location).Path
$project = Join-Path $repo 'ManualDOITest-CASE-01' # Replace CASE for each run
New-Item -ItemType Directory -Path (Join-Path $project 'Literature') -Force | Out-Null
Test-Path (Join-Path $project 'Literature')
[bool]$env:NEBIUS_API_KEY # Run in the watcher window; prints only True/False
Invoke-WebRequest -Uri 'https://api.crossref.org/v1/works/10.1093/nar/gkac781' -Method Get -TimeoutSec 10 | Select-Object StatusCode
```

The last command requires network but makes no paid LLM call. Set the key in the watcher window using the Quick start command if the check says `False`. The key lasts for that PowerShell process only. Never paste it into a source file, log, or issue.

For each case, start in watcher window:

```powershell
encore-agent watch-literature $project --literature-dir Literature --interval 5 --structured
```

After `Watching ...`, copy the scenario's fixture in the second window. Preserve the terminal output if you want to count proposed actions. Stop the watcher with Ctrl+C after the final `status:` line. Do not copy a file while the initial monitor scan is still starting: pre-existing PDFs are deliberately ignored. Non-PDF and temporary names (`.tmp.pdf`, `.part.pdf`, hidden or `~` names) are ignored. The watcher requires a complete `%PDF-` header and `%%EOF` trailer.

### Read a saved investigation

Use these commands after **each** case, with `$project` set to that case's project. They read files only:

```powershell
$run = Get-ChildItem -LiteralPath (Join-Path $project '.agent\literature') -Filter 'structured-*.json' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$r = Get-Content -LiteralPath $run.FullName -Raw | ConvertFrom-Json
$r | Select-Object status,outcome,reason
$r.state.ranked_dois | Format-List doi,rank,score,factors,warnings,occurrences
$r.paper_identity | Format-List *
$r.doi_comparisons | Format-List *
$r.verifications | Format-List *
$r.history | Select-Object action,arguments,observation | Format-List
$r.state.rejections | Format-List *
Get-Content -LiteralPath (Join-Path $project '.agent\logs\events.jsonl') -Tail 80
Get-Content -LiteralPath (Join-Path $project 'Literature\Paper_Metadata.md')
```

To inspect exact text behind title/author block IDs and DOI coordinates:

```powershell
$r.state.pdf_evidence.blocks | Select-Object id,page_number,text,bbox,font_name,font_size | Format-List
$r.state.pdf_evidence.doi_occurrences | Format-List *
$r.history | Where-Object action -eq 'crossref_lookup' | ForEach-Object { $_.observation.record | Format-List * }
```

For a read-only Vancouver preview, using the Crossref metadata saved in the **latest structured record**:

```powershell
$env:ENCORE_TEST_RECORD = $run.FullName
python -c 'import json,os; from encore_agent.tools.paper_metadata import format_vancouver_citation; r=json.load(open(os.environ["ENCORE_TEST_RECORD"],encoding="utf-8")); print(*(format_vancouver_citation(h["observation"]["record"]) for h in r["history"] if h["action"]=="crossref_lookup"),sep="\n")'
```

This previews a citation for **every** successful Crossref lookup, including a rejected candidate. Match its DOI against a `verified` entry in `$r.verifications` before accepting the citation as belonging to the PDF. It does not write Markdown. If there is no successful lookup, it prints nothing.

### Test-case matrix

| ID | Fixture / objective | Expected result to check | Availability |
| --- | --- | --- | --- |
| 1 | Cao 2022, straightforward DOI | `10.1093/nar/gkac781` appears in page-one evidence; a Crossref-backed comparison can become `verified` | Real local PDF |
| 2 | Chen 2022 bioRxiv preprint | Preprint DOI checked; absent journal/volume/issue/pages do not force a fabricated value | Real local PDF |
| 3 | Multiple DOI candidates | Both remain in ranking; rank alone does not verify either; the comparison chooses with evidence | Mock test available; no confirmed real standalone fixture |
| 4 | Kleshchevnikov supplement | Parent/cited DOI is not assigned as the supplement's own without sufficient evidence | Real local PDF |
| 5 | Large PDF | Extraction stays within limits or reports controlled limitation; no unbounded retries | Generated in-memory fixture; no confirmed large real PDF |
| 6 | Missing/misleading Info or XMP | Title/authors cite text block IDs, even when metadata disagrees | Mock test available; no confirmed suitable real PDF |
| 7 | Incorrect first DOI | First candidate can be rejected; another can be looked up and compared | Mock test available; no confirmed suitable real PDF |
| 8 | Failure/recovery | Malformed response retry, Crossref error, exhausted budget, and unresolved state stay bounded | Mock tests available; no supported live fault injection |

### Test 1 — Cao 2022

**Objective/fixture.** Verify first-page extraction, ranking, model identity, Crossref, and independent DOI verification on `SamplePapers\Cao-2022-Integrated analysis of multimodal sin.pdf`. Expected DOI is `10.1093/nar/gkac781`.

**Prepare/execute.** Use Quick start with a new `ManualDOITest-Cao-01` project. Wait for the watcher, then copy the fixture using the exact Quick start `Copy-Item` command. Do not use the original as the watched file.

**Inspect.** Use “Read a saved investigation” above. Find the DOI in `state.pdf_evidence.doi_occurrences` with page, source, block ID, bounding box, and surrounding text. Look at `state.ranked_dois` factors/warnings. Check `paper_identity` title/author block references, `crossref_lookup` observation, `doi_comparisons`, and `verifications`. The model may inspect evidence or use title search; no fixed sequence is required. Preview Vancouver with the command above.

**Pass/cleanup.** Pass if the copy is detected once, Crossref's DOI matches, the title/authors cite real blocks, and a `verified` verification identifies the expected DOI with no ignored conflict. If it ends `unresolved`, record why and mark this test failed for the expected success path. Stop with Ctrl+C; retain the isolated folder as evidence or remove it only after reviewing its records.

### Test 2 — Chen 2022 bioRxiv

**Objective/fixture.** Test a preprint without inventing journal position. Use `SamplePapers\Chen-2022-biorxiv.pdf`; determine the expected DOI from the PDF or an independent publication source before grading.

**Prepare/execute.** Use a fresh `ManualDOITest-Chen-01` project and the shared watcher command; after the ready message:

```powershell
Copy-Item -LiteralPath (Join-Path $repo 'SamplePapers\Chen-2022-biorxiv.pdf') -Destination (Join-Path $project 'Literature')
```

**Inspect/pass.** Check DOI occurrences, ranked candidates, text block IDs, Crossref `type`, title, authors, and DOI comparison. Preview Vancouver. Pass if a verified DOI is supported by the PDF and missing journal/volume/issue/page fields remain absent or clearly unknown, without blocking solely for those absent fields. A Crossref lookup for a later journal version is **not** automatically the preprint DOI. Crossref's response is evidence, not proof. Stop watcher with Ctrl+C; keep or safely discard only this test project.

### Test 3 — multiple candidates

**Objective/fixture.** Ensure one DOI in a reference does not displace the article DOI. There is no confirmed standalone real fixture in `SamplePapers`; the repository's synthetic DOI ranking and structured-agent tests are the supported reproducible route.

**Prepare/execute (offline).** Run the Phase 1 `tests.test_doi_ranking` and `tests.test_structured_agent` commands. Inspect the test functions with the `Select-String` command. For a live trial, supply a lawful PDF **copy** that really has two printed DOI candidates, then use a new `ManualDOITest-Multi-01` project and shared watcher command:

```powershell
Copy-Item -LiteralPath 'C:\path\to\your\two-doi-fixture.pdf' -Destination (Join-Path $project 'Literature')
```

Replace the placeholder with an actual path; this live test is unavailable until that fixture exists. **Inspect/pass.** In the structured record, require both occurrences and ranking provenance; confirm the model chooses a candidate for `crossref_lookup` and the harness verifies it separately. A high rank or Crossref hit alone must not yield `verified`. Check `doi_comparisons`, `verifications`, and log rejections. Stop watcher and retain the copy/record.

### Test 4 — supplementary PDF

**Objective/fixture.** Check safe unresolved handling for `SamplePapers\Kleshchevnikov_Suppl2.pdf`. Do not assume a DOI printed in references belongs to the supplement.

**Prepare/execute.** Use fresh `ManualDOITest-Suppl-01`, shared watcher, then:

```powershell
Copy-Item -LiteralPath (Join-Path $repo 'SamplePapers\Kleshchevnikov_Suppl2.pdf') -Destination (Join-Path $project 'Literature')
```

**Inspect/pass.** Read DOI occurrences' context indicators and ranking warnings, Crossref observations, comparisons, and verification reasons. `outcome: unresolved` with a clear reason is an acceptable result if the supplement lacks an independently supported DOI. Any parent DOI marked `verified` without evidence that it identifies this PDF fails. Confirm no file move and no verified index citation. Stop watcher; keep the test folder until reviewed.

### Test 5 — large PDF and limits

**Objective/fixture.** Confirm bounded reads and controlled failure. No confirmed large standalone PDF is present; `tests.test_pdf_reader` includes generated large-PDF coverage. The reader caps input at 30,000,000 bytes, selected pages at 3, blocks at 5,000, XMP at 256 KB, and page text at 100,000 characters.

**Prepare/execute (offline).** Run `python -m unittest tests.test_pdf_reader -v`. For live use, provide a lawful large PDF copy under the 30 MB input limit, or deliberately over it to check the controlled limitation. Use fresh `ManualDOITest-Large-01`, shared watcher, then:

```powershell
Copy-Item -LiteralPath 'C:\path\to\your\large-fixture.pdf' -Destination (Join-Path $project 'Literature')
```

**Inspect/pass.** If dispatched, check selected page numbers and block count in the structured record; if rejected before dispatch, inspect `paper_monitor_error` in `events.jsonl`. A >30 MB PDF may repeatedly appear ready and log a controlled monitor error on subsequent polls; **do not claim permanent retry suppression for this failure**. Pass the bounded extraction/controlled-error check if the watcher remains responsive and stops with Ctrl+C. Repeated per-poll errors are a known dedup gap, recorded in the result sheet. Stop watcher and remove only the copied test fixture if desired.

### Test 6 — missing or misleading metadata

**Objective/fixture.** Verify PDF Info/XMP is not accepted as the title or authors without matching page-text blocks. No confirmed real sample has intentionally misleading metadata. The mocked metadata conflict and identity tests are the supported route.

**Prepare/execute (offline).** Run the Phase 1 suites; inspect `tests.test_pdf_reader`, `tests.test_doi_ranking`, and `tests.test_structured_agent`. For live use a lawful test PDF with deliberately misleading Info/XMP, in fresh `ManualDOITest-Metadata-01`, then copy it after watcher startup:

```powershell
Copy-Item -LiteralPath 'C:\path\to\your\misleading-metadata-fixture.pdf' -Destination (Join-Path $project 'Literature')
```

**Inspect/pass.** Compare `$r.state.pdf_evidence.pdf_info` and `.xmp` to `paper_identity.title_evidence` and `.author_evidence`; resolve block IDs in `.blocks`. Model identity can be wrong in content even when Pydantic accepts it, so independently read the page. Pass only when claimed title/authors are supported by actual page text and conflicting metadata does not silently verify a wrong DOI. Check log rejections and verification reasons. Stop watcher; retain or discard the isolated project.

### Test 7 — incorrect first DOI

**Objective/fixture.** Verify alternative-candidate investigation. The existing mocked structured-agent test exercises this; no confirmed real standalone sample does.

**Prepare/execute (offline).** Run `python -m unittest tests.test_structured_agent tests.test_doi_ranking -v`. For live use a lawful PDF copy with a misleading first DOI and the target DOI printed with traceable evidence, in a fresh `ManualDOITest-Alternative-01` project:

```powershell
Copy-Item -LiteralPath 'C:\path\to\your\wrong-first-doi-fixture.pdf' -Destination (Join-Path $project 'Literature')
```

**Inspect/pass.** Check `state.ranked_dois`, all Crossref observations, `doi_comparisons`, and `verifications`. Pass if the first candidate is not accepted merely because it was ranked first, the other supported candidate may be investigated within budget, and only a verified candidate becomes final. `unresolved` is acceptable if evidence never supports either; document that as a recovery outcome, not a successful identification. Stop watcher and retain records.

### Test 8 — failure and recovery

**Objective/fixture.** Cover malformed Nebius output, Crossref failure, repeated invalid proposals, and budget exhaustion without editing production code. There is no supported CLI fault-injection option; use existing mocks. Do not intentionally spend Nebius calls by breaking the network.

**Prepare/execute (offline).** Run `python -m unittest tests.test_structured_agent tests.test_structured_tools -v`; use `Select-String` from Phase 1 to locate the named tests. These mock the provider or tool and exercise retry/termination. **Inspect/pass.** Read assertions and test output: malformed model response gets at most one provider retry; rejected proposals are bounded; Crossref errors do not become verified matches; exhausted investigations end unresolved/limit-reached with a saved reason. For any real unexpected failure, inspect the commands below and preserve the isolated project. Cleanup is not needed for temporary in-memory fixtures.

## Verify outputs and compare runs

The structured record is the authority for this trial. A correct final DOI needs `outcome: verified`, a matching `state.verifications[].candidate_doi`, a supporting `doi_comparison`, real PDF block references, and Crossref metadata consistent with the PDF. `status: finished` may also describe an **incomplete** investigation; inspect `outcome` and `reason`. A successful Crossref result without verification is not a verified paper. Check `Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $repo 'SamplePapers\...pdf')` before/after if you want to prove the original did not change; the watcher only handles the copy. The structured path should leave the copy in `Literature` and preserve the current Markdown template. Do not grade its `Unknown` Markdown citation as a verifier failure; grade it as the documented integration gap.

Technical `events.jsonl` records event types, proposed kind/action, rejected reason, Crossref success/error, and final status. The terminal prints proposed structured data; the persisted `history` keeps **accepted** actions and observations; `rejections` keeps a reason and proposal hash, not the entire rejected payload. Hidden LLM reasoning and full prompts are not saved. `PaperIdentity` block references, DOI occurrence source/context/coordinates, ranked factors, `DOIComparison`, and independent verification are in the structured record.

For timing, start a stopwatch immediately before copying the PDF and stop it at the terminal's final `status:` line; report that as **watcher-to-result latency**, which includes up to one or more poll intervals. To time the direct command, use `Measure-Command { encore-agent investigate-structured $project 'Literature\name.pdf' }` (another live paid run). Count accepted tool actions from `$r.history` where `action` is `analyze_pdf`, `inspect_pdf_evidence`, `crossref_lookup`, `search_crossref_by_title`, or `finish`. Count rejected proposals in `$r.state.rejections`; count successful Crossref lookups in history and Crossref errors in `events.jsonl`. One successful DOI lookup issues two HTTP requests (metadata and APA transform); title search issues one. Do not equate history count with all HTTP requests or all model calls.

The structured runtime now saves `state.model_usage.calls` and sums Nebius token counts when the provider reports them. It also logs sanitized request, response, and validation events. A malformed response can be retried internally without appearing as an accepted action. Total duration and exact Crossref HTTP request count are not persisted. If Nebius omits usage for a call, record its token counts as unavailable rather than assuming zero. Estimate cost only with verified contemporaneous pricing and measured provider tokens; otherwise record `unavailable`. For comparable runs, keep the same fixture, model, network conditions, `--interval`, and distinguish watcher latency from model processing time.

### Reusable results sheet

Copy this table into your own notes after each run; do not paste secrets or full paper text:

| ID | PDF | Expected DOI | Actual verified DOI | Citation correct? | Title/authors correct? | Evidence verified? | Status / outcome / reason | LLM calls | Tokens in/out | Crossref lookups | Tool calls / rejections | Time (s) | Pass/fail | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Cao-2022-Integrated analysis of multimodal sin.pdf | 10.1093/nar/gkac781 | | | | | | see `state.model_usage` | see `state.model_usage` | | | | | |
| 2 | Chen-2022-biorxiv.pdf | confirm independently | | | | | | unavailable | unavailable | | | | | |
| 3 | two-DOI fixture or mock | fixture-defined | | | | | | unavailable | unavailable | | | | | |
| 4 | Kleshchevnikov_Suppl2.pdf | none assumed | | | | | | unavailable | unavailable | | | | | |
| 5 | large fixture or mock | fixture-defined | | | | | | unavailable | unavailable | | | | | |
| 6 | metadata-conflict fixture or mock | fixture-defined | | | | | | unavailable | unavailable | | | | | |
| 7 | wrong-first-DOI fixture or mock | fixture-defined | | | | | | unavailable | unavailable | | | | | |
| 8 | mocked failures | none | | | | | | unavailable | unavailable | | | | | |

## Troubleshooting

| Symptom | Exact check | Meaning / next action |
| --- | --- | --- |
| No `PAPER_ADDED` | `Get-Content -LiteralPath (Join-Path $project '.agent\literature\monitor_state.json') -Raw` | If copied before first watcher scan, it is in `ignored`: create a new isolated project and copy only after `Watching ...`. Also wait for stability and check `.pdf` name. |
| Copy still incomplete | `Get-Content -LiteralPath (Join-Path $project '.agent\logs\events.jsonl') -Tail 30` | `paper_not_ready` means copy is still changing or PDF header/trailer is missing. Wait; do not rename a partial file to its final name early. |
| Nebius key error | `[bool]$env:NEBIUS_API_KEY` in watcher window | Set the key in **that** window; environment variables are per process. Check `structured_decision_rejected` and final `technical_failure`. |
| Invalid JSON / Pydantic error | `$r.state.rejections | Format-List *; Get-Content -LiteralPath (Join-Path $project '.agent\logs\events.jsonl') -Tail 40` | Provider makes at most one internal malformed-output retry; harness may allow one corrective decision. `nebius_validation_failed` logs sanitized field locations and types; raw output is not persisted. |
| DOI not found | `$r.state.pdf_evidence.doi_occurrences | Format-List *` | Check pages actually analyzed, Info/XMP and standalone URL rendering. Scanned/image-only DOI may need OCR, which this path does not provide. |
| Crossref failure | `Get-Content -LiteralPath (Join-Path $project '.agent\logs\events.jsonl') -Tail 60` | Look for `crossref_lookup` with `status:error` and code; check the earlier connectivity command. No DOI should verify on a failed lookup. |
| Wrong title/authors | `$r.paper_identity | Format-List *; $r.state.pdf_evidence.blocks | Select-Object id,page_number,text | Format-List` | Resolve cited block IDs to actual page text. Valid references prove traceability, not semantic correctness. |
| Repeated invalid action | `$r.state.rejections | Format-List *` | The loop is bounded. `blocked` / `no_progress` indicates it could not choose a valid next submission. |
| Unresolved or limit reached | `$r | Select-Object status,outcome,reason; $r.verifications | Format-List *` | Read verification reasons, candidate warnings, and remaining evidence. Do not assign an unverified DOI. |
| Markdown shows `Unknown` | `Get-Content -LiteralPath (Join-Path $project 'Literature\Paper_Metadata.md')` | Expected structured-trial integration gap. Read `.agent/literature/structured-<UUID>.json` for DOI assessment; do not edit the template or researcher README. |

## Known gaps and safe cleanup

The current sample set does not establish standalone real fixtures for tests 3, 5, 6, and 7. The mocked tests make those checks executable offline. Live malformed-response and Crossref fault injection are not exposed by the CLI. The structured watcher records a second hash-named result containing the investigation, but the Markdown writer does not yet extract its verified citation, and the structured path does not perform OA filing. Duration, token counts omitted by the provider, and full rejected proposal payload are not persisted. These are observations for a later development step; this plan changes none of them.

Keep the isolated project until results have been reviewed. If you decide to delete **only** your disposable test project, first stop its watcher, verify the resolved path, and use the exact folder you created. Do not point removal at `SamplePapers`, the repository root, or a research project:

```powershell
$expected = Join-Path $repo 'ManualDOITest-Cao-01'
$resolved = (Resolve-Path -LiteralPath $project).Path
$resolved
if ($resolved -ne $expected) { throw 'Unexpected test folder; stop and inspect' }
Remove-Item -LiteralPath $resolved -Recurse -Force
```

For another case, use its exact fresh `ManualDOITest-...` name in both `$project` and `$expected`. Leaving the test project in place is also safe and preserves the audit trail.
