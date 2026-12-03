### Processing

<u>*Explanation*</u>:

*This is the default GitHub README.md file. Do not change its name.*

*Subdirectories*

* ***0_SoftwareEnvironment****.  General and project-specific information about the used computing environments (programming languages, integrated development environments, package managers).*
* ***Data****. Raw, meta, and pre-processed data*
* ***NameOfComputation_1****.  Placeholder (change to appropriate name. E.g., Preprocessing, Simulation, etc). Contains all items (e.g., code, documentation, results) belonging to a specific computational analysis.*

*<u>Instructions</u>:*

* *Remove all Instructions and the Explanation once you have completed the template.*
* *Level of detail: Information provided should be sufficient for someone who was not involved in the project and/or has limited knowledge about the topic,  to understand and reproduce the project.*
* *Change 'NameOfComputation_1' to a more descriptive name. Make additional \\NameOfComputation_1 sub-directories if required.*
  * *Different parts of the computational work should be placed in different \\NameOfComputation_1 directories to keep the \\Processing modular.*
  * *You may add any prefix (e.g., number, date) to order these directories.*
* *The template below may duplicate (parts of) the 0_PROJECT.md file but, more importantly, should provide a short but clear description of all \\NameOfComputation_1 directories. In particular, it should make the dependencies (if any) clear, and should provide instructions of how to execute the code.*
  * *Since the FSS is the entry point of a project and because the FSS will be shared with peers (not the GitHub repository), it is not necessary (but allowed) to provide a project description in this README file*

*GitHub*

*The Processing directory should be synchronized to the corresponding GitHub repository **without data and results** because there may not be sufficient storage space on GitHub to accommodate this.  Moreover, data and results already reside in the FSS. The FSS remains the point of entry*

* *To exclude specific subdirectories and files from the GitHub repository you should make the appropriate changes to **gitignore-FSS-template** and copy it to **.gitignore**.*
* *The \\Processing directory contains several other gitignore templates for specific languages. To use any of these templates, simply merge its content into .gitignore.  It is considered good practice to keep a single .gitignore in the top-level directory and not in individual subdirectories, which would make debugging more troublesome.*
* *The \\Processing directory should contain a <u>github.txt</u> file with the name of  the associated GitHub repository (URL). This file is used by the FSS Navigator*

====== TEMPLATE STARTS HERE ======

**Short title + project description:** [optional]

**Main contact:** [optional]

**Team:** [optional]

**ENCORE_Agent**: Literature Agent code, tests, skills, and software documentation. Install and test instructions are in the [project README](../README.md).

**NameOfComputation_2**:  [Short description]

**NameOfComputation_3**:  [Short description]

**Dependencies:** [describe dependencies between the different computation sub-directories. For example, is there a specific order of execution]

**How to execute the code:**

[For example, command line instructions, parameter values, other settings]

# Processing

This directory contains the computational work, software environment documentation, and code for the ENCORE Agent project.

## Subdirectories

- **0_SoftwareEnvironment/** — Information about the hardware, operating system, Python environment, and software packages used for the project.
- **Data/** — Documentation for data used in computational work.
- **ENCORE_Agent/** — The current agent implementation, tests, software documentation, and descriptions of inputs and results.

## ENCORE_Agent

ENCORE Agent is a Python research-assistant project designed to support the organization and documentation of computational research projects.

The current prototype focuses on literature management. It investigates research PDFs, identifies and checks DOI candidates against evidence, retrieves bibliographic and open-access information, and maintains a RIS literature index. It can also scan a selected project folder.

The Experiment Agent is currently a placeholder.

### Contents

- **Code/** — Python package, tests, DOI investigation skill, and `pyproject.toml`.
- **CodeDocumentation/** — Software architecture and project documentation.
- **Data/** — Description of the agent’s PDF inputs.
- **Results/** — Description of investigation records, logs, the RIS index, and filing behavior.

The test PDFs are currently stored in the project’s root-level `SamplePapers/` directory.

## Dependencies between computations

`ENCORE_Agent` is currently the only computation directory. There is therefore no execution order between multiple computation directories.

Within the Literature Agent, DOI verification uses PDF evidence and Crossref metadata. After a DOI is verified, post-processing can query OpenAlex and update the RIS index. Further details are in the \[ENCORE_Agent README\](ENCORE_Agent/0_README.md).

## How to execute the code

The commands below are for **Windows PowerShell** and should be run from the **project root**, the folder containing `Navigate.py`.

### 1. Install the agent

Python 3.11 or later is required.

```
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .\Processing\ENCORE_Agent\Code
```

### 2. Configure the model

For a live investigation using the default Nebius model, set the API key in the current PowerShell session:

```
$env:NEBIUS_API_KEY = [System.Net.NetworkCredential]::new(
    '', (Read-Host 'Nebius API key' -AsSecureString)
).Password
```

The configured default model is `openai/gpt-oss-120b`. Configuration for other compatible providers is described in the \[project README\](../README.md).

### 3. Investigate a paper

Provide an existing project folder and a PDF path relative to that folder:

```
.\.venv\Scripts\encore-agent.exe investigate 'C:\path\to\project' 'Literature/paper.pdf'
```

Replace both example paths with your own. A live investigation can send selected PDF evidence to the configured model provider and query external metadata services.

### 4. Run offline tests

From the project root:

```
$encorePython = Join-Path (Get-Location).Path '.venv\Scripts\python.exe'
Push-Location '.\Processing\ENCORE_Agent\Code'
try { & $encorePython -m unittest discover -s tests -v }
finally { Pop-Location }
```

The tests use temporary project folders, generated PDFs, and mocked external calls. Some optional tests may be skipped when their requirements are unavailable.

## Further information

See the [PROJECT.md](https://amsterdamumc.data.surf.nl/f/118153103) for setup, monitoring commands, results, privacy considerations, and current limitations. The [0_SoftwareEnvironment/0_README.md](https://amsterdamumc.data.surf.nl/f/118153883) records the environment observed during development.