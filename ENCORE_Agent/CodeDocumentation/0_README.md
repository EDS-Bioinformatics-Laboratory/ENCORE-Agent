### CODE DOCUMENTATION



<u>*Explanation*</u>:



*<u>Instructions</u>:* 

* *Remove all Instructions and the Explanation once you have completed the template.*
* *Level of detail: Information provided should be sufficient for someone who was not involved in the project and/or has limited knowledge about the topic,  to understand and reproduce the project.* 



* *If you have multiple scripts, then clearly indicate how the documentation and scripts relate.*



====== TEMPLATE STARTS HERE ======

**Type(s) of documentation:**

The project has user-facing installation and operation instructions, source code and tests, a DOI investigation skill, and historical architecture and audit documents.



**How was the documentation generated:**

The Markdown documents are maintained as project documentation. The historical audit and architecture snapshot state their inspection dates and scope. The ENCORE Navigator generates HTML from selected Markdown files; it is not a source-code documentation generator.



**Which automated documentation tool did you use:**

The Navigator converts project documentation for browsing. Any other automated documentation tools used: TBD.



**Current user guide:** [project README](../../../README.md) — installation, configuration, operation, outputs, security boundaries, limitations, and tests.

**Code and contracts:** [package source](../Code/src/encore_agent), [tests](../Code/tests), and [DOI investigation skill](../Code/skills/doi-investigation/SKILL.md). The [contracts document](docs/LITERATURE_CONTRACTS.md) is a historical Step 3 description; check the source for the current contracts.

**Historical architecture and audit:** [architecture snapshot](ENCORE_LITERATURE_AGENT_ARCHITECTURE.md) describes code inspected on 27 October 2026. The [Version 1 audit](docs/current-state/README.md) is dated 14 October 2026. Both can differ from the current implementation.

**Historical manual testing plan:** [DOI manual test plan](docs/testing/DOI_MANUAL_TEST_PLAN.md) predates later changes and the code move. Use the project README for current commands.





