#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["olefile==0.47"]
# ///
"""Portable financial-and-saved-report SQLite export.

This script runs on macOS, Linux, and Windows.  Direct protected-QDF extraction
is intentionally not implemented here: the current extraction boundary is
Quicken's 32-bit Windows qdb.dll.  On macOS, provide the complete extraction
directory produced by the Windows helper.
"""

# Purpose:
#   Export portable Quicken financial data and saved reports to SQLite.

from __future__ import annotations

import argparse
import datetime as dt
import sqlite3
import sys
from pathlib import Path

QIF_REMOVED_MESSAGE = (
    "QIF import has been removed; only native QDF extractions are supported. "
    "Run Export-QdfFinancial.ps1 on Windows and provide its complete extraction "
    "directory instead of a .qif file"
)


def _load_project() -> None:
    """Make the checkout's src layout importable without installing a package."""
    repo_root = Path(__file__).resolve().parents[1]
    src = repo_root / "src"
    sys.path.insert(0, str(src))


def _format_for(source: Path, requested: str) -> str:
    if requested != "auto":
        return requested
    if source.is_dir() and (source / "qdb-type-13c.bin").is_file():
        return "qdb"
    suffix = source.suffix.lower()
    if suffix in {".qdf", ".backup"} or source.name.lower().endswith(".qdf-backup"):
        return "qdf"
    return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="complete Windows extraction directory")
    parser.add_argument("output", type=Path, help="destination SQLite database")
    parser.add_argument(
        "--format",
        choices=("auto", "qdb", "qdf"),
        default="auto",
        help="source format (default: infer from the source)",
    )
    parser.add_argument("--start-date", type=dt.date.fromisoformat)
    parser.add_argument("--end-date", type=dt.date.fromisoformat)
    parser.add_argument(
        "--qdf-path",
        type=Path,
        help="original structured QDF; enables extraction from its embedded .QPH quote stream",
    )
    parser.add_argument(
        "--source-as-of",
        type=dt.datetime.fromisoformat,
        help="source QDF modification time (default: the current mtime of --qdf-path)",
    )
    parser.add_argument(
        "--export-attachments",
        action="store_true",
        help="copy decrypted transaction attachments to <output stem>-attachments beside "
        "the database (the extraction must have been made with -ExportAttachments)",
    )
    parser.add_argument(
        "--tax-schedule",
        type=Path,
        help="Quicken's TAX.SCD file; fills category tax-line labels (default: labels stay NULL)",
    )
    args = parser.parse_args()
    _load_project()
    source = args.source.expanduser().resolve()
    output = args.output.expanduser().resolve()
    if not source.exists():
        parser.error(f"source does not exist: {source}")
    qdf_path = args.qdf_path.expanduser().resolve() if args.qdf_path else None
    if qdf_path is not None and not qdf_path.is_file():
        parser.error(f"QDF path does not exist: {qdf_path}")
    tax_schedule = None
    if args.tax_schedule is not None:
        from qdf_tools.tax_schedule import read_tax_schedule

        tax_path = args.tax_schedule.expanduser().resolve()
        try:
            tax_schedule = read_tax_schedule(tax_path)
        except (OSError, ValueError) as error:
            parser.error(f"--tax-schedule {tax_path}: {error}")

    if source.is_file() and source.suffix.lower() == ".qif":
        parser.error(QIF_REMOVED_MESSAGE)
    if source.is_file() and source.suffix.lower() == ".bin":
        parser.error(
            "standalone .bin imports are not supported; provide a complete "
            "Windows extraction directory"
        )

    source_format = _format_for(source, args.format)
    if source_format == "qdf":
        parser.error(
            "direct QDF extraction is Windows-only in this project; run "
            "Export-QdfFinancial.ps1 on Windows and provide its complete "
            "extraction directory"
        )
    if source_format != "qdb":
        parser.error(
            f"unrecognized source: {source}; expected a complete Windows extraction directory"
        )
    if not source.is_dir():
        parser.error(
            "QDB materialization requires a complete Windows extraction "
            "directory, not a standalone file"
        )
    required = (
        "qdb-type-13c.bin",
        "qdb-type-080.bin",
        "qdb-type-134.bin",
        "qdb-account-map-134.bin",
        "qdb-string-map.tsv",
        "qdb-type-144.bin",
        "qdb-type-14b-full.bin",
    )
    missing = [name for name in required if not (source / name).is_file()]
    if missing:
        parser.error("incomplete QDB extraction directory; missing: " + ", ".join(missing))

    from qdf_tools.qdb_financial import export_qdb_financial_to_sqlite

    count = export_qdb_financial_to_sqlite(
        source,
        output,
        start_date=args.start_date,
        end_date=args.end_date,
        qdf_path=qdf_path,
        source_as_of=args.source_as_of.isoformat(timespec="seconds") if args.source_as_of else None,
        attachments_directory=(
            output.with_name(f"{output.stem}-attachments") if args.export_attachments else None
        ),
        tax_schedule=tax_schedule,
    )
    print(f"SQLite export: {count:,} transactions written to {output}")
    with sqlite3.connect(output) as connection:
        attachments, exported = connection.execute(
            "SELECT COUNT(*), COUNT(exported_path) FROM transaction_attachments"
        ).fetchone()
    if exported < attachments:
        hint = (
            "they could not be decrypted or the extraction was made without -ExportAttachments"
            if args.export_attachments
            else "use -ExportAttachments (--export-attachments; ExportAttachments = $true in the "
            "scheduled-export config) to write them beside the database"
        )
        print(
            f"WARNING: {attachments - exported:,} of {attachments:,} transaction attachments "
            f"were not exported as files; {hint}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
