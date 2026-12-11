import datetime as dt
import sqlite3
import struct

from qdf_tools.qdb_budgets import (
    parse_qdb_budget_headers,
    parse_qdb_budget_years,
    write_qdb_budgets_to_sqlite,
)
from qdf_tools.qdb_financial import write_qdb_category_catalog_to_sqlite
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
    struct.pack_into("<II", year, 256, 4172, 0x10)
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
    struct.pack_into("<II", year_one, 256, 4172, 0x810)
    struct.pack_into("<12q", year_one, 288, 1234, *([0] * 11))
    struct.pack_into("<12q", year_one, 384, 56, *([0] * 11))
    year_two = bytearray(512)
    struct.pack_into("<IIIH", year_two, 0, 102, 16, 0x007D0101, 1)
    struct.pack_into("<II", year_two, 256, 4173, 0x200)
    struct.pack_into("<12q", year_two, 288, -987, *([0] * 11))
    (tmp_path / "qdb-type-14b-full.bin").write_bytes(
        _variable_extract(512, [(109, year_one), (110, year_two)])
    )

    catalog = bytearray(850 * 2)
    for offset, qid, name in ((0, 4172, "Groceries"), (850, 4173, "Utilities")):
        struct.pack_into("<I", catalog, offset, qid)
        catalog[offset + 4] = 1
        encoded = name.encode() + b"\0"
        catalog[offset + 5 : offset + 5 + len(encoded)] = encoded
    (tmp_path / "qdb-type-080.bin").write_bytes(struct.pack("<II", 850, 2) + catalog)

    destination = tmp_path / "budgets.sqlite"
    write_transactions(destination, [], source_format="test-qdb")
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
            "SELECT budget_name, year, category_qid, month, "
            "budget_amount, secondary_amount "
            "FROM budgets JOIN categories ON categories.qdb_handle = budgets.category_qid "
            "WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [
            ("CARVE", 2026, 4172, 1, "12.34", "0.56"),
            ("SECONDARY", 2025, 4173, 1, "-9.87", "0.00"),
        ]
        assert connection.execute(
            "SELECT budget_name, year, category_name, budget_amount, "
            "budget_amount_numeric, secondary_amount, secondary_amount_numeric "
            "FROM budget_analytics WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [
            ("CARVE", 2026, "Groceries", "12.34", 12.34, "0.56", 0.56),
            ("SECONDARY", 2025, "Utilities", "-9.87", -9.87, "0.00", 0.0),
        ]
        assert connection.execute(
            "SELECT category_name, rollover_enabled, has_manual_rollover_amount "
            "FROM budget_analytics WHERE month = 1 ORDER BY budget_qid"
        ).fetchall() == [("Groceries", 1, 1), ("Utilities", 0, 0)]
        table_columns = [row[1] for row in connection.execute("PRAGMA table_info(budgets)")]
        assert "category_name" not in table_columns
        assert table_columns.index("month") == table_columns.index("year") + 1
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type = 'table' AND name IN ('budget_amounts', 'budget_years')"
        ).fetchone() == (0,)
        generated_columns = {row[1] for row in connection.execute("PRAGMA table_xinfo(budgets)")}
        assert {"budget_amount_numeric", "secondary_amount_numeric"} <= generated_columns
        view_columns = [row[1] for row in connection.execute("PRAGMA table_info(budget_analytics)")]
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type = 'view' AND name = 'budget_amounts_analytics'"
        ).fetchone() == (0,)
        assert view_columns == [
            "budget_qid",
            "budget_name",
            "year",
            "month",
            "item_index",
            "category_qid",
            "category_id",
            "category_name",
            "is_parent_remainder",
            "budget_amount",
            "secondary_amount",
            "budget_amount_numeric",
            "secondary_amount_numeric",
            "rollover_enabled",
            "has_manual_rollover_amount",
            "category_status",
        ]


def test_category_catalog_uses_handles_for_account_exclusion(tmp_path):
    def catalog_record(handle, type_code, name):
        record = bytearray(850)
        struct.pack_into("<I", record, 0, handle)
        record[4] = type_code
        encoded = name.encode() + b"\0"
        record[5 : 5 + len(encoded)] = encoded
        return record

    catalog = b"".join(
        (
            catalog_record(7, 3, "Checking"),
            catalog_record(4172, 1, "Checking"),
        )
    )
    (tmp_path / "qdb-type-080.bin").write_bytes(struct.pack("<II", 850, 2) + catalog)

    destination = tmp_path / "categories.sqlite"
    write_transactions(destination, [], source_format="test-qdb")
    assert write_qdb_category_catalog_to_sqlite(tmp_path, destination) == 1

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT name, qdb_handle FROM categories ORDER BY qdb_handle"
        ).fetchall() == [("Checking", 4172)]


def test_budget_only_nested_category_gets_parent_and_resolves_in_budget_analytics(tmp_path):
    # Synthetic: the child is referenced only by a budget row, and its parent is
    # not in the native catalog at all.  The parent must still be materialized.
    catalog = bytearray(850 * 3)
    for offset, (qid, type_code, name) in enumerate(
        ((11, 1, "Food:Groceries"), (12, 1, "Food:ZZZZZ"), (13, 3, "Checking"))
    ):
        record = catalog[offset * 850 : (offset + 1) * 850]
        struct.pack_into("<I", record, 0, qid)
        record[4] = type_code
        encoded = name.encode() + b"\0"
        record[5 : 5 + len(encoded)] = encoded
        catalog[offset * 850 : (offset + 1) * 850] = record
    (tmp_path / "qdb-type-080.bin").write_bytes(struct.pack("<II", 850, 3) + bytes(catalog))

    destination = tmp_path / "budget-only.sqlite"
    write_transactions(destination, [], source_format="test-qdb")
    # Group sentinel and account rows are excluded; only the child is a category.
    assert write_qdb_category_catalog_to_sqlite(tmp_path, destination) == 1

    with sqlite3.connect(destination) as connection:
        connection.execute(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, year, month, item_count, "
            "item_index, category_qid, flags, budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 1, 1, 0, 11, 0, '100', '0')"
        )
        assert connection.execute(
            "SELECT name, depth, parent_id IS NOT NULL FROM categories ORDER BY depth"
        ).fetchall() == [("Food", 0, 0), ("Food:Groceries", 1, 1)]
        assert connection.execute(
            "SELECT category_name FROM budget_analytics WHERE category_qid = 11"
        ).fetchone() == ("Food:Groceries",)


def test_group_sentinel_budget_lines_resolve_to_parent_category(tmp_path):
    # Synthetic: "Food:ZZZZZ" and nested "Home:Garden:ZZZZZ" are Quicken's
    # group-remainder sentinels.  They stay out of categories, but their budget
    # amounts resolve to the parent with is_parent_remainder = 1.
    records = (
        (31, 1, "Food"),
        (32, 1, "Food:Groceries"),
        (33, 1, "Food:ZZZZZ"),
        (34, 1, "Home:Garden"),
        (35, 1, "Home:Garden:ZZZZZ"),
        (36, 3, "Checking"),
    )
    catalog = bytearray(850 * len(records))
    for offset, (qid, type_code, name) in enumerate(records):
        record = catalog[offset * 850 : (offset + 1) * 850]
        struct.pack_into("<I", record, 0, qid)
        record[4] = type_code
        encoded = name.encode() + b"\0"
        record[5 : 5 + len(encoded)] = encoded
        catalog[offset * 850 : (offset + 1) * 850] = record
    (tmp_path / "qdb-type-080.bin").write_bytes(
        struct.pack("<II", 850, len(records)) + bytes(catalog)
    )

    destination = tmp_path / "sentinels.sqlite"
    write_transactions(destination, [], source_format="test-qdb")
    assert write_qdb_category_catalog_to_sqlite(tmp_path, destination) == 3

    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, year, month, item_count, "
            "item_index, category_qid, flags, budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 1, 4, ?, ?, 0, ?, '0')",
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
            "SELECT qdb_handle, name, parent_name FROM category_group_sentinels ORDER BY qdb_handle"
        ).fetchall() == [(33, "Food:ZZZZZ", "Food"), (35, "Home:Garden:ZZZZZ", "Home:Garden")]
        assert connection.execute(
            "SELECT item_index, category_qid, category_name, category_id, "
            "is_parent_remainder, budget_amount FROM budget_analytics ORDER BY item_index"
        ).fetchall() == [
            (0, 33, "Food", category_ids["Food"], 1, "250.00"),
            (1, 32, "Food:Groceries", category_ids["Food:Groceries"], 0, "40.00"),
            (2, 36, None, None, 0, "10.00"),
            (3, 35, "Home:Garden", category_ids["Home:Garden"], 1, "75.00"),
        ]


def test_budget_analytics_category_status_keeps_every_budget_row(tmp_path):
    # Synthetic: one budget line per resolution path, plus a handle that
    # resolves to nothing.  Every line must survive with its amount.
    records = ((21, 1, "Food"), (22, 1, "Food:Groceries"), (23, 1, "Food:ZZZZZ"))
    catalog = bytearray(850 * len(records))
    for offset, (qid, type_code, name) in enumerate(records):
        record = catalog[offset * 850 : (offset + 1) * 850]
        struct.pack_into("<I", record, 0, qid)
        record[4] = type_code
        encoded = name.encode() + b"\0"
        record[5 : 5 + len(encoded)] = encoded
        catalog[offset * 850 : (offset + 1) * 850] = record
    (tmp_path / "qdb-type-080.bin").write_bytes(
        struct.pack("<II", 850, len(records)) + bytes(catalog)
    )

    destination = tmp_path / "status.sqlite"
    write_transactions(
        destination, [], source_format="test-qdb", accounts=[("Synthetic Bank", "Bank")]
    )
    with sqlite3.connect(destination) as connection:
        connection.execute("UPDATE accounts SET qdb_handle = 24 WHERE name = 'Synthetic Bank'")
    write_qdb_category_catalog_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO budgets(budget_qid, budget_name, budget_date, year, month, item_count, "
            "item_index, category_qid, flags, budget_amount, secondary_amount) "
            "VALUES (1, 'Plan', '2026-01-01', 2026, 1, 5, ?, ?, 0, ?, '0')",
            [
                (0, 22, "40.00"),
                (1, 23, "250.00"),
                (2, 24, "10.00"),
                (3, 99, "42.50"),
                (4, 21, "5.00"),
            ],
        )
        category_ids = dict(connection.execute("SELECT name, id FROM categories"))
        assert connection.execute(
            "SELECT item_index, category_qid, category_status, category_name, category_id, "
            "budget_amount FROM budget_analytics ORDER BY item_index"
        ).fetchall() == [
            (0, 22, "category", "Food:Groceries", category_ids["Food:Groceries"], "40.00"),
            (1, 23, "group", "Food", category_ids["Food"], "250.00"),
            (2, 24, "account", None, None, "10.00"),
            (3, 99, "unresolved", None, None, "42.50"),
            (4, 21, "category", "Food", category_ids["Food"], "5.00"),
        ]


def test_budget_analytics_category_status_reaches_existing_exports(tmp_path):
    destination = tmp_path / "existing.sqlite"
    write_transactions(destination, [], source_format="test-qdb")
    with sqlite3.connect(destination) as connection:
        # Simulate a file written before category_status existed.
        connection.execute("DROP VIEW budget_analytics")
        connection.execute("CREATE VIEW budget_analytics AS SELECT 1 AS budget_qid")

    write_transactions(destination, [], source_format="test-qdb")
    with sqlite3.connect(destination) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(budget_analytics)")]
        count = connection.execute("SELECT COUNT(*) FROM budget_analytics").fetchone()[0]
    assert columns[-1] == "category_status"
    # budgets is dropped and rebuilt on every export, so the view is empty here
    # but must still be queryable.
    assert count == 0
