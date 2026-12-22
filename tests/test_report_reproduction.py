import csv
import dataclasses
import sqlite3
import struct
import sys
from datetime import date, datetime
from decimal import Decimal

import pytest

from qdf_tools.qdb_reports import (
    QdbReportDefinition,
    QdbReportFilterGroup,
    write_qdb_reports_to_sqlite,
)
from qdf_tools.report_reproduction import (
    GROCERY_REPORT_NAME,
    ReportTable,
    UnsupportedReportError,
    _write_report_table,
    get_report_renderer,
    reproduce_grocery_expenses,
    reproduce_saved_report,
    reproduce_type4_transactions,
    reproduce_uncleared_transactions,
    supported_report_types,
    write_grocery_expenses_tsv,
    write_uncleared_transactions_tsv,
    xlsx_sheet_name,
)

_DEFINITION = QdbReportDefinition(
    index=0,
    name="r",
    report_type=4,
    header_setting=None,
    rounding_code=0,
    rounding_checked=None,
    date_range=None,
    custom_start_date=None,
    custom_end_date=None,
    interval=None,
    subtotal=None,
    sort_by=None,
    transfer_mode_code=0,
    transfer_mode=None,
    subcategory_mode_code=0,
    subcategory_mode=None,
    status_not_cleared=None,
    status_newly_cleared=None,
    status_newly_reconciled=None,
    status_reconciled=None,
    status_filter_all=True,
    account_filter_mode="All accounts",
    category_filter_mode="Include all categories",
    filter_groups={},
)


def _definition(**overrides) -> QdbReportDefinition:
    """A loaded report component with only the fields a test cares about changed."""
    return dataclasses.replace(_DEFINITION, **overrides)


def _grocery_report() -> bytes:
    report_filter = bytearray(155)
    struct.pack_into("<H", report_filter, 0x18 + 7 * 2, 1)
    struct.pack_into("<H", report_filter, 0x98, 101)
    struct.pack_into("<H", report_filter, 0x0C, 0xFFFF)
    struct.pack_into("<H", report_filter, 0x10, 0xFFFF)

    record = bytearray(466 + len(report_filter))
    struct.pack_into("<IIIIII", record, 0, 66, 6381, 12, 124, 1, len(record))
    record[0x78 : 0x78 + len(b"Grocery expenses\0")] = b"Grocery expenses\0"
    component_start = 0x78
    struct.pack_into("<I", record, component_start + 0x46, 4)
    struct.pack_into("<H", record, component_start + 0x42, 0)
    struct.pack_into("<H", record, component_start + 0x4E, 0x020B)
    struct.pack_into("<H", record, component_start + 0x52, 0xFFFF)
    struct.pack_into("<H", record, component_start + 0x56, 0)
    struct.pack_into("<H", record, component_start + 0x9E, 0)
    for offset, value in ((0x5A, 0x0101), (0x5C, 0x007C), (0x5E, 0x0C1F), (0x60, 0x007C)):
        struct.pack_into("<H", record, component_start + offset, value)
    struct.pack_into("<H", record, component_start + 0xB2, 0)
    struct.pack_into("<H", record, component_start + 0x9A, 3)
    struct.pack_into("<I", record, component_start + 0x112, len(report_filter))
    record[466:] = report_filter
    return struct.pack("<4sIII", b"QRPT", 1, 466, 1) + struct.pack("<II", 21, len(record)) + record


def _uncleared_report() -> bytes:
    report_filter = bytearray(0x98 + 6)
    struct.pack_into("<H", report_filter, 0x18 + 6 * 2, 2)
    struct.pack_into("<H", report_filter, 0x98, 10)
    struct.pack_into("<H", report_filter, 0x9A, 11)
    # Cleared-status group: one slot, Not cleared (0).
    struct.pack_into("<H", report_filter, 0x18 + 10 * 2, 1)
    struct.pack_into("<H", report_filter, 0x4C, 1)
    struct.pack_into("<H", report_filter, 0x0C, 0x9FEE)
    struct.pack_into("<H", report_filter, 0x10, 0x9FFF)

    record = bytearray(466 + len(report_filter))
    struct.pack_into("<IIIIII", record, 0, 66, 6381, 12, 124, 1, len(record))
    record[0x78 : 0x78 + len(b"Uncleared transactions\0")] = b"Uncleared transactions\0"
    component_start = 0x78
    struct.pack_into("<I", record, component_start + 0x46, 4)
    struct.pack_into("<H", record, component_start + 0x4E, 0x020D)
    struct.pack_into("<H", record, component_start + 0x52, 23)
    struct.pack_into("<H", record, component_start + 0x9E, 0)
    struct.pack_into("<H", record, component_start + 0xB2, 2)
    struct.pack_into("<H", record, component_start + 0x9A, 3)
    struct.pack_into("<I", record, component_start + 0x112, len(report_filter))
    record[466:] = report_filter
    return struct.pack("<4sIII", b"QRPT", 1, 466, 1) + struct.pack("<II", 21, len(record)) + record


def _materialize_report(database, source):
    assert write_qdb_reports_to_sqlite(source, database) == 1


def _database(tmp_path):
    database = tmp_path / "financial.sqlite"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO metadata VALUES ('export_date', '2024-01-04');
            CREATE TABLE accounts(id INTEGER PRIMARY KEY, name TEXT NOT NULL, qdb_handle INTEGER);
            CREATE TABLE categories(id INTEGER PRIMARY KEY, name TEXT NOT NULL, qdb_handle INTEGER);
            CREATE TABLE budgets(
                budget_qid INTEGER, budget_name TEXT, budget_date TEXT, year INTEGER,
                month INTEGER, item_count INTEGER, item_index INTEGER, target_qdb_handle INTEGER,
                flags INTEGER, target_kind INTEGER, budget_amount TEXT, secondary_amount TEXT
            );
            CREATE TABLE transactions(
                id INTEGER PRIMARY KEY, account_id INTEGER, transaction_date TEXT,
                amount TEXT, payee TEXT, category TEXT, memo TEXT, transfer_account TEXT, cleared TEXT
            );
            CREATE TABLE transaction_splits(
                id INTEGER PRIMARY KEY, transaction_id INTEGER, line_number INTEGER,
                category TEXT, transfer_account TEXT, memo TEXT, amount TEXT
            );
            """
        )
        connection.executemany(
            "INSERT INTO accounts VALUES (?, ?, ?)", [(1, "Alpha", 10), (2, "Beta", 11)]
        )
        connection.executemany(
            "INSERT INTO categories VALUES (?, ?, ?)", [(1, "Food", 100), (2, "Utilities", 101)]
        )
        connection.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 2, "2024-01-02", "-10.00", "Market", "Food", "weekly", "", None),
                (2, 1, "2024-01-01", "-5.00", "Store", "Food", "produce", "", "R"),
                (3, 1, "2022-12-31", "-99.00", "Old", "Food", "outside", "", None),
                (4, 1, "2024-01-04", "-7.00", "Utility", "Utilities", "outside", "", None),
                (5, 2, "2024-01-03", "-5.00", "Market", "--Split--", "split", "", None),
                (6, 1, "2024-01-04", "-3.00", "Transfer", "", "", "Beta", None),
            ],
        )
        connection.executemany(
            "INSERT INTO transaction_splits VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 5, 1, "Food", "", "split produce", "-2.00"),
                (2, 5, 2, "Utilities", "", "split utility", "-3.00"),
            ],
        )
    return database


def test_reproduce_grocery_expenses_filters_dates_categories_and_splits(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_grocery_report())
    _materialize_report(database, source)

    with sqlite3.connect(database) as connection:
        rows = reproduce_grocery_expenses(connection)

    assert [(row.transaction_id, row.split_line, row.category, row.amount) for row in rows] == [
        (2, None, "Food", -5),
        (1, None, "Food", -10),
        (5, 1, "Food", -2),
    ]
    assert [row.account for row in rows] == ["Alpha", "Beta", "Beta"]


def test_write_grocery_expenses_tsv(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_grocery_report())
    _materialize_report(database, source)
    output = tmp_path / "grocery.tsv"

    with sqlite3.connect(database) as connection:
        assert write_grocery_expenses_tsv(connection, output) == 3

    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    assert rows[0] == [
        "Date",
        "Account",
        "Payee",
        "Category",
        "Memo",
        "Amount",
        "Transaction ID",
        "Split Line",
    ]
    assert rows[1][0:6] == ["2024-01-01", "Alpha", "Store", "Food", "produce", "-5.00"]


def test_reproduce_uncleared_transactions_applies_status_accounts_and_transfers(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_uncleared_report())
    _materialize_report(database, source)

    with sqlite3.connect(database) as connection:
        rows = reproduce_uncleared_transactions(connection)

    assert [(row.transaction_id, row.split_line, row.category, row.amount) for row in rows] == [
        (1, None, "Food", -10),
        (5, 1, "Food", -2),
        (5, 2, "Utilities", -3),
        (4, None, "Utilities", -7),
    ]


def test_write_uncleared_transactions_tsv(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_uncleared_report())
    _materialize_report(database, source)
    output = tmp_path / "uncleared.tsv"

    with sqlite3.connect(database) as connection:
        assert write_uncleared_transactions_tsv(connection, output) == 4

    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    assert rows[0][5:8] == ["Amount", "Transaction ID", "Split Line"]
    assert [row[5:8] for row in rows[1:]] == [
        ["-10.00", "1", ""],
        ["-2.00", "5", "1"],
        ["-3.00", "5", "2"],
        ["-7.00", "4", ""],
    ]


def test_reproduce_type4_transactions_is_name_independent(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    data = bytearray(_grocery_report())
    component_start = 16 + 8 + 0x78
    replacement = b"Any transaction report\0"
    data[component_start : component_start + 0x42] = replacement.ljust(0x42, b"\0")
    source.write_bytes(data)
    _materialize_report(database, source)
    source.unlink()

    with sqlite3.connect(database) as connection:
        rows = reproduce_type4_transactions(connection, "Any transaction report")

    output = tmp_path / "any-type4.tsv"
    assert reproduce_saved_report(database, "Any transaction report", output) == 3
    with output.open(newline="", encoding="utf-8") as stream:
        written = list(csv.reader(stream, delimiter="\t"))
    assert [row[6:8] for row in written[1:]] == [["2", ""], ["1", ""], ["5", "1"]]
    assert [(row.transaction_id, row.split_line) for row in rows] == [
        (2, None),
        (1, None),
        (5, 1),
    ]


def test_budget_renderer_compares_actual_with_budget(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    data = bytearray(_grocery_report())
    component_start = 16 + 8 + 0x78
    struct.pack_into("<I", data, component_start + 0x46, 20)
    struct.pack_into("<H", data, component_start + 0xB6, 7)
    source.write_bytes(data)
    _materialize_report(database, source)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO budgets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (7, "Test budget", "2024-01-01", 2024, 1, 1, 0, 100, 0x0010, 0, "-25.00", "0.00"),
        )
        connection.executescript(
            """
            ALTER TABLE budgets ADD COLUMN budget_amount_cents INTEGER;
            UPDATE budgets SET budget_amount_cents = CAST(ROUND(budget_amount * 100) AS INTEGER);
            CREATE VIEW budget_lines AS
            SELECT b.budget_qid, b.year, b.month, b.item_index, b.target_kind,
                   (b.flags & 0x0010) <> 0 AS is_budgeted,
                   (b.flags & 0x0020) <> 0 AS is_parent_rollup,
                   (b.flags & 0x8000) <> 0 AS is_everything_else,
                   (b.flags & 0x1000) <> 0 AS is_income, 0 AS is_whole_parent,
                   b.target_qdb_handle,
                   c.name AS category_name, NULL AS account_name, NULL AS paycheck_name,
                   b.budget_amount_cents
            FROM budgets AS b LEFT JOIN categories AS c ON c.qdb_handle = b.target_qdb_handle;
            """
        )
    output = tmp_path / "budget.tsv"

    assert reproduce_saved_report(database, GROCERY_REPORT_NAME, output) == 1
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))

    assert rows[0] == ["Period", "Section", "Line", "Actual", "Budget", "Difference"]
    assert rows[1][:3] == ["Total", "Expense", "Food"]
    # Two Food transactions (10.00, 5.00) and a Food split line (2.00).
    assert rows[1][3:] == ["17.00", "25.00", "8.00"]


def test_reproduce_saved_report_rejects_unknown_type4_transfer_setting(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    data = bytearray(_grocery_report())
    component_start = 16 + 8 + 0x78
    struct.pack_into("<H", data, component_start + 0xB2, 99)
    source.write_bytes(data)
    _materialize_report(database, source)
    source.unlink()

    with sqlite3.connect(database) as connection:
        with pytest.raises(UnsupportedReportError, match="unsupported transfer setting"):
            reproduce_type4_transactions(connection, GROCERY_REPORT_NAME)


def test_renderer_registry_exposes_type4_renderer():
    renderer = get_report_renderer(4)

    assert renderer.report_type == 4
    assert supported_report_types() == (1, 2, 4, 7, 9, 11, 13, 14, 20, 22, 29, 32, 47, 55)


def _capital_gains_database(tmp_path):
    """A saved Capital Gains report (type 11) over synthetic investment history."""
    database = tmp_path / "capital-gains.sqlite"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO metadata VALUES ('export_date', '2025-12-31');
            """
        )
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_grocery_report())
    _materialize_report(database, source)
    source.unlink()
    with sqlite3.connect(database) as connection:
        component_id = connection.execute("SELECT id FROM report_components").fetchone()[0]
        connection.executescript(
            f"""
            UPDATE report_components SET name = 'Capital gains test', report_type = 11, transfer_mode_code = 1,
                date_range = 'Year to date', account_filter_mode = 'Only selected accounts',
                category_filter_mode = 'Include values with any categories',
                status_filter_all = 1 WHERE id = {component_id};
            UPDATE reports SET next_record_qid = NULL WHERE id =
                (SELECT report_id FROM report_components WHERE id = {component_id});
            DELETE FROM report_filter_values;
            DELETE FROM report_filter_groups;
            INSERT INTO report_filter_groups VALUES (1, {component_id}, 6, 'account', 64, 1);
            INSERT INTO report_filter_values(filter_group_id, slot, entity_ref, entity_name,
                catalog_type) VALUES (1, 0, 10, 'Brokerage', 8);
            CREATE TABLE accounts(id INTEGER PRIMARY KEY, name TEXT, qdb_handle INTEGER,
                record_qid INTEGER);
            INSERT INTO accounts VALUES (1, 'Brokerage', 10, 1), (2, 'Other', 11, 1);
            CREATE TABLE securities(id INTEGER PRIMARY KEY, name TEXT, symbol TEXT,
                security_type TEXT, uses_average_cost INTEGER);
            INSERT INTO securities VALUES (1, 'Fund', 'FND', 'Mutual Fund', 0),
                (2, 'Average Fund', 'AVG', 'Mutual Fund', 1);
            CREATE TABLE investment_transactions(id INTEGER PRIMARY KEY, account_id INTEGER,
                transaction_id INTEGER, register_key INTEGER, transaction_date TEXT,
                transaction_type TEXT, security_id INTEGER, shares TEXT,
                transaction_amount TEXT, is_shares_transfer_out INTEGER, acquired_date TEXT,
                cost_basis_amount TEXT);
            CREATE TABLE security_lot_sales(acquisition_transaction_id INTEGER,
                closing_transaction_id INTEGER, seq INTEGER, entry_index INTEGER,
                shares_in_lot_terms TEXT, shares_in_close_terms TEXT);
            """
        )
        connection.executemany(
            "INSERT INTO investment_transactions(account_id, transaction_id, register_key,"
            " transaction_date, transaction_type, security_id, shares, transaction_amount,"
            " is_shares_transfer_out, acquired_date, cost_basis_amount)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 101, 1, "2024-01-10", "Bought", 1, "10", "-100.00", 0, None, None),
                # Added on the leap day; the lot keeps its acquired date and basis.
                (1, 102, 2, "2024-03-01", "Added", 1, "5", "0.00", 0, "2024-02-29", "60.00"),
                (1, 103, 3, "2025-02-28", "Sold", 1, "-12", "180.00", 0, None, None),
                (1, 104, 4, "2025-03-01", "Sold", 1, "-3", "45.00", 0, None, None),
                (1, 105, 5, "2025-04-01", "Bought", 1, "4", "-40.00", 0, None, None),
                (1, 106, 6, "2025-07-01", "Removed", 1, "-4", "0.00", 0, None, "-40.00"),
                (1, 107, 7, "2025-08-01", "Bought", 1, "3", "-30.00", 0, None, None),
                (1, 108, 8, "2025-09-01", "Removed", 1, "-3", "0.00", 1, None, "-30.00"),
                (1, 201, 9, "2024-01-01", "Bought", 2, "10", "-100.00", 0, None, None),
                # A 2-for-1 split doubles the open lot; its basis stays at 100.00.
                (1, 202, 10, "2025-01-15", "StkSplit", 2, "2", "0.00", 0, None, None),
                (1, 204, 15, "2025-02-03", "Bought", 2, "10", "-200.00", 0, None, None),
                (1, 203, 11, "2025-06-01", "Sold", 2, "-5", "75.00", 0, None, None),
                (2, 301, 12, "2024-01-01", "Bought", 1, "1", "-10.00", 0, None, None),
                (2, 302, 13, "2025-02-01", "Sold", 1, "-1", "12.00", 0, None, None),
            ],
        )
    return database


def test_capital_gains_lots_follow_fifo_leap_day_removed_and_splits(tmp_path):
    database = _capital_gains_database(tmp_path)
    output = tmp_path / "capital-gains.tsv"

    assert reproduce_saved_report(database, "Capital gains test", output) == 5
    with output.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))

    assert rows[0] == [
        "Term",
        "Account",
        "Security",
        "Symbol",
        "Shares",
        "Bought",
        "Sold",
        "Gross Proceeds",
        "Cost Basis",
        "Realized Gain/Loss",
        "Gain/Loss %",
    ]
    assert rows[1:] == [
        # February 28 is not past the one-year anniversary of a February 29 lot.
        [
            "Short term",
            "Brokerage",
            "Fund",
            "FND",
            "2",
            "2024-02-29",
            "2025-02-28",
            "30.00",
            "24.00",
            "6.00",
            "25.00",
        ],
        [
            "Short term",
            "Brokerage",
            "Fund",
            "FND",
            "4",
            "2025-04-01",
            "2025-07-01",
            "40.00",
            "40.00",
            "0.00",
            "0.00",
        ],
        [
            "Long term",
            "Brokerage",
            "Average Fund",
            "AVG",
            "5",
            "2024-01-01",
            "2025-06-01",
            "75.00",
            "50.00",
            "25.00",
            "50.00",
        ],
        [
            "Long term",
            "Brokerage",
            "Fund",
            "FND",
            "10",
            "2024-01-10",
            "2025-02-28",
            "150.00",
            "100.00",
            "50.00",
            "50.00",
        ],
        # March 1 of the following year is past the anniversary.
        [
            "Long term",
            "Brokerage",
            "Fund",
            "FND",
            "3",
            "2024-02-29",
            "2025-03-01",
            "45.00",
            "36.00",
            "9.00",
            "25.00",
        ],
    ]


def test_capital_gains_prefers_saved_lot_to_fifo(tmp_path):
    database = _capital_gains_database(tmp_path)
    output = tmp_path / "capital-gains.tsv"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE investment_transactions SET shares = '-5', transaction_amount = '75.00' "
            "WHERE transaction_id = 103"
        )
        connection.execute("INSERT INTO security_lot_sales VALUES (102, 103, 0, 0, '5', '5')")

    reproduce_saved_report(database, "Capital gains test", output)

    with output.open(newline="", encoding="utf-8") as stream:
        rows = [
            row for row in csv.DictReader(stream, delimiter="\t") if row["Sold"] == "2025-02-28"
        ]
    assert [
        (row["Bought"], row["Shares"], row["Cost Basis"], row["Realized Gain/Loss"]) for row in rows
    ] == [("2024-02-29", "5", "60.00", "15.00")]


def _add_investments(database, *entries):
    """Append (account, txn, key, date, action, security, shares, amount, out, acquired, basis)."""
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO investment_transactions(account_id, transaction_id, register_key,"
            " transaction_date, transaction_type, security_id, shares, transaction_amount,"
            " is_shares_transfer_out, acquired_date, cost_basis_amount)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            entries,
        )


def _render_gains(database, tmp_path):
    output = tmp_path / "out.tsv"
    reproduce_saved_report(database, "Capital gains test", output)
    with output.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def _lines(rows, symbol):
    return [
        (r["Term"], r["Shares"], r["Bought"], r["Sold"], r["Gross Proceeds"], r["Cost Basis"])
        for r in rows
        if r["Symbol"] == symbol
    ]


def test_capital_gains_return_of_capital_lowers_open_lot_basis_by_shares(tmp_path):
    database = _capital_gains_database(tmp_path)
    # 5.00 returned over 15 open shares: 3.33 to the 10-share lot, the remainder to the last.
    _add_investments(
        database, (1, 401, 14, "2024-06-01", "RtrnCap", 1, "0", "-5.00", 0, None, "-5.00")
    )

    rows = _lines(_render_gains(database, tmp_path), "FND")

    assert ("Long term", "10", "2024-01-10", "2025-02-28", "150.00", "96.67") in rows
    assert ("Short term", "2", "2024-02-29", "2025-02-28", "30.00", "23.33") in rows
    assert ("Long term", "3", "2024-02-29", "2025-03-01", "45.00", "35.00") in rows


def test_capital_gains_return_of_capital_above_a_lot_basis_raises(tmp_path):
    database = _capital_gains_database(tmp_path)
    _add_investments(
        database, (1, 401, 14, "2024-06-01", "RtrnCap", 1, "0", "-500.00", 0, None, "-500.00")
    )

    with pytest.raises(UnsupportedReportError, match="RtrnCap on 2024-06-01 exceeds"):
        reproduce_saved_report(database, "Capital gains test", tmp_path / "out.tsv")


def test_capital_gains_espp_lots_follow_underlying_splits_in_the_same_account(tmp_path):
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE securities ADD COLUMN underlying_security_id INTEGER")
        connection.execute("INSERT INTO securities VALUES (3, 'Gadget', 'GDG', 'Stock', 0, NULL)")
        connection.execute("INSERT INTO securities VALUES (4, 'Gadget ESPP', 'GDG', 'ESPP', 0, 3)")
    _add_investments(
        database,
        (1, 501, 20, "2024-01-10", "Bought", 4, "10", "-100.00", 0, None, None),
        # Splits of the underlying in the same account apply. Other accounts and other
        # actions of the underlying do not.
        (1, 502, 21, "2024-06-01", "StkSplit", 3, "2", "0.00", 0, None, None),
        (2, 503, 22, "2024-06-02", "StkSplit", 3, "10", "0.00", 0, None, None),
        (1, 504, 23, "2024-06-03", "Bought", 3, "7", "-70.00", 0, None, None),
        (1, 505, 24, "2024-09-01", "Bought", 4, "5", "-100.00", 0, None, None),
        (1, 506, 25, "2025-03-01", "Sold", 4, "-25", "300.00", 0, None, None),
    )

    assert _lines(_render_gains(database, tmp_path), "GDG") == [
        ("Short term", "5", "2024-09-01", "2025-03-01", "60.00", "100.00"),
        ("Long term", "20", "2024-01-10", "2025-03-01", "240.00", "100.00"),
    ]


def test_capital_gains_espp_without_underlying_in_the_export_raises(tmp_path):
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("INSERT INTO securities VALUES (4, 'Gadget ESPP', 'GDG', 'ESPP', 0)")
    _add_investments(
        database,
        (1, 501, 20, "2024-01-10", "Bought", 4, "10", "-100.00", 0, None, None),
        (1, 506, 25, "2025-03-01", "Sold", 4, "-10", "300.00", 0, None, None),
    )

    with pytest.raises(UnsupportedReportError, match="ESPP GDG lots are not modelled"):
        reproduce_saved_report(database, "Capital gains test", tmp_path / "out.tsv")


def test_capital_gains_average_cost_dividend_shares_open_a_lot_with_no_cost(tmp_path):
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO securities VALUES (6, 'Cash Fund', 'CSH', 'Mutual Fund', 1)"
        )
    _add_investments(
        database,
        (1, 601, 20, "2025-01-22", "Bought", 6, "2000", "-2000.00", 0, None, None),
        (1, 602, 21, "2025-03-25", "Div", 6, "0.01", "0.01", 0, None, "0.01"),
        (1, 603, 22, "2025-03-25", "Sold", 6, "-2000.01", "2000.01", 0, None, None),
    )

    assert _lines(_render_gains(database, tmp_path), "CSH") == [
        ("Short term", "2000", "2025-01-22", "2025-03-25", "2000.00", "1999.99"),
        ("Short term", "0.01", "2025-03-25", "2025-03-25", "0.01", "0.01"),
    ]


def test_capital_gains_dividend_shares_of_a_fifo_security_are_not_modelled(tmp_path):
    database = _capital_gains_database(tmp_path)
    _add_investments(
        database,
        (1, 601, 20, "2025-01-22", "Bought", 1, "20", "-20.00", 0, None, None),
        (1, 602, 21, "2025-03-25", "Div", 1, "0.01", "0.01", 0, None, "0.01"),
        (1, 603, 22, "2025-03-26", "Sold", 1, "-1", "1.00", 0, None, None),
    )

    with pytest.raises(UnsupportedReportError, match="Div on 2025-03-25 is not modelled"):
        reproduce_saved_report(database, "Capital gains test", tmp_path / "out.tsv")


def test_capital_gains_sale_beyond_its_lots_takes_the_rest_from_a_later_added_lot(tmp_path):
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO securities VALUES (5, 'Late Fund', 'LTE', 'Mutual Fund', 0)"
        )
    _add_investments(
        database,
        (1, 701, 20, "2024-01-10", "Bought", 5, "10", "-100.00", 0, None, None),
        # Sells 12 of 10 held: 100.00 for the held lot plus 24.00 for 2 of the next Added lot.
        (1, 702, 21, "2025-01-10", "Sold", 5, "-12", "180.00", 0, None, "-124.00"),
        (1, 703, 22, "2025-01-15", "Added", 5, "5", "0.00", 0, "2025-01-15", "60.00"),
        (1, 704, 23, "2025-06-01", "Sold", 5, "-3", "45.00", 0, None, "-36.00"),
    )

    assert _lines(_render_gains(database, tmp_path), "LTE") == [
        ("Short term", "10", "2024-01-10", "2025-01-10", "150.00", "100.00"),
        ("Short term", "2", "2025-01-15", "2025-01-10", "30.00", "24.00"),
        ("Short term", "3", "2025-01-15", "2025-06-01", "45.00", "36.00"),
    ]


def test_capital_gains_leaves_out_shares_no_lot_covers(tmp_path):
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO securities VALUES (5, 'Late Fund', 'LTE', 'Mutual Fund', 0)"
        )
    _add_investments(
        database,
        (1, 701, 20, "2024-01-10", "Bought", 5, "10", "-100.00", 0, None, None),
        # Sells 12: 10 held, 1 from the next Added lot, 1 that no lot covers. The stored
        # basis does not match the lots, as in Quicken's own data.
        (1, 702, 21, "2025-01-10", "Sold", 5, "-12", "180.00", 0, None, "-130.00"),
        (1, 703, 22, "2025-01-15", "Added", 5, "1", "0.00", 0, "2025-01-15", "12.00"),
    )
    assert _lines(_render_gains(database, tmp_path), "LTE") == [
        ("Short term", "10", "2024-01-10", "2025-01-10", "150.00", "100.00"),
        ("Short term", "1", "2025-01-15", "2025-01-10", "15.00", "12.00"),
    ]

    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM investment_transactions WHERE transaction_id = 703")
    assert _lines(_render_gains(database, tmp_path), "LTE") == [
        ("Short term", "10", "2024-01-10", "2025-01-10", "150.00", "100.00"),
    ]


def test_capital_gains_ignores_shares_missing_from_a_sale_worth_under_half_a_cent(tmp_path):
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO securities VALUES (5, 'Late Fund', 'LTE', 'Mutual Fund', 0)"
        )
    _add_investments(
        database,
        (1, 701, 20, "2024-01-10", "Bought", 5, "10", "-100.00", 0, None, None),
        (1, 702, 21, "2025-02-01", "Sold", 5, "-10.0000001", "150.00", 0, None, None),
    )

    assert _lines(_render_gains(database, tmp_path), "LTE") == [
        ("Long term", "10", "2024-01-10", "2025-02-01", "150.00", "100.00")
    ]


def test_capital_gains_zero_share_sale_and_short_sale_have_no_line(tmp_path):
    database = _capital_gains_database(tmp_path)
    _add_investments(database, (1, 701, 20, "2025-01-05", "SoldX", 1, "0", "0.00", 0, None, "0.00"))
    assert len(_render_gains(database, tmp_path)) == 5

    _add_investments(
        database, (1, 702, 21, "2025-01-06", "ShtSell", 1, "-1", "10.00", 0, None, "-10.00")
    )
    assert len(_render_gains(database, tmp_path)) == 5


def _investment_transactions_database(tmp_path):
    """A saved Investment Transactions report (type 9) over one selected account."""
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            UPDATE report_components SET name = 'Investment test', report_type = 9;
            DROP TABLE investment_transactions;
            ALTER TABLE accounts ADD COLUMN account_type TEXT;
            UPDATE accounts SET account_type = 'Investing';
            INSERT INTO accounts VALUES (3, 'Checking', 12, 1, 'Banking');
            CREATE TABLE transactions(id INTEGER PRIMARY KEY, account_id INTEGER,
                transaction_date TEXT, amount TEXT, category TEXT, memo TEXT,
                commission TEXT, transfer_account TEXT);
            CREATE TABLE investment_transactions(transaction_id INTEGER, transaction_type TEXT,
                security_id INTEGER, shares TEXT, price TEXT, transaction_amount TEXT,
                cash_basis_leg TEXT, cash_remainder_leg TEXT, cash_transfer_leg TEXT,
                transfer_account_id INTEGER);
            CREATE TABLE investment_account_balance_periods(account_id INTEGER,
                balance_date TEXT, next_balance_date TEXT, cash_balance TEXT,
                investment_value TEXT);
            INSERT INTO investment_account_balance_periods VALUES
                (1, '2024-06-01', '2025-03-01', '50.00', '200.00'),
                (1, '2025-03-01', NULL, '70.00', '260.00'),
                (2, '2024-06-01', NULL, '999.00', '999.00');
            """
        )
        # (id, account, date, action, security, shares, price, amount, 0x0f8 cash legs, memo,
        #  commission, transfer account)
        entries = [
            (
                1,
                1,
                "2025-01-05",
                "Bought",
                1,
                "2",
                "10.4",
                "-20.80",
                ("-20.80", "0.00", "0.00"),
                None,
                None,
                None,
            ),
            (2, 1, "2025-01-05", None, None, None, None, "0.00", None, None, None, "Brokerage"),
            (
                3,
                1,
                "2025-02-01",
                "Sold",
                1,
                "-1",
                "12",
                "11.90",
                ("10.40", "1.50", "0.00"),
                "Trim",
                "0.10",
                None,
            ),
            (
                4,
                1,
                "2025-02-01",
                "Sold",
                1,
                "-0.5",
                "12",
                "6.00",
                ("0.00", "6.00", "0.00"),
                None,
                None,
                None,
            ),
            (
                5,
                1,
                "2025-02-10",
                "ReinvDiv",
                1,
                "0.25",
                "12",
                "3.00",
                ("-3.00", "3.00", "0.00"),
                None,
                None,
                None,
            ),
            (
                6,
                1,
                "2025-03-01",
                "Added",
                1,
                "5",
                "8",
                "-60.00",
                ("-40.00", "0.00", "40.00"),
                "In",
                None,
                None,
            ),
            (
                7,
                1,
                "2025-03-01",
                "Removed",
                1,
                "-1",
                "0",
                "9.00",
                ("0.00", "0.00", "0.00"),
                None,
                None,
                None,
            ),
            (
                8,
                1,
                "2025-03-02",
                "XIn",
                None,
                "0",
                "0",
                "100.00",
                ("0.00", "100.00", "0.00"),
                None,
                None,
                None,
            ),
            (
                9,
                1,
                "2025-03-03",
                "IntIncX",
                None,
                "0",
                "0",
                "1.50",
                ("0.00", "1.50", "-1.50"),
                None,
                None,
                None,
            ),
            (
                10,
                1,
                "2025-03-04",
                "SoldX",
                1,
                "-2",
                "15",
                "30.00",
                ("24.00", "6.00", "-30.00"),
                None,
                None,
                None,
            ),
            (
                11,
                1,
                "2025-03-05",
                "Bought",
                1,
                "1",
                "10",
                "-10.05",
                ("-10.00", "-0.05", "0.00"),
                None,
                None,
                None,
            ),
            (
                12,
                1,
                "2024-12-31",
                "Bought",
                1,
                "1",
                "10",
                "-10.00",
                ("-10.00", "0.00", "0.00"),
                None,
                None,
                None,
            ),
            (
                13,
                2,
                "2025-03-05",
                "Bought",
                1,
                "1",
                "10",
                "-10.00",
                ("-10.00", "0.00", "0.00"),
                None,
                None,
                None,
            ),
        ]
        for (
            ref,
            account,
            day,
            action,
            security,
            shares,
            price,
            amount,
            legs,
            memo,
            commission,
            transfer,
        ) in entries:
            category = "Fees" if ref == 2 else "_IntInc" if action == "IntIncX" else None
            connection.execute(
                "INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ref, account, day, amount, category, memo, commission, transfer),
            )
            if action:
                connection.execute(
                    "INSERT INTO investment_transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ref,
                        action,
                        security,
                        shares,
                        price,
                        amount,
                        *legs,
                        None if action not in ("XIn", "IntIncX", "SoldX") else 3,
                    ),
                )
    return database


def test_investment_transactions_render_continuation_total_and_balance_rows(tmp_path):
    database = _investment_transactions_database(tmp_path)
    output = tmp_path / "investment.tsv"

    assert reproduce_saved_report(database, "Investment test", output) == 22
    with output.open(newline="", encoding="utf-8") as stream:
        rows = ["|".join(row).rstrip("|") for row in csv.reader(stream, delimiter="\t")]

    assert rows == [
        "Date|Account|Action|Security|Symbol|Category|Memo|Quote/Price|Shares|Commission"
        "|Cash|Amount Invested|Cash+Invest",
        "BALANCE 2024-12-31|||||||||0.00|50.00|200.00|250.00",
        "2025-01-05|Brokerage|Bought|Fund|FND|||10.400|2.000||-20.80|20.80",
        # A zero-amount cash entry prints blank.
        "2025-01-05|Brokerage|Cash|-Cash-||[Brokerage]",
        "2025-02-01|Brokerage|Sold|Fund|FND||Trim|12.000|-1.000|0.10|10.40|-10.40",
        "||||FND|_RlzdGain|Trim||||1.50|0.00|1.50",
        # A sale out of lots with no basis prints 0.00 basis and the whole gain.
        "2025-02-01|Brokerage|Sold|Fund|FND|||12.000|-0.500||0.00|0.00",
        "||||FND|_RlzdGain|||||6.00|0.00|6.00",
        "2025-02-10|Brokerage|ReinvDiv|Fund|FND|||12.000|0.250||-3.00|3.00",
        "||||FND|_DivInc|||||3.00||3.00",
        "2025-03-01|Brokerage|Added|Fund|FND|[Brokerage]|In|8.000|5.000||-40.00|40.00",
        "||||FND|[Brokerage]|In||||40.00||40.00",
        "2025-03-01|Brokerage|Removed|Fund|FND|[Brokerage]|||-1.000",
        "2025-03-02|Brokerage|XIn|-Cash-||[Checking]|||||100.00||100.00",
        "2025-03-03|Brokerage|IntIncX|-Cash-||_IntInc|||||1.50||1.50",
        "|||||[Checking]|||||-1.50||-1.50",
        "2025-03-04|Brokerage|SoldX|Fund|FND|[Checking]||15.000|-2.000||24.00|-24.00",
        "||||FND|_RlzdGain|||||6.00|0.00|6.00",
        "||||FND|[Checking]|||||-30.00|0.00|-30.00",
        "2025-03-05|Brokerage|Bought|Fund|FND|||10.000|1.000||-10.00|10.00",
        "||||FND||||||0.00|0.00",
        "TOTAL 2025-01-01 - 2025-12-31|||||||||0.10|87.10|39.40|126.50",
        "BALANCE 2025-12-31|||||||||0.00|70.00|260.00|330.00",
    ]


def _performance_database(tmp_path):
    """A saved Investment Performance report (type 22) over two synthetic investing accounts."""
    database = _capital_gains_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            UPDATE report_components SET name = 'Performance test', report_type = 22;
            DROP TABLE investment_transactions;
            ALTER TABLE accounts ADD COLUMN account_type TEXT;
            UPDATE accounts SET account_type = 'Investing';
            CREATE TABLE transactions(id INTEGER PRIMARY KEY, account_id INTEGER,
                transaction_date TEXT, amount TEXT, security_id INTEGER);
            CREATE TABLE investment_transactions(id INTEGER PRIMARY KEY, account_id INTEGER,
                transaction_id INTEGER, transaction_date TEXT, transaction_type TEXT,
                security_id INTEGER, shares TEXT, cash_transfer_leg TEXT,
                is_shares_transfer_out INTEGER);
            CREATE TABLE investment_account_balance_periods(account_id INTEGER,
                balance_date TEXT, next_balance_date TEXT, cash_balance TEXT);
            CREATE TABLE investment_position_balance_periods(account_id INTEGER,
                security_id INTEGER, balance_date TEXT, next_balance_date TEXT, shares TEXT,
                price TEXT, market_value TEXT);
            CREATE TABLE security_prices(security_id INTEGER, price_date TEXT, price TEXT);
            INSERT INTO security_prices VALUES (7, '2025-06-30', '50.00'),
                (8, '2025-05-01', '33.335');
            -- Brokerage holds cash only: 1,000.00 at the start, 2,300.00 at the end.
            INSERT INTO investment_account_balance_periods VALUES
                (1, '2024-06-01', '2025-12-31', '1000.00'),
                (1, '2025-12-31', NULL, '2300.00'),
                (2, '2024-06-01', NULL, '0.00');
            -- Other is empty at the start and holds 3 shares at 40.1015 at the end.
            INSERT INTO investment_position_balance_periods VALUES
                (2, 8, '2025-05-01', NULL, '3', '40.1015', '120.30');
            INSERT INTO transactions VALUES (11, 1, '2025-07-01', '500.00', NULL),
                (12, 1, '2025-07-01', '0.00', 7), (13, 1, '2025-08-01', '9.00', 7),
                (14, 1, '2025-09-01', '-100.00', NULL), (21, 2, '2025-05-01', '0.00', 8),
                (22, 2, '2025-06-01', '0.00', NULL);
            INSERT INTO investment_transactions VALUES
                (1, 1, 11, '2025-07-01', 'XIn', NULL, '0', '500.00', 0),
                (2, 1, 12, '2025-07-01', 'Added', 7, '10', '0.00', 0),
                (3, 1, 13, '2025-08-01', 'Div', 7, '0', '0.00', 0),
                (4, 2, 21, '2025-05-01', 'Added', 8, '3', '0.00', 0),
                (5, 2, 22, '2025-06-01', 'IntIncX', NULL, '0', '-1.50', 0);
            """
        )
    return database


def _performance_rows(database, tmp_path):
    output = tmp_path / "performance.tsv"
    reproduce_saved_report(database, "Performance test", output)
    with output.open(newline="", encoding="utf-8") as stream:
        return list(csv.reader(stream, delimiter="\t"))


def test_performance_counts_cash_shares_and_register_flows_but_not_income(tmp_path):
    rows = _performance_rows(_performance_database(tmp_path), tmp_path)

    # XIn 500, 10 shares in at the prior close 50.00, and a register-only withdrawal of
    # 100. The dividend stays inside the account value. IRR 0.2777.
    assert rows[0] == ["Account", "Investments", "Returns", "Avg. Annual Return"]
    assert rows[1:] == [
        ["Brokerage", "2000.00", "2400.00", "27.77"],
        ["Overall Total", "2000.00", "2400.00", "27.77"],
    ]


def test_performance_overall_total_combines_selected_accounts(tmp_path):
    database = _performance_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO report_filter_values(filter_group_id, slot, entity_ref, entity_name,"
            " catalog_type) VALUES (1, 1, 11, 'Other', 8)"
        )

    rows = _performance_rows(database, tmp_path)

    # Other: 3 shares transferred in at 33.335 are cut to 100.00, not rounded to 100.01.
    # Its end value 3 x 40.1015 is rounded once to 120.30. The interest paid out through
    # the transfer leg is a 1.50 outflow.
    assert [row[:3] for row in rows[1:]] == [
        ["Brokerage", "2000.00", "2400.00"],
        ["Other", "100.00", "121.80"],
        ["Overall Total", "2100.00", "2521.80"],
    ]
    assert all(row[3] for row in rows[1:])


def test_performance_rejects_non_account_filters(tmp_path):
    database = _performance_database(tmp_path)
    with sqlite3.connect(database) as connection:
        component_id = connection.execute("SELECT id FROM report_components").fetchone()[0]
        connection.execute(
            "INSERT INTO report_filter_groups VALUES (2, ?, 7, 'category', 64, 1)", (component_id,)
        )
        connection.execute(
            "INSERT INTO report_filter_values(filter_group_id, slot, entity_ref, entity_name,"
            " catalog_type) VALUES (2, 0, 5, 'Food', 1)"
        )

    with pytest.raises(UnsupportedReportError, match="only account filters"):
        reproduce_saved_report(database, "Performance test", tmp_path / "out.tsv")


# (action, security, shares, price, amount, 0x0f8 cash legs, category, to Checking,
#  expected lines between the opening balance and the total)
_DAY = "2025-04-01|Brokerage"
_ONE_ACTION_CASES = [
    ("IntInc", None, "0", "0", "2.00", ("0.00", "2.00", "0.00"), "_IntInc", False,
     [f"{_DAY}|IntInc|-Cash-||_IntInc|||||2.00||2.00"]),
    ("DivX", 1, "0", "0", "3.00", ("0.00", "3.00", "-3.00"), None, True,
     [f"{_DAY}|DivX|Fund|FND|_DivInc|||||3.00||3.00", "||||FND|[Checking]|||||-3.00||-3.00"]),
    ("CGLong", 1, "0", "0", "5.00", ("0.00", "5.00", "0.00"), None, False,
     [f"{_DAY}|CGLong|Fund|FND|_LT CapGnDst|||||5.00||5.00"]),
    ("CGMid", 1, "0", "0", "4.00", ("0.00", "4.00", "0.00"), None, False,
     [f"{_DAY}|CGMid|Fund|FND|_MT CapGnDst|||||4.00||4.00"]),
    ("CGShortX", 1, "0", "0", "1.00", ("0.00", "1.00", "-1.00"), None, True,
     [f"{_DAY}|CGShortX|Fund|FND|_ST CapGnDst|||||1.00||1.00",
      "||||FND|[Checking]|||||-1.00||-1.00"]),
    ("MiscInc", 1, "0", "0", "6.00", ("0.00", "6.00", "0.00"), "Other Income", False,
     [f"{_DAY}|MiscInc|Fund|FND|Other Income|||||6.00||6.00"]),
    ("MiscExpX", None, "0", "0", "-3.00", ("0.00", "-3.00", "3.00"), "Fees", True,
     [f"{_DAY}|MiscExpX|-Cash-||Fees|||||-3.00||-3.00", "|||||[Checking]|||||3.00||3.00"]),
    ("MargInt", None, "0", "0", "-0.50", ("0.00", "-0.50", "0.00"), None, False,
     [f"{_DAY}|MargInt|-Cash-||_IntExp|||||-0.50||-0.50"]),
    ("WithdrwX", None, "0", "0", "-7.00", ("0.00", "0.00", "-7.00"), None, True,
     [f"{_DAY}|WithdrwX|-Cash-||[Checking]|||||-7.00||-7.00"]),
    ("BoughtX", 1, "2", "10", "-20.00", ("-20.00", "0.00", "20.00"), None, True,
     [f"{_DAY}|BoughtX|Fund|FND|[Checking]||10.000|2.000||-20.00|20.00",
      "||||FND|[Checking]|||||20.00|0.00|20.00"]),
    # A BoughtX that names no account prints a transfer to the account itself.
    ("BoughtX", 1, "2", "10", "-20.00", ("-20.00", "0.00", "20.00"), None, False,
     [f"{_DAY}|BoughtX|Fund|FND|[Brokerage]||10.000|2.000||-20.00|20.00",
      "||||FND|[Brokerage]|||||20.00|0.00|20.00"]),
    ("ReinvLg", 1, "0.5", "10", "5.00", ("-5.00", "5.00", "0.00"), None, False,
     [f"{_DAY}|ReinvLg|Fund|FND|||10.000|0.500||-5.00|5.00",
      "||||FND|_LT CapGnDst|||||5.00||5.00"]),
    ("ReinvInt", 1, "0.1", "10", "1.00", ("-1.00", "1.00", "0.00"), None, False,
     [f"{_DAY}|ReinvInt|Fund|FND|||10.000|0.100||-1.00|1.00",
      "||||FND|_IntInc|||||1.00||1.00"]),
    ("ShtSellX", 1, "-1", "10", "10.00", ("10.00", "0.00", "-10.00"), None, True,
     [f"{_DAY}|ShtSellX|Fund|FND|[Checking]||10.000|-1.000||10.00|-10.00",
      "||||FND|[Checking]|||||-10.00|0.00|-10.00"]),
    ("CvrShrt", 1, "1", "8", "-8.00", ("-10.00", "2.00", "0.00"), None, False,
     [f"{_DAY}|CvrShrt|Fund|FND|||8.000|1.000||-10.00|10.00",
      "||||FND|_RlzdGain|||||2.00|0.00|2.00"]),
    # Quicken stores a return of capital's amount negative; the basis leg is the cash.
    ("RtrnCap", 1, "0", "0", "-4.00", ("4.00", "0.00", "0.00"), None, False,
     [f"{_DAY}|RtrnCap|Fund|FND||||||4.00|-4.00"]),
    ("RtrnCapX", 1, "0", "0", "-4.00", ("4.00", "0.00", "-4.00"), None, True,
     [f"{_DAY}|RtrnCapX|Fund|FND|[Checking]|||||4.00|-4.00",
      "||||FND|[Checking]|||||-4.00|0.00|-4.00"]),
    ("StkSplit", 1, "2", "0", "0.00", ("0.00", "0.00", "0.00"), None, False,
     [f"{_DAY}|StkSplit|Fund|FND||||2.000"]),
]  # fmt: skip


@pytest.mark.parametrize(
    ("action", "security", "shares", "price", "amount", "legs", "category", "moved", "expected"),
    _ONE_ACTION_CASES,
    ids=[case[0] for case in _ONE_ACTION_CASES],
)
def test_investment_transactions_render_each_action(
    tmp_path, action, security, shares, price, amount, legs, category, moved, expected
):
    database = _investment_transactions_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM transactions")
        connection.execute("DELETE FROM investment_transactions")
        connection.execute(
            "INSERT INTO transactions VALUES (1, 1, '2025-04-01', ?, ?, NULL, NULL, NULL)",
            (amount, category),
        )
        connection.execute(
            "INSERT INTO investment_transactions VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (action, security, shares, price, amount, *legs, 3 if moved else None),
        )
    output = tmp_path / "investment.tsv"

    reproduce_saved_report(database, "Investment test", output)
    with output.open(newline="", encoding="utf-8") as stream:
        rows = ["|".join(row).rstrip("|") for row in csv.reader(stream, delimiter="\t")]

    assert rows[2:-2] == expected


def test_investment_transactions_reject_unmodelled_action(tmp_path):
    database = _investment_transactions_database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE investment_transactions SET transaction_type = 'Vest'")

    with pytest.raises(UnsupportedReportError, match="Vest"):
        reproduce_saved_report(database, "Investment test", tmp_path / "out.tsv")


def test_reproduce_saved_report_rejects_unregistered_report_type(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    data = bytearray(_grocery_report())
    component_start = 16 + 8 + 0x78
    struct.pack_into("<I", data, component_start + 0x46, 99)
    source.write_bytes(data)
    _materialize_report(database, source)

    with pytest.raises(UnsupportedReportError, match="no renderer registered for report type 99"):
        reproduce_saved_report(database, GROCERY_REPORT_NAME, tmp_path / "report.tsv")


GROCERY_TSV = (
    b"Date\tAccount\tPayee\tCategory\tMemo\tAmount\tTransaction ID\tSplit Line\n"
    b"2024-01-01\tAlpha\tStore\tFood\tproduce\t-5.00\t2\t\n"
    b"2024-01-02\tBeta\tMarket\tFood\tweekly\t-10.00\t1\t\n"
    b"2024-01-03\tBeta\tMarket\tFood\tsplit produce\t-2.00\t5\t1\n"
)


def _grocery_database(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_grocery_report())
    _materialize_report(database, source)
    return database


def test_reproduce_saved_report_tsv_is_the_default_format(tmp_path):
    database = _grocery_database(tmp_path)

    assert reproduce_saved_report(database, GROCERY_REPORT_NAME, tmp_path / "a.tsv") == 3
    assert reproduce_saved_report(database, GROCERY_REPORT_NAME, tmp_path / "b.tsv", "tsv") == 3
    assert (tmp_path / "a.tsv").read_bytes() == GROCERY_TSV
    assert (tmp_path / "b.tsv").read_bytes() == GROCERY_TSV


def test_reproduce_saved_report_writes_csv(tmp_path):
    database = _grocery_database(tmp_path)
    output = tmp_path / "grocery.csv"

    assert reproduce_saved_report(database, GROCERY_REPORT_NAME, output, "csv") == 3
    assert output.read_bytes().startswith(b"\xef\xbb\xbfDate,Account,")
    with output.open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.reader(stream))
    assert rows == [line.split("\t") for line in GROCERY_TSV.decode().splitlines()]


def test_csv_has_a_bom_and_tsv_does_not(tmp_path):
    table = ReportTable(("Payee", "Amount"), (("Café Zoë", Decimal("1.50")),))

    _write_report_table(table, tmp_path / "out.csv", "csv")
    _write_report_table(table, tmp_path / "out.tsv", "tsv")

    assert (tmp_path / "out.csv").read_bytes() == (
        b"\xef\xbb\xbfPayee,Amount\r\n" + "Café Zoë,1.50\r\n".encode()
    )
    assert (tmp_path / "out.tsv").read_bytes() == ("Payee\tAmount\nCafé Zoë\t1.50\n".encode())


def test_reproduce_saved_report_writes_xlsx(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    database = _grocery_database(tmp_path)
    output = tmp_path / "grocery.xlsx"

    assert reproduce_saved_report(database, GROCERY_REPORT_NAME, output, "xlsx") == 3
    sheet = openpyxl.load_workbook(output).active
    assert list(sheet.iter_rows(values_only=True)) == [
        (
            "Date",
            "Account",
            "Payee",
            "Category",
            "Memo",
            "Amount",
            "Transaction ID",
            "Split Line",
        ),
        (datetime(2024, 1, 1), "Alpha", "Store", "Food", "produce", -5, 2, None),
        (datetime(2024, 1, 2), "Beta", "Market", "Food", "weekly", -10, 1, None),
        (datetime(2024, 1, 3), "Beta", "Market", "Food", "split produce", -2, 5, 1),
    ]
    assert sheet.title == "grocery_expenses"
    assert sheet["A2"].is_date
    assert sheet["A2"].number_format == "yyyy-mm-dd"
    assert sheet["F2"].number_format == "0.00"


def test_write_report_table_keeps_xlsx_types(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    table = ReportTable(
        ("Name", "Amount", "Count", "Flag", "Empty"),
        (("=SUM(A1)", Decimal("12.50"), 3, True, None), ("007", Decimal("-0.10"), 0, False, "")),
    )
    output = tmp_path / "table.xlsx"

    assert _write_report_table(table, output, "xlsx") == 2
    sheet = openpyxl.load_workbook(output).active
    assert sheet["A2"].data_type == "s"
    assert list(sheet.iter_rows(min_row=2, values_only=True)) == [
        ("=SUM(A1)", 12.5, 3, True, None),
        ("007", -0.1, 0, False, None),
    ]


def test_xlsx_keeps_period_labels_and_date_like_text_as_text(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    table = ReportTable(("Period", "Memo"), (("2024-01", "2024-01-31"), ("Total", "")))
    output = tmp_path / "periods.xlsx"

    _write_report_table(table, output, "xlsx", "Monthly: Q1/Q2")
    sheet = openpyxl.load_workbook(output).active
    assert sheet.title == "monthly_q1_q2"
    assert [cell.data_type for cell in sheet[2]] == ["s", "s"]
    assert list(sheet.iter_rows(min_row=2, values_only=True)) == [
        ("2024-01", "2024-01-31"),
        ("Total", None),
    ]


@pytest.mark.parametrize(
    ("report_name", "sheet_name"),
    [
        ("Grocery expenses", "grocery_expenses"),
        ("  [Net]: worth*?/\\ 2024  ", "net_worth_2024"),
        ("Café -- Zoë's", "café_zoë_s"),
        ("A" * 40, "a" * 31),
        ("Spending by payee - last thirty days", "spending_by_payee_last_thirty_d"),
        ("x" * 30 + " tail", "x" * 30),
        ("", "report"),
        ("***", "report"),
        ("snake__case_", "snake_case"),
    ],
)
def test_xlsx_sheet_name(report_name, sheet_name):
    assert xlsx_sheet_name(report_name) == sheet_name
    assert len(sheet_name) <= 31
    assert not set("[]:*?/\\") & set(sheet_name)


def test_write_report_table_rejects_unknown_format(tmp_path):
    table = ReportTable(("A",), ())

    with pytest.raises(ValueError, match="unknown output format"):
        _write_report_table(table, tmp_path / "out.json", "json")


def test_xlsx_without_openpyxl_explains_how_to_install(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    table = ReportTable(("A",), ())

    with pytest.raises(ImportError, match="needs openpyxl"):
        _write_report_table(table, tmp_path / "out.xlsx", "xlsx")


def test_balance_columns_follow_quicken():
    from qdf_tools.report_reproduction import _balance_points

    monthly = _definition(interval="Month")
    yearly = _definition(interval="Year")

    assert _balance_points(monthly, "2025-12-15", "2026-02-14") == [
        date(2025, 12, 14),
        date(2025, 12, 31),
        date(2026, 1, 31),
        date(2026, 2, 14),
    ]
    assert _balance_points(yearly, "2020-01-01", "2021-12-31") == [
        date(2019, 12, 31),
        date(2020, 12, 31),
        date(2021, 12, 31),
    ]


def test_last_12_months_starts_the_day_after_a_year_ago(tmp_path):
    from qdf_tools.report_reproduction import _type4_date_bounds

    with sqlite3.connect(_database(tmp_path)) as connection:
        component = _definition(date_range="Last 12 months")
        assert _type4_date_bounds(connection, component) == ("2023-01-05", "2024-01-04")


def test_custom_to_date_ends_on_the_extract_date(tmp_path):
    from qdf_tools.report_reproduction import _type4_date_bounds

    with sqlite3.connect(_database(tmp_path)) as connection:
        component = _definition(date_range="Custom to date", custom_start_date=date(2020, 1, 1))
        assert _type4_date_bounds(connection, component) == ("2020-01-01", "2024-01-04")


def test_new_categories_follow_quicken_selection_rules():
    from qdf_tools.report_reproduction import _report_category_filter

    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE categories(name TEXT, qdb_handle INTEGER)")
    connection.executemany(
        "INSERT INTO categories VALUES (?, ?)", [("Old", 10), ("Skip", 11), ("New", 20)]
    )
    skip = QdbReportFilterGroup(7, "category", 1, (11,))
    empty = QdbReportFilterGroup(7, "category", 0, ())

    def component(group, mode, as_saved):
        return _definition(
            category_filter_mode=mode,
            filter_groups={7: group},
            next_catalog_handle=15,
            as_saved=as_saved,
        )

    except_selected = _report_category_filter(
        connection, component(skip, "All categories except selected", False)
    )
    assert except_selected.names == {"Old"}
    any_category = component(empty, "Include values with any categories", False)
    assert _report_category_filter(connection, any_category).mode == "all"
    any_as_saved = component(empty, "Include values with any categories", True)
    assert _report_category_filter(connection, any_as_saved).names == {"New"}


def test_budget_months_prorate_by_day():
    from qdf_tools.report_reproduction import _budget_periods, _month_overlap

    assert _month_overlap(2026, 12, date(2026, 12, 1), date(2026, 12, 14)) == Decimal(14) / 31
    assert _month_overlap(2026, 11, date(2026, 12, 1), date(2026, 12, 14)) == 0
    monthly = _definition(interval="Month")
    assert _budget_periods(monthly, date(2026, 11, 20), date(2026, 12, 14)) == [
        ("2026-11", date(2026, 11, 20), date(2026, 11, 30)),
        ("2026-12", date(2026, 12, 1), date(2026, 12, 14)),
    ]
    assert _budget_periods(_definition(), date(2026, 1, 1), date(2026, 6, 30)) == [
        ("Total", date(2026, 1, 1), date(2026, 6, 30))
    ]


def test_balance_report_sums_loan_registers_and_drops_all_zero_accounts(tmp_path):
    from qdf_tools import report_reproduction as rr
    from qdf_tools.sqlite_export import write_transactions

    database = tmp_path / "export.sqlite"
    write_transactions(database, [], accounts=[("Car Loan", "Loan"), ("Old Loan", "Loan")])
    with sqlite3.connect(database) as db:
        for account, day, cents in (
            ("Car Loan", "2020-06-01", -100000),  # opening balance row
            ("Car Loan", "2021-03-01", 40000),  # principal payment
            ("Car Loan", "2022-03-01", 60000),  # payoff
            ("Old Loan", "2019-01-01", -5000),
            ("Old Loan", "2019-02-01", 5000),
        ):
            db.execute(
                "INSERT INTO transactions(account_id, transaction_date, amount) "
                "SELECT id, ?, ? FROM accounts WHERE name = ?",
                (day, f"{cents / 100:.2f}", account),
            )
        component = _definition(
            report_type=2,
            interval="Year",
            date_range="Custom range",
            custom_start_date=date(2020, 1, 1),
            custom_end_date=date(2022, 12, 31),
        )

        table = rr._render_balance_report(db, component)

    assert [(day, account, str(balance)) for day, account, _, balance in table.rows] == [
        ("2019-12-31", "Car Loan", "0"),
        ("2020-12-31", "Car Loan", "-1000"),
        ("2021-12-31", "Car Loan", "-600"),
        ("2022-12-31", "Car Loan", "0"),
    ]


def test_budget_paycheck_actual_is_the_deposit_less_budgeted_split_lines(tmp_path):
    database = _database(tmp_path)
    source = tmp_path / "qdb-reports.bin"
    data = bytearray(_grocery_report())
    component_start = 16 + 8 + 0x78
    struct.pack_into("<I", data, component_start + 0x46, 20)
    struct.pack_into("<H", data, component_start + 0xB6, 7)
    source.write_bytes(data)
    _materialize_report(database, source)
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO budgets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (7, "Test budget", "2024-01-01", 2024, 1, 1, 0, 100, 0x0010, 0, "-25.00", "0"),
                (7, "Test budget", "2024-01-01", 2024, 1, 2, 1, 8001, 0x1010, 0x10, "90", "0"),
            ],
        )
        connection.executescript(
            """
            ALTER TABLE budgets ADD COLUMN budget_amount_cents INTEGER;
            UPDATE budgets SET budget_amount_cents = CAST(ROUND(budget_amount * 100) AS INTEGER);
            CREATE VIEW budget_lines AS
            SELECT b.budget_qid, b.year, b.month, b.item_index, b.target_kind,
                   (b.flags & 0x0010) <> 0 AS is_budgeted,
                   (b.flags & 0x0020) <> 0 AS is_parent_rollup,
                   (b.flags & 0x8000) <> 0 AS is_everything_else,
                   (b.flags & 0x1000) <> 0 AS is_income, 0 AS is_whole_parent,
                   b.target_qdb_handle,
                   c.name AS category_name, NULL AS account_name,
                   CASE WHEN b.target_kind = 16 THEN 'Payroll' END AS paycheck_name,
                   b.budget_amount_cents
            FROM budgets AS b
            LEFT JOIN categories AS c ON c.qdb_handle = b.target_qdb_handle AND b.target_kind = 0;
            ALTER TABLE transactions ADD COLUMN paycheck_qdb_handle INTEGER;
            -- A linked deposit of 100.00 whose Food line (+20.00, budgeted on its own) is carved out,
            -- and an unlinked deposit that does not count.
            INSERT INTO transactions VALUES
                (7, 1, '2024-01-15', '100.00', 'Employer', '--Split--', '', '', NULL, 8001),
                (8, 1, '2024-01-16', '50.00', 'Employer', 'Salary', '', '', NULL, NULL);
            INSERT INTO transaction_splits VALUES
                (3, 7, 1, 'Salary', '', '', '80.00'),
                (4, 7, 2, 'Food', '', '', '20.00');
            """
        )
    output = tmp_path / "budget.tsv"

    reproduce_saved_report(database, GROCERY_REPORT_NAME, output)
    with output.open(newline="", encoding="utf-8") as stream:
        rows = {row[2]: row[3:] for row in csv.reader(stream, delimiter="\t")}

    assert rows["Payroll"] == ["80.00", "90.00", "-10.00"]


def test_tag_report_counts_each_transaction_once_per_tag(tmp_path):
    from qdf_tools.report_reproduction import _render_tag_report

    database = _database(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE transactions ADD COLUMN tag TEXT")
        connection.execute("UPDATE transactions SET tag = 'Trip' WHERE id IN (1, 4)")
        component = _definition(date_range="Custom to date", custom_start_date=date(2024, 1, 1))
        table = _render_tag_report(connection, component)

    # 2024-01-01 to the 2024-01-04 extract date: ids 1 and 4 are Trip (-10.00, -7.00);
    # ids 2, 5 and 6 have no tag (-5.00, -5.00, -3.00). Id 3 is from 2022.
    assert table.rows == (
        ("Total", "(No tag)", Decimal("-13.00"), 3),
        ("Total", "Trip", Decimal("-17.00"), 2),
    )
