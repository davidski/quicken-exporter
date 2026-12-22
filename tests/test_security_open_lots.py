"""security_open_lots: the capital-gains replay's open lots, one row per lot or per unmodelled holding."""

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from qdf_tools.qdb_lots import LOT_REASONS, write_security_open_lots
from qdf_tools.sqlite_export import SCHEMA


class _Book:
    """A synthetic brokerage with one account and helpers to add history."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(SCHEMA)
        self.next_id = 100
        self.keys = {}

    def account(self, account_id, *, positions_only=0):
        self.db.execute(
            "INSERT INTO accounts(id, name, account_type, is_positions_only) "
            "VALUES (?, ?, 'Investing', ?)",
            (account_id, f"Brokerage {account_id}", positions_only),
        )

    def security(self, security_id, *, average=0, kind="Mutual Fund"):
        self.db.execute(
            "INSERT INTO securities(id, qdb_security_ref, name, symbol, uses_average_cost, "
            "security_type) VALUES (?, ?, ?, ?, ?, ?)",
            (security_id, security_id, f"Fund {security_id}", f"F{security_id}", average, kind),
        )

    def add(self, account_id, security_id, day, action, shares, amount="0.00", **extra):
        """Insert a transaction and its investment row; return the transaction id."""
        self.next_id += 1
        key = self.keys[account_id] = self.keys.get(account_id, 0) + 1
        self.db.execute(
            "INSERT INTO transactions(id, account_id, transaction_date, amount) VALUES (?, ?, ?, ?)",
            (self.next_id, account_id, day, amount),
        )
        self.db.execute(
            "INSERT INTO investment_transactions(account_id, transaction_id, register_key, "
            "transaction_date, transaction_type, security_id, shares, price, investment_amount, "
            "transaction_amount, native_cash_balance, acquired_date, cost_basis_amount, "
            "is_shares_transfer_out) VALUES (?, ?, ?, ?, ?, ?, ?, '0', '0', ?, '0', ?, ?, ?)",
            (
                account_id,
                self.next_id,
                key,
                day,
                action,
                security_id,
                shares,
                amount,
                extra.get("acquired"),
                extra.get("basis"),
                extra.get("transfer_out", 0),
            ),
        )
        return self.next_id

    def position(self, account_id, security_id, shares):
        self.db.execute(
            "INSERT INTO investment_position_balance_periods(account_id, security_id, "
            "balance_date, shares, market_value) VALUES (?, ?, '2026-01-01', ?, '0')",
            (account_id, security_id, shares),
        )

    def lots(self):
        write_security_open_lots(self.db)
        assert self.db.execute("PRAGMA foreign_key_check").fetchall() == []
        return self.db.execute(
            "SELECT account_id, security_id, acquisition_transaction_id, acquired_date, shares, "
            "cost_basis_amount, basis_method, reason FROM security_open_lots "
            "ORDER BY account_id, security_id, acquired_date, acquisition_transaction_id"
        ).fetchall()


@pytest.fixture
def book():
    book = _Book()
    book.account(1)
    book.security(1)
    return book


def _shares(rows):
    return sum(Decimal(row[4]) for row in rows)


def test_fifo_sale_leaves_the_later_lot_and_the_rest_of_the_first(book):
    first = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    second = book.add(1, 1, "2024-06-10", "Bought", "10", "-150.00")
    book.add(1, 1, "2025-01-10", "Sold", "-4", "80.00")
    book.position(1, 1, "16")

    assert book.lots() == [
        (1, 1, first, "2024-01-10", "6.00000000", "60.00", "fifo", None),
        (1, 1, second, "2024-06-10", "10.00000000", "150.00", "fifo", None),
    ]


def test_specific_lot_sale_takes_the_named_lot(book):
    first = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    second = book.add(1, 1, "2024-06-10", "Bought", "10", "-150.00")
    sale = book.add(1, 1, "2025-01-10", "Sold", "-4", "80.00")
    book.db.execute(
        "INSERT INTO security_lot_sales VALUES (?, 0, 0, ?, '2025-01-10', '4', '4')",
        (second, sale),
    )
    book.position(1, 1, "16")

    assert book.lots() == [
        (1, 1, first, "2024-01-10", "10.00000000", "100.00", "fifo", None),
        (1, 1, second, "2024-06-10", "6.00000000", "90.00", "specific", None),
    ]


def test_share_transfer_moves_lots_with_their_acquired_date_and_basis(book):
    book.account(2)
    book.add(1, 1, "2020-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2021-01-10", "Removed", "-10", "0.00", basis="-100.00", transfer_out=1)
    moved = book.add(
        2, 1, "2021-01-10", "Added", "10", "0.00", acquired="2020-01-10", basis="100.00"
    )
    book.position(1, 1, "0")
    book.position(2, 1, "10")

    assert book.lots() == [(2, 1, moved, "2020-01-10", "10.00000000", "100.00", "fifo", None)]


def test_split_scales_shares_and_keeps_basis(book):
    lot = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2025-01-10", "StkSplit", "2")
    book.position(1, 1, "20")

    assert book.lots() == [(1, 1, lot, "2024-01-10", "20.00000000", "100.00", "fifo", None)]


def _average_fund(book, sale_basis):
    book.security(2, average=1)
    first = book.add(1, 2, "2024-01-10", "Bought", "10", "-200.00", basis="200.00")
    second = book.add(1, 2, "2024-06-10", "Bought", "10", "-300.00", basis="300.00")
    book.add(1, 2, "2025-01-10", "Sold", "-5", "150.00", basis=sale_basis)
    book.position(1, 2, "15")
    return first, second


def test_average_cost_fund_prorates_the_pooled_basis(book):
    first, second = _average_fund(book, "-125.00")

    rows = book.lots()
    assert rows == [
        (1, 2, first, "2024-01-10", "5.00000000", "125.00", "average", None),
        (1, 2, second, "2024-06-10", "10.00000000", "250.00", "average", None),
    ]
    assert sum(Decimal(row[5]) for row in rows) == Decimal("375.00")


def test_average_cost_pool_is_the_stored_basis_not_the_replay_pool(book):
    # Quicken stored 110.00 for the sale, so 390.00 remains, not the replay's 375.00.
    first, second = _average_fund(book, "-110.00")

    rows = book.lots()
    assert rows == [
        (1, 2, first, "2024-01-10", "5.00000000", "130.00", "average", None),
        (1, 2, second, "2024-06-10", "10.00000000", "260.00", "average", None),
    ]


def test_average_cost_pool_falls_back_to_the_replay_without_stored_basis(book):
    first, second = _average_fund(book, None)

    assert [row[5] for row in book.lots()] == ["125.00", "250.00"]


def test_positions_only_account_keeps_lots_and_says_why(book):
    book.account(3, positions_only=1)
    lot = book.add(3, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.position(3, 1, "10")

    assert book.lots() == [
        (3, 1, lot, "2024-01-10", "10.00000000", "100.00", "fifo", "positions_only")
    ]


@pytest.mark.parametrize(
    ("action", "reason"),
    [("ShtSell", "short_sale"), ("Grant", "unmodelled_history")],
)
def test_unmodelled_holding_is_one_row_with_position_shares(book, action, reason):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", action, "1")
    book.position(1, 1, "9.5")

    assert book.lots() == [(1, 1, None, None, "9.5", None, None, reason)]


def test_return_of_capital_lowers_the_open_lot_basis(book):
    lot = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", "RtrnCap", "0", "-5.00", basis="-5.00")
    book.position(1, 1, "10")

    assert book.lots() == [(1, 1, lot, "2024-01-10", "10.00000000", "95.00", "fifo", None)]


def test_modelling_failure_beats_positions_only(book):
    book.account(3, positions_only=1)
    book.add(3, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(3, 1, "2024-02-10", "ShtSell", "1")
    book.position(3, 1, "10")

    assert book.lots() == [(3, 1, None, None, "10", None, None, "short_sale")]


def test_replay_that_misses_the_position_falls_back_to_the_holding(book):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.position(1, 1, "12")

    assert book.lots() == [(1, 1, None, None, "12", None, None, "shares_mismatch")]


def test_shares_per_holding_equal_the_latest_position(book):
    book.account(2, positions_only=1)
    book.security(2, average=1)
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", "Bought", "3.5", "-40.00")
    book.add(1, 1, "2024-03-10", "Sold", "-2.25", "30.00")
    book.add(2, 2, "2024-01-10", "Bought", "7", "-70.00", basis="70.00")
    book.add(2, 2, "2024-02-10", "Bought", "7", "-90.00", basis="90.00")
    book.add(2, 2, "2024-03-10", "Sold", "-3", "40.00", basis="-48.00")
    book.position(1, 1, "11.25")
    book.position(2, 2, "11")
    # An earlier balance period is history, not the holding.
    book.db.execute(
        "INSERT INTO investment_position_balance_periods(account_id, security_id, balance_date, "
        "next_balance_date, shares, market_value) VALUES (1, 1, '2023-01-01', '2026-01-01', '99', '0')"
    )
    book.lots()

    totals = book.db.execute(
        "SELECT p.shares, (SELECT SUM(shares_numeric) FROM security_open_lots o "
        "WHERE o.account_id = p.account_id AND o.security_id = p.security_id) "
        "FROM investment_position_balance_periods p WHERE p.next_balance_date IS NULL"
    ).fetchall()
    assert [(Decimal(a), round(b, 6)) for a, b in totals] == [
        (Decimal("11.25"), 11.25),
        (Decimal("11"), 11.0),
    ]


def test_rounding_dust_position_has_no_rows(book):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", "Sold", "-10", "120.00")
    book.position(1, 1, "0.00000025")

    assert book.lots() == []


def test_lot_reasons_documented():
    doc = (Path(__file__).parents[1] / "docs/sqlite-schema.md").read_text()
    row = next(
        line
        for line in doc.splitlines()
        if line.startswith("|")
        and line.split("|")[1].strip() == "`reason`"
        and "positions_only" in line
    )
    assert [r for r in LOT_REASONS if f"`{r}`" not in row] == []
