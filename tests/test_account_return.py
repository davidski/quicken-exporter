import importlib.util
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "skills/quicken-sqlite-query/scripts/account_return.py"
spec = importlib.util.spec_from_file_location("account_return", SCRIPT)
account_return = importlib.util.module_from_spec(spec)
spec.loader.exec_module(account_return)


def _database(tmp_path):
    database = tmp_path / "returns.sqlite"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE accounts(id INTEGER PRIMARY KEY, name TEXT);
            INSERT INTO accounts VALUES (1, 'Brokerage'), (2, 'Other');
            CREATE TABLE investment_account_balance_periods(account_id INTEGER,
                balance_date TEXT, next_balance_date TEXT, total_value TEXT);
            INSERT INTO investment_account_balance_periods VALUES
                (1, '2024-06-01', '2025-12-31', '1000.00'),
                (1, '2025-12-31', NULL, '2300.00');
            CREATE TABLE investment_transactions(id INTEGER PRIMARY KEY, account_id INTEGER,
                transaction_id INTEGER, transaction_date TEXT, transaction_type TEXT,
                security_id INTEGER, shares TEXT, cash_transfer_leg TEXT,
                is_shares_transfer_out INTEGER);
            INSERT INTO investment_transactions VALUES
                (1, 1, 11, '2025-07-01', 'XIn', NULL, '0', '500.00', 0),
                (2, 1, 12, '2025-07-01', 'Added', 7, '10', '0.00', 0),
                (3, 1, 13, '2025-08-01', 'Div', 7, '0', '0.00', 0);
            CREATE TABLE transactions(id INTEGER PRIMARY KEY, account_id INTEGER,
                transaction_date TEXT, amount TEXT, security_id INTEGER);
            INSERT INTO transactions VALUES (11, 1, '2025-07-01', '500.00', NULL),
                (12, 1, '2025-07-01', '0.00', 7), (13, 1, '2025-08-01', '9.00', 7),
                (14, 1, '2025-09-01', '-100.00', NULL);
            CREATE TABLE security_prices(security_id INTEGER, price_date TEXT, price TEXT);
            INSERT INTO security_prices VALUES (7, '2025-06-30', '50.00');
            """
        )
    return database


def test_counts_cash_shares_and_register_flows_but_not_income(tmp_path):
    connection = sqlite3.connect(_database(tmp_path))

    result = account_return.account_return(connection, 1, "2025-01-01", "2025-12-31")

    # XIn 500, 10 shares in at the prior close 50.00, and a register-only withdrawal.
    # The dividend stays inside the account value.
    assert [amount for _, _, amount in result["flows"]] == [
        Decimal("500.00"),
        Decimal("500.0000"),
        Decimal("-100.00"),
    ]
    assert result["investments"] == Decimal("2000.00")
    assert result["returns"] == Decimal("2400.00")
    assert result["irr"] == pytest.approx(0.2777, abs=1e-4)


def test_irr_of_one_year_at_ten_percent():
    from datetime import date

    rate = account_return.irr([(date(2025, 1, 1), -1000.0), (date(2026, 1, 1), 1100.0)])

    assert rate == pytest.approx(0.10, abs=1e-9)
