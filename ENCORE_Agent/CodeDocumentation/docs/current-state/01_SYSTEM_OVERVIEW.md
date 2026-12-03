# System overview: Version 1 baseline

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. Git commit and branch: unavailable. This folder is not a Git repository.

This text follows many [ASD-STE100 writing rules](https://www.asd-ste100.org/assets/files/ASD-STE100_ISSUE9.pdf). It uses short sentences, active verbs, and consistent technical names. It is not a certified ASD-STE100 document. The approved-word dictionary has not been checked word by word.

## Purpose and scope

ENCORE Agent is a research assistant project. Its current working assistant is the **Literature Agent**. This agent investigates a PDF and chooses its next tool action. A Python harness checks each choice before it runs a tool. See [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py) and [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py).

The **command-line interface (CLI)** is how a person starts the current program. It is not the agent's decision system. The person starts a command, such as `watch-literature`. The monitor then finds new PDFs and starts the Literature Agent. The agent selects actions until it finishes or stops with unresolved data. See [`cli.main`](../../../Code/src/encore_agent/cli.py), [`watch_literature`](../../../Code/src/encore_agent/harness/runtime.py), and [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py).

The program can scan a project, read PDF pages, find DOI candidates, and get records from Crossref. It can get open-access (OA) data from OpenAlex. It saves investigation records, writes an agent-owned Markdown index, and files some PDFs by OA status. See [`scan`](../../../Code/src/encore_agent/harness/runtime.py), [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py), and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py).

The [Experiment Agent](../../../Code/src/encore_agent/agents/experiment_agent.py) is a placeholder. The code does not provide a chat interface, a graphical dashboard, research-code execution, or literature RAG. It does not use Jev or Laya. [`Storage.initialize`](../../../Code/src/encore_agent/memory/storage.py) creates empty experiment-lineage and knowledge-map files. It does not add scientific facts to them.

## Current capability and evidence

| Capability | State | Code and tests |
| --- | --- | --- |
| Project scan and file access checks | Implemented and tested in temporary projects | [`scan`](../../../Code/src/encore_agent/harness/runtime.py), [`ProjectAccess`](../../../Code/src/encore_agent/harness/permissions.py), [`test_foundation.py`](../../../Code/tests/test_foundation.py) |
| PDF text and DOI candidate extraction | Implemented and tested with generated PDFs; real-page layout can cause errors | [`PdfReaderTool`](../../../Code/src/encore_agent/tools/pdf_reader.py), [`paper_metadata.py`](../../../Code/src/encore_agent/tools/paper_metadata.py), [`test_pdf_reader.py`](../../../Code/tests/test_pdf_reader.py) |
| Model action choice and Python action checks | Implemented and tested with mocked replies; live reliability needs more tests | [`literature_agent.py`](../../../Code/src/encore_agent/agents/literature_agent.py), [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py), [`test_literature_agent.py`](../../../Code/tests/test_literature_agent.py) |
| Crossref and OpenAlex lookups | Implemented and tested with mocked HTTP replies; these tests cannot check external data quality | [`crossref.py`](../../../Code/src/encore_agent/tools/crossref.py), [`openalex.py`](../../../Code/src/encore_agent/tools/openalex.py), [`test_crossref.py`](../../../Code/tests/test_crossref.py), [`test_openalex.py`](../../../Code/tests/test_openalex.py) |
| PDF monitor, saved state, Markdown index, and PDF filing | Implemented and tested in temporary projects; saved real-paper runs include blocked and incomplete cases | [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py), [`test_foundation.py`](../../../Code/tests/test_foundation.py), [sample index](../../../../../SamplePapers/Paper_Metadata.md) |
| Experiment Agent, RAG, dashboard, and isolated code execution | Planned; no working implementation is present | [`experiment_agent.py`](../../../Code/src/encore_agent/agents/experiment_agent.py), [`pyproject.toml`](../../../Code/pyproject.toml) |

## Architecture

```mermaid
flowchart TD
    Person[Researcher] --> CLI[PowerShell CLI]
    CLI --> Monitor[Project scan or Literature monitor]
    Monitor --> Event[PAPER_ADDED event]
    Event --> Agent[Literature Agent decision loop]
    Agent --> Model[Nebius action choice]
    Model --> Policy[Python allowed-action check]
    Policy --> Tools[PDF page and DOI tools]
    Policy --> Crossref[Crossref lookup]
    Crossref --> Verify[Python DOI check]
    Verify --> OpenAlex[OpenAlex OA lookup]
    Tools --> Agent
    Crossref --> Agent
    OpenAlex --> Agent
    Monitor --> State[.agent monitor state]
    Agent --> Records[.agent investigation records and logs]
    Records --> Index[Paper_Metadata.md]
    Records --> Filing[Open Access or Closed Access folder]
```

The model proposes an action. Python decides which actions the current state permits. Python also runs the tools and checks DOI provenance. Crossref supplies publication data. OpenAlex supplies OA data. The model does not classify OA status. See [`choose_next_action`](../../../Code/src/encore_agent/agents/literature_agent.py), [`get_allowed_actions`](../../../Code/src/encore_agent/harness/runtime.py), and [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py).

## How the parts work together

1. [`cli.main`](../../../Code/src/encore_agent/cli.py) reads the command and the project path. `scan` makes one inventory. `investigate` starts one PDF investigation. `watch-literature` starts continuous polling. `watch-pdfs` only reports PDF changes. `retry-failed-literature` marks unresolved saved records for one more attempt.
2. [`ProjectAccess`](../../../Code/src/encore_agent/harness/permissions.py) keeps file paths inside the selected project. It rejects absolute paths, parent traversal, symbolic links, and junctions. [`ProjectFiles`](../../../Code/src/encore_agent/tools/project_files.py) limits reads and logs them. These checks are not an operating-system sandbox.
3. [`poll_literature_once`](../../../Code/src/encore_agent/harness/runtime.py) scans the selected Literature folder. It waits for a stable PDF. It checks the file and calculates a content hash. The hash helps prevent repeat investigations. On first start, the monitor records existing PDFs as an inventory. It does not treat them as new events.
4. [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py) sends compact evidence and the allowed actions to the selector. The selector proposes one action. Python accepts or rejects it. [`run_literature_step`](../../../Code/src/encore_agent/harness/runtime.py) runs an accepted action. A verified DOI starts the OpenAlex lookup during the Crossref action.
5. The monitor saves the investigation in `.agent/literature/`. It builds its own `Paper_Metadata.md`. It moves a PDF only when the investigation status is `finished`, the DOI is verified, and OpenAlex gives a known OA status. It leaves other PDFs in place. See [`_write_paper_index`](../../../Code/src/encore_agent/harness/runtime.py) and [`_file_verified_paper`](../../../Code/src/encore_agent/harness/runtime.py).
6. [`EventLog`](../../../Code/src/encore_agent/harness/logging.py) writes JSON events in `.agent/logs/events.jsonl`. [`watch_literature`](../../../Code/src/encore_agent/harness/runtime.py) also prints selected events, action choices, rejected actions, verification results, and task status.

The separate [`choose_next_action_baseline`](../../../Code/src/encore_agent/agents/literature_agent.py) uses fixed Python rules. The Literature monitor does not use it by default. It uses the Nebius model selector.

## Start and stop

[`pyproject.toml`](../../../Code/pyproject.toml) defines the `encore-agent` command. The `watch-literature` command runs in the PowerShell process. It polls every 60 seconds by default. Ctrl+C stops it. The code does not start a background service or a graphical application. See [`cli.main`](../../../Code/src/encore_agent/cli.py) and [`watch_literature`](../../../Code/src/encore_agent/harness/runtime.py).

Each investigation has limits for steps, page reads, Crossref lookups, and model context. The Python harness can report `finished`, `incomplete`, `blocked`, or `limit_reached`. These limits and states need full treatment in the decision-loop document. See [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py).

## What is still missing from the assistant project

The Literature Agent is **already an agent in a limited task area**: it chooses tools from the actions Python permits. But it cannot accept an open-ended research request from a person. The code has no user conversation loop or task planner. It starts from a PDF event or a direct PDF command. The Experiment Agent has no working loop. RAG, project-wide reasoning, a dashboard, and automatic application startup are also absent. See [`cli.main`](../../../Code/src/encore_agent/cli.py), [`run_literature_investigation`](../../../Code/src/encore_agent/harness/runtime.py), and [`experiment_agent.py`](../../../Code/src/encore_agent/agents/experiment_agent.py).

The root [README](../../../../../README.md) describes an earlier milestone and says that the system has no LLM or network calls. That statement no longer matches [`literature_agent.py`](../../../Code/src/encore_agent/agents/literature_agent.py), [`crossref.py`](../../../Code/src/encore_agent/tools/crossref.py), or [`openalex.py`](../../../Code/src/encore_agent/tools/openalex.py). The four names in [`tests/literature_cases.json`](../../../Code/tests/literature_cases.json) also differ from the current saved sample investigations. This document uses source code as the main evidence.
