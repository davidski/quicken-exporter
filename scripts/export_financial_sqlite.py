#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["olefile==0.47"]
# ///
"""Portable financial-and-saved-report SQLite export.

This script runs on macOS, Linux, and Windows.  Direct protected-QDF extraction
is intentionally not implemented here: the current extraction boundary is
Quicken's 32-bit Windows qdb.dll.  On macOS, provide the complete extraction
directory produced by the Windows helper, or a QDF already decrypted by an
internal tool with --decrypted-qdf (a partial export; see the warnings it prints).
"""

# Purpose:
#   Export portable Quicken financial data and saved reports to SQLite.

from __future__ import annotations

import argparse
import datetime as dt
import sqlite3
import sys
import tempfile
from pathlib import Path

QIF_REMOVED_MESSAGE = (
    "QIF import has been removed; only native QDF extractions are supported. "
    "Run Export-QdfFinancial.ps1 on Windows and provide its complete extraction "
    "directory instead of a .qif file"
)


MAX_ISSUE_WARNINGS = 20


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
    parser.add_argument(
        "source",
        type=Path,
        nargs="?",
        help="complete Windows extraction directory (omit with --decrypted-qdf)",
    )
    parser.add_argument("output", type=Path, help="destination SQLite database")
    parser.add_argument(
        "--format",
        choices=("auto", "qdb", "qdf"),
        default="auto",
        help="source format (default: infer from the source)",
    )
    parser.add_argument(
        "--decrypted-qdf",
        type=Path,
        help="already-decrypted QDF to read directly instead of a Windows extraction; "
        "tables that need Quicken's own APIs are left empty with a warning",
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
        "the database (Windows extractions need -ExportAttachments; decrypted QDFs need "
        "decrypted attachment streams)",
    )
    parser.add_argument(
        "--tax-schedule",
        type=Path,
        help="Quicken's TAX.SCD file; fills category tax-line labels (default: labels stay NULL)",
    )
    parser.add_argument(
        "--lenient",
        action="store_true",
        help="record rows that refer to an unknown security in export_issues and skip them "
        "instead of failing; a degraded export exits with code 3",
    )
    args = parser.parse_args()
    _load_project()
    output = args.output.expanduser().resolve()
    if args.decrypted_qdf is not None:
        return _export_decrypted(parser, args, output)
    if args.source is None:
        parser.error("source is required unless --decrypted-qdf is given")
    source = args.source.expanduser().resolve()
    if not source.exists():
        parser.error(f"source does not exist: {source}")
    qdf_path = args.qdf_path.expanduser().resolve() if args.qdf_path else None
    if qdf_path is not None and not qdf_path.is_file():
        parser.error(f"QDF path does not exist: {qdf_path}")
    tax_schedule = _tax_schedule(parser, args)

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

    return _export(source, output, args, qdf_path, tax_schedule)


def _tax_schedule(parser: argparse.ArgumentParser, args: argparse.Namespace):
    if args.tax_schedule is None:
        return None
    from qdf_tools.tax_schedule import read_tax_schedule

    tax_path = args.tax_schedule.expanduser().resolve()
    try:
        return read_tax_schedule(tax_path)
    except (OSError, ValueError) as error:
        parser.error(f"--tax-schedule {tax_path}: {error}")


def _export_decrypted(
    parser: argparse.ArgumentParser, args: argparse.Namespace, output: Path
) -> int:
    if args.source is not None:
        parser.error("give either a source directory or --decrypted-qdf, not both")
    decrypted = args.decrypted_qdf.expanduser().resolve()
    if not decrypted.is_file():
        parser.error(f"decrypted QDF does not exist: {decrypted}")
    qdf_path = args.qdf_path.expanduser().resolve() if args.qdf_path else decrypted
    tax_schedule = _tax_schedule(parser, args)
    from qdf_tools.decrypted_qdf import write_extraction

    with tempfile.TemporaryDirectory(prefix="qdb-financial-extract-") as directory:
        try:
            missing = write_extraction(
                decrypted, directory, export_attachments=args.export_attachments
            )
        except ValueError as error:
            parser.error(f"--decrypted-qdf {decrypted}: {error}")
        for name, effect in missing.items():
            print(f"WARNING: skipped {name} from decrypted QDF: {effect}")
        if args.source_as_of is None and args.qdf_path is None:
            print(
                "WARNING: metadata source_as_of is the decrypted file's mtime; pass "
                "--source-as-of with the original QDF's modification time"
            )
        return _export(Path(directory), output, args, qdf_path, tax_schedule)


def _export(source: Path, output: Path, args: argparse.Namespace, qdf_path, tax_schedule) -> int:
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
        lenient=args.lenient,
    )
    print(f"SQLite export: {count:,} transactions written to {output}")
    with sqlite3.connect(output) as connection:
        attachments, exported = connection.execute(
            "SELECT COUNT(*), COUNT(exported_path) FROM transaction_attachments"
        ).fetchone()
        (issues,) = connection.execute("SELECT COUNT(*) FROM export_issues").fetchone()
        issue_rows = connection.execute(
            "SELECT code, account, native_ref, issue_date, amount FROM export_issues "
            "ORDER BY id LIMIT ?",
            (MAX_ISSUE_WARNINGS,),
        ).fetchall()
    if exported < attachments and (args.decrypted_qdf is None or args.export_attachments):
        if args.decrypted_qdf is not None:
            hint = "their streams were missing or did not contain valid decrypted attachment data"
        elif args.export_attachments:
            hint = (
                "they could not be decrypted or the extraction was made without -ExportAttachments"
            )
        else:
            hint = (
                "use -ExportAttachments (--export-attachments; ExportAttachments = $true in the "
                "scheduled-export config) to write them beside the database"
            )
        print(
            f"WARNING: {attachments - exported:,} of {attachments:,} transaction attachments "
            f"were not exported as files; {hint}"
        )
    if issues:
        print(
            f"WARNING: degraded export: {issues:,} rows were skipped; see the export_issues table"
        )
        for code, account, native_ref, issue_date, amount in issue_rows:
            print(
                f"WARNING: skipped {code}: account={account or '-'} ref={native_ref or '-'} "
                f"date={issue_date or '-'} amount={amount or '-'}"
            )
        if issues > len(issue_rows):
            print(f"WARNING: ...and {issues - len(issue_rows):,} more issues")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
