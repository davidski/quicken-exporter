from __future__ import annotations

import sqlite3
import struct

from qdf_tools.qhi_idb import export_qhi_to_sqlite


def _payload(record_type: int, record_id: int, body: bytes) -> bytes:
    return bytes((0x40, record_type, 0x80)) + struct.pack("<I", record_id) + b"\x00" * 12 + body


def _valuation_payload(record_id: int, item_id: int, date_raw: int, value: float) -> bytes:
    return (
        bytes((0x26, 0x13, 0x80))
        + struct.pack("<I", record_id)
        + b"\x00" * 8
        + struct.pack("<IHIHdH", item_id, 1, date_raw, 2, value, 3)
    )


def _policy_payload(record_id: int, coverage: float) -> bytes:
    return (
        bytes((0x32, 0x06, 0x80))
        + struct.pack("<I", record_id)
        + b"\x00" * 8
        + struct.pack("<d", coverage)
        + b"\x01\x00Homeowner/Renter\x00\x08\x00Example Insurer\x00"
    )


def _fixture() -> bytes:
    header = bytearray(0x62)
    header[0x5C:0x62] = b"QSTUFF"
    room = _payload(5, 10, b"Kitchen\x00")
    policy = _policy_payload(20, 100000.0)
    item = _payload(
        1,
        30,
        b"".join(
            (
                struct.pack("<HI", 1, 10),
                struct.pack("<HI", 2, 20),
                struct.pack("<HI", 3, 1),
                struct.pack("<HI", 4, 1),
                struct.pack("<Hd", 5, 250.0),
                struct.pack("<Hd", 6, 200.0),
                struct.pack("<HI", 7, 0x7A0304),
                b"\x08\x00Example Store\x00",
                b"\x09\x00Example Widget\x00",
                b"\x0a\x00Grey\x00",
                b"\x0b\x00Model X\x00",
                b"\x0c\x00SERIAL-0001\x00",
            )
        ),
    )
    older_valuation = _valuation_payload(31, 30, 0x7A0303, 120.0)
    latest_valuation = _valuation_payload(32, 30, 0x7A0304, 150.0)
    return (
        bytes(header)
        + b"\xff\xff"
        + room
        + b"\xff\xff"
        + policy
        + b"\xff\xff"
        + item
        + b"\xff\xff"
        + older_valuation
        + b"\xff\xff"
        + latest_valuation
        + b"\xff\xff"
    )


def _export(tmp_path):
    source = tmp_path / "QHI.IDB"
    destination = tmp_path / "qhi.sqlite"
    source.write_bytes(_fixture())
    return export_qhi_to_sqlite(source, destination), destination


def test_qhi_idb_item_resolves_room_policy_and_latest_valuation(tmp_path):
    counts, destination = _export(tmp_path)

    assert (counts["rooms"], counts["items"]) == (1, 1)
    with sqlite3.connect(destination) as connection:
        item = connection.execute(
            "SELECT r.name, i.description, i.purchase_location, i.make_model, "
            "i.serial_number, i.replacement_cost, i.original_price, i.resale_value, "
            "i.purchase_date, "
            "p.name, p.insurer, p.coverage FROM items i "
            "JOIN rooms r ON r.id = i.room_id "
            "JOIN insurance_policies p ON p.id = i.policy_id"
        ).fetchone()
    assert item == (
        "Kitchen",
        "Example Widget",
        "Example Store",
        "Model X",
        "SERIAL-0001",
        "250",
        "200",
        "150",
        "2022-03-04",
        "Homeowner/Renter",
        "Example Insurer",
        "100000",
    )


def test_qhi_idb_valuations_keep_every_dated_value(tmp_path):
    _, destination = _export(tmp_path)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT valuation_date, resale_value FROM item_valuations ORDER BY valuation_date"
        ).fetchall() == [("2022-03-03", "120"), ("2022-03-04", "150")]


def test_qhi_idb_schema_is_strict_and_stores_no_raw_fields(tmp_path):
    _, destination = _export(tmp_path)

    with sqlite3.connect(destination) as connection:
        assert connection.execute(
            "SELECT value FROM metadata WHERE key = 'schema_version'"
        ).fetchone() == ("11",)
        assert not connection.execute(
            "SELECT name FROM pragma_table_list "
            "WHERE type = 'table' AND NOT strict AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        columns = {
            table: {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            for table in tables
        }
    assert not {"item_fields", "raw_records"} & tables
    assert not {"field_3_integer", "field_4_integer"} & columns["items"]
    assert "suggested_value" not in columns["categories"]
    assert "valuation_date_raw" not in columns["item_valuations"]
    assert [table for table, names in columns.items() if "source_offset" in names] == []


def test_qhi_idb_export_reads_record_at_page_start(tmp_path):
    # QHI pages are 1024 bytes; the first record after the 18-byte page header has no
    # ff ff marker, only two header bytes before it.
    page = bytearray(_fixture())
    page += b"\x00" * (1024 - len(page))
    item = _payload(1, 40, struct.pack("<HIHI", 1, 10, 2, 20) + b"\x09\x00Example Gadget\x00")
    item = bytes((len(item) + 1,)) + item[1:]
    source = tmp_path / "QHI.IDB"
    source.write_bytes(bytes(page) + b"\x00" * 16 + b"\x67\x02" + item + b"\xff\xff")

    counts = export_qhi_to_sqlite(source, tmp_path / "qhi.sqlite")

    assert counts["items"] == 2
    with sqlite3.connect(tmp_path / "qhi.sqlite") as connection:
        assert connection.execute("SELECT description FROM items WHERE id = 40").fetchone() == (
            "Example Gadget",
        )
