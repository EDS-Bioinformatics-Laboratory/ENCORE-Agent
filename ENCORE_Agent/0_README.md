### ENCORE Agent

The `Code` directory contains the Python package, tests, DOI investigation skill, and package configuration. `CodeDocumentation` contains the project's architecture and historical audit documents. See the [project README](../../README.md) for installation, usage, and offline test commands.

<u>*Explanation*</u>:

*Subdirectories*

* ***Code****. Contains the (in-house developed) software used for the computational analysis.*
* ***CodeDocumentation****. Any external documentation that is available about the software such as requirement specifications, software design, source code documentation, testing requirements, and end-user instructions. Alternatively, part of this documentation can be placed in the code itself, or in the code 0_README.md file.*
* ***Data****. Raw, meta, and pre-processed data.*
* ***Notebooks****. Contains interactive notebooks (e.g, R or Jupyter notebooks), which may include data and results. Minimize the size of the Notebook prior to pushing to GitHub.*
* ***Results****. (Intermediate) results such as figures and tables from the computational analysis. Additional sub-directories within \\Results, to organize the results, are allowed.*
* ***Settings.***
  * *Contains any file with input parameters for e.g., statistical analysis and computational simulations. If only few parameters or parameter files are required then these might also be placed in the \\Code directory or directly in the code itself.*

*<u>Instructions</u>:*

* *Remove all Instructions and the Explanation once you have completed the template.*
* *Level of detail: Information provided should be sufficient for someone who was not involved in the project and/or has limited knowledge about the topic, to understand and reproduce the project.*

<u>*Conceptual description of methodology to improve transparency.*</u>

* *Brief description of used pre-existing methods (version) including specification of the mathematical/statistical model, parameters, variables, references, etc.*
* *If a new method is developed that this method should be described in full detail.*
* *Describe why the selected or developed computational approach is valid for your research question.*
  * *This allows your peers to make their own judgement about the approach and results.*
  * *Considered alternatives?*
* *Detailed description of all data filtering, reduction, normalization, etc steps that are performed prior to the downstream analysis.*
* *Avenues of exploration examined throughout development, including information about negative findings.*
* *.......*

*<u>Manual steps</u>*

***Avoid*** *manual data manipulation steps. Instead of manually changing data (e.g., format conversion, filtering), aim to make use of small custom scripts. Manual steps are a main cause for irreproducible results.*

* *It is recommended to implement an executable description of the sequence of steps taken helps to reproduce results (e.g., Snakemake, https://snakemake.github.io; pytask, https://github.com/pytask-dev/pytask; any other workflow system)*

*<u>Intermediate results and hierarchical output</u>*

*Record intermediate results (preferable in a standardized format). Generate hierarchical analysis output, allowing layers of increasing detail to be inspected. This can reveal discrepancies toward what is assumed, and can in this way uncover bugs or faulty interpretation that are not apparent in the final results. It also allows any inconsistency to be tracked to the step where the problem occurs.  It also allows critical examination of the full process behind a result. Clearly document the intermediate/final results and the imposed hierarchy.*

====== TEMPLATE STARTS HERE ======

**Software environment** (alternatively can be specified in \\Processing\\0_SoftwareEnvironment)

* **Operating System(s) / version(s) used during development (and testing):**

  Windows 11, version 10.0.26200, was observed on 2026-11-30. Other environments: TBD. See the [environment record](../0_SoftwareEnvironment/0_README.md).
* **Specific hardware requirements:**

  No minimum requirements are documented. The inspected computer is described in the environment record.
* **Software environment (e.g., programming language + version):**

  Python 3.11 or later; the project uses a Python virtual environment and pip. The [package configuration](Code/pyproject.toml) declares dependencies and the optional MCP client.

**Conceptual description of methodology:**

ENCORE Agent supports organization and documentation of computational research. The current Literature Agent investigates one research PDF at a time. A researcher starts a direct investigation or a polling watcher. A separate scanner inventories a selected project using folder and file-extension heuristics; those classifications are not an authoritative ENCORE specification.

For a literature investigation, Python extracts PDF evidence and a bounded DOI inventory. The language model selects among actions allowed by the harness, such as inspecting evidence or requesting Crossref metadata. Python validates action arguments and independently checks DOI provenance and paper identity against PDF evidence and Crossref. A model-selected DOI or a Crossref result alone is not proof of identity. Outcomes can be verified, externally verified, unresolved, or mismatched; investigations can also be blocked or reach a limit.

After an eligible investigation, existing post-processing uses OpenAlex to retrieve access classification and updates a RIS index. It may file a directly verified PDF when the access classification is known; an externally verified PDF stays in place. Investigation records and logs are stored under the selected project's `.agent/` directory. The watcher can also index an eligible finished record with no DOI. Results should be reviewed by the researcher.

The Experiment Agent is a placeholder. A dashboard, RAG system, operating-system sandbox, and researcher approval workflow are not implemented. The [project README](../../README.md) documents current usage and limitations.

**Random seed**: No fixed investigation seed is documented; model and external-service responses can vary. Other uses: TBD.

**Description of manual steps**:

The researcher selects a project and PDF or starts the watcher, configures an LLM provider and credentials for live investigations, and reviews results. The watcher runs only while its command is active. On first initialization it inventories existing PDFs; new files are detected on later polls. See the [project README](../../README.md) for setup, retry commands, privacy considerations, and offline tests. Do not put API keys in project files.