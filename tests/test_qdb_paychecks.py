import sqlite3
import struct

import pytest

from qdf_tools.qdb_paychecks import write_qdb_paychecks_to_sqlite
from qdf_tools.sqlite_export import write_transactions


def _record(record_qid, paycheck_id, name, lines=(), gross_cents=0):
    # Type-0xc6 layout: +0x00 record QID, +0x04 name, +0x47 stored gross,
    # +0x53 paycheck ID (what budgets reference), +0x5B line count, lines from
    # +0x61 every 0x4D bytes (target +0x00, memo string ID +0x08, cents +0x0C,
    # flags +0x14).
    record = bytearray(0xA01)
    struct.pack_into("<I", record, 0x00, record_qid)
    record[0x04 : 0x04 + len(name)] = name.encode("ascii")
    struct.pack_into("<q", record, 0x47, gross_cents)
    struct.pack_into("<I", record, 0x53, paycheck_id)
    struct.pack_into("<H", record, 0x5B, len(lines))
    for index, (target, amount_cents, line_type, *memo_ref) in enumerate(lines):
        offset = 0x61 + index * 0x4D
        struct.pack_into("<I", record, offset + 0x00, target)
        struct.pack_into("<I", record, offset + 0x08, memo_ref[0] if memo_ref else 0)
        struct.pack_into("<q", record, offset + 0x0C, amount_cents)
        struct.pack_into("<I", record, offset + 0x14, line_type << 6)
    return record


def _write_extract(directory, records):
    record_size = len(records[0])
    with (directory / "qdb-type-0c6.bin").open("wb") as stream:
        stream.write(struct.pack("<II", record_size, len(records)))
        for record in records:
            stream.write(record)


def test_paychecks_decode_lines_and_gross(tmp_path):
    _write_extract(
        tmp_path,
        [
            _record(
                2,
                8001,
                "Example Payroll",
                [
                    (7001, 12_345, 1),
                    (7002, -2_300, 2),
                    (7999, 500, 6),
                    (7001, -100, 3),
                    (7001, 5, 4),
                ],
                gross_cents=88_888,
            ),
            _record(3, 8003, "Example Local", gross_cents=4_321),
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

    assert write_qdb_paychecks_to_sqlite(tmp_path, destination) == (2, 5)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT qdb_handle, record_qid, name, gross_amount, gross_amount_cents "
            "FROM paychecks ORDER BY qdb_handle"
        ).fetchall() == [
            (8001, 2, "Example Payroll", "123.45", 12_345),
            (8003, 3, "Example Local", "43.21", 4_321),
        ]
        assert connection.execute(
            "SELECT line_number, target_qdb_handle, target_kind, category_id, account_id, "
            "line_type, amount, amount_cents FROM paycheck_splits ORDER BY line_number"
        ).fetchall() == [
            (1, 7001, "category", 1, None, 1, "123.45", 12_345),
            (2, 7002, "account", None, 1, 2, "-23.00", -2_300),
            (3, 7999, "unresolved", None, None, 6, "5.00", 500),
            (4, 7001, "category", 1, None, 3, "-1.00", -100),
            (5, 7001, "category", 1, None, 4, "0.05", 5),
        ]
        assert connection.execute(
            "SELECT line_type, line_type_name FROM paycheck_splits ORDER BY line_number"
        ).fetchall() == [
            (1, "gross_pay"),
            (2, "employee_deduction"),
            (6, "employer_contribution"),
            (3, None),
            (4, None),
        ]


def test_split_target_kind_follows_the_ids(tmp_path):
    # Handle 7001 names both an account and a category (the dual-listed "Cash"
    # case): the account wins. The label is generated from the IDs.
    _write_extract(tmp_path, [_record(2, 8001, "Example Payroll", [(7001, 1_000, 1)])])
    destination = tmp_path / "paychecks.sqlite"
    write_transactions(destination, [])
    with sqlite3.connect(destination) as connection:
        connection.execute("INSERT INTO categories(name, qdb_handle) VALUES ('Cash', 7001)")
        connection.execute(
            "INSERT INTO accounts(name, account_type, qdb_handle) VALUES ('Cash', 'Cash', 7001)"
        )

    write_qdb_paychecks_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        split = "SELECT target_kind, category_id, account_id FROM paycheck_splits"
        assert connection.execute(split).fetchall() == [("account", None, 1)]
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("UPDATE paycheck_splits SET category_id = 1")
        connection.execute("DELETE FROM accounts")
        assert connection.execute(split).fetchall() == [("unresolved", None, None)]


def test_paycheck_lines_carry_their_memo(tmp_path):
    _write_extract(
        tmp_path,
        [_record(2, 8001, "Example Payroll", [(7001, 1_000, 1, 501), (7001, -10, 3, 0)])],
    )
    (tmp_path / "qdb-string-map.tsv").write_text("501\tExample bonus\n", encoding="utf-8")
    destination = tmp_path / "paychecks.sqlite"
    write_transactions(destination, [])

    write_qdb_paychecks_to_sqlite(tmp_path, destination)
    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT line_number, memo FROM paycheck_splits ORDER BY line_number"
        ).fetchall() == [(1, "Example bonus"), (2, None)]


def test_missing_paycheck_extract_raises(tmp_path):
    destination = tmp_path / "paychecks.sqlite"
    write_transactions(destination, [])
    with pytest.raises(FileNotFoundError, match="qdb-type-0c6.bin"):
        write_qdb_paychecks_to_sqlite(tmp_path, destination)


def test_paycheck_link_needs_the_flag_and_a_live_paycheck_id(tmp_path):
    _write_extract(tmp_path, [_record(2, 8001, "Example Payroll")])
    # (register ref, 0x0f7 flags at +0x5F, 0x0f8 schedule ID at +336)
    rows = [
        (101, 0x8000, 8001),  # paycheck deposit: linked
        (102, 0x0000, 8001),  # same ID on an unflagged row (a schedule): not a paycheck
        (103, 0x8008, 4444),  # flagged, definition deleted: paycheck, no link
        (104, 0x0004, 0),
    ]
    registers = bytearray(struct.pack("<II", 211, len(rows)))
    companions = bytearray(struct.pack("<II", 360, len(rows)))
    for ref, flags, schedule_id in rows:
        row = bytearray(211)
        struct.pack_into("<I", row, 0, ref)
        struct.pack_into("<I", row, 0x5F, flags)
        registers += row
        companion = bytearray(360)
        struct.pack_into("<I", companion, 0, ref)
        struct.pack_into("<I", companion, 336, schedule_id)
        companions += companion
    (tmp_path / "qdb-type-0f7.bin").write_bytes(registers)
    (tmp_path / "qdb-type-0f8.bin").write_bytes(companions)
    destination = tmp_path / "paychecks.sqlite"
    write_transactions(destination, [], accounts=[("Checking", "Banking")])
    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO transactions(account_id, transaction_date, amount, qdb_register_ref) "
            "SELECT id, '2024-01-15', '100.00', ? FROM accounts",
            [(ref,) for ref, _, _ in rows],
        )

    write_qdb_paychecks_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT qdb_register_ref, is_paycheck, paycheck_qdb_handle FROM transactions "
            "ORDER BY qdb_register_ref"
        ).fetchall() == [(101, 1, 8001), (102, 0, None), (103, 1, None), (104, 0, None)]
