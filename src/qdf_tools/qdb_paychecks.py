"""Decode QDB paycheck definitions and their category/account lines."""

from __future__ import annotations

import sqlite3
import struct
from decimal import Decimal
from pathlib import Path

PAYCHECK_RECORD = "qdb-type-0c6.bin"
PAYCHECK_HEADER_SIZE = 0x61
# +0x00 is the record's own QID (QDBNewQid; the key PCQ_GetPaycheckInfo uses).
# +0x53 is the paycheck ID that budget items and register rows reference.
PAYCHECK_QID_OFFSET = 0x53
PAYCHECK_GROSS_OFFSET = 0x47
PAYCHECK_LINE_COUNT_OFFSET = 0x5B
PAYCHECK_LINE_SIZE = 0x4D
PAYCHECK_LINE_AMOUNT_OFFSET = 0x0C
PAYCHECK_LINE_FLAGS_OFFSET = 0x14
PAYCHECK_GROSS_LINE_TYPE = 1


def _dollars(cents: int) -> str:
    return format(Decimal(cents) / Decimal(100), ".2f")


def _cstring(record: bytes, start: int, end: int) -> str:
    return record[start:end].split(b"\0", 1)[0].decode("cp1252", errors="replace").strip()


def parse_qdb_paychecks(path: str | Path) -> list[dict[str, object]]:
    """Parse fixed-size type-0xc6 paycheck records and their split-shaped lines."""
    path = Path(path)
    data = path.read_bytes()
    if len(data) < 8:
        raise ValueError(f"truncated paycheck extract: {path}")
    record_size, record_count = struct.unpack_from("<II", data)
    if record_size < PAYCHECK_HEADER_SIZE or len(data) != 8 + record_size * record_count:
        raise ValueError(f"invalid paycheck extract: {path}")
    line_capacity = (record_size - PAYCHECK_HEADER_SIZE) // PAYCHECK_LINE_SIZE
    paychecks = []
    for record_index in range(record_count):
        start = 8 + record_index * record_size
        record = data[start : start + record_size]
        record_qid = struct.unpack_from("<I", record)[0]
        qdb_handle = struct.unpack_from("<I", record, PAYCHECK_QID_OFFSET)[0]
        if qdb_handle == 0:
            raise ValueError(f"paycheck record {record_index + 1} has a zero paycheck ID")
        line_count = struct.unpack_from("<H", record, PAYCHECK_LINE_COUNT_OFFSET)[0]
        if line_count > line_capacity:
            raise ValueError(f"paycheck {qdb_handle} line count exceeds its record size")
        lines = []
        for line_index in range(line_count):
            line_start = PAYCHECK_HEADER_SIZE + line_index * PAYCHECK_LINE_SIZE
            line = record[line_start : line_start + PAYCHECK_LINE_SIZE]
            target_qdb_handle = struct.unpack_from("<I", line)[0]
            amount_cents = struct.unpack_from("<q", line, PAYCHECK_LINE_AMOUNT_OFFSET)[0]
            flags = struct.unpack_from("<I", line, PAYCHECK_LINE_FLAGS_OFFSET)[0]
            lines.append(
                {
                    "line_number": line_index + 1,
                    "target_qdb_handle": target_qdb_handle,
                    "amount_cents": amount_cents,
                    "line_type": (flags >> 6) & 0xF,
                    "flags": flags,
                }
            )
        gross_cents = (
            sum(
                line["amount_cents"]
                for line in lines
                if line["line_type"] == PAYCHECK_GROSS_LINE_TYPE
            )
            if line_count
            else struct.unpack_from("<q", record, PAYCHECK_GROSS_OFFSET)[0]
        )
        paychecks.append(
            {
                "qdb_handle": qdb_handle,
                "record_qid": record_qid,
                "name": _cstring(record, 4, PAYCHECK_GROSS_OFFSET),
                "gross_amount": _dollars(gross_cents),
                "lines": lines,
            }
        )
    return paychecks


def write_qdb_paychecks_to_sqlite(source: str | Path, destination: str | Path) -> tuple[int, int]:
    """Materialize type-0xc6 paycheck definitions and resolved line targets."""
    path = Path(source) / PAYCHECK_RECORD
    if not path.is_file():
        # The extractor writes this file even when there are no paychecks.
        raise FileNotFoundError(f"paycheck extract missing: {path}")
    paychecks = parse_qdb_paychecks(path)
    line_rows = []
    for paycheck in paychecks:
        for line in paycheck["lines"]:
            line_rows.append(
                (
                    paycheck["qdb_handle"],
                    line["line_number"],
                    line["target_qdb_handle"],
                    line["line_type"],
                    line["flags"],
                    _dollars(line["amount_cents"]),
                )
            )
    with sqlite3.connect(destination) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        category_ids = {
            handle: category_id
            for category_id, handle in connection.execute(
                "SELECT id, qdb_handle FROM categories WHERE qdb_handle IS NOT NULL"
            )
        }
        # Categories and accounts share the 0x80 catalog's handle space. The only
        # overlap is an account record named "Cash" that is also kept as a
        # category; a catalog account record resolves as the account.
        account_ids = {
            handle: account_id
            for account_id, handle in connection.execute(
                "SELECT id, qdb_handle FROM accounts WHERE qdb_handle IS NOT NULL"
            )
        }
        connection.execute("DELETE FROM paycheck_splits")
        connection.execute("DELETE FROM paychecks")
        connection.executemany(
            "INSERT INTO paychecks(qdb_handle, record_qid, name, gross_amount) VALUES (?, ?, ?, ?)",
            (
                (
                    paycheck["qdb_handle"],
                    paycheck["record_qid"],
                    paycheck["name"],
                    paycheck["gross_amount"],
                )
                for paycheck in paychecks
            ),
        )
        connection.executemany(
            "INSERT INTO paycheck_splits("
            "paycheck_qdb_handle, line_number, target_qdb_handle, line_type, flags, amount, "
            "target_kind, category_id, account_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    (*row, "account", None, account_ids[row[2]])
                    if row[2] in account_ids
                    else (*row, "category", category_ids[row[2]], None)
                    if row[2] in category_ids
                    else (*row, "unresolved", None, None)
                )
                for row in line_rows
            ),
        )
        connection.executemany(
            "INSERT INTO metadata(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (
                ("paycheck_count", str(len(paychecks))),
                ("paycheck_item_count", str(len(line_rows))),
            ),
        )
    return len(paychecks), len(line_rows)
