#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["olefile==0.47"]
# ///
"""Reader for the embedded Quicken price-history (``/.QPH``) stream.

Layout, as implemented by qdf-core's legacy price-history reader:

- Prefix (32 bytes): u32 at 0 is 4; u32 at 4 is the offset of the first series record
  (0 when there are no prices; the stream is then just the prefix).
- Series record (51 bytes): u32 at 0 is the next series offset (0 ends the list);
  u32 at 4 is the kind (1 = ticker text at 8..47, 2 = security handle u16 at 45);
  u32 at 47 is the offset of the first quote row of this series.
- Quote row (54 bytes): u32 at 0 is the next quote offset (0 ends the chain);
  date at 4..6 (day, month, year-1900); u32 at 12 is 0 for a quote and 1 for a split;
  u16 at 16 is a presence mask (1 close, 2 high, 4 low, 8 volume); close at 18, high at
  26, low at 34 (8-byte fixed point, high bit set in the upper dword); volume is i32 at
  42 times i32 at 46.

Quotes belong to the series whose list they sit in. Series are not
recognised by their position in the stream.
"""

from __future__ import annotations

import datetime as dt
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import olefile

from .text import decode_cp1252

QPH_PREFIX_SIZE = 32
QPH_SERIES_SIZE = 51
QPH_ROW_SIZE = 54
QPH_SERIES_TICKER = 1
QPH_SERIES_HANDLE = 2

# Same-date precedence used by qdf-core: manual/transaction (1), manual (3),
# downloaded (7, 15), close-volume (9), anything else.
_MODE_RANK = {1: 0, 3: 1, 7: 2, 15: 2, 9: 3}


@dataclass(frozen=True)
class QphQuote:
    """One quote row decoded from the embedded QPH stream."""

    symbol: str
    price_date: dt.date
    price: str
    high: str | None
    low: str | None
    volume: int | None
    mode: int


def _qph_date(word: int) -> dt.date | None:
    """Day u8, month u8, year - 1900 u16."""
    year = 1900 + (word >> 16)
    month = (word >> 8) & 0xFF
    day = word & 0xFF
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _price_value(value: int) -> Decimal | None:
    low = value & 0xFFFFFFFF
    high = (value >> 32) & 0xFFFFFFFF
    if high < 0x80000000:
        return None
    return Decimal(low) + Decimal(high - 0x80000000) / Decimal(100000000)


def _price_text(value: Decimal | None, *, optional: bool = False) -> str | None:
    if value is None or (optional and value == 0):
        return None
    text = format(value, "f")
    # Trim fraction zeros only: "470" must not become "47".
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _ticker(series: bytes) -> str:
    raw = series[8:47]
    end = raw.find(b"\x00")
    if end >= 0:
        raw = raw[:end]
    return decode_cp1252(raw).strip()


def _chain(data: bytes, first: int, size: int, seen: set[int]) -> list[int]:
    """Offsets of a linked list of fixed-size records (u32 next link at +0).

    The walk stops at a zero link, an offset outside the stream, or a record
    already in ``seen``.
    """
    offsets: list[int] = []
    offset = first
    while offset != 0 and offset not in seen and offset >= 32 and offset + size <= len(data):
        seen.add(offset)
        offsets.append(offset)
        offset = struct.unpack_from("<I", data, offset)[0]
    return offsets


def parse_qph_bytes(data: bytes, symbols: set[str]) -> list[QphQuote]:
    """Decode quote rows for the requested ticker series.

    Rows are attributed by the series record whose quote list holds them. When
    several rows share a date, the qdf-core precedence in ``_MODE_RANK`` decides.
    Handle-keyed series and tickers outside ``symbols`` are skipped.
    """
    if len(data) < QPH_PREFIX_SIZE or struct.unpack_from("<I", data, 0)[0] != 4:
        raise ValueError("QPH stream is truncated or has an unknown header")

    chosen: dict[tuple[str, dt.date], tuple[int, QphQuote]] = {}
    seen_series: set[int] = set()
    for series_offset in _chain(
        data, struct.unpack_from("<I", data, 4)[0], QPH_SERIES_SIZE, seen_series
    ):
        series = data[series_offset : series_offset + QPH_SERIES_SIZE]
        if struct.unpack_from("<I", series, 4)[0] != QPH_SERIES_TICKER:
            continue
        symbol = _ticker(series)
        if symbol not in symbols:
            continue
        head = struct.unpack_from("<I", series, 47)[0]
        for row_offset in _chain(data, head, QPH_ROW_SIZE, set()):
            row = data[row_offset : row_offset + QPH_ROW_SIZE]
            price_date = _qph_date(struct.unpack_from("<I", row, 4)[0])
            price = _price_value(struct.unpack_from("<Q", row, 18)[0])
            if price_date is None or price is None or price == 0:
                continue
            high = _price_value(struct.unpack_from("<Q", row, 26)[0])
            low = _price_value(struct.unpack_from("<Q", row, 34)[0])
            volume = struct.unpack_from("<i", row, 42)[0]
            mode = struct.unpack_from("<H", row, 16)[0]
            quote = QphQuote(
                symbol=symbol,
                price_date=price_date,
                price=_price_text(price) or "0",
                high=_price_text(high, optional=True),
                low=_price_text(low, optional=True),
                volume=volume or None,
                mode=mode,
            )
            rank = _MODE_RANK.get(mode, 4)
            key = (symbol, price_date)
            if key not in chosen or rank < chosen[key][0]:
                chosen[key] = (rank, quote)
    return [quote for _, quote in chosen.values()]


def handle_price_rows(data: bytes, refs: Iterable[int]) -> list[str]:
    """``qdb-price-history.tsv`` rows from the handle-keyed series of each security ref.

    Refs ascend and each ref's quotes ascend by date. Split rows are skipped and
    fields missing from the presence mask are 0; a zero high, low or volume is blank.
    """
    series_rows: dict[int, list[bytes]] = {}
    for series_offset in _chain(data, struct.unpack_from("<I", data, 4)[0], QPH_SERIES_SIZE, set()):
        series = data[series_offset : series_offset + QPH_SERIES_SIZE]
        if struct.unpack_from("<I", series, 4)[0] == QPH_SERIES_HANDLE:
            series_rows.setdefault(
                struct.unpack_from("<H", series, 45)[0],
                [
                    data[row : row + QPH_ROW_SIZE]
                    for row in _chain(
                        data, struct.unpack_from("<I", series, 47)[0], QPH_ROW_SIZE, set()
                    )
                ],
            )
    lines = []
    for ref in sorted(set(refs)):
        quotes: dict[dt.date, str] = {}
        for row in series_rows.get(ref, ()):
            price_date = _qph_date(struct.unpack_from("<I", row, 4)[0])
            if price_date is None or struct.unpack_from("<I", row, 12)[0] != 0:
                continue
            mask = struct.unpack_from("<H", row, 16)[0]
            close, high, low = (
                _price_value(struct.unpack_from("<Q", row, offset)[0]) if mask & bit else None
                for offset, bit in ((18, 1), (26, 2), (34, 4))
            )
            volume = struct.unpack_from("<ii", row, 42) if mask & 8 else (0, 0)
            quotes[price_date] = (
                f"{ref}\t{price_date.isoformat()}\t{_price_text(close) or '0'}\t"
                f"{_price_text(high, optional=True) or ''}\t{_price_text(low, optional=True) or ''}\t"
                f"{volume[0] * volume[1] or ''}\n"
            )
        lines += [quotes[day] for day in sorted(quotes)]
    return lines


def read_qph_stream(path: str | Path) -> bytes:
    """Read the embedded ``.QPH`` stream from a structured QDF file."""
    with olefile.OleFileIO(str(path)) as qdf:
        try:
            return qdf.openstream([".QPH"]).read()
        except OSError as error:
            raise ValueError(f"QDF does not contain an embedded .QPH stream: {path}") from error
