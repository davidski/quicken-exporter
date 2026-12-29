"""Each query in the skill's data-quality reference runs on the schema and finds its planted row."""

import re
import sqlite3
from pathlib import Path

from qdf_tools.sqlite_export import SCHEMA

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "skills/quicken-sqlite-query/references/data-quality.md"
PARAMS = {"start_date": "2026-01-01", "end_date": "2026-12-31"}


def queries():
    text = REFERENCE.read_text()
    return dict(re.findall(r"```sql\n-- check: (\w+)\n(.*?)```", text, re.S))


def fixture():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    db.execute("INSERT INTO metadata (key, value) VALUES ('export_date', '2026-12-31')")
    db.executemany(
        "INSERT INTO accounts (id, name, account_type) VALUES (?, ?, ?)",
        [(1, "Checking", "Banking"), (2, "Old Savings", "Banking"), (3, "Brokerage", "Investing")],
    )
    rows = [
        # (id, account, date, amount, payee, category_id, cleared, fit_id)
        (1, 1, "2026-12-20", "-42.00", "Mystery Shop", None, "c", None),  # uncategorized
        (2, 1, "2026-12-21", "-9.99", "Corner Cafe", 1, "c", None),  # duplicate pair
        (3, 1, "2026-12-21", "-9.99", "Corner Cafe", 1, "c", None),
        (6, 1, "2026-12-22", "-3.50", "Parking", 1, "c", "FIT-A"),  # downloaded twice: real
        (7, 1, "2026-12-22", "-3.50", "Parking", 1, "c", "FIT-B"),
        (4, 1, "2026-03-01", "-75.00", "Water Utility", 1, None, None),  # old uncleared
        (5, 2, "2026-06-01", "-5.00", "Bank Fee", 1, "c", None),  # stale account
    ]
    # Monthly streaming charge: steady at 10.00, then 12.00.
    for month in range(6, 13):
        amount = "-12.00" if month == 12 else "-10.00"
        rows.append((100 + month, 1, f"2026-{month:02d}-05", amount, "Stream Co", 1, "c", None))
    db.execute("INSERT INTO categories (id, name) VALUES (1, 'Household')")
    db.executemany(
        """INSERT INTO transactions (id, account_id, transaction_date, amount, payee,
           category_id, cleared, fit_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    db.execute("INSERT INTO securities (id, name, qdb_security_ref) VALUES (1, 'Example Fund', 1)")
    db.execute(
        "INSERT INTO security_prices (security_id, price_date, price) VALUES (1, '2026-09-30', '20')"
    )
    db.execute(
        """INSERT INTO investment_position_balance_periods
           (account_id, security_id, balance_date, shares, price, market_value)
           VALUES (3, 1, '2026-09-30', '5', '20', '100')"""
    )
    return db


def run(db, name):
    return db.execute(queries()[name], PARAMS).fetchall()


def test_every_documented_check_is_tested():
    assert set(queries()) == {
        "uncategorized",
        "possible_duplicates",
        "stale_accounts",
        "old_uncleared",
        "unpriced_holdings",
        "recurring_charges",
        "price_increases",
    }


def test_checks_find_planted_rows():
    db = fixture()
    assert [r[2] for r in run(db, "uncategorized")] == ["Mystery Shop"]
    assert [(r[2], r[4]) for r in run(db, "possible_duplicates")] == [("Corner Cafe", 2)]
    assert [r[0] for r in run(db, "stale_accounts")] == ["Old Savings"]
    assert [(r[0], r[1]) for r in run(db, "old_uncleared")] == [("Checking", 1)]
    assert [(r[1], r[3]) for r in run(db, "unpriced_holdings")] == [("Example Fund", "2026-09-30")]
    assert [(r[0], r[1], r[5]) for r in run(db, "recurring_charges")] == [
        ("Stream Co", 7, "2026-12-05")
    ]
    assert [(r[0], r[6], r[7]) for r in run(db, "price_increases")] == [("Stream Co", 12.0, 20.0)]
