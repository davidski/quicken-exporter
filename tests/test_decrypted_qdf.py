import sqlite3
import struct

import pytest
from test_qdb_reports import _report_extract

from qdf_tools import decrypted_qdf
from qdf_tools.qdb_financial import export_qdb_financial_to_sqlite

PAGE = decrypted_qdf.PAGE_SIZE


def _page(index: int, kind: int, flags: int, body: bytes) -> bytes:
    payload = struct.pack("<IHH8x", index, kind, flags) + body
    return (b"\0" * decrypted_qdf.PAYLOAD + payload).ljust(PAGE, b"\0")


def _stream(records: list[tuple[int, int, int, bytes]], *, damaged: bool = False) -> bytes:
    """Lay out ``(type, id, seq, body)`` records on slot page 1 and leaf page 2.

    Page 3 is the blob directory: the type-1 record's pointer and length at +22 + 8.
    """
    page0 = bytearray(PAGE)
    page0[608:620] = decrypted_qdf.MARKER + struct.pack("<I", 1)
    slots, entries, directory = bytearray(), bytearray(), bytearray(30)
    for record_type, key, seq, body in records:
        stored = body.rstrip(b"\0")  # slots omit trailing zero bytes
        pointer = 1 | len(slots) << 20
        if record_type == 1:
            struct.pack_into("<II", directory, 14, pointer, len(body))
        slots += struct.pack("<HHI", 0x8000 | record_type, len(stored), 0) + stored
        slots += b"\0" * (-len(slots) % 8)
        entries += struct.pack("<IIIH", pointer, len(body), key, seq)
    leaf = struct.pack("<IH", 14, len(records)) + entries
    # A damaged page does not carry its own index, so its records are ignored.
    return (
        bytes(page0)
        + _page(1, 6, 0, bytes(slots))
        + _page(99 if damaged else 2, 8, 1, leaf)
        + _page(3, 5, 0, bytes(directory))
    )


def _price(value: str) -> int:
    whole, _, fraction = value.partition(".")
    return (0x80000000 + int(fraction.ljust(8, "0"))) << 32 | int(whole)


def _qph(
    series: list[tuple[int, int, list[tuple[int, int, int, tuple[str, ...], int, int]]]],
) -> bytes:
    """Invented ``.QPH`` stream: ``(kind, handle, [(row kind, mask, day, prices, vol, x)])``."""
    data = bytearray(struct.pack("<II", 4, 32).ljust(32, b"\0"))
    for index, (kind, handle, rows) in enumerate(series):
        at = len(data)
        first_row = at + 51 if rows else 0
        following = at + 51 + 54 * len(rows) if index + 1 < len(series) else 0
        data += struct.pack(
            "<II37sHI", following, kind, b"INVTICK" if kind == 1 else b"", handle, first_row
        )
        for n, (row_kind, mask, day, prices, volume, multiplier) in enumerate(rows):
            link = at + 51 + 54 * (n + 1) if n + 1 < len(rows) else 0
            raw = [_price(value) for value in prices] + [0] * (3 - len(prices))
            data += struct.pack(
                "<IBBBxIIH3Qii4x", link, day, 3, 125, 0, row_kind, mask, *raw, volume, multiplier
            )
    return bytes(data)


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


def _share(whole: int) -> int:
    return 1 << 63 | whole  # flagged share/price form, no fraction


def _invented_qdf() -> list[tuple[int, int, int, bytes]]:
    checking, groceries, brokerage, fund, ref, buy = 1, 2, 3, 40, 500, 501
    return [
        # File header: investment-type entry 1 is code 6 (Mutual Fund).
        (1, 1, 0, _record(0x100, ("<IBB", 0x36, (99, 1, 6)))),
        (
            0x080,
            brokerage,
            0,
            _record(850, ("<I", 0, (brokerage,)), ("B", 4, (8,)), ("", 5, b"Brokerage")),
        ),
        (
            0x0F2,
            fund,
            0,
            _record(390, ("<I", 0, (fund,)), ("", 4, b"Invented Fund"), ("B", 0xB3, (1,))),
        ),
        (0, 2, 0, _record(30, ("<I", 0, (2,)), ("<H", 8, (1,)), ("", 10, b"Invented\tmemo "))),
        # Bought 10 shares at 50 for 500.00.
        (
            0x0F7,
            buy,
            0,
            _record(
                211,
                ("<I", 0, (buy,)),
                ("<H", 4, (brokerage,)),
                ("<BBH", 6, (15, 3, 125)),
                ("<q", 0x24, (-50000,)),
                ("<I", 0x85, (fund,)),
                ("<Q", 0x89, (_share(10),)),
                ("<H", 0x91, (1,)),
                ("<q", 0x93, (50000,)),
            ),
        ),
        (
            0x0F8,
            buy,
            0,
            _record(360, ("<I", 0, (buy,)), ("<Q", 0xB8, (_share(50),)), ("<q", 310, (-50000,))),
        ),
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
                ("<I", 0x67, (2,)),
            ),
        ),
        (0x134, 900, 0, _record(211, ("<I", 0, (900,)), ("<H", 4, (checking,)))),
        # Eleven split lines: ten in sequence 0, the eleventh in sequence 1.
        (0x0B3, ref, 0, _split(ref, 0, [-100] * 10)),
        (0x0B3, ref, 1, _split(ref, 1, [-234])),
        (0x120, 66, 0, _report_extract()[24:]),  # one saved report, without its envelope
        # Schedule 70: monthly, entered automatically 3 days ahead, estimated from -900 and -1001,
        # split two ways (the second line's tag slot holds 9).
        (
            0x0FC,
            70,
            0,
            _record(
                211,
                ("<I", 0, (70,)),
                ("<H", 4, (checking,)),
                ("<BBH", 6, (1, 4, 125)),
                ("<q", 0x24, (-1000,)),
                ("<I", 0x4E, (groceries,)),
                ("<I", 0x63, (1,)),
            ),
        ),
        (
            0x105,
            70,
            0,
            _record(
                280,
                ("<H", 7, (999,)),
                ("<H", 0x22, (1,)),
                ("<HH2q", 0x24, (2, 6, -900, -1001)),
                ("<I", 0x6A, (5,)),
                ("<BBH", 0x72, (1, 1, 5000)),
                ("<H", 0xC3, (3,)),
            ),
        ),
        (
            0x100,
            70,
            0,
            _record(
                778,
                ("<IHh", 0, (70, 0, 2)),
                ("<IIIq", 8, (groceries, 0, 0, -600)),
                ("<IIIq", 85, (groceries, 9, 0, -400)),
            ),
        ),
        # Schedule 71: reminder to transfer to Brokerage every 2 weeks until 2026-06-30.
        (
            0x0FC,
            71,
            0,
            _record(
                211,
                ("<I", 0, (71,)),
                ("<H", 4, (checking,)),
                ("<BBH", 6, (5, 4, 125)),
                ("<q", 0x24, (-25000,)),
                ("<I", 0x4E, (brokerage,)),
            ),
        ),
        (
            0x105,
            71,
            0,
            _record(
                280,
                ("<H", 7, (12,)),
                ("B", 0xB, (1,)),
                ("B", 0x10, (13,)),
                ("<I", 0x6A, (2,)),
                ("<BBH", 0x72, (30, 6, 2026)),
            ),
        ),
    ]


def test_decrypted_qdf_exports_register_memos_splits_investments(tmp_path, monkeypatch):
    monkeypatch.setattr(decrypted_qdf, "read_stream", lambda path: _stream(_invented_qdf()))
    quotes = _qph(
        [
            (1, 0, [(0, 1, 20, ("99",), 0, 0)]),  # ticker series: left to the overlay
            (2, 64001, [(0, 1, 20, ("98",), 0, 0)]),  # handle that is not a security
            (
                2,
                40,
                [
                    (0, 15, 16, ("51.25", "52", "50.5"), 300, 10),
                    (1, 0, 15, (), 0, 0),  # split row: skipped
                    (0, 1, 14, ("50", "49", "48"), 7, 1),  # high, low, volume not in the mask
                ],
            ),
        ]
    )
    monkeypatch.setattr(decrypted_qdf, "read_qph_stream", lambda path: quotes)
    extract = tmp_path / "extract"
    missing = decrypted_qdf.write_extraction("invented.QDF", extract)
    assert "qdb-reports.bin" not in missing
    assert "qdb-investment-transactions.tsv" not in missing
    assert "qdb-price-history.tsv" not in missing
    assert "qdb-scheduled-transactions.tsv" not in missing
    assert (extract / "qdb-scheduled-transaction-splits.tsv").read_bytes().splitlines(True)[1:] == [
        b"70\t0\t2\t0\t-600\r\n",
        b"70\t1\t2\t9\t-400\r\n",
    ]

    output = tmp_path / "out.sqlite"
    assert export_qdb_financial_to_sqlite(extract, output) == 2
    with sqlite3.connect(output) as connection:
        assert connection.execute(
            "SELECT a.name, a.account_type, a.is_hidden_in_list, t.transaction_date, "
            "t.payee, t.amount_cents, t.category, t.memo FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id WHERE a.name = 'Checking'"
        ).fetchall() == [
            (
                "Checking",
                "Banking",
                1,
                "2025-03-14",
                "Corner Market",
                -1234,
                "--Split--",
                "Invented memo",
            )
        ]
        assert connection.execute(
            "SELECT a.name, i.register_key, i.transaction_date, i.transaction_type, s.name, "
            "s.security_type, i.shares, i.price, i.investment_amount, i.native_cash_balance "
            "FROM investment_transactions i JOIN accounts a ON a.id = i.account_id "
            "JOIN securities s ON s.id = i.security_id"
        ).fetchall() == [
            (
                "Brokerage",
                1,
                "2025-03-15",
                "Bought",
                "Invented Fund",
                "Mutual Fund",
                "10.00000000",
                "50.00000000",
                "500.00",
                "-500.00",
            )
        ]
        assert connection.execute(
            "SELECT s.name, p.price_date, p.price, p.high, p.low, p.volume "
            "FROM security_prices p JOIN securities s ON s.id = p.security_id"
        ).fetchall() == [
            ("Invented Fund", "2025-03-14", "50.00000000", None, None, None),
            ("Invented Fund", "2025-03-16", "51.25000000", "52.00000000", "50.50000000", 3000),
        ]
        assert connection.execute("SELECT qdb_index, qdb_qid, name FROM reports").fetchall() == [
            (1, 66, "CARVINGREPORT")
        ]
        assert connection.execute(
            "SELECT line_number, category, amount_cents FROM transaction_splits ORDER BY line_number"
        ).fetchall() == [(n, "Groceries", -100) for n in range(1, 11)] + [(11, "Groceries", -234)]
        assert connection.execute(
            "SELECT s.qdb_qid, a.name, s.next_date, s.end_date, s.remaining_payments, s.amount, "
            "s.stored_amount, s.amount_type, s.payee, s.category, s.transfer_account, "
            "s.frequency, s.method, s.entry_mode, s.lead_days "
            "FROM scheduled_transactions s JOIN accounts a ON a.id = s.account_id ORDER BY 1"
        ).fetchall() == [
            (70, "Checking", "2025-04-01", None, None, "-9.50", "-10.00", "estimated",
             "Corner Market", None, None, "Monthly", "Payment", "auto_enter", 3),
            (71, "Checking", "2025-04-05", "2026-06-30", 12, "-250.00", "-250.00", "fixed",
             None, None, "Brokerage", "Every 2 weeks", "Transfer", "remind", 0),
        ]  # fmt: skip
        assert connection.execute(
            "SELECT line_number, category, amount FROM scheduled_transaction_splits ORDER BY 1"
        ).fetchall() == [(0, "Groceries", "-6.00"), (1, "Groceries", "-4.00")]


def test_decrypted_qdf_requires_marker_and_drops_damaged_pages():
    stream = _stream(_invented_qdf(), damaged=True)
    assert decrypted_qdf.index_records(decrypted_qdf.read_pages(stream)) == {}
    with pytest.raises(ValueError, match="not a decrypted QDF"):
        decrypted_qdf.read_pages(b"\0" * PAGE)
    newer = bytearray(stream)
    newer[616:620] = struct.pack("<I", 2)
    with pytest.raises(ValueError, match="version 2"):
        decrypted_qdf.read_pages(bytes(newer))
