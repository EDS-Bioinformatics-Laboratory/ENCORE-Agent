"""Initial heuristics, not an authoritative ENCORE specification."""

from pathlib import PurePath

EXCLUDED_DIRECTORIES = {".agent", ".git", ".venv", "venv", "__pycache__", "node_modules"}
FOLDER_CATEGORIES = {
    "results": "results", "outputs": "results", "figures": "results",
    "literature": "literature", "papers": "literature", "references": "literature",
    "data": "data", "datasets": "data", "raw": "data", "processed": "data",
    "docs": "documentation", "documentation": "documentation",
    "config": "configuration", "configs": "configuration",
    "src": "code", "scripts": "code", "notebooks": "code",
}
EXTENSION_CATEGORIES = {
    **dict.fromkeys([".py", ".r", ".ipynb", ".jl", ".m", ".sh"], "code"),
    **dict.fromkeys([".csv", ".tsv", ".parquet", ".xlsx", ".h5", ".npy", ".fastq", ".bam"], "data"),
    **dict.fromkeys([".toml", ".yaml", ".yml", ".json", ".ini"], "configuration"),
    **dict.fromkeys([".md", ".rst", ".txt", ".docx", ".pdf"], "documentation"),
    ".bib": "literature",
}


def classify(path: PurePath) -> str:
    for part in reversed(path.parts[:-1]):
        if part.lower() in FOLDER_CATEGORIES:
            return FOLDER_CATEGORIES[part.lower()]
    return EXTENSION_CATEGORIES.get(path.suffix.lower(), "other")


def is_experiment(path: PurePath) -> bool:
    return len(path.parts) >= 2 and path.parts[-2].lower() == "experiments"
