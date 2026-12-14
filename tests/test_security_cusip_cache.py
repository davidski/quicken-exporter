"""Synthetic checks for the 0x0f3 security CUSIP cache. All refs and BIDs are invented."""

import sqlite3
import struct

from qdf_tools.qdb_financial import (
    SECURITY_CUSIP_CACHE_NAME,
    _security_cusip_cache,
    _security_record_columns,
)

SECURITY_RECORD_SIZE = 390
CACHE_RECORD_SIZE = 278
STRINGS = {1001: "AAA000001", 1002: "BBB000002"}


def _security_record(ref: int, fallback_ref: int) -> bytes:
    record = bytearray(SECURITY_RECORD_SIZE)
    struct.pack_into("<I", record, 0, ref)
    struct.pack_into("<I", record, 0xD4, fallback_ref)
    return bytes(record)


def _cache_record(ref: int, entries: list[tuple[int, int]], count: int | None = None) -> bytes:
    record = bytearray(CACHE_RECORD_SIZE)
    struct.pack_into("<I", record, 0, ref)
    struct.pack_into("<H", record, 4, len(entries) if count is None else count)
    for slot, (string_ref, bid) in enumerate(entries):
        offset = 0x26 + 24 * slot
        if offset + 8 > CACHE_RECORD_SIZE:
            break
        struct.pack_into("<I", record, offset, string_ref)
        struct.pack_into("<I", record, offset + 4, bid)
    return bytes(record)


def _write(directory, name, records, size):
    data = struct.pack("<II", size, len(records)) + b"".join(records)
    (directory / name).write_bytes(data)


def _write_0f2(directory, rows):
    _write(
        directory,
        "qdb-type-0f2.bin",
        [_security_record(ref, fallback) for ref, fallback in rows],
        SECURITY_RECORD_SIZE,
    )


def test_entries_decode_to_bid_keyed_refs(tmp_path):
    _write(
        tmp_path,
        SECURITY_CUSIP_CACHE_NAME,
        [_cache_record(7, [(1001, 55), (1002, 56)])],
        CACHE_RECORD_SIZE,
    )
    cache = _security_cusip_cache(tmp_path, STRINGS)
    count, entries = cache[7]
    assert count == 2
    assert [
        (e["entry_index"], e["bid"], e["cusip_string_ref"], e["cusip_id"]) for e in entries
    ] == [
        (0, 55, 1001, "AAA000001"),
        (1, 56, 1002, "BBB000002"),
    ]


def test_blank_and_unmapped_refs_keep_row_with_null_text(tmp_path):
    entries = [(0, 61), (0xFFFFFFFF, 62), (4242, 63)]  # zero, sentinel, unmapped
    _write(tmp_path, SECURITY_CUSIP_CACHE_NAME, [_cache_record(8, entries)], CACHE_RECORD_SIZE)
    _, rows = _security_cusip_cache(tmp_path, STRINGS)[8]
    assert [(r["bid"], r["cusip_string_ref"], r["cusip_id"]) for r in rows] == [
        (61, 0, None),
        (62, 0xFFFFFFFF, None),
        (63, 4242, None),
    ]


def test_duplicate_bid_keeps_first_match_like_the_native_lookup(tmp_path):
    _write(
        tmp_path,
        SECURITY_CUSIP_CACHE_NAME,
        [_cache_record(9, [(1001, 70), (1002, 70)])],
        CACHE_RECORD_SIZE,
    )
    count, rows = _security_cusip_cache(tmp_path, STRINGS)[9]
    assert count == 2  # raw count: two entries, one stored row
    assert [(r["bid"], r["entry_index"], r["cusip_id"]) for r in rows] == [(70, 0, "AAA000001")]


def test_writer_counts_show_duplicate_and_capacity_causes(tmp_path):
    from qdf_tools.qdb_financial import write_qdb_security_prices_to_sqlite
    from qdf_tools.sqlite_export import SCHEMA

    _write_0f2(tmp_path, [(30, 1001), (31, 1002)])
    _write(
        tmp_path,
        SECURITY_CUSIP_CACHE_NAME,
        [
            _cache_record(30, [(1001, 70), (1002, 70)]),  # duplicate BID: count 2, one row
            _cache_record(
                31, [(1002, 90 + slot) for slot in range(12)]
            ),  # over capacity: count 12, ten rows
        ],
        CACHE_RECORD_SIZE,
    )
    (tmp_path / "qdb-securities.tsv").write_text(
        "qdb_security_ref\tname\tsymbol\n30\tSynthetic A\t\n31\tSynthetic B\t\n", encoding="utf-8"
    )
    (tmp_path / "qdb-price-history.tsv").write_text(
        "qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume\n", encoding="utf-8"
    )
    (tmp_path / "qdb-string-map.tsv").write_text(
        "1001\tAAA000001\n1002\tBBB000002\n", encoding="utf-8"
    )
    destination = tmp_path / "out.sqlite"
    with sqlite3.connect(destination) as connection:
        connection.executescript(SCHEMA)
    write_qdb_security_prices_to_sqlite(tmp_path, destination)

    with sqlite3.connect(destination) as db:
        counts = dict(db.execute("SELECT qdb_security_ref, cusip_cache_count FROM securities"))
        rows = dict(
            db.execute(
                "SELECT s.qdb_security_ref, COUNT(*) FROM security_cusip_ids c "
                "JOIN securities s ON s.id = c.security_id GROUP BY s.qdb_security_ref"
            )
        )
    assert counts == {30: 2, 31: 12}
    assert rows == {30: 1, 31: 10}


def test_count_above_record_capacity_is_kept_but_not_decoded(tmp_path):
    entries = [(1001, 100 + slot) for slot in range(10)]
    _write(
        tmp_path,
        SECURITY_CUSIP_CACHE_NAME,
        [_cache_record(10, entries, count=12)],
        CACHE_RECORD_SIZE,
    )
    count, rows = _security_cusip_cache(tmp_path, STRINGS)[10]
    assert count == 12  # the raw count says more exists than this export can read
    assert len(rows) == 10


def test_absent_sidecar_and_empty_slots(tmp_path):
    assert _security_cusip_cache(tmp_path, STRINGS) == {}
    _write(
        tmp_path,
        SECURITY_CUSIP_CACHE_NAME,
        [_cache_record(0, []), _cache_record(11, [])],
        CACHE_RECORD_SIZE,
    )
    assert set(_security_cusip_cache(tmp_path, STRINGS)) == {11}


def test_partial_sidecar_nulls_count_and_falls_back(tmp_path):
    _write_0f2(tmp_path, [(20, 1001), (21, 1002)])
    _write(
        tmp_path, SECURITY_CUSIP_CACHE_NAME, [_cache_record(21, [(1002, 80)])], CACHE_RECORD_SIZE
    )
    rows = {row["qdb_security_ref"]: row for row in _security_record_columns(tmp_path, STRINGS)}
    assert rows[20]["cusip_cache_count"] is None  # no cache record for this security
    assert rows[20]["cusip_id_fallback"] == "AAA000001"
    assert rows[21]["cusip_cache_count"] == 1
    assert rows[21]["cusip_id_fallback"] == "BBB000002"


if __name__ == "__main__":
    import pathlib
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        test_entries_decode_to_bid_keyed_refs(pathlib.Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        test_blank_and_unmapped_refs_keep_row_with_null_text(pathlib.Path(tmp))
