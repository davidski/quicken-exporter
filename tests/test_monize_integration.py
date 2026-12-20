import gzip
import importlib.util
import sqlite3
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest

FOLDER = Path(__file__).parents[1] / "integrations" / "monize"


def load(name):
    spec = importlib.util.spec_from_file_location(name, FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


quicken_to_monize = load("quicken_to_monize")
compare_balances = load("compare_balances")

SCHEMA = """
create table metadata (key, value);
create table accounts (id, name, account_type, account_subtype, is_hidden, is_closed,
  record_qid, qdb_handle, last_statement_date);
create table account_reconciliations (account_id, last_cleared_date);
create table categories (id, name, parent_id, depth, group_name, qdb_handle);
create table tags (id, name, qdb_handle, is_hidden);
create table securities (id, name, symbol, security_type, qdb_security_ref);
create table security_prices (security_id, price_date, price);
create table transactions (id, account_id, transaction_date, amount, payee, memo, number,
  category_id, tag_id, transfer_account_id, transfer_transaction_id, cleared, qdb_register_ref,
  amount_cents integer generated always as (cast(round(cast(amount as real) * 100) as integer)));
create table transaction_splits (id, transaction_id, line_number, category_id, transfer_account_id,
  transfer_transaction_id, memo, tag_id, amount);
create table investment_transactions (id, account_id, transaction_id, transaction_date,
  transaction_type, security_id, shares, price, investment_amount, cash_transfer_leg);
create table scheduled_transactions (id, account_id, next_date, end_date, amount, amount_type,
  payee, memo, category_id, transfer_account_id, frequency, method, entry_mode, qdb_qid);
create table scheduled_transaction_splits (scheduled_transaction_id, line_number, category_id,
  transfer_account_id, amount);
create table investment_account_balance_periods (account_id, balance_date, next_balance_date,
  cash_balance);
create table investment_position_balance_periods (account_id, security_id, balance_date,
  next_balance_date, shares);
"""

# Every table's id columns, so a test can renumber the SQLite ids without touching Quicken's.
ID_COLUMNS = {
    "accounts": ["id"],
    "account_reconciliations": ["account_id"],
    "categories": ["id", "parent_id"],
    "tags": ["id"],
    "securities": ["id"],
    "security_prices": ["security_id"],
    "transactions": [
        "id",
        "account_id",
        "category_id",
        "tag_id",
        "transfer_account_id",
        "transfer_transaction_id",
    ],
    "transaction_splits": [
        "id",
        "transaction_id",
        "category_id",
        "transfer_account_id",
        "transfer_transaction_id",
        "tag_id",
    ],
    "investment_transactions": ["id", "account_id", "transaction_id", "security_id"],
    "scheduled_transactions": ["id", "account_id", "category_id", "transfer_account_id"],
    "scheduled_transaction_splits": [
        "scheduled_transaction_id",
        "category_id",
        "transfer_account_id",
    ],
    "investment_account_balance_periods": ["account_id"],
    "investment_position_balance_periods": ["account_id", "security_id"],
}


def insert(db, table, rows):
    for row in rows:
        cols = ", ".join(row)
        db.execute(
            f"insert into {table} ({cols}) values ({', '.join('?' * len(row))})", list(row.values())
        )


def build(path=":memory:"):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.executemany(
        "insert into metadata values (?, ?)",
        [("export_date", "2026-01-01"), ("source_name", "example.qdf")],
    )
    insert(
        db,
        "accounts",
        [
            dict(id=1, name="Checking", account_type="Banking", record_qid=101, qdb_handle=11),
            dict(id=2, name="Card", account_type="Credit Card", record_qid=102, qdb_handle=12),
            dict(
                id=3,
                name="Brokerage",
                account_type="Investing",
                account_subtype="Brokerage",
                record_qid=103,
                qdb_handle=13,
            ),
            dict(
                id=4,
                name="Old Savings",
                account_type="Banking",
                account_subtype="Savings",
                is_closed=1,
                record_qid=104,
                qdb_handle=14,
            ),
            dict(id=5, name="Cottage", account_type="House", record_qid=105, qdb_handle=15),
        ],
    )
    insert(db, "account_reconciliations", [dict(account_id=1, last_cleared_date="2020-01-31")])
    insert(
        db,
        "categories",
        [
            dict(id=10, name="Salary", depth=0, group_name="Personal Income", qdb_handle=21),
            dict(id=11, name="Food", depth=0, group_name="Expenses", qdb_handle=22),
            dict(
                id=12,
                name="Food:Groceries",
                parent_id=11,
                depth=1,
                group_name="Expenses",
                qdb_handle=23,
            ),
            dict(id=13, name="Dividends", depth=0, group_name="Personal Income", qdb_handle=24),
        ],
    )
    insert(db, "tags", [dict(id=1, name="household", qdb_handle=31, is_hidden=0)])
    insert(
        db,
        "securities",
        [
            dict(
                id=7,
                name="Example Fund",
                symbol="EXF",
                security_type="Mutual Fund",
                qdb_security_ref=701,
            ),
            dict(
                id=8, name="Sample Corp", symbol="SMPL", security_type="Stock", qdb_security_ref=702
            ),
        ],
    )
    insert(
        db,
        "security_prices",
        [
            dict(security_id=7, price_date="2020-01-31", price="10.50000000"),
            dict(security_id=7, price_date="2020-03-01", price="5.50000000"),
        ],
    )

    def txn(id, account, date, amount, ref, **kw):
        return dict(
            id=id,
            account_id=account,
            transaction_date=date,
            amount=amount,
            qdb_register_ref=ref,
            **kw,
        )

    insert(
        db,
        "transactions",
        [
            txn(
                100,
                1,
                "2019-12-31",
                "1000.00",
                9001,
                payee="Opening Balance",
                transfer_account_id=1,
                cleared="R",
            ),
            txn(
                101,
                1,
                "2020-01-02",
                "-120.00",
                9002,
                payee="Card payment",
                transfer_account_id=2,
                transfer_transaction_id=102,
            ),
            txn(
                102,
                2,
                "2020-01-02",
                "120.00",
                9003,
                payee="Payment",
                transfer_account_id=1,
                transfer_transaction_id=101,
            ),
            txn(103, 1, "2020-01-15", "900.00", 9004, payee="Employer"),  # split paycheck
            txn(
                104,
                3,
                "2020-01-15",
                "100.00",
                9005,
                payee="Employer",
                transfer_account_id=1,
                transfer_transaction_id=103,
            ),
            txn(
                105,
                1,
                "2020-01-20",
                "-45.50",
                9006,
                payee="Corner Market",
                memo="weekly",
                number="1001",
                category_id=12,
                tag_id=1,
                cleared="c",
            ),
            txn(106, 3, "2020-02-01", "-100.00", 9007),  # Bought
            txn(
                107,
                3,
                "2020-02-10",
                "50.00",
                9008,
                transfer_account_id=1,
                transfer_transaction_id=108,
            ),  # BoughtX transfer in
            txn(
                108,
                1,
                "2020-02-10",
                "-50.00",
                9009,
                payee="Move to brokerage",
                transfer_account_id=3,
                transfer_transaction_id=107,
            ),
            txn(109, 3, "2020-03-01", "0.00", 9010),  # StkSplit 2:1
            txn(110, 3, "2020-03-15", "9.00", 9011),  # ReinvDiv
            txn(111, 3, "2020-03-20", "4.00", 9012, category_id=13),  # Div
            txn(112, 3, "2020-04-01", "35.00", 9013),  # Sold
            txn(113, 3, "2020-04-10", "0.00", 9014),  # Added
            txn(114, 3, "2020-05-01", "0.00", 9015),  # Removed
            txn(115, 3, "2020-06-01", "-11.00", 9016),  # SoldX with no partner row
            txn(116, 5, "2020-01-10", "200000.00", 9017, payee="Purchase"),
            txn(117, 4, "2020-01-01", "100.00", 9018, transfer_account_id=4),  # opening balance
            txn(
                118, 1, "2020-07-01", "-10.00", 9019, payee="Orphan transfer", transfer_account_id=2
            ),
            txn(119, 1, "2020-07-02", "-5.00", 9020, cleared="R"),
        ],
    )
    insert(
        db,
        "transaction_splits",
        [
            dict(
                id=1,
                transaction_id=103,
                line_number=0,
                category_id=10,
                amount="1000.00",
                memo="Salary",
                tag_id=1,
            ),
            dict(
                id=2,
                transaction_id=103,
                line_number=1,
                transfer_account_id=3,
                transfer_transaction_id=104,
                amount="-100.00",
            ),
        ],
    )

    def inv(id, txn_id, date, kind, sec, shares, price, ia, leg="0.00"):
        return dict(
            id=id,
            account_id=3,
            transaction_id=txn_id,
            transaction_date=date,
            transaction_type=kind,
            security_id=sec,
            shares=shares,
            price=price,
            investment_amount=ia,
            cash_transfer_leg=leg,
        )

    insert(
        db,
        "investment_transactions",
        [
            inv(1, 104, "2020-01-15", "XIn", None, "0", "0", "100.00", "100.00"),
            inv(2, 106, "2020-02-01", "Bought", 7, "10", "10", "-100.00"),
            inv(3, 107, "2020-02-10", "BoughtX", 7, "5", "10", "-50.00", "50.00"),
            inv(4, 109, "2020-03-01", "StkSplit", 7, "2", "0", "0.00"),
            inv(5, 110, "2020-03-15", "ReinvDiv", 7, "1.5", "6", "9.00"),
            inv(6, 111, "2020-03-20", "Div", 7, "0", "0", "4.00"),
            inv(7, 112, "2020-04-01", "Sold", 7, "-3", "12", "35.00"),
            inv(8, 113, "2020-04-10", "Added", 8, "4", "0", "0.00"),
            inv(9, 114, "2020-05-01", "Removed", 8, "-1", "0", "0.00"),
            inv(10, 115, "2020-06-01", "SoldX", 7, "-1", "11", "11.00", "-11.00"),
        ],
    )
    insert(
        db,
        "scheduled_transactions",
        [
            dict(
                id=1,
                account_id=1,
                next_date="2021-01-01",
                amount="-75.00",
                amount_type="fixed",
                payee="Power Co",
                category_id=12,
                frequency="Monthly",
                method="Payment",
                entry_mode="remind",
                qdb_qid=301,
            ),
            dict(
                id=2,
                account_id=1,
                next_date="2021-02-01",
                amount="-30.00",
                amount_type="fixed",
                payee="Tax Office",
                frequency="Estimated Tax",
                method="Payment",
                entry_mode="remind",
                qdb_qid=302,
            ),
        ],
    )
    # What the exporter would hold: cash 100 - 100 + 4 + 35 (the X rows net to nothing); EXF
    # 10 + 5 = 15, doubled to 30, + 1.5 - 3 - 1 = 27.5; SMPL 4 - 1.
    insert(
        db,
        "investment_account_balance_periods",
        [dict(account_id=3, balance_date="2020-06-01", cash_balance="39.00")],
    )
    insert(
        db,
        "investment_position_balance_periods",
        [
            dict(account_id=3, security_id=7, balance_date="2020-06-01", shares="27.50000000"),
            dict(account_id=3, security_id=8, balance_date="2020-05-01", shares="3.00000000"),
        ],
    )
    db.commit()
    return db


def renumber(db):
    """Reverse every SQLite id, as a later export of the same Quicken file may."""
    for table, cols in ID_COLUMNS.items():
        for col in cols:
            db.execute(f"update {table} set {col} = 100000 - {col} where {col} is not null")
    return db


def ids(xml):
    """Return every id in the document, by element."""
    root = ET.fromstring(xml)
    return sorted((e.tag, e.get("id")) for e in root.iter() if e.get("id") is not None)


def test_balances_and_holdings_match_the_export():
    xml, warn = quicken_to_monize.convert(build())
    assert compare_balances.compare(build(), xml.encode()) == []
    balances, holdings = compare_balances.from_file(xml.encode())
    assert balances["Checking"] == Fraction("1669.50")
    assert balances["Brokerage (Brokerage)"] == 39
    assert balances["Old Savings"] == 100 and balances["Cottage"] == 200000
    assert holdings == {
        ("Brokerage", "Example Fund"): Fraction("27.5"),
        ("Brokerage", "Sample Corp"): 3,
    }
    assert dict(warn) == {
        "transfer without a matching row (one split)": 1,
        "scheduled transaction skipped (frequency or account not representable)": 1,
        "SoldX with no transfer account (cash in Untracked Transfers)": 1,
        "uncategorized row (one split, uncategorized in Monize)": 2,
    }


def test_ids_are_stable_across_exports():
    first, _ = quicken_to_monize.convert(build())
    again, _ = quicken_to_monize.convert(build())
    renumbered, _ = quicken_to_monize.convert(renumber(build()))
    assert first == again == renumbered
    got = {i for _, i in ids(first)}
    assert {
        "A000101",
        "A000103B",
        "A000103S701",
        "AC23",
        "G31",
        "E701",
        "SCH000301",
        "T0000009002",
    } <= got
    assert "T0000009008" in got and "T0000009008x" in got  # the BoughtX transfer and its trade


def test_new_rows_leave_existing_ids_alone():
    db = build()
    before = {i for _, i in ids(quicken_to_monize.convert(db)[0])}
    insert(
        db,
        "transactions",
        [
            dict(
                id=1,
                account_id=1,
                transaction_date="2019-01-01",
                amount="-1.00",
                qdb_register_ref=1,
            )
        ],
    )
    after = {i for _, i in ids(quicken_to_monize.convert(db)[0])}
    assert after - before == {"T0000000001"} and before <= after


def test_file_obeys_what_monize_requires():
    xml, _ = quicken_to_monize.convert(build(), "00000000-0000-4000-8000-000000000000")
    root = ET.fromstring(xml)
    known = {a.get("id") for a in root.iterfind("ACCOUNTS/ACCOUNT")}
    assert len(known) == len(list(root.iterfind("ACCOUNTS/ACCOUNT")))
    pairs = {p.get("key"): p.get("value") for p in root.iterfind("KEYVALUEPAIRS/PAIR")}
    assert pairs == {"kmm-baseCurrency": "USD", "kmm-id": "{00000000-0000-4000-8000-000000000000}"}
    transactions = root.findall("TRANSACTIONS/TRANSACTION")
    balanced = [
        t
        for t in transactions
        if len(t.findall("SPLITS/SPLIT")) > 1
        and not any(s.get("action") for s in t.iterfind("SPLITS/SPLIT"))
    ]
    assert transactions and balanced, "the invariants below would check nothing"
    for t in transactions:
        splits = t.findall("SPLITS/SPLIT")
        for s in splits:
            assert s.get("account") in known and not s.get("account").startswith("AStd::")
            assert Fraction(s.get("value")) * Fraction(s.get("shares")) >= 0
        if len(splits) > 1 and not any(s.get("action") for s in splits):
            assert sum(Fraction(s.get("value")) for s in splits) == 0
    # Monize pairs a brokerage cash account with its investment account by name.
    names = {a.get("name"): a.get("type") for a in root.iterfind("ACCOUNTS/ACCOUNT")}
    assert names["Brokerage"] == "7" and names["Brokerage (Brokerage)"] == "1"
    # The split paycheck is one transaction holding both accounts' splits.
    paycheck = root.find("TRANSACTIONS/TRANSACTION[@id='T0000009004']")
    assert sorted(Fraction(s.get("shares")) for s in paycheck.iterfind("SPLITS/SPLIT")) == [
        -1000,
        100,
        900,
    ]
    # Reconcile state: a reconciled row gets the first statement date that covers it.
    opening = root.find("TRANSACTIONS/TRANSACTION[@id='T0000009001']/SPLITS/SPLIT")
    assert (opening.get("reconcileflag"), opening.get("reconciledate")) == ("2", "2020-01-31")


def test_command_line_writes_gzip_for_kmy(tmp_path, monkeypatch):
    source = tmp_path / "quicken.sqlite"
    build(source).close()
    out = tmp_path / "out.kmy"
    monkeypatch.setattr(sys, "argv", ["quicken_to_monize.py", str(source), str(out)])
    quicken_to_monize.main()
    assert gzip.decompress(out.read_bytes()).startswith(b"<?xml")
    assert compare_balances.compare(build(), out.read_bytes()) == []


def build_quirks():
    """build() plus one invented case for each Quicken quirk the converter matches up."""
    db = build()
    insert(
        db,
        "accounts",
        [
            dict(id=6, name="Mortgage", account_type="Loan", record_qid=106, qdb_handle=16),
            dict(id=7, name="Plan", account_type="Investing", record_qid=107, qdb_handle=17),
            dict(id=8, name="Stock Plan", account_type="Investing", record_qid=108, qdb_handle=18),
        ],
    )
    insert(
        db,
        "securities",
        [
            dict(id=9, name="Sample Corp ESPP", symbol="SMPL", security_type="Stock",
                 qdb_security_ref=703),
            dict(id=10, name="Example Money Fund", symbol="EXMXX", security_type="Mutual Fund",
                 qdb_security_ref=704),
        ],
    )  # fmt: skip

    def txn(id, account, date, amount, ref, **kw):
        return dict(id=id, account_id=account, transaction_date=date, amount=amount,
                    qdb_register_ref=ref, **kw)  # fmt: skip

    insert(
        db,
        "transactions",
        [
            # One loan row for two split lines to the loan (principal and extra principal).
            txn(200, 1, "2020-08-01", "-1500.00", 9100, payee="Loan payment"),
            txn(201, 6, "2020-08-01", "1200.00", 9101, transfer_account_id=1,
                transfer_transaction_id=200),
            # A paycheck line to the plan, whose deposit names the paycheck's account only.
            txn(202, 1, "2020-08-05", "800.00", 9102, payee="Employer"),
            txn(203, 7, "2020-08-05", "200.00", 9103, transfer_account_id=1),
            # A linked transfer whose legs are dated three days apart.
            txn(204, 1, "2020-08-10", "-300.00", 9104, transfer_account_id=2,
                transfer_transaction_id=205),
            txn(205, 2, "2020-08-13", "300.00", 9105, transfer_account_id=1,
                transfer_transaction_id=204),
            # An IntIncX paid out the same day: its own row nets to 0.00.
            txn(206, 7, "2020-08-15", "0.00", 9106, category_id=13, transfer_account_id=1,
                transfer_transaction_id=207),
            txn(207, 1, "2020-08-15", "5.00", 9107, transfer_account_id=7,
                transfer_transaction_id=206),
            # A split line that transfers to its own account: an opening balance.
            txn(208, 2, "2020-08-20", "-75.00", 9108),
            # The cash of a BoughtX and of an XIn that name no account.
            txn(209, 7, "2020-08-25", "100.00", 9109),
            txn(210, 7, "2020-08-26", "25.00", 9110),
            # Rows Quicken leaves uncategorized.
            txn(211, 1, "2020-08-27", "-12.00", 9111, payee="Unknown"),
            txn(212, 2, "2020-08-28", "-40.00", 9112),
            # A paycheck line and the plan deposit that day disagree in amount.
            txn(213, 1, "2020-08-31", "700.00", 9113, payee="Employer"),
            txn(214, 7, "2020-08-31", "280.00", 9114, transfer_account_id=1),
            # Stock plan: a buy, an ESPP lot of the same symbol, a split, money fund dividends,
            # and a 0-share buy that adds cost basis.
            txn(215, 8, "2020-09-01", "-100.00", 9115),
            txn(216, 8, "2020-09-02", "0.00", 9116),
            txn(217, 8, "2020-09-03", "0.00", 9117),
            txn(218, 8, "2020-09-04", "0.00", 9118),
            txn(219, 8, "2020-09-05", "0.01", 9119, category_id=13),
            txn(220, 8, "2020-09-06", "-10.00", 9120),
        ],
    )  # fmt: skip
    insert(
        db,
        "transaction_splits",
        [
            dict(id=10, transaction_id=200, line_number=0, transfer_account_id=6,
                 transfer_transaction_id=201, amount="-1000.00"),
            dict(id=11, transaction_id=200, line_number=1, transfer_account_id=6,
                 transfer_transaction_id=201, amount="-200.00"),
            dict(id=12, transaction_id=200, line_number=2, category_id=12, amount="-300.00"),
            dict(id=13, transaction_id=202, line_number=0, category_id=10, amount="1000.00"),
            dict(id=14, transaction_id=202, line_number=1, transfer_account_id=7,
                 amount="-200.00"),
            dict(id=15, transaction_id=202, line_number=2, transfer_account_id=1, amount="0.00"),
            dict(id=16, transaction_id=208, line_number=0, transfer_account_id=2,
                 amount="-50.00"),
            dict(id=17, transaction_id=208, line_number=1, category_id=12, amount="-25.00"),
            dict(id=18, transaction_id=212, line_number=0, category_id=12, amount="-30.00"),
            dict(id=19, transaction_id=212, line_number=1, amount="-10.00"),
            dict(id=20, transaction_id=213, line_number=0, category_id=10, amount="1000.00"),
            dict(id=21, transaction_id=213, line_number=1, transfer_account_id=7,
                 amount="-300.00"),
        ],
    )  # fmt: skip

    def inv(id, account, txn_id, date, kind, sec, shares, ia, leg="0.00"):
        return dict(id=id, account_id=account, transaction_id=txn_id, transaction_date=date,
                    transaction_type=kind, security_id=sec, shares=shares, price="0",
                    investment_amount=ia, cash_transfer_leg=leg)  # fmt: skip

    insert(
        db,
        "investment_transactions",
        [
            inv(20, 7, 203, "2020-08-05", "XIn", None, "0", "200.00", "200.00"),
            inv(21, 7, 206, "2020-08-15", "IntIncX", None, "0", "5.00", "-5.00"),
            inv(22, 7, 209, "2020-08-25", "BoughtX", 7, "10", "-100.00", "100.00"),
            inv(23, 7, 210, "2020-08-26", "XIn", None, "0", "25.00", "25.00"),
            inv(24, 7, 214, "2020-08-31", "XIn", None, "0", "280.00", "280.00"),
            inv(25, 8, 215, "2020-09-01", "Bought", 8, "10", "-100.00"),
            inv(26, 8, 216, "2020-09-02", "Added", 9, "6", "0.00"),
            inv(27, 8, 217, "2020-09-03", "StkSplit", 8, "2", "0.00"),
            inv(28, 8, 218, "2020-09-04", "ReinvDiv", 10, "0.002", "0.00"),
            inv(29, 8, 219, "2020-09-05", "Div", 10, "0.01", "0.01"),
            inv(30, 8, 220, "2020-09-06", "Bought", 8, "0", "-10.00"),
        ],
    )  # fmt: skip
    # Plan cash: 200 + 25 + 280 (the IntIncX and BoughtX cash never touch it). Stock Plan cash:
    # -100 + 0.01 - 10. The split doubles both SMPL holdings there, not Brokerage's.
    insert(
        db,
        "investment_account_balance_periods",
        [
            dict(account_id=7, balance_date="2020-08-31", cash_balance="505.00"),
            dict(account_id=8, balance_date="2020-09-06", cash_balance="-109.99"),
        ],
    )
    insert(
        db,
        "investment_position_balance_periods",
        [
            dict(account_id=7, security_id=7, balance_date="2020-08-25", shares="10"),
            dict(account_id=8, security_id=8, balance_date="2020-09-03", shares="20"),
            dict(account_id=8, security_id=9, balance_date="2020-09-03", shares="12"),
            dict(account_id=8, security_id=10, balance_date="2020-09-05", shares="0.012"),
        ],
    )
    db.commit()
    return db


def splits_of(xml, txn_id):
    """Return a transaction's splits as sorted (account name, shares, value) tuples."""
    root = ET.fromstring(xml)
    names = {a.get("id"): a.get("name") for a in root.iterfind("ACCOUNTS/ACCOUNT")}
    t = root.find(f"TRANSACTIONS/TRANSACTION[@id='{txn_id}']")
    assert t is not None, f"no transaction {txn_id}"
    return sorted(
        (names[s.get("account")], Fraction(s.get("shares")), Fraction(s.get("value")))
        for s in t.iterfind("SPLITS/SPLIT")
    )


def cash_splits(*pairs):
    return sorted((name, Fraction(amount), Fraction(amount)) for name, amount in pairs)


QUIRKS = {
    "one loan row for two split lines": (
        "T0000009100",
        cash_splits(("Checking", "-1500"), ("Mortgage", "1200"), ("Groceries", "300")),
    ),
    "loose plan deposit naming the paycheck's account": (
        "T0000009102",
        cash_splits(("Checking", "800"), ("Salary", "-1000"), ("Plan (Brokerage)", "200")),
    ),
    "transfer legs dated days apart": (
        "T0000009104",
        cash_splits(("Checking", "-300"), ("Card", "300")),
    ),
    "IntIncX whose own row nets to 0": (
        "T0000009106x",
        cash_splits(("Checking", "5"), ("Dividends", "-5")),
    ),
    "split line to its own account": (
        "T0000009108",
        cash_splits(("Card", "-75"), ("Opening Balances", "50"), ("Groceries", "25")),
    ),
    "BoughtX naming no account": (
        "T0000009109x",
        [("Example Fund", Fraction(10), Fraction(100)), ("Untracked Transfers", -100, -100)],
    ),
    "XIn naming no account": (
        "T0000009110",
        cash_splits(("Plan (Brokerage)", "25"), ("Untracked Transfers", "-25")),
    ),
    "uncategorized row": ("T0000009111", cash_splits(("Checking", "-12"))),
    "uncategorized split line": (
        "T0000009112",
        cash_splits(("Card", "-40"), ("Groceries", "30")),
    ),
    "paycheck line and plan deposit disagree": (
        "T0000009113",
        cash_splits(("Checking", "700"), ("Salary", "-1000"), ("Plan (Brokerage)", "280")),
    ),
    "stock split of a same-symbol lot": (
        "T0000009117s703",
        [("Sample Corp ESPP", Fraction(2), Fraction(0))],
    ),
    "share-only ReinvDiv at 0.00": (
        "T0000009118",
        [("Example Money Fund", Fraction("0.002"), Fraction(0))],
    ),
    "Div that also carries shares": (
        "T0000009119",
        [
            ("Dividends", Fraction("-0.01"), Fraction("-0.01")),
            ("Example Money Fund", Fraction("0.01"), Fraction(0)),
            ("Stock Plan (Brokerage)", Fraction("0.01"), Fraction("0.01")),
        ],
    ),
    "0-share Bought, a cost basis change Monize can't hold, as cash": (
        "T0000009120",
        cash_splits(("Stock Plan (Brokerage)", "-10")),
    ),
}


@pytest.mark.parametrize("case", QUIRKS)
def test_quicken_quirks(case):
    txn_id, expected = QUIRKS[case]
    xml, _ = quicken_to_monize.convert(build_quirks())
    assert splits_of(xml, txn_id) == sorted(expected)


def test_quirks_balance_and_are_counted():
    xml, warn = quicken_to_monize.convert(build_quirks())
    assert compare_balances.compare(build_quirks(), xml.encode()) == []
    assert xml == quicken_to_monize.convert(renumber(build_quirks()))[0]
    ids_ = {i for _, i in ids(xml)}
    # Matched rows are folded into their transaction; the same-symbol split stays per account.
    assert not {"T0000009101", "T0000009103", "T0000009105", "T0000009107", "T0000009114"} & ids_
    assert "T0000009117s702" not in ids_  # Brokerage's own SMPL holding is not split here
    assert dict(warn) == {
        "transfer without a matching row (one split)": 1,
        "scheduled transaction skipped (frequency or account not representable)": 1,
        "SoldX with no transfer account (cash in Untracked Transfers)": 1,
        "BoughtX with no transfer account (cash in Untracked Transfers)": 1,
        "cash move with no transfer account (in Untracked Transfers)": 1,
        "uncategorized row (one split, uncategorized in Monize)": 3,
        "uncategorized split line (Monize's uncategorized leg)": 1,
        "split line and its transfer row disagree in amount": 1,
        "0-share trade (a cost basis change) imported as cash only": 1,
    }


def test_older_export_without_reconciliation_history():
    db = build()
    db.execute("drop table account_reconciliations")
    db.execute("alter table accounts drop column last_statement_date")
    xml, _ = quicken_to_monize.convert(db)
    assert compare_balances.compare(db, xml.encode()) == []
