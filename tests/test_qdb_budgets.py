import csv
import datetime as dt
import sqlite3
import struct

import pytest
from qdb_fixtures import write_catalog

from qdf_tools.qdb_budgets import (
    parse_qdb_budget_headers,
    parse_qdb_budget_years,
    write_budget_exports,
    write_qdb_budgets_to_sqlite,
)
from qdf_tools.qdb_financial import write_qdb_category_catalog_to_sqlite
from qdf_tools.qdb_paychecks import write_qdb_paychecks_to_sqlite
from qdf_tools.sqlite_export import write_transactions


def _variable_extract(base_size, records):
    data = bytearray(struct.pack("<4sIII", b"QVAR", 1, base_size, len(records)))
    for key, record in records:
        data.extend(struct.pack("<II", key, len(record)))
        data.extend(record)
    return bytes(data)


def test_parse_budget_header_and_variable_year(tmp_path):
    header = bytearray(256)
    struct.pack_into("<I", header, 0, 15)
    header[4:10] = b"CARVE\0"
    header_path = tmp_path / "headers.bin"
    header_path.write_bytes(struct.pack("<II", 256, 1) + header)

    year = bytearray(512)
    struct.pack_into("<IIIH", year, 0, 122, 15, 0x007E0101, 1)
    struct.pack_into("<II", year, 256, 7101, 0x10)
    struct.pack_into("<12q", year, 288, *range(12))
    year_path = tmp_path / "years.bin"
    year_path.write_bytes(struct.pack("<4sIIIII", b"QVAR", 1, 512, 1, 28, len(year)) + year)

    headers = parse_qdb_budget_headers(header_path)
    years = parse_qdb_budget_years(year_path)
    assert [(header.qid, header.name) for header in headers] == [(15, "CARVE")]
    assert years[0].qid == 122
    assert years[0].budget_qid == 15
    assert years[0].date == dt.date(2026, 1, 1)
    assert years[0].item_count == 1


def test_budget_year_date_uses_the_full_u16_year(tmp_path):
    # Year - 1900 = 400 sets the high byte of the year, which a one-byte read drops.
    year = _budget_year(501, 40, dt.date(2300, 1, 1), 7101, [0] * 12)
    path = tmp_path / "years.bin"
    path.write_bytes(_variable_extract(512, [(501, year)]))

    assert parse_qdb_budget_years(path)[0].date == dt.date(2300, 1, 1)


def test_parse_budget_headers_accepts_variable_extract(tmp_path):
    header = bytearray(256)
    struct.pack_into("<I", header, 0, 15)
    header[4:10] = b"CARVE\0"
    path = tmp_path / "headers.bin"
    path.write_bytes(_variable_extract(256, [(2, header)]))

    assert [(item.key, item.qid, item.name) for item in parse_qdb_budget_headers(path)] == [
        (2, 15, "CARVE")
    ]


def test_write_qdb_budgets_materializes_all_budgets_and_preserves_category_join(tmp_path):
    header_one = bytearray(256)
    struct.pack_into("<I", header_one, 0, 15)
    header_one[4:10] = b"CARVE\0"
    header_two = bytearray(256)
    struct.pack_into("<I", header_two, 0, 16)
    header_two[4:14] = b"SECONDARY\0"
    (tmp_path / "qdb-type-144.bin").write_bytes(
        _variable_extract(256, [(2, header_one), (3, header_two)])
    )

    year_one = bytearray(512)
    struct.pack_into("<IIIH", year_one, 0, 101, 15, 0x007E0101, 1)
    struct.pack_into("<II", year_one, 256, 7101, 0x810)
    struct.pack_into("<12q", year_one, 288, 1234, *([0] * 11))
    struct.pack_into("<12q", year_one, 384, 56, *([0] * 11))
    year_two = bytearray(512)
    struct.pack_into("<IIIH", year_two, 0, 102, 16, 0x007D0101, 1)
    struct.pack_into("<II", year_two, 256, 7102, 0x200)
    struct.pack_into("<12q", year_two, 288, -987, *([0] * 11))
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(
        _variable_extract(512, [(109, year_one), (110, year_two)])
    )

    write_catalog(tmp_path, (7101, 1, "Groceries"), (7102, 1, "Utilities"))

    destination = tmp_path / "budgets.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)
    assert write_qdb_budgets_to_sqlite(tmp_path, destination) == (2, 2, 24)

    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT COUNT(DISTINCT budget_qid) FROM budgets").fetchone() == (
            2,
        )
        assert connection.execute(
            "SELECT COUNT(*) FROM (SELECT DISTINCT budget_qid, year FROM budgets)"
        ).fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM budgets").fetchone() == (24,)
        assert connection.execute(
            "SELECT budget_name, year, target_qdb_handle, month, "
            "budget_amount, secondary_amount "
            "FROM budgets JOIN categories ON categories.qdb_handle = budgets.target_qdb_handle "
            "WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [
            ("CARVE", 2026, 7101, 1, "12.34", "0.56"),
            ("SECONDARY", 2025, 7102, 1, "-9.87", "0.00"),
        ]
        assert connection.execute(
            "SELECT budget_name, year, category_name, budget_amount, "
            "budget_amount_numeric, secondary_amount, secondary_amount_numeric "
            "FROM budget_lines WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [
            ("CARVE", 2026, "Groceries", "12.34", 12.34, "0.56", 0.56),
            ("SECONDARY", 2025, "Utilities", "-9.87", -9.87, "0.00", 0.0),
        ]
        assert connection.execute(
            "SELECT category_name, rollover_enabled, has_manual_rollover_amount "
            "FROM budget_lines WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [("Groceries", 1, 1), ("Utilities", 0, 0)]
        # Flag 0x0200 marks a summary row; the 0x0810 item above is not one.
        assert connection.execute(
            "SELECT category_name, is_summary_row FROM budget_lines "
            "WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [("Groceries", 0), ("Utilities", 1)]
        table_columns = [row[1] for row in connection.execute("PRAGMA table_info(budgets)")]
        assert "category_name" not in table_columns
        assert table_columns.index("month") == table_columns.index("year") + 1
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type = 'table' AND name IN ('budget_amounts', 'budget_years')"
        ).fetchone() == (0,)
        generated_columns = {row[1] for row in connection.execute("PRAGMA table_xinfo(budgets)")}
        assert {"budget_amount_numeric", "secondary_amount_numeric"} <= generated_columns
        view_columns = [row[1] for row in connection.execute("PRAGMA table_info(budget_lines)")]
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type = 'view' AND name = 'budget_amounts_analytics'"
        ).fetchone() == (0,)
        assert view_columns == [
            "budget_qid",
            "budget_name",
            "fiscal_year",
            "year",
            "month",
            "item_index",
            "target_qdb_handle",
            "target_kind",
            "group_id",
            "group_name",
            "category_id",
            "category_name",
            "is_parent_remainder",
            "paycheck_name",
            "account_id",
            "account_name",
            "budget_amount",
            "secondary_amount",
            "budget_amount_numeric",
            "secondary_amount_numeric",
            "budget_amount_cents",
            "secondary_amount_cents",
            "is_budgeted",
            "is_parent_rollup",
            "is_everything_else",
            "is_summary_row",
            "is_whole_parent",
            "is_income",
            "rollover_enabled",
            "has_manual_rollover_amount",
            "category_status",
        ]


def test_rollup_lines_store_the_sum_of_their_lines_not_the_stored_amount(tmp_path):
    header = bytearray(256)
    struct.pack_into("<I", header, 0, 15)
    (tmp_path / "qdb-type-144.bin").write_bytes(_variable_extract(256, [(2, header)]))
    # (handle, flags, target_kind, January cents, January secondary cents)
    lines = [
        (10, 0x130, 0, 0x1BAF7F7FE0, 0),  # Home rollup: a stale aggregate seen in a real export
        (10, 0x310, 0, -300, 0),
        (11, 0x130, 0, 0, 0),  # Home:Mortgage rollup, stored as 0
        (11, 0x8110, 0, -100, 0),
        (12, 0x10, 0, -1400, 50),
        (11, 0x10, 1, -9999, 0),  # an account target sharing a category handle
        (13, 0x120, 0, 0, 0),  # Home:Utilities rollup; Utilities has no 0x10 line
        (13, 0x8100, 0, -200, 0),
        (14, 0x10, 0, -700, 0),  # listed, but under an unlisted parent
        (15, 0x0, 0, -5000, 0),  # Home:Gifts, not listed
    ]
    year = bytearray(256 * (len(lines) + 1))
    struct.pack_into("<IIIH", year, 0, 101, 15, 0x00710101, len(lines))
    for index, (handle, flags, target_kind, amount, secondary) in enumerate(lines, start=1):
        struct.pack_into("<II", year, 256 * index, handle, flags)
        struct.pack_into("<q", year, 256 * index + 32, amount)
        struct.pack_into("<q", year, 256 * index + 128, secondary)
        struct.pack_into("<B", year, 256 * index + 0xE0, target_kind)
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(_variable_extract(512, [(101, bytes(year))]))
    write_catalog(
        tmp_path,
        (10, 1, "Home"),
        (11, 1, "Home:Mortgage"),
        (12, 1, "Home:Mortgage:Interest"),
        (13, 1, "Home:Utilities"),
        (14, 1, "Home:Utilities:Water"),
        (15, 1, "Home:Gifts"),
    )
    destination = tmp_path / "budgets.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)
    write_qdb_budgets_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT target_qdb_handle, budget_amount, secondary_amount FROM budgets "
            "WHERE month = 1 AND is_parent_rollup = 1 ORDER BY item_index"
        ).fetchall() == [(10, "-18.00", "0.50"), (11, "-15.00", "0.50"), (13, "-9.00", "0.00")]


def test_category_catalog_uses_handles_for_account_exclusion(tmp_path):
    write_catalog(tmp_path, (7, 3, "Checking"), (7101, 1, "Checking"))

    destination = tmp_path / "categories.sqlite"
    write_transactions(destination, [])
    assert write_qdb_category_catalog_to_sqlite(tmp_path, destination) == 1

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT name, qdb_handle FROM categories ORDER BY qdb_handle"
        ).fetchall() == [("Checking", 7101)]


def test_category_catalog_exports_hidden_and_visible_flags(tmp_path):
    write_catalog(
        tmp_path,
        (9001, 1, "Example Hidden"),
        (9002, 1, "Example Visible"),
    )
    catalog_path = tmp_path / "qdb-type-080.bin"
    catalog = bytearray(catalog_path.read_bytes())
    catalog[8 + 0x2AB] |= 0x80
    catalog_path.write_bytes(catalog)

    destination = tmp_path / "categories.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT qdb_handle, is_hidden FROM categories ORDER BY qdb_handle"
        ).fetchall() == [(9001, 1), (9002, 0)]


def test_category_catalog_exports_income_or_expense(tmp_path):
    # 0x80 +0x04: 0 income, 1 expense; a sub-category repeats its root's type.
    write_catalog(
        tmp_path,
        (9001, 0, "Example Wages"),
        (9002, 1, "Example Travel"),
        (9003, 1, "Example Travel:Ferry"),
        (9004, 1, "Example Parentless:Child"),
    )

    destination = tmp_path / "categories.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT name, is_income FROM categories ORDER BY name"
        ).fetchall() == [
            ("Example Parentless", None),  # only part of a child's name
            ("Example Parentless:Child", 0),
            ("Example Travel", 0),
            ("Example Travel:Ferry", 0),
            ("Example Wages", 1),
        ]


def test_budget_only_nested_category_gets_parent_and_resolves_in_budget_lines(tmp_path):
    # Synthetic: the child is referenced only by a budget row, and its parent is
    # not in the native catalog at all.  The parent must still be materialized.
    write_catalog(tmp_path, (11, 1, "Food:Groceries"), (12, 1, "Food:ZZZZZ"), (13, 3, "Checking"))

    destination = tmp_path / "budget-only.sqlite"
    write_transactions(destination, [])
    # Group sentinel and account rows are excluded; only the child is a category.
    assert write_qdb_category_catalog_to_sqlite(tmp_path, destination) == 1

    with sqlite3.connect(destination) as connection:
        connection.execute(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, fiscal_year, year, month, "
            "item_count, item_index, target_qdb_handle, is_group_row, is_budgeted, is_parent_rollup, is_everything_else, "
            "is_whole_parent, is_income, rollover_enabled, target_kind, group_id, "
            "budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 2026, 1, 1, 0, 11, 0, 0, 0, 0, 0, 0, 0, 0, 0, '100', '0')"
        )
        assert connection.execute(
            "SELECT name, depth, parent_id IS NOT NULL FROM categories ORDER BY depth"
        ).fetchall() == [("Food", 0, 0), ("Food:Groceries", 1, 1)]
        assert connection.execute(
            "SELECT category_name FROM budget_lines WHERE target_qdb_handle = 11"
        ).fetchone() == ("Food:Groceries",)


def test_group_sentinel_budget_lines_resolve_to_parent_category(tmp_path):
    # Synthetic: "Food:ZZZZZ" and nested "Home:Garden:ZZZZZ" are Quicken's
    # group-remainder sentinels.  They stay out of categories, but their budget
    # amounts resolve to the parent with is_parent_remainder = 1.
    write_catalog(
        tmp_path,
        (31, 1, "Food"),
        (32, 1, "Food:Groceries"),
        (33, 1, "Food:ZZZZZ"),
        (34, 1, "Home:Garden"),
        (35, 1, "Home:Garden:ZZZZZ"),
        (36, 3, "Checking"),
    )

    destination = tmp_path / "sentinels.sqlite"
    write_transactions(destination, [])
    assert write_qdb_category_catalog_to_sqlite(tmp_path, destination) == 3

    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, fiscal_year, year, month, "
            "item_count, item_index, target_qdb_handle, is_group_row, is_budgeted, is_parent_rollup, is_everything_else, "
            "is_whole_parent, is_income, rollover_enabled, target_kind, group_id, "
            "budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 2026, 1, 4, ?, ?, 0, 0, 0, 0, 0, 0, 0, 0, 0, ?, '0')",
            [(0, 33, "250.00"), (1, 32, "40.00"), (2, 36, "10.00"), (3, 35, "75.00")],
        )
        category_ids = dict(connection.execute("SELECT name, id FROM categories"))
        assert connection.execute("SELECT name FROM categories ORDER BY name").fetchall() == [
            ("Food",),
            ("Food:Groceries",),
            ("Home",),
            ("Home:Garden",),
        ]
        assert connection.execute(
            "SELECT qdb_handle, name, parent_name FROM budget_category_remainders ORDER BY qdb_handle"
        ).fetchall() == [(33, "Food:ZZZZZ", "Food"), (35, "Home:Garden:ZZZZZ", "Home:Garden")]
        assert connection.execute(
            "SELECT item_index, target_qdb_handle, category_name, category_id, "
            "is_parent_remainder, budget_amount FROM budget_lines ORDER BY item_index"
        ).fetchall() == [
            (0, 33, "Food", category_ids["Food"], 1, "250.00"),
            (1, 32, "Food:Groceries", category_ids["Food:Groceries"], 0, "40.00"),
            (2, 36, None, None, 0, "10.00"),
            (3, 35, "Home:Garden", category_ids["Home:Garden"], 1, "75.00"),
        ]


def test_budget_lines_category_status_keeps_every_budget_row(tmp_path):
    # Synthetic: one budget line per resolution path, plus a handle that
    # resolves to nothing.  Every line must survive with its amount.
    write_catalog(tmp_path, (21, 1, "Food"), (22, 1, "Food:Groceries"), (23, 1, "Food:ZZZZZ"))

    destination = tmp_path / "status.sqlite"
    write_transactions(destination, [], accounts=[("Synthetic Bank", "Bank")])
    with sqlite3.connect(destination) as connection:
        connection.execute(
            "UPDATE accounts SET qdb_handle = 24, record_qid = 500 WHERE name = 'Synthetic Bank'"
        )
        connection.execute(
            "INSERT INTO account_orphans(qdb_handle, name, account_type) "
            "VALUES (25, 'ACCT_25', 'Banking')"
        )
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, fiscal_year, year, month, "
            "item_count, item_index, target_qdb_handle, is_group_row, is_budgeted, is_parent_rollup, is_everything_else, "
            "is_whole_parent, is_income, rollover_enabled, target_kind, group_id, "
            "budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 2026, 1, 5, ?, ?, 0, 0, 0, 0, 0, 0, 0, ?, 0, ?, '0')",
            [
                (0, 22, 0, "40.00"),
                (1, 23, 0, "250.00"),
                (2, 24, 1, "10.00"),
                (3, 99, 0, "42.50"),
                (4, 21, 0, "5.00"),
                (5, 500, 0x11, "6.00"),
                (6, 25, 2, "7.00"),
            ],
        )
        category_ids = dict(connection.execute("SELECT name, id FROM categories"))
        bank_id = connection.execute("SELECT id FROM accounts").fetchone()[0]
        assert connection.execute(
            "SELECT item_index, target_qdb_handle, category_status, category_name, category_id, "
            "account_name, account_id, budget_amount FROM budget_lines ORDER BY item_index"
        ).fetchall() == [
            (
                0,
                22,
                "category",
                "Food:Groceries",
                category_ids["Food:Groceries"],
                None,
                None,
                "40.00",
            ),
            (1, 23, "group", "Food", category_ids["Food"], None, None, "250.00"),
            (2, 24, "account", None, None, "Synthetic Bank", bank_id, "10.00"),
            (3, 99, "unresolved", None, None, None, None, "42.50"),
            (4, 21, "category", "Food", category_ids["Food"], None, None, "5.00"),
            (5, 500, "account", None, None, "Synthetic Bank", bank_id, "6.00"),
            (6, 25, "orphaned_account", None, None, "ACCT_25", None, "7.00"),
        ]


def test_budget_target_kind_picks_the_one_table_a_handle_resolves_in(tmp_path):
    # Synthetic 0x14b year with offsets written out: item +0x00 handle, +0x04
    # flags (0x0001 = group row), +0xE0 u8 target kind, +0xE1 u32 group ID.
    # Paycheck "Payroll", account "Checking" and category "Transfers" all use
    # handle 1: handles are unique per table only, and kind picks the table.
    items = [
        # (handle, flags, kind, group)
        (1, 0x1002, 0x01, 0),  # transfer in -> account
        (1, 0x0000, 0x02, 0),  # transfer out -> account
        (1, 0x1000, 0x10, 9),  # paycheck
        (7, 0x1201, 0x00, 7),  # group row; handle 7 is also a category
        (7, 0x0000, 0x00, 1),  # category
        (2, 0x0000, 0x10, 9),  # 2 is only the paycheck's record QID -> unresolved
        (1, 0x0000, 0x12, 10),  # savings goal -> account
        (1, 0x0000, 0x05, 0),  # unknown kind -> unresolved
    ]
    header = bytearray(256)
    struct.pack_into("<I", header, 0x00, 40)
    header[0x04:0x09] = b"PLAN\0"
    (tmp_path / "qdb-type-144.bin").write_bytes(_variable_extract(256, [(1, header)]))
    year = bytearray(256 + 256 * len(items))
    struct.pack_into("<IIIH", year, 0x00, 501, 40, 0x007E0101, len(items))
    for index, (handle, flags, kind, group) in enumerate(items):
        item = 256 + 256 * index
        struct.pack_into("<II", year, item + 0x00, handle, flags)
        struct.pack_into("<q", year, item + 0x20, (index + 1) * 100)
        year[item + 0xE0] = kind
        struct.pack_into("<I", year, item + 0xE1, group)
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(_variable_extract(512, [(1, year)]))
    # One 0x61-byte paycheck record: record QID +0x00 (not what budgets use),
    # name +0x04, paycheck ID +0x53 (what budgets use), line count +0x5B = 0.
    paycheck = bytearray(0x61)
    struct.pack_into("<I", paycheck, 0x00, 2)
    paycheck[0x04:0x0C] = b"Payroll\0"
    struct.pack_into("<I", paycheck, 0x53, 1)
    (tmp_path / "qdb-type-0c6.bin").write_bytes(struct.pack("<II", 0x61, 1) + paycheck)

    destination = tmp_path / "kinds.sqlite"
    write_transactions(destination, [], accounts=[("Checking", "Bank")])
    with sqlite3.connect(destination) as connection:
        connection.execute("UPDATE accounts SET qdb_handle = 1 WHERE name = 'Checking'")
        connection.execute("INSERT INTO categories(name, qdb_handle) VALUES ('Food', 7)")
        connection.execute("INSERT INTO categories(name, qdb_handle) VALUES ('Transfers', 1)")
    write_qdb_budgets_to_sqlite(tmp_path, destination)
    write_qdb_paychecks_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT item_index, target_qdb_handle, target_kind, group_id, category_status, "
            "category_name, paycheck_name, budget_amount FROM budget_lines "
            "WHERE month = 1 ORDER BY item_index"
        ).fetchall() == [
            (0, 1, 0x01, 0, "account", None, None, "1.00"),
            (1, 1, 0x02, 0, "account", None, None, "2.00"),
            (2, 1, 0x10, 9, "paycheck", None, "Payroll", "3.00"),
            (3, 7, 0x00, 7, "budget_group", None, None, "4.00"),
            (4, 7, 0x00, 1, "category", "Food", None, "5.00"),
            (5, 2, 0x10, 9, "unresolved", None, None, "6.00"),
            (6, 1, 0x12, 10, "account", None, None, "7.00"),
            (7, 1, 0x05, 0, "unresolved", None, None, "8.00"),
        ]


def test_budget_lines_category_status_reaches_existing_exports(tmp_path):
    destination = tmp_path / "existing.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as connection:
        # Simulate a file written before category_status existed.
        connection.execute("DROP VIEW budget_lines")
        connection.execute("CREATE VIEW budget_lines AS SELECT 1 AS budget_qid")

    write_transactions(destination, [])
    with sqlite3.connect(destination) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(budget_lines)")]
        count = connection.execute("SELECT COUNT(*) FROM budget_lines").fetchone()[0]
    assert columns[-1] == "category_status"
    # budgets is dropped and rebuilt on every export, so the view is empty here
    # but must still be queryable.
    assert count == 0


def _budget_year(qid, budget_qid, date, category_qid, amounts):
    record = bytearray(512)
    date_word = ((date.year - 1900) << 16) | (date.month << 8) | date.day
    struct.pack_into("<IIIH", record, 0, qid, budget_qid, date_word, 1)
    struct.pack_into("<II", record, 256, category_qid, 0)
    struct.pack_into("<12q", record, 288, *amounts)
    return record


def _fiscal_budget_extract(directory, *years):
    header = bytearray(256)
    struct.pack_into("<I", header, 0, 40)
    header[4:11] = b"FISCAL\0"
    (directory / "qdb-type-144.bin").write_bytes(_variable_extract(256, [(1, header)]))
    (directory / "qdb-type-14b-full.bin").write_bytes(
        _variable_extract(512, [(key, year) for key, year in enumerate(years, start=1)])
    )


def test_april_start_budget_maps_slots_to_calendar_months(tmp_path):
    # Synthetic: slot n holds n * 100 cents in the first year and n * 1000 in
    # the next, so each row's amount names its slot.
    _fiscal_budget_extract(
        tmp_path,
        _budget_year(501, 40, dt.date(2030, 4, 1), 9001, [n * 100 for n in range(1, 13)]),
        _budget_year(502, 40, dt.date(2031, 4, 1), 9001, [n * 1000 for n in range(1, 13)]),
    )
    destination = tmp_path / "fiscal.sqlite"
    write_transactions(destination, [])
    assert write_qdb_budgets_to_sqlite(tmp_path, destination) == (1, 2, 24)

    with sqlite3.connect(destination) as connection:
        rows = connection.execute(
            "SELECT budget_date, fiscal_year, year, month, budget_amount FROM budgets "
            "ORDER BY year, month"
        ).fetchall()
        assert connection.execute(
            "SELECT DISTINCT fiscal_year FROM budget_lines ORDER BY 1"
        ).fetchall() == [(2031,), (2032,)]
    assert rows[:3] == [
        ("2030-04-01", 2031, 2030, 4, "1.00"),
        ("2030-04-01", 2031, 2030, 5, "2.00"),
        ("2030-04-01", 2031, 2030, 6, "3.00"),
    ]
    # Slot 9 is December; slot 10 rolls over into January of the next year.
    assert rows[8:13] == [
        ("2030-04-01", 2031, 2030, 12, "9.00"),
        ("2030-04-01", 2031, 2031, 1, "10.00"),
        ("2030-04-01", 2031, 2031, 2, "11.00"),
        ("2030-04-01", 2031, 2031, 3, "12.00"),
        ("2031-04-01", 2032, 2031, 4, "10.00"),
    ]
    assert rows[-1] == ("2031-04-01", 2032, 2032, 3, "120.00")


def test_overlapping_budget_years_fail_the_export(tmp_path):
    # Synthetic: a January-start year followed by an April-start year of the
    # same budget would both claim April-December 2030.
    _fiscal_budget_extract(
        tmp_path,
        _budget_year(601, 40, dt.date(2030, 1, 1), 9001, [0] * 12),
        _budget_year(602, 40, dt.date(2030, 4, 1), 9001, [0] * 12),
    )
    destination = tmp_path / "overlap.sqlite"
    write_transactions(destination, [])
    with pytest.raises(ValueError, match="budget 40 year records 601 and 602 both cover 2030-04"):
        write_qdb_budgets_to_sqlite(tmp_path, destination)
    write_catalog(tmp_path, (9001, 1, "Synthetic"))
    with pytest.raises(ValueError, match="both cover 2030-04"):
        write_budget_exports(
            tmp_path / "qdb-type-144.bin",
            tmp_path / "qdb-type-14b-full.bin",
            tmp_path / "qdb-type-080.bin",
            tmp_path / "carve",
        )


def test_budget_tsv_uses_calendar_months_and_fiscal_year(tmp_path):
    _fiscal_budget_extract(
        tmp_path,
        _budget_year(701, 40, dt.date(2030, 10, 1), 9001, [n * 100 for n in range(1, 13)]),
    )
    write_catalog(tmp_path, (9001, 1, "Synthetic"))
    assert write_budget_exports(
        tmp_path / "qdb-type-144.bin",
        tmp_path / "qdb-type-14b-full.bin",
        tmp_path / "qdb-type-080.bin",
        tmp_path / "carve",
    ) == (1, 12)
    with (tmp_path / "carve" / "budget-amounts.tsv").open(newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    assert [(row["fiscal_year"], row["year"], row["month"], row["budget_amount"]) for row in rows][
        2:4
    ] == [("2031", "2030", "12", "3.00"), ("2031", "2031", "1", "4.00")]


def test_loan_budget_uses_account_record_id_even_when_it_matches_another_handle(tmp_path):
    from qdf_tools.qdb_financial import export_qdb_financial_to_sqlite
    from qdf_tools.report_reproduction import _budget_entity

    write_catalog(tmp_path, (9001, 3, "Checking"), (9002, 7, "Home loan"))
    for kind, size in [("13c", 961), ("134", 211), ("0c6", 97)]:
        (tmp_path / f"qdb-type-{kind}.bin").write_bytes(struct.pack("<II", size, 0))
    (tmp_path / "qdb-account-map-134.bin").write_bytes(struct.pack("<4sIII", b"QATM", 1, 211, 0))
    (tmp_path / "qdb-account-status.tsv").write_text(
        "qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\tis_hidden_in_bar\tis_hidden_in_list\n"
        "9001\t0\t0\t0\t0\t0\t0\n9002\t4\t0\t0\t0\t0\t0\n",
        encoding="utf-8",
    )
    # Nonzero bytes after the two-byte handle must not affect the lookup.
    loan = struct.pack("<IHH", 9001, 9002, 99).ljust(278, b"\0")
    (tmp_path / "qdb-type-0a3.bin").write_bytes(struct.pack("<II", 278, 1) + loan)
    year = _budget_year(9010, 40, dt.date(2034, 1, 1), 9001, [12300] * 12)
    year[256 + 0xE0] = 0x11
    _fiscal_budget_extract(tmp_path, year)
    destination = tmp_path / "loan.sqlite"
    export_qdb_financial_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as db:
        assert db.execute(
            "SELECT a.name, b.category_status, count(*) FROM budget_lines b "
            "JOIN accounts a ON a.record_qid = b.target_qdb_handle GROUP BY 1, 2"
        ).fetchall() == [("Home loan", "account", 12)]
        assert _budget_entity(db, 9001, 0x11, 0) == ("account", "Home loan")
        assert _budget_entity(db, 9001, 1, 0) == ("account", "Checking")
    (tmp_path / "qdb-type-0a3.bin").unlink()
    destination = tmp_path / "no-account-records.sqlite"
    export_qdb_financial_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT DISTINCT category_status FROM budget_lines").fetchall() == [
            ("unresolved",)
        ]
        assert _budget_entity(db, 9001, 0x11, 0) == ("unknown", "#9001")


def test_whole_parent_budget_keeps_its_stored_amount(tmp_path):
    header = bytearray(256)
    struct.pack_into("<I", header, 0, 15)
    (tmp_path / "qdb-type-144.bin").write_bytes(_variable_extract(256, [(2, header)]))
    # (handle, flags, January cents); all category lines in group 0.
    lines = [
        (20, 0x130, -9000),  # Wardrobe parent, budgeted, stores the subtree budget
        (20, 0x300, 0),
        (20, 0x8100, 0),  # its remainder is not budgeted: a whole-parent budget
        (21, 0x0, -500),  # Wardrobe:Shoes, unbudgeted stale amount, covered by the parent
        (30, 0x130, -7777),  # Garden parent with a budgeted remainder: sum of its lines
        (30, 0x8110, -200),
        (31, 0x10, -300),
    ]
    year = bytearray(256 * (len(lines) + 1))
    struct.pack_into("<IIIH", year, 0, 101, 15, 0x00710101, len(lines))
    for index, (handle, flags, amount) in enumerate(lines, start=1):
        struct.pack_into("<II", year, 256 * index, handle, flags)
        struct.pack_into("<q", year, 256 * index + 32, amount)
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(_variable_extract(512, [(101, bytes(year))]))
    write_catalog(
        tmp_path,
        (20, 1, "Wardrobe"),
        (21, 1, "Wardrobe:Shoes"),
        (30, 1, "Garden"),
        (31, 1, "Garden:Seeds"),
    )
    destination = tmp_path / "budgets.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)
    write_qdb_budgets_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT category_name, budget_amount, is_whole_parent FROM budget_lines "
            "WHERE month = 1 AND is_parent_rollup = 1 ORDER BY item_index"
        ).fetchall() == [("Wardrobe", "-90.00", 1), ("Garden", "-5.00", 0)]


def test_whole_parent_covers_its_subtree_only_in_its_own_budget(tmp_path):
    headers = []
    for qid in (15, 16):
        header = bytearray(256)
        struct.pack_into("<I", header, 0, qid)
        headers.append((qid, bytes(header)))
    (tmp_path / "qdb-type-144.bin").write_bytes(_variable_extract(256, headers))
    # (handle, flags, January cents) per budget.
    budgets = {
        15: [
            (20, 0x130, -9000),  # Wardrobe, a whole-parent budget in this budget
            (20, 0x8100, 0),
            (21, 0x10, -500),  # Wardrobe:Shoes, covered here by the parent
        ],
        16: [
            (20, 0x130, -7777),  # Wardrobe with a budgeted remainder: sum of its lines
            (20, 0x8110, -200),
            (21, 0x10, -300),  # Wardrobe:Shoes, credited to Wardrobe here
        ],
    }
    years = []
    for year_qid, (budget_qid, lines) in enumerate(budgets.items(), start=101):
        year = bytearray(256 * (len(lines) + 1))
        struct.pack_into("<IIIH", year, 0, year_qid, budget_qid, 0x00710101, len(lines))
        for index, (handle, flags, amount) in enumerate(lines, start=1):
            struct.pack_into("<II", year, 256 * index, handle, flags)
            struct.pack_into("<q", year, 256 * index + 32, amount)
        years.append((year_qid, bytes(year)))
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(_variable_extract(512, years))
    write_catalog(tmp_path, (20, 1, "Wardrobe"), (21, 1, "Wardrobe:Shoes"))
    destination = tmp_path / "budgets.sqlite"
    write_transactions(destination, [])
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)
    write_qdb_budgets_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT budget_qid, category_name, budget_amount FROM budget_lines "
            "WHERE month = 1 AND is_parent_rollup = 1 ORDER BY budget_qid"
        ).fetchall() == [(15, "Wardrobe", "-90.00"), (16, "Wardrobe", "-5.00")]


def test_budget_carve_keeps_only_the_budget_named_in_any_case(tmp_path):
    headers = []
    for qid, name in ((40, b"FISCAL"), (41, b"OTHER")):
        header = bytearray(256)
        struct.pack_into("<I", header, 0, qid)
        header[4 : 4 + len(name)] = name
        headers.append((qid, bytes(header)))
    (tmp_path / "qdb-type-144.bin").write_bytes(_variable_extract(256, headers))
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(
        _variable_extract(
            512,
            [
                (1, _budget_year(701, 40, dt.date(2030, 1, 1), 9001, [100] * 12)),
                (2, _budget_year(702, 41, dt.date(2030, 1, 1), 9001, [200] * 12)),
            ],
        )
    )
    write_catalog(tmp_path, (9001, 1, "Synthetic"))
    paths = [tmp_path / name for name in ("qdb-type-144.bin", "qdb-type-14b-full.bin")]
    catalog = tmp_path / "qdb-type-080.bin"

    assert write_budget_exports(*paths, catalog, tmp_path / "carve", "fiscal") == (1, 12)
    with (tmp_path / "carve" / "budget-amounts.tsv").open(newline="") as stream:
        amounts = {row["budget_amount"] for row in csv.DictReader(stream, delimiter="\t")}
    assert amounts == {"1.00"}
    with pytest.raises(ValueError, match="budget not found: Missing"):
        write_budget_exports(*paths, catalog, tmp_path / "missing", "Missing")
