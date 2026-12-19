import datetime as dt
import struct
from decimal import Decimal

import pytest

from qdf_tools.qph import _qph_date, parse_qph_bytes


def _price(text: str) -> int:
    value = Decimal(text)
    whole = int(value)
    fraction = int((value - whole) * Decimal(100000000))
    return ((0x80000000 + fraction) << 32) | whole


def _row(next_offset, date, mode, close, high="0", low="0", volume=0) -> bytes:
    row = bytearray(54)
    struct.pack_into("<I", row, 0, next_offset)
    row[4:7] = bytes((date[2], date[1], date[0] - 1900))
    struct.pack_into("<H", row, 16, mode)
    struct.pack_into("<Q", row, 18, _price(close))
    struct.pack_into("<Q", row, 26, _price(high))
    struct.pack_into("<Q", row, 34, _price(low))
    struct.pack_into("<i", row, 42, volume)
    return bytes(row)


def _series(next_offset, kind, text, head) -> bytes:
    series = bytearray(51)
    struct.pack_into("<II", series, 0, next_offset, kind)
    series[8 : 8 + len(text)] = text
    struct.pack_into("<I", series, 47, head)
    return bytes(series)


def test_parse_qph_bytes_attributes_rows_by_series_list_including_tail():
    # Offsets: prefix 0-36, ticker series 36, handle series 87, rows from 138.
    # The rows follow the last series record, so a header-adjacent block rule
    # would never reach them.
    ticker_series, handle_series = 36, 87
    data = struct.pack("<II", 4, ticker_series) + b"\x00" * 28
    data += _series(handle_series, 1, b"VTI", 138)
    data += _series(0, 2, b"", 300)
    data += _row(192, (2026, 8, 20), 1, "72.34", "72.50", "72.10", 4299)  # 138
    data += _row(246, (2026, 8, 20), 9, "99")  # 192: same date, lower precedence
    data += _row(0, (2026, 8, 19), 15, "71.9")  # 246
    data += _row(0, (2026, 8, 19), 1, "87.03")  # 300: handle series, ignored

    quotes = parse_qph_bytes(data, {"VTI"})

    assert sorted((q.symbol, q.price_date, q.price) for q in quotes) == [
        ("VTI", dt.date(2026, 8, 19), "71.9"),
        ("VTI", dt.date(2026, 8, 20), "72.34"),
    ]
    by_date = {q.price_date: q for q in quotes}
    assert by_date[dt.date(2026, 8, 20)].high == "72.5"
    assert by_date[dt.date(2026, 8, 20)].volume == 4299
    assert by_date[dt.date(2026, 8, 19)].high is None


def test_parse_qph_bytes_keeps_integer_prices_intact():
    # Trailing-zero trimming must not turn 470 into 47 or 10.5 into 1.05.
    # Layout: prefix 0-36, ticker series 36-87, rows at 87 and 141.
    data = struct.pack("<II", 4, 36) + b"\x00" * 28
    data += _series(0, 1, b"VOO", 87)
    data += _row(141, (2024, 3, 11), 1, "470")
    data += _row(0, (2024, 3, 8), 1, "10.50")

    quotes = parse_qph_bytes(data, {"VOO"})

    assert sorted(q.price for q in quotes) == ["10.5", "470"]


def test_parse_qph_bytes_treats_prefix_only_stream_as_no_prices():
    # Stream of a QDF with securities but no prices: 32 bytes, header 4, no series.
    assert parse_qph_bytes(bytes.fromhex("04000000" + "00" * 28), {"VTI"}) == []


def test_parse_qph_bytes_still_rejects_truncated_stream():
    with pytest.raises(ValueError, match="truncated"):
        parse_qph_bytes(struct.pack("<I", 4), {"VTI"})


def test_qph_date_reads_a_16_bit_year():
    # Day u8, month u8, year - 1900 u16: 2160 needs the high byte.
    word = struct.unpack("<I", bytes((5, 3)) + struct.pack("<H", 2160 - 1900))[0]
    assert _qph_date(word) == dt.date(2160, 3, 5)
