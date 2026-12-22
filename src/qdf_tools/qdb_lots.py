"""Stored investment lot assignments, the average-cost flag and underlying securities.

Quicken stores a sell-to-lot match only when the user picked lots (specific
ID). Every other close is matched FIFO, or at average cost, when a report
runs; nothing about those is stored, so ``security_open_lots`` is replayed from the
transaction history by the capital-gains replay in ``report_reproduction``.

Records (see ``docs/extraction-files.md``):

- ``0x0f9``, keyed (acquisition register ref, seq): ``+0`` u32 acquisition ref,
  ``+4`` u16 seq, ``+6`` u16 entry count (at most 10), then 24-byte entries:
  QDB close date, u32 closing register ref, shares closed in the lot's own
  (pre-split) terms, shares closed in the closing transaction's terms. Quicken
  reads them only for an acquisition whose ``0x0f7`` row has bit ``0x10000``
  set in the u32 at ``+95``.
- ``0x0f2`` security: byte ``0xB4`` bit 5 is probably "uses average cost"
  (read by ``SIUseAverageCost``; not checked against Quicken's UI). ``+0x109``
  u16 is the underlying security's ref on ESPP and employee stock option
  securities, 0 on the rest.
"""

from __future__ import annotations

import sqlite3
import struct
from decimal import Decimal
from pathlib import Path

from .qdb_annotations import _qdb_date
from .qdb_budgets import _read_fixed_records, _read_register_records
from .qdb_financial import (
    ACCOUNT_INDEX_SIZE,
    SECURITY_NAME_RECORD_NAME,
    SECURITY_NAME_RECORD_SIZE,
    _security_underlying_refs,
)
from .sqlite_export import _quantity

LOT_FILES = ("qdb-type-0f9.bin", "qdb-type-0f9-continued.bin")
LOT_RECORD_SIZE = 248
LOT_CAPACITY = 10
LOT_ENTRY_SIZE = 24
HAS_LOTS = 0x10000  # 0x0f7 u32 at +95
# Values of security_open_lots.reason; meanings in docs/sqlite-schema.md.
POSITIONS_ONLY = "positions_only"
SHORT_SALE = "short_sale"
ESPP = "espp"
UNMODELLED_HISTORY = "unmodelled_history"
SHARES_MISMATCH = "shares_mismatch"
LOT_REASONS = (POSITIONS_ONLY, SHORT_SALE, ESPP, UNMODELLED_HISTORY, SHARES_MISMATCH)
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
    """Fill ``security_lot_sales``, ``securities.uses_average_cost`` and ``underlying_security_id``.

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

    connection.executemany(
        "UPDATE securities SET underlying_security_id = "
        "(SELECT id FROM securities AS u WHERE u.qdb_security_ref = ?) "
        "WHERE qdb_security_ref = ?",
        (
            (underlying_ref, ref)
            for ref, underlying_ref in _security_underlying_refs(directory).items()
        ),
    )

    register_path = directory / "qdb-type-0f7.bin"
    flagged = {
        struct.unpack_from("<I", record)[0]
        for record in (
            _read_register_records(register_path, ACCOUNT_INDEX_SIZE)
            if register_path.is_file()
            else ()
        )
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


# Why a holding has no lot detail; the replay's own failure, most specific first.
_UNMODELLED_REASONS = ((SHORT_SALE, {"ShtSell", "CvrShrt"}),)
_SHARE_TOLERANCE = Decimal("0.000001")
# Rows whose stored basis, signed, sums to a holding's basis of record.
_BASIS_ACTIONS = (
    "Bought", "BoughtX", "Added", "ReinvDiv", "ReinvSh", "ReinvLg", "ReinvInt", "Vest",
    "Sold", "SoldX", "Removed", "ShtSell", "Exercise",
)  # fmt: skip


def _mismatch_reason(connection: sqlite3.Connection, account_id: int, security_id: int) -> str:
    """Name why replayed shares miss the position: a short sale, which takes no lots, first."""
    reason = _unmodelled_reason(connection, account_id, security_id, None)
    return SHORT_SALE if reason == SHORT_SALE else SHARES_MISMATCH


def _unmodelled_reason(
    connection: sqlite3.Connection, account_id: int, security_id: int, security_type: str | None
) -> str:
    """Name why the replay could not model a holding, most specific first."""
    types = {
        row[0]
        for row in connection.execute(
            "SELECT transaction_type FROM investment_transactions "
            "WHERE account_id = ? AND security_id = ?",
            (account_id, security_id),
        )
    }
    return next(
        (code for code, found in _UNMODELLED_REASONS if types & found),
        ESPP if security_type == "ESPP" else UNMODELLED_HISTORY,
    )


def write_security_open_lots(connection: sqlite3.Connection) -> None:
    """Fill ``security_open_lots`` for every holding whose latest position exceeds rounding dust.

    Lots come from the capital-gains replay. A holding it cannot model, or whose
    replayed shares differ from the latest position, becomes one row with the
    position's shares, so the shares per holding always equal the position.
    """
    from .report_reproduction import UnsupportedReportError, _capital_gains_for_security
    from .sqlite_export import _money, _quantity

    positions_only = {
        row[0] for row in connection.execute("SELECT id FROM accounts WHERE is_positions_only = 1")
    }
    specific = {
        row[0]
        for row in connection.execute("SELECT acquisition_transaction_id FROM security_lot_sales")
    }
    acquired = dict(
        connection.execute(
            "SELECT transaction_id, COALESCE(acquired_date, transaction_date) "
            "FROM investment_transactions WHERE transaction_id IS NOT NULL"
        )
    )
    holdings = connection.execute(
        "SELECT p.account_id, p.security_id, p.shares, s.uses_average_cost, s.security_type "
        "FROM investment_position_balance_periods AS p "
        "JOIN securities AS s ON s.id = p.security_id "
        "WHERE p.next_balance_date IS NULL AND ABS(CAST(p.shares AS REAL)) > ? "
        "ORDER BY p.account_id, p.security_id",
        (float(_SHARE_TOLERANCE),),
    ).fetchall()
    rows = []
    for account_id, security_id, position, average, security_type in holdings:
        lots: dict = {}
        reason = None
        open_lots = []
        try:
            # Start after every date so no disposal is reported; end after all history.
            _capital_gains_for_security(
                connection, account_id, "", security_id, "9999-12-31", "9999-12-31", lots
            )
            open_lots = sorted(
                ((ref, lot) for ref, lot in lots.items() if lot.shares > Decimal("0.00000001")),
                key=lambda item: (item[1].acquired, item[0]),
            )
            replayed = sum((lot.shares for _, lot in open_lots), Decimal(0))
            if abs(replayed - Decimal(position)) > _SHARE_TOLERANCE:
                reason = _mismatch_reason(connection, account_id, security_id)
        except UnsupportedReportError:
            reason = _unmodelled_reason(connection, account_id, security_id, security_type)
        if reason:
            rows.append((account_id, security_id, None, None, position, None, None, reason))
            continue
        # An average-cost holding's basis of record is the stored basis summed over its
        # history; the replay's pool is the fallback when any of those rows lacks one.
        pool = sum((lot.basis for _, lot in open_lots), Decimal(0))
        if average:
            stored = [
                row[0]
                for row in connection.execute(
                    "SELECT cost_basis_amount FROM investment_transactions "
                    f"WHERE account_id = ? AND security_id = ? AND transaction_type IN "
                    f"({', '.join('?' * len(_BASIS_ACTIONS))})",
                    (account_id, security_id, *_BASIS_ACTIONS),
                )
            ]
            if stored and None not in stored:
                pool = sum((Decimal(value) for value in stored), Decimal(0))
        pool_shares = sum((lot.shares for _, lot in open_lots), Decimal(0))
        assigned = Decimal(0)
        for index, (ref, lot) in enumerate(open_lots):
            if average:
                # Pooled basis prorated by shares; the last lot takes the rounding remainder.
                basis = (
                    pool - assigned
                    if index == len(open_lots) - 1
                    else (pool * lot.shares / pool_shares).quantize(Decimal("0.01"))
                )
                assigned += basis
            else:
                basis = lot.basis
            rows.append(
                (
                    account_id,
                    security_id,
                    ref,
                    acquired.get(ref, lot.acquired.isoformat()),
                    _quantity(lot.shares),
                    _money(basis),
                    "average" if average else "specific" if ref in specific else "fifo",
                    POSITIONS_ONLY if account_id in positions_only else None,
                )
            )
    connection.executemany(
        "INSERT INTO security_open_lots(account_id, security_id, acquisition_transaction_id, "
        "acquired_date, shares, cost_basis_amount, basis_method, reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def write_security_lot_closes(connection: sqlite3.Connection) -> None:
    """Fill ``security_lot_closes`` and ``security_lot_close_coverage``.

    Replays every account and security with investment history, fully sold
    holdings included. A holding's closes are written only when its whole replay
    succeeds; every holding gets a coverage row either way.
    """
    from .report_reproduction import (
        LotClose,
        UnsupportedReportError,
        _capital_gains_for_security,
    )

    positions_only = {
        row[0] for row in connection.execute("SELECT id FROM accounts WHERE is_positions_only = 1")
    }
    holdings = connection.execute(
        "SELECT h.account_id, h.security_id, s.uses_average_cost, s.security_type, "
        "  (SELECT p.shares FROM investment_position_balance_periods AS p "
        "   WHERE p.account_id = h.account_id AND p.security_id = h.security_id "
        "     AND p.next_balance_date IS NULL) "
        "FROM (SELECT DISTINCT account_id, security_id FROM investment_transactions "
        "      WHERE security_id IS NOT NULL) AS h "
        "JOIN securities AS s ON s.id = h.security_id "
        "ORDER BY h.account_id, h.security_id"
    ).fetchall()
    closes, coverage = [], []
    for account_id, security_id, average, security_type, position in holdings:
        lots: dict = {}
        found: list[LotClose] = []
        try:
            _capital_gains_for_security(
                connection, account_id, "", security_id, "9999-12-31", "9999-12-31", lots, found
            )
        except UnsupportedReportError as error:
            reason = _unmodelled_reason(connection, account_id, security_id, security_type)
            coverage.append((account_id, security_id, 0, 0, reason, str(error)))
            continue
        replayed = sum((lot.shares for lot in lots.values() if lot.shares > 0), Decimal(0))
        reason = detail = None
        if account_id in positions_only:
            reason = POSITIONS_ONLY
        elif abs(replayed - Decimal(position or 0)) > _SHARE_TOLERANCE:
            reason = _mismatch_reason(connection, account_id, security_id)
            detail = f"replay leaves {_quantity(replayed)} shares, position is {position or 0}"
        coverage.append((account_id, security_id, 1, len(found), reason, detail))
        closes.extend(
            (
                account_id,
                security_id,
                close.acquisition_ref,
                close.closing_ref,
                close.close_date,
                _quantity(close.shares_in_lot_terms),
                _quantity(close.shares_in_close_terms),
                close.match_source,
                "average" if average else "lot",
                close.close_kind,
                close.discrepancy,
            )
            for close in found
        )
    connection.executemany(
        "INSERT INTO security_lot_closes(account_id, security_id, acquisition_transaction_id, "
        "closing_transaction_id, close_date, shares_in_lot_terms, shares_in_close_terms, "
        "match_source, basis_method, close_kind, discrepancy) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        closes,
    )
    connection.executemany(
        "INSERT INTO security_lot_close_coverage(account_id, security_id, is_replayed, "
        "close_count, reason, detail) VALUES (?, ?, ?, ?, ?, ?)",
        coverage,
    )
