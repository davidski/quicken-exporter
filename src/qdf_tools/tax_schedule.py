"""Tax-line labels from Quicken's TAX.SCD file, keyed by the numeric tax reference."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .text import decode_cp1252

# "<ref> <three-character code> <label>"; other lines (such as "End") do not match.
_LINE = re.compile(r"^\s*(\d+)\s+(\S)\S{2}\s+(.+?)\s*$")
# The code's first letter is the entry's level. The other two letters are not decoded.
# References 0 and 1 are headers with no code, so they never get a level.
_LEVELS = {"S": "section", "P": "part", "L": "line"}


@dataclass(frozen=True)
class TaxSchedule:
    """Labels by tax reference, and the SHA-256 of the file they were read from."""

    labels: dict[int, str]
    sha256: str
    levels: dict[int, str] = field(default_factory=dict)


def read_tax_schedule(path: str | Path) -> TaxSchedule:
    """Parse a TAX.SCD file (Windows-1252). The first line for each reference wins.

    Raises ``OSError`` when the file cannot be read and ``ValueError`` when no
    line matches.
    """
    data = Path(path).read_bytes()
    labels: dict[int, str] = {}
    levels: dict[int, str] = {}
    for line in decode_cp1252(data).splitlines():
        match = _LINE.match(line)
        if match:
            ref = int(match.group(1))
            if ref not in labels:
                labels[ref] = match.group(3)
                if ref > 1 and match.group(2) in _LEVELS:
                    levels[ref] = _LEVELS[match.group(2)]
    if not labels:
        raise ValueError("no '<ref> <code> <label>' lines found")
    return TaxSchedule(labels=labels, sha256=hashlib.sha256(data).hexdigest(), levels=levels)


def write_tax_line_labels(connection: sqlite3.Connection, schedule: TaxSchedule) -> None:
    """Fill the label and level columns; references the file lacks stay NULL."""
    connection.executemany(
        "UPDATE categories SET tax_line_item_label = ?, tax_line_item_level = ? "
        "WHERE tax_line_item_ref = ?",
        ((label, schedule.levels.get(ref), ref) for ref, label in schedule.labels.items()),
    )
