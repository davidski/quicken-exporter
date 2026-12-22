"""security_lot_closes: every lot the capital-gains replay consumed, with per-holding coverage."""

from decimal import Decimal

import pytest
from test_security_open_lots import _Book

from qdf_tools.qdb_lots import write_security_lot_closes, write_security_open_lots


@pytest.fixture
def book():
    book = _Book()
    book.account(1)
    book.security(1)
    return book


def _closes(book):
    write_security_lot_closes(book.db)
    assert book.db.execute("PRAGMA foreign_key_check").fetchall() == []
    return book.db.execute(
        "SELECT acquisition_transaction_id, closing_transaction_id, close_date, "
        "shares_in_lot_terms, shares_in_close_terms, match_source, basis_method, close_kind, "
        "discrepancy FROM security_lot_closes ORDER BY rowid"
    ).fetchall()


def _coverage(book):
    return book.db.execute(
        "SELECT account_id, security_id, is_replayed, close_count, reason "
        "FROM security_lot_close_coverage ORDER BY account_id, security_id"
    ).fetchall()


def test_fifo_sale_spans_two_lots(book):
    first = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    second = book.add(1, 1, "2024-06-10", "Bought", "10", "-150.00")
    sale = book.add(1, 1, "2025-01-10", "Sold", "-14", "280.00")
    book.position(1, 1, "6")

    assert _closes(book) == [
        (first, sale, "2025-01-10", "10.00000000", "10.00000000", "fifo", "lot", "sold", None),
        (second, sale, "2025-01-10", "4.00000000", "4.00000000", "fifo", "lot", "sold", None),
    ]
    assert _coverage(book) == [(1, 1, 1, 2, None)]


def test_specific_match_is_marked_specific(book):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    second = book.add(1, 1, "2024-06-10", "Bought", "10", "-150.00")
    sale = book.add(1, 1, "2025-01-10", "Sold", "-4", "80.00")
    book.db.execute(
        "INSERT INTO security_lot_sales VALUES (?, 0, 0, ?, '2025-01-10', '4', '4')",
        (second, sale),
    )
    book.position(1, 1, "16")

    assert _closes(book) == [
        (second, sale, "2025-01-10", "4.00000000", "4.00000000", "specific", "lot", "sold", None)
    ]


def test_fifo_skips_shares_a_later_specific_sale_claims(book):
    # Quicken sets aside every stored lot assignment, whatever its date, before FIFO.
    small = book.add(1, 1, "2026-02-06", "Bought", "10", "-100.00")
    large = book.add(1, 1, "2026-02-06", "Bought", "100", "-2000.00")
    claim = book.add(1, 1, "2026-02-23", "Sold", "-10", "250.00")
    fifo = book.add(1, 1, "2026-02-10", "Sold", "-5", "125.00")
    book.db.execute(
        "INSERT INTO security_lot_sales VALUES (?, 0, 0, ?, '2026-02-23', '10', '10')",
        (small, claim),
    )
    book.position(1, 1, "95")

    assert _closes(book) == [
        (large, fifo, "2026-02-10", "5.00000000", "5.00000000", "fifo", "lot", "sold", None),
        (small, claim, "2026-02-23", "10.00000000", "10.00000000", "specific", "lot", "sold",
         None),
    ]  # fmt: skip
    assert _coverage(book) == [(1, 1, 1, 2, None)]


def test_split_reports_both_units(book):
    lot = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-06-10", "StkSplit", "3")
    sale = book.add(1, 1, "2025-01-10", "Sold", "-6", "90.00")
    book.position(1, 1, "24")

    assert _closes(book) == [
        (lot, sale, "2025-01-10", "2.00000000", "6.00000000", "fifo", "lot", "sold", None)
    ]


def test_specific_match_whose_units_disagree_with_the_split_is_flagged(book):
    lot = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-06-10", "StkSplit", "2")
    sale = book.add(1, 1, "2025-01-10", "Sold", "-4", "80.00")
    # Lot terms should be 2 after a 2-for-1 split; Quicken stored 4.
    book.db.execute(
        "INSERT INTO security_lot_sales VALUES (?, 0, 0, ?, '2025-01-10', '4', '4')", (lot, sale)
    )
    book.position(1, 1, "16")

    assert [row[8] for row in _closes(book)] == ["split_units"]


def test_over_assigned_specific_match_is_flagged(book):
    lot = book.add(1, 1, "2024-01-10", "Bought", "5", "-50.00")
    sale = book.add(1, 1, "2025-01-10", "Sold", "-8", "160.00")
    book.db.execute(
        "INSERT INTO security_lot_sales VALUES (?, 0, 0, ?, '2025-01-10', '8', '8')", (lot, sale)
    )
    book.position(1, 1, "0")

    assert _closes(book) == [
        (lot, sale, "2025-01-10", "8.00000000", "8.00000000", "specific", "lot", "sold",
         "over_assigned")
    ]  # fmt: skip


def test_fully_sold_holding_is_replayed(book):
    lot = book.add(1, 1, "2020-01-10", "Bought", "10", "-100.00")
    sale = book.add(1, 1, "2021-01-10", "Sold", "-10", "200.00")
    # No position row at all: the holding no longer exists.

    assert [row[:2] for row in _closes(book)] == [(lot, sale)]
    assert _coverage(book) == [(1, 1, 1, 1, None)]


def test_transfer_and_removal_kinds(book):
    book.account(2)
    lot = book.add(1, 1, "2020-01-10", "Bought", "10", "-100.00")
    removal = book.add(1, 1, "2020-06-10", "Removed", "-2", "0.00", basis="-20.00")
    transfer = book.add(1, 1, "2021-01-10", "Removed", "-8", "0.00", basis="-80.00", transfer_out=1)
    book.add(2, 1, "2021-01-10", "Added", "8", "0.00", acquired="2020-01-10", basis="80.00")
    book.position(2, 1, "8")

    assert [(row[0], row[1], row[7]) for row in _closes(book)] == [
        (lot, removal, "removed"),
        (lot, transfer, "transfer_out"),
    ]
    assert _coverage(book) == [(1, 1, 1, 2, None), (2, 1, 1, 0, None)]


def test_average_cost_matches_fifo_and_says_average(book):
    book.security(2, average=1)
    first = book.add(1, 2, "2024-01-10", "Bought", "10", "-200.00", basis="200.00")
    book.add(1, 2, "2024-06-10", "Bought", "10", "-300.00", basis="300.00")
    sale = book.add(1, 2, "2025-01-10", "Sold", "-5", "150.00", basis="-125.00")
    book.position(1, 2, "15")

    assert _closes(book) == [
        (first, sale, "2025-01-10", "5.00000000", "5.00000000", "fifo", "average", "sold", None)
    ]


def test_unsupported_history_publishes_no_closes_and_says_why(book):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", "Sold", "-4", "80.00")
    book.add(1, 1, "2024-03-10", "CvrShrt", "1")
    book.position(1, 1, "7")

    assert _closes(book) == []
    assert _coverage(book) == [(1, 1, 0, 0, "short_sale")]


def test_short_sale_takes_no_lots_and_flags_the_holding(book):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", "Sold", "-4", "80.00")
    book.add(1, 1, "2024-03-10", "ShtSell", "-1")
    book.position(1, 1, "5")

    assert len(_closes(book)) == 1
    assert _coverage(book) == [(1, 1, 1, 1, "short_sale")]


def test_replay_that_misses_the_position_is_flagged(book):
    book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    book.add(1, 1, "2024-02-10", "Sold", "-4", "80.00")
    book.position(1, 1, "9")

    _closes(book)
    assert _coverage(book) == [(1, 1, 1, 1, "shares_mismatch")]


def test_closes_plus_open_shares_equal_each_acquisition(book):
    a = book.add(1, 1, "2024-01-10", "Bought", "10", "-100.00")
    b = book.add(1, 1, "2024-03-10", "ReinvDiv", "1.5", "-15.00")
    book.add(1, 1, "2024-06-10", "StkSplit", "2")
    book.add(1, 1, "2024-09-10", "Sold", "-13", "200.00")
    c = book.add(1, 1, "2025-01-10", "Bought", "4", "-60.00")
    book.add(1, 1, "2025-06-10", "Sold", "-7", "120.00")
    book.position(1, 1, "7")
    write_security_open_lots(book.db)

    rows = _closes(book)
    closed = {}
    for row in rows:
        closed[row[0]] = closed.get(row[0], Decimal(0)) + Decimal(row[3])
    open_now = dict(
        book.db.execute(
            "SELECT acquisition_transaction_id, shares FROM security_open_lots "
            "WHERE acquisition_transaction_id IS NOT NULL"
        )
    )
    factor = {a: 2, b: 2, c: 1}
    shares_in = {a: Decimal(10), b: Decimal("1.5"), c: Decimal(4)}
    for ref, bought in shares_in.items():
        left = Decimal(open_now.get(ref, "0")) / factor[ref]
        assert closed.get(ref, Decimal(0)) + left == bought
