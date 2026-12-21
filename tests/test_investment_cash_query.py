"""The query skill's daily investment cash query must match the cash balance series."""

import re
import sqlite3
from pathlib import Path

from qdf_tools.sqlite_export import SCHEMA

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "skills/quicken-sqlite-query/references/schema-and-semantics.md"


def documented_query():
    text = REFERENCE.read_text()
    block = re.search(r"```sql\n(\s*WITH flows AS \(.*?)```", text, re.S).group(1)
    return block


def test_daily_cash_query_reconciles_with_cash_balances():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    db.execute("INSERT INTO accounts (id, name, account_type) VALUES (1, 'Brokerage', 'Investing')")
    # (register id, date, register amount, type, legs basis/remainder/transfer or None if unlinked)
    rows = [
        # Day 2: reinvestment (register 50, cash 0), transfer-funded purchase
        # (register -200, cash 0), cash sale (+300) and an ordinary cash row (-25).
        (1, "2026-01-02", "50.00", "ReinvDiv", ("-50.00", "50.00", "0.00")),
        (2, "2026-01-02", "-200.00", "BoughtX", ("-200.00", "0.00", "200.00")),
        (3, "2026-01-02", "300.00", "Sold", ("280.00", "20.00", "0.00")),
        (4, "2026-01-02", "-25.00", None, None),
        # Day 3: only a reinvestment, so no cash movement.
        (5, "2026-01-03", "10.00", "ReinvDiv", ("-10.00", "10.00", "0.00")),
    ]
    for tid, date, amount, kind, legs in rows:
        db.execute(
            "INSERT INTO transactions (id, account_id, transaction_date, amount) VALUES (?, 1, ?, ?)",
            (tid, date, amount),
        )
        if legs:
            db.execute(
                """INSERT INTO investment_transactions (account_id, transaction_id, register_key,
                   transaction_date, transaction_type, shares, price, investment_amount,
                   transaction_amount, native_cash_balance, cash_basis_leg, cash_remainder_leg,
                   cash_transfer_leg) VALUES (1, ?, ?, ?, ?, '0', '0', '0', '0', '0', ?, ?, ?)""",
                (tid, tid, date, kind, *legs),
            )
    for date, cash in [
        ("2026-01-01", "1000.00"),
        ("2026-01-02", "1275.00"),
        ("2026-01-03", "1275.00"),
    ]:
        db.execute(
            """INSERT INTO investment_account_balance_periods (account_id, balance_date,
               cash_balance, investment_value, total_value) VALUES (1, ?, ?, '0', ?)""",
            (date, cash, cash),
        )

    # Day 4: a linked row whose legs were not extracted.
    db.execute(
        "INSERT INTO transactions (id, account_id, transaction_date, amount) VALUES (6, 1, '2026-01-04', '5.00')"
    )
    db.execute(
        """INSERT INTO investment_transactions (account_id, transaction_id, register_key,
           transaction_date, transaction_type, shares, price, investment_amount,
           transaction_amount, native_cash_balance) VALUES (1, 6, 6, '2026-01-04', 'Div', '0', '0', '5', '5', '0')"""
    )

    got = db.execute(documented_query()).fetchall()
    assert got[-1] == (1, "2026-01-04", None, 1)
    got = got[:-1]
    assert got == [(1, "2026-01-02", 27500, 0), (1, "2026-01-03", 0, 0)]

    deltas = dict(
        db.execute(
            """SELECT balance_date, cash_balance_cents - lag(cash_balance_cents)
               OVER (ORDER BY balance_date) FROM investment_account_balance_periods"""
        ).fetchall()[1:]
    )
    assert {d: c for _, d, c, _ in got} == deltas
    # Summing register amounts, the old guidance, gets both days wrong.
    register = db.execute(
        "SELECT transaction_date, sum(amount_cents) FROM transactions WHERE transaction_date < '2026-01-04' GROUP BY 1"
    ).fetchall()
    assert register == [("2026-01-02", 12500), ("2026-01-03", 1000)]
