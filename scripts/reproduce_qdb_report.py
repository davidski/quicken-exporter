#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["openpyxl==3.1.5"]
# ///
"""Reproduce a saved report from a self-contained SQLite export."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="self-contained SQLite financial export")
    parser.add_argument("output", type=Path, nargs="?", help="destination file")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--report", help="saved report name stored in the SQLite export")
    choice.add_argument(
        "--list", action="store_true", help="print saved report names and types, tab-separated"
    )
    parser.add_argument(
        "--format",
        choices=("tsv", "csv", "xlsx"),
        default="tsv",
        help="output format (default: tsv)",
    )
    parser.add_argument(
        "--as-saved",
        action="store_true",
        help="leave out accounts and categories created after the report was saved, "
        'like Quicken\'s "View the report as I saved it"',
    )
    args = parser.parse_args()
    if args.list:
        with sqlite3.connect(f"file:{args.database}?mode=ro", uri=True) as connection:
            for name, report_type in connection.execute(
                "SELECT name, report_type_name FROM reports ORDER BY name"
            ):
                print(f"{name}\t{report_type or ''}")
        return 0
    if args.output is None:
        parser.error("output is required with --report")
    sys.path.insert(0, str(ROOT / "src"))
    from qdf_tools.report_reproduction import UnsupportedReportError, reproduce_saved_report

    try:
        count = reproduce_saved_report(
            args.database, args.report, args.output, args.format, as_saved=args.as_saved
        )
    except (UnsupportedReportError, ImportError) as error:
        parser.error(str(error))
    print(f"wrote {count:,} rows to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
