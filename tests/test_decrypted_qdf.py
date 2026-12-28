import re
import sqlite3
import struct

import pytest
from test_qdb_reports import _report_extract

from qdf_tools import decrypted_qdf
from qdf_tools.qdb_financial import NATIVE_INVESTMENT_SIDECAR_FIELDS, export_qdb_financial_to_sqlite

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


def _schedule_records(qid, body_fields=None, *, account, flags=0):
    """Invented ``0x0fc`` and ``0x105`` records; ``body_fields`` are ``(format, offset)`` values."""
    return [
        (
            0x0FC,
            qid,
            0,
            _record(
                211,
                ("<I", 0, (qid,)),
                ("<H", 4, (account,)),
                ("<BBH", 6, (1, 2, 126)),
                ("<q", 0x24, (-1000,)),
            ),
        ),
        (
            0x105,
            qid,
            0,
            _record(
                280,
                ("<I", 0x66, (flags,)),
                *((fmt, offset, value) for (fmt, offset), value in (body_fields or {}).items()),
            ),
        ),
    ]


def test_decrypted_qdf_exports_schedule_details(tmp_path, monkeypatch):
    checking, groceries = 1, 2
    date = lambda day, month, year: struct.pack("<BBH", day, month, year - 1900)  # noqa: E731
    adjustments = bytearray(0x28 + 0x34 * 2)
    struct.pack_into("<II", adjustments, 0, 81, 2)
    # Moved, amount and category overridden; then a bare entry that overrides nothing.
    struct.pack_into(
        "<I4s4sqI", adjustments, 0x28, 0b10011, date(2, 3, 2027), date(9, 3, 2027), -4250, groceries
    )
    struct.pack_into("<I4s", adjustments, 0x5C, 0, date(2, 4, 2027))
    skipped = bytearray(0x28 + 0x7B * 2)
    struct.pack_into("<II", skipped, 0, 81, 2)
    for line, (cents, when) in enumerate([(-1000, date(2, 1, 2027)), (-1200, date(2, 2, 2027))]):
        struct.pack_into("<q4s", skipped, 0x28 + 0x7B * line, cents, when)
    ten = bytearray(778)
    struct.pack_into("<IHh", ten, 0, 84, 0, 10)
    for n in range(10):
        struct.pack_into("<IIIq", ten, 8 + 77 * n, groceries, 0, 0, -100 - n)
    eleventh = bytearray(778)
    struct.pack_into("<IHh", eleventh, 0, 84, 1, 1)
    struct.pack_into("<IIIq", eleventh, 8, groceries, 0, 0, -111)
    records = [
        (
            0x080,
            checking,
            0,
            _record(850, ("<I", 0, (checking,)), ("B", 4, (3,)), ("", 5, b"Checking")),
        ),
        (0x080, groceries, 0, _record(850, ("<I", 0, (groceries,)), ("", 5, b"Groceries"))),
        # Schedule 80: group 2, amount from the two memorized rows in group 2 (not the one in 0).
        *_schedule_records(80, {("<H", 0x0E): (2,), ("B", 0x10): (3,)}, account=checking),
        *(
            record
            for qid, cents, word_a in ((1, -300, 2), (2, -450, 2), (3, -999, 0))
            for record in (
                (0x106, qid, 0, _record(211, ("<I", 0, (qid,)), ("<q", 0x24, (cents,)))),
                (0x10F, qid, 0, _record(190, ("<I", 0, (qid,)), ("<I", 4, (word_a,)))),
            )
        ),
        # Schedule 81: Repeating Payment (its amount type reads as fixed), four stored amounts, an
        # adjustment list and a skipped list that its flags say are in use.
        *_schedule_records(
            81,
            {
                ("B", 0x10): (5,),
                ("<H", 0x24): (3,),
                ("<H", 0x26): (4,),
                ("<4q", 0x28): (-100, -200, -300, -400),
                ("<2q", 0x48): (-1, -1),
            },
            account=checking,
            flags=0x80 | 0x1000,
        ),
        (0x121, 81, 0, bytes(adjustments)),
        (0x158, 81, 0, bytes(skipped)),
        # Schedule 82: a candidate and 83: a rejected proposal. Schedules 85 and 86 have
        # states 1 and 2, which are normal; 87 has an unknown state.
        *_schedule_records(82, {("<H", 0x20): (3,)}, account=checking),
        *_schedule_records(83, {("<H", 0x20): (4,)}, account=checking),
        *_schedule_records(85, {("<H", 0x20): (1,)}, account=checking),
        *_schedule_records(86, {("<H", 0x20): (2,)}, account=checking),
        *_schedule_records(87, {("<H", 0x20): (5,)}, account=checking),
        # Schedule 84: eleven lines in two records. Its adjustment list is ignored
        # because the flags do not say it is in use.
        *_schedule_records(84, account=checking),
        (0x100, 84, 0, bytes(ten)),
        (0x100, 84, 1, bytes(eleventh)),
        (0x121, 84, 0, bytes(adjustments)),
    ]
    monkeypatch.setattr(decrypted_qdf, "read_stream", lambda path: _stream(records))
    monkeypatch.setattr(decrypted_qdf, "read_qph_stream", lambda path: _qph([]))
    extract = tmp_path / "extract"
    decrypted_qdf.write_extraction("invented.QDF", extract)

    def lines(name):
        return (extract / name).read_bytes().decode().splitlines()[1:]

    assert [row.split("\t")[-3:] for row in lines("qdb-scheduled-transactions.tsv")] == [
        ["2", "0", "normal"],
        ["0", "3", "normal"],
        ["0", "0", "candidate"],
        ["0", "0", "rejected"],
        ["0", "0", "normal"],
        ["0", "0", "normal"],
        ["0", "0", "normal"],
        ["0", "0", "other"],
    ]
    assert lines("qdb-scheduled-transaction-amounts.tsv") == [
        "81\t1\t-100",
        "81\t2\t-200",
        "81\t3\t-300",
        "81\t4\t-400",
    ]
    assert lines("qdb-scheduled-transaction-adjustments.tsv") == [
        f"81\t0\t2027-03-02\t2027-03-09\t-4250\t{groceries}",
        "81\t1\t2027-04-02\t\t\t",
    ]
    assert lines("qdb-scheduled-transaction-skipped.tsv") == [
        "81\t0\t2027-01-02\t-1000",
        "81\t1\t2027-02-02\t-1200",
    ]
    assert [row.split("\t")[:2] for row in lines("qdb-scheduled-transaction-splits.tsv")] == [
        ["84", str(n)] for n in range(11)
    ]

    output = tmp_path / "out.sqlite"
    export_qdb_financial_to_sqlite(extract, output)
    with sqlite3.connect(output) as connection:
        assert connection.execute(
            "SELECT qdb_qid, schedule_group, method, amount, "
            "average_payment_count FROM scheduled_transactions ORDER BY 1"
        ).fetchall() == [
            (80, 2, "Transaction Group", "-7.50", None),
            (81, None, "Repeating Payment", "-10.00", 3),
            (84, None, "Payment", "-10.00", None),
            (85, None, "Payment", "-10.00", None),
            (86, None, "Payment", "-10.00", None),
            (87, None, "Payment", "-10.00", None),
        ]
        assert connection.execute(
            "SELECT position, amount FROM scheduled_transaction_amount_history ORDER BY position"
        ).fetchall() == [(1, "-1.00"), (2, "-2.00"), (3, "-3.00"), (4, "-4.00")]
        assert connection.execute(
            "SELECT line_number, scheduled_date, new_date, amount, category, category_id IS NOT NULL "
            "FROM scheduled_transaction_adjustments ORDER BY 1"
        ).fetchall() == [
            (0, "2027-03-02", "2027-03-09", "-42.50", "Groceries", 1),
            (1, "2027-04-02", None, None, None, 0),
        ]
        assert connection.execute(
            "SELECT line_number, occurrence_date, amount "
            "FROM scheduled_transaction_skipped_occurrences ORDER BY 1"
        ).fetchall() == [(0, "2027-01-02", "-10.00"), (1, "2027-02-02", "-12.00")]
        assert connection.execute(
            "SELECT COUNT(*) FROM scheduled_transaction_splits"
        ).fetchone() == (11,)


def test_decrypted_qdf_requires_marker_and_drops_damaged_pages():
    stream = _stream(_invented_qdf(), damaged=True)
    assert decrypted_qdf.index_records(decrypted_qdf.read_pages(stream)) == {}
    with pytest.raises(ValueError, match="not a decrypted QDF"):
        decrypted_qdf.read_pages(b"\0" * PAGE)
    newer = bytearray(stream)
    newer[616:620] = struct.pack("<I", 2)
    with pytest.raises(ValueError, match="version 2"):
        decrypted_qdf.read_pages(bytes(newer))


def test_investment_rows_carry_the_grant_link():
    def register_row(action, grant_ref):
        row = bytearray(211)
        struct.pack_into("<H", row, 4, 1)  # account
        struct.pack_into("<BBH", row, 6, 1, 6, 123)  # 2023-06-01
        struct.pack_into("<H", row, 0x91, action)
        struct.pack_into("<I", row, 0xB3, grant_ref)
        return 0, bytes(row)

    index = {
        0x080: {(1, 0): (0, bytes([0, 0, 0, 0, decrypted_qdf.INVESTMENT_FAMILY]))},
        0x0F7: {(9, 0): register_row(0x22, 0), (10, 0): register_row(0x23, 9)},
        0x0F8: {(9, 0): (0, bytes(360)), (10, 0): (0, bytes(360))},
    }

    rows = [line.split("\t") for line in decrypted_qdf.investment_rows(index)]

    assert [(row[16], row[-1].strip()) for row in rows] == [("Grant", "0"), ("Vest", "9")]


def test_windows_extractor_writes_the_same_investment_header():
    from pathlib import Path

    source = Path(__file__).parents[1] / "scripts/windows/Extract-QdbAccountMap.cs"
    match = re.search(
        r'WriteLine\("(register_ref\\t[^"]*transaction_date[^"]*)"\)', source.read_text()
    )
    assert match, "investment header not found in Extract-QdbAccountMap.cs"
    header = match.group(1).replace("\\t", "\t")
    assert header.split("\t") == [*NATIVE_INVESTMENT_SIDECAR_FIELDS, "grant_ref"]
