import csv
import sqlite3
import struct
import sys
from datetime import datetime
from decimal import Decimal

import pytest

from qdf_tools.qdb_reports import write_qdb_reports_to_sqlite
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
    struct.pack_into("<H", record, component_start + 0x96, 1)
    struct.pack_into("<H", record, component_start + 0x9A, 3)
    struct.pack_into("<I", record, component_start + 0x112, len(report_filter))
    record[466:] = report_filter
    return struct.pack("<4sIII", b"QRPT", 1, 466, 1) + struct.pack("<II", 21, len(record)) + record


def _uncleared_report() -> bytes:
    report_filter = bytearray(0x98 + 4)
    struct.pack_into("<H", report_filter, 0x18 + 6 * 2, 2)
    struct.pack_into("<H", report_filter, 0x98, 10)
    struct.pack_into("<H", report_filter, 0x9A, 11)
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
    struct.pack_into("<H", record, component_start + 0x96, 2)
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
    struct.pack_into("<H", data, component_start + 0x96, 99)
    source.write_bytes(data)
    _materialize_report(database, source)
    source.unlink()

    with sqlite3.connect(database) as connection:
        with pytest.raises(UnsupportedReportError, match="unsupported transfer setting"):
            reproduce_type4_transactions(connection, GROCERY_REPORT_NAME)


def test_renderer_registry_exposes_type4_renderer():
    renderer = get_report_renderer(4)

    assert renderer.report_type == 4
    assert supported_report_types() == (1, 2, 4, 7, 13, 14, 20, 29, 32, 47, 55)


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
    from datetime import date
    from types import SimpleNamespace

    from qdf_tools.report_reproduction import _balance_points

    monthly = SimpleNamespace(interval="Month", header_setting=None)
    yearly = SimpleNamespace(interval="Year", header_setting=None)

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
    from types import SimpleNamespace

    from qdf_tools.report_reproduction import _type4_date_bounds

    with sqlite3.connect(_database(tmp_path)) as connection:
        component = SimpleNamespace(name="r", date_range="Last 12 months")
        assert _type4_date_bounds(connection, component) == ("2023-01-05", "2024-01-04")


def test_custom_to_date_ends_on_the_extract_date(tmp_path):
    from datetime import date
    from types import SimpleNamespace

    from qdf_tools.report_reproduction import _type4_date_bounds

    with sqlite3.connect(_database(tmp_path)) as connection:
        component = SimpleNamespace(
            name="r", date_range="Custom to date", custom_start_date=date(2020, 1, 1)
        )
        assert _type4_date_bounds(connection, component) == ("2020-01-01", "2024-01-04")


def test_new_categories_follow_quicken_selection_rules():
    from types import SimpleNamespace

    from qdf_tools.qdb_reports import QdbReportFilterGroup
    from qdf_tools.report_reproduction import _report_category_filter

    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE categories(name TEXT, qdb_handle INTEGER)")
    connection.executemany(
        "INSERT INTO categories VALUES (?, ?)", [("Old", 10), ("Skip", 11), ("New", 20)]
    )
    skip = QdbReportFilterGroup(7, "category", 1, (11,))
    empty = QdbReportFilterGroup(7, "category", 0, ())

    def component(group, mode, as_saved):
        return SimpleNamespace(
            name="r",
            category_filter_mode=mode,
            filter_group=lambda index: group,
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
    from datetime import date
    from decimal import Decimal
    from types import SimpleNamespace

    from qdf_tools.report_reproduction import _budget_periods, _month_overlap

    assert _month_overlap(2026, 12, date(2026, 12, 1), date(2026, 12, 14)) == Decimal(14) / 31
    assert _month_overlap(2026, 11, date(2026, 12, 1), date(2026, 12, 14)) == 0
    monthly = SimpleNamespace(interval="Month")
    assert _budget_periods(monthly, date(2026, 11, 20), date(2026, 12, 14)) == [
        ("2026-11", date(2026, 11, 20), date(2026, 11, 30)),
        ("2026-12", date(2026, 12, 1), date(2026, 12, 14)),
    ]
    assert _budget_periods(SimpleNamespace(interval=None), date(2026, 1, 1), date(2026, 6, 30)) == [
        ("Total", date(2026, 1, 1), date(2026, 6, 30))
    ]


def test_balance_report_sums_loan_registers_and_drops_all_zero_accounts(tmp_path, monkeypatch):
    from types import SimpleNamespace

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
        component = SimpleNamespace(interval="Year", header_setting=None, report_type=2)
        everything = SimpleNamespace(matches=lambda *_: True, mode="all")
        monkeypatch.setattr(rr, "_type4_date_bounds", lambda *_: ("2020-01-01", "2022-12-31"))
        monkeypatch.setattr(rr, "_report_account_filter", lambda *_: everything)
        monkeypatch.setattr(rr, "_report_category_filter", lambda *_: everything)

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
