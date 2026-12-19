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
  transfer_account, transfer_account_id, memo, tag_id, amount, transfer_transaction_id);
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
        "insert into transaction_splits values (?,?,?,null,?,null,?,null,null,?,?)",
        [(1, 103, 0, 10, None, "1000.00", None), (2, 103, 1, None, 3, "-100.00", 104)],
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


def records_by_type(db):
    records, warn = quicken_to_sure.convert(db, None, "2000-01-01")
    by_type = {}
    for r in records:
        by_type.setdefault(r["type"], []).append(r["data"])
    return by_type, warn


def test_quicken_quirks():
    """One invented case for each way Quicken records a transfer or holding unusually."""
    db = build()
    db.executemany(
        "insert into accounts values (?,?,?,?,0,0)",
        [(4, "Mortgage", "Loan", None), (5, "Plan", "Investing", "401(k)")],
    )
    db.execute("insert into securities values (8, 'Example Fund ESPP', 'EXF')")  # same symbol
    db.execute("insert into securities values (9, 'Money Fund', 'MMF')")
    db.executemany(
        "insert into transactions values (?,?,?,?,?,null,?,null,?,?)",
        [
            (200, 1, "2020-04-01", "-600.00", "Lender", None, None, None),  # loan payment split
            (201, 4, "2020-04-01", "400.00", "Lender", None, 1, 200),  # one row for two lines
            (202, 1, "2020-04-15", "950.00", "Employer", None, None, None),  # paycheck split
            (203, 5, "2020-04-15", "50.00", "Employer", None, 1, None),  # plan deposit, no link
            (204, 1, "2020-05-01", "-75.00", "To card", None, 2, 205),  # dated two days apart
            (205, 2, "2020-05-03", "75.00", "From checking", None, 1, 204),
            (206, 1, "2020-06-01", "-20.00", "To card", None, 2, 207),  # dated 40 days apart
            (207, 2, "2020-07-11", "20.00", "From checking", None, 1, 206),
            (208, 3, "2020-06-02", "0.00", "Bank", None, 1, 209),  # IntIncX nets to 0
            (209, 1, "2020-06-02", "1.50", "Bank", None, 3, 208),
            (210, 1, "2020-06-03", "-12.00", "Shop", None, None, None),  # uncategorized
            (211, 3, "2020-06-04", "0.00", None, None, None, None),  # share-only ReinvDiv
            (212, 3, "2020-06-05", "0.01", None, None, None, None),  # Div with shares
            (213, 3, "2020-06-06", "-25.00", None, None, None, None),  # 0-share Bought
            (214, 5, "2020-06-07", "0.00", None, None, None, None),  # BoughtX, no account
            (215, 3, "2019-12-01", "-50.00", None, None, None, None),  # ESPP lot bought
            (216, 1, "2020-06-08", "500.00", "Opening", None, None, None),  # line to itself
        ],
    )
    db.executemany(
        "insert into transaction_splits values (?,?,?,null,?,null,?,?,null,?,?)",
        [
            (10, 200, 0, 11, None, "Interest", "-200.00", None),
            (11, 200, 1, None, 4, "Principal", "-300.00", None),
            (12, 200, 2, None, 4, "Extra principal", "-100.00", None),
            (13, 202, 0, 10, None, None, "1000.00", None),
            (14, 202, 1, None, 5, None, "-50.00", None),
            (15, 216, 0, None, 1, None, "500.00", None),
        ],
    )
    db.execute("insert into categories values (11, 'Interest Exp', null, 0, 'Expenses')")
    db.executemany(
        "insert into investment_transactions values (?,?,?,?,?,?,?,?,?,?)",
        [
            (20, 5, 203, "2020-04-15", "XIn", None, "0", "0", "50.00", "50.00"),
            (21, 3, 208, "2020-06-02", "IntIncX", None, "0", "0", "1.50", "-1.50"),
            (22, 3, 211, "2020-06-04", "ReinvDiv", 9, "0.002", "1", "0.00", "0"),
            (23, 3, 212, "2020-06-05", "Div", 9, "0.01", "1", "0.01", "0"),
            (24, 3, 213, "2020-06-06", "Bought", 7, "0", "0", "-25.00", "0"),
            (25, 5, 214, "2020-06-07", "BoughtX", 9, "5", "1", "-5.00", "5.00"),
            (26, 3, 215, "2019-12-01", "Bought", 8, "5", "10", "-50.00", "0"),
        ],
    )
    by_type, warn = records_by_type(db)
    txns = {t["id"]: t for t in by_type["Transaction"]}
    lines = {s["id"]: s for t in txns.values() for s in t.get("split_lines", [])}
    pairs = {(t["outflow_transaction_id"], t["inflow_transaction_id"]) for t in by_type["Transfer"]}
    assert all(x in txns or x in lines for p in pairs for x in p)

    # Two lines to the loan, one loan row for their sum: one line, linked.
    assert [x["amount"] for x in txns["t200"]["split_lines"]] == ["200.00", "400.00"]
    assert lines["s11"]["name"] == "Principal + Extra principal"
    assert ("s11", "t201") in pairs
    # A plan deposit that only names the paycheck's account links to the paycheck line.
    assert ("s14", "t203") in pairs
    # Legs a few days apart link; Sure refuses a confirmed transfer more than 30 days apart.
    assert ("t204", "t205") in pairs
    assert not {"t206", "t207"} & {x for p in pairs for x in p}
    assert (txns["t206"]["kind"], txns["t207"]["kind"]) == ("cc_payment", "funds_movement")
    # The IntIncX row nets to 0, but its cash leg links to the row it points at.
    assert ("t208", "t209") in pairs
    # A line to its own account is an opening balance; cash from no account is untracked.
    assert lines["s15"]["kind"] == "funds_movement"
    assert txns["t214"]["kind"] == "funds_movement"
    assert warn["cash move with no transfer account (unlinked, kind funds_movement)"] == 1
    # No category and no transfer: left in Sure's own Uncategorized.
    assert "kind" not in txns["t210"] and txns["t210"]["category_id"] is None
    assert warn["uncategorized row or split line (left uncategorized)"] == 1

    trades = {t["id"]: t for t in by_type["Trade"]}
    # Share-only reinvestment: shares at $0.00, with no zero income transaction.
    assert (trades["r22"]["qty"], trades["r22"]["amount"]) == ("0.002", "0.00")
    assert "i22" not in txns
    # A dividend paid in cash and shares: income plus shares at no cost.
    assert (trades["r23"]["qty"], trades["r23"]["amount"]) == ("0.01", "0")
    assert txns["i23"]["category_id"] == "c-income"
    # A buy of 0 shares for cash: a 0-share trade that moves cash only.
    assert (trades["r24"]["qty"], trades["r24"]["amount"]) == ("0", "25.00")
    # The 2:1 split doubles both same-symbol holdings in the account, and not the plan's.
    held = {}
    for t in trades.values():
        held[t["account_id"], t["ticker"]] = held.get((t["account_id"], t["ticker"]), 0) + float(
            t["qty"]
        )
    assert held["a3", "EXF"] == 30 and held["a5", "MMF"] == 5
