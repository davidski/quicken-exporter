"""Stored investment lot assignments and the per-security average-cost flag.

Quicken stores a sell-to-lot match only when the user picked lots (specific
ID). Every other close is matched FIFO, or at average cost, when a report
runs; nothing about those is stored, so open lots, remaining shares and cost
basis are not exported.

Records (see ``docs/extraction-files.md``):

- ``0x0f9``, keyed (acquisition register ref, seq): ``+0`` u32 acquisition ref,
  ``+4`` u16 seq, ``+6`` u16 entry count (at most 10), then 24-byte entries:
  QDB close date, u32 closing register ref, shares closed in the lot's own
  (pre-split) terms, shares closed in the closing transaction's terms. Quicken
  reads them only for an acquisition whose ``0x0f7`` row has bit ``0x10000``
  set in the u32 at ``+95``.
- ``0x0f2`` security: byte ``0xB4`` bit 5 is probably "uses average cost"
  (read by ``SIUseAverageCost``; not checked against Quicken's UI).
"""

from __future__ import annotations

import sqlite3
import struct
from decimal import Decimal
from pathlib import Path

from .qdb_annotations import _qdb_date
from .qdb_financial import (
    ACCOUNT_INDEX_SIZE,
    SECURITY_NAME_RECORD_NAME,
    SECURITY_NAME_RECORD_SIZE,
    _read_fixed_records,
)
from .sqlite_export import _quantity

LOT_FILES = ("qdb-type-0f9.bin", "qdb-type-0f9-continued.bin")
LOT_RECORD_SIZE = 248
LOT_CAPACITY = 10
LOT_ENTRY_SIZE = 24
HAS_LOTS = 0x10000  # 0x0f7 u32 at +95
AVERAGE_COST_BYTE, AVERAGE_COST_BIT = 0xB4, 0x20  # 0x0f2


def share_value(value: int) -> Decimal:
    """Decode a QWUTIL share value: flag bit 63, fraction x 1e8 in bits 62-32, whole shares in 31-0."""
    fraction = (value >> 32) & 0x7FFFFFFF
    if not value >> 63 or fraction >= 10**8:
        raise ValueError(f"unknown share encoding {value:#018x}")
    return Decimal(value & 0xFFFFFFFF) + Decimal(fraction) / Decimal(10**8)


def _fixed(directory: Path, name: str, size: int) -> list[bytes]:
    path = directory / name
    return _read_fixed_records(path, size) if path.is_file() else []


def write_qdb_security_lot_sales_to_sqlite(
    source: str | Path, connection: sqlite3.Connection
) -> None:
    """Fill ``security_lot_sales`` and ``securities.uses_average_cost``.

    Rows link through ``transactions.qdb_register_ref``; a record is skipped
    when either transaction was not exported, and fails only if it would be.
    """
    directory = Path(source)
    connection.executemany(
        "UPDATE securities SET uses_average_cost = 1 WHERE qdb_security_ref = ?",
        (
            (struct.unpack_from("<I", record)[0],)
            for record in _fixed(directory, SECURITY_NAME_RECORD_NAME, SECURITY_NAME_RECORD_SIZE)
            if record[AVERAGE_COST_BYTE] & AVERAGE_COST_BIT
        ),
    )

    flagged = {
        struct.unpack_from("<I", record)[0]
        for record in _fixed(directory, "qdb-type-0f7.bin", ACCOUNT_INDEX_SIZE)
        if struct.unpack_from("<I", record, 95)[0] & HAS_LOTS
    }
    transaction_ids = dict(
        connection.execute(
            "SELECT qdb_register_ref, id FROM transactions WHERE qdb_register_ref IS NOT NULL"
        )
    )
    # Slots and continuations both key by the record's own (ref, seq); a zero
    # slot is empty.
    records = {
        struct.unpack_from("<IH", record): record
        for name in LOT_FILES
        for record in _fixed(directory, name, LOT_RECORD_SIZE)
        if struct.unpack_from("<I", record)[0]
    }
    rows = []
    for (acquisition_ref, seq), record in sorted(records.items()):
        acquisition_id = transaction_ids.get(acquisition_ref)
        if acquisition_ref not in flagged or acquisition_id is None:
            continue
        count = struct.unpack_from("<H", record, 6)[0]
        if count > LOT_CAPACITY:
            raise ValueError(f"lot record {acquisition_ref}/{seq} has {count} entries")
        for index in range(count):
            offset = 8 + LOT_ENTRY_SIZE * index
            closing_ref, lot_shares, close_shares = struct.unpack_from("<IQQ", record, offset + 4)
            closing_id = transaction_ids.get(closing_ref)
            if closing_id is None:
                continue
            close_date = _qdb_date(record, offset)
            if close_date is None:
                raise ValueError(f"lot record {acquisition_ref}/{seq} entry {index} has no date")
            rows.append(
                (
                    acquisition_id,
                    seq,
                    index,
                    closing_id,
                    close_date,
                    _quantity(share_value(lot_shares)),
                    _quantity(share_value(close_shares)),
                )
            )
    connection.executemany(
        """INSERT INTO security_lot_sales(
            acquisition_transaction_id, seq, entry_index, closing_transaction_id,
            close_date, shares_in_lot_terms, shares_in_close_terms
        ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
