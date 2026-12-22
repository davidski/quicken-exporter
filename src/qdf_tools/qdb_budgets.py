"""Parsers for Quicken's API-decoded budget record families."""

from __future__ import annotations

import csv
import datetime as dt
import sqlite3
import struct
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from .text import decode_cp1252

BUDGET_HEADER_SIZE = 256
BUDGET_ITEM_SIZE = 256
# Group rows of these kinds have no name record; Quicken shows fixed UI text.
SPECIAL_GROUP_NAMES = {0x10: "Paychecks", 0x11: "Loan Payments", 0x12: "Savings Goals"}


def _dollars(cents: int) -> str:
    return format(Decimal(cents) / Decimal(100), ".2f")


def _is_category_line(row: tuple, names: dict[int, str]) -> bool:
    # row[8] handle, row[9] flags, row[10] target_kind; 0x0001 marks a group row.
    return row[10] == 0 and not row[9] & 0x0001 and row[8] in names


def _row_key(row: tuple) -> tuple:
    # budget, calendar year and month, target handle, group ID
    return (row[0], row[4], row[5], row[8], row[11])


def _whole_parent_keys(rows: list[tuple]) -> set[tuple]:
    """Keys of budgeted parent lines (0x0030) whose remainder (0x8000) is not budgeted."""
    unbudgeted_remainders = {
        _row_key(row) for row in rows if row[10] == 0 and row[9] & 0x8000 and not row[9] & 0x0010
    }
    return {
        _row_key(row)
        for row in rows
        if row[10] == 0 and row[9] & 0x0030 == 0x0030 and _row_key(row) in unbudgeted_remainders
    }


def _with_computed_rollups(rows: list[tuple], names: dict[int, str]) -> list[tuple]:
    """Replace each rollup line's amounts with the totals Quicken displays; format money.

    Quicken ignores the amount stored on a rollup line (flag 0x0020), which is
    often stale. It shows the parent's own lines plus the lines of each
    descendant that is in the budget, along with every category between it and
    the parent. A category is in the budget for a budget year when any of its
    non-rollup lines has flag 0x0010; one that is not hides its whole subtree.
    The rollover (secondary) amount is summed the same way.

    Exception: a budgeted parent whose own remainder line (0x8000, same handle
    and group) is not budgeted is a whole-parent budget. Its stored amount is
    the budget for the whole subtree, so it is kept and credited to its
    ancestors like an ordinary line.
    """
    whole = _whole_parent_keys(rows)
    lines = [
        row
        for row in rows
        if _is_category_line(row, names) and (not row[9] & 0x0020 or _row_key(row) in whole)
    ]
    # Lines under a whole parent are covered by its amount, not added to it.
    covered = {
        (row[0], row[4], row[5], names[row[8]] + ":") for row in lines if _row_key(row) in whole
    }
    lines = [
        row
        for row in lines
        if not any(
            names[row[8]].startswith(prefix)
            for budget, year, month, prefix in covered
            if (budget, year, month) == (row[0], row[4], row[5])
        )
    ]
    # row[0] budget, row[2] budget-year start date, row[4]/row[5] calendar month.
    listed = {(row[0], row[2], names[row[8]]) for row in lines if row[9] & 0x0010}
    totals: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for row in lines:
        # Credit the line to its own category, then to each parent while the child is listed.
        parts = names[row[8]].split(":")
        for depth in range(len(parts), 0, -1):
            name = ":".join(parts[:depth])
            total = totals[(row[0], row[4], row[5], name)]
            total[0] += row[12]
            total[1] += row[13]
            if (row[0], row[2], name) not in listed:
                break
    return [
        (
            *row[:12],
            *map(
                _dollars,
                totals[(row[0], row[4], row[5], names[row[8]])]
                if _is_category_line(row, names) and row[9] & 0x0020 and _row_key(row) not in whole
                else row[12:14],
            ),
            *row[14:],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class QdbBudgetHeader:
    """Represent one fixed-size or variable-size QDB budget header record."""

    key: int
    qid: int
    name: str
    record: bytes


@dataclass(frozen=True)
class QdbBudgetYear:
    """Represent one budget year record and its variable item payload."""

    key: int
    qid: int
    budget_qid: int
    date: dt.date
    item_count: int
    record: bytes

    @property
    def fiscal_year(self) -> int:
        """Quicken's label: a budget not starting in January is named by its end year."""
        return self.date.year + (self.date.month != 1)

    @property
    def calendar_months(self) -> list[tuple[int, int]]:
        """Calendar (year, month) of each of the 12 slots; slot 1 is the start month."""
        start = self.date.year * 12 + self.date.month - 1
        return [(index // 12, index % 12 + 1) for index in range(start, start + 12)]


def _check_budget_month_overlaps(years: list[QdbBudgetYear]) -> None:
    owners: dict[tuple[int, int, int], int] = {}
    for year in years:
        for calendar_year, month in year.calendar_months:
            owner = owners.setdefault((year.budget_qid, calendar_year, month), year.qid)
            if owner != year.qid:
                raise ValueError(
                    f"budget {year.budget_qid} year records {owner} and {year.qid} "
                    f"both cover {calendar_year}-{month:02d}"
                )


def _cstring(value: bytes) -> str:
    return decode_cp1252(value.split(b"\0", 1)[0]).strip()


def _read_fixed_records(path: Path, expected_size: int) -> list[bytes]:
    data = path.read_bytes()
    if len(data) < 8:
        raise ValueError(f"qdb extract is truncated: {path.name}")
    size, count = struct.unpack_from("<II", data)
    if size != expected_size:
        raise ValueError(f"unexpected {path.name} record size: {size}")
    expected = 8 + size * count
    if len(data) != expected:
        raise ValueError(f"{path.name} length {len(data)} != expected {expected}")
    return [data[8 + i * size : 8 + (i + 1) * size] for i in range(count)]


@lru_cache(maxsize=2)
def _read_register_file(
    path: Path, expected_size: int, mtime_ns: int, length: int
) -> tuple[bytes, ...]:
    return tuple(_read_fixed_records(path, expected_size))


def _read_register_records(path: Path, expected_size: int) -> tuple[bytes, ...]:
    """Read a register file (0x0f7 or 0x0f8) once; the stat keys the cache to the file's contents."""
    stat = path.stat()
    return _read_register_file(path, expected_size, stat.st_mtime_ns, stat.st_size)


def _read_variable_records(path: Path, expected_base_size: int = 512) -> list[tuple[int, bytes]]:
    data = path.read_bytes()
    if len(data) < 16:
        raise ValueError(f"truncated variable-record extract: {path}")
    magic, version, base_size, count = struct.unpack_from("<4sIII", data)
    if magic != b"QVAR" or version != 1 or base_size != expected_base_size:
        raise ValueError(f"invalid variable-record header: {path}")
    offset = 16
    records = []
    for _ in range(count):
        if offset + 8 > len(data):
            raise ValueError(f"truncated variable-record index: {path}")
        key, size = struct.unpack_from("<II", data, offset)
        offset += 8
        if size < base_size or offset + size > len(data):
            raise ValueError(f"invalid variable record {key} in {path}")
        records.append((key, data[offset : offset + size]))
        offset += size
    if offset != len(data):
        raise ValueError(f"trailing data in variable-record extract: {path}")
    return records


def parse_qdb_budget_headers(path: str | Path) -> list[QdbBudgetHeader]:
    """Parse fixed or QVAR budget-header records from an extracted file."""
    path = Path(path)
    if path.read_bytes()[:4] == b"QVAR":
        records = _read_variable_records(path, BUDGET_HEADER_SIZE)
    else:
        records = [
            (key, record)
            for key, record in enumerate(_read_fixed_records(path, BUDGET_HEADER_SIZE), start=1)
        ]
    result = []
    for key, record in records:
        if len(record) != BUDGET_HEADER_SIZE:
            raise ValueError(f"budget header {key} size {len(record)} != 256")
        result.append(
            QdbBudgetHeader(
                key=key,
                qid=struct.unpack_from("<I", record)[0],
                name=_cstring(record[4:45]),
                record=record,
            )
        )
    return result


def write_qdb_budgets_to_sqlite(
    source: str | Path, destination: str | Path
) -> tuple[int, int, int]:
    """Materialize every extracted budget, year, and monthly amount row."""
    directory = Path(source)
    header_path = directory / "qdb-type-144.bin"
    year_path = directory / "qdb-type-14b-full.bin"
    if not header_path.exists() and not year_path.exists():
        return 0, 0, 0
    if not header_path.is_file() or not year_path.is_file():
        raise ValueError("budget extracts must include both type 0x144 and type 0x14b")

    headers = parse_qdb_budget_headers(header_path)
    years = parse_qdb_budget_years(year_path)
    header_qids = {header.qid for header in headers}
    missing_headers = sorted({year.budget_qid for year in years} - header_qids)
    if missing_headers:
        raise ValueError(
            "budget years reference missing budget headers: "
            + ", ".join(str(qid) for qid in missing_headers)
        )
    _check_budget_month_overlaps(years)

    header_by_qid = {header.qid: header for header in headers}
    amount_rows = []
    for year in years:
        # Each item's +0xE1 is a group ID; the year's group row (flag 0x0001)
        # with that ID says by its +0xE0 kind where the name comes from.
        group_kinds = {}
        for item_index in range(year.item_count):
            start = BUDGET_ITEM_SIZE * (item_index + 1)
            if struct.unpack_from("<I", year.record, start + 4)[0] & 0x0001:
                kind, group = struct.unpack_from("<BI", year.record, start + 0xE0)
                group_kinds[group] = kind
        for item_index in range(year.item_count):
            start = BUDGET_ITEM_SIZE * (item_index + 1)
            item = year.record[start : start + BUDGET_ITEM_SIZE]
            category_qid, flags = struct.unpack_from("<II", item)
            budget_amounts = struct.unpack_from("<12q", item, 32)
            secondary_amounts = struct.unpack_from("<12q", item, 128)
            # +0xE0 names the table the handle belongs to; +0xE1 is the budget group.
            target_kind, group_id = struct.unpack_from("<BI", item, 0xE0)
            group_kind = group_kinds.get(group_id)
            amount_rows.extend(
                (
                    year.budget_qid,
                    header_by_qid[year.budget_qid].name,
                    year.date.isoformat(),
                    year.fiscal_year,
                    calendar_year,
                    month,
                    year.item_count,
                    item_index,
                    category_qid,
                    flags,
                    target_kind,
                    group_id,
                    budget_amount,
                    secondary_amount,
                    group_kind,
                )
                for (calendar_year, month), budget_amount, secondary_amount in zip(
                    year.calendar_months, budget_amounts, secondary_amounts, strict=True
                )
            )

    # Primary-key order (budget, year, month, line) for the WITHOUT ROWID table.
    amount_rows.sort(key=lambda row: (row[0], row[4], row[5], row[7]))
    with sqlite3.connect(destination) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        names = dict(
            connection.execute(
                "SELECT qdb_handle, name FROM categories WHERE qdb_handle IS NOT NULL"
            )
        )
        # Kind 0 names a category group; a missing one (deleted) stays NULL.
        group_names = dict(connection.execute("SELECT id, name FROM category_groups"))
        amount_rows = [
            (
                *row[:14],
                group_names.get(row[11]) if row[14] == 0 else SPECIAL_GROUP_NAMES.get(row[14]),
            )
            for row in amount_rows
        ]
        whole = _whole_parent_keys(amount_rows)
        amount_rows = _with_computed_rollups(amount_rows, names)
        connection.execute("DELETE FROM budgets")
        connection.executemany(
            "INSERT INTO budgets("
            "budget_qid, budget_name, budget_date, fiscal_year, year, month, item_count, "
            "item_index, target_qdb_handle, target_kind, group_id, "
            "budget_amount, secondary_amount, group_name, is_group_row, is_budgeted, "
            "is_parent_rollup, is_everything_else, is_summary_row, is_whole_parent, is_income, "
            "rollover_enabled) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    *row[:9],
                    *row[10:15],
                    *(int(bool(row[9] & bit)) for bit in (0x0001, 0x0010, 0x0020, 0x8000, 0x0200)),
                    int(_row_key(row) in whole),
                    *(int(bool(row[9] & bit)) for bit in (0x1000, 0x0800)),
                )
                for row in amount_rows
            ),
        )
        connection.executemany(
            "INSERT INTO metadata(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (
                ("budget_count", str(len(headers))),
                ("budget_year_count", str(len(years))),
                ("budget_amount_count", str(len(amount_rows))),
            ),
        )
    return len(headers), len(years), len(amount_rows)


def parse_qdb_budget_years(path: str | Path) -> list[QdbBudgetYear]:
    """Parse variable budget-year records and validate their item sizes."""
    result = []
    for key, record in _read_variable_records(Path(path)):
        qid, budget_qid, date_word = struct.unpack_from("<III", record)
        item_count = struct.unpack_from("<H", record, 12)[0]
        expected_size = (item_count + 1) * BUDGET_ITEM_SIZE
        if len(record) != expected_size:
            raise ValueError(f"budget year {key} size {len(record)} != expected {expected_size}")
        day = date_word & 0xFF
        month = (date_word >> 8) & 0xFF
        year = ((date_word >> 16) & 0xFFFF) + 1900
        try:
            date = dt.date(year, month, day)
        except ValueError as error:
            raise ValueError(f"invalid budget date 0x{date_word:08x}") from error
        result.append(
            QdbBudgetYear(
                key=key,
                qid=qid,
                budget_qid=budget_qid,
                date=date,
                item_count=item_count,
                record=record,
            )
        )
    return result


def parse_qdb_catalog_names(path: str | Path) -> dict[int, str]:
    """Parse category IDs and names from a fixed-size QDB catalog extract."""
    result = {}
    for record in _read_fixed_records(Path(path), 850):
        qid = struct.unpack_from("<I", record)[0]
        name = _cstring(record[5:])
        if name:
            result[qid] = name
    return result


def write_budget_exports(
    header_path: str | Path,
    year_path: str | Path,
    catalog_path: str | Path,
    output_directory: str | Path,
    selected_name: str | None = None,
) -> tuple[int, int]:
    """Write exact and tabular budget carves; return year and month-row counts."""
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    headers = parse_qdb_budget_headers(header_path)
    years = parse_qdb_budget_years(year_path)
    names = parse_qdb_catalog_names(catalog_path)
    if selected_name is not None:
        headers = [
            header for header in headers if header.name.casefold() == selected_name.casefold()
        ]
        if not headers:
            raise ValueError(f"budget not found: {selected_name}")
    selected_qids = {header.qid for header in headers}
    years = [year for year in years if year.budget_qid in selected_qids]
    _check_budget_month_overlaps(years)
    header_by_qid = {header.qid: header for header in headers}

    with (output_directory / "budgets.tsv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["key", "budget_qid", "name"])
        writer.writerows((header.key, header.qid, header.name) for header in headers)

    month_rows = 0
    with (output_directory / "budget-amounts.tsv").open(
        "w", newline="", encoding="utf-8"
    ) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(
            [
                "budget_qid",
                "budget_name",
                "year_qid",
                "fiscal_year",
                "year",
                "item_index",
                "category_qid",
                "category_name",
                "flags",
                "month",
                "budget_amount",
                "secondary_amount",
            ]
        )
        for year in years:
            for item_index in range(year.item_count):
                start = BUDGET_ITEM_SIZE * (item_index + 1)
                item = year.record[start : start + BUDGET_ITEM_SIZE]
                category_qid, flags = struct.unpack_from("<II", item)
                budget_amounts = struct.unpack_from("<12q", item, 32)
                secondary_amounts = struct.unpack_from("<12q", item, 128)
                for (calendar_year, month), budget_amount, secondary_amount in zip(
                    year.calendar_months, budget_amounts, secondary_amounts, strict=True
                ):
                    writer.writerow(
                        [
                            year.budget_qid,
                            header_by_qid[year.budget_qid].name,
                            year.qid,
                            year.fiscal_year,
                            calendar_year,
                            item_index,
                            category_qid,
                            names.get(category_qid, ""),
                            f"0x{flags:08x}",
                            month,
                            _dollars(budget_amount),
                            _dollars(secondary_amount),
                        ]
                    )
                    month_rows += 1

    carve_name = selected_name or "all"
    safe_name = "".join(character if character.isalnum() else "_" for character in carve_name)
    with (output_directory / f"budget-{safe_name}.bin").open("wb") as stream:
        stream.write(struct.pack("<4sIII", b"QBUD", 1, len(headers), len(years)))
        for header in headers:
            stream.write(struct.pack("<II", header.key, len(header.record)))
            stream.write(header.record)
        for year in years:
            stream.write(struct.pack("<II", year.key, len(year.record)))
            stream.write(year.record)
    return len(years), month_rows
