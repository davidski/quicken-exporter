import datetime as dt
import os
import sqlite3
import struct
from decimal import Decimal

import pytest
from qdb_fixtures import write_catalog

from qdf_tools.qdb_financial import (
    QDB_INTERNAL_ACCOUNT_NAMES,
    _investment_cash_delta,
    _link_statements,
    _read_qdb_investment_native_balances,
    _read_qdb_investment_register_rows,
    export_qdb_financial_to_sqlite,
    parse_qdb_financial_extract,
    parse_qdb_register_transactions,
    parse_qdb_type13c,
    write_qdb_account_status_to_sqlite,
    write_qdb_investment_balance_periods_to_sqlite,
    write_qdb_investment_transactions_to_sqlite,
    write_qdb_register_balance_periods_to_sqlite,
    write_qdb_scheduled_transactions_to_sqlite,
    write_qdb_security_prices_to_sqlite,
    write_qdb_tag_catalog_to_sqlite,
    write_qdb_transaction_downloads_to_sqlite,
)
from qdf_tools.qif import QifSplit, QifTransaction
from qdf_tools.sqlite_export import link_transfers, write_transactions


def test_investment_cash_delta_ignores_security_only_legs():
    assert _investment_cash_delta("Added", Decimal("-100")) == Decimal(0)
    assert _investment_cash_delta("BoughtX", Decimal("-100")) == Decimal(0)
    assert _investment_cash_delta("Bought", Decimal("-100")) == Decimal("-100")
    assert _investment_cash_delta("XIn", Decimal("100")) == Decimal("100")
    assert _investment_cash_delta("ReinvInt", Decimal("100")) == Decimal(0)
    assert _investment_cash_delta("ReinvInt", Decimal("100"), True) == Decimal("100")


def test_parse_qdb_type13c(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    struct.pack_into("<I", record, 0x74, (104 << 24) | (10 << 16) | (21 << 8))

    struct.pack_into("<q", record, 0x61, -3500)
    record[0x15 : 0x15 + 6] = b"Coffee"
    record[0x81 : 0x81 + 7] = b"DDA1234"
    source = tmp_path / "qdb-type-13c.bin"
    source.write_bytes(struct.pack("<II", 961, 1) + record)

    transactions = parse_qdb_type13c(source)

    assert len(transactions) == 1
    assert transactions[0].date == dt.date(2004, 10, 21)
    assert transactions[0].amount == Decimal("-35")
    assert transactions[0].payee == "Coffee"
    assert transactions[0].number == "DDA1234"
    assert transactions[0].raw["qdb_type"] == "0x13c"
    assert transactions[0].raw["review_status"] == "pending"


@pytest.mark.parametrize(
    ("reviewed", "how", "status", "method"),
    [
        (0, 0, "pending", None),
        (1, 0x99, "accepted", "new"),
        (1, 0x19, "accepted", "matched"),
        (1, 0x20, "deleted", None),
        (1, 0, None, None),
    ],
)
def test_parse_qdb_type13c_review_status(tmp_path, reviewed, how, status, method):
    record = bytearray(961)
    struct.pack_into("<I", record, 0x74, (126 << 24) | (12 << 16) | (16 << 8))
    record[0x5F] = reviewed
    record[0x3A8] = how
    source = tmp_path / "qdb-type-13c.bin"
    source.write_bytes(struct.pack("<II", 961, 1) + record)

    raw = parse_qdb_type13c(source)[0].raw
    assert (raw["review_status"], raw["accept_method"]) == (status, method)


def test_qdb_register_clear_status_is_decoded(tmp_path):
    write_catalog(tmp_path, (42, 3, "Checking"))

    records = []
    for register_ref, day, status in ((1001, 15, 2), (1002, 27, 0), (1003, 30, 1)):
        record = bytearray(211)
        record[0x5F] = (status << 2) | 0x01  # neighbouring flag bit must not leak in
        struct.pack_into("<I", record, 0, register_ref)
        struct.pack_into("<H", record, 4, 42)
        record[6:9] = bytes((day, 8, 126))
        records.append(record)
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(records)) + b"".join(records)
    )
    (tmp_path / "qdb-register-splits.tsv").write_text(
        "register_ref\tsplit_index\tcategory_handle\ttransfer_handle\tmemo_ref\tamount_cents\traw_hex\taccount\tkey\n"
        "800002\t0\t7103\t42\t0\t12345\t00\t14\t5002\n"
        "800002\t1\t7104\t42\t0\t-678\t00\t14\t5002\n"
        "800002\t2\t0\t42\t0\t0\t00\t14\t5002\n",
        encoding="utf-8",
    )
    transactions = parse_qdb_register_transactions(tmp_path)

    assert [transaction.cleared for transaction in transactions] == ["R", None, "c"]
    assert [transaction.raw["qdb_clear_status"] for transaction in transactions] == [2, 0, 1]

    destination = tmp_path / "financial.sqlite"
    write_transactions(destination, transactions)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT cleared FROM transactions ORDER BY transaction_date"
        ).fetchall() == [("R",), (None,), ("c",)]


def test_qdb_register_date_uses_the_full_u16_year(tmp_path):
    write_catalog(tmp_path, (42, 3, "Checking"))
    record = bytearray(211)
    struct.pack_into("<I", record, 0, 1001)
    struct.pack_into("<H", record, 4, 42)
    # 2300-03-04: year - 1900 = 400 = 0x0190, so the high byte sits at +0x09.
    record[6:10] = bytes((4, 3, 0x90, 0x01))
    (tmp_path / "qdb-type-0f7.bin").write_bytes(struct.pack("<II", 211, 1) + bytes(record))
    (tmp_path / "qdb-register-splits.tsv").touch()

    (transaction,) = parse_qdb_register_transactions(tmp_path)

    assert transaction.date == dt.date(2300, 3, 4)


def test_qdb_register_and_split_tags_are_exported(tmp_path):
    # Tag 7 also names an account. Missing memo 5 also names a category.
    write_catalog(tmp_path, (42, 3, "Checking"), (7, 3, "Savings"), (5, 0, "Groceries"))
    (tmp_path / "qdb-string-map.tsv").write_text("9\tLunch\n", encoding="utf-8")
    tag = bytearray(135)
    struct.pack_into("<I", tag, 0, 7)
    tag[4 : 4 + len(b"Vacation\x00")] = b"Vacation\x00"
    (tmp_path / "qdb-type-07f.bin").write_bytes(struct.pack("<II", 135, 1) + bytes(tag))

    tagged = bytearray(211)
    struct.pack_into("<I", tagged, 0, 1001)
    struct.pack_into("<H", tagged, 4, 42)
    tagged[6:9] = bytes((15, 8, 126))
    struct.pack_into("<I", tagged, 0x52, 7)
    split_parent = bytearray(211)
    struct.pack_into("<I", split_parent, 0, 1002)
    struct.pack_into("<H", split_parent, 4, 42)
    split_parent[6:9] = bytes((16, 8, 126))
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, 2) + bytes(tagged) + bytes(split_parent)
    )
    (tmp_path / "qdb-register-splits.tsv").write_text(
        "register_ref\tsplit_index\tcategory_handle\ttransfer_handle\tmemo_ref\tamount_cents\traw_hex\taccount\tkey\n"
        "1002\t0\t5\t7\t9\t500\t00\t42\t2\n"
        "1002\t1\t0\t7\t5\t300\t00\t42\t2\n",
        encoding="utf-8",
    )

    destination = tmp_path / "financial.sqlite"
    write_transactions(destination, parse_qdb_register_transactions(tmp_path))

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT qdb_register_ref, tag FROM transactions ORDER BY qdb_register_ref"
        ).fetchall() == [(1001, "Vacation"), (1002, None)]
        # A tag handle in the second reference is not a transfer.
        assert connection.execute(
            "SELECT category, transfer_account, tag, memo FROM transaction_splits ORDER BY line_number"
        ).fetchall() == [("Groceries", None, "Vacation", "Lunch"), (None, None, "Vacation", None)]


def test_qdb_register_commission_is_decoded(tmp_path):
    write_catalog(tmp_path, (42, 3, "Brokerage"))

    records = []
    for register_ref, commission_cents in ((2001, 1995), (2002, 0)):
        record = bytearray(211)
        struct.pack_into("<I", record, 0, register_ref)
        struct.pack_into("<H", record, 4, 42)
        record[6:9] = bytes((1, 8, 126))
        struct.pack_into("<q", record, 0xAB, commission_cents)
        records.append(record)
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(records)) + b"".join(records)
    )
    (tmp_path / "qdb-register-splits.tsv").write_text(
        "register_ref\tsplit_index\tcategory_handle\ttransfer_handle\tmemo_ref\tamount_cents\traw_hex\taccount\tkey\n",
        encoding="utf-8",
    )

    transactions = parse_qdb_register_transactions(tmp_path)

    assert [transaction.commission for transaction in transactions] == [Decimal("19.95"), None]
    destination = tmp_path / "financial.sqlite"
    write_transactions(destination, transactions)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT commission FROM transactions ORDER BY qdb_register_ref"
        ).fetchall() == [("19.95",), (None,)]


def test_investment_register_amount_sign_follows_action(tmp_path):
    write_catalog(tmp_path, (42, 8, "Brokerage"))
    records = []
    for register_ref in (4001, 4002, 4003):
        record = bytearray(211)
        struct.pack_into("<I", record, 0, register_ref)
        struct.pack_into("<H", record, 4, 42)
        record[6:9] = bytes((1, 8, 126))
        records.append(record)
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(records)) + b"".join(records)
    )
    (tmp_path / "qdb-register-splits.tsv").write_text(
        "register_ref\tsplit_index\tcategory_handle\ttransfer_handle\tmemo_ref\tamount_cents\traw_hex\taccount\tkey\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n7\tExample Fund\tEXF\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "4001\t42\t1\t7\t2.5\t101.25\t-25000\t-25000\t0\t0\t0\t0\t\t\t0\t17\tBought\t0\t2024-01-02\n"
        "4002\t42\t2\t7\t-2.5\t101.25\t-25000\t-25000\t0\t0\t0\t0\t\t\t0\t18\tSoldX\t0\t2024-01-02\n"
        "4003\t42\t3\t7\t2.5\t101.25\t-25000\t-25000\t0\t0\t0\t0\t\t\t0\t19\tBoughtX\t0\t2024-01-02\n",
        encoding="utf-8",
    )

    amounts = {
        transaction.raw["qdb_register_ref"]: transaction.amount
        for transaction in parse_qdb_register_transactions(tmp_path)
    }

    assert amounts == {
        4001: Decimal("-250.00"),  # Bought: cash out
        4002: Decimal("-250.00"),  # SoldX: shares out
        4003: Decimal("250.00"),  # BoughtX: matches its bank-side legs
    }


def test_qdb_register_number_matches_register_display(tmp_path):
    write_catalog(tmp_path, (42, 3, "Checking"), (43, 8, "Brokerage"))

    # (ref, account, text at 0x2C, i32 at 0x30, sort key at 0x0A, expected)
    cases = (
        (3001, 42, b"EFT\x00", 0, 666, "EFT"),  # text; no memo row
        (3002, 42, b"ATM\x00", 0, 0, "1234"),  # memo TSV value wins
        (3003, 42, b"", 584, 666, "584"),  # numeric check; stale sort key ignored
        (3004, 42, b"", 0, 2059, None),  # sort key alone is not a number
        (3005, 42, b"", -6, 333, "DEP"),
        (3006, 42, b"", -8, 666, "ATM"),
        (3007, 42, b"\x00FT", 154, 666, None),  # cleared text: digits at 0x30 ignored
        (3008, 42, b"ABCDEFGHIJKLM", 0, 0, "ABCDEFGHIJKL"),  # at most 12 chars
        (3009, 42, b"\x01\x02\x00", 0, 0, None),  # non-text bytes
        (3010, 42, b"\x80\x00", 0, 0, "€"),  # cp1252 euro sign
        (3011, 42, b"\x81\x00", 0, 0, None),  # undefined cp1252 byte
        (3012, 42, b"", -11, 666, None),  # online transfer text not confirmed
        (3013, 43, b"", 0, 10000, None),  # investment sort key
        (3014, 42, b" 77 \x00", 0, 0, "77"),  # stripped
    )
    records = []
    for register_ref, account, inline, value, sort_key, _ in cases:
        record = bytearray(211)
        struct.pack_into("<I", record, 0, register_ref)
        struct.pack_into("<H", record, 4, account)
        record[6:9] = bytes((1, 8, 126))
        struct.pack_into("<i", record, 0x0A, sort_key)
        struct.pack_into("<i", record, 0x30, value)
        record[0x2C : 0x2C + len(inline)] = inline
        records.append(record)
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(records)) + b"".join(records)
    )
    (tmp_path / "qdb-register-splits.tsv").write_text(
        "register_ref\tsplit_index\tcategory_handle\ttransfer_handle\tmemo_ref\tamount_cents\traw_hex\taccount\tkey\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-register-memo.tsv").write_text(
        "register_ref\tmemo_ref\tmemo\tpayee\tcheck_number\taccount\tkey\n"
        "3002\t7\tcash\tBank\t1234\t42\t2\n",
        encoding="utf-8",
    )

    transactions = parse_qdb_register_transactions(tmp_path)

    assert [t.number for t in transactions] == [case[-1] for case in cases]


def test_read_qdb_native_investment_balances(tmp_path):
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\t"
        "investment_amount\ttransaction_amount\tbackfill_pair\t"
        "is_backfill_cash\ttransfer_qid\txfer_account\tstart_location\t"
        "destination_location\tnative_cash_balance\tinv_txn_type\t"
        "inv_txn_type_name\tis_cash\ttransaction_date\n"
        "1\t77\t3\t0\t0\t0\t0\t0\t0\t0\t0\t0\t\t\t17423736\t"
        "0\tCash\t1\t2024-01-01\n",
        encoding="utf-8",
    )

    assert _read_qdb_investment_native_balances(tmp_path) == {(77, 3): Decimal("174237.36")}


def test_write_qdb_account_status_to_sqlite(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as db:
        db.execute(
            "INSERT INTO accounts(name, account_type, qdb_handle) VALUES (?, ?, ?)",
            ("Checking", "Banking", 7),
        )
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\tis_hidden_in_bar\tis_hidden_in_list\n"
        "7\t2\t3\t1\t1\t0\t1\n",
        encoding="utf-8",
    )

    assert write_qdb_account_status_to_sqlite(tmp_path, destination) == 1
    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT account_type, is_closed, is_separate, is_hidden, is_hidden_in_bar, "
            "is_hidden_in_list FROM accounts WHERE qdb_handle = 7"
        ).fetchone() == ("House", 1, 1, 1, 0, 1)


def test_write_qdb_account_status_materializes_native_catalog_accounts(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    write_catalog(
        tmp_path, (9, 6, "Main Home"), (10, 6, "Car One"), (11, 6, "Stuff"), (12, 7, "Owed Tax")
    )
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\tis_hidden_in_bar\tis_hidden_in_list\n"
        "9\t2\t3\t0\t0\t0\t0\n"
        "10\t2\t0\t0\t0\t0\t0\n",
        encoding="utf-8",
    )

    assert write_qdb_account_status_to_sqlite(tmp_path, destination) == 2
    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT name, account_type, qdb_handle FROM accounts ORDER BY qdb_handle"
        ).fetchall() == [("Main Home", "House", 9), ("Car One", "Asset", 10)]


def test_write_qdb_account_status_classifies_asset_subtypes(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    write_catalog(
        tmp_path, (9, 6, "Main Home"), (10, 6, "Car One"), (11, 6, "Stuff"), (12, 7, "Owed Tax")
    )
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        "9\t2\t3\t0\t0\t0\t0\n"
        "10\t2\t5\t0\t0\t0\t0\n"
        "11\t2\t6\t0\t0\t0\t0\n"
        "12\t4\t3\t0\t0\t0\t0\n",
        encoding="utf-8",
    )

    assert write_qdb_account_status_to_sqlite(tmp_path, destination) == 4
    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT name, account_type, account_subtype FROM accounts ORDER BY qdb_handle"
        ).fetchall() == [
            ("Main Home", "House", "House"),
            ("Car One", "Vehicle", "Vehicle"),
            ("Stuff", "Asset", "Home Inventory"),
            ("Owed Tax", "Loan", "Sales Tax"),
        ]


ACCOUNT_HEADER = (
    "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
    "is_hidden_in_bar\tis_hidden_in_list"
)


@pytest.mark.parametrize(
    "kind, subtype, extra, expected",
    [
        (5, 2, None, ("IRA", None, None, None, None)),
        (5, 2, "2\t1\t1\t", ("IRA", "Roth", 1, 1, None)),
        (5, 2, "1\t1\t0\t", ("IRA", "Traditional", 1, 0, None)),
        (5, 2, "0\t0\t0\t", ("IRA", "Unspecified", 0, 0, None)),
        (5, 2, "99\t1\t0\t", ("IRA", None, 1, 0, None)),
        (5, 1, "\t1\t0\t", ("401(k)", None, 1, 0, None)),
        (5, 0, "\t0\t0\t", ("Brokerage", None, 0, 0, None)),
        (3, 0, "\t0\t0\t0", (None, None, 0, 0, 0)),
        (3, 0, "\t0\t0\t5000000123", (None, None, 0, 0, 5000000123)),
    ],
)
def test_account_metadata(tmp_path, kind, subtype, extra, expected):
    destination = _account_status_export(tmp_path, kind, subtype, extra)

    assert write_qdb_account_status_to_sqlite(tmp_path, destination) == 1
    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT account_type, account_subtype, ira_type, is_tax_deferred, "
            "is_single_mutual_fund, credit_limit_cents FROM accounts"
        ).fetchone() == ("Investing" if kind == 5 else "Credit Card", *expected)


@pytest.mark.parametrize(
    "kind, subtype, extra, error",
    [
        (5, 2, "65536\t1\t0\t", "invalid IRA type"),
        (5, 2, "-1\t1\t0\t", "invalid IRA type"),
        (3, 0, "\t2\t0\t0", "invalid account status"),
        (5, 2, "1\t2\t0\t", "invalid account status"),
        (3, 0, "\t0\t0\t9223372036854775808", "invalid credit limit"),
        (5, 0, "\t0\t0\t100", "unexpected credit limit"),
    ],
)
def test_account_metadata_rejects_out_of_range_values(tmp_path, kind, subtype, extra, error):
    destination = _account_status_export(tmp_path, kind, subtype, extra)

    with pytest.raises(ValueError, match=f"{error} for handle 9001"):
        write_qdb_account_status_to_sqlite(tmp_path, destination)


def _account_status_export(tmp_path, kind, subtype, extra):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    write_catalog(tmp_path, (9001, 8 if kind == 5 else 4, "Example Account"))
    header = ACCOUNT_HEADER
    row = f"9001\t{kind}\t{subtype}\t0\t0\t0\t0"
    if extra is not None:
        header += "\tira_type\tis_tax_deferred\tis_single_mutual_fund\tcredit_limit_cents"
        row += "\t" + extra
    (tmp_path / "qdb-account-status.tsv").write_text(f"{header}\n{row}\n", encoding="utf-8")
    return destination


def test_write_qdb_account_status_rejects_old_header(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\tis_house\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        "7\t2\t1\t0\t0\t0\t0\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"unexpected qdb-account-status\.tsv header"):
        write_qdb_account_status_to_sqlite(tmp_path, destination)


def test_export_excludes_internal_accounts_by_name_without_their_fields(tmp_path):
    # No status sidecar and no 0x0a3 records: fall back to the US-English names.
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(
        source,
        (1, 3, "Tax Impact of 401(k) Accounts"),
        (2, 3, "Unspecified Bill Presentment Account"),
    )
    (source / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))

    destination = tmp_path / "financial.sqlite"
    assert export_qdb_financial_to_sqlite(source, destination) == 0
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT name FROM accounts").fetchall() == []
        assert connection.execute("SELECT * FROM account_orphans").fetchall() == []


def test_export_skips_broken_transfer_account(tmp_path):
    # Validate and Repair adds a native type 7, subtype 1 account for transfers
    # whose other side is gone. Its type has no name, so exporting it used to raise.
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(source, (0x0700, 3, "Konto ohne Angabe"))
    (source / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (source / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        f"{0x0700}\t7\t1\t0\t0\t0\t0\n",
        encoding="utf-8",
    )

    destination = tmp_path / "financial.sqlite"
    export_qdb_financial_to_sqlite(source, destination)
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT name FROM accounts").fetchall() == []
        assert connection.execute("SELECT * FROM account_orphans").fetchall() == []


def test_export_finds_internal_accounts_by_field_not_name(tmp_path):
    # Invented, non-English names. The bill presentment placeholder (handle type 7,
    # subtype 2) is only in the 0x0a3 records; the tax impact account (investing
    # subtype 5) is in the status sidecar. "Tax Impact of 401(k) Accounts" is an
    # ordinary brokerage here and stays.
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(
        source,
        (0x0736, 3, "Platzhalter Rechnungen"),
        (0x0501, 8, "Steuerauswirkung"),
        (0x0502, 8, "Tax Impact of 401(k) Accounts"),
    )
    (source / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (source / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        f"{0x0501}\t5\t5\t0\t0\t0\t0\n"
        f"{0x0502}\t5\t0\t0\t0\t0\t0\n",
        encoding="utf-8",
    )
    placeholder = bytearray(278)
    struct.pack_into("<IH", placeholder, 0, 9001, 0x0736)
    placeholder[0x66] = 2
    (source / "qdb-type-0a3.bin").write_bytes(struct.pack("<II", 278, 1) + placeholder)

    destination = tmp_path / "financial.sqlite"
    export_qdb_financial_to_sqlite(source, destination)
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT name FROM accounts").fetchall() == [
            ("Tax Impact of 401(k) Accounts",)
        ]
        assert connection.execute("SELECT * FROM account_orphans").fetchall() == []
        for key, table in (
            ("balance_period_count", "banking_account_balance_periods"),
            ("investment_account_balance_period_count", "investment_account_balance_periods"),
            ("investment_position_balance_period_count", "investment_position_balance_periods"),
        ):
            stored = connection.execute("SELECT value FROM metadata WHERE key = ?", (key,))
            rows = connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            assert stored.fetchone() == (str(rows),)


def test_export_keeps_catalog_accounts_missing_from_the_native_list(tmp_path):
    # Handle 6 is a bank record in the 0x80 catalog that the native account
    # list (qdb-account-status.tsv) omits, as for a deleted account.
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(
        source,
        (1, 8, "Tax Impact of 401(k) Accounts"),
        (5, 3, "Checking"),
        (6, 3, "ACCT_9"),
        (7, 1, "Food"),
    )
    (source / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (source / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\t"
        "is_hidden_in_bar\tis_hidden_in_list\n"
        "1\t5\t5\t0\t0\t0\t0\n"
        "5\t0\t0\t0\t0\t0\t0\n",
        encoding="utf-8",
    )

    destination = tmp_path / "financial.sqlite"
    export_qdb_financial_to_sqlite(source, destination)
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT name FROM accounts").fetchall() == [("Checking",)]
        assert db.execute("SELECT * FROM account_orphans").fetchall() == [(6, "ACCT_9", "Banking")]
        db.executemany(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, fiscal_year, year, "
            "month, item_count, item_index, target_qdb_handle, is_group_row, is_budgeted, "
            "is_parent_rollup, is_everything_else, is_whole_parent, is_income, "
            "rollover_enabled, target_kind, group_id, budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 2026, 1, 3, ?, ?, 0, 0, 0, 0, 0, 0, 0, ?, 0, "
            "'0', '0')",
            [(0, 5, 2), (1, 6, 2), (2, 6, 0)],
        )
        assert db.execute(
            "SELECT item_index, category_status FROM budget_lines ORDER BY item_index"
        ).fetchall() == [(0, "account"), (1, "orphaned_account"), (2, "unresolved")]


def test_export_metadata_investment_counts_exclude_internal_account_rows(tmp_path):
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    (source / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 0))
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    write_catalog(source, (1, 3, "Tax Impact of 401(k) Accounts"))
    (source / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "9001\t1\t3\t0\t0\t0\t1000\t1000\t0\t0\t0\t0\t\t\t1000\t22\tXIn\t1\t2024-01-02\n",
        encoding="utf-8",
    )

    destination = tmp_path / "financial.sqlite"
    export_qdb_financial_to_sqlite(source, destination)
    with sqlite3.connect(destination) as db:
        table_counts = db.execute(
            "SELECT COUNT(*), COUNT(transaction_id) FROM investment_transactions"
        ).fetchone()
        metadata = dict(
            db.execute("SELECT key, value FROM metadata WHERE key LIKE 'investment_transaction%'")
        )

    assert table_counts == (0, 0)
    assert metadata == {
        "investment_transaction_count": "0",
        "investment_transaction_linked_count": "0",
    }


def test_write_qdb_security_prices_to_sqlite(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    (tmp_path / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n7\tVanguard Example\tVEX\n9\tPrivate Holding\t\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n"
        "7\t2024-01-02\t101.25\t102.5\t99.75\t12345\n"
        "9\t2024-01-03\t1\t\t\t\n",
        encoding="utf-8",
    )

    assert write_qdb_security_prices_to_sqlite(tmp_path, destination) == (2, 2)
    with sqlite3.connect(destination) as db:
        rows = db.execute(
            """SELECT securities.qdb_security_ref, securities.name, securities.symbol,
                      security_prices.price_date, security_prices.price,
                      security_prices.high, security_prices.low, security_prices.volume
               FROM security_prices
               JOIN securities ON securities.id = security_prices.security_id
               ORDER BY securities.qdb_security_ref"""
        ).fetchall()
        metadata = dict(
            db.execute(
                "SELECT key, value FROM metadata WHERE key IN ('security_count', 'security_price_count')"
            )
        )

    assert rows == [
        (
            7,
            "Vanguard Example",
            "VEX",
            "2024-01-02",
            "101.25000000",
            "102.50000000",
            "99.75000000",
            12345,
        ),
        (9, "Private Holding", None, "2024-01-03", "1.00000000", None, None, None),
    ]
    assert metadata == {"security_count": "2", "security_price_count": "2"}


def test_security_names_recover_full_name_from_type_0xf2(tmp_path):
    truncated = "Synthetic Fund Name Cut Off Here"  # exactly 32 characters
    full = truncated + " Institutional Class"
    (tmp_path / "qdb-securities.tsv").write_text(
        f"qdb_security_ref\tname\tsymbol\n7\t{truncated}\tSYN\n9\tShort\t\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n", encoding="utf-8"
    )
    long_record = bytearray(390)
    struct.pack_into("<I", long_record, 0, 7)
    long_record[4 : 4 + len(full)] = full.encode("cp1252")
    short_record = bytearray(390)
    struct.pack_into("<I", short_record, 0, 9)
    short_record[4:9] = b"Other"  # not a prefix of the TSV name: keep the TSV value
    (tmp_path / "qdb-type-0f2.bin").write_bytes(
        struct.pack("<II", 390, 2) + bytes(long_record) + bytes(short_record)
    )
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\tsecurity_ref\tinv_txn_type_name\n1\t7\tBuy\n2\t9\tBuy\n",
        encoding="utf-8",
    )
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])

    assert write_qdb_security_prices_to_sqlite(tmp_path, destination) == (2, 0)
    with sqlite3.connect(destination) as db:
        names = dict(db.execute("SELECT qdb_security_ref, name FROM securities"))
    assert names == {7: full, 9: "Short"}

    rows = _read_qdb_investment_register_rows(tmp_path)
    assert rows[1]["security_name"] == full
    assert rows[2]["security_name"] == "Short"


def test_write_qdb_investment_transactions_to_sqlite(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Brokerage",
                account_type="Investing",
                date=dt.date(2024, 1, 2),
                amount=Decimal("-250.00"),
                number="native-fit",
                raw={"qdb_account_handle": 77, "qdb_internal_id": 123},
            )
        ],
    )
    (tmp_path / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n7\tExample Fund\tEXF\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n"
        "7\t2024-01-02\t101.25\t102\t100\t1000\n",
        encoding="utf-8",
    )
    record = bytearray(211)
    struct.pack_into("<I", record, 0, 123)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 77, 3) + record
    )
    legacy = bytearray(961)
    struct.pack_into("<I", legacy, 0, 9001)
    legacy[0x81 : 0x81 + len("native-fit")] = b"native-fit"
    (tmp_path / "qdb-type-086.bin").write_bytes(struct.pack("<II", 961, 1) + legacy)
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "9001\t77\t3\t7\t-2.5\t101.25\t-25000\t-25000\t9002\t1\t9002\t88\t\t\t-25000\t17\tSold\t0\t2024-01-02\n",
        encoding="utf-8",
    )

    assert write_qdb_security_prices_to_sqlite(tmp_path, destination) == (1, 1)
    assert write_qdb_investment_transactions_to_sqlite(tmp_path, destination) == (1, 1)
    assert write_qdb_investment_balance_periods_to_sqlite(None, destination) == 1
    with sqlite3.connect(destination) as db:
        assert (
            next(
                row[3]
                for row in db.execute("PRAGMA table_info(investment_transactions)")
                if row[1] == "native_cash_balance"
            )
            == 1
        )
        assert "register_ref" not in {
            row[1] for row in db.execute("PRAGMA table_info(investment_transactions)")
        }
        row = db.execute(
            """SELECT accounts.name, investment_transactions.transaction_id,
                      securities.name, investment_transactions.shares,
                      investment_transactions.price, investment_transactions.investment_amount,
                      investment_transactions.transaction_type,
                      investment_transactions.backfill_pair_ref,
                      investment_transactions.is_backfill_cash,
                      investment_transactions.transfer_qdb_register_ref,
                      investment_transactions.transfer_account_qdb_handle,
                      investment_transactions.native_cash_balance
               FROM investment_transactions
               JOIN accounts ON accounts.id = investment_transactions.account_id
               LEFT JOIN securities ON securities.id = investment_transactions.security_id"""
        ).fetchone()
        transaction = db.execute("SELECT security, price, quantity FROM transactions").fetchone()
        balance = db.execute(
            "SELECT cash_balance, investment_value, total_value "
            "FROM investment_account_balance_periods"
        ).fetchone()
        position = db.execute(
            "SELECT shares, price, market_value FROM investment_position_balance_periods"
        ).fetchone()

    assert row == (
        "Brokerage",
        1,
        "Example Fund",
        "-2.50000000",
        "101.25000000",
        "-250.00",
        "Sold",
        9002,
        1,
        9002,
        88,
        "-250.00",
    )
    assert transaction == ("Example Fund", "101.25000000", "-2.50000000")
    # -253.125 rounds half-even to -253.12.
    assert balance == ("-250.00", "-253.12", "-503.12")
    assert position == ("-2.50000000", "101.25000000", "-253.12")


def test_investment_transactions_decode_lot_and_transfer_fields(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    write_catalog(tmp_path, (77, 8, "Brokerage"))
    with sqlite3.connect(destination) as db:
        db.execute(
            "INSERT INTO accounts(id, name, account_type, qdb_handle) "
            "VALUES (5, 'Checking', 'Banking', 88)"
        )

    def register(ref, flags, basis_cents):
        record = bytearray(211)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<q", record, 0x24, basis_cents)
        struct.pack_into("<I", record, 0x5F, flags)
        return record

    def companion(ref, day, month, year):
        record = bytearray(360)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<BBH", record, 0xE0, day, month, year - 1900)
        return record

    registers = [
        register(801, 0x02000008, -12345),  # Removed, transferred out
        register(802, 0x00000008, -500),  # Removed, a disposal
        register(803, 0, 12345),  # Added with a Date Acquired
        register(804, 0, 700),  # Added without one
        register(805, 0, -9999),  # Bought; +0xE0 means something else here
        register(807, 0, 0),  # ContribX, tax year as 31 December (day, month)
        register(808, 0, 0),  # ContribX, 31 December stored month, day
        register(809, 0, 0),  # ContribX, the typed row date
        register(810, 0, 0),  # ContribX, unset
    ]
    companions = [
        companion(803, 15, 3, 2019),
        companion(804, 0, 0, 1900),
        companion(805, 4, 1, 2024),
        companion(807, 31, 12, 2023),
        companion(808, 12, 31, 2022),
        companion(809, 12, 2, 2024),
        companion(810, 0, 0, 1900),
    ]
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(registers)) + b"".join(registers)
    )
    (tmp_path / "qdb-type-0f8.bin").write_bytes(
        struct.pack("<II", 360, len(companions)) + b"".join(companions)
    )
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "801\t77\t1\t0\t-10\t20\t-20000\t-20000\t0\t0\t801\t77\t\t\t0\t0\tRemoved\t0\t2024-01-05\n"
        "802\t77\t2\t0\t-1\t20\t-2000\t-2000\t0\t0\t802\t77\t\t\t0\t0\tRemoved\t0\t2024-01-05\n"
        "803\t77\t3\t0\t10\t20\t20000\t20000\t0\t0\t803\t77\t\t\t0\t0\tAdded\t0\t2024-01-06\n"
        "804\t77\t4\t0\t1\t20\t2000\t2000\t0\t0\t804\t77\t\t\t0\t0\tAdded\t0\t2024-01-06\n"
        "805\t77\t5\t0\t5\t20\t-10000\t-10000\t0\t0\t900\t88\t\t\t0\t0\tBoughtX\t0\t2024-01-07\n"
        "806\t77\t6\t0\t0\t0\t100\t100\t0\t0\t0\t0\t\t\t100\t0\tXIn\t1\t2024-01-08\n"
        "807\t77\t7\t0\t0\t0\t100\t100\t0\t0\t0\t0\t\t\t200\t0\tContribX\t1\t2024-02-01\n"
        "808\t77\t8\t0\t0\t0\t100\t100\t0\t0\t0\t0\t\t\t300\t0\tContribX\t1\t2023-03-01\n"
        "809\t77\t9\t0\t0\t0\t100\t100\t0\t0\t0\t0\t\t\t400\t0\tContribX\t1\t2024-02-20\n"
        "810\t77\t10\t0\t0\t0\t100\t100\t0\t0\t0\t0\t\t\t500\t0\tContribX\t1\t2024-03-01\n"
        "811\t77\t11\t0\t1\t20\t-2000\t-2000\t0\t0\t901\t99\t\t\t0\t0\tBoughtX\t0\t2024-03-02\n",
        encoding="utf-8",
    )

    assert write_qdb_investment_transactions_to_sqlite(tmp_path, destination) == (11, 0)
    with sqlite3.connect(destination) as db:
        tax_years = db.execute(
            "SELECT contribution_tax_year FROM investment_transactions ORDER BY register_key"
        ).fetchall()
        rows = db.execute(
            """SELECT register_key, is_shares_transfer_out, acquired_date, cost_basis_amount,
                      cost_basis_amount_cents, transfer_qdb_register_ref,
                      transfer_account_qdb_handle, transfer_account_id
               FROM investment_transactions ORDER BY register_key"""
        ).fetchall()

    assert rows == [
        (1, 1, None, "-123.45", -12345, None, None, None),
        (2, 0, None, "-5.00", -500, None, None, None),
        (3, 0, "2019-03-15", "123.45", 12345, None, None, None),
        (4, 0, None, "7.00", 700, None, None, None),
        (5, 0, None, "-99.99", -9999, 900, 88, 5),  # handle 88 is the Checking account
        (6, 0, None, None, None, None, None, None),
        (7, 0, None, "0.00", 0, None, None, None),
        (8, 0, None, "0.00", 0, None, None, None),
        (9, 0, None, "0.00", 0, None, None, None),
        (10, 0, None, "0.00", 0, None, None, None),
        (11, 0, None, None, None, 901, 99, None),  # no account: raw handle kept, ID NULL
    ]
    # Only ContribX rows carry a tax year: the year of +0xE0, whatever its day order.
    assert [y for (y,) in tax_years] == [None] * 6 + [2023, 2022, 2024, None, None]


def test_link_statements_resolves_only_existing_statements(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])

    def companion(ref, key):
        record = bytearray(360)
        struct.pack_into("<II", record, 0, ref, 0)
        struct.pack_into("<I", record, 0x48, key)
        return record

    companions = [companion(1, 7), companion(2, 0), companion(3, 99), companion(4, 7)]
    (tmp_path / "qdb-type-0f8.bin").write_bytes(
        struct.pack("<II", 360, len(companions)) + b"".join(companions)
    )
    with sqlite3.connect(destination) as db:
        db.execute("INSERT INTO accounts(id, name, account_type) VALUES (1, 'Checking', 'Banking')")
        db.execute(
            "INSERT INTO account_reconciliations(id, account_id, account_record_qid, "
            "opening_balance, ending_balance) VALUES (7, 1, 5, '0.00', '10.00')"
        )
        db.executemany(
            "INSERT INTO transactions(id, account_id, transaction_date, amount, qdb_register_ref) "
            "VALUES (?, 1, '2024-01-02', '1.00', ?)",
            [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)],
        )
        _link_statements(tmp_path, db)
        assert db.execute("SELECT id, statement_id FROM transactions ORDER BY id").fetchall() == [
            (1, 7),
            (2, None),  # key 0: not reconciled
            (3, None),  # key names no statement
            (4, 7),
            (5, None),  # no companion record
        ]


def test_investment_transactions_cash_legs_and_no_basis_sale(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    write_catalog(tmp_path, (77, 8, "Brokerage"))

    def register(ref, basis_cents):
        record = bytearray(211)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<q", record, 0x24, basis_cents)
        return record

    def companion(ref, legs):
        record = bytearray(360)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<3q", record, 310, *legs)
        return record

    registers = [register(901, -1040), register(902, 600)]  # 902: sold lots with no basis
    companions = [companion(901, (1040, 150, 0)), companion(902, (0, 600, 0))]
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(registers)) + b"".join(registers)
    )
    (tmp_path / "qdb-type-0f8.bin").write_bytes(
        struct.pack("<II", 360, len(companions)) + b"".join(companions)
    )
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "901\t77\t1\t0\t-1\t12\t1190\t1190\t0\t0\t901\t77\t\t\t1190\t0\tSold\t0\t2024-02-01\n"
        "902\t77\t2\t0\t-1\t6\t600\t600\t0\t0\t902\t77\t\t\t1790\t0\tSold\t0\t2024-02-01\n"
        "903\t77\t3\t0\t0\t0\t100\t100\t0\t0\t0\t0\t\t\t1890\t0\tXIn\t1\t2024-02-02\n",
        encoding="utf-8",
    )

    assert write_qdb_investment_transactions_to_sqlite(tmp_path, destination) == (3, 0)
    with sqlite3.connect(destination) as db:
        rows = db.execute(
            """SELECT register_key, cost_basis_amount, cash_basis_leg, cash_remainder_leg,
                      cash_transfer_leg, cash_remainder_leg_cents
               FROM investment_transactions ORDER BY register_key"""
        ).fetchall()

    assert rows == [
        (1, "-10.40", "10.40", "1.50", "0.00", 150),
        (2, "0.00", "0.00", "6.00", "0.00", 600),
        (3, None, None, None, None, None),
    ]


def test_investment_rows_do_not_join_by_account_key_ordinal(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Brokerage",
                account_type="Investing",
                date=dt.date(2024, 1, 2),
                amount=Decimal("10.00"),
                raw={"qdb_account_handle": 77, "qdb_internal_id": 123},
            )
        ],
    )
    record = bytearray(211)
    struct.pack_into("<I", record, 0, 123)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 77, 3) + record
    )
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "9001\t77\t3\t0\t0\t0\t1000\t1000\t0\t0\t0\t0\t\t\t1000\t22\tXIn\t1\t2024-01-02\n",
        encoding="utf-8",
    )

    assert write_qdb_investment_transactions_to_sqlite(tmp_path, destination) == (1, 0)
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT transaction_id FROM investment_transactions").fetchone() == (
            None,
        )


def test_investment_transfer_names_come_from_other_account_only(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                account_type="Bank",
                date=dt.date(2024, 1, 2),
                amount=Decimal("-15739.00"),
                raw={
                    "qdb_account_handle": 88,
                    "qdb_register_ref": 500,
                    "qdb_transfer_register_ref": 600,
                },
            ),
            QifTransaction(
                account="Brokerage",
                account_type="Investing",
                date=dt.date(2024, 1, 2),
                amount=Decimal("15739.00"),
                raw={
                    "qdb_account_handle": 77,
                    "qdb_internal_id": 123,
                    "qdb_register_ref": 600,
                    "qdb_transfer_register_ref": 500,
                },
            ),
            QifTransaction(
                account="Brokerage",
                account_type="Investing",
                date=dt.date(2024, 1, 3),
                amount=Decimal("100.00"),
                raw={"qdb_account_handle": 77, "qdb_register_ref": 700},
            ),
        ],
    )
    (tmp_path / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "600\t77\t3\t0\t0\t0\t1573900\t1573900\t0\t0\t500\t88\t\t\t0\t0\tXOut\t1\t2024-01-02\n"
        "700\t77\t4\t0\t0\t0\t10000\t0\t0\t0\t700\t77\t\t\t0\t0\tBoughtX\t0\t2024-01-03\n",
        encoding="utf-8",
    )

    assert write_qdb_investment_transactions_to_sqlite(tmp_path, destination) == (2, 2)
    with sqlite3.connect(destination) as db:
        names = dict(
            db.execute("SELECT qdb_register_ref, transfer_account FROM transactions").fetchall()
        )

    assert names[600] == "Checking"
    assert names[700] is None


def test_write_qdb_register_balance_periods_uses_register_amounts(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                account_type="Banking",
                date=dt.date(2024, 1, 1),
                amount=Decimal("999.00"),
                raw={"qdb_account_handle": 42},
            )
        ],
    )

    records = []
    for day, cents in ((1, 10000), (1, -2500), (3, 1000)):
        record = bytearray(211)
        struct.pack_into("<I", record, 0, len(records) + 1)
        struct.pack_into("<H", record, 4, 42)
        record[6:9] = bytes((day, 1, 124))
        struct.pack_into("<q", record, 0x24, cents)
        records.append(record)
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(records)) + b"".join(records)
    )

    assert write_qdb_register_balance_periods_to_sqlite(tmp_path, destination) == 2
    with sqlite3.connect(destination) as db:
        periods = db.execute(
            """SELECT balance_date, next_balance_date, balance_cents
               FROM banking_account_balances"""
        ).fetchall()
        metadata = dict(db.execute("SELECT key, value FROM metadata WHERE key LIKE 'balance_%'"))

    assert periods == [
        ("2024-01-01", "2024-01-03", 7500),
        ("2024-01-03", None, 8500),
    ]
    assert metadata == {
        "balance_source": "qdb-register-0xf7-with-transaction-fallback",
    }


def test_parse_qdb_financial_extract_joins_account_name(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    struct.pack_into("<I", record, 0x74, (104 << 24) | (10 << 16) | (21 << 8))
    struct.pack_into("<q", record, 0x61, 1250)
    (tmp_path / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 1) + record)

    write_catalog(tmp_path, (42, 3, "Checking X"))

    index = bytearray(211)
    struct.pack_into("<II", index, 0, 1, 42)
    (tmp_path / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 42, 1) + index
    )

    transactions = parse_qdb_financial_extract(tmp_path)

    assert transactions[0].account == "Checking X"
    assert transactions[0].account_type == "Banking"
    assert transactions[0].raw["qdb_account_handle"] == 42


def test_parse_qdb_financial_extract_resolves_category_string_slot(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    struct.pack_into("<I", record, 0x74, (104 << 24) | (10 << 16) | (21 << 8))
    struct.pack_into("<I", record, 0xA0, 9001)
    (tmp_path / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 1) + record)

    write_catalog(tmp_path, (42, 7, "Checking X"))

    index = bytearray(211)
    struct.pack_into("<II", index, 0, 1, 42)
    (tmp_path / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 42, 1) + index
    )
    (tmp_path / "qdb-string-map.tsv").write_text("9001\t=Groceries\n", encoding="utf-8")

    transactions = parse_qdb_financial_extract(tmp_path)

    assert transactions[0].category == "Groceries"
    assert transactions[0].raw["qdb_category_string_id"] == 9001


def test_parse_qdb_financial_extract_resolves_category_handle(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    (tmp_path / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 1) + record)

    write_catalog(tmp_path, (42, 3, "Checking"), (7105, 1, "Utilities"))

    index = bytearray(211)
    struct.pack_into("<I", index, 0, 1)
    struct.pack_into("<I", index, 0x4E, 7105)
    (tmp_path / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 42, 1) + index
    )

    transaction = parse_qdb_financial_extract(tmp_path)[0]

    assert transaction.category == "Utilities"
    assert transaction.raw["qdb_category_string_id"] == 7105


def test_parse_qdb_financial_extract_prefers_normalized_pending_payee(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    struct.pack_into("<I", record, 0x74, (125 << 24) | (2 << 16) | (3 << 8))
    struct.pack_into("<q", record, 0x61, -300)
    record[0x15 : 0x15 + 17] = b"ACME NORTH GARAGE"
    record[0x81 : 0x81 + 11] = b"90000000011"
    header = struct.pack("<II", 961, 1)
    (tmp_path / "qdb-type-13c.bin").write_bytes(header + record)
    (tmp_path / "qdb-type-08e.bin").write_bytes(header + record)

    payee_record = bytearray(211)
    struct.pack_into("<I", payee_record, 0x63, 48039)
    struct.pack_into("<I", payee_record, 0x67, 52847)
    (tmp_path / "qdb-type-0b7.bin").write_bytes(struct.pack("<II", 211, 1) + payee_record)

    write_catalog(tmp_path, (42, 3, "Checking"))
    index = bytearray(211)
    struct.pack_into("<II", index, 0, 1, 42)
    (tmp_path / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 42, 1) + index
    )
    (tmp_path / "qdb-string-map.tsv").write_text(
        "48039\tAcme Parking\n52847\tACME NORTH GARAGE\n", encoding="utf-8"
    )

    transaction = parse_qdb_financial_extract(tmp_path)[0]

    assert transaction.payee == "Acme Parking"
    assert transaction.downloaded_payee == "ACME NORTH GARAGE"
    assert transaction.payee_source == "QDB register displayed payee"
    assert "qdb_downloaded_payee" not in transaction.raw
    assert "qdb_payee_source" not in transaction.raw

    destination = tmp_path / "financial.sqlite"
    write_transactions(destination, [transaction])
    with sqlite3.connect(destination) as connection:
        payee_row = connection.execute(
            "SELECT payee, downloaded_payee, payee_source FROM transactions"
        ).fetchone()
        columns = {row[1] for row in connection.execute("PRAGMA table_info(transactions)")}
    assert payee_row[:3] == (
        "Acme Parking",
        "ACME NORTH GARAGE",
        "QDB register displayed payee",
    )
    assert "raw_json" not in columns


def test_parse_qdb_financial_extract_uses_native_register_memo(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    struct.pack_into("<I", record, 0x74, (125 << 24) | (2 << 16) | (3 << 8))
    struct.pack_into("<q", record, 0x61, -4321)
    record[0x15:0x1B] = b"PAYEE1"
    record[0x81 : 0x81 + 15] = b"900000000000015"
    (tmp_path / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 1) + record)

    legacy = bytearray(record)
    struct.pack_into("<I", legacy, 0, 800001)
    (tmp_path / "qdb-type-086.bin").write_bytes(struct.pack("<II", 961, 1) + legacy)
    (tmp_path / "qdb-register-memo.tsv").write_text(
        "register_ref\tmemo_ref\tmemo\tpayee\tcheck_number\taccount\tkey\n"
        "800001\t6001\tSynthetic memo text\tPAYEE1\t1234\t8\t5001\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-canonical-check-numbers.tsv").write_text(
        "account\tkey\tqdb_internal_id\tcheck_number\n8\t1\t1\t1234\n",
        encoding="utf-8",
    )

    write_catalog(tmp_path, (8, 3, "Checking"))
    index = bytearray(211)
    struct.pack_into("<II", index, 0, 1, 8)
    (tmp_path / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 8, 1) + index
    )

    transaction = parse_qdb_financial_extract(tmp_path)[0]

    assert transaction.memo == "Synthetic memo text"
    assert transaction.number == "1234"
    assert transaction.fit_id == "900000000000015"


def test_parse_qdb_financial_extract_uses_native_register_splits(tmp_path):
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)
    struct.pack_into("<I", record, 0x74, (125 << 24) | (2 << 16) | (3 << 8))
    struct.pack_into("<q", record, 0x61, 11667)
    record[0x15 : 0x15 + 14] = b"Example Mutual"
    record[0x81 : 0x81 + 15] = b"202607270000001"
    header = struct.pack("<II", 961, 1)
    (tmp_path / "qdb-type-13c.bin").write_bytes(header + record)
    legacy = bytearray(record)
    struct.pack_into("<I", legacy, 0, 800002)
    (tmp_path / "qdb-type-086.bin").write_bytes(header + legacy)
    (tmp_path / "qdb-register-splits.tsv").write_text(
        "register_ref\tsplit_index\tcategory_handle\ttransfer_handle\tmemo_ref\tamount_cents\traw_hex\taccount\tkey\n"
        "800002\t0\t7103\t42\t0\t12345\t00\t14\t5002\n"
        "800002\t1\t7104\t42\t0\t-678\t00\t14\t5002\n"
        "800002\t2\t42\t0\t0\t0\t00\t14\t5002\n",
        encoding="utf-8",
    )

    write_catalog(
        tmp_path,
        (14, 3, "Pat"),
        (7103, 0, "Pension"),
        (7104, 0, "Tax:State"),
        (42, 3, "Checking (Bank)"),
    )
    index = bytearray(211)
    struct.pack_into("<II", index, 0, 1, 14)
    (tmp_path / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 14, 1) + index
    )

    transaction = parse_qdb_financial_extract(tmp_path)[0]

    assert transaction.category == "--Split--"
    assert [(split.category, split.amount) for split in transaction.splits] == [
        ("Pension", Decimal("123.45")),
        ("Tax:State", Decimal("-6.78")),
        ("[Checking (Bank)]", Decimal("0")),
    ]

    # The transfer line's leg sits in its account and points back at the split parent,
    # which carries the register ref its split lines are keyed on.
    transaction.raw["qdb_register_ref"] = 800002
    leg = QifTransaction(
        account="Checking (Bank)",
        date=transaction.date,
        amount=Decimal("0"),
        category="[Pat]",
        raw={"qdb_register_ref": 900001, "qdb_transfer_register_ref": 800002},
    )
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [transaction, leg])
    with sqlite3.connect(destination) as db:
        link_transfers(db)
        line_links = db.execute(
            "SELECT s.line_number, leg.qdb_register_ref, leg.transfer_transaction_id = s.transaction_id "
            "FROM transaction_splits s JOIN transactions p ON p.id = s.transaction_id "
            "LEFT JOIN transactions leg ON leg.id = s.transfer_transaction_id ORDER BY 1"
        ).fetchall()
    assert line_links == [(1, None, None), (2, None, None), (3, 900001, 1)]


def test_download_links_to_the_one_fitid_register_row_in_its_account_with_its_amount(tmp_path):
    # Register rows: ref, account handle, amount, FITID from the legacy 0x086 rows.
    register = (
        (9001, 42, "-12.50", "FIT1"),
        (9002, 43, "-12.50", "FIT1"),  # same FITID and amount, other account
        (9003, 42, "-20.00", "FIT2"),
        (9004, 42, "-99.00", "FIT2"),  # same FITID and account, other amount
    )
    legacy = []
    for ref, _, _, fit_id in register:
        record = bytearray(961)
        struct.pack_into("<I", record, 0, ref)
        record[0x81 : 0x81 + len(fit_id)] = fit_id.encode()
        legacy.append(bytes(record))
    (tmp_path / "qdb-type-086.bin").write_bytes(struct.pack("<II", 961, 4) + b"".join(legacy))
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Checking", "Bank"), ("Savings", "Bank")])
    with sqlite3.connect(destination) as db:
        db.execute("UPDATE accounts SET qdb_handle = 42 WHERE name = 'Checking'")
        db.execute("UPDATE accounts SET qdb_handle = 43 WHERE name = 'Savings'")
        for ref, handle, amount, _ in register:
            db.execute(
                "INSERT INTO transactions(account_id, transaction_date, amount, qdb_register_ref) "
                "SELECT id, '2024-03-01', ?, ? FROM accounts WHERE qdb_handle = ?",
                (amount, ref, handle),
            )
    downloads = [
        QifTransaction(
            date=dt.date(2024, 3, 1),
            amount=Decimal(amount),
            fit_id=fit_id,
            raw={"qdb_internal_id": internal_id, "qdb_account_handle": 42},
        )
        for internal_id, amount, fit_id in ((1, "-12.50", "FIT1"), (2, "-20.00", "FIT2"))
    ]
    # A repeat download of FIT1 still waiting in the tab, and a deleted copy of FIT2.
    downloads += [
        QifTransaction(
            date=dt.date(2024, 3, 1),
            amount=Decimal(amount),
            fit_id=fit_id,
            raw={"qdb_internal_id": internal_id, "qdb_account_handle": 42, "review_status": status},
        )
        for internal_id, amount, fit_id, status in (
            (3, "-12.50", "FIT1", "pending"),
            (4, "-20.00", "FIT2", "deleted"),
        )
    ]

    assert write_qdb_transaction_downloads_to_sqlite(tmp_path, destination, downloads) == (4, 2)

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT qdb_internal_id, qdb_register_ref, link_method, review_status "
            "FROM transaction_downloads ORDER BY 1"
        ).fetchall() == [
            (1, 9001, "fitid_match", None),
            (2, 9003, "fitid_match", None),
            (3, None, None, "pending"),
            (4, None, None, "deleted"),
        ]


def test_parse_qdb_financial_extract_uses_fitid_register_category_and_transfer(tmp_path):
    records = []
    for internal_id, amount, fit_id, payee in (
        (1, -1250, "FITCAT", "Grocery Store"),
        (2, -5000, "FITXFER", "Transfer"),
    ):
        record = bytearray(961)
        struct.pack_into("<I", record, 0, internal_id)
        struct.pack_into("<I", record, 0x74, (125 << 24) | (2 << 16) | (3 << 8))
        struct.pack_into("<q", record, 0x61, amount)
        record[0x15 : 0x15 + len(payee)] = payee.encode()
        record[0x81 : 0x81 + len(fit_id)] = fit_id.encode()
        records.append(record)
    (tmp_path / "qdb-type-13c.bin").write_bytes(
        struct.pack("<II", 961, len(records)) + b"".join(records)
    )

    legacy_records = []
    for record, register_ref in zip(records, (9001, 9002), strict=True):
        legacy = bytearray(record)
        struct.pack_into("<I", legacy, 0, register_ref)
        legacy_records.append(legacy)
    (tmp_path / "qdb-type-086.bin").write_bytes(
        struct.pack("<II", 961, len(legacy_records)) + b"".join(legacy_records)
    )

    register_records = []
    for register_ref, amount, payee_id, category_handle in (
        (9001, -1250, 1001, 7105),
        (9002, -5000, 1002, 43),
    ):
        register = bytearray(211)
        struct.pack_into("<I", register, 0, register_ref)
        struct.pack_into("<H", register, 4, 42)
        register[6:9] = bytes((17, 8, 126))
        struct.pack_into("<q", register, 0x24, amount)
        struct.pack_into("<I", register, 0x4E, category_handle)
        struct.pack_into("<I", register, 0x63, payee_id)
        register_records.append(register)
    (tmp_path / "qdb-type-0f7.bin").write_bytes(
        struct.pack("<II", 211, len(register_records)) + b"".join(register_records)
    )

    write_catalog(tmp_path, (42, 3, "Checking"), (43, 3, "Savings"), (7105, 1, "Groceries"))

    indexes = []
    for internal_id in (1, 2):
        index = bytearray(211)
        struct.pack_into("<I", index, 0, internal_id)
        indexes.append(index)
    (tmp_path / "qdb-type-134.bin").write_bytes(
        struct.pack("<II", 211, len(indexes)) + b"".join(indexes)
    )
    (tmp_path / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, len(indexes))
        + b"".join(
            struct.pack("<II", 42, internal_id) + index
            for internal_id, index in zip((1, 2), indexes, strict=True)
        )
    )
    (tmp_path / "qdb-string-map.tsv").write_text(
        "1001\tGrocery Store\n1002\tTransfer\n", encoding="utf-8"
    )

    transactions = parse_qdb_financial_extract(tmp_path)

    assert [
        (transaction.category, transaction.raw["qdb_account_handle"])
        for transaction in transactions
    ] == [
        ("Groceries", 42),
        ("[Savings]", 42),
    ]

    destination = tmp_path / "financial.sqlite"
    write_transactions(destination, transactions)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT category, transfer_account FROM transactions ORDER BY id"
        ).fetchall() == [("Groceries", None), ("[Savings]", "Savings")]


def test_write_transactions_materializes_tags_table(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(
        destination,
        [
            QifTransaction(
                account="Checking",
                date=dt.date(2024, 1, 1),
                amount=Decimal(0),
                payee="Example Airline",
                tag="Vacation",
            )
        ],
    )

    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT tag FROM transactions").fetchone() == ("Vacation",)
        assert connection.execute("SELECT name, is_hidden, description FROM tags").fetchall() == [
            ("Vacation", 0, None)
        ]


def test_write_qdb_tag_metadata_to_sqlite(tmp_path):
    tag_rows = [
        (9001, "Example Hidden Described", 1, "Synthetic hidden tag note"),
        (9002, "Example Visible Described", 0, "Synthetic visible tag note"),
        (9003, "Example Hidden Bare", 1, None),
        (9004, "Example Visible Bare", 0, None),
    ]
    records = []
    for handle, name, is_hidden, description in tag_rows:
        record = bytearray(135)
        struct.pack_into("<I", record, 0, handle)
        record[4 : 4 + len(name)] = name.encode("ascii")
        record[0x41 : 0x41 + len(description or "")] = (description or "").encode("ascii")
        record[0x83] = is_hidden
        records.append(record)
    (tmp_path / "qdb-type-07f.bin").write_bytes(
        struct.pack("<II", 135, len(records)) + b"".join(records)
    )

    destination = tmp_path / "export.sqlite"
    names = [name for _, name, _, _ in tag_rows]
    write_transactions(destination, [], tags=names)
    assert write_qdb_tag_catalog_to_sqlite(tmp_path, destination) == 4

    with sqlite3.connect(destination) as connection:
        assert (
            connection.execute(
                "SELECT qdb_handle, name, is_hidden, description FROM tags ORDER BY qdb_handle"
            ).fetchall()
            == tag_rows
        )


def test_write_qdb_scheduled_transactions_to_sqlite(tmp_path):
    destination = tmp_path / "out.sqlite"
    write_transactions(destination, [], source_name="test")
    with sqlite3.connect(destination) as connection:
        connection.execute(
            "INSERT INTO accounts(name, qdb_handle) VALUES ('Checking', 8), ('Visa', 901), ('Loan', 902)"
        )
        connection.execute(
            "INSERT INTO categories(name, qdb_handle) VALUES ('Utilities:Internet', 7106), ('Interest', 7107)"
        )
    header = "qid\taccount\ttransfer_account\tcategory\tnext_date\tend_date\tremaining_payments\tamount_cents\tstored_amount_cents\tamount_type\tpayee\tmemo\tfrequency\tmethod\tlead_days\tremind_type"
    (tmp_path / "qdb-scheduled-transactions.tsv").write_text(
        header + "\n"
        "3\t901\t0\t7106\t2026-09-10\t\t999\t-11000\t-11000\t0\tExample ISP\tMemo\tMonthly\tPayment\t5\t1\n"
        "2\t8\t902\t0\t2026-10-02\t2029-10-02\t37\t-12345\t-12345\t1\tBank\t\tMonthly\tPayment\t7\t0\n"
        "4\t8\t0\t7106\t2026-11-10\t\t999\t125000\t125000\t0\tExample Paycheck\t\tMonthly\tPaycheck Deposit\t3\t0\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-scheduled-transaction-splits.tsv").write_text(
        "qid\tline\tcategory\ttransfer\tamount_cents\n2\t0\t902\t0\t-12341\n2\t1\t7107\t0\t-4\n",
        encoding="utf-8",
    )

    assert write_qdb_scheduled_transactions_to_sqlite(tmp_path, destination) == 3
    with sqlite3.connect(destination) as connection:
        rows = connection.execute(
            "SELECT s.qdb_qid, a.name, s.next_date, s.end_date, s.remaining_payments, s.amount, "
            "s.amount_type, s.category, s.transfer_account, s.entry_mode, s.lead_days, s.method "
            "FROM scheduled_transactions s "
            "JOIN accounts a ON a.id = s.account_id ORDER BY s.qdb_qid"
        ).fetchall()
        splits = connection.execute(
            "SELECT line_number, category, transfer_account, amount FROM scheduled_transaction_splits ORDER BY line_number"
        ).fetchall()
    assert rows == [
        (
            2,
            "Checking",
            "2026-10-02",
            "2029-10-02",
            37,
            "-123.45",
            "estimated",
            None,
            "Loan",
            "remind",
            7,
            "Payment",
        ),
        (
            3,
            "Visa",
            "2026-09-10",
            None,
            None,
            "-110.00",
            "fixed",
            "Utilities:Internet",
            None,
            "auto_enter",
            5,
            "Payment",
        ),
        (
            4,
            "Checking",
            "2026-11-10",
            None,
            None,
            "1250.00",
            "fixed",
            "Utilities:Internet",
            None,
            "remind",
            3,
            "Paycheck Deposit",
        ),
    ]
    assert splits == [(0, None, "Loan", "-123.41"), (1, "Interest", None, "-0.04")]
    with sqlite3.connect(destination) as connection:
        linked = connection.execute(
            "SELECT s.qdb_qid, c.name FROM scheduled_transactions s "
            "LEFT JOIN categories c ON c.id = s.category_id ORDER BY s.qdb_qid"
        ).fetchall()
        linked_splits = connection.execute(
            "SELECT sp.line_number, c.name FROM scheduled_transaction_splits sp "
            "LEFT JOIN categories c ON c.id = sp.category_id ORDER BY sp.line_number"
        ).fetchall()
    assert linked == [(2, None), (3, "Utilities:Internet"), (4, "Utilities:Internet")]
    assert linked_splits == [(0, None), (1, "Interest")]


@pytest.mark.parametrize("explicit", [None, "2020-05-06T07:08:09-08:00"])
def test_export_records_source_as_of(tmp_path, monkeypatch, explicit):
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(source)
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    qdf = tmp_path / "source.QDF"
    qdf.write_bytes(b"")
    modified = dt.datetime(2020, 1, 2, 3, 4, 5).astimezone()
    os.utime(qdf, (modified.timestamp(), modified.timestamp()))
    # The empty file stands in for the QDF's compound-file container; its quote stream
    # is a prefix-only .QPH, the shape Quicken writes when no prices are stored.
    monkeypatch.setattr(
        "qdf_tools.qdb_financial.read_qph_stream",
        lambda path: bytes.fromhex("04000000" + "00" * 28),
    )

    destination = tmp_path / "financial.sqlite"
    today_before = dt.date.today().isoformat()
    export_qdb_financial_to_sqlite(source, destination, qdf_path=qdf, source_as_of=explicit)

    with sqlite3.connect(destination) as db:
        metadata = dict(db.execute("SELECT key, value FROM metadata"))
    assert metadata["source_as_of"] == (explicit or modified.isoformat(timespec="seconds"))
    assert "extract_date" not in metadata
    assert metadata["export_date"] in {today_before, dt.date.today().isoformat()}


def test_investment_value_is_the_sum_of_rounded_positions(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Brokerage", None)])
    with sqlite3.connect(destination) as db:
        for security in (1, 2):
            db.execute(
                "INSERT INTO securities(id, qdb_security_ref, name) VALUES (?, ?, 'Fund')",
                (security, security),
            )
            # 1 share at 1.005 is 1.00 per position (half-even), but 2.01 summed unrounded.
            db.execute(
                "INSERT INTO investment_transactions(account_id, register_key, transaction_date, "
                "transaction_type, security_id, shares, price, investment_amount, "
                "transaction_amount, native_cash_balance) "
                "SELECT id, ?, '2024-01-02', 'Added', ?, '1', '1.005', '0', '0', '0.10' "
                "FROM accounts",
                (security, security),
            )

    write_qdb_investment_balance_periods_to_sqlite(None, destination)

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT SUM(market_value_cents) FROM investment_position_balance_periods"
        ).fetchone() == (200,)
        assert db.execute(
            "SELECT cash_balance_cents, investment_value_cents, total_value_cents "
            "FROM investment_account_balance_periods"
        ).fetchone() == (10, 200, 210)


def test_cash_only_register_rows_move_investment_cash(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Brokerage", None)])
    investment_rows = [
        # date, register key, type, amount, native cash balance after the row
        ("2024-01-02", 1, "XIn", "100", "100"),
        ("2024-01-03", 2, "XOut", "-60", "40"),
        # Same day as a cash-only +25 that the native balance already includes.
        ("2024-01-05", 3, "ReinvDiv", "0", "25"),
        # Same day as a cash-only -10 that the native balance does not include yet.
        ("2024-01-06", 4, "XIn", "10", "35"),
    ]
    cash_only_rows = [
        ("2024-01-04", "-40"),  # after the last native row before it: Quicken ends at zero
        ("2024-01-05", "25"),
        ("2024-01-06", "-10"),
    ]
    with sqlite3.connect(destination) as db:
        for date, key, transaction_type, amount, native in investment_rows:
            db.execute(
                "INSERT INTO investment_transactions(account_id, register_key, transaction_date, "
                "transaction_type, shares, price, investment_amount, transaction_amount, "
                "native_cash_balance) "
                "SELECT id, ?, ?, ?, '0', '0', ?, ?, ? FROM accounts",
                (key, date, transaction_type, amount, amount, native),
            )
        for date, amount in cash_only_rows:
            db.execute(
                "INSERT INTO transactions(account_id, transaction_date, amount, payee, memo) "
                "SELECT id, ?, ?, 'Balance Offset Tx', 'Closing Account' FROM accounts",
                (date, amount),
            )

    write_qdb_investment_balance_periods_to_sqlite(None, destination)

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT balance_date, cash_balance_cents FROM investment_account_balance_periods "
            "ORDER BY balance_date"
        ).fetchall() == [
            ("2024-01-02", 10000),
            ("2024-01-03", 4000),
            ("2024-01-04", 0),
            ("2024-01-05", 2500),
            ("2024-01-06", 2500),
        ]


def test_native_is_cash_flag_decides_whether_a_bought_x_moves_cash(tmp_path):
    # BoughtX is security-only by type, and the extraction's is_cash flag overrides that.
    # The flag shows only through the same-day inference: a cash-only row is added when the
    # day's investment deltas alone reach the native balance.
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "4002\t7\t2\t0\t0\t0\t-5000\t-5000\t0\t0\t0\t0\t\t\t5000\t19\tBoughtX\t1\t2024-01-03\n"
        "4003\t7\t3\t0\t0\t0\t-3000\t-3000\t0\t0\t0\t0\t\t\t4000\t19\tBoughtX\t0\t2024-01-04\n",
        encoding="utf-8",
    )
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Brokerage", None)])
    with sqlite3.connect(destination) as db:
        db.execute("UPDATE accounts SET qdb_handle = 7")
        for key, date, transaction_type, amount, native in (
            (1, "2024-01-02", "XIn", "100", "100"),
            (2, "2024-01-03", "BoughtX", "-50", "50"),  # is_cash 1: 100 - 50 reaches 50
            (3, "2024-01-04", "BoughtX", "-30", "40"),  # is_cash 0: 40 + 0 reaches 40
        ):
            db.execute(
                "INSERT INTO investment_transactions(account_id, register_key, transaction_date, "
                "transaction_type, shares, price, investment_amount, transaction_amount, "
                "native_cash_balance) "
                "SELECT id, ?, ?, ?, '0', '0', ?, ?, ? FROM accounts",
                (key, date, transaction_type, amount, amount, native),
            )
        for date, amount in (("2024-01-03", "-10"), ("2024-01-04", "-5")):
            db.execute(
                "INSERT INTO transactions(account_id, transaction_date, amount, payee, memo) "
                "SELECT id, ?, ?, 'Balance Offset Tx', 'Closing Account' FROM accounts",
                (date, amount),
            )

    write_qdb_investment_balance_periods_to_sqlite(source, destination)

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT balance_date, cash_balance_cents FROM investment_account_balance_periods "
            "ORDER BY balance_date"
        ).fetchall() == [
            ("2024-01-02", 10000),
            ("2024-01-03", 4000),  # native 50 plus the -10 it does not include yet
            ("2024-01-04", 3500),  # native 40 plus the -5 it does not include yet
        ]


def test_espp_shares_follow_splits_of_linked_underlying(tmp_path):
    source = tmp_path / "extract"
    source.mkdir()
    records = []
    # ref 1 underlying stock, ref 2 ESPP linked to it, ref 3 same-ticker stock not linked.
    for ref, underlying in ((1, 0), (2, 1), (3, 0)):
        record = bytearray(390)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<H", record, 0x109, underlying)
        records.append(bytes(record))
    (source / "qdb-type-0f2.bin").write_bytes(
        struct.pack("<II", 390, len(records)) + b"".join(records)
    )
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Brokerage", None)])
    with sqlite3.connect(destination) as db:
        for ref, security_type in ((1, "Stock"), (2, "ESPP"), (3, "Stock")):
            db.execute(
                "INSERT INTO securities(id, qdb_security_ref, name, security_type) "
                "VALUES (?, ?, 'Fund', ?)",
                (ref, ref, security_type),
            )
        for key, date, transaction_type, security, shares in (
            (1, "2024-01-02", "Bought", 2, "50"),
            (2, "2024-01-02", "Bought", 3, "10"),
            (3, "2024-02-01", "StkSplit", 1, "2"),
            (4, "2024-03-01", "Sold", 2, "-100"),
        ):
            db.execute(
                "INSERT INTO investment_transactions(account_id, register_key, transaction_date, "
                "transaction_type, security_id, shares, price, investment_amount, "
                "transaction_amount, native_cash_balance) "
                "SELECT id, ?, ?, ?, ?, ?, '0', '0', '0', '0' FROM accounts",
                (key, date, transaction_type, security, shares),
            )

    write_qdb_investment_balance_periods_to_sqlite(source, destination)

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT balance_date, security_id, shares FROM investment_position_balance_periods "
            "WHERE security_id IN (2, 3) ORDER BY balance_date, security_id"
        ).fetchall() == [
            ("2024-01-02", 2, "50.00000000"),
            ("2024-01-02", 3, "10.00000000"),
            ("2024-02-01", 2, "100.00000000"),
            ("2024-02-01", 3, "10.00000000"),
            ("2024-03-01", 3, "10.00000000"),
        ]  # the sold-out ESPP position has no row; without the link it would be -50


def _option_export(tmp_path, *, second_grant=False, rows=None):
    """Underlying stock (ref 3) with an option security (ref 4) linked to it; returns the export."""
    source = tmp_path / "extract"
    source.mkdir()
    records = []
    for ref, underlying in ((3, 0), (4, 3)):
        record = bytearray(390)
        struct.pack_into("<I", record, 0, ref)
        struct.pack_into("<H", record, 0x109, underlying)
        records.append(bytes(record))
    (source / "qdb-type-0f2.bin").write_bytes(
        struct.pack("<II", 390, len(records)) + b"".join(records)
    )
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Brokerage", None)])
    # (date, action, security, shares, own register ref, grant it links to)
    rows = rows or [
        ("2023-01-01", "Grant", 4, "0", 10, None),
        ("2023-06-01", "Vest", 4, "60", 11, 10),
        ("2024-01-02", "Exercise", 4, "-10", 12, 10),
        ("2024-06-01", "StkSplit", 3, "2", 13, None),
        ("2026-01-01", "Expire", 4, "0", 14, 10),  # Quicken stores no shares on an Expire
    ]
    if second_grant:
        rows += [
            ("2023-03-01", "Grant", 4, "0", 20, None),
            ("2023-09-01", "Vest", 4, "40", 21, 20),
        ]
    with sqlite3.connect(destination) as db:
        for ref, security_type in ((3, "Stock"), (4, "Emp. Stock Opt.")):
            db.execute(
                "INSERT INTO securities(id, qdb_security_ref, name, security_type) "
                "VALUES (?, ?, 'Option', ?)",
                (ref, ref, security_type),
            )
        # A quote makes a zero position show as a row.
        db.execute("INSERT INTO security_prices VALUES (4, '2023-01-01', '5', NULL, NULL, NULL)")
        for key, (day, action, security, shares, own_ref, grant_ref) in enumerate(rows, start=1):
            db.execute(
                "INSERT INTO transactions(id, account_id, transaction_date, amount, "
                "qdb_register_ref) SELECT ?, id, ?, '0', ? FROM accounts",
                (key, day, own_ref),
            )
            db.execute(
                "INSERT INTO investment_transactions(account_id, transaction_id, register_key, "
                "transaction_date, transaction_type, security_id, shares, price, "
                "investment_amount, transaction_amount, native_cash_balance, grant_ref) "
                "SELECT id, ?, ?, ?, ?, ?, ?, '0', '0', '0', '0', ? FROM accounts",
                (key, key, day, action, security, shares, grant_ref),
            )
    write_qdb_investment_balance_periods_to_sqlite(source, destination)
    return destination


def _option_positions(destination):
    with sqlite3.connect(destination) as db:
        return db.execute(
            "SELECT balance_date, shares FROM investment_position_balance_periods "
            "WHERE security_id = 4 ORDER BY balance_date"
        ).fetchall()


def test_option_grants_replay_exercise_split_and_expire(tmp_path):
    # Summing shares would leave 50 options past the expiry (and 50, not 100, after the split).
    assert _option_positions(_option_export(tmp_path, second_grant=False)) == [
        ("2023-01-01", "0.00000000"),
        ("2023-06-01", "60.00000000"),
        ("2024-01-02", "50.00000000"),
        ("2024-06-01", "100.00000000"),
        ("2026-01-01", "0.00000000"),
    ]


def test_option_split_between_grant_and_first_vest_scales_the_vest(tmp_path):
    rows = [
        ("2023-01-01", "Grant", 4, "0", 10, None),
        ("2023-03-01", "StkSplit", 3, "2", 11, None),
        ("2023-06-01", "Vest", 4, "60", 12, 10),
    ]
    assert _option_positions(_option_export(tmp_path, rows=rows)) == [
        ("2023-01-01", "0.00000000"),
        ("2023-03-01", "0.00000000"),
        ("2023-06-01", "120.00000000"),
    ]


def test_option_expire_zeroes_only_its_own_grant(tmp_path):
    assert _option_positions(_option_export(tmp_path, second_grant=True)) == [
        ("2023-01-01", "0.00000000"),
        ("2023-03-01", "0.00000000"),
        ("2023-06-01", "60.00000000"),
        ("2023-09-01", "100.00000000"),
        ("2024-01-02", "90.00000000"),
        ("2024-06-01", "180.00000000"),  # both grants predate the split
        ("2026-01-01", "80.00000000"),  # the second grant keeps its options
    ]


def test_investment_leg_links_to_split_parent_named_only_by_sidecar(tmp_path, monkeypatch):
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 0))
    write_catalog(source)
    (source / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    rows = [
        QifTransaction(
            account="Checking",
            account_type="Bank",
            date=dt.date(2024, 1, 2),
            amount=Decimal("-100.00"),
            category="--Split--",
            splits=[
                QifSplit(category="[Brokerage]", amount=Decimal("-40.00")),
                QifSplit(category="Food", amount=Decimal("-60.00")),
            ],
            raw={"qdb_account_handle": 88, "qdb_register_ref": 500},
        ),
        # The investment leg carries no category; only the sidecar names Checking.
        QifTransaction(
            account="Brokerage",
            account_type="Investing",
            date=dt.date(2024, 1, 2),
            amount=Decimal("40.00"),
            raw={
                "qdb_account_handle": 77,
                "qdb_internal_id": 123,
                "qdb_register_ref": 600,
                "qdb_transfer_register_ref": 500,
            },
        ),
    ]
    # Register decoding has its own tests above; stubbing it here keeps this test on the
    # investment-sidecar linking step without hand-building 0xf7 split records.
    monkeypatch.setattr(
        "qdf_tools.qdb_financial.parse_qdb_register_transactions", lambda directory: rows
    )
    (source / "qdb-investment-transactions.tsv").write_text(
        "register_ref\taccount\tkey\tsecurity_ref\tshares\tprice\tinvestment_amount\t"
        "transaction_amount\tbackfill_pair\tis_backfill_cash\ttransfer_qid\t"
        "xfer_account\tstart_location\tdestination_location\tnative_cash_balance\t"
        "inv_txn_type\tinv_txn_type_name\tis_cash\ttransaction_date\n"
        "600\t77\t3\t0\t0\t0\t4000\t4000\t0\t0\t500\t88\t\t\t0\t0\tXIn\t1\t2024-01-02\n",
        encoding="utf-8",
    )

    destination = tmp_path / "financial.sqlite"
    export_qdb_financial_to_sqlite(source, destination)

    with sqlite3.connect(destination) as db:
        leg = db.execute(
            "SELECT t.transfer_account, o.qdb_register_ref FROM transactions t "
            "JOIN transactions o ON o.id = t.transfer_transaction_id "
            "WHERE t.qdb_register_ref = 600"
        ).fetchall()
        line = db.execute(
            "SELECT s.line_number, leg.qdb_register_ref FROM transaction_splits s "
            "JOIN transactions leg ON leg.id = s.transfer_transaction_id"
        ).fetchall()

    assert leg == [("Checking", 500)]
    assert line == [(1, 600)]


@pytest.mark.parametrize(
    ("amount_type", "remind_type", "error"),
    [("0", "2", "unknown remind type 2"), ("6", "0", "unknown amount type 6")],
)
def test_scheduled_transactions_reject_unknown_codes(tmp_path, amount_type, remind_type, error):
    destination = tmp_path / "out.sqlite"
    write_transactions(destination, [])
    (tmp_path / "qdb-scheduled-transactions.tsv").write_text(
        "qid\taccount\ttransfer_account\tcategory\tnext_date\tend_date\tremaining_payments\t"
        "amount_cents\tstored_amount_cents\tamount_type\tpayee\tmemo\tfrequency\tmethod\t"
        "lead_days\tremind_type\n"
        f"1\t0\t0\t0\t2026-09-10\t\t999\t-100\t-100\t{amount_type}\tPayee\t\tMonthly\tPayment\t3\t"
        f"{remind_type}\n",
        encoding="utf-8",
    )
    (tmp_path / "qdb-scheduled-transaction-splits.tsv").write_text(
        "qid\tline\tcategory\ttransfer\tamount_cents\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match=error):
        write_qdb_scheduled_transactions_to_sqlite(tmp_path, destination)


def test_scheduled_transactions_name_amount_types_3_to_5(tmp_path):
    destination = tmp_path / "out.sqlite"
    write_transactions(destination, [])
    rows = "".join(
        f"{code}\t0\t0\t0\t2026-09-10\t\t999\t-100\t-100\t{code}\tPayee\t\tMonthly\tPayment\t3\t0\n"
        for code in (3, 4, 5)
    )
    (tmp_path / "qdb-scheduled-transactions.tsv").write_text(
        "qid\taccount\ttransfer_account\tcategory\tnext_date\tend_date\tremaining_payments\t"
        "amount_cents\tstored_amount_cents\tamount_type\tpayee\tmemo\tfrequency\tmethod\t"
        "lead_days\tremind_type\n" + rows,
        encoding="utf-8",
    )
    (tmp_path / "qdb-scheduled-transaction-splits.tsv").write_text(
        "qid\tline\tcategory\ttransfer\tamount_cents\n", encoding="utf-8"
    )

    assert write_qdb_scheduled_transactions_to_sqlite(tmp_path, destination) == 3
    with sqlite3.connect(destination) as db:
        types = db.execute(
            "SELECT amount_type FROM scheduled_transactions ORDER BY qdb_qid"
        ).fetchall()
    assert types == [("invalid",), ("prior_year",), ("stored",)]


def _unknown_account_type_status(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [])
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\tis_hidden_in_bar\tis_hidden_in_list\n"
        "7\t9\t0\t0\t0\t0\t0\n",
        encoding="utf-8",
    )
    return destination


def test_unknown_native_account_type_fails_for_a_register_account(tmp_path):
    destination = _unknown_account_type_status(tmp_path)
    with sqlite3.connect(destination) as db:
        db.execute("INSERT INTO accounts(name, qdb_handle) VALUES ('Example Account', 7)")

    with pytest.raises(ValueError, match="unknown account type 9 for handle 7"):
        write_qdb_account_status_to_sqlite(tmp_path, destination)


def test_unknown_native_account_type_fails_for_a_catalog_account(tmp_path):
    destination = _unknown_account_type_status(tmp_path)
    write_catalog(tmp_path, (7, 3, "Example Account"))

    with pytest.raises(ValueError, match="unknown account type 9 for handle 7"):
        write_qdb_account_status_to_sqlite(tmp_path, destination)


@pytest.mark.parametrize(
    "catalog",
    [
        pytest.param((), id="not-in-catalog"),
        pytest.param(((7, 3, "Tax Impact of 401(k) Accounts"),), id="internal"),
    ],
)
def test_unknown_native_account_type_is_skipped_for_unexported_accounts(tmp_path, catalog):
    destination = _unknown_account_type_status(tmp_path)
    write_catalog(tmp_path, *catalog)

    assert (
        write_qdb_account_status_to_sqlite(
            tmp_path, destination, exclude_names=QDB_INTERNAL_ACCOUNT_NAMES
        )
        == 0
    )
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT COUNT(*) FROM accounts").fetchone() == (0,)


def test_undated_download_in_an_internal_account_does_not_fail_the_export(tmp_path):
    source = tmp_path / "extract"
    source.mkdir()
    (source / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 0))  # no paychecks
    record = bytearray(961)
    struct.pack_into("<I", record, 0, 1)  # internal id 1, no valid date word
    struct.pack_into("<q", record, 0x61, 1250)
    (source / "qdb-type-13c.bin").write_bytes(struct.pack("<II", 961, 1) + record)
    write_catalog(source, (42, 3, "Tax Impact of 401(k) Accounts"))
    index = bytearray(211)
    struct.pack_into("<II", index, 0, 1, 42)
    (source / "qdb-type-134.bin").write_bytes(struct.pack("<II", 211, 1) + index)
    (source / "qdb-account-map-134.bin").write_bytes(
        struct.pack("<4sIII", b"QATM", 1, 211, 1) + struct.pack("<II", 42, 1) + index
    )

    destination = tmp_path / "financial.sqlite"
    export_qdb_financial_to_sqlite(source, destination)
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT COUNT(*) FROM transaction_downloads").fetchone() == (0,)


def test_same_day_quote_beats_transaction_price(tmp_path):
    destination = tmp_path / "export.sqlite"
    write_transactions(destination, [], accounts=[("Brokerage", None)])
    with sqlite3.connect(destination) as db:
        db.execute("INSERT INTO securities(id, qdb_security_ref, name) VALUES (1, 1, 'Fund')")
        db.execute(
            "INSERT INTO security_prices(security_id, price_date, price) "
            "VALUES (1, '2024-01-31', '10.00')"
        )
        for key, date, shares, price in (
            (1, "2024-01-02", "100", "9.50"),
            (2, "2024-01-31", "1", "9.99"),  # month-end reinvestment priced off the close
            (3, "2024-02-05", "1", "10.20"),  # later trade: newer than the quote
        ):
            db.execute(
                "INSERT INTO investment_transactions(account_id, register_key, transaction_date, "
                "transaction_type, security_id, shares, price, investment_amount, "
                "transaction_amount, native_cash_balance) "
                "SELECT id, ?, ?, 'ReinvDiv', 1, ?, ?, '0', '0', '0' FROM accounts",
                (key, date, shares, price),
            )

    write_qdb_investment_balance_periods_to_sqlite(None, destination)

    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT balance_date, price FROM investment_position_balance_periods "
            "ORDER BY balance_date"
        ).fetchall() == [
            ("2024-01-02", "9.50000000"),
            ("2024-01-31", "10.00000000"),
            ("2024-02-05", "10.20000000"),
        ]


def test_account_description(tmp_path):
    destination = _account_status_export(tmp_path, 3, 0, "\t0\t0\t0")
    status = tmp_path / "qdb-account-status.tsv"
    header, row = status.read_text(encoding="utf-8").splitlines()
    status.write_text(f"{header}\tdescription\n{row}\tEveryday spending card\n", encoding="utf-8")

    assert write_qdb_account_status_to_sqlite(tmp_path, destination) == 1
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT description FROM accounts").fetchone() == (
            "Everyday spending card",
        )
