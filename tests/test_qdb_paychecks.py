import sqlite3
import struct

from qdf_tools.qdb_paychecks import (
    PAYCHECK_HEADER_SIZE,
    PAYCHECK_LINE_AMOUNT_OFFSET,
    PAYCHECK_LINE_FLAGS_OFFSET,
    PAYCHECK_LINE_SIZE,
    PAYCHECK_RECORD,
    write_qdb_paychecks_to_sqlite,
)
from qdf_tools.sqlite_export import write_transactions


def _record(qdb_handle, name, lines=(), gross_cents=0):
    record = bytearray(0xA01)
    struct.pack_into("<I", record, 0, qdb_handle)
    record[4 : 4 + len(name)] = name.encode("ascii")
    struct.pack_into("<q", record, 0x47, gross_cents)
    struct.pack_into("<H", record, 0x5B, len(lines))
    for index, (target, amount_cents, line_type) in enumerate(lines):
        offset = PAYCHECK_HEADER_SIZE + index * PAYCHECK_LINE_SIZE
        struct.pack_into("<I", record, offset, target)
        struct.pack_into("<q", record, offset + PAYCHECK_LINE_AMOUNT_OFFSET, amount_cents)
        struct.pack_into("<I", record, offset + PAYCHECK_LINE_FLAGS_OFFSET, line_type << 6)
    return record


def _write_extract(directory, records):
    record_size = len(records[0])
    with (directory / PAYCHECK_RECORD).open("wb") as stream:
        stream.write(struct.pack("<II", record_size, len(records)))
        for record in records:
            stream.write(record)


def test_paychecks_decode_lines_gross_and_budget_targets(tmp_path):
    _write_extract(
        tmp_path,
        [
            _record(
                8001,
                "Bigco",
                [(7001, 12_345, 1), (7002, -2_300, 2), (7999, 500, 6)],
                gross_cents=88_888,
            ),
            _record(8003, "Example Local", gross_cents=4_321),
        ],
    )
    destination = tmp_path / "paychecks.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as connection:
        connection.execute(
            "INSERT INTO categories(name, qdb_handle) VALUES ('Example Category', 7001)"
        )
        connection.execute(
            "INSERT INTO categories(name, qdb_handle) VALUES ('Collision Category', 8003)"
        )
        connection.execute(
            "INSERT INTO accounts(name, account_type, qdb_handle) "
            "VALUES ('Example Transfer', 'Banking', 7002)"
        )
        connection.executemany(
            "INSERT INTO budgets("
            "budget_qid, budget_name, budget_date, fiscal_year, year, month, item_count, "
            "item_index, category_qdb_handle, flags, budget_amount, secondary_amount) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "Example", "2026-01-01", 2026, 2026, 1, 1, 0, 8001, 0, "1.00", "0.00"),
                (1, "Example", "2026-01-01", 2026, 2026, 1, 1, 1, 8003, 0, "1.00", "0.00"),
            ],
        )

    assert write_qdb_paychecks_to_sqlite(tmp_path, destination) == (2, 3)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT qdb_handle, name, gross_amount, gross_amount_cents "
            "FROM paychecks ORDER BY qdb_handle"
        ).fetchall() == [(8001, "Bigco", "123.45", 12_345), (8003, "Example Local", "43.21", 4_321)]
        assert connection.execute(
            "SELECT line_number, target_qdb_handle, target_kind, category_id, account_id, "
            "line_type, amount, amount_cents FROM paycheck_items ORDER BY line_number"
        ).fetchall() == [
            (1, 7001, "category", 1, None, 1, "123.45", 12_345),
            (2, 7002, "account", None, 1, 2, "-23.00", -2_300),
            (3, 7999, "unresolved", None, None, 6, "5.00", 500),
        ]
        assert connection.execute(
            "SELECT category_status, paycheck_name FROM budget_analytics ORDER BY item_index"
        ).fetchall() == [("paycheck", "Bigco"), ("ambiguous", "Example Local")]
