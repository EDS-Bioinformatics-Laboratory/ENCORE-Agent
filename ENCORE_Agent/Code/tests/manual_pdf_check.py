import argparse
from pathlib import Path

from encore_agent.harness.logging import EventLog
from encore_agent.harness.permissions import ProjectAccess
from encore_agent.memory.storage import Storage
from encore_agent.tools.crossref import CrossrefTool
from encore_agent.tools.pdf_reader import PdfReaderTool
from encore_agent.tools.paper_metadata import compare_crossref_to_pdf, find_doi_candidates
from encore_agent.tools.project_files import ProjectFiles


# Locate SamplePapers relative to this script.
project_root = Path(__file__).resolve().parents[4]
sample_folder = project_root / "SamplePapers"

parser = argparse.ArgumentParser(description="Inspect one page of a PDF in SamplePapers")
parser.add_argument("pdf_name", help="PDF filename relative to SamplePapers")
parser.add_argument("--page", type=int, default=1, help="Physical page number, starting at 1")
parser.add_argument("--dois", action="store_true", help="Show DOI candidates found in this page's text")
parser.add_argument("--crossref-doi", help="Fetch this bare DOI and compare its Crossref record with the selected page")
args = parser.parse_args()

# Restrict file access to SamplePapers and initialize logging.
access = ProjectAccess(sample_folder)
Storage(access).initialize()
log = EventLog(access)
tool = PdfReaderTool(ProjectFiles(access, log))

# Read exactly the selected page.
result = tool.read_pdf_page(args.pdf_name, args.page)

print(f"PDF: {result['path']}")
print(f"Page: {result['page_number']} of {result['page_count']}")
print(f"Status: {result['status']}")
print("\nWhitespace-normalized text:\n")
print(result["normalized_text"])
if args.dois:
    print("\nDOI candidates (not yet verified against Crossref):")
    for candidate in find_doi_candidates(result["page_number"], result["normalized_text"]):
        print(f"- {candidate['url']} (page {candidate['page']})")
if args.crossref_doi:
    record = CrossrefTool(log).lookup(args.crossref_doi)
    comparison = compare_crossref_to_pdf(record, {result["page_number"]: result["normalized_text"]})
    print("\nCrossref APA citation:")
    print(record["apa_citation"])
    print(f"\nPDF comparison: {comparison['status']}")
    for field, finding in comparison["checks"].items():
        print(f"- {field}: {finding}")
    for note in comparison["notes"]:
        print(f"Note: {note}")
