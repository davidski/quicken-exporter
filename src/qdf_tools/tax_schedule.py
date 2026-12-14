"""Tax-line labels from Quicken's TAX.SCD file, keyed by the numeric tax reference."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

# "<ref> <three-character code> <label>"; other lines (such as "End") do not match.
_LINE = re.compile(r"^\s*(\d+)\s+\S{3}\s+(.+?)\s*$")


@dataclass(frozen=True)
class TaxSchedule:
    """Labels by tax reference, and the SHA-256 of the file they were read from."""

    labels: dict[int, str]
    sha256: str


def read_tax_schedule(path: str | Path) -> TaxSchedule:
    """Parse a TAX.SCD file (Windows-1252). The first line for each reference wins.

    Raises ``OSError`` when the file cannot be read and ``ValueError`` when no
    line matches.
    """
    data = Path(path).read_bytes()
    labels: dict[int, str] = {}
    for line in data.decode("cp1252").splitlines():
        match = _LINE.match(line)
        if match:
            labels.setdefault(int(match.group(1)), match.group(2))
    if not labels:
        raise ValueError("no '<ref> <code> <label>' lines found")
    return TaxSchedule(labels=labels, sha256=hashlib.sha256(data).hexdigest())


def write_tax_line_labels(connection: sqlite3.Connection, schedule: TaxSchedule) -> None:
    """Fill ``categories.tax_line_item_label``; references the file lacks stay NULL."""
    connection.executemany(
        "UPDATE categories SET tax_line_item_label = ? WHERE tax_line_item_ref = ?",
        ((label, ref) for ref, label in schedule.labels.items()),
    )
