import sqlite3
import struct

import pytest

from qdf_tools import decrypted_qdf
from qdf_tools.qdb_financial import export_qdb_financial_to_sqlite

PAGE = decrypted_qdf.PAGE_SIZE


def _page(index: int, kind: int, flags: int, body: bytes) -> bytes:
    payload = struct.pack("<IHH8x", index, kind, flags) + body
    return (b"\0" * decrypted_qdf.PAYLOAD + payload).ljust(PAGE, b"\0")


def _stream(records: list[tuple[int, int, int, bytes]], *, damaged: bool = False) -> bytes:
    """Lay out ``(type, id, seq, body)`` records on slot page 1 and leaf page 2."""
    page0 = bytearray(PAGE)
    page0[608:620] = decrypted_qdf.MARKER + struct.pack("<I", 1)
    slots, entries = bytearray(), bytearray()
    for record_type, key, seq, body in records:
        stored = body.rstrip(b"\0")  # slots omit trailing zero bytes
        pointer = 1 | len(slots) << 20
        slots += struct.pack("<HHI", 0x8000 | record_type, len(stored), 0) + stored
        slots += b"\0" * (-len(slots) % 8)
        entries += struct.pack("<IIIH", pointer, len(body), key, seq)
    leaf = struct.pack("<IH", 14, len(records)) + entries
    # A damaged page does not carry its own index, so its records are ignored.
    return bytes(page0) + _page(1, 9, 0, bytes(slots)) + _page(99 if damaged else 2, 8, 1, leaf)


def _record(size: int, *fields: tuple[str, int, object]) -> bytes:
    record = bytearray(size)
    for fmt, offset, value in fields:
        if isinstance(value, bytes):
            record[offset : offset + len(value)] = value
        else:
            struct.pack_into(fmt, record, offset, *value)
    return bytes(record)


def _split(ref: int, seq: int, cents: list[int]) -> bytes:
    record = bytearray(778)
    struct.pack_into("<IHH", record, 0, ref, seq, len(cents))
    for line, amount in enumerate(cents):
        struct.pack_into("<IIIq", record, 8 + 77 * line, 2, 0, 0, amount)
    return bytes(record)


def _invented_qdf() -> list[tuple[int, int, int, bytes]]:
    checking, groceries, ref = 1, 2, 500
    return [
        (
            0x080,
            checking,
            0,
            _record(850, ("<I", 0, (checking,)), ("B", 4, (3,)), ("", 5, b"Checking")),
        ),
        (0x080, groceries, 0, _record(850, ("<I", 0, (groceries,)), ("", 5, b"Groceries"))),
        # Account record: catalog handle at +4, hidden in the account list.
        (0x0A3, 7, 0, _record(278, ("<I", 0, (7,)), ("<H", 4, (checking,)), ("B", 0x3E, (0x10,)))),
        (0, 1, 0, _record(20, ("<I", 0, (1,)), ("<H", 8, (1,)), ("", 10, b"Corner Market"))),
        (
            0x0F7,
            ref,
            0,
            _record(
                211,
                ("<I", 0, (ref,)),
                ("<H", 4, (checking,)),
                ("<BBH", 6, (14, 3, 125)),
                ("<q", 0x24, (-1234,)),
                ("<I", 0x63, (1,)),
            ),
        ),
        (0x134, 900, 0, _record(211, ("<I", 0, (900,)), ("<H", 4, (checking,)))),
        # Eleven split lines: ten in sequence 0, the eleventh in sequence 1.
        (0x0B3, ref, 0, _split(ref, 0, [-100] * 10)),
        (0x0B3, ref, 1, _split(ref, 1, [-234])),
    ]


def test_decrypted_qdf_exports_register_splits_and_account_status(tmp_path, monkeypatch):
    monkeypatch.setattr(decrypted_qdf, "read_stream", lambda path: _stream(_invented_qdf()))
    extract = tmp_path / "extract"
    missing = decrypted_qdf.write_extraction("invented.QDF", extract)
    assert "qdb-reports.bin" in missing

    output = tmp_path / "out.sqlite"
    assert export_qdb_financial_to_sqlite(extract, output) == 1
    with sqlite3.connect(output) as connection:
        assert connection.execute(
            "SELECT a.name, a.account_type, a.is_hidden_in_list, t.transaction_date, "
            "t.payee, t.amount_cents, t.category FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id"
        ).fetchall() == [
            ("Checking", "Banking", 1, "2025-03-14", "Corner Market", -1234, "--Split--")
        ]
        assert connection.execute(
            "SELECT line_number, category, amount_cents FROM transaction_splits ORDER BY line_number"
        ).fetchall() == [(n, "Groceries", -100) for n in range(1, 11)] + [(11, "Groceries", -234)]


def test_decrypted_qdf_requires_marker_and_drops_damaged_pages():
    stream = _stream(_invented_qdf(), damaged=True)
    assert decrypted_qdf.index_records(decrypted_qdf.read_pages(stream)) == {}
    with pytest.raises(ValueError, match="not a decrypted QDF"):
        decrypted_qdf.read_pages(b"\0" * PAGE)
    newer = bytearray(stream)
    newer[616:620] = struct.pack("<I", 2)
    with pytest.raises(ValueError, match="version 2"):
        decrypted_qdf.read_pages(bytes(newer))
