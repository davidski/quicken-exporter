import sqlite3
import struct

import pytest

from qdf_tools.qdb_reports import (
    parse_qdb_reports,
    report_type_name,
    write_qdb_reports_to_sqlite,
)


def _report_extract(
    rounding_checked: int = 1,
    date_range: int = 23,
    interval: int = 18,
    header_setting: int = 2,
    report_type: int = 13,
    category_ref: int | None = None,
    report_option: int = 0,
    status_words: tuple[int, int] = (0xFFFE, 0xFFFF),
    group9_ref: int | None = None,
    statuses: tuple[int, ...] = (),
) -> bytes:
    filter_size = (
        281
        + (2 if category_ref is not None else 0)
        + (2 if group9_ref is not None else 0)
        + 2 * len(statuses)
    )
    report_filter = bytearray(filter_size)
    struct.pack_into("<H", report_filter, 0x18 + 6 * 2, 64)
    struct.pack_into("<64H", report_filter, 0x98, 1, 14, *([0] * 61), 0xFFFF)
    if category_ref is not None:
        struct.pack_into("<H", report_filter, 0x18 + 7 * 2, 1)
        struct.pack_into("<H", report_filter, 0x118, category_ref)
    if group9_ref is not None:
        struct.pack_into("<H", report_filter, 0x18 + 9 * 2, 1)
        group9_offset = 0x118 + (2 if category_ref is not None else 0)
        struct.pack_into("<H", report_filter, group9_offset, group9_ref)
    if statuses:  # cleared-status group: capacity, used count, then its values
        struct.pack_into("<H", report_filter, 0x18 + 10 * 2, len(statuses))
        struct.pack_into("<H", report_filter, 0x4C, len(statuses))
        status_offset = 0x118 + 2 * ((category_ref is not None) + (group9_ref is not None))
        struct.pack_into(f"<{len(statuses)}H", report_filter, status_offset, *statuses)
    struct.pack_into("<H", report_filter, 0x0C, status_words[0])
    struct.pack_into("<H", report_filter, 0x10, status_words[1])

    record = bytearray(466 + len(report_filter))
    struct.pack_into("<IIIIII", record, 0, 66, 6381, 12, 124, 1, len(record))
    record[0x78 : 0x78 + len(b"CARVINGREPORT\0")] = b"CARVINGREPORT\0"
    struct.pack_into("<I", record, 0x78 + 0x46, report_type)
    struct.pack_into("<H", record, 0x78 + 0x42, header_setting)
    struct.pack_into("<H", record, 0x78 + 0x4A, 1)
    struct.pack_into("<H", record, 0x78 + 0x4E, report_option)
    struct.pack_into("<H", record, 0x78 + 0x52, date_range)
    struct.pack_into("<H", record, 0x78 + 0x56, interval)
    struct.pack_into("<I", record, 0x78 + 0x76, rounding_checked)
    struct.pack_into("<I", record, 0x78 + 0x112, len(report_filter))
    record[466:] = report_filter
    return struct.pack("<4sIII", b"QRPT", 1, 466, 1) + struct.pack("<II", 21, len(record)) + record


def _catalog() -> bytes:
    records = bytearray(850 * 2)
    struct.pack_into("<I", records, 0, 1)
    records[4] = 3
    records[5 : 5 + len(b"Checking (Main)\0")] = b"Checking (Main)\0"
    struct.pack_into("<I", records, 850, 14)
    records[854] = 3
    records[855 : 855 + len(b"Checking (Pat)\0")] = b"Checking (Pat)\0"
    return struct.pack("<II", 850, 2) + records


def test_parse_qdb_reports_recovers_carving_report(tmp_path):
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_report_extract())

    reports = parse_qdb_reports(source)

    assert len(reports) == 1
    report = reports[0]
    assert (report.qdb_index, report.qdb_qid, report.name, report.report_type) == (
        21,
        66,
        "CARVINGREPORT",
        13,
    )
    account_filter = report.components[0].report_filter.groups[6]
    component = report.components[0]
    assert component.organization_code == 2
    assert component.organization == "Cash flow basis"
    assert component.header_setting_code == 2
    assert component.header_setting == "Cash flow basis"
    assert component.rounding_code == 1
    assert component.rounding_checked is True
    assert component.rounding == "Cents (no rounding)"
    assert component.date_range_code == 23
    assert component.date_range == "Last 12 months"
    assert component.interval_code == 18
    assert component.interval == "Month"
    assert component.category_filter_mode_code is None
    assert component.category_filter_mode == "Include values with any categories"
    assert component.account_filter_mode == "Only selected accounts"
    assert component.status_filter_all is True
    assert account_filter.kind == "account"
    assert account_filter.capacity == 64
    assert account_filter.values == ((0, 1), (1, 14))


@pytest.mark.parametrize(
    ("code", "name"),
    [
        (13, "Cash Flow (graph)"),
        (32, "Spending by Category"),
        (42, "Spending by Payee"),
        (99, "Unknown report type 99"),
    ],
)
def test_report_type_name(code, name):
    assert report_type_name(code) == name


def test_write_qdb_reports_to_existing_sqlite(tmp_path):
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(_report_extract())
    catalog = tmp_path / "qdb-type-080.bin"
    catalog.write_bytes(_catalog())
    destination = tmp_path / "financial.sqlite"
    with sqlite3.connect(destination) as connection:
        connection.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute("INSERT INTO metadata VALUES ('schema_version', '2')")

    assert write_qdb_reports_to_sqlite(source, destination, catalog) == 1

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT name, report_type, report_type_name FROM reports"
        ).fetchone() == ("CARVINGREPORT", 13, "Cash Flow (graph)")
        assert connection.execute(
            """SELECT entity_ref, entity_name
               FROM report_filter_values AS value
               JOIN report_filter_groups AS filter_group
                 ON filter_group.id = value.filter_group_id
               WHERE filter_group.semantic_kind = 'account'
               ORDER BY value.slot"""
        ).fetchall() == [(1, "Checking (Main)"), (14, "Checking (Pat)")]
        assert connection.execute(
            "SELECT value FROM metadata WHERE key = 'saved_report_count'"
        ).fetchone() == ("1",)
        assert connection.execute(
            "SELECT value FROM metadata WHERE key = 'schema_version'"
        ).fetchone() == ("2",)  # the report writer never changes the version
        for table in ("reports", "report_components", "report_filter_groups"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            assert not any("raw" in column for column in columns)
        assert connection.execute(
            """SELECT report_name, report_type_name, selected_account_count,
                      selected_accounts, selected_category_count, selected_categories
               FROM report_settings"""
        ).fetchone() == (
            "CARVINGREPORT",
            "Cash Flow (graph)",
            2,
            "Checking (Main), Checking (Pat)",
            0,
            "",
        )
        assert connection.execute(
            """SELECT organization_code, organization,
                      header_setting_code, header_setting,
                      rounding_code, rounding, rounding_checked,
                      date_range_code, date_range, interval_code, interval,
                      account_filter_mode,
                      category_filter_mode_code, category_filter_mode,
                      category_filter_value_count, category_filter_values
               FROM report_settings"""
        ).fetchone() == (
            2,
            "Cash flow basis",
            2,
            "Cash flow basis",
            1,
            "Cents (no rounding)",
            1,
            23,
            "Last 12 months",
            18,
            "Month",
            "Only selected accounts",
            None,
            "Include values with any categories",
            0,
            "",
        )
        assert connection.execute(
            """SELECT subtotal, sort_by, transfer_mode_code, transfer_mode,
                          subcategory_mode_code, subcategory_mode,
                          status_not_cleared, status_newly_cleared, status_reconciled
                   FROM report_settings"""
        ).fetchone() == (None, None, 0, "Include all", 0, None, 1, 1, 1)
        # Only decoded filter groups are stored.
        assert connection.execute(
            "SELECT group_index, semantic_kind FROM report_filter_groups ORDER BY group_index"
        ).fetchall() == [(6, "account"), (7, "category"), (9, "tag")]
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'saved_report%' OR name LIKE '%_words'"
        ).fetchone() == (0,)


COMPONENT_START = 16 + 8 + 0x78


def _component(tmp_path, settings=None, **extract):
    """Parse one synthetic report, with extra u16 words written at component offsets."""
    data = bytearray(_report_extract(**extract))
    for offset, value in (settings or {}).items():
        struct.pack_into("<H", data, COMPONENT_START + offset, value)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(data)
    return parse_qdb_reports(source)[0].components[0]


def test_parse_qdb_reports_decodes_custom_dates(tmp_path):
    component = _component(
        tmp_path,
        {0x5A: 0x0101, 0x5C: 0x007C, 0x5E: 0x0C1F, 0x60: 0x007C},
        date_range=0xFFFF,
    )

    assert component.date_range == "Custom range"
    assert component.custom_start_date.isoformat() == "2024-01-01"
    assert component.custom_end_date.isoformat() == "2024-12-31"


ALL_STATUSES = {"status_not_cleared": True, "status_newly_cleared": True, "status_reconciled": True}

DISPLAY_CONTROL_CASES = [
    pytest.param(
        {"category_ref": 14},
        {},
        {
            "category_filter_mode_code": None,
            "category_filter_mode": "All categories except selected",
        },
        id="selected-categories",
    ),
    pytest.param(
        {"rounding_checked": 0, "date_range": 2},
        {},
        {"rounding_checked": False, "rounding": None, "date_range": "Year to date"},
        id="unchecked-rounding-year-to-date",
    ),
    pytest.param(
        # +0x76 bit 0 is the cents flag on every report type.
        {"rounding_checked": 1, "date_range": 2, "report_type": 9},
        {},
        {"report_type_name": "Investment Transactions", "rounding_checked": True},
        id="investment-transactions-cents",
    ),
    pytest.param(
        {
            "header_setting": 10,
            "report_type": 7,
            "category_ref": 14,
            "status_words": (0x9FFE, 0x9FFF),
        },
        {0x96: 2, 0x9A: 0},
        {
            "header_setting": "Sort by: Account/Date",
            "sort_by": "Account/Date",
            "account_filter_mode": "Only selected accounts",
            "category_filter_mode": "All categories except selected",
            "transfer_mode": "Exclude internal",
            "subcategory_mode": "Show all",
            **ALL_STATUSES,
        },
        id="itemized-categories",
    ),
    pytest.param(
        {
            "rounding_checked": 0,
            "date_range": 0xFFFF,
            "report_type": 4,
            "category_ref": 14,
            "report_option": 0x020B,
            "status_words": (0xFFFF, 0xFFFF),
        },
        {0x96: 1, 0x9A: 3},
        {
            "subtotal": "Don't subtotal",
            "sort_by": "Date/Account",
            "account_filter_mode": "All accounts except selected",
            "category_filter_mode": "All categories except selected",
            "transfer_mode": "Include all",
            "subcategory_mode": "Show all",
        },
        id="grocery-transactions",
    ),
    pytest.param(
        {
            "report_type": 4,
            "report_option": 0x020D,
            "status_words": (0x9FEE, 0x9FFF),
            "statuses": (0,),
        },
        {0xB2: 2},
        {
            "rounding_checked": True,
            "transfer_mode": "Exclude self-transfers",
            "status_not_cleared": True,
            "status_newly_cleared": False,
            "status_reconciled": False,
        },
        id="uncleared-status-only",
    ),
    pytest.param(
        {
            "date_range": 0xFFFF,
            "report_type": 32,
            "report_option": 0x020B,
            "status_words": (0xFF7F, 0xFFFF),
            "group9_ref": 11,
        },
        {},
        {
            "heading_column": "Year",
            "tag_filter_mode": "Include only selected",
            "transfer_mode": "Exclude self-transfers",
            "subcategory_mode": "Hide all",
            **ALL_STATUSES,
        },
        id="household-tags",
    ),
    pytest.param(
        {
            "rounding_checked": 0,
            "header_setting": 0,
            "report_type": 14,
            "category_ref": 14,
            "report_option": 0x020D,
            "status_words": (0xFFFE, 0xFFFF),
        },
        {0x92: 2, 0x9A: 1, 0xB2: 1},
        {
            "heading_row": "Category",
            "heading_column": "Don't subtotal",
            "subtotal": "Don't subtotal",
            "category_filter_mode": "All categories except selected",
            "transfer_mode": "Exclude all",
            "subcategory_mode": "Show all",
            "status_not_cleared": True,
            "status_newly_cleared": True,
            "status_newly_reconciled": True,
            "status_reconciled": True,
        },
        id="expense-summary",
    ),
    pytest.param(
        {"report_type": 20, "report_option": 0x020D},
        {},
        {"header_setting": None, "organization": None, "budget": None},
        id="budget-last-12-months",
    ),
    pytest.param(
        {"report_type": 20, "date_range": 3, "interval": 0, "report_option": 0x0208},
        {},
        {"date_range": "Last month", "interval": None, "budget": None},
        id="budget-last-month",
    ),
    pytest.param(
        {"report_type": 1, "interval": 0xFFFF, "report_option": 0x020F},
        {0x96: 8},
        {"header_setting": None, "interval": "Year"},
        id="portfolio-by-year",
    ),
    pytest.param(
        {
            "report_type": 2,
            "header_setting": 0,
            "interval": 0xFFFF,
            "report_option": 0x020F,
            "rounding_checked": 0,
        },
        {0x96: 8},
        {"interval": "Year", "rounding_checked": False, "transfer_mode": None},
        id="type-2-unchecked-rounding",
    ),
    pytest.param(
        {
            "report_type": 29,
            "category_ref": 14,
            "report_option": 0x020D,
            "status_words": (0xFFFE, 0xFFFF),
        },
        {0x92: 6, 0x9A: 5, 0xB2: 3},
        {
            "transfer_mode": "Exclude internal",
            "subcategory_mode": "Hide all",
            "status_newly_reconciled": True,
            **ALL_STATUSES,
        },
        id="cash-flow-table-categories",
    ),
    pytest.param(
        {
            "report_type": 29,
            "date_range": 2,
            "report_option": 0x0206,
            "status_words": (0xFFFE, 0xFFFF),
        },
        {0x92: 6, 0x9A: 5, 0xB2: 2},
        {
            "transfer_mode": "Exclude self-transfers",
            "status_newly_reconciled": None,
            **ALL_STATUSES,
        },
        id="cash-flow-table-checking",
    ),
    pytest.param(
        {"report_type": 13, "report_option": 0x020D},
        {0xB2: 2},
        {"organization": "Cash flow basis", "transfer_mode": "Exclude self-transfers"},
        id="cash-flow-graph",
    ),
    # On type 29, +0x9A is the custom-range interval, not subcategories (+0x92).
    pytest.param(
        {"report_type": 29, "report_option": 0x020D},
        {0x9A: 5},
        {"subcategory_mode": None},
        id="cash-flow-table-interval-word-not-subcategories",
    ),
    pytest.param(
        {"report_type": 29, "date_range": 0xFFFF, "interval": 0xFFFF, "report_option": 0x020B},
        {0x9A: 8},
        {"interval": "Year"},
        id="cash-flow-table-custom-range-year",
    ),
    pytest.param(
        {"report_type": 4, "date_range": 0xFFFF, "report_option": 0x020B},
        {0x9A: 2},
        {"sort_by": "Account/Date"},
        id="transactions-sort-account-date",
    ),
    pytest.param(
        {"report_type": 13, "report_option": 0x020D},
        {0x9A: 5},
        {"subcategory_mode": None},
        id="cash-flow-graph-subcategory-word-5",
    ),
    pytest.param(
        # +0x9E = 0 no longer means cents on Transaction reports.
        {"rounding_checked": 0, "report_type": 4, "report_option": 0x020D},
        {0x9A: 3},
        {"rounding_checked": False, "subcategory_mode": "Show all"},
        id="transactions-cents-unchecked",
    ),
]


@pytest.mark.parametrize(("extract", "settings", "expected"), DISPLAY_CONTROL_CASES)
def test_parse_qdb_reports_decodes_display_controls(tmp_path, extract, settings, expected):
    component = _component(tmp_path, settings, **extract)

    assert {name: getattr(component, name) for name in expected} == expected


@pytest.mark.parametrize(
    ("header_word", "mode"),
    [(0xFFFE, "Only selected accounts"), (0xFFFF, "All accounts except selected")],
)
def test_account_filter_direction_comes_from_header_bit_0(tmp_path, header_word, mode):
    component = _component(tmp_path, status_words=(header_word, 0xFFFF))

    assert component.account_filter_mode == mode
    assert component.status_filter_all is True


def test_category_filter_with_bit_1_clear_is_unknown(tmp_path):
    component = _component(tmp_path, category_ref=14, status_words=(0xFFFC, 0xFFFF))

    assert component.category_filter_mode is None


def test_next_record_qid_comes_from_report_header(tmp_path):
    data = bytearray(_report_extract())
    struct.pack_into("<I", data, 16 + 8 + 0x3C, 12850)
    source = tmp_path / "qdb-reports.bin"
    source.write_bytes(data)

    assert parse_qdb_reports(source)[0].next_record_qid == 12850


def test_custom_to_date_ignores_the_stored_end_date(tmp_path):
    component = _component(
        tmp_path,
        {0x5A: 0x0101, 0x5C: 0x0078, 0x5E: 0x0312, 0x60: 0x007D},
        date_range=0xFFFF,
        report_option=0x020F,
    )

    assert component.date_range == "Custom to date"
    assert component.custom_start_date.isoformat() == "2020-01-01"
    assert component.custom_end_date is None
