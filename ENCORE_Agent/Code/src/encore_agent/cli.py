import argparse
import json
import sys

from encore_agent.harness.runtime import (retry_failed_literature, investigate_literature,
                                          scan, watch_literature, watch_pdfs)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ENCORE local project harness")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("scan", help="Inventory a project and initialize .agent/ state")
    command.add_argument("project", help="Existing ENCORE project folder")
    command.add_argument("--json", action="store_true", help="Print the full JSON report")
    watcher = commands.add_parser("watch-pdfs", help="Poll for stable new PDFs every 60 seconds")
    watcher.add_argument("project", help="Existing ENCORE project folder")
    literature_watcher = commands.add_parser("watch-literature", help="Investigate stable new PDFs in Literature")
    literature_watcher.add_argument("project", help="Existing ENCORE project folder containing Literature")
    literature_watcher.add_argument("--interval", type=int, default=60, help="Polling interval in seconds")
    literature_watcher.add_argument("--literature-dir", default="Literature",
                                    help="Literature folder relative to the project root")
    literature_watcher.add_argument("--structured", action="store_true",
                                    help="Compatibility alias; structured decisions are now the default")
    retry = commands.add_parser("retry-failed-literature", help="Retry only saved blocked or incomplete papers")
    retry.add_argument("project", help="Existing ENCORE project folder")
    retry.add_argument("--literature-dir", default="Literature",
                       help="Literature folder relative to the project root")
    retry.add_argument("--pdf", help="Retry only this project-relative PDF with an unfinished record")
    investigate = commands.add_parser("investigate", help="Investigate and index one PDF")
    investigate.add_argument("project", help="Existing ENCORE project folder")
    investigate.add_argument("pdf", help="PDF path relative to the project folder")
    investigate.add_argument("--json", action="store_true", help="Include full tool observations")
    structured = commands.add_parser("investigate-structured", help="Compatibility alias for investigate")
    structured.add_argument("project", help="Existing ENCORE project folder")
    structured.add_argument("pdf", help="PDF path relative to the project folder")
    args = parser.parse_args(argv)
    try:
        if args.command == "retry-failed-literature":
            paths = retry_failed_literature(args.project, literature_dir=args.literature_dir,
                                            pdf_path=args.pdf)
            print(f"Marked {len(paths)} unresolved PDF(s) for one retry:")
            for path in paths:
                print(f"  {path}")
            return 0
        if args.command == "watch-literature":
            options = {"interval": args.interval, "literature_dir": args.literature_dir}
            if args.structured:
                options["structured"] = True
            watch_literature(args.project, **options)
            return 0
        if args.command in ("investigate", "investigate-structured"):
            task = investigate_literature(args.project, args.pdf)
            result = task["investigation"]
            if getattr(args, "json", False):
                print(json.dumps(task, indent=2, ensure_ascii=False))
            else:
                print(f"Status: {result['status']}; decisions: {len(result['history'])}")
                for step in result["history"]:
                    print(f"  {step['action']}: {step['arguments']}")
                for stage, status in task["stages"].items():
                    print(f"{stage}: {status}")
            return 0 if task["stages"]["overall"] == "completed" else 2
        if args.command == "watch-pdfs":
            print(f"Watching {args.project} every 60 seconds. Press Ctrl+C to stop.", flush=True)
            try:
                watch_pdfs(args.project)
            except KeyboardInterrupt:
                print("Stopped watching PDFs.")
            return 0
        report = scan(args.project)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Project: {report['project_root']}")
        print(f"Discovered {len(report['files'])} files and {len(report['experiments'])} experiment folders.")
        for category, count in report["counts"].items():
            print(f"  {category}: {count}")
        for experiment in report["experiments"]:
            print(f"  Experiment: {experiment}")
        print(f"Skipped: {len(report['skipped'])}; errors: {len(report['errors'])}")
        print("Report: .agent/scans/latest.json")
        print("Classification uses provisional folder and extension rules.")
    return 0 if report["complete"] else 2
