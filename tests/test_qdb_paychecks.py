import sqlite3
import struct

import pytest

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


def test_paychecks_decode_lines_and_gross(tmp_path):
    _write_extract(
        tmp_path,
        [
            _record(
                8001,
                "Example Payroll",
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
            "INSERT INTO accounts(name, account_type, qdb_handle) "
            "VALUES ('Example Transfer', 'Banking', 7002)"
        )

    assert write_qdb_paychecks_to_sqlite(tmp_path, destination) == (2, 3)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT qdb_handle, name, gross_amount, gross_amount_cents "
            "FROM paychecks ORDER BY qdb_handle"
        ).fetchall() == [
            (8001, "Example Payroll", "123.45", 12_345),
            (8003, "Example Local", "43.21", 4_321),
        ]
        assert connection.execute(
            "SELECT line_number, target_qdb_handle, target_kind, category_id, account_id, "
            "line_type, amount, amount_cents FROM paycheck_items ORDER BY line_number"
        ).fetchall() == [
            (1, 7001, "category", 1, None, 1, "123.45", 12_345),
            (2, 7002, "account", None, 1, 2, "-23.00", -2_300),
            (3, 7999, "unresolved", None, None, 6, "5.00", 500),
        ]


def test_missing_paycheck_extract_raises(tmp_path):
    destination = tmp_path / "paychecks.sqlite"
    write_transactions(destination, [])
    with pytest.raises(FileNotFoundError, match="qdb-type-0c6.bin"):
        write_qdb_paychecks_to_sqlite(tmp_path, destination)
