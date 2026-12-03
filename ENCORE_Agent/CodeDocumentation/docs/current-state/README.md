# ENCORE Agent: current-state documentation

**Historical audit — 14 October 2026.** This page describes the project version or proposals reviewed on that date. The implementation may have changed since then. For current setup and usage, start with the [project README](../../../../../README.md) and check the current source code.

Documentation date: 2026-10-14. Baseline: the source and saved records inspected on this date. This folder is not recognized as a Git repository, so a commit hash and branch are unavailable. The application code and saved research records are unchanged by this documentation.

These documents preserve the Version 1 audit. They are not maintained as a description of the current implementation.

| Document | Contents | Status |
| --- | --- | --- |
| [01 System overview](01_SYSTEM_OVERVIEW.md) | Purpose, scope, architecture, component relationships | Complete |
| [02 Tools and functions](02_TOOLS_AND_FUNCTIONS.md) | Complete callable inventory | Complete |
| [03 Agent decision loop](03_AGENT_DECISION_LOOP.md) | Model context, policy, actions, completion | Complete |
| [04 End-to-end workflow](04_END_TO_END_WORKFLOW.md) | PDF event lifecycle and sequence diagram | Complete |
| [05 Data and persistence](05_DATA_AND_PERSISTENCE.md) | Schemas and durable state | Complete |
| [06 Tests and limitations](06_TESTS_AND_LIMITATIONS.md) | Coverage and observed failures | Complete |
| [07 Version 2 opportunities](07_VERSION_2_OPPORTUNITIES.md) | Prioritized improvements | Complete |

The read-only audit ran the offline unit suite on 2026-10-13: 92 tests ran, 2 skipped. The first attempt was impeded by sandbox access to temporary directories; a rerun outside that sandbox passed. No live Nebius, Crossref, or OpenAlex calls were made during the audit.
