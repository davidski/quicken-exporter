"""Parser for the structured financial transaction family exposed by qdb.dll."""

from __future__ import annotations

import csv
import datetime as dt
import math
import sqlite3
import struct
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .qdb_annotations import _qdb_date, write_qdb_transaction_annotations_to_sqlite
from .qdb_budgets import _read_fixed_records, _read_register_records, write_qdb_budgets_to_sqlite
from .qdb_loans import write_qdb_loans_to_sqlite
from .qdb_paychecks import REGISTER_COMPANION_SIZE, write_qdb_paychecks_to_sqlite
from .qdb_reports import write_qdb_reports_to_sqlite
from .qif import QifSplit, QifTransaction
from .qph import parse_qph_bytes, read_qph_stream
from .sqlite_export import (
    _account_id_with_metadata,
    _date,
    _finite,
    _materialize_categories,
    _money,
    _quantity,
    finish_export,
    link_transfers,
    write_transactions,
)
from .tax_schedule import TaxSchedule, write_tax_line_labels
from .text import decode_cp1252

TYPE_13C = 0x13C
TAG_CATALOG_TYPE = 0x7F
TAG_RECORD_SIZE = 135
RECORD_SIZE = 961
TYPE_80 = 0x80
PENDING_TRANSACTION_TYPE = 0x8E
PENDING_PAYEE_TYPE = 0xB7
ACCOUNT_INDEX_TYPE = 0x134
ACCOUNT_INDEX_SIZE = 211
# 0x0f7 flags u32 at +0x5F: bit 25 marks a Removed row as shares transferred out.
SHARES_TRANSFER_OUT_FLAG = 0x02000000
STATEMENT_KEY_OFFSET = 0x48  # 0x0f8 u32: key of the row's 0x09c reconciliation
# 0x0f8 QDB date at +0xE0: an Added row's Date Acquired (zero when unset).
COMPANION_ACQUIRED_DATE_OFFSET = 0xE0
REGISTER_TRANSACTION_TYPE = 0xF7
QDB_LINK_TYPE = 0x96
STRING_MAP_NAME = "qdb-string-map.tsv"
SECURITIES_NAME = "qdb-securities.tsv"
# qdb-securities.tsv names come from SIGetSecurityNameAndSymbol, which stops at
# 32 bytes. The 0xf2 companion keeps the full name per security.
SECURITY_NAME_RECORD_NAME = "qdb-type-0f2.bin"
SECURITY_NAME_RECORD_SIZE = 390
SECURITY_TYPES_NAME = "qdb-security-types.tsv"
# Display labels for the codes _SEC_GetTypeID returns (qaccess), from the en-US
# string table of qwmain.dll: code -> string resource ID -> text. Codes outside
# this table are kept as raw codes with no label.
SECURITY_TYPE_LABELS = {
    1: "Other",  # 0x2f28
    2: "Bond",  # 0x2f1e
    3: "CD",  # 0x2f1f
    4: "Emp. Stock Opt.",  # 0x2f26
    5: "Market Index",  # 0x2f27
    6: "Mutual Fund",  # 0x2f20
    7: "Stock",  # 0x2f21
    8: "ESPP",  # 0x2f29
    9: "US Savings Bond",  # 0x2f2a
    10: "Option",  # 0x2f33
    11: "Crypto",  # 0x2f34
    12: "Inv Partnership",  # 0x2f35
    13: "RSU",  # 0x2f36
}
# 0xf2 +0x10E bond type (AddBondInfoTags). Only Bond (2) and US Savings Bond (9) securities
# carry one; the field reads 0 on every other security, so it is NULL there.
BOND_SECURITY_TYPE_CODES = {2, 9}
BOND_TYPES = {
    0: "Corporate",
    1: "Fannie Mae",
    2: "Freddie Mac",
    3: "Ginnie Mae",
    4: "Municipal",
    5: "Treasury Bill",
    6: "Treasury Bond",
    7: "Treasury Note",
    8: "Other",
    9: "Zero Coupon",
}
PRICE_HISTORY_NAME = "qdb-price-history.tsv"
INVESTMENT_TRANSACTIONS_NAME = "qdb-investment-transactions.tsv"
ACCOUNT_STATUS_NAME = "qdb-account-status.tsv"
NATIVE_INVESTMENT_SIDECAR_FIELDS = [
    "register_ref",
    "account",
    "key",
    "security_ref",
    "shares",
    "price",
    "investment_amount",
    "transaction_amount",
    "backfill_pair",
    "is_backfill_cash",
    "transfer_qid",
    "xfer_account",
    "start_location",
    "destination_location",
    "native_cash_balance",
    "inv_txn_type",
    "inv_txn_type_name",
    "is_cash",
    "transaction_date",
]
# grant_ref (0x0f7 +0xB3) is the last column; extracts written before it was decoded lack it.
INVESTMENT_SIDECAR_HEADERS = (
    NATIVE_INVESTMENT_SIDECAR_FIELDS,
    [*NATIVE_INVESTMENT_SIDECAR_FIELDS, "grant_ref"],
)
# 0x080 catalog family (+0x04). Not the same numbering as HANDLE_ACCOUNT_TYPE_NAMES.
CATALOG_FAMILY_NAMES = {
    3: "Banking",
    4: "Credit Card",
    5: "Cash",
    # The type-0x80 catalog uses 6 for the asset family.  A separate native
    # IsHouseAccount predicate distinguishes the House subset.
    6: "Asset",
    7: "Loan",
    8: "Investing",
}
ACCOUNT_SUBTYPES = {
    (0, 1): "Savings",
    (2, 1): "Customer Invoices",
    (2, 3): "House",
    (2, 5): "Vehicle",
    (2, 6): "Home Inventory",
    (2, 7): "Estimates",
    (2, 10): "Tax Impact",
    (2, 11): "Tax Impact",
    (4, 1): "Vendor Invoices",
    (4, 3): "Sales Tax",
    (5, 0): "Brokerage",
    (5, 1): "401(k)",
    (5, 2): "IRA",
    (5, 3): "DRIP",
    (5, 8): "529",
}
IRA_TYPES = {
    0: "Unspecified",
    1: "Traditional",
    2: "Roth",
    3: "Coverdell ESA",
    4: "Keogh",
    5: "SEP",
    6: "SIMPLE",
}
# Account type: high byte of the account handle, as qdb-account-status.tsv stores it.
# ACCOUNT_SUBTYPES is keyed on this numbering.
HANDLE_ACCOUNT_TYPE_NAMES = {
    0: "Banking",
    1: "Cash",
    2: "Asset",
    3: "Credit Card",
    4: "Loan",
    5: "Investing",
}
# US-English names of Quicken's own accounts; used only when an extract lacks the
# fields that identify them (see qdb_internal_account_names).
QDB_INTERNAL_ACCOUNT_NAMES = frozenset(
    {
        "Tax Impact of 401(k) Accounts",
        "Unspecified Bill Presentment Account",
    }
)


def _cstring(record: bytes, start: int, end: int) -> str | None:
    value = record[start:end].split(b"\x00", 1)[0]
    text = decode_cp1252(value).strip()
    return text or None


def _register_date(record: bytes) -> dt.date:
    """Register row date at +0x06: day u8, month u8, year - 1900 u16. Raises ValueError."""
    day, month, years = struct.unpack_from("<BBH", record, 6)
    return dt.date(1900 + years, month, day)


def _date_word(word: int) -> dt.date | None:
    year = (word >> 24) + 1900
    month = (word >> 16) & 0xFF
    day = (word >> 8) & 0xFF
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


# 0x13c +0x3A8 once reviewed (+0x5F = 1). Other codes are unknown and export as NULL.
REVIEW_STATUS_CODES = {0x19: "accepted", 0x99: "accepted", 0x20: "deleted"}


def _review_status(record: bytes) -> str | None:
    """Return the Downloaded Transactions tab state: +0x5F reviewed, +0x3A8 how."""
    if not record[0x5F]:
        return "pending"
    return REVIEW_STATUS_CODES.get(record[0x3A8])


def _accept_method(record: bytes) -> str | None:
    """Return how an accepted download reached the register: bit 0x80 of +0x3A8 = new row."""
    if _review_status(record) != "accepted":
        return None
    return "new" if record[0x3A8] & 0x80 else "matched"


def parse_qdb_type13c(source: str | Path) -> list[QifTransaction]:
    """Parse the extracted qdb type 0x13c transaction records.

    The 0x13c family is a fixed-size, API-decoded record stream.  It contains
    33,489 records in the current disposable financial QDF.  Fields not yet
    assigned a stable Quicken meaning remain in ``raw`` as exact hex.
    """
    source = Path(source)
    data = source.read_bytes()
    if len(data) < 8:
        raise ValueError("qdb extract is truncated")
    size, count = struct.unpack_from("<II", data)
    if size != RECORD_SIZE:
        raise ValueError(f"unexpected 0x13c record size: {size}")
    expected = 8 + size * count
    if len(data) != expected:
        raise ValueError(f"qdb extract length {len(data)} != expected {expected}")

    transactions: list[QifTransaction] = []
    for key in range(1, count + 1):
        record = data[8 + (key - 1) * size : 8 + key * size]
        date_word = struct.unpack_from("<I", record, 0x74)[0]
        date = _date_word(date_word) or _date_word(struct.unpack_from("<I", record, 0x78)[0])
        cents = struct.unpack_from("<q", record, 0x61)[0]
        # A leading sentinel byte precedes the fixed-width FITID string.
        fit_id = _cstring(record, 0x81, 0x184)
        payee = _cstring(record, 0x15, 0x5C)
        raw = {
            "qdb_type": f"0x{TYPE_13C:x}",
            "key": key,
            "qdb_internal_id": struct.unpack_from("<I", record, 0)[0],
            "date_word": f"0x{date_word:08x}",
            "amount_cents": cents,
            "fit_id": fit_id,
            "flags_5c": record[0x5C:0x61].hex(),
            "review_status": _review_status(record),
            "accept_method": _accept_method(record),
            "raw_hex": record.hex(),
        }
        transactions.append(
            QifTransaction(
                account="QDB financial transactions (0x13c)",
                section="QDB:0x13c",
                date=date,
                amount=Decimal(cents) / Decimal(100),
                payee=payee,
                number=fit_id,
                fit_id=fit_id,
                raw=raw,
            )
        )
    return transactions


def parse_qdb_tag_catalog(source: str | Path) -> dict[int, tuple[str, int, str | None]]:
    """Read native tag metadata from the fixed-size type-0x7f catalog."""
    records = _read_fixed_records(Path(source), TAG_RECORD_SIZE)
    result: dict[int, tuple[str, int, str | None]] = {}
    for record in records:
        handle = struct.unpack_from("<I", record, 0)[0]
        name = _cstring(record, 4, 68)
        if handle and name:
            result[handle] = (name, int(bool(record[0x83] & 0x01)), _cstring(record, 0x41, 0x83))
    return result


def _upsert_metadata(connection: sqlite3.Connection, rows: list[tuple[str, str]]) -> None:
    connection.executemany(
        "INSERT INTO metadata(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        rows,
    )


def _record_issue(
    connection: sqlite3.Connection,
    lenient: bool,
    code: str,
    message: str,
    *,
    account: str | None = None,
    native_ref: str | None = None,
    issue_date: str | None = None,
    amount: str | None = None,
    transaction_id: int | None = None,
) -> None:
    """Fail the export as before, or in lenient mode record the problem.

    Call this only for a row that refers to something missing; after it
    returns, the caller must skip the row.
    """
    if not lenient:
        raise ValueError(message)
    connection.execute(
        "INSERT INTO export_issues("
        "code, severity, account, native_ref, issue_date, amount, transaction_id, message) "
        "VALUES (?, 'error', ?, ?, ?, ?, ?, ?)",
        (code, account, native_ref, issue_date, amount, transaction_id, message),
    )


def _qdb_tag_names(directory: Path) -> dict[int, str]:
    path = directory / "qdb-type-07f.bin"
    return (
        {handle: name for handle, (name, _, _) in parse_qdb_tag_catalog(path).items()}
        if path.is_file()
        else {}
    )


def parse_qdb_account_names(source: str | Path) -> dict[int, str]:
    """Read the decoded account catalog (item type 0x80)."""
    names: dict[int, str] = {}
    for record in _read_fixed_records(Path(source), 850):
        handle = struct.unpack_from("<I", record, 0)[0]
        # Type 0x80 stores a one-byte text-length marker before the name.
        name = _cstring(record, 5, len(record))
        if name:
            names[handle] = name
    return names


def parse_qdb_accounts(source: str | Path) -> dict[int, tuple[str, str | None]]:
    """Read account names and Quicken's high-level account kind from type 0x80."""
    accounts = {}
    for record in _read_fixed_records(Path(source), 850):
        handle = struct.unpack_from("<I", record, 0)[0]
        name = _cstring(record, 5, len(record))
        if name and record[4] in CATALOG_FAMILY_NAMES:
            accounts[handle] = (name, CATALOG_FAMILY_NAMES.get(record[4]))
    return accounts


def qdb_internal_account_names(source: str | Path) -> frozenset[str]:
    """Names of the accounts Quicken keeps for its own use, found by their fields.

    Account type 7 in the handle's high byte is internal: subtype 1 is the broken
    transfer account ("Unspecified Account", which Validate and Repair points
    orphaned transfers at) and subtype 2 the bill presentment placeholder. The
    401(k) tax impact account is investing (family 8) subtype 5.
    Subtypes come from the 0x0a3 records (+0x66) and the account-status sidecar.
    An extract with neither falls back to the US-English names.
    """
    directory = Path(source)
    catalog = directory / "qdb-type-080.bin"
    if not catalog.is_file():
        return QDB_INTERNAL_ACCOUNT_NAMES
    subtypes: dict[int, int] = {}
    status = directory / ACCOUNT_STATUS_NAME
    if status.is_file():
        with status.open(encoding="utf-8-sig", newline="") as source_file:
            for row in csv.DictReader(source_file, delimiter="\t"):
                handle, subtype = row.get("qdb_handle") or "", row.get("account_subtype") or ""
                if handle.isdigit() and subtype.isdigit():
                    subtypes[int(handle)] = int(subtype)
    records = directory / "qdb-type-0a3.bin"
    if records.is_file():
        for record in _read_fixed_records(records, 278):
            subtypes[struct.unpack_from("<H", record, 4)[0]] = record[0x66]
    if not subtypes:
        return QDB_INTERNAL_ACCOUNT_NAMES
    names = set()
    for record in _read_fixed_records(catalog, 850):
        handle = struct.unpack_from("<I", record)[0]
        subtype = subtypes.get(handle)
        if (handle >> 8 == 7 and subtype in (1, 2)) or (record[4] == 8 and subtype == 5):
            name = _cstring(record, 5, len(record))
            if name:
                names.add(name)
    return frozenset(names)


def write_qdb_account_status_to_sqlite(
    source: str | Path,
    destination: str | Path,
    *,
    exclude_names: set[str] | None = None,
) -> int:
    """Apply native QDB account types and status flags to ``accounts``.

    The native sidecar keeps Quicken's two independent hide settings, while
    ``is_hidden`` is the analytics-friendly OR of those display settings.
    ``is_separate`` comes from QDB's separate-account status bit (the native
    accessor is unfortunately named ``ACCT_IsHidden``).  Native-listed
    accounts are inserted from the type-0x80 name catalog even when they have
    no transaction rows.
    """
    sidecar = Path(source) / ACCOUNT_STATUS_NAME
    if not sidecar.is_file():
        return 0
    updated = 0
    exclude_names = exclude_names or set()
    with (
        sqlite3.connect(destination) as connection,
        sidecar.open(encoding="utf-8-sig", newline="") as source_file,
    ):
        reader = csv.DictReader(source_file, delimiter="\t")
        expected = [
            "qdb_handle",
            "account_type",
            "account_subtype",
            "is_closed",
            "is_separate",
            "is_hidden_in_bar",
            "is_hidden_in_list",
        ]
        extended = expected + [
            "ira_type",
            "is_tax_deferred",
            "is_single_mutual_fund",
            "credit_limit_cents",
        ]
        described = extended + ["description"]
        if reader.fieldnames not in (expected, extended, described):
            raise ValueError(f"unexpected {ACCOUNT_STATUS_NAME} header: {reader.fieldnames}")
        catalog_path = Path(source) / "qdb-type-080.bin"
        catalog_names = parse_qdb_account_names(catalog_path) if catalog_path.is_file() else {}
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("invalid account status row")
            handle = int(row["qdb_handle"])
            if catalog_names.get(handle) in exclude_names:
                continue
            native_code = int(row["account_type"])
            account_type = HANDLE_ACCOUNT_TYPE_NAMES.get(native_code)
            if account_type is None:
                # Only fail for a row that would reach accounts: a catalog account
                # (inserted below) or one already written from the registers.
                if (
                    handle not in catalog_names
                    and not connection.execute(
                        "SELECT 1 FROM accounts WHERE qdb_handle = ?", (handle,)
                    ).fetchone()
                ):
                    continue
                raise ValueError(f"unknown account type {native_code} for handle {handle}")
            account_subtype = int(row["account_subtype"])
            if not 0 <= account_subtype <= 255:
                raise ValueError(f"invalid account subtype for handle {handle}")
            subtype = ACCOUNT_SUBTYPES.get((native_code, account_subtype))
            if subtype in ("House", "Vehicle"):
                account_type = subtype
            ira_type = deferred = single_fund = credit_limit = None
            description = row.get("description") or None
            if reader.fieldnames != expected:
                deferred = int(row["is_tax_deferred"])
                single_fund = int(row["is_single_mutual_fund"])
                if deferred not in (0, 1) or single_fund not in (0, 1):
                    raise ValueError(f"invalid account status for handle {handle}")
                if subtype == "IRA":
                    designation = int(row["ira_type"])
                    if not 0 <= designation <= 65535:
                        raise ValueError(f"invalid IRA type for handle {handle}")
                    ira_type = IRA_TYPES.get(designation)
                elif row["ira_type"]:
                    raise ValueError(f"unexpected IRA type for handle {handle}")
                if native_code == 3:
                    credit_limit = int(row["credit_limit_cents"])
                    if not -(2**63) <= credit_limit < 2**63:
                        raise ValueError(f"invalid credit limit for handle {handle}")
                elif row["credit_limit_cents"]:
                    raise ValueError(f"unexpected credit limit for handle {handle}")
            closed = int(row["is_closed"])
            separate = int(row["is_separate"])
            hidden_bar = int(row["is_hidden_in_bar"])
            hidden_list = int(row["is_hidden_in_list"])
            if any(value not in (0, 1) for value in (closed, separate, hidden_bar, hidden_list)):
                raise ValueError(f"invalid account status for handle {handle}")
            if handle in catalog_names:
                connection.execute(
                    "INSERT INTO accounts(name, account_type, qdb_handle) VALUES (?, ?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET "
                    "account_type = excluded.account_type, "
                    "qdb_handle = COALESCE(accounts.qdb_handle, excluded.qdb_handle)",
                    (catalog_names[handle], account_type, handle),
                )
            cursor = connection.execute(
                "UPDATE accounts SET "
                "account_type = ?, account_subtype = ?, ira_type = ?, "
                "is_tax_deferred = ?, is_single_mutual_fund = ?, credit_limit_cents = ?, "
                "description = ?, "
                "is_closed = ?, is_separate = ?, is_hidden = ?, "
                "is_hidden_in_bar = ?, is_hidden_in_list = ? WHERE qdb_handle = ?",
                (
                    account_type,
                    subtype,
                    ira_type,
                    deferred,
                    single_fund,
                    credit_limit,
                    description,
                    closed,
                    separate,
                    int(bool(hidden_bar or hidden_list)),
                    hidden_bar,
                    hidden_list,
                    handle,
                ),
            )
            updated += cursor.rowcount
    return updated


def _read_account_index(source: Path) -> dict[int, int]:
    data = source.read_bytes()
    if len(data) < 16:
        raise ValueError("account index extract is truncated")
    magic, version, size, count = struct.unpack_from("<4sIII", data)
    if magic != b"QATM" or version != 1 or size != ACCOUNT_INDEX_SIZE:
        raise ValueError("unexpected account index header")
    expected = 16 + count * (8 + size)
    if len(data) != expected:
        raise ValueError(f"account index length {len(data)} != expected {expected}")
    result: dict[int, int] = {}
    for index in range(count):
        offset = 16 + index * (8 + size)
        handle, _ = struct.unpack_from("<II", data, offset)
        internal_id = struct.unpack_from("<I", data, offset + 8)[0]
        if internal_id in result and result[internal_id] != handle:
            raise ValueError(f"duplicate account index key {internal_id}")
        result[internal_id] = handle
    return result


def parse_qdb_string_map(source: str | Path) -> dict[int, str]:
    """Read the reversible QDB string-pool sidecar emitted by the extractor."""
    result: dict[int, str] = {}
    path = Path(source)
    if not path.is_file():
        return result
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        key, separator, text = line.partition("\t")
        if not separator:
            continue
        try:
            result[int(key)] = text
        except ValueError:
            continue
    return result


def _qdb_memo_overrides(
    directory: Path, strings: dict[int, str], transactions: list[QifTransaction]
) -> dict[str, str]:
    """Read memo string references from legacy 0x86 transaction rows.

    The first dword in a legacy row is overloaded: for rows with a memo it is
    a string-pool ID, while rows without a memo use the transaction's internal
    ID.  Because those integer spaces overlap, a blind string lookup can turn
    an internal ID into an unrelated memo.  Require the reference to differ
    from the canonical transaction ID before accepting it as memo text.
    """
    source = directory / "qdb-type-086.bin"
    if not source.is_file():
        return {}
    strings = parse_qdb_string_map(directory / STRING_MAP_NAME)
    internal_by_fit = {
        transaction.number: int(transaction.raw["qdb_internal_id"])
        for transaction in transactions
        if transaction.number
    }
    result: dict[str, str] = {}
    for record in _read_fixed_records(source, RECORD_SIZE):
        fit_id = _cstring(record, 0x81, 0x184)
        reference = struct.unpack_from("<I", record, 0)[0]
        if not fit_id or reference == internal_by_fit.get(fit_id):
            continue
        memo = strings.get(reference)
        if memo and fit_id:
            result[fit_id] = memo
    return result


def _qdb_native_memo_overrides(
    directory: Path, transactions: list[QifTransaction]
) -> dict[str, str]:
    """Join memo text returned by Quicken's Transaction API to 0x13c rows.

    The native API is called against account-register (0x0f7) records, whose
    internal IDs are also present in the legacy 0x086 stream.  FITID is the
    stable bridge from that stream to the canonical 0x13c transaction.  This
    avoids guessing from overlapping string-pool integer IDs and preserves
    the exact displayed memo text (including capitalization and punctuation).
    """
    source = directory / "qdb-register-memo.tsv"
    legacy_path = directory / "qdb-type-086.bin"
    if not source.is_file() or not legacy_path.is_file():
        return {}
    refs_by_fit: dict[str, list[int]] = {}
    for record in _read_fixed_records(legacy_path, RECORD_SIZE):
        fit_id = _cstring(record, 0x81, 0x184)
        if fit_id:
            refs_by_fit.setdefault(fit_id, []).append(struct.unpack_from("<I", record, 0)[0])
    native_by_ref: dict[int, str] = {}
    for line in source.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) < 3:
            continue
        try:
            register_ref = int(fields[0])
        except ValueError:
            continue
        memo = fields[2].strip()
        if memo:
            native_by_ref[register_ref] = memo
    result: dict[str, str] = {}
    register_by_canonical: dict[int, int] = {}
    link_path = directory / "qdb-type-096.bin"
    if link_path.is_file():
        groups: dict[bytes, dict[int, int]] = {}
        for record in _read_fixed_records(link_path, 50):
            item_type = struct.unpack_from("<H", record, 8)[0]
            if item_type in (ACCOUNT_INDEX_TYPE, REGISTER_TRANSACTION_TYPE):
                groups.setdefault(record[0x22:0x32], {})[item_type] = struct.unpack_from(
                    "<I", record, 4
                )[0]
        for linked in groups.values():
            canonical_id = linked.get(ACCOUNT_INDEX_TYPE)
            register_id = linked.get(REGISTER_TRANSACTION_TYPE)
            if canonical_id is not None and register_id is not None:
                register_by_canonical[canonical_id] = register_id
    for transaction in transactions:
        fit_id = transaction.number
        if not fit_id:
            continue
        refs = refs_by_fit.get(fit_id, [])
        if not refs:
            linked_register = register_by_canonical.get(int(transaction.raw["qdb_internal_id"]))
            if linked_register is not None:
                refs = [linked_register]
        memos = {native_by_ref[ref] for ref in refs if ref in native_by_ref}
        if len(memos) == 1:
            result[fit_id] = next(iter(memos))
    return result


def _qdb_native_split_overrides(
    directory: Path,
    transactions: list[QifTransaction],
    catalog_names: dict[int, str],
    account_catalog: dict[int, tuple[str, str | None]],
    *,
    include_unsplit: bool = False,
) -> tuple[dict[str, list[QifSplit]], list[QifTransaction]]:
    """Read split lines returned by qaccess's native Transaction object."""
    source = directory / "qdb-register-splits.tsv"
    legacy_path = directory / "qdb-type-086.bin"
    if not source.is_file():
        return {}, transactions if include_unsplit else []
    strings = parse_qdb_string_map(directory / STRING_MAP_NAME)
    tag_names = _qdb_tag_names(directory)
    by_register: dict[int, list[QifSplit]] = {}
    for line in source.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) < 9:
            continue
        try:
            register_ref = int(fields[0])
            split_index = int(fields[1])
            category_handle = int(fields[2])
            tag_handle = int(fields[3])
            memo_ref = int(fields[4])
            amount_cents = int(fields[5])
        except ValueError:
            continue
        # The legacy TSV calls +4 transfer_handle, but it belongs to the tag catalog.
        category = catalog_names.get(category_handle) if category_handle else None
        if category_handle in account_catalog:
            category = f"[{catalog_names.get(category_handle, str(category_handle))}]"
        memo = strings.get(memo_ref) if memo_ref not in (0, 0xFFFFFFFF) else None
        by_register.setdefault(register_ref, []).append(
            QifSplit(
                category=category,
                memo=memo,
                amount=Decimal(amount_cents) / Decimal(100),
                tag=tag_names.get(tag_handle),
                raw={
                    "qdb_type": "native transaction split",
                    "qdb_register_ref": register_ref,
                    "qdb_split_index": split_index,
                    "qdb_category_handle": category_handle,
                    "qdb_tag_handle": tag_handle,
                    "qdb_memo_ref": memo_ref,
                    "raw_hex": fields[6],
                },
            )
        )
    if not by_register and not include_unsplit:
        return {}, []

    refs_by_fit: dict[str, list[int]] = {}
    if legacy_path.is_file():
        for record in _read_fixed_records(legacy_path, RECORD_SIZE):
            fit_id = _cstring(record, 0x81, 0x184)
            if fit_id:
                refs_by_fit.setdefault(fit_id, []).append(struct.unpack_from("<I", record, 0)[0])

    register_by_canonical: dict[int, int] = {}
    link_path = directory / "qdb-type-096.bin"
    if link_path.is_file():
        groups: dict[bytes, dict[int, int]] = {}
        for record in _read_fixed_records(link_path, 50):
            item_type = struct.unpack_from("<H", record, 8)[0]
            if item_type in (ACCOUNT_INDEX_TYPE, REGISTER_TRANSACTION_TYPE):
                groups.setdefault(record[0x22:0x32], {})[item_type] = struct.unpack_from(
                    "<I", record, 4
                )[0]
        for linked in groups.values():
            canonical_id = linked.get(ACCOUNT_INDEX_TYPE)
            register_id = linked.get(REGISTER_TRANSACTION_TYPE)
            if canonical_id is not None and register_id is not None:
                register_by_canonical[canonical_id] = register_id

    result: dict[str, list[QifSplit]] = {}
    used_register_refs: set[int] = set()
    for transaction in transactions:
        fit_id = transaction.number
        if not fit_id:
            continue
        refs = list(refs_by_fit.get(fit_id, []))
        linked_register = register_by_canonical.get(int(transaction.raw["qdb_internal_id"]))
        if linked_register is not None and linked_register not in refs:
            refs.append(linked_register)
        candidates = [by_register[ref] for ref in refs if ref in by_register]
        if not candidates:
            continue
        # A transaction should have one register representation.  If legacy
        # and identity joins both find it, prefer the first identical set.
        result[fit_id] = candidates[0]
        used_register_refs.update(ref for ref in refs if ref in by_register)

    native_memos: dict[int, str] = {}
    native_check_numbers = _read_qdb_register_check_numbers(directory)
    memo_path = directory / "qdb-register-memo.tsv"
    if memo_path.is_file():
        for line in memo_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            fields = line.split("\t")
            if len(fields) >= 3 and fields[2].strip():
                try:
                    native_memos[int(fields[0])] = fields[2].strip()
                except ValueError:
                    continue

    register_only: list[QifTransaction] = []
    register_path = directory / "qdb-type-0f7.bin"
    fit_ids_by_register = _read_qdb_register_fit_ids(directory)
    if register_path.is_file():
        for record in _read_register_records(register_path, ACCOUNT_INDEX_SIZE):
            register_ref = struct.unpack_from("<I", record, 0)[0]
            if (
                not include_unsplit and register_ref not in by_register
            ) or register_ref in used_register_refs:
                continue
            try:
                register_date = _register_date(record)
            except ValueError:
                continue
            account_handle = struct.unpack_from("<H", record, 4)[0]
            payee = strings.get(struct.unpack_from("<I", record, 0x63)[0])
            amount_cents = struct.unpack_from("<q", record, 0x24)[0]
            category_handle = struct.unpack_from("<I", record, 0x4E)[0]
            category = catalog_names.get(category_handle)
            if category_handle in account_catalog:
                category = f"[{catalog_names.get(category_handle, str(category_handle))}]"
            # Register body offset 0x52 is the register's tag handle.
            tag = tag_names.get(struct.unpack_from("<I", record, 0x52)[0])
            fit_ids = fit_ids_by_register.get(register_ref, set())
            fit_id = next(iter(fit_ids)) if len(fit_ids) == 1 else None
            # RegTransaction::GetTransferQid: the other leg's register ref, or
            # zero/self/0xffffffff when the row is not a transfer.
            transfer_ref = struct.unpack_from("<I", record, 0x56)[0]
            if transfer_ref in (0, register_ref, 0xFFFFFFFF):
                transfer_ref = None
            # Investment trade commission/fee, int64 cents at 0xAB; zero
            # on every non-trade row.
            commission_cents = struct.unpack_from("<q", record, 0xAB)[0]
            account_type = (account_catalog.get(account_handle) or (None, None))[1]
            # Flags u32 at 0x5F: bits 2-3 are the clear status (0 none, 1 c, 2 R).
            clear_status = (record[0x5F] >> 2) & 3
            # Helper check-number text only reaches the memo TSV for rows with
            # a memo and equals the record's text field, so the record decode
            # below covers every row.
            number_text = _register_check_number(record)
            check_number = native_check_numbers.get(register_ref) or number_text or None
            register_only.append(
                QifTransaction(
                    account=catalog_names.get(
                        account_handle, f"QDB account handle {account_handle}"
                    ),
                    account_type=account_type,
                    section="QDB:0xf7",
                    date=register_date,
                    amount=Decimal(amount_cents) / Decimal(100),
                    payee=payee,
                    memo=native_memos.get(register_ref),
                    cleared=_decode_qdb_clear_status(clear_status),
                    number=check_number,
                    fit_id=fit_id,
                    category="--Split--" if register_ref in by_register else category,
                    tag=tag,
                    splits=by_register.get(register_ref, []),
                    commission=Decimal(commission_cents) / Decimal(100)
                    if commission_cents
                    else None,
                    raw={
                        "qdb_type": "0xf7 register split",
                        "qdb_register_ref": register_ref,
                        "qdb_account_handle": account_handle,
                        "qdb_transfer_register_ref": transfer_ref,
                        "fit_id": fit_id,
                        "check_number": check_number,
                        "qdb_clear_status": clear_status,
                        "qdb_split_count": len(by_register.get(register_ref, [])),
                        "raw_hex": record.hex(),
                    },
                )
            )
    return result, register_only


def parse_qdb_register_transactions(source: str | Path) -> list[QifTransaction]:
    """Parse the complete native account-register transaction stream."""
    directory = Path(source)
    names_path = directory / "qdb-type-080.bin"
    if not names_path.is_file():
        return []
    catalog_names = parse_qdb_account_names(names_path)
    account_catalog = parse_qdb_accounts(names_path)
    _, transactions = _qdb_native_split_overrides(
        directory,
        [],
        catalog_names,
        account_catalog,
        include_unsplit=True,
    )
    transactions = [
        transaction
        for transaction in transactions
        if transaction.raw.get("qdb_account_handle") not in (None, 0)
    ]
    investment_rows = _read_qdb_investment_register_rows(directory)
    for transaction in transactions:
        register_ref = transaction.raw.get("qdb_register_ref")
        row = investment_rows.get(register_ref)
        if row is None or int(row["security_ref"]) == 0:
            continue
        transaction.security = row["security_name"]
        transaction.price = Decimal(row["price"])
        transaction.quantity = abs(Decimal(row["shares"]))
        # Money or shares leaving the account are negative; BoughtX keeps the
        # positive sign of its bank-side legs.
        magnitude = abs(Decimal(row["transaction_amount"]) / Decimal(100))
        outflow = row["action"] in {"Bought", "SoldX", "Removed"}
        transaction.amount = -magnitude if outflow else magnitude
        transaction.raw["qdb_investment_action"] = row["action"]
        transaction.category = None

    return transactions


def _full_security_names(directory: Path) -> dict[int, str]:
    """Read untruncated security names from the native 0xf2 companion.

    Each 390-byte record holds the uint32 security ref at offset 0 and the
    name as a cp1252 C string at offset 4.
    """
    path = directory / SECURITY_NAME_RECORD_NAME
    if not path.is_file():
        return {}
    result: dict[int, str] = {}
    for record in _read_fixed_records(path, SECURITY_NAME_RECORD_SIZE):
        ref = struct.unpack_from("<I", record, 0)[0]
        name = _cstring(record, 4, len(record))
        if ref and name:
            result[ref] = name
    return result


# Asset-class labels from Quicken's US table. The country profile
# (UPROF_GetCountry) is not exported, so the raw code is kept beside the label.
SECURITY_ASSET_CLASSES = {
    0: "Unclassified",
    1: "Domestic Bonds",
    2: "Large Cap Stocks",
    3: "Small Cap Stocks",
    4: "Global Bonds",
    5: "International Stocks",
    6: "Money Market",
    7: "Other",
    8: "Bonds",
    9: "Stocks",
    10: "Cash",
    11: "Mid Cap Stocks",
    12: "Crypto",
    13: "Alternative",
    **{14 + index: f"Custom{index + 1}" for index in range(8)},
    0xFFFF: "Asset Mixture",
}


def _security_type_sidecar(directory: Path) -> dict[int, tuple[int, int | None]]:
    """Read qdb-security-types.tsv: security ref -> (raw type index, type code).

    The code is None when the C# side did not resolve it (raw index 0 or above
    32). The file is absent in older extracts, which leaves every type NULL.
    """
    path = directory / SECURITY_TYPES_NAME
    if not path.is_file():
        return {}
    result: dict[int, tuple[int, int | None]] = {}
    with path.open(encoding="utf-8-sig", newline="") as source_file:
        reader = csv.DictReader(source_file, delimiter="\t")
        expected = ["qdb_security_ref", "security_type_index", "security_type_code"]
        if reader.fieldnames != expected:
            raise ValueError(f"unexpected {SECURITY_TYPES_NAME} header: {reader.fieldnames}")
        for row in reader:
            code_text = row["security_type_code"].strip()
            result[int(row["qdb_security_ref"])] = (
                int(row["security_type_index"]),
                int(code_text) if code_text else None,
            )
    return result


def _decode_security_type(
    raw_index: int, sidecar_index: int | None, code: int | None
) -> tuple[int | None, str | None]:
    """Return (code, label) for a security. Zero, unresolved, or stale data gives NULLs.

    A sidecar row only counts when its raw index equals the 0xf2 record's
    byte 0xB3, so a sidecar from a different extract cannot label a record.
    Code 0 means no type. Codes outside the label table keep the raw code
    with a NULL label.
    """
    if raw_index == 0 or sidecar_index != raw_index or not code:
        return None, None
    return code, SECURITY_TYPE_LABELS.get(code)


def _security_record_columns(directory: Path, strings: dict[int, str]) -> list[dict[str, object]]:
    """Decode per-security flags and classification from the 0xf2 record.

    Offsets: ``0xB2`` bit ``0x40`` Watch; ``0xB3`` investment-type index (raw,
    1-based into the QDB file header's investment table, not resolved here);
    ``0xB4`` bit ``0x10`` Hide and bit ``0x80`` Download Quotes; ``0xC0`` u16
    asset-class code; ``0xD4`` u32 string-pool reference: the security's current
    ID from the Security List CUSIP field (a CUSIP, ticker or other ID);
    ``0x10E`` i32 bond type (only for Bond and US Savings Bond types);
    ``0x13E`` f64 coupon rate (NULL when 0).
    """
    path = directory / SECURITY_NAME_RECORD_NAME
    if not path.is_file():
        return []
    rows = []
    types = _security_type_sidecar(directory)
    for record in _read_fixed_records(path, SECURITY_NAME_RECORD_SIZE):
        security_ref = struct.unpack_from("<I", record, 0)[0]
        if not security_ref:
            continue
        asset_class = struct.unpack_from("<H", record, 0xC0)[0]
        cusip_ref = struct.unpack_from("<I", record, 0xD4)[0]
        sidecar_index, sidecar_code = types.get(security_ref, (None, None))
        type_code, type_label = _decode_security_type(record[0xB3], sidecar_index, sidecar_code)
        bond_code = (
            struct.unpack_from("<i", record, 0x10E)[0]
            if type_code in BOND_SECURITY_TYPE_CODES
            else None
        )
        coupon_rate = struct.unpack_from("<d", record, 0x13E)[0]
        rows.append(
            {
                "qdb_security_ref": security_ref,
                "security_type_code": type_code,
                "security_type": type_label,
                "asset_class_code": asset_class,
                "asset_class": SECURITY_ASSET_CLASSES.get(asset_class),
                "cusip_id": strings.get(cusip_ref) if cusip_ref not in (0, 0xFFFFFFFF) else None,
                "is_watched": int(bool(record[0xB2] & 0x40)),
                "is_hidden": int(bool(record[0xB4] & 0x10)),
                "download_quotes": int(bool(record[0xB4] & 0x80)),
                "bond_type_code": bond_code,
                "bond_type": BOND_TYPES.get(bond_code),
                # Never seen nonzero in a real file; 0 means unset.
                "coupon_rate": coupon_rate if coupon_rate and math.isfinite(coupon_rate) else None,
            }
        )
    return rows


def _security_underlying_refs(directory: Path) -> dict[int, int]:
    """Map security ref to its underlying security ref (0xf2 ``0x109`` u16).

    Set on employee stock options and ESPP securities; 0 means none.
    """
    path = directory / SECURITY_NAME_RECORD_NAME
    if not path.is_file():
        return {}
    links = {}
    for record in _read_fixed_records(path, SECURITY_NAME_RECORD_SIZE):
        security_ref = struct.unpack_from("<I", record, 0)[0]
        underlying_ref = struct.unpack_from("<H", record, 0x109)[0]
        if security_ref and underlying_ref:
            links[security_ref] = underlying_ref
    return links


def _security_name(name: str, full_names: dict[int, str], security_ref: int) -> str:
    """Prefer the full native name when the TSV name is a truncated prefix of it."""
    name = name.strip()
    full = full_names.get(security_ref, "")
    return full if len(full) > len(name) and full.startswith(name) else name


def _read_qdb_investment_register_rows(directory: Path) -> dict[int, dict[str, str]]:
    path = directory / INVESTMENT_TRANSACTIONS_NAME
    securities_path = directory / SECURITIES_NAME
    if not path.is_file() or not securities_path.is_file():
        return {}
    full_names = _full_security_names(directory)
    securities: dict[int, str] = {}
    with securities_path.open(encoding="utf-8-sig", newline="") as source_file:
        for row in csv.DictReader(source_file, delimiter="\t"):
            security_ref = int(row["qdb_security_ref"])
            securities[security_ref] = _security_name(row["name"], full_names, security_ref)
    result: dict[int, dict[str, str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as source_file:
        for row in csv.DictReader(source_file, delimiter="\t"):
            security_ref = int(row["security_ref"])
            if security_ref not in securities:
                continue
            result[int(row["register_ref"])] = {
                **row,
                "security_name": securities[security_ref],
                "action": row["inv_txn_type_name"].strip(),
            }
    return result


def write_qdb_tag_catalog_to_sqlite(source: str | Path, destination: str | Path) -> int:
    """Materialize the native type-0x7f tag catalog."""
    path = Path(source) / "qdb-type-07f.bin"
    if not path.is_file():
        return 0
    tags = parse_qdb_tag_catalog(path)
    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO tags(name, qdb_handle, is_hidden, description) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET "
            "qdb_handle = COALESCE(tags.qdb_handle, excluded.qdb_handle), "
            "is_hidden = excluded.is_hidden, description = excluded.description",
            (
                (name, handle, is_hidden, description)
                for handle, (name, is_hidden, description) in tags.items()
            ),
        )
    return len(tags)


CATEGORY_GROUP_RECORD = "qdb-type-146.bin"


def parse_qdb_category_groups(path: Path) -> dict[int, tuple[int, str]]:
    """Read category groups (type 0x146, 84 bytes): ID -> (sort index, name).

    These are the groups ``0x80 +0x32A`` and kind-0 budget group rows name;
    the tag catalog (0x7f) only shares their numbering.
    """
    if not path.is_file():
        return {}
    groups = {}
    for record in _read_fixed_records(path, 84):
        group_id, sort_index = struct.unpack_from("<II", record)
        name = _cstring(record, 8, 8 + 41)
        if group_id and name:
            groups[group_id] = (sort_index, name)
    return groups


def write_qdb_category_catalog_to_sqlite(source: str | Path, destination: str | Path) -> int:
    """Add native categories that have no transaction in the export window.

    The category catalog is stored in QDF type 0x80 beside account names.
    ``:ZZZZZ`` entries are Quicken's internal category-group sentinels and are
    excluded from the category table.  Their handles are kept in
    ``budget_category_remainders`` so budget lines that target them can be
    attributed to the parent category.
    """
    directory = Path(source)
    names_path = directory / "qdb-type-080.bin"
    if not names_path.is_file():
        return 0
    account_handles = set(parse_qdb_accounts(names_path))
    names = parse_qdb_account_names(names_path)
    category_rows = sorted(
        (
            qdb_handle,
            name,
        )
        for qdb_handle, name in names.items()
        if (qdb_handle not in account_handles or name == "Cash") and not name.endswith(":ZZZZZ")
    )
    sentinel_rows = sorted(
        (qdb_handle, name, name.removesuffix(":ZZZZZ"))
        for qdb_handle, name in names.items()
        if name.endswith(":ZZZZZ")
    )
    category_handles = {handle for handle, _ in category_rows}
    strings = parse_qdb_string_map(directory / STRING_MAP_NAME)
    groups = parse_qdb_category_groups(directory / CATEGORY_GROUP_RECORD)
    category_metadata = []
    for record in _read_fixed_records(names_path, 850):
        handle = struct.unpack_from("<I", record, 0)[0]
        if handle not in category_handles:
            continue
        description_id = struct.unpack_from("<I", record, 0x2B0)[0]
        group_handle = struct.unpack_from("<H", record, 0x32A)[0]
        tax_value = struct.unpack_from("<H", record, 0x2AD)[0]
        tax_ref = tax_value >> 4
        # +0x04 low nibble: 0 income, 1 expense; a sub-category repeats its root's type.
        category_type = record[4] & 0x0F
        category_metadata.append(
            (
                strings.get(description_id) if description_id not in (0, 0xFFFFFFFF) else None,
                group_handle if group_handle not in (0, 0xFFFF) else None,
                groups[group_handle][1] if group_handle in groups else None,
                tax_ref if tax_value != 0xFFFF and tax_ref else None,
                int(bool(record[0x2AB] & 0x80)),
                {0: 1, 1: 0}.get(category_type),
                handle,
            )
        )
    with sqlite3.connect(destination) as connection:
        connection.execute("DELETE FROM category_groups")
        connection.executemany(
            "INSERT INTO category_groups(id, sort_index, name) VALUES (?, ?, ?)",
            ((group_id, *group) for group_id, group in groups.items()),
        )
        connection.execute("DELETE FROM budget_category_remainders")
        connection.executemany(
            "INSERT INTO budget_category_remainders(qdb_handle, name, parent_name) VALUES (?, ?, ?)",
            sentinel_rows,
        )
        connection.executemany(
            "INSERT INTO categories(name, qdb_handle) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET "
            "qdb_handle = COALESCE(categories.qdb_handle, excluded.qdb_handle)",
            ((name, qdb_handle) for qdb_handle, name in category_rows),
        )
        connection.executemany(
            "UPDATE categories SET description = ?, group_id = ?, "
            "group_name = ?, tax_line_item_ref = ?, is_hidden = ?, is_income = ? WHERE qdb_handle = ?",
            category_metadata,
        )

        _materialize_categories(connection)
    return len(category_rows)


def _qdb_register_memo_candidates(
    directory: Path,
    strings: dict[int, str],
    transactions: list[QifTransaction],
    account_handles: dict[int, int],
) -> dict[str, str]:
    """Recover memo text held by decoded register (0x0f7) records.

    The register family is the only decoded family that carries Quicken's
    displayed memo reference.  Its rows are dated on the register date rather
    than the posted date, so they are joined conservatively by account,
    amount, displayed payee, and a short date window.  Rows whose primary slot
    is not a live QDB string are deliberately ignored; those values are
    internal references, not memo text.
    """
    source = directory / "qdb-type-0f7.bin"
    if not source.is_file():
        return {}
    register_rows = _read_register_records(source, ACCOUNT_INDEX_SIZE)
    transaction_internal_ids = {
        int(transaction.raw["qdb_internal_id"]) for transaction in transactions
    }
    candidates: dict[tuple[int | None, Decimal, str, dt.date], list[str]] = {}
    for record in register_rows:
        reference = struct.unpack_from("<I", record, 0)[0]
        if reference in transaction_internal_ids:
            continue
        memo = strings.get(reference)
        if not memo:
            continue
        display_id = struct.unpack_from("<I", record, 0x63)[0]
        display_payee = strings.get(display_id)
        if not display_payee:
            continue
        try:
            register_date = _register_date(record)
        except ValueError:
            continue
        handle = struct.unpack_from("<H", record, 4)[0]
        amount = Decimal(struct.unpack_from("<q", record, 0x24)[0]) / Decimal(100)
        candidates.setdefault((handle, amount, display_payee, register_date), []).append(memo)

    result: dict[str, str] = {}
    for transaction in transactions:
        if transaction.date is None or not transaction.payee:
            continue
        internal_id = int(transaction.raw["qdb_internal_id"])
        handle = account_handles.get(internal_id)
        matches: set[str] = set()
        for (
            candidate_handle,
            amount,
            payee,
            register_date,
        ), memos in candidates.items():
            if (
                candidate_handle != handle
                or amount != transaction.amount
                or payee != transaction.payee
            ):
                continue
            if dt.timedelta(0) <= transaction.date - register_date <= dt.timedelta(days=7):
                matches.update(memos)
        if len(matches) == 1:
            result[transaction.number or f"qdb:{internal_id}"] = next(iter(matches))
    return result


def _qdb_category(
    record: bytes, strings: dict[int, str]
) -> tuple[str | None, int | None, str | None]:
    """Resolve the category/transfer marker from decoded record string slots.

    Quicken's category strings are marked with a leading ``=`` in the string
    pool.  Newer records use offset 0xa0; older/migrated rows can carry the
    same marker in the primary slot at offset zero.  A bracketed marker is a
    transfer account and is intentionally preserved in ``category`` so the
    SQLite writer can split it into ``transfer_account``.
    """
    for offset in (0xA0, 0):
        if offset + 4 > len(record):
            continue
        string_id = struct.unpack_from("<I", record, offset)[0]
        text = strings.get(string_id)
        if not text or not (text.startswith("=") or (text.startswith("[") and text.endswith("]"))):
            continue
        value = text.removeprefix("=")
        return value or None, string_id, text
    return None, None, None


def _pending_payee_overrides(
    directory: Path, strings: dict[int, str]
) -> dict[tuple[dt.date | None, Decimal, str | None, str | None], str]:
    """Return user-normalized payees for the current downloaded transactions.

    Type 0x08e contains the small current-download transaction set in the same
    961-byte layout as 0x13c.  Its ordinally paired 0x0b7 record stores the
    user-facing payee string ID at 0x63 and the downloaded payee string ID at
    0x67.  The full transaction signature joins this set back to 0x13c without
    relying on date/payee alone.
    """
    transaction_path = directory / "qdb-type-08e.bin"
    payee_path = directory / "qdb-type-0b7.bin"
    if not transaction_path.is_file() or not payee_path.is_file():
        return {}
    pending = _read_fixed_records(transaction_path, RECORD_SIZE)
    payees = _read_fixed_records(payee_path, ACCOUNT_INDEX_SIZE)
    if len(pending) != len(payees):
        return {}

    result = {}
    for transaction_record, payee_record in zip(pending, payees, strict=True):
        normalized_id = struct.unpack_from("<I", payee_record, 0x63)[0]
        downloaded_id = struct.unpack_from("<I", payee_record, 0x67)[0]
        normalized = strings.get(normalized_id)
        downloaded = strings.get(downloaded_id) or _cstring(transaction_record, 0x15, 0x5C)
        if not normalized or not downloaded:
            continue
        date_word = struct.unpack_from("<I", transaction_record, 0x74)[0]
        date = _date_word(date_word) or _date_word(
            struct.unpack_from("<I", transaction_record, 0x78)[0]
        )
        amount = Decimal(struct.unpack_from("<q", transaction_record, 0x61)[0]) / Decimal(100)
        fit_id = _cstring(transaction_record, 0x81, 0x184)
        result[(date, amount, fit_id, downloaded)] = normalized
    return result


def _pending_category_overrides(
    directory: Path,
    catalog_names: dict[int, str],
    account_catalog: dict[int, tuple[str, str | None]],
) -> dict[tuple[dt.date | None, Decimal, str | None, str | None], str]:
    transaction_path = directory / "qdb-type-08e.bin"
    payee_path = directory / "qdb-type-0b7.bin"
    if not transaction_path.is_file() or not payee_path.is_file():
        return {}
    pending = _read_fixed_records(transaction_path, RECORD_SIZE)
    payees = _read_fixed_records(payee_path, ACCOUNT_INDEX_SIZE)
    result: dict[tuple[dt.date | None, Decimal, str | None, str | None], str] = {}
    for transaction_record, payee_record in zip(pending, payees, strict=False):
        handle = struct.unpack_from("<I", payee_record, 0x4E)[0]
        category = catalog_names.get(handle)
        if not category or handle in account_catalog:
            continue
        date_word = struct.unpack_from("<I", transaction_record, 0x74)[0]
        date = _date_word(date_word) or _date_word(
            struct.unpack_from("<I", transaction_record, 0x78)[0]
        )
        amount = Decimal(struct.unpack_from("<q", transaction_record, 0x61)[0]) / Decimal(100)
        fit_id = _cstring(transaction_record, 0x81, 0x184)
        downloaded = _cstring(transaction_record, 0x15, 0x5C)
        result[(date, amount, fit_id, downloaded)] = category
    return result


def _display_payee_overrides(
    directory: Path,
    strings: dict[int, str],
    transactions: list[QifTransaction],
    account_handles: dict[int, int],
) -> dict[int, str]:
    """Map canonical internal IDs to Quicken's register/display payees.

    Type 0x96 supplies the object identity shared by the canonical 0x134 row
    and its 0x0f7 register row.  The latter's string slot at 0x63 is the payee
    Quicken displays after automatic or manual renaming.
    """
    link_path = directory / "qdb-type-096.bin"
    register_path = directory / "qdb-type-0f7.bin"
    if not link_path.is_file() or not register_path.is_file():
        return {}

    groups: dict[bytes, dict[int, int]] = {}
    for record in _read_fixed_records(link_path, 50):
        item_type = struct.unpack_from("<H", record, 8)[0]
        if item_type not in (ACCOUNT_INDEX_TYPE, REGISTER_TRANSACTION_TYPE):
            continue
        identity = record[0x22:0x32]
        if identity == bytes(16):
            continue
        groups.setdefault(identity, {})[item_type] = struct.unpack_from("<I", record, 4)[0]

    register_by_internal = {
        struct.unpack_from("<I", record, 0)[0]: record
        for record in _read_register_records(register_path, ACCOUNT_INDEX_SIZE)
    }
    result: dict[int, str] = {}
    for linked in groups.values():
        canonical_id = linked.get(ACCOUNT_INDEX_TYPE)
        register_id = linked.get(REGISTER_TRANSACTION_TYPE)
        register = register_by_internal.get(register_id) if register_id is not None else None
        if canonical_id is None or register is None:
            continue
        payee = strings.get(struct.unpack_from("<I", register, 0x63)[0])
        if payee:
            result[canonical_id] = payee

    # A small number of newly downloaded rows have not yet acquired a shared
    # 0x96 identity.  Accept only a unique register candidate with the same
    # account and amount whose register date precedes the posted date by no
    # more than seven days.
    register_candidates: dict[tuple[int, Decimal], list[tuple[dt.date, str]]] = {}
    for register in register_by_internal.values():
        payee = strings.get(struct.unpack_from("<I", register, 0x63)[0])
        try:
            date = _register_date(register)
        except ValueError:
            continue
        if not payee:
            continue
        handle = struct.unpack_from("<H", register, 4)[0]
        amount = Decimal(struct.unpack_from("<q", register, 0x24)[0]) / Decimal(100)
        register_candidates.setdefault((handle, amount), []).append((date, payee))

    for transaction in transactions:
        internal_id = int(transaction.raw["qdb_internal_id"])
        if internal_id in result or transaction.date is None:
            continue
        handle = account_handles.get(internal_id)
        candidates = [
            payee
            for date, payee in register_candidates.get((handle, transaction.amount), [])
            if dt.timedelta(0) <= transaction.date - date <= dt.timedelta(days=7)
        ]
        if len(candidates) == 1:
            result[internal_id] = candidates[0]
    return result


def _register_category_overrides(
    directory: Path,
    catalog_names: dict[int, str],
    account_catalog: dict[int, tuple[str, str | None]],
    strings: dict[int, str],
    transactions: list[QifTransaction],
    display_payees: dict[int, str],
    account_handles: dict[int, int],
) -> dict[int, str]:
    """Resolve categories and transfers from native register rows.

    The canonical 0x13c rows carry the stable FITID, while the native register
    row carries the category or transfer handle at offset 0x4e.  Prefer the
    legacy 0x086 FITID bridge when available, then use the 0x096 identity link
    and the constrained date/amount/payee fallback for rows without a FITID
    bridge.
    """
    link_path = directory / "qdb-type-096.bin"
    register_path = directory / "qdb-type-0f7.bin"
    legacy_path = directory / "qdb-type-086.bin"
    if not register_path.is_file():
        return {}
    register_by_internal = {
        struct.unpack_from("<I", record, 0)[0]: record
        for record in _read_register_records(register_path, ACCOUNT_INDEX_SIZE)
    }

    def register_category(record: bytes) -> str | None:
        handle = struct.unpack_from("<I", record, 0x4E)[0]
        name = catalog_names.get(handle)
        if not name:
            return None
        if handle in account_catalog:
            return f"[{name}]"
        return name

    result: dict[int, str] = {}

    if link_path.is_file():
        groups: dict[bytes, dict[int, int]] = {}
        for record in _read_fixed_records(link_path, 50):
            item_type = struct.unpack_from("<H", record, 8)[0]
            if item_type in (ACCOUNT_INDEX_TYPE, REGISTER_TRANSACTION_TYPE):
                groups.setdefault(record[0x22:0x32], {})[item_type] = struct.unpack_from(
                    "<I", record, 4
                )[0]
        for linked in groups.values():
            canonical_id = linked.get(ACCOUNT_INDEX_TYPE)
            register_id = linked.get(REGISTER_TRANSACTION_TYPE)
            register = register_by_internal.get(register_id) if register_id is not None else None
            if canonical_id is None or register is None:
                continue
            category = register_category(register)
            if category:
                result[canonical_id] = category

    # The 0x086 rows carry the same FITID as 0x13c and their first dword is the
    # register reference used by the 0xf7 extraction.  This is the stable
    # bridge for the many canonical rows that do not have a 0x096 identity.
    if legacy_path.is_file():
        refs_by_fit: dict[str, list[int]] = {}
        for record in _read_fixed_records(legacy_path, RECORD_SIZE):
            fit_id = _cstring(record, 0x81, 0x184)
            if fit_id:
                refs_by_fit.setdefault(fit_id, []).append(struct.unpack_from("<I", record, 0)[0])
        for transaction in transactions:
            internal_id = int(transaction.raw["qdb_internal_id"])
            if internal_id in result:
                continue
            fit_id = transaction.fit_id or transaction.number
            values = {
                register_category(register_by_internal[register_ref])
                for register_ref in refs_by_fit.get(fit_id or "", [])
                if register_ref in register_by_internal
            }
            values.discard(None)
            if len(values) == 1:
                result[internal_id] = next(iter(values))

    candidates: dict[tuple[int, Decimal, str], list[tuple[dt.date, str]]] = {}
    for register in register_by_internal.values():
        payee = strings.get(struct.unpack_from("<I", register, 0x63)[0], "")
        if not payee:
            continue
        try:
            date = _register_date(register)
        except ValueError:
            continue
        handle = struct.unpack_from("<H", register, 4)[0]
        amount = Decimal(struct.unpack_from("<q", register, 0x24)[0]) / Decimal(100)
        category = register_category(register)
        if category:
            candidates.setdefault((handle, amount, payee), []).append((date, category))
    for transaction in transactions:
        internal_id = int(transaction.raw["qdb_internal_id"])
        if internal_id in result or transaction.date is None:
            continue
        payee = display_payees.get(internal_id) or transaction.payee or ""
        matches = [
            category
            for date, category in candidates.get(
                (account_handles.get(internal_id), transaction.amount, payee), []
            )
            if dt.timedelta(0) <= transaction.date - date <= dt.timedelta(days=7)
        ]
        if matches and len(set(matches)) == 1:
            result[internal_id] = matches[0]
    return result


def parse_qdb_financial_extract(source: str | Path) -> list[QifTransaction]:
    """Parse 0x13c transactions and join their complete account index.

    ``source`` is the Windows extractor directory containing 0x13c, 0x134,
    and 0x80 files.  The index has one row per canonical transaction, so this
    join does not rely on payee or date heuristics.
    """
    directory = Path(source)
    transaction_source = directory / "qdb-type-13c.bin"
    transactions = parse_qdb_type13c(transaction_source)
    transaction_bytes = transaction_source.read_bytes()
    account_catalog = parse_qdb_accounts(directory / "qdb-type-080.bin")
    catalog_names = parse_qdb_account_names(directory / "qdb-type-080.bin")
    account_names = {handle: item[0] for handle, item in account_catalog.items()}
    by_internal = _read_account_index(directory / "qdb-account-map-134.bin")
    index_records = _read_fixed_records(directory / "qdb-type-134.bin", ACCOUNT_INDEX_SIZE)
    strings = parse_qdb_string_map(directory / STRING_MAP_NAME)
    payee_overrides = _pending_payee_overrides(directory, strings)
    pending_categories = _pending_category_overrides(directory, catalog_names, account_catalog)
    memo_overrides = _qdb_memo_overrides(directory, strings, transactions)
    native_memo_overrides = _qdb_native_memo_overrides(directory, transactions)
    native_split_overrides, register_split_transactions = _qdb_native_split_overrides(
        directory, transactions, catalog_names, account_catalog
    )
    register_memo_candidates = _qdb_register_memo_candidates(
        directory, strings, transactions, by_internal
    )
    display_payees = _display_payee_overrides(directory, strings, transactions, by_internal)
    register_categories = _register_category_overrides(
        directory,
        catalog_names,
        account_catalog,
        strings,
        transactions,
        display_payees,
        by_internal,
    )
    for transaction in transactions:
        record_offset = 8 + (int(transaction.raw["key"]) - 1) * RECORD_SIZE
        record = transaction_bytes[record_offset : record_offset + RECORD_SIZE]
        index_record = index_records[int(transaction.raw["key"]) - 1]
        category, category_id, category_text = _qdb_category(record, strings)
        category_handle = struct.unpack_from("<I", index_record, 0x4E)[0]
        category_name = catalog_names.get(category_handle)
        if category_name and category_handle not in account_catalog:
            category = category_name
            category_id = category_handle
            category_text = category
        register_category = register_categories.get(int(transaction.raw["qdb_internal_id"]))
        if register_category:
            category = register_category
            category_id = None
            category_text = category
        pending_category = pending_categories.get(
            (
                transaction.date,
                transaction.amount,
                transaction.number,
                transaction.downloaded_payee or transaction.payee,
            )
        )
        if pending_category:
            category = pending_category
            category_id = None
            category_text = category
        memo = native_memo_overrides.get(transaction.number or "")
        if not memo:
            memo = memo_overrides.get(transaction.number or "")
        if not memo:
            memo = register_memo_candidates.get(
                transaction.number or f"qdb:{int(transaction.raw['qdb_internal_id'])}"
            )
        if memo:
            transaction.memo = memo
        if category:
            transaction.category = category
            transaction.raw["qdb_category_string_id"] = category_id
            transaction.raw["qdb_category_string"] = category_text
        splits = native_split_overrides.get(transaction.number or "")
        if splits:
            transaction.splits = splits
            transaction.category = "--Split--"
            transaction.raw["qdb_split_count"] = len(splits)
        payee_signature = (
            transaction.date,
            transaction.amount,
            transaction.number,
            transaction.payee,
        )
        internal_id = int(transaction.raw["qdb_internal_id"])
        normalized_payee = display_payees.get(internal_id) or payee_overrides.get(payee_signature)
        if normalized_payee and normalized_payee != transaction.payee:
            transaction.downloaded_payee = transaction.payee
            transaction.payee_source = "QDB register displayed payee"
            transaction.payee = normalized_payee
        handle = by_internal.get(internal_id)
        if handle is None:
            transaction.account = "QDB account unresolved"
            transaction.raw["qdb_account_handle"] = None
            transaction.raw["qdb_account_name_source"] = "unresolved"
        else:
            transaction.account = account_names.get(handle, f"QDB account handle {handle}")
            catalog_item = account_catalog.get(handle)
            transaction.account_type = catalog_item[1] if catalog_item else None
            transaction.raw["qdb_account_handle"] = handle
            transaction.raw["qdb_account_name_source"] = "QDB type 0x80"
    transactions.extend(register_split_transactions)
    check_numbers_by_fit_id = _read_qdb_check_numbers_by_fit_id(directory)
    check_numbers_by_register = _read_qdb_register_check_numbers(directory)
    check_numbers_by_internal_id = _read_qdb_canonical_check_numbers(directory)
    for transaction in transactions:
        fit_id = transaction.fit_id or transaction.raw.get("fit_id")
        if transaction.raw.get("qdb_type") == "0x13c":
            internal_id = transaction.raw.get("qdb_internal_id")
            transaction.number = (
                check_numbers_by_internal_id.get(internal_id)
                if isinstance(internal_id, int)
                else None
            )
            if transaction.number is None and isinstance(fit_id, str) and fit_id:
                transaction.number = check_numbers_by_fit_id.get(fit_id)
        elif isinstance(fit_id, str) and fit_id and transaction.number is None:
            register_ref = transaction.raw.get("qdb_register_ref")
            if isinstance(register_ref, int):
                transaction.number = check_numbers_by_register.get(register_ref)
        if isinstance(fit_id, str) and fit_id:
            transaction.fit_id = fit_id
            transaction.raw["fit_id"] = fit_id

    return transactions


def write_qdb_security_prices_to_sqlite(
    source: str | Path, destination: str | Path, *, lenient: bool = False
) -> tuple[int, int]:
    """Materialize qaccess security metadata and normalized daily quotes."""
    directory = Path(source)
    securities_path = directory / SECURITIES_NAME
    prices_path = directory / PRICE_HISTORY_NAME
    if not securities_path.is_file() and not prices_path.is_file():
        return 0, 0
    if not securities_path.is_file() or not prices_path.is_file():
        raise ValueError("incomplete QDB security-price sidecars")

    security_count = 0
    price_count = 0
    refs: dict[int, int] = {}
    full_names = _full_security_names(directory)
    with sqlite3.connect(destination) as connection:
        with securities_path.open(encoding="utf-8-sig", newline="") as source_file:
            reader = csv.DictReader(source_file, delimiter="\t")
            expected = ["qdb_security_ref", "name", "symbol"]
            if reader.fieldnames != expected:
                raise ValueError(f"unexpected {SECURITIES_NAME} header: {reader.fieldnames}")
            for row in reader:
                security_ref = int(row["qdb_security_ref"])
                name = _security_name(row["name"].strip(), full_names, security_ref)
                if security_ref <= 0 or not name:
                    raise ValueError(f"invalid security row: {row}")
                cursor = connection.execute(
                    "INSERT INTO securities(qdb_security_ref, name, symbol) VALUES (?, ?, ?)",
                    (security_ref, name, row["symbol"].strip() or None),
                )
                refs[security_ref] = cursor.lastrowid
                security_count += 1
        # Older sidecars have no 0xf2 record, so these columns stay NULL.
        connection.executemany(
            """UPDATE securities SET security_type_code = :security_type_code, security_type = :security_type,
                   asset_class_code = :asset_class_code, asset_class = :asset_class,
                   cusip_id = :cusip_id,
                   is_watched = :is_watched, is_hidden = :is_hidden,
                   download_quotes = :download_quotes,
                   bond_type_code = :bond_type_code, bond_type = :bond_type,
                   coupon_rate = :coupon_rate
               WHERE qdb_security_ref = :qdb_security_ref""",
            _security_record_columns(directory, parse_qdb_string_map(directory / STRING_MAP_NAME)),
        )

        with prices_path.open(encoding="utf-8-sig", newline="") as source_file:
            reader = csv.DictReader(source_file, delimiter="\t")
            legacy_expected = [
                "qdb_security_ref",
                "price_date",
                "price",
                "high",
                "low",
                "volume",
            ]
            if reader.fieldnames != legacy_expected:
                raise ValueError(f"unexpected {PRICE_HISTORY_NAME} header: {reader.fieldnames}")
            for row in reader:
                security_ref = int(row["qdb_security_ref"])
                security_id = refs.get(security_ref)
                # Parse everything first: a malformed row is structural, even in lenient mode.
                price_date = dt.date.fromisoformat(row["price_date"]).isoformat()
                price = row["price"].strip()
                if not price:
                    raise ValueError(f"price is missing for QDB security {security_ref}")
                volume = int(row["volume"]) if row["volume"].strip() else None
                price_text, high, low = (
                    _quantity(price),
                    _quantity(row["high"].strip()),
                    _quantity(row["low"].strip()),
                )
                if security_id is None:
                    _record_issue(
                        connection,
                        lenient,
                        "price_unknown_security",
                        f"price references unknown QDB security {security_ref}",
                        native_ref=str(security_ref),
                        issue_date=price_date,
                        amount=price_text,
                    )
                    continue
                connection.execute(
                    """INSERT INTO security_prices(
                        security_id, price_date, price, high, low, volume
                    ) VALUES (?, ?, ?, ?, ?, ?)""",
                    (security_id, price_date, price_text, high, low, volume),
                )
                price_count += 1
        _upsert_metadata(
            connection,
            [
                ("security_count", str(security_count)),
                ("security_price_count", str(price_count)),
            ],
        )
    return security_count, price_count


def write_qph_security_prices_to_sqlite(qdf_path: str | Path, destination: str | Path) -> int:
    """Overlay quote rows decoded from the QDF's embedded ``.QPH`` stream."""
    with sqlite3.connect(destination) as connection:
        rows = connection.execute(
            "SELECT id, symbol FROM securities WHERE symbol IS NOT NULL AND symbol <> ''"
        ).fetchall()
        symbol_to_ids: dict[str, list[int]] = defaultdict(list)
        for security_id, symbol in rows:
            symbol_to_ids[symbol].append(security_id)

        quotes = parse_qph_bytes(read_qph_stream(qdf_path), set(symbol_to_ids))
        values = []
        for quote in quotes:
            for security_id in symbol_to_ids[quote.symbol]:
                values.append(
                    (
                        security_id,
                        quote.price_date.isoformat(),
                        _quantity(quote.price),
                        _quantity(quote.high),
                        _quantity(quote.low),
                        quote.volume,
                    )
                )
        connection.executemany(
            """INSERT INTO security_prices(
                   security_id, price_date, price, high, low, volume
               ) VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(security_id, price_date) DO UPDATE SET
                   price = excluded.price,
                   high = excluded.high,
                   low = excluded.low,
                   volume = excluded.volume""",
            values,
        )
        total = connection.execute("SELECT COUNT(*) FROM security_prices").fetchone()[0]
        _upsert_metadata(
            connection,
            [
                ("security_price_count", str(total)),
                ("security_price_qph_count", str(len(values))),
            ],
        )
    return len(values)


def _read_account_key_map(source: Path) -> dict[tuple[int, int], int]:
    data = (source / "qdb-account-map-134.bin").read_bytes()
    if len(data) < 16:
        raise ValueError("QDB account map is truncated")
    magic, version, record_size, count = struct.unpack_from("<4sIII", data)
    if magic != b"QATM" or version != 1 or record_size != ACCOUNT_INDEX_SIZE:
        raise ValueError("unexpected QDB account map layout")
    expected = 16 + count * (8 + record_size)
    if len(data) != expected:
        raise ValueError("QDB account map length does not match its header")
    result: dict[tuple[int, int], int] = {}
    for index in range(count):
        offset = 16 + index * (8 + record_size)
        account_handle, account_key = struct.unpack_from("<II", data, offset)
        internal_id = struct.unpack_from("<I", data, offset + 8)[0]
        result[(account_handle, account_key)] = internal_id
    return result


def _read_qdb_register_fit_ids(source: Path) -> dict[int, set[str]]:
    """Map native register references to legacy FITIDs when available.

    The account/key ordinal used by the native ``0xf7`` register collection is
    not the same ordinal used by the ``0x134`` canonical account index.  The
    legacy ``0x086`` rows carry the register reference and its FITID, which is
    the safe bridge between the two representations.
    """
    path = source / "qdb-type-086.bin"
    if not path.is_file():
        return {}
    result: dict[int, set[str]] = defaultdict(set)
    for record in _read_fixed_records(path, RECORD_SIZE):
        register_ref = struct.unpack_from("<I", record, 0)[0]
        fit_id = _cstring(record, 0x81, RECORD_SIZE)
        if fit_id:
            result[register_ref].add(fit_id)
    return result


# Register (0x0f7) check-number display codes for negative values at +0x30.
REGISTER_CHECK_CODES = {
    -1: "Print",
    -4: "FIXED",
    -5: "Send",
    -6: "DEP",
    -7: "TXFR",
    -8: "ATM",
    -9: "EFT",
}


def _register_check_number(record: bytes) -> str:
    """Decode the check number Quicken's register shows for a 0x0f7 row.

    Offsets 0x2C..0x38 are a union.  A non-zero u32 at 0x2C means text
    (Windows-1252, NUL terminated, at most 12 characters; it can be empty).
    Otherwise the i32 at 0x30 is a positive check number or a negative
    display code.  The i32 at 0x0A is only the register sort key.
    """
    if struct.unpack_from("<I", record, 0x2C)[0]:
        text = decode_cp1252(record[0x2C:0x38].split(b"\0", 1)[0])
        return text.strip() if text.isprintable() else ""
    value = struct.unpack_from("<i", record, 0x30)[0]
    # -11 (online transfer) uses display text not yet confirmed, so it stays blank.
    return str(value) if value > 0 else REGISTER_CHECK_CODES.get(value, "")


def _read_qdb_register_check_numbers(source: Path) -> dict[int, str]:
    """Read native user-facing check/transaction numbers by register reference."""
    path = source / "qdb-register-memo.tsv"
    if not path.is_file():
        return {}
    result: dict[int, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as source_file:
        reader = csv.DictReader(source_file, delimiter="\t")
        if "check_number" not in (reader.fieldnames or []):
            return result
        for row in reader:
            value = (row.get("check_number") or "").strip()
            if not value:
                continue
            try:
                result[int(row["register_ref"])] = value
            except (KeyError, TypeError, ValueError):
                continue
    return result


def _decode_qdb_clear_status(value: int | None) -> str | None:
    """Translate Quicken's register clear-status enum to ``transactions.cleared`` values."""
    return {
        0: None,
        1: "c",
        2: "R",
    }.get(value)


def _read_qdb_canonical_check_numbers(source: Path) -> dict[int, str]:
    """Read check numbers queried directly from canonical transaction objects."""
    path = source / "qdb-canonical-check-numbers.tsv"
    if not path.is_file():
        return {}
    result: dict[int, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as source_file:
        reader = csv.DictReader(source_file, delimiter="\t")
        if "check_number" not in (reader.fieldnames or []):
            return result
        for row in reader:
            value = (row.get("check_number") or "").strip()
            if not value:
                continue
            try:
                result[int(row["qdb_internal_id"])] = value
            except (KeyError, TypeError, ValueError):
                continue
    return result


def _read_qdb_check_numbers_by_fit_id(source: Path) -> dict[str, str]:
    """Join native check numbers back to canonical transactions through FITIDs."""
    check_by_register = _read_qdb_register_check_numbers(source)
    if not check_by_register:
        return {}
    result: dict[str, str] = {}
    for fit_id, register_refs in _read_qdb_register_fit_ids(source).items():
        values = {check_by_register[ref] for ref in register_refs if ref in check_by_register}
        if len(values) == 1:
            result[fit_id] = next(iter(values))
    return result


def _read_qdb_register_canonical_links(source: Path) -> dict[int, int]:
    """Map a native register QID to a canonical internal transaction ID.

    Type ``0x096`` identity rows occasionally contain both the ``0xf7`` and
    ``0x134`` references.  Only those explicit pairs are accepted; account and
    key ordinals are deliberately not used because their namespaces differ.
    """
    path = source / "qdb-type-096.bin"
    if not path.is_file():
        return {}
    groups: dict[bytes, dict[int, int]] = defaultdict(dict)
    for record in _read_fixed_records(path, 50):
        item_type = struct.unpack_from("<H", record, 8)[0]
        if item_type in (ACCOUNT_INDEX_TYPE, REGISTER_TRANSACTION_TYPE):
            groups[record[0x22:0x32]][item_type] = struct.unpack_from("<I", record, 4)[0]
    result: dict[int, int] = {}
    for linked in groups.values():
        canonical_id = linked.get(ACCOUNT_INDEX_TYPE)
        register_id = linked.get(REGISTER_TRANSACTION_TYPE)
        if canonical_id is not None and register_id is not None:
            result[register_id] = canonical_id
    return result


def write_qdb_investment_transactions_to_sqlite(
    source: str | Path, destination: str | Path, *, lenient: bool = False
) -> tuple[int, int]:
    """Materialize native investment fields and link only explicit matches.

    The per-account key ordinals in the native ``0xf7`` collection and the
    canonical ``0x134`` account index are independent namespaces, so matching
    them directly can attach a security purchase to an unrelated transaction.
    FITIDs and type-``0x096`` identity links are the accepted bridges.
    """
    directory = Path(source)
    sidecar = directory / INVESTMENT_TRANSACTIONS_NAME
    if not sidecar.is_file():
        return 0, 0
    account_catalog = (
        parse_qdb_accounts(directory / "qdb-type-080.bin")
        if (directory / "qdb-type-080.bin").is_file()
        else {}
    )
    with sqlite3.connect(destination) as connection:
        account_ids = {
            int(handle): int(account_id)
            for account_id, handle in connection.execute(
                "SELECT id, qdb_handle FROM accounts WHERE qdb_handle IS NOT NULL"
            )
        }
        security_ids = {
            int(reference): int(security_id)
            for security_id, reference in connection.execute(
                "SELECT id, qdb_security_ref FROM securities"
            )
        }
        transaction_ids: dict[int, int] = {}
        transaction_ids_by_fit: dict[str, set[int]] = defaultdict(set)
        transaction_ids_by_register_ref: dict[int, int] = {}
        for transaction_id, register_ref, number, fit_id, internal_id in connection.execute(
            "SELECT id, qdb_register_ref, number, fit_id, qdb_internal_id FROM transactions"
        ):
            if isinstance(register_ref, int):
                transaction_ids_by_register_ref[register_ref] = int(transaction_id)
            if isinstance(internal_id, int):
                transaction_ids[internal_id] = int(transaction_id)
            transaction_fit_id = fit_id or number
            if transaction_fit_id:
                transaction_ids_by_fit[str(transaction_fit_id)].add(int(transaction_id))
        register_fit_ids = _read_qdb_register_fit_ids(directory)
        register_canonical_links = _read_qdb_register_canonical_links(directory)
        register_path = directory / "qdb-type-0f7.bin"
        register_rows = (
            _read_register_records(register_path, ACCOUNT_INDEX_SIZE)
            if register_path.is_file()
            else ()
        )
        companion_path = directory / "qdb-type-0f8.bin"
        companion_rows = (
            _read_register_records(companion_path, REGISTER_COMPANION_SIZE)
            if companion_path.is_file()
            else ()
        )
        # Register ref -> (shares-transfer-out flag, carried cost basis cents at +0x24).
        register_fields = {
            struct.unpack_from("<I", record)[0]: (
                int(bool(struct.unpack_from("<I", record, 0x5F)[0] & SHARES_TRANSFER_OUT_FLAG)),
                struct.unpack_from("<q", record, 0x24)[0],
            )
            for record in register_rows
        }
        # 0x0f8 cash legs, i64 cents at +310 (basis), +318 (remainder) and +326 (transfer).
        cash_legs = {
            struct.unpack_from("<I", record)[0]: struct.unpack_from("<3q", record, 310)
            for record in companion_rows
        }
        acquired_dates = {
            struct.unpack_from("<I", record)[0]: _qdb_date(record, COMPANION_ACQUIRED_DATE_OFFSET)
            for record in companion_rows
            if struct.unpack_from("<I", record, COMPANION_ACQUIRED_DATE_OFFSET)[0]
        }

        # On a ContribX, +0xE0's year is the contribution's tax year. Quicken writes
        # 31 December as day, month or month, day, and keeps the typed date when the
        # row's date is later edited, so only the year (u16 at +0xE2) is meaningful.
        tax_years = {
            struct.unpack_from("<I", record)[0]: 1900
            + struct.unpack_from("<H", record, COMPANION_ACQUIRED_DATE_OFFSET + 2)[0]
            for record in companion_rows
            if struct.unpack_from("<I", record, COMPANION_ACQUIRED_DATE_OFFSET)[0]
        }

        with sidecar.open(encoding="utf-8-sig", newline="") as source_file:
            reader = csv.DictReader(source_file, delimiter="\t")
            if reader.fieldnames not in INVESTMENT_SIDECAR_HEADERS:
                raise ValueError(
                    f"unexpected {INVESTMENT_TRANSACTIONS_NAME} header: {reader.fieldnames}"
                )
            rows: list[tuple[object, ...]] = []
            linked = 0
            for row in reader:
                account_handle = int(row["account"])
                account_key = int(row["key"])
                account_id = account_ids.get(account_handle)
                if account_id is None:
                    catalog_item = account_catalog.get(account_handle)
                    if catalog_item is None:
                        raise ValueError(
                            f"investment row references unknown account {account_handle}"
                        )
                    account_name, account_type = catalog_item
                    connection.execute(
                        "INSERT INTO accounts(name, account_type, qdb_handle) "
                        "VALUES (?, ?, ?) ON CONFLICT(name) DO NOTHING",
                        (account_name, account_type, account_handle),
                    )
                    connection.execute(
                        "UPDATE accounts SET qdb_handle = COALESCE(qdb_handle, ?) WHERE name = ?",
                        (account_handle, account_name),
                    )
                    account_id = connection.execute(
                        "SELECT id FROM accounts WHERE name = ?", (account_name,)
                    ).fetchone()[0]
                    account_ids[account_handle] = int(account_id)
                register_ref = int(row["register_ref"])
                internal_id = register_canonical_links.get(register_ref)
                transaction_id = transaction_ids_by_register_ref.get(register_ref)
                if transaction_id is None:
                    transaction_id = transaction_ids.get(internal_id)
                if transaction_id is None:
                    fit_ids = register_fit_ids.get(register_ref, set())
                    if len(fit_ids) == 1:
                        transaction_candidates = transaction_ids_by_fit.get(
                            next(iter(fit_ids)), set()
                        )
                        if len(transaction_candidates) == 1:
                            transaction_id = next(iter(transaction_candidates))
                security_ref = int(row["security_ref"])
                security_id = security_ids.get(security_ref) if security_ref else None
                transaction_date = dt.date.fromisoformat(row["transaction_date"]).isoformat()
                # A StkSplit's "shares" is the split ratio; 8 dp would leave share residue.
                if row["inv_txn_type_name"].strip() == "StkSplit":
                    shares = format(_finite(row["shares"]), "f") if row["shares"].strip() else None
                else:
                    shares = _quantity(row["shares"])
                price = _quantity(row["price"])
                amount = _money(Decimal(int(row["investment_amount"])) / Decimal(100))
                transaction_amount = _money(Decimal(int(row["transaction_amount"])) / Decimal(100))
                backfill_pair = (
                    int(row["backfill_pair"]) or None if row["backfill_pair"].strip() else None
                )
                is_backfill_cash = (
                    int(row["is_backfill_cash"]) if row["is_backfill_cash"].strip() else 0
                )
                # Quicken stores the row's own ref and account when there is no
                # cash transfer; those mean none.
                transfer_qid = int(row["transfer_qid"]) if row["transfer_qid"].strip() else None
                if transfer_qid in (0, register_ref, 0xFFFFFFFF):
                    transfer_qid = None
                transfer_account = int(row["xfer_account"]) if row["xfer_account"].strip() else None
                if transfer_account in (0, account_handle):
                    transfer_account = None
                transaction_type = row["inv_txn_type_name"].strip()
                is_shares_transfer_out, basis_cents = register_fields.get(register_ref, (0, None))
                # A sale out of lots with no basis stores its proceeds (positive) there.
                if transaction_type in ("Sold", "SoldX") and basis_cents and basis_cents > 0:
                    basis_cents = 0
                cost_basis = (
                    None if basis_cents is None else _money(Decimal(basis_cents) / Decimal(100))
                )
                legs = cash_legs.get(register_ref)
                basis_leg, remainder_leg, transfer_leg = (
                    (None, None, None)
                    if legs is None
                    else (_money(Decimal(leg) / Decimal(100)) for leg in legs)
                )
                # +0xE0 means Date Acquired only on Added rows.
                acquired_date = (
                    acquired_dates.get(register_ref) if transaction_type == "Added" else None
                )
                contribution_tax_year = (
                    tax_years.get(register_ref) if transaction_type == "ContribX" else None
                )
                grant_ref = int(row.get("grant_ref") or 0) or None  # 0 means no grant
                if not row["native_cash_balance"].strip():
                    raise ValueError(
                        f"investment row {account_handle}/{account_key} has no native_cash_balance"
                    )
                native_cash_balance = _money(
                    Decimal(int(row["native_cash_balance"])) / Decimal(100)
                )
                # Skip only after everything parsed: a malformed row is structural.
                if security_ref and security_id is None:
                    _record_issue(
                        connection,
                        lenient,
                        "investment_unknown_security",
                        f"investment row references unknown security {security_ref}",
                        account=connection.execute(
                            "SELECT name FROM accounts WHERE id = ?", (account_id,)
                        ).fetchone()[0],
                        native_ref=f"{account_handle}/{account_key}",
                        issue_date=transaction_date,
                        amount=amount,
                        transaction_id=transaction_id,
                    )
                    continue
                if transaction_id is not None:
                    linked += 1
                rows.append(
                    (
                        account_id,
                        transaction_id,
                        account_key,
                        transaction_date,
                        security_id,
                        shares,
                        price,
                        amount,
                        transaction_amount,
                        backfill_pair,
                        is_backfill_cash,
                        transfer_qid,
                        transfer_account,
                        native_cash_balance,
                        transaction_type,
                        is_shares_transfer_out,
                        acquired_date,
                        cost_basis,
                        basis_leg,
                        remainder_leg,
                        transfer_leg,
                        contribution_tax_year,
                        grant_ref,
                    )
                )
            connection.executemany(
                """INSERT INTO investment_transactions(
                    account_id, transaction_id, register_key,
                    transaction_date, security_id, shares, price, investment_amount,
                    transaction_amount, backfill_pair_ref, is_backfill_cash,
                    transfer_qdb_register_ref, transfer_account_qdb_handle, native_cash_balance,
                    transaction_type, is_shares_transfer_out, acquired_date, cost_basis_amount,
                    cash_basis_leg, cash_remainder_leg, cash_transfer_leg, contribution_tax_year,
                    grant_ref
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
            # By account handle only; an unmatched handle stays in the raw column.
            connection.execute(
                """UPDATE investment_transactions
                   SET transfer_account_id = (
                           SELECT id FROM accounts
                           WHERE accounts.qdb_handle = investment_transactions.transfer_account_qdb_handle)
                   WHERE transfer_account_qdb_handle IS NOT NULL"""
            )
            connection.execute(
                """UPDATE transactions
                   SET security = (
                           SELECT securities.name
                           FROM investment_transactions
                           JOIN securities ON securities.id = investment_transactions.security_id
                           WHERE investment_transactions.transaction_id = transactions.id
                             AND investment_transactions.security_id IS NOT NULL
                       ),
                       price = (
                           SELECT investment_transactions.price
                           FROM investment_transactions
                           WHERE investment_transactions.transaction_id = transactions.id
                             AND investment_transactions.security_id IS NOT NULL
                       ),
                       quantity = (
                           SELECT investment_transactions.shares
                           FROM investment_transactions
                           WHERE investment_transactions.transaction_id = transactions.id
                             AND investment_transactions.security_id IS NOT NULL
                       )
                 WHERE id IN (
                     SELECT transaction_id FROM investment_transactions
                     WHERE transaction_id IS NOT NULL
                       AND security_id IS NOT NULL
                 )"""
            )
            # A self-referencing sidecar handle (Quicken reuses the field on
            # non-transfer rows) yields NULL. The linked-leg fallback runs after
            # link_transfers in export_qdb_financial_to_sqlite.
            connection.execute(
                """UPDATE transactions
                   SET transfer_account = (
                           SELECT a.name FROM investment_transactions i
                           JOIN accounts a ON a.qdb_handle = i.transfer_account_qdb_handle
                           WHERE i.transaction_id = transactions.id
                             AND a.id <> transactions.account_id)
                   WHERE transfer_account IS NULL
                     AND id IN (SELECT transaction_id FROM investment_transactions
                                WHERE transfer_account_qdb_handle IS NOT NULL)"""
            )
    return len(rows), linked


def _read_qdb_investment_register_balances(
    source: str | Path, account_ids_by_handle: dict[int, int]
) -> dict[int, dict[str, Decimal]]:
    """Read effective cash balances from native 0xf7 investment-register rows."""
    register_path = Path(source) / "qdb-type-0f7.bin"
    if not register_path.is_file():
        return {}
    daily_changes: dict[int, dict[str, Decimal]] = defaultdict(dict)
    for record in _read_register_records(register_path, ACCOUNT_INDEX_SIZE):
        account_handle = struct.unpack_from("<H", record, 4)[0]
        account_id = account_ids_by_handle.get(account_handle)
        if account_id is None:
            continue
        try:
            register_date = _register_date(record).isoformat()
        except ValueError:
            continue
        amount = Decimal(struct.unpack_from("<q", record, 0x24)[0]) / Decimal(100)
        changes = daily_changes[account_id]
        changes[register_date] = changes.get(register_date, Decimal(0)) + amount
    balances: dict[int, dict[str, Decimal]] = {}
    for account_id, changes in daily_changes.items():
        running = Decimal(0)
        balances[account_id] = {}
        for balance_date in sorted(changes):
            running += changes[balance_date]
            balances[account_id][balance_date] = running
    return balances


# Investment-register transactions represent a security leg and, for some
# transaction types, a separate cash leg.  The amount returned by the native
# transaction object is therefore only a cash change for the direct cash
# types below.  ``BoughtX``/``SoldX`` and ``Added``/``Removed`` are security
# or inter-account transfer legs; treating their amount as cash is what made
# the old balance materialization produce large, spurious negative balances.
# Not a native type: marks register rows that have no investment record.
_CASH_ONLY_REGISTER_TYPE = "CashOnly"
_INVESTMENT_DIRECT_CASH_TYPES = frozenset(
    {
        "Bought",
        "Sold",
        "Div",
        "IntInc",
        "CGLong",
        "CGShort",
        "RtrnCap",
        "ShtSell",
        _CASH_ONLY_REGISTER_TYPE,
    }
)
_INVESTMENT_CASH_TRANSFER_TYPES = frozenset(
    {
        "ContribX",
        "WithdrwX",
        "IntIncX",
        "MiscExpX",
        "MiscIncX",
        "XIn",
        "XOut",
    }
)


def _investment_cash_delta(
    transaction_type: str, amount: Decimal, native_is_cash: bool | None = None
) -> Decimal:
    """Return the native transaction's effective cash delta.

    The native ``GetAmount`` value is authoritative, but its applicability is
    determined by the investment transaction type. Cash-transfer types are
    included by their native type; security-only ``BoughtX``/``SoldX`` rows
    remain excluded.
    """
    if native_is_cash is True:
        return amount
    normalized = transaction_type.strip()
    if normalized in _INVESTMENT_DIRECT_CASH_TYPES:
        return amount
    if normalized in _INVESTMENT_CASH_TRANSFER_TYPES:
        return amount
    return Decimal(0)


def _read_qdb_investment_cash_flags(source: str | Path) -> dict[tuple[int, int], bool]:
    """Read the native cash-leg flag without persisting it in SQLite.

    ``is_cash`` is an extraction-level diagnostic supplied by qaccess.  The
    analytics schema intentionally omits that column, but the flag still
    carries information for transaction types whose cash behavior is not
    represented by the readable type name alone.
    """
    sidecar = Path(source) / INVESTMENT_TRANSACTIONS_NAME
    if not sidecar.is_file():
        return {}
    result: dict[tuple[int, int], bool] = {}
    with sidecar.open(encoding="utf-8-sig", newline="") as source_file:
        reader = csv.DictReader(source_file, delimiter="\t")
        if not reader.fieldnames or "is_cash" not in reader.fieldnames:
            return result
        for row in reader:
            try:
                result[(int(row["account"]), int(row["key"]))] = row["is_cash"].strip() == "1"
            except (KeyError, TypeError, ValueError):
                continue
    return result


def _read_qdb_investment_native_balances(
    source: str | Path,
) -> dict[tuple[int, int], Decimal]:
    """Read qaccess's exact cash balance after each investment-register row."""
    sidecar = Path(source) / INVESTMENT_TRANSACTIONS_NAME
    if not sidecar.is_file():
        return {}
    result: dict[tuple[int, int], Decimal] = {}
    with sidecar.open(encoding="utf-8-sig", newline="") as source_file:
        reader = csv.DictReader(source_file, delimiter="\t")
        if reader.fieldnames not in INVESTMENT_SIDECAR_HEADERS:
            raise ValueError(
                f"unexpected {INVESTMENT_TRANSACTIONS_NAME} header: {reader.fieldnames}"
            )
        for row in reader:
            try:
                result[(int(row["account"]), int(row["key"]))] = Decimal(
                    row["native_cash_balance"]
                ) / Decimal(100)
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
    return result


# Same rounding as _money, without the text round-trip.
_CENT = Decimal("0.01")


# Actions that act on their linked grant. Grant and Reprice leave its open options alone;
# Reprice is listed only to keep its row out of the share sum. Grant prices are not modelled:
# no exported column uses one (values come from security quotes).
_GRANT_ACTIONS = frozenset({"Grant", "Vest", "Exercise", "ExercisX", "Expire", "Reprice"})


def _replay_grant_row(grant: list, action: str, shares: Decimal) -> None:
    """Apply one row to its grant's ``[open options, split factor, date]``, as Quicken does.

    A Vest adds its shares times the grant's split factor; an exercise takes its
    shares off; an Expire stores no shares and zeroes the whole grant.
    """
    if action == "Vest":
        grant[0] += shares * grant[1]
    elif action in ("Exercise", "ExercisX"):
        grant[0] -= abs(shares)
    elif action == "Expire":
        grant[0] = Decimal(0)


def write_qdb_investment_balance_periods_to_sqlite(
    source: str | Path | None, destination: str | Path
) -> int:
    """Materialize effective-dated investment cash, share, and value balances.

    A period begins on each investment transaction date, on each cash-only
    register row date in an investment account, and on each quoted price date
    for securities held by that account. Shares and prices are taken from
    the native investment transaction object. Cash is derived from the native
    transaction type; the generic 0xf7 account-register amount
    is deliberately not used because it mixes security and cash legs for
    investment accounts.
    """
    with sqlite3.connect(destination) as connection:
        connection.execute("DELETE FROM investment_position_balance_periods")
        connection.execute("DELETE FROM investment_account_balance_periods")
        price_rows = connection.execute(
            "SELECT security_id, price_date, price FROM security_prices "
            "ORDER BY security_id, price_date"
        ).fetchall()
        prices: dict[int, list[tuple[str, Decimal]]] = defaultdict(list)
        for security_id, price_date, price in price_rows:
            prices[int(security_id)].append((price_date, Decimal(price)))
        transactions: dict[
            int,
            list[
                tuple[
                    str,
                    int,
                    int | None,
                    Decimal,
                    Decimal,
                    Decimal,
                    Decimal,
                    str,
                    Decimal | None,
                ]
            ],
        ] = defaultdict(list)
        native_cash_flags = _read_qdb_investment_cash_flags(source) if source else {}
        native_cash_balances = _read_qdb_investment_native_balances(source) if source else {}
        account_handles = {
            int(account_id): int(handle)
            for account_id, handle in connection.execute(
                "SELECT id, qdb_handle FROM accounts WHERE qdb_handle IS NOT NULL"
            )
        }
        backfill_accounts = {
            int(account_id)
            for (account_id,) in connection.execute(
                "SELECT DISTINCT account_id FROM investment_transactions "
                "WHERE backfill_pair_ref IS NOT NULL OR is_backfill_cash <> 0"
            )
        }
        for (
            account_id,
            register_key,
            transaction_date,
            security_id,
            shares,
            price,
            amount,
            transaction_amount,
            transaction_type,
            stored_native_cash_balance,
        ) in connection.execute(
            "SELECT account_id, register_key, transaction_date, security_id, shares, price, "
            "investment_amount, COALESCE(transaction_amount, investment_amount), "
            "transaction_type, native_cash_balance "
            "FROM investment_transactions ORDER BY account_id, transaction_date, id"
        ):
            transactions[int(account_id)].append(
                (
                    transaction_date,
                    int(register_key),
                    int(security_id) if security_id is not None else None,
                    Decimal(shares),
                    Decimal(price),
                    Decimal(amount),
                    Decimal(transaction_amount),
                    str(transaction_type),
                    native_cash_balances.get(
                        (account_handles.get(int(account_id), 0), int(register_key)),
                        (
                            Decimal(stored_native_cash_balance)
                            if stored_native_cash_balance is not None
                            else None
                        ),
                    ),
                )
            )
        # An ESPP security's shares also follow the StkSplit rows of its underlying
        # security (0xf2 0x109) in the same account; Quicken applies no other
        # underlying action to it. Maps underlying security id to ESPP security ids.
        espp_by_underlying: dict[int, list[int]] = defaultdict(list)
        if source:
            security_ids = {
                int(ref): (int(security_id), security_type)
                for security_id, ref, security_type in connection.execute(
                    "SELECT id, qdb_security_ref, security_type FROM securities"
                )
            }
            for ref, underlying_ref in _security_underlying_refs(Path(source)).items():
                espp_id, security_type = security_ids.get(ref, (None, None))
                underlying_id, _ = security_ids.get(underlying_ref, (None, None))
                if security_type == "ESPP" and underlying_id is not None:
                    espp_by_underlying[underlying_id].append(espp_id)
        # Employee options: Quicken replays each grant (see _replay_grant_row) instead of
        # summing share deltas. A split of the underlying scales every option security
        # linked to it that is not an ESPP, per grant, in the same account.
        option_by_underlying: dict[int, list[int]] = defaultdict(list)
        if source:
            for ref, underlying_ref in _security_underlying_refs(Path(source)).items():
                option_id, security_type = security_ids.get(ref, (None, None))
                underlying_id, _ = security_ids.get(underlying_ref, (None, None))
                if security_type != "ESPP" and option_id is not None and underlying_id is not None:
                    option_by_underlying[underlying_id].append(option_id)
        grant_links: dict[tuple[int, int], int] = {}  # (account, register_key) -> grant ref
        grant_dates: dict[tuple[int, int], str] = {}  # (account, grant ref) -> Grant row date
        grant_rows = connection.execute(
            "SELECT i.account_id, i.register_key, i.grant_ref, i.transaction_type, "
            "i.transaction_date, t.qdb_register_ref "
            "FROM investment_transactions AS i LEFT JOIN transactions AS t ON t.id = i.transaction_id "
            "WHERE i.grant_ref IS NOT NULL OR i.transaction_type = 'Grant' "
            "ORDER BY i.transaction_date"
        ).fetchall()
        for account_id, key, grant_ref, transaction_type, day, own_ref in grant_rows:
            if grant_ref is not None:
                grant_links[(account_id, key)] = grant_ref
            if transaction_type.strip() == "Grant" and own_ref is not None:
                grant_dates[(account_id, own_ref)] = day
        for account_id, _, grant_ref, _, day, _ in grant_rows:
            # ponytail: a Grant row not linked to a register transaction takes its first
            # linked row's date; only a split between the two would differ.
            if grant_ref is not None:
                grant_dates.setdefault((account_id, grant_ref), day)
        # Register rows with no investment record carry only a cash leg; how they
        # combine with same-day native balances is settled per date below.
        cash_only_transactions = defaultdict(list)
        for account_id, transaction_date, amount in connection.execute(
            "SELECT account_id, transaction_date, amount FROM transactions "
            "WHERE account_id IN (SELECT account_id FROM investment_transactions) "
            "AND id NOT IN (SELECT transaction_id FROM investment_transactions "
            "WHERE transaction_id IS NOT NULL)"
        ):
            cash_amount = Decimal(amount)
            cash_only_transactions[int(account_id)].append(
                (
                    transaction_date,
                    0,
                    None,
                    Decimal(0),
                    Decimal(0),
                    cash_amount,
                    cash_amount,
                    _CASH_ONLY_REGISTER_TYPE,
                    None,
                )
            )

        price_dates_by_security = {
            security_id: [price_date for price_date, _ in history]
            for security_id, history in prices.items()
        }
        account_rows: list[tuple[object, ...]] = []
        position_rows: list[tuple[object, ...]] = []
        for account_id, account_transactions in transactions.items():
            first_transaction_type = account_transactions[0][7].strip()
            account_transactions = [
                *account_transactions,
                *cash_only_transactions.get(account_id, ()),
            ]
            has_native_cash_series = any(
                transaction[8] is not None for transaction in account_transactions
            )
            has_opening_cash_anchor = first_transaction_type in _INVESTMENT_CASH_TRANSFER_TYPES
            cash_balance_status = (
                "anchored"
                if has_opening_cash_anchor or has_native_cash_series
                else "unanchored_opening_balance"
            )
            securities = {
                security_id
                for _, _, security_id, _, _, _, _, _, _ in account_transactions
                if security_id is not None
            }
            dates = {transaction[0] for transaction in account_transactions}
            for security_id in securities:
                dates.update(price_date for price_date, _ in prices.get(security_id, ()))
            ordered_dates = sorted(dates)
            transactions_by_date: dict[
                str,
                list[
                    tuple[
                        str,
                        int,
                        int | None,
                        Decimal,
                        Decimal,
                        Decimal,
                        Decimal,
                        str,
                        Decimal | None,
                    ]
                ],
            ] = defaultdict(list)
            for transaction in account_transactions:
                transactions_by_date[transaction[0]].append(transaction)
            shares_by_security: dict[int, Decimal] = defaultdict(Decimal)
            # (security, grant ref) -> [open options, split factor, grant date]
            grants: dict[tuple[int, int], list] = {}
            latest_transaction_price: dict[int, tuple[str, Decimal]] = {}
            cash = Decimal(0)
            account_values: list[tuple[str, Decimal, Decimal, Decimal]] = []
            position_values: list[tuple[str, int, Decimal, Decimal | None, Decimal]] = []
            for balance_date in ordered_dates:
                day_start_cash = cash
                day_delta = Decimal(0)
                day_cash_only = Decimal(0)
                day_native_cash: Decimal | None = None
                for (
                    _,
                    register_key,
                    security_id,
                    share_delta,
                    transaction_price,
                    _amount,
                    transaction_amount,
                    transaction_type,
                    native_cash_balance,
                ) in transactions_by_date.get(balance_date, ()):
                    native_cash_flag = native_cash_flags.get(
                        (account_handles.get(account_id, 0), register_key)
                    )
                    if transaction_type == _CASH_ONLY_REGISTER_TYPE:
                        day_cash_only += transaction_amount
                    else:
                        day_delta += _investment_cash_delta(
                            transaction_type, transaction_amount, native_cash_flag
                        )
                        if native_cash_balance is not None:
                            day_native_cash = native_cash_balance
                    if security_id is not None:
                        grant_ref = grant_links.get((account_id, register_key))
                        if transaction_type.strip() == "StkSplit":
                            # qaccess exposes the split ratio in GetShares,
                            # not a signed share delta (e.g. 3 means 3-for-1).
                            shares_by_security[security_id] *= share_delta
                            for espp_id in espp_by_underlying.get(security_id, ()):
                                if espp_id in shares_by_security:
                                    shares_by_security[espp_id] *= share_delta
                            for option_id in option_by_underlying.get(security_id, ()):
                                # A grant not yet replayed (no linked row so far) still splits.
                                for (grant_account, grant_ref), day in grant_dates.items():
                                    if grant_account == account_id and day < balance_date:
                                        grants.setdefault(
                                            (option_id, grant_ref), [Decimal(0), Decimal(1), day]
                                        )
                                for (grant_security, _), grant in grants.items():
                                    if grant_security == option_id and grant[2] < balance_date:
                                        shares_by_security[option_id] += grant[0] * (
                                            share_delta - 1
                                        )
                                        grant[0] *= share_delta
                                        grant[1] *= share_delta
                        elif grant_ref is not None and transaction_type.strip() in _GRANT_ACTIONS:
                            grant = grants.setdefault(
                                (security_id, grant_ref),
                                [Decimal(0), Decimal(1), grant_dates[(account_id, grant_ref)]],
                            )
                            before = grant[0]
                            _replay_grant_row(grant, transaction_type.strip(), share_delta)
                            shares_by_security[security_id] += grant[0] - before
                        else:
                            shares_by_security[security_id] += share_delta
                        if transaction_price > 0:
                            latest_transaction_price[security_id] = (
                                balance_date,
                                transaction_price,
                            )
                # Same-day cash-only rows are missing from the day's native balance when the
                # day's investment deltas alone reach it; otherwise the native balance already
                # includes them. Quicken's same-day register order is not stored, so this is
                # inferred from the balance. ponytail: no further check; a day that matches
                # neither case trusts the native balance as is.
                if day_native_cash is None:
                    cash = day_start_cash + day_delta + day_cash_only
                elif day_start_cash + day_delta == day_native_cash:
                    cash = day_native_cash + day_cash_only
                else:
                    cash = day_native_cash
                investment_value = Decimal(0)
                for security_id in securities:
                    share_balance = shares_by_security[security_id]
                    price_history = prices.get(security_id, ())
                    price_dates = price_dates_by_security.get(security_id, ())
                    price_index = bisect_right(price_dates, balance_date) - 1
                    if price_index >= 0:
                        price = price_history[price_index][1]
                    else:
                        price = None
                    transaction_price = latest_transaction_price.get(security_id)
                    # A quote wins over a transaction price from the same day.
                    if transaction_price and (
                        price is None or transaction_price[0] > price_dates[price_index]
                    ):
                        price = transaction_price[1]
                    # Round per position so the stored rows add up to the stored totals.
                    market_value = (
                        (share_balance * price).quantize(_CENT) + 0
                        if price is not None
                        else Decimal(0)
                    )
                    investment_value += market_value
                    if share_balance or price is not None:
                        position_values.append(
                            (
                                balance_date,
                                security_id,
                                share_balance,
                                price,
                                market_value,
                            )
                        )
                rounded_cash = cash.quantize(_CENT) + 0
                account_values.append(
                    (balance_date, rounded_cash, investment_value, rounded_cash + investment_value)
                )
            for index, (balance_date, cash, investment_value, total_value) in enumerate(
                account_values
            ):
                next_date = (
                    account_values[index + 1][0] if index + 1 < len(account_values) else None
                )
                account_rows.append(
                    (
                        account_id,
                        balance_date,
                        next_date,
                        _money(cash),
                        cash_balance_status,
                        (
                            "native_qaccess_balance_series"
                            if has_native_cash_series
                            else (
                                "native_transaction_types+backfill_pair_metadata"
                                if account_id in backfill_accounts
                                else "native_transaction_types"
                            )
                        ),
                        _money(investment_value),
                        _money(total_value),
                    )
                )
            next_dates: dict[tuple[str, int], str | None] = {}
            for security_id in securities:
                security_dates = [
                    balance_date
                    for balance_date, item_security_id, *_ in position_values
                    if item_security_id == security_id
                ]
                for index, balance_date in enumerate(security_dates):
                    next_dates[(balance_date, security_id)] = (
                        security_dates[index + 1] if index + 1 < len(security_dates) else None
                    )
            for (
                balance_date,
                security_id,
                share_balance,
                price,
                market_value,
            ) in position_values:
                next_date = next_dates[(balance_date, security_id)]
                position_rows.append(
                    (
                        account_id,
                        security_id,
                        balance_date,
                        next_date,
                        _quantity(share_balance),
                        _quantity(price),
                        _money(market_value),
                    )
                )
        connection.executemany(
            "INSERT INTO investment_account_balance_periods("
            "account_id, balance_date, next_balance_date, cash_balance, "
            "cash_balance_status, cash_balance_source, investment_value, total_value) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            account_rows,
        )
        # Primary-key order, so the WITHOUT ROWID table is written without page splits.
        position_rows.sort()
        connection.executemany(
            "INSERT INTO investment_position_balance_periods("
            "account_id, security_id, balance_date, next_balance_date, shares, price, market_value) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            position_rows,
        )
    return len(account_rows)


def write_qdb_register_balance_periods_to_sqlite(
    source: str | Path, destination: str | Path
) -> int:
    """Use account-register (0xf7) rows for QDB balance periods.

    The 0x13c and 0xf7 families are parallel representations of ledger
    history.  The 0xf7 register amount is the representation that corresponds
    to the balance shown for an account in Quicken.  Only accounts with valid
    register rows are replaced; accounts absent from the register extract
    retain the transaction-derived fallback written by ``write_transactions``.
    """
    register_path = Path(source) / "qdb-type-0f7.bin"
    if not register_path.is_file():
        return 0

    register_dates: dict[int, dict[dt.date, int]] = {}
    with sqlite3.connect(destination) as connection:
        account_rows = connection.execute(
            "SELECT id, qdb_handle FROM accounts "
            "WHERE account_type IN ('Banking', 'Cash', 'Credit Card') "
            "AND qdb_handle IS NOT NULL"
        ).fetchall()
        account_ids_by_handle = {
            int(handle): int(account_id) for account_id, handle in account_rows
        }

        for record in _read_register_records(register_path, ACCOUNT_INDEX_SIZE):
            account_handle = struct.unpack_from("<H", record, 4)[0]
            account_id = account_ids_by_handle.get(account_handle)
            if account_id is None:
                continue
            try:
                register_date = _register_date(record)
            except ValueError:
                continue
            amount_cents = struct.unpack_from("<q", record, 0x24)[0]
            daily_changes = register_dates.setdefault(account_id, {})
            daily_changes[register_date] = daily_changes.get(register_date, 0) + amount_cents

        if not register_dates:
            return 0
        connection.executemany(
            "DELETE FROM banking_account_balance_periods WHERE account_id = ?",
            [(account_id,) for account_id in register_dates],
        )
        period_rows: list[tuple[int, str, str | None, int]] = []
        for account_id, daily_changes in register_dates.items():
            dates = sorted(daily_changes)
            balance_cents = 0
            for index, balance_date in enumerate(dates):
                balance_cents += daily_changes[balance_date]
                next_date = dates[index + 1] if index + 1 < len(dates) else None
                period_rows.append(
                    (
                        account_id,
                        _date(balance_date),
                        _date(next_date),
                        balance_cents,
                    )
                )
        connection.executemany(
            "INSERT INTO banking_account_balance_periods("
            "account_id, balance_date, next_balance_date, balance_cents) "
            "VALUES (?, ?, ?, ?)",
            period_rows,
        )
        _upsert_metadata(
            connection, [("balance_source", "qdb-register-0xf7-with-transaction-fallback")]
        )
    return len(period_rows)


def _link_statements(directory: Path, connection: sqlite3.Connection) -> None:
    """Set ``transactions.statement_id`` from each ``0x0f8`` row's +0x48 statement key."""
    path = directory / "qdb-type-0f8.bin"
    if not path.is_file():
        return
    statements = {row[0] for row in connection.execute("SELECT id FROM account_reconciliations")}
    connection.executemany(
        "UPDATE transactions SET statement_id = ? WHERE qdb_register_ref = ?",
        (
            (key, ref)
            for record in _read_register_records(path, REGISTER_COMPANION_SIZE)
            for ref, key in [
                (
                    struct.unpack_from("<I", record)[0],
                    struct.unpack_from("<I", record, STATEMENT_KEY_OFFSET)[0],
                )
            ]
            if key in statements
        ),
    )


def export_qdb_financial_to_sqlite(
    source: str | Path,
    destination: str | Path,
    *,
    start_date: dt.date | None = None,
    end_date: dt.date | None = None,
    qdf_path: str | Path | None = None,
    source_as_of: str | None = None,
    attachments_directory: str | Path | None = None,
    tax_schedule: TaxSchedule | None = None,
    lenient: bool = False,
) -> int:
    """Materialize a complete extracted QDB directory as a financial SQLite export.

    ``source_as_of`` is the source QDF's modification time; it defaults to the
    current mtime of ``qdf_path`` and is omitted when neither is given.
    ``attachments_directory`` receives the decrypted attachment files; without
    it only their metadata is exported.  ``tax_schedule`` fills the category
    tax-line labels; without it they stay NULL.  ``lenient`` records rows that
    refer to an unknown security in ``export_issues`` and skips them instead of
    failing; the export is then ``degraded`` in ``metadata.export_status``.
    Structural errors always fail.
    """
    directory = Path(source)
    if source_as_of is None and qdf_path is not None:
        modified = dt.datetime.fromtimestamp(Path(qdf_path).stat().st_mtime)
        source_as_of = modified.astimezone().isoformat(timespec="seconds")
    register_transactions = parse_qdb_register_transactions(directory)
    transaction_downloads = parse_qdb_transaction_downloads(directory)
    if start_date or end_date:
        register_transactions = [
            transaction
            for transaction in register_transactions
            if transaction.date is not None
            and (start_date is None or transaction.date >= start_date)
            and (end_date is None or transaction.date <= end_date)
        ]
        transaction_downloads = [
            transaction
            for transaction in transaction_downloads
            if transaction.date is not None
            and (start_date is None or transaction.date >= start_date)
            and (end_date is None or transaction.date <= end_date)
        ]
    # Internal accounts are deleted at the end anyway; drop their downloads now so
    # the transaction_downloads constraints never see rows that would not be exported.
    internal_accounts = qdb_internal_account_names(directory)
    transaction_downloads = [
        transaction
        for transaction in transaction_downloads
        if transaction.account not in internal_accounts
    ]
    transactions = register_transactions
    count = write_transactions(
        destination,
        transactions,
        source_name=directory.name,
        source_as_of=source_as_of,
    )
    write_qdb_transaction_downloads_to_sqlite(directory, destination, transaction_downloads)
    write_qdb_category_catalog_to_sqlite(directory, destination)
    write_qdb_tag_catalog_to_sqlite(directory, destination)
    write_qdb_budgets_to_sqlite(directory, destination)
    write_qdb_account_status_to_sqlite(
        directory,
        destination,
        exclude_names=internal_accounts,
    )
    write_qdb_paychecks_to_sqlite(directory, destination)
    write_qdb_register_balance_periods_to_sqlite(directory, destination)
    write_qdb_security_prices_to_sqlite(directory, destination, lenient=lenient)
    if qdf_path is not None:
        write_qph_security_prices_to_sqlite(qdf_path, destination)
    write_qdb_investment_transactions_to_sqlite(directory, destination, lenient=lenient)
    with sqlite3.connect(destination) as connection:
        # Investment rows name their transfer account only after the sidecar
        # write above, so link once here, then name remaining legs from the link.
        link_transfers(connection)
        connection.execute(
            """UPDATE transactions
               SET transfer_account = (
                       SELECT a.name FROM transactions o JOIN accounts a ON a.id = o.account_id
                       WHERE o.id = transactions.transfer_transaction_id
                         AND o.account_id <> transactions.account_id)
               WHERE transfer_account IS NULL AND transfer_transaction_id IS NOT NULL"""
        )
    write_qdb_investment_balance_periods_to_sqlite(directory, destination)
    write_qdb_loans_to_sqlite(directory, destination)
    write_qdb_scheduled_transactions_to_sqlite(directory, destination)
    report_source = directory / "qdb-reports.bin"
    if report_source.is_file():
        write_qdb_reports_to_sqlite(
            report_source,
            destination,
            directory / "qdb-type-080.bin",
        )
    with sqlite3.connect(destination) as connection:
        # ON DELETE CASCADE removes the accounts' transactions, investment rows,
        # and balance periods with them.
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executemany(
            "DELETE FROM accounts WHERE name = ?",
            [(name,) for name in internal_accounts],
        )
        # An issue in a deleted internal account is not part of the export.
        connection.executemany(
            "DELETE FROM export_issues WHERE account = ?",
            [(name,) for name in internal_accounts],
        )
        # Count after the delete: its cascade removes balance rows.
        _upsert_metadata(
            connection,
            [
                (key, str(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]))
                for key, table in (
                    ("balance_period_count", "banking_account_balance_periods"),
                    (
                        "investment_account_balance_period_count",
                        "investment_account_balance_periods",
                    ),
                    (
                        "investment_position_balance_period_count",
                        "investment_position_balance_periods",
                    ),
                )
            ],
        )
        account_records = directory / "qdb-type-0a3.bin"
        if account_records.is_file():
            # Financial-institution BID, keyed by the 0x0a3 record ID: u32 at
            # 0x0a7 +0x8a, else u32 at 0x0ae +6. Read 0x0ae first so a nonzero
            # 0x0a7 value wins.
            fi_bids: dict[int, int] = {}
            for name, size, offset in (
                ("qdb-type-0ae.bin", 191, 6),
                ("qdb-type-0a7.bin", 266, 0x8A),
            ):
                if (directory / name).is_file():
                    for record in _read_fixed_records(directory / name, size):
                        qid, bid = (
                            struct.unpack_from("<I", record)[0],
                            struct.unpack_from("<I", record, offset)[0],
                        )
                        if qid and bid:
                            fi_bids[qid] = bid
            # Current statement, keyed by the 0x0a3 record ID: ending date at
            # 0x0a6 +0x5c and ending balance (i64 cents) at +0x68.
            statements: dict[int, tuple[str, int]] = {}
            if (directory / "qdb-type-0a6.bin").is_file():
                for record in _read_fixed_records(directory / "qdb-type-0a6.bin", 132):
                    date = _qdb_date(record, 0x5C)
                    if date:
                        statements[struct.unpack_from("<I", record)[0]] = (
                            date,
                            struct.unpack_from("<q", record, 0x68)[0],
                        )
            # The catalog handle is only two bytes wide in the account record.
            seen = set()
            for record in _read_fixed_records(account_records, 278):
                qid, handle = struct.unpack_from("<IH", record)
                if not qid or not handle:
                    continue
                if handle in seen:
                    raise ValueError(f"duplicate account record for handle {handle}")
                seen.add(handle)
                # 0x0a3 +0x73 bit 0x80: positions-only (simple) investment tracking.
                # 0x0a3 +0x3f: bit 0x04 reconciled at least once, bit 0x08 a
                # reconciliation left unfinished. Investment accounts store no
                # statement balance (zero), so it is NULL there.
                date, balance = statements.get(qid, (None, None))
                connection.execute(
                    "UPDATE accounts SET record_qid = ?, fi_bid = ?, is_positions_only = "
                    "CASE WHEN account_type = 'Investing' THEN ? END, is_reconciled = ?, "
                    "has_unfinished_reconciliation = ?, last_statement_date = ?, "
                    "last_statement_balance_cents = "
                    "CASE WHEN account_type = 'Investing' THEN NULL ELSE ? END "
                    "WHERE qdb_handle = ?",
                    (
                        qid,
                        fi_bids.get(qid),
                        int(bool(record[0x73] & 0x80)),
                        int(bool(record[0x3F] & 0x04)),
                        int(bool(record[0x3F] & 0x08)),
                        date,
                        balance,
                        handle,
                    ),
                )
            history = directory / "qdb-type-09c.bin"
            if history.is_file():
                # 0x09c: one record per completed reconciliation. +0x04 account
                # record ID, +0x08 latest marked row's date (not the statement
                # date), +0x10/+0x18 opening/ending balance (i64 cents).
                connection.executemany(
                    "INSERT INTO account_reconciliations(id, account_id, account_record_qid, "
                    "last_cleared_date, opening_balance, ending_balance) "
                    "VALUES (?, (SELECT id FROM accounts WHERE record_qid = ?), ?, ?, ?, ?)",
                    (
                        (
                            key,
                            qid,
                            qid,
                            _qdb_date(record, 8),
                            _money(Decimal(opening) / 100),
                            _money(Decimal(ending) / 100),
                        )
                        for record in _read_fixed_records(history, 100)
                        for key, qid in [struct.unpack_from("<II", record)]
                        for opening, ending in [struct.unpack_from("<qq", record, 0x10)]
                        if key
                    ),
                )
                # No field marks the statement Quicken creates with an account or on
                # restore (ACCT_AddOpeningStatement: opening 0, ending the sum of the
                # rows already reconciled). Inferred: the account's first statement,
                # when its opening balance is 0.
                connection.execute(
                    "UPDATE account_reconciliations SET is_opening_statement = 1 "
                    "WHERE opening_balance_cents = 0 "
                    "AND id = (SELECT MIN(r.id) FROM account_reconciliations AS r "
                    "WHERE r.account_record_qid = account_reconciliations.account_record_qid)"
                )
        # Catalog account records the native account list skips never reach
        # accounts; keep them so budget lines that target them resolve.
        exported = {
            row[0]
            for row in connection.execute(
                # A "Cash" record can be exported as a category instead.
                "SELECT qdb_handle FROM accounts UNION SELECT qdb_handle FROM categories"
            )
        }
        connection.executemany(
            "INSERT INTO account_orphans(qdb_handle, name, account_type) VALUES (?, ?, ?)",
            (
                (handle, name, account_type)
                for handle, (name, account_type) in parse_qdb_accounts(
                    directory / "qdb-type-080.bin"
                ).items()
                if handle not in exported and name not in internal_accounts
            ),
        )
        # After the internal-account delete, so no file is written for its rows.
        write_qdb_transaction_annotations_to_sqlite(
            directory, connection, destination, attachments_directory
        )
        from .qdb_lots import (
            write_qdb_security_lot_sales_to_sqlite,
            write_security_lot_closes,
            write_security_open_lots,
        )

        write_qdb_security_lot_sales_to_sqlite(directory, connection)
        write_security_open_lots(connection)
        write_security_lot_closes(connection)
        _link_statements(directory, connection)
        count = connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        connection.execute(
            "UPDATE metadata SET value = ? WHERE key = 'transaction_count'", (str(count),)
        )
        # Recount after the DELETE so excluded internal-account rows are not counted.
        investment_count, linked_count = connection.execute(
            "SELECT COUNT(*), COUNT(transaction_id) FROM investment_transactions"
        ).fetchone()
        issue_count = connection.execute("SELECT COUNT(*) FROM export_issues").fetchone()[0]
        metadata_rows = [
            ("investment_transaction_count", str(investment_count)),
            ("investment_transaction_linked_count", str(linked_count)),
            ("export_status", "degraded" if issue_count else "complete"),
            ("export_issue_count", str(issue_count)),
        ]
        if tax_schedule is not None:
            write_tax_line_labels(connection, tax_schedule)
            metadata_rows.append(("tax_schedule_sha256", tax_schedule.sha256))
        _upsert_metadata(
            connection,
            metadata_rows,
        )
        finish_export(connection)
    return count


# SchedTransaction::GetAmountType: how Quicken computes the amount it shows.
SCHEDULED_AMOUNT_TYPES = {
    0: "fixed",
    1: "estimated",
    2: "card_balance",
    3: "invalid",
    4: "prior_year",
    5: "stored",
}
# SchedTransaction::GetRemindType: "Remind me" or "Automatically enter".
SCHEDULED_ENTRY_MODES = {0: "remind", 1: "auto_enter"}
# GetRemainingPayments returns 999 for schedules with no payment limit.
SCHEDULED_UNLIMITED_PAYMENTS = 999
# Candidate and rejected schedules are proposals Quicken suggested, not the user's schedules.
SCHEDULED_PROPOSAL_STATES = frozenset({"candidate", "rejected"})


def _read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE))


def write_qdb_scheduled_transactions_to_sqlite(source: str | Path, destination: str | Path) -> int:
    """Materialize qaccess SchedTransaction rows (scheduled bills/deposits/transfers).

    Category and transfer handles resolve through ``accounts.qdb_handle`` and
    ``categories.qdb_handle``, so run after the account and category catalogs.
    """
    directory = Path(source)
    path = directory / "qdb-scheduled-transactions.tsv"
    if not path.is_file():
        return 0
    rows = _read_tsv(path)
    split_path = directory / "qdb-scheduled-transaction-splits.tsv"
    splits = _read_tsv(split_path) if split_path.is_file() else []

    def optional_rows(name: str) -> list[dict[str, str]]:
        return _read_tsv(directory / name) if (directory / name).is_file() else []

    amounts = optional_rows("qdb-scheduled-transaction-amounts.tsv")
    adjustments = optional_rows("qdb-scheduled-transaction-adjustments.tsv")
    skipped = optional_rows("qdb-scheduled-transaction-skipped.tsv")
    with sqlite3.connect(destination) as connection:
        account_ids = {
            h: i
            for i, h in connection.execute(
                "SELECT id, qdb_handle FROM accounts WHERE qdb_handle IS NOT NULL"
            )
        }
        account_names = {
            h: n
            for n, h in connection.execute(
                "SELECT name, qdb_handle FROM accounts WHERE qdb_handle IS NOT NULL"
            )
        }
        loan_ids = dict(
            connection.execute(
                "SELECT accounts.qdb_handle, loans.id FROM loans "
                "JOIN accounts ON accounts.id = loans.account_id"
            )
        )
        category_names = {}
        category_ids = {}
        for i, n, h in connection.execute(
            "SELECT id, name, qdb_handle FROM categories WHERE qdb_handle IS NOT NULL"
        ):
            category_names[h] = n
            category_ids[h] = i

        def target(category: int, transfer: int) -> tuple[str | None, str | None]:
            # A category slot holding an account handle is a transfer (as in register splits).
            if category in account_names:
                return None, account_names[category]
            if transfer in account_names:
                return category_names.get(category), account_names[transfer]
            return category_names.get(category), None

        def category_id(category: int) -> int | None:
            return None if category in account_names else category_ids.get(category)

        def cents(value: str) -> str:
            return _money(Decimal(int(value)) / Decimal(100))

        ids: dict[int, int] = {}
        for row in rows:
            qid = int(row["qid"])
            if row.get("list_state") in SCHEDULED_PROPOSAL_STATES:
                continue
            category, transfer = target(int(row["category"]), int(row["transfer_account"]))
            remaining = int(row["remaining_payments"])
            amount_type = SCHEDULED_AMOUNT_TYPES.get(int(row["amount_type"]))
            if amount_type is None:
                raise ValueError(f"unknown amount type {row['amount_type']} for schedule {qid}")
            # SchedTransaction::IsLoanPayment: the loan-payment flag, and the schedule
            # pays a loan account (qaccess reports it as the transfer account).
            loan_id = (
                loan_ids.get(int(row["transfer_account"])) or loan_ids.get(int(row["category"]))
                if row.get("is_loan_payment") == "1"
                else None
            )
            entry_mode = SCHEDULED_ENTRY_MODES.get(int(row["remind_type"]))
            if entry_mode is None:
                raise ValueError(f"unknown remind type {row['remind_type']} for schedule {qid}")
            cursor = connection.execute(
                "INSERT INTO scheduled_transactions(qdb_qid, account_id, next_date, end_date, "
                "remaining_payments, amount, stored_amount, amount_type, payee, memo, category, "
                "category_id, transfer_account, frequency, method, entry_mode, lead_days, loan_id, "
                "schedule_group, average_payment_count) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(qdb_qid) DO NOTHING",
                (
                    qid,
                    account_ids.get(int(row["account"])),
                    row["next_date"] or None,
                    row["end_date"] or None,
                    None if remaining == SCHEDULED_UNLIMITED_PAYMENTS else remaining,
                    cents(row["amount_cents"]),
                    cents(row["stored_amount_cents"]),
                    amount_type,
                    row["payee"] or None,
                    row["memo"] or None,
                    category,
                    category_id(int(row["category"])),
                    transfer,
                    row["frequency"] or None,
                    row["method"] or None,
                    entry_mode,
                    int(row["lead_days"]),
                    loan_id,
                    int(row.get("schedule_group") or 0) or None,
                    int(row.get("average_payment_count") or 0) or None,
                ),
            )
            if cursor.rowcount:
                ids[qid] = cursor.lastrowid
        for split in splits:
            parent = ids.get(int(split["qid"]))
            if parent is None:
                continue
            category, transfer = target(int(split["category"]), int(split["transfer"]))
            connection.execute(
                "INSERT INTO scheduled_transaction_splits(scheduled_transaction_id, line_number, "
                "category, category_id, transfer_account, amount) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    parent,
                    int(split["line"]),
                    category,
                    category_id(int(split["category"])),
                    transfer,
                    cents(split["amount_cents"]),
                ),
            )
        for amount in amounts:
            if (parent := ids.get(int(amount["qid"]))) is not None:
                connection.execute(
                    "INSERT INTO scheduled_transaction_amount_history("
                    "scheduled_transaction_id, position, amount) VALUES (?, ?, ?)",
                    (parent, int(amount["position"]), cents(amount["amount_cents"])),
                )
        for entry in skipped:
            if (parent := ids.get(int(entry["qid"]))) is not None:
                connection.execute(
                    "INSERT INTO scheduled_transaction_skipped_occurrences("
                    "scheduled_transaction_id, line_number, occurrence_date, amount) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        parent,
                        int(entry["line"]),
                        entry["occurrence_date"] or None,
                        cents(entry["amount_cents"]),
                    ),
                )
        for entry in adjustments:
            if (parent := ids.get(int(entry["qid"]))) is None:
                continue
            handle = int(entry["category"]) if entry["category"] else None
            category, transfer = target(handle, 0) if handle is not None else (None, None)
            connection.execute(
                "INSERT INTO scheduled_transaction_adjustments("
                "scheduled_transaction_id, line_number, scheduled_date, new_date, amount, "
                "category, category_id, transfer_account) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    parent,
                    int(entry["line"]),
                    entry["scheduled_date"] or None,
                    entry["new_date"] or None,
                    cents(entry["amount_cents"]) if entry["amount_cents"] else None,
                    category,
                    category_id(handle) if handle is not None else None,
                    transfer,
                ),
            )
    return len(ids)


def parse_qdb_transaction_downloads(source: str | Path) -> list[QifTransaction]:
    """Parse canonical FI/download transactions without register overlays."""
    directory = Path(source)
    transactions = parse_qdb_type13c(directory / "qdb-type-13c.bin")
    account_catalog = parse_qdb_accounts(directory / "qdb-type-080.bin")
    account_names = {handle: item[0] for handle, item in account_catalog.items()}
    by_internal = _read_account_index(directory / "qdb-account-map-134.bin")
    for transaction in transactions:
        internal_id = int(transaction.raw["qdb_internal_id"])
        handle = by_internal.get(internal_id)
        if handle is None:
            transaction.account = "QDB account unresolved"
            transaction.account_type = None
            transaction.raw["qdb_account_handle"] = None
            continue
        transaction.account = account_names.get(handle, f"QDB account handle {handle}")
        transaction.account_type = (account_catalog.get(handle) or (None, None))[1]
        transaction.raw["qdb_account_handle"] = handle
    return transactions


def write_qdb_transaction_downloads_to_sqlite(
    source: str | Path,
    destination: str | Path,
    transactions: list[QifTransaction],
) -> tuple[int, int]:
    """Materialize canonical FI rows and link them to register rows when reliable."""
    directory = Path(source)
    canonical_to_register = {
        canonical_id: register_ref
        for register_ref, canonical_id in _read_qdb_register_canonical_links(directory).items()
    }
    register_fit_ids = _read_qdb_register_fit_ids(directory)
    fit_to_refs: dict[str, set[int]] = defaultdict(set)
    for register_ref, fit_ids in register_fit_ids.items():
        for fit_id in fit_ids:
            fit_to_refs[fit_id].add(register_ref)

    with sqlite3.connect(destination) as connection:
        account_ids = {
            int(handle): int(account_id)
            for account_id, handle in connection.execute(
                "SELECT id, qdb_handle FROM accounts WHERE qdb_handle IS NOT NULL"
            )
        }
        register_rows = {
            int(register_ref): (int(transaction_id), account_id, Decimal(amount))
            for transaction_id, register_ref, account_id, amount in connection.execute(
                "SELECT id, qdb_register_ref, account_id, amount "
                "FROM transactions WHERE qdb_register_ref IS NOT NULL"
            )
            if amount is not None
        }
        rows: list[tuple[object, ...]] = []
        linked = 0
        for transaction in transactions:
            internal_id = int(transaction.raw["qdb_internal_id"])
            handle = transaction.raw.get("qdb_account_handle")
            account_id = account_ids.get(handle) if isinstance(handle, int) else None
            if account_id is None and transaction.account:
                account_id = _account_id_with_metadata(
                    connection,
                    transaction.account,
                    transaction.account_type or transaction.section,
                    handle if isinstance(handle, int) else None,
                )
                if isinstance(handle, int):
                    account_ids[handle] = account_id

            review_status = transaction.raw.get("review_status")
            register_ref = canonical_to_register.get(internal_id)
            link_method = "quicken" if register_ref in register_rows else None
            # Pending and deleted downloads never reached the register. A pending
            # repeat download shares its FITID with the accepted copy.
            if register_ref not in register_rows and review_status in ("pending", "deleted"):
                register_ref = None
            elif register_ref not in register_rows:
                fit_id = transaction.fit_id or transaction.number
                candidates = [
                    ref
                    for ref in fit_to_refs.get(fit_id or "", set())
                    if ref in register_rows
                    and register_rows[ref][1] == account_id
                    and register_rows[ref][2] == transaction.amount
                ]
                if len(candidates) == 1:
                    register_ref = candidates[0]
                    link_method = "fitid_match"
                else:
                    register_ref = None
            register_transaction_id = (
                register_rows[register_ref][0]
                if register_ref is not None and register_ref in register_rows
                else None
            )
            if register_transaction_id is not None:
                linked += 1
            rows.append(
                (
                    register_transaction_id,
                    account_id,
                    _date(transaction.date),
                    _money(transaction.amount),
                    transaction.payee,
                    transaction.fit_id or transaction.number,
                    internal_id,
                    register_ref,
                    link_method,
                    review_status,
                    transaction.raw.get("accept_method"),
                )
            )
        connection.execute("DELETE FROM transaction_downloads")
        connection.executemany(
            """INSERT INTO transaction_downloads(
                register_transaction_id, account_id, transaction_date, amount, payee,
                fit_id, qdb_internal_id, qdb_register_ref,
                link_method, review_status, accept_method
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        _upsert_metadata(
            connection,
            [
                ("fi_transaction_count", str(len(rows))),
                ("fi_linked_count", str(linked)),
            ],
        )
    return len(rows), linked
