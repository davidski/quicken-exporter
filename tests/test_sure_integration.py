import importlib.util
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "integrations" / "sure" / "quicken_to_sure.py"
spec = importlib.util.spec_from_file_location("quicken_to_sure", SCRIPT)
quicken_to_sure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quicken_to_sure)

SCHEMA = """
create table accounts (id, name, account_type, account_subtype, is_hidden, is_closed);
create table categories (id, name, parent_id, depth, group_name);
create table tags (id, name);
create table securities (id, name, symbol);
create table transactions (id, account_id, transaction_date, amount, payee, memo,
  category_id, tag_id, transfer_account_id, transfer_transaction_id);
create table transaction_splits (id, transaction_id, line_number, category, category_id,
  transfer_account, memo, tag_id, amount, transfer_transaction_id);
create table investment_transactions (id, account_id, transaction_id, transaction_date,
  transaction_type, security_id, shares, price, investment_amount, cash_transfer_leg);
create table budget_lines (budget_name, year, month, category_id, is_budgeted,
  is_parent_rollup, is_income, budget_amount_cents);
"""


def build():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    db.executemany(
        "insert into accounts values (?,?,?,?,0,0)",
        [
            (1, "Checking", "Banking", None),
            (2, "Card", "Credit Card", None),
            (3, "Brokerage", "Investing", "Brokerage"),
        ],
    )
    db.execute("insert into categories values (10, 'Salary', null, 0, 'Personal Income')")
    db.execute("insert into securities values (7, 'Example Fund', 'EXF')")
    db.executemany(
        "insert into transactions values (?,?,?,?,?,null,?,null,?,?)",
        [
            (100, 1, "1990-05-01", "500.00", "Opening", None, None, None),  # before start
            (101, 1, "2020-01-02", "-120.00", "Card payment", None, 2, 102),
            (102, 2, "2020-01-02", "120.00", "Payment", None, 1, 101),
            (103, 1, "2020-01-15", "900.00", "Employer", None, None, None),  # split paycheck
            (104, 3, "2020-01-15", "100.00", "Employer", None, 1, 103),  # XIn from a split line
            (105, 3, "2020-02-01", "-100.00", None, None, None, None),  # Bought
            (106, 3, "2020-03-01", "0.00", None, None, None, None),  # StkSplit 2:1
        ],
    )
    db.executemany(
        "insert into transaction_splits values (?,?,?,null,?,null,null,null,?,?)",
        [(1, 103, 0, 10, "1000.00", None), (2, 103, 1, None, "-100.00", 104)],
    )
    db.executemany(
        "insert into investment_transactions values (?,3,?,?,?,?,?,?,?,?)",
        [
            (1, 104, "2020-01-15", "XIn", None, "0", "0", "100.00", "100.00"),
            (2, 105, "2020-02-01", "Bought", 7, "10", "10", "-100.00", "0"),
            (3, 106, "2020-03-01", "StkSplit", 7, "2", "0", "0", "0"),
        ],
    )
    return db


def test_converts_signs_transfers_and_splits():
    records, warn = quicken_to_sure.convert(build(), None, "2000-01-01")
    by_type = {}
    for r in records:
        by_type.setdefault(r["type"], []).append(r["data"])
    txns = {t["id"]: t for t in by_type["Transaction"]}

    # Sure sign: money out is positive. The pre-start row folds into the opening balance.
    assert txns["t101"]["amount"] == "120.00"
    assert txns["t102"]["amount"] == "-120.00"
    assert "t100" not in txns
    checking = next(a for a in by_type["Account"] if a["id"] == "a1")
    assert (checking["balance"], checking["opening_balance_date"]) == ("500.00", "1999-12-31")

    # Card payment pairs top-level rows; the 401(k)-style deposit pairs a split line.
    pairs = {(t["outflow_transaction_id"], t["inflow_transaction_id"]) for t in by_type["Transfer"]}
    assert pairs == {("t101", "t102"), ("s2", "t104")}
    assert [line["amount"] for line in txns["t103"]["split_lines"]] == ["-1000.00", "100.00"]

    # Buying 10 shares then a 2:1 split leaves 20 shares, and the split costs no cash.
    trades = by_type["Trade"]
    assert sum(float(t["qty"]) for t in trades) == 20
    assert [t["amount"] for t in trades] == ["100.00", "0"]
    assert not warn
