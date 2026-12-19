"""Decode QDB loan records (type 0xcb) and their rate changes (type 0xcc).

Only stored loan setup is exported. Quicken computes the current balance,
current rate and next due date in its loan engine; they are not in these
records and are not derived here.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import struct
from pathlib import Path

from .text import decode_cp1252

LOAN_RECORD = "qdb-type-0cb.bin"
RATE_RECORD = "qdb-type-0cc.bin"
LOAN_SIZE = 2560
RATE_SIZE = 28
SPLITS_AT, SPLIT_SIZE = 0xA3, 77  # u16 line count at +0xa1
PAYMENT_KINDS = {0: "scheduled", 1: "memorized"}  # +0x32: paid by a 0xfc or 0x106 item
COMPOUNDING = {
    0: "monthly",
    1: "semi-annually",
    2: "daily",
}  # +0x28; Quicken reads others as monthly
LENGTH_UNITS = {1: "years", 2: "months", 3: "weeks"}  # +0x9f8; any other value is payment periods


def _records(path: Path, size: int) -> list[bytes]:
    data = path.read_bytes()
    if len(data) < 8:
        raise ValueError(f"truncated extract: {path.name}")
    record_size, count = struct.unpack_from("<II", data)
    if record_size != size or len(data) != 8 + size * count:
        raise ValueError(f"unexpected {path.name} layout: size {record_size}, count {count}")
    return [data[8 + i * size : 8 + (i + 1) * size] for i in range(count)]


def _date(record: bytes, offset: int) -> str | None:
    """QDB date: u8 day, u8 month, u16 years since 1900."""
    day, month, years = struct.unpack_from("<BBH", record, offset)
    try:
        return dt.date(1900 + years, month, day).isoformat()
    except ValueError:
        return None


def parse_loan(record: bytes) -> dict:
    """Decode one 2560-byte type-0xcb loan record."""
    qid, handle = struct.unpack_from("<IH", record)
    count = struct.unpack_from("<H", record, 0xA1)[0]
    if SPLITS_AT + SPLIT_SIZE * count > len(record):
        raise ValueError(f"loan {qid} split count {count} exceeds its record")
    kind = struct.unpack_from("<H", record, 0x32)[0]
    if kind not in PAYMENT_KINDS:
        raise ValueError(f"loan {qid} has unknown payment kind {kind}")
    length = struct.unpack_from("<i", record, 0x1A)[0]
    unit = LENGTH_UNITS.get(record[0x9F8], "payment periods")
    lender = decode_cp1252(record[0x38 : 0x38 + 65].split(b"\0", 1)[0])
    return {
        "record_qid": qid,
        "account_handle": handle,
        "original_balance_cents": struct.unpack_from("<q", record, 0x12)[0],
        "original_length": length / 100 if length > 0 else None,
        "length_unit": unit,
        "compounding_period": COMPOUNDING.get(struct.unpack_from("<H", record, 0x28)[0], "monthly"),
        "interest_category_handle": struct.unpack_from("<I", record, 0x2A)[0],
        "payments_per_year": struct.unpack_from("<H", record, 0x22)[0],
        "opening_date": _date(record, 0x24),
        "payment_kind": PAYMENT_KINDS[kind],
        "lender": lender.strip() or None,
        "pay_from_handle": struct.unpack_from("<H", record, 0x87)[0],
        "splits": [
            struct.unpack_from("<IIIq", record, SPLITS_AT + SPLIT_SIZE * i)[::3]
            for i in range(count)
        ],  # (target handle, cents)
    }


def parse_rate_change(record: bytes) -> dict:
    """Decode one 28-byte type-0xcc rate change."""
    qid, loan_qid = struct.unpack_from("<II", record)
    return {
        "record_qid": qid,
        "loan_qid": loan_qid,
        "effective_date": _date(record, 8),
        "rate_percent": struct.unpack_from("<d", record, 0xC)[0],
        "payment_cents": struct.unpack_from("<q", record, 0x14)[0],
    }


def write_qdb_loans_to_sqlite(source: str | Path, destination: str | Path) -> int:
    """Materialize loans, their rate changes and payment split template."""
    directory = Path(source)
    loan_path = directory / LOAN_RECORD
    if not loan_path.is_file():
        return 0
    loans = [parse_loan(record) for record in _records(loan_path, LOAN_SIZE)]
    rate_path = directory / RATE_RECORD
    rates = (
        [parse_rate_change(record) for record in _records(rate_path, RATE_SIZE)]
        if rate_path.is_file()
        else []
    )
    with sqlite3.connect(destination) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        accounts = dict(
            connection.execute("SELECT qdb_handle, id FROM accounts WHERE qdb_handle IS NOT NULL")
        )
        categories = dict(
            connection.execute("SELECT qdb_handle, id FROM categories WHERE qdb_handle IS NOT NULL")
        )
        loan_ids = {}
        for loan in loans:
            loan_ids[loan["record_qid"]] = connection.execute(
                "INSERT INTO loans(record_qid, account_id, lender, original_balance_cents, "
                "original_years, original_length, length_unit, payments_per_year, opening_date, "
                "payment_kind, pay_from_account_id, compounding_period, "
                "interest_category_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    loan["record_qid"],
                    accounts.get(loan["account_handle"]),
                    loan["lender"],
                    loan["original_balance_cents"],
                    loan["original_length"] if loan["length_unit"] == "years" else None,
                    loan["original_length"],
                    loan["length_unit"],
                    loan["payments_per_year"],
                    loan["opening_date"],
                    loan["payment_kind"],
                    accounts.get(loan["pay_from_handle"]),
                    loan["compounding_period"],
                    categories.get(loan["interest_category_handle"]),  # 0 or unknown: NULL
                ),
            ).lastrowid
            # Categories and accounts share the 0x80 handle space; an account wins.
            connection.executemany(
                "INSERT INTO loan_payment_splits(loan_id, line_number, category_id, "
                "account_id, amount_cents) VALUES (?, ?, ?, ?, ?)",
                (
                    (
                        loan_ids[loan["record_qid"]],
                        line,
                        None if target in accounts else categories.get(target),
                        accounts.get(target),
                        cents,
                    )
                    for line, (target, cents) in enumerate(loan["splits"])
                ),
            )
        connection.executemany(
            "INSERT INTO loan_rate_changes(record_qid, loan_id, effective_date, rate_percent, "
            "payment_cents) VALUES (?, ?, ?, ?, ?)",
            (
                (
                    rate["record_qid"],
                    loan_ids[rate["loan_qid"]],
                    rate["effective_date"],
                    rate["rate_percent"],
                    rate["payment_cents"],
                )
                for rate in rates
                if rate["loan_qid"] in loan_ids
            ),
        )
    return len(loans)
