"""Reproduce saved-report content from decoded settings and SQLite data."""

from __future__ import annotations

import csv
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Protocol

from .qdb_reports import QdbReportDefinition, load_qdb_report_component, report_type_name

GROCERY_REPORT_NAME = "Grocery expenses"
UNCLEARED_REPORT_NAME = "Uncleared transactions"
OUTPUT_FORMATS = ("tsv", "csv", "xlsx")


@dataclass(frozen=True)
class ReportTypeRule:
    """Describe the report-type handler and its currently supported scope."""

    report_type: int
    handler: str
    supported_reports: tuple[str, ...]


# Keep report-type behavior declarative so additional report families can add
# handlers without embedding their rules in the command-line wrapper.
REPORT_TYPE_RULES = {
    1: ReportTypeRule(1, "balance", ()),
    2: ReportTypeRule(2, "balance", ()),
    4: ReportTypeRule(
        report_type=4,
        handler="transaction-detail",
        supported_reports=(),
    ),
    7: ReportTypeRule(7, "itemized-category", ()),
    9: ReportTypeRule(9, "investment-transactions", ()),
    11: ReportTypeRule(11, "capital-gains", ()),
    13: ReportTypeRule(13, "cash-flow", ()),
    14: ReportTypeRule(14, "expense-summary", ()),
    20: ReportTypeRule(20, "budget-detail", ()),
    22: ReportTypeRule(22, "investment-performance", ()),
    29: ReportTypeRule(29, "cash-flow", ()),
    32: ReportTypeRule(32, "spending", ()),
    47: ReportTypeRule(47, "itemized-payee", ()),
    55: ReportTypeRule(55, "itemized-tag", ()),
}


class ReportRenderer(Protocol):
    """Interface implemented by one decoded QDB report-type renderer."""

    report_type: int

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render one component and return the number of detail rows written."""


@dataclass(frozen=True)
class ReproducedTransactionRow:
    """One register or split line rendered by a transaction-detail report."""

    transaction_id: int
    split_line: int | None
    transaction_date: str
    account: str
    payee: str
    category: str
    memo: str
    amount: Decimal


def _find_component(connection: sqlite3.Connection, report_name: str) -> QdbReportDefinition:
    component = load_qdb_report_component(connection, report_name)
    if component is None:
        raise ValueError(f"saved report not found in SQLite export: {report_name}")
    return component


def _category_matches(category: str, selected: frozenset[str], show_subcategories: bool) -> bool:
    if not category:
        return False
    if category in selected:
        return True
    return show_subcategories and any(category.startswith(name + ":") for name in selected)


def _decimal(value: str | None) -> Decimal:
    return Decimal(value or "0")


def _validate_grocery_definition(component: QdbReportDefinition) -> None:
    if component.report_type != 4:
        raise ValueError(f"{GROCERY_REPORT_NAME} is not a type-4 transaction report")
    expected = {
        "date_range": "Custom range",
        "subtotal": "Don't subtotal",
        "sort_by": "Date/Account",
        "account_filter_mode": "Include all accounts",
        "category_filter_mode": "Include only selected categories",
        "transfer_mode": "Include all",
        "subcategory_mode": "Show all",
        "rounding": "Cents (no rounding)",
    }
    mismatches = {
        field: (getattr(component, field), value)
        for field, value in expected.items()
        if getattr(component, field) != value
    }
    if mismatches:
        details = ", ".join(
            f"{field}={actual!r}, expected {expected!r}"
            for field, (actual, expected) in mismatches.items()
        )
        raise ValueError(f"unsupported Grocery Expenses definition: {details}")
    if component.custom_start_date is None or component.custom_end_date is None:
        raise ValueError("Grocery Expenses has no usable custom date range")
    if any(
        getattr(component, field) is not None
        for field in (
            "status_not_cleared",
            "status_newly_cleared",
            "status_newly_reconciled",
            "status_reconciled",
        )
    ):
        raise ValueError("Grocery Expenses status filtering is not supported by this renderer")


def reproduce_grocery_expenses(connection: sqlite3.Connection) -> list[ReproducedTransactionRow]:
    """Compatibility wrapper for the generic type-4 renderer."""
    return reproduce_type4_transactions(connection, GROCERY_REPORT_NAME)


def _validate_uncleared_definition(component: QdbReportDefinition) -> None:
    if component.report_type != 4:
        raise ValueError(f"{UNCLEARED_REPORT_NAME} is not a type-4 transaction report")
    expected = {
        "date_range": "Last 12 months",
        "rounding": "Cents (no rounding)",
        "account_filter_mode": "Only selected accounts",
        "category_filter_mode": "Include values with any categories",
        "transfer_mode": "Exclude self-transfers",
        "subcategory_mode": "Show all",
        "status_not_cleared": True,
        "status_newly_cleared": False,
        "status_newly_reconciled": None,
        "status_reconciled": False,
    }
    mismatches = {
        field: (getattr(component, field), value)
        for field, value in expected.items()
        if getattr(component, field) != value
    }
    if mismatches:
        details = ", ".join(
            f"{field}={actual!r}, expected {expected!r}"
            for field, (actual, expected) in mismatches.items()
        )
        raise ValueError(f"unsupported Uncleared Transactions definition: {details}")


def reproduce_uncleared_transactions(
    connection: sqlite3.Connection,
) -> list[ReproducedTransactionRow]:
    """Compatibility wrapper for the generic type-4 renderer."""
    return reproduce_type4_transactions(connection, UNCLEARED_REPORT_NAME)


def _write_transactions(
    rows: list[ReproducedTransactionRow],
    destination: str | Path,
    output_format: str = "tsv",
    report_name: str = "",
) -> int:
    table = ReportTable(
        (
            "Date",
            "Account",
            "Payee",
            "Category",
            "Memo",
            "Amount",
            "Transaction ID",
            "Split Line",
        ),
        tuple(
            (
                _full_date(row.transaction_date),
                row.account,
                row.payee,
                row.category,
                row.memo,
                row.amount,
                row.transaction_id,
                row.split_line,
            )
            for row in rows
        ),
    )
    return _write_report_table(table, destination, output_format, report_name)


def write_grocery_expenses_tsv(connection: sqlite3.Connection, destination: str | Path) -> int:
    """Write a Quicken-like Grocery Expenses detail extract and return its row count."""
    return _write_transactions(reproduce_grocery_expenses(connection), destination)


def write_uncleared_transactions_tsv(
    connection: sqlite3.Connection, destination: str | Path
) -> int:
    """Write an Uncleared Transactions detail extract and return its row count."""
    return _write_transactions(reproduce_uncleared_transactions(connection), destination)


def reproduce_saved_report(
    database: str | Path,
    report_name: str,
    destination: str | Path,
    output_format: str = "tsv",
    as_saved: bool = False,
) -> int:
    """Dispatch a saved report from the SQLite export by its report type.

    ``output_format`` is one of ``OUTPUT_FORMATS``; ``xlsx`` needs openpyxl.
    ``as_saved`` leaves out accounts and categories created after the report was
    saved, as Quicken does when "View the report as I saved it" is chosen.
    """
    with sqlite3.connect(database) as connection:
        component = replace(_find_component(connection, report_name), as_saved=as_saved)
        renderer = get_report_renderer(component.report_type, component.name)
        return renderer.write(connection, component, destination, output_format)


class UnsupportedReportError(ValueError):
    """Raised when the renderer cannot prove a report semantic."""


@dataclass(frozen=True)
class EntityFilter:
    """A name/handle-backed include, exclude, or all-entities predicate."""

    mode: str
    names: frozenset[str]
    handles: frozenset[int]

    def matches(self, name: str, handle: int | None) -> bool:
        """Return whether one materialized entity passes this filter."""
        if self.mode == "all":
            return True
        selected = name in self.names or (handle is not None and handle in self.handles)
        return selected if self.mode == "include" else not selected


@dataclass(frozen=True)
class TransactionReportSpec:
    """Normalized, data-oriented semantics for one type-4 report."""

    report_name: str
    start_date: str
    end_date: str
    account_filter: EntityFilter
    category_filter: EntityFilter
    allowed_cleared: frozenset[str | None] | None
    transfer_mode: str
    subcategory_mode: str | None
    sort_by: str
    subtotal: str | None
    rounding_checked: bool


def _resolve_type4_entities(
    connection: sqlite3.Connection,
    component: QdbReportDefinition,
    group_index: int,
    entity: str,
    strict: bool = True,
) -> tuple[frozenset[str], frozenset[int]]:
    """Resolve one SQLite report filter group to display names and handles."""
    table = "accounts" if entity == "account" else "categories"
    names: set[str] = set()
    handles: set[int] = set()
    group = component.filter_group(group_index)
    stored_names = dict(group.entity_names)
    catalog_types = dict(group.catalog_types)
    for _, reference in group.values:
        row = connection.execute(
            f"SELECT name FROM {table} WHERE qdb_handle = ?", (reference,)
        ).fetchone()
        if row is not None:
            names.add(row[0])
            handles.add(reference)
            continue
        catalog_type = catalog_types.get(reference)
        belongs_to_entity = (entity == "category" and catalog_type in (0, 1)) or (
            entity == "account" and catalog_type not in (0, 1, None)
        )
        if belongs_to_entity and reference in stored_names:
            names.add(stored_names[reference])
            handles.add(reference)
            continue
        if catalog_type is not None:
            # The extracted catalog type proves this is a different entity
            # family, commonly caused by a shared QDF handle collision.
            continue
        if strict:
            raise UnsupportedReportError(
                f"{component.name!r}: unresolved {entity} filter handle {reference}"
            )
    return frozenset(names), frozenset(handles)


def _type4_category_names(connection: sqlite3.Connection) -> frozenset[str]:
    """Return all category names usable by a type-4 category complement."""
    return frozenset(
        row[0]
        for row in connection.execute("SELECT name FROM categories")
        if row[0] and not row[0].endswith(":ZZZZZ")
    )


def _type4_extract_date(connection: sqlite3.Connection, component: QdbReportDefinition) -> date:
    """Resolve the report-relative end date from export metadata or data."""
    try:
        row = connection.execute("SELECT value FROM metadata WHERE key = 'export_date'").fetchone()
    except sqlite3.OperationalError:
        row = None
    if not row or not row[0]:
        row = connection.execute("SELECT MAX(transaction_date) FROM transactions").fetchone()
    if not row or not row[0]:
        raise UnsupportedReportError(
            f"{component.name!r}: cannot resolve {component.date_range!r} without an extract date"
        )
    try:
        return date.fromisoformat(row[0])
    except ValueError as error:
        raise UnsupportedReportError(
            f"{component.name!r}: invalid extract date {row[0]!r}"
        ) from error


def _type4_date_bounds(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> tuple[str, str]:
    """Compile all currently decoded transaction date presets."""
    if component.date_range == "Custom range":
        if component.custom_start_date is None or component.custom_end_date is None:
            raise UnsupportedReportError(f"{component.name!r}: invalid custom date range")
        return component.custom_start_date.isoformat(), component.custom_end_date.isoformat()

    end = _type4_extract_date(connection, component)
    if component.date_range == "Custom to date":
        if component.custom_start_date is None:
            raise UnsupportedReportError(f"{component.name!r}: invalid custom start date")
        return component.custom_start_date.isoformat(), end.isoformat()
    if component.date_range == "Last 12 months":
        # Quicken's twelve months end today and start the day after a year ago.
        try:
            year_ago = end.replace(year=end.year - 1)
        except ValueError:
            year_ago = date(end.year - 1, 2, 28)
        start = date.fromordinal(year_ago.toordinal() + 1)
        return start.isoformat(), end.isoformat()
    if component.date_range == "Year to date":
        return date(end.year, 1, 1).isoformat(), end.isoformat()
    if component.date_range == "Last month":
        first_this_month = date(end.year, end.month, 1)
        last_previous_month = date.fromordinal(first_this_month.toordinal() - 1)
        return (
            date(last_previous_month.year, last_previous_month.month, 1).isoformat(),
            last_previous_month.isoformat(),
        )
    raise UnsupportedReportError(
        f"{component.name!r}: unsupported transaction date range {component.date_range!r}"
    )


def _type4_allowed_cleared(
    component: QdbReportDefinition,
) -> frozenset[str | None] | None:
    """Compile decoded status checkboxes into SQLite cleared values."""
    if component.status_filter_all:
        return None
    values = (
        (None, component.status_not_cleared),
        ("c", component.status_newly_cleared),
        ("R", component.status_reconciled),
    )
    if all(selected is None for _, selected in values):
        raise UnsupportedReportError(f"{component.name!r}: unknown status filter selection")
    return frozenset(state for state, selected in values if selected is True)


def compile_type4_report(
    connection: sqlite3.Connection,
    component: QdbReportDefinition,
) -> TransactionReportSpec:
    """Compile a decoded type-4 component into executable predicates."""
    if component.report_type != 4:
        raise UnsupportedReportError(
            f"{component.name!r} is report type {component.report_type}, not type 4"
        )
    start, end = _type4_date_bounds(connection, component)
    if component.transfer_mode not in ("Include all", "Exclude self-transfers"):
        raise UnsupportedReportError(
            f"{component.name!r}: unsupported transfer setting "
            f"{component.transfer_mode!r} (raw {component.transfer_mode_code})"
        )
    if component.subcategory_mode not in (None, "Show all"):
        raise UnsupportedReportError(
            f"{component.name!r}: unsupported subcategory setting "
            f"{component.subcategory_mode!r} (raw {component.subcategory_mode_code})"
        )
    if component.subtotal not in (None, "Don't subtotal"):
        raise UnsupportedReportError(
            f"{component.name!r}: subtotal layout {component.subtotal!r} "
            "is not supported by the detail TSV renderer"
        )
    if component.sort_by not in (None, "Date/Account", "Account/Date"):
        raise UnsupportedReportError(
            f"{component.name!r}: unsupported sort setting {component.sort_by!r}"
        )
    if component.rounding_checked is None:
        raise UnsupportedReportError(
            f"{component.name!r}: unknown rounding code {component.rounding_code}"
        )
    account_filter = _report_account_filter(connection, component, strict=True)
    category_filter = _report_category_filter(connection, component, strict=True)
    return TransactionReportSpec(
        report_name=component.name,
        start_date=start,
        end_date=end,
        account_filter=account_filter,
        category_filter=category_filter,
        allowed_cleared=_type4_allowed_cleared(component),
        transfer_mode=component.transfer_mode,
        subcategory_mode=component.subcategory_mode,
        sort_by=component.sort_by or "Date/Account",
        subtotal=component.subtotal,
        rounding_checked=component.rounding_checked,
    )


def _type4_category_matches(category: str, selection: EntityFilter) -> bool:
    """Apply a normalized category filter using exact category names."""
    if selection.mode == "all":
        return True
    selected = bool(category) and category in selection.names
    return selected if selection.mode == "include" else not selected


def _render_type4_transactions(
    connection: sqlite3.Connection, spec: TransactionReportSpec
) -> list[ReproducedTransactionRow]:
    """Apply a compiled type-4 specification to materialized transactions."""
    rows: list[ReproducedTransactionRow] = []
    transactions = connection.execute(
        """
        SELECT t.id, t.transaction_date, COALESCE(a.name, ''),
               COALESCE(t.payee, ''), COALESCE(t.category, ''),
               COALESCE(t.memo, ''), t.amount, t.cleared, a.qdb_handle,
               COALESCE(t.transfer_account, '')
        FROM transactions AS t
        LEFT JOIN accounts AS a ON a.id = t.account_id
        WHERE t.transaction_date BETWEEN ? AND ?
        """,
        (spec.start_date, spec.end_date),
    )
    for (
        transaction_id,
        date_value,
        account,
        payee,
        category,
        memo,
        amount,
        cleared,
        account_handle,
        transfer,
    ) in transactions:
        if not spec.account_filter.matches(account, account_handle):
            continue
        if spec.allowed_cleared is not None and cleared not in spec.allowed_cleared:
            continue
        splits = connection.execute(
            """
            SELECT line_number, COALESCE(category, ''), COALESCE(memo, ''), amount,
                   COALESCE(transfer_account, '')
            FROM transaction_splits
            WHERE transaction_id = ?
            ORDER BY line_number
            """,
            (transaction_id,),
        ).fetchall()
        if splits:
            for line_number, split_category, split_memo, split_amount, split_transfer in splits:
                if spec.transfer_mode == "Exclude self-transfers" and split_transfer:
                    continue
                if not _type4_category_matches(split_category, spec.category_filter):
                    continue
                rows.append(
                    ReproducedTransactionRow(
                        transaction_id=transaction_id,
                        split_line=line_number,
                        transaction_date=date_value,
                        account=account,
                        payee=payee,
                        category=split_category,
                        memo=split_memo or memo,
                        amount=_decimal(split_amount),
                    )
                )
            continue
        if spec.transfer_mode == "Exclude self-transfers" and transfer:
            continue
        if not _type4_category_matches(category, spec.category_filter):
            continue
        rows.append(
            ReproducedTransactionRow(
                transaction_id=transaction_id,
                split_line=None,
                transaction_date=date_value,
                account=account,
                payee=payee,
                category=category,
                memo=memo,
                amount=_decimal(amount),
            )
        )
    split_sentinel = -1
    if spec.sort_by == "Account/Date":
        rows.sort(
            key=lambda row: (
                row.account,
                row.transaction_date,
                row.transaction_id,
                row.split_line if row.split_line is not None else split_sentinel,
            )
        )
    else:
        rows.sort(
            key=lambda row: (
                row.transaction_date,
                row.account,
                row.transaction_id,
                row.split_line if row.split_line is not None else split_sentinel,
            )
        )
    return rows


def reproduce_type4_transactions(
    connection: sqlite3.Connection, report_name: str
) -> list[ReproducedTransactionRow]:
    """Render any supported type-4 component by its SQLite-decoded parameters."""
    component = _find_component(connection, report_name)
    return _render_type4_transactions(
        connection,
        compile_type4_report(connection, component),
    )


@dataclass(frozen=True)
class ReportTable:
    """Tabular renderer result written as TSV, CSV, or XLSX."""

    columns: tuple[str, ...]
    rows: tuple[tuple[object, ...], ...]


def _full_date(value: str) -> date | str:
    """Return a date for an exact YYYY-MM-DD string; keep anything else as text."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return value


def xlsx_sheet_name(report_name: str) -> str:
    """Snake-case a report name into a valid Excel sheet name (31 chars max)."""
    # \W matches every character Excel forbids in sheet names: [ ] : * ? / \
    name = re.sub(r"[\W_]+", "_", report_name.lower()).strip("_")
    return name[:31].rstrip("_") or "report"


def _write_report_table(
    table: ReportTable,
    destination: str | Path,
    output_format: str = "tsv",
    report_name: str = "",
) -> int:
    if output_format not in OUTPUT_FORMATS:
        raise ValueError(f"unknown output format {output_format!r}; use one of {OUTPUT_FORMATS}")
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output_format == "xlsx":
        _write_xlsx(table, output, xlsx_sheet_name(report_name))
        return len(table.rows)
    dialect = {"delimiter": "\t", "lineterminator": "\n"} if output_format == "tsv" else {}
    # Excel only reads a CSV as UTF-8 when it starts with a BOM; TSV stays plain UTF-8.
    encoding = "utf-8" if output_format == "tsv" else "utf-8-sig"
    with output.open("w", newline="", encoding=encoding) as stream:
        writer = csv.writer(stream, **dialect)
        writer.writerow(table.columns)
        for row in table.rows:
            writer.writerow(
                "" if value is None else f"{value:.2f}" if isinstance(value, Decimal) else value
                for value in row
            )
    return len(table.rows)


def _write_xlsx(table: ReportTable, output: Path, sheet_name: str) -> None:
    try:
        from openpyxl import Workbook
    except ImportError as error:
        raise ImportError(
            "XLSX output needs openpyxl. Run scripts/reproduce_qdb_report.py with uv, "
            "which installs it from the script metadata, or pip install openpyxl."
        ) from error
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    for row_index, values in enumerate((table.columns, *table.rows), start=1):
        for column_index, value in enumerate(values, start=1):
            cell = sheet.cell(row_index, column_index, value)
            if isinstance(value, str):
                # openpyxl reads a leading "=" as a formula; keep text as text.
                cell.data_type = "s"
            elif isinstance(value, Decimal):
                cell.number_format = "0.00"
            elif isinstance(value, date):
                cell.number_format = "yyyy-mm-dd"
    workbook.save(output)


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def _new_accounts(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> tuple[frozenset[str], frozenset[int]]:
    """Accounts created after the report was saved."""
    if component.next_record_qid is None:
        return frozenset(), frozenset()
    rows = connection.execute(
        "SELECT name, qdb_handle FROM accounts WHERE record_qid >= ?",
        (component.next_record_qid,),
    ).fetchall()
    return (
        frozenset(name for name, _ in rows),
        frozenset(handle for _, handle in rows if handle is not None),
    )


def _new_category_names(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> frozenset[str]:
    """Categories created after the report was saved."""
    if component.next_catalog_handle is None:
        return frozenset()
    return frozenset(
        name
        for (name,) in connection.execute(
            "SELECT name FROM categories WHERE qdb_handle >= ?",
            (component.next_catalog_handle,),
        )
    )


def _report_account_filter(
    connection: sqlite3.Connection, component: QdbReportDefinition, strict: bool = False
) -> EntityFilter:
    mode = component.account_filter_mode
    new_names, new_handles = _new_accounts(connection, component)
    if mode in ("All accounts", "Include all accounts"):
        if new_names and component.as_saved:
            return EntityFilter("exclude", new_names, new_handles)
        return EntityFilter("all", frozenset(), frozenset())
    if mode not in ("Only selected accounts", "All accounts except selected"):
        raise UnsupportedReportError(
            f"{component.name!r}: unsupported account filter mode {mode!r}"
        )
    names, handles = _resolve_type4_entities(connection, component, 6, "account", strict=strict)
    if mode == "Only selected accounts":
        return EntityFilter("include", names, handles)
    # Quicken never ticks accounts created after saving in an except-selected
    # list, with or without the Saved Report Alert.
    return EntityFilter("exclude", names | new_names, handles | new_handles)


def _report_category_filter(
    connection: sqlite3.Connection, component: QdbReportDefinition, strict: bool = False
) -> EntityFilter:
    mode = component.category_filter_mode
    new = _new_category_names(connection, component)
    if not component.filter_group(7).values or mode in (
        "Include all categories",
        "Include values with any categories",
    ):
        # An all-categories filter only leaves new categories out when
        # Quicken's Saved Report Alert is answered "View the report as I saved it".
        if new and component.as_saved:
            return EntityFilter("exclude", new, frozenset())
        return EntityFilter("all", frozenset(), frozenset())
    names, handles = _resolve_type4_entities(connection, component, 7, "category", strict=strict)
    if mode == "All categories except selected":
        # Quicken lists every ticked category, so the complement is an include
        # list: uncategorized entries are never ticked.
        return EntityFilter("include", _type4_category_names(connection) - names - new, frozenset())
    if mode == "Include only selected categories":
        return EntityFilter("include", names - new, handles)
    raise UnsupportedReportError(f"{component.name!r}: unsupported category filter mode {mode!r}")


def _report_period(component: QdbReportDefinition, date_value: str) -> str:
    if getattr(component, "heading_column", None) == "Don't subtotal":
        return "Total"
    if component.interval == "Month":
        return date_value[:7]
    if component.interval == "Year" or component.header_setting == "Year":
        return date_value[:4]
    return "Total"


def _report_category_name(category: str, component: QdbReportDefinition) -> str:
    if component.subcategory_mode == "Hide all" and ":" in category:
        return category.split(":", 1)[0]
    return category or "(Uncategorized)"


def _separate_accounts(connection: sqlite3.Connection) -> frozenset[str]:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(accounts)")}
    if "is_separate" not in columns:
        return frozenset()
    return frozenset(
        name for (name,) in connection.execute("SELECT name FROM accounts WHERE is_separate = 1")
    )


def _report_entries(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> list[tuple[str, str, str, str, Decimal]]:
    """Materialize filtered transaction or split entries for summary reports."""
    start, end = _type4_date_bounds(connection, component)
    account_filter = _report_account_filter(connection, component)
    category_filter = _report_category_filter(connection, component)
    allowed_cleared = (
        _type4_allowed_cleared(component) if component.report_type in (7, 14, 29, 32) else None
    )
    if component.transfer_mode not in (
        None,
        "Include all",
        "Exclude self-transfers",
        "Exclude internal",
        "Exclude all",
    ):
        raise UnsupportedReportError(
            f"{component.name!r}: unsupported transfer setting {component.transfer_mode!r}"
        )
    transfer_handles = dict(connection.execute("SELECT name, qdb_handle FROM accounts"))
    separate = _separate_accounts(connection)
    result: list[tuple[str, str, str, str, Decimal]] = []
    transactions = connection.execute(
        """
        SELECT t.id, t.transaction_date, COALESCE(a.name, ''),
               COALESCE(t.payee, ''), COALESCE(t.category, ''),
               COALESCE(t.memo, ''), t.amount, t.cleared, a.qdb_handle,
               COALESCE(t.transfer_account, '')
        FROM transactions AS t
        LEFT JOIN accounts AS a ON a.id = t.account_id
        WHERE t.transaction_date BETWEEN ? AND ?
        """,
        (start, end),
    )
    for (
        transaction_id,
        date_value,
        account,
        payee,
        category,
        memo,
        amount,
        cleared,
        account_handle,
        transfer,
    ) in transactions:
        if not account_filter.matches(account, account_handle):
            continue
        if allowed_cleared is not None and cleared not in allowed_cleared:
            continue
        splits = connection.execute(
            """
            SELECT COALESCE(category, ''), COALESCE(memo, ''), amount,
                   COALESCE(transfer_account, '')
            FROM transaction_splits
            WHERE transaction_id = ?
            ORDER BY line_number
            """,
            (transaction_id,),
        ).fetchall()
        entries = splits or [(category, memo, amount, transfer)]
        for entry_category, entry_memo, entry_amount, entry_transfer in entries:
            value = _decimal(entry_amount)
            if entry_transfer:
                # Quicken drops transfers between accounts in the report and
                # shows the rest as FROM/TO lines, outside the category filter.
                if component.transfer_mode == "Exclude all":
                    continue
                if component.transfer_mode != "Include all" and (
                    account_filter.matches(entry_transfer, transfer_handles.get(entry_transfer))
                    or entry_transfer in separate
                ):
                    # One observation (Cash flows with a separate savings
                    # account) shows transfers to separate accounts hidden too.
                    continue
                label = f"{'FROM' if value > 0 else 'TO'} {entry_transfer}"
            else:
                if not category_filter.matches(entry_category, None):
                    continue
                label = _report_category_name(entry_category, component)
            result.append((date_value, account, payee, label, value))
    return result


def _render_itemized(
    connection: sqlite3.Connection,
    component: QdbReportDefinition,
    field: str,
) -> ReportTable:
    totals: dict[tuple[str, str], tuple[Decimal, int]] = {}
    for date_value, _, payee, category, amount in _report_entries(connection, component):
        label = payee or "(No payee)" if field == "payee" else category
        if field != "payee" and label.startswith(("FROM ", "TO ")):
            # Itemized reports net each account's transfers into one line.
            label = f"[{label.split(' ', 1)[1]}]"
        key = (_report_period(component, date_value), label)
        previous_amount, previous_count = totals.get(key, (Decimal(0), 0))
        totals[key] = (previous_amount + amount, previous_count + 1)
    rows = tuple(
        (period, label, amount, count)
        for (period, label), (amount, count) in sorted(totals.items())
    )
    return ReportTable(("Period", field.title(), "Amount", "Transaction Count"), rows)


def _render_cash_flow(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    totals: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}
    for date_value, _, _, category, amount in _report_entries(connection, component):
        period = _report_period(component, date_value)
        inflow = amount if amount > 0 else Decimal(0)
        outflow = -amount if amount < 0 else Decimal(0)
        old_inflow, old_outflow = totals.get((period, category), (Decimal(0), Decimal(0)))
        totals[(period, category)] = (old_inflow + inflow, old_outflow + outflow)
    rows = tuple(
        (period, category, inflow, outflow, inflow - outflow)
        for (period, category), (inflow, outflow) in sorted(totals.items())
    )
    return ReportTable(("Period", "Category", "Inflows", "Outflows", "Net"), rows)


def _render_expense_summary(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    totals: dict[tuple[str, str], tuple[Decimal, int]] = {}
    for date_value, _, _, category, amount in _report_entries(connection, component):
        if amount >= 0:
            continue
        key = (_report_period(component, date_value), category)
        old_amount, old_count = totals.get(key, (Decimal(0), 0))
        totals[key] = (old_amount - amount, old_count + 1)
    rows = tuple(
        (period, category, amount, count)
        for (period, category), (amount, count) in sorted(totals.items())
    )
    return ReportTable(("Period", "Category", "Amount", "Transaction Count"), rows)


def _balance_points(component: QdbReportDefinition, start: str, end: str) -> list[date]:
    """Return Quicken's balance columns: the day before the range, each interval end, the end."""
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    points = [date.fromordinal(first.toordinal() - 1)]
    year, month = first.year, first.month
    while True:
        if component.interval == "Month":
            month += 1
            if month == 13:
                year, month = year + 1, 1
        elif component.interval == "Year" or component.header_setting == "Year":
            year, month = year + 1, 1
        else:
            break
        boundary = date.fromordinal(date(year, month, 1).toordinal() - 1)
        if boundary >= last:
            break
        if boundary > points[-1]:
            points.append(boundary)
    if last > points[-1]:
        points.append(last)
    return points


def _balance_exclusions(
    connection: sqlite3.Connection, component: QdbReportDefinition, end: str
) -> dict[str, list[tuple[str, Decimal]]]:
    """Dated register amounts a balance report's category filter leaves out, per account."""
    category_filter = _report_category_filter(connection, component)
    if category_filter.mode == "all":
        return {}
    result: dict[str, list[tuple[str, Decimal]]] = {}
    rows = connection.execute(
        """
        SELECT a.name, t.transaction_date, COALESCE(s.category, t.category, ''),
               COALESCE(s.amount, t.amount),
               COALESCE(s.transfer_account, t.transfer_account, '')
        FROM transactions AS t
        JOIN accounts AS a ON a.id = t.account_id
        LEFT JOIN transaction_splits AS s ON s.transaction_id = t.id
        WHERE t.transaction_date <= ?
        ORDER BY t.transaction_date
        """,
        (end,),
    )
    for account, date_value, category, amount, transfer in rows:
        if transfer or not category or category_filter.matches(category, None):
            continue
        result.setdefault(account, []).append((date_value, _decimal(amount)))
    return result


def _render_balance_report(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    start, end = _type4_date_bounds(connection, component)
    account_filter = _report_account_filter(connection, component)
    points = _balance_points(component, start, end)
    history: dict[str, tuple[str, list[tuple[str, Decimal]]]] = {}
    sources = (
        ("banking_account_balance_periods", True),
        ("investment_account_balance_periods", False),
    )
    for table, cents in sources:
        if not _table_exists(connection, table):
            continue
        column = "p.balance_cents" if cents else "p.total_value"
        rows = connection.execute(
            f"""
            SELECT a.name, COALESCE(a.account_type, ''), p.balance_date, {column}, a.qdb_handle
            FROM {table} AS p
            JOIN accounts AS a ON a.id = p.account_id
            WHERE p.balance_date <= ?
            ORDER BY p.balance_date
            """,
            (end,),
        )
        for account, account_type, balance_date, amount, handle in rows:
            if not account_filter.matches(account, handle):
                continue
            balance = Decimal(amount) / Decimal(100) if cents else _decimal(amount)
            history.setdefault(account, (account_type, []))[1].append((balance_date, balance))
    # Accounts without a period table: the balance is the running register sum.
    rows = connection.execute(
        """
        SELECT a.name, a.account_type, t.transaction_date,
               SUM(SUM(t.amount_cents)) OVER (PARTITION BY a.id ORDER BY t.transaction_date),
               a.qdb_handle
        FROM transactions AS t
        JOIN accounts AS a ON a.id = t.account_id
        WHERE a.account_type IN ('Loan', 'Asset', 'House', 'Vehicle')
          AND t.transaction_date <= ?
        GROUP BY a.id, t.transaction_date
        ORDER BY t.transaction_date
        """,
        (end,),
    )
    for account, account_type, balance_date, cents, handle in rows:
        if account_filter.matches(account, handle):
            history.setdefault(account, (account_type, []))[1].append(
                (balance_date, Decimal(cents) / Decimal(100))
            )
    excluded = _balance_exclusions(connection, component, end)
    balances: list[tuple[str, str, str, Decimal]] = []
    for account, (account_type, changes) in sorted(history.items()):
        position = 0
        current = Decimal(0)
        removed = excluded.get(account, [])
        removed_position = 0
        removed_total = Decimal(0)
        for point in points:
            label = point.isoformat()
            while position < len(changes) and changes[position][0] <= label:
                current = changes[position][1]
                position += 1
            while removed_position < len(removed) and removed[removed_position][0] <= label:
                removed_total += removed[removed_position][1]
                removed_position += 1
            balances.append((label, account, account_type, current - removed_total))
    if component.report_type == 1:
        totals: dict[str, Decimal] = {}
        for label, _, _, balance in balances:
            totals[label] = totals.get(label, Decimal(0)) + balance
        return ReportTable(("Date", "Net Worth"), tuple(sorted(totals.items())))
    # Quicken omits an account that is exactly zero in every column.
    shown = {account for _, account, _, balance in balances if balance != 0}
    balances = [row for row in balances if row[1] in shown]
    return ReportTable(("Date", "Account", "Account Type", "Balance"), tuple(sorted(balances)))


# Budget item target kind (+0xE0) -> the one table its handle belongs to.
_BUDGET_TARGETS = {
    0x00: ("category", "categories"),
    0x01: ("account", "accounts"),
    0x02: ("account", "accounts"),
    0x10: ("paycheck", "paychecks"),
    0x11: ("account", "accounts"),
    0x12: ("account", "accounts"),
}


def _budget_entity(
    connection: sqlite3.Connection, entity_qid: int, target_kind: int, flags: int
) -> tuple[str, str]:
    """Resolve a budget item in the table its target kind names."""
    if flags & 0x0001:
        return "budget_group", f"#{entity_qid}"
    kind, table = _BUDGET_TARGETS.get(target_kind, ("unknown", None))
    row = None
    if target_kind == 0x11:
        if "record_qid" in {r[1] for r in connection.execute("PRAGMA table_info(accounts)")}:
            row = connection.execute(
                "SELECT name FROM accounts WHERE record_qid = ?", (entity_qid,)
            ).fetchone()
    elif table is not None:
        row = connection.execute(
            f"SELECT name FROM {table} WHERE qdb_handle = ?", (entity_qid,)
        ).fetchone()
    return (kind, row[0]) if row else ("unknown", f"#{entity_qid}")


def _month_overlap(year: int, month: int, start: date, end: date) -> Decimal:
    """Fraction of a calendar month inside [start, end], by days."""
    first = date(year, month, 1)
    following = date(year + month // 12, month % 12 + 1, 1)
    last = date.fromordinal(following.toordinal() - 1)
    low, high = max(first, start), min(last, end)
    if low > high:
        return Decimal(0)
    return Decimal((high - low).days + 1) / Decimal((last - first).days + 1)


def _budget_periods(component: QdbReportDefinition, start: date, end: date) -> list:
    """Return (label, first, last) budget columns: one per month, or the whole range."""
    if component.interval != "Month":
        return [("Total", start, end)]
    periods = []
    year, month = start.year, start.month
    while date(year, month, 1) <= end:
        following = date(year + month // 12, month % 12 + 1, 1)
        first = max(date(year, month, 1), start)
        last = min(date.fromordinal(following.toordinal() - 1), end)
        periods.append((f"{year:04d}-{month:02d}", first, last))
        year, month = following.year, following.month
    return periods


def _render_budget(connection: sqlite3.Connection, component: QdbReportDefinition) -> ReportTable:
    """Render Quicken's budget status: actual, budget and difference per budget line.

    Lines follow the selected budget's items marked as budgeted. Parent rows
    roll up their child lines, and a parent's own remainder is "Everything
    Else". Partial months are prorated by day. A paycheck's actual is the net
    deposit of the register rows linked to it.
    """
    start_text, end_text = _type4_date_bounds(connection, component)
    start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
    budget = connection.execute(
        "SELECT budget_name FROM budgets WHERE budget_qid = ? LIMIT 1", (component.budget_qid,)
    ).fetchone()
    if budget is None:
        raise UnsupportedReportError(f"{component.name!r}: selected budget is not in the export")
    periods = _budget_periods(component, start, end)
    monthly = component.interval == "Month"

    def budget_share(year: int, month: int, first: date, last: date) -> Decimal:
        # A single-column report budgets the whole budget year of its start date.
        if not monthly:
            return Decimal(1) if year == start.year else Decimal(0)
        return _month_overlap(year, month, first, last)

    lines: dict[int, dict] = {}
    for (
        item_index,
        year,
        month,
        selected,
        parent,
        remainder,
        income,
        whole_parent,
        kind,
        target,
        category,
        account,
        paycheck,
        cents,
    ) in connection.execute(
        """
        SELECT l.item_index, l.year, l.month, l.is_budgeted, l.is_parent_rollup,
               l.is_everything_else, l.is_income, l.is_whole_parent, l.target_kind,
               l.target_qdb_handle, l.category_name, l.account_name, l.paycheck_name, l.budget_amount_cents
        FROM budget_lines AS l
        WHERE l.budget_qid = ?
        ORDER BY l.item_index, l.year, l.month
        """,
        (component.budget_qid,),
    ):
        shares = [budget_share(year, month, first, last) for _, first, last in periods]
        if not any(shares):
            continue
        line = lines.get(item_index)
        if line is None:
            if kind == 0 and category:
                label = "Everything Else" if remainder else category
            elif kind == 1 and account:
                label = f"FROM {account}"
            elif kind == 2 and account:
                label = f"TO {account}"
            elif kind == 0x11 and account:
                label = account
            elif kind == 0x10 and paycheck:
                label = paycheck
            else:
                continue
            line = lines[item_index] = {
                "label": label,
                "category": category,
                "kind": kind,
                "target": target,
                "account": account,
                "parent": bool(parent),
                "whole": bool(whole_parent),
                "remainder": bool(remainder),
                "income": bool(income),
                "selected": False,
                "budget": [Decimal(0)] * len(periods),
            }
        line["selected"] |= bool(selected)
        for position, share in enumerate(shares):
            if share:
                line["budget"][position] += abs(Decimal(cents) / 100) * share

    actual: dict[tuple[int, str], Decimal] = {}
    # Budget transfer and loan lines count every transfer with their account,
    # including transfers between accounts the report covers.
    entries = _report_entries(connection, replace(component, transfer_mode="Include all"))
    for date_value, _, _, label, amount in entries:
        day = date.fromisoformat(date_value)
        for position, (_, first, last) in enumerate(periods):
            if first <= day <= last:
                actual[(position, label)] = actual.get((position, label), Decimal(0)) + amount

    # A paycheck's actual is the net deposit of its linked register rows, less
    # split lines that land in a category or account budgeted on their own.
    budgeted_targets = {
        (other["kind"] == 0, other["category"] if other["kind"] == 0 else other["account"])
        for other in lines.values()
        if other["selected"] and other["kind"] in (0, 1, 2)
    }
    paycheck_actual: dict[tuple[int, int], Decimal] = {}
    columns = {row[1] for row in connection.execute("PRAGMA table_info(transactions)")}
    if "paycheck_qdb_handle" in columns:
        counted: set[int] = set()
        for (
            transaction_id,
            date_value,
            handle,
            amount,
            category,
            transfer,
            split,
        ) in connection.execute(
            """
                SELECT t.id, t.transaction_date, t.paycheck_qdb_handle, t.amount,
                       s.category, s.transfer_account, s.amount
                FROM transactions AS t
                LEFT JOIN transaction_splits AS s ON s.transaction_id = t.id
                WHERE t.paycheck_qdb_handle IS NOT NULL
                """
        ):
            day = date.fromisoformat(date_value)
            for position, (_, first, last) in enumerate(periods):
                if not first <= day <= last:
                    continue
                key = (position, handle)
                total = paycheck_actual.get(key, Decimal(0))
                if transaction_id not in counted:
                    total += _decimal(amount)
                if (
                    split is not None
                    and ((False, transfer) if transfer else (True, category)) in budgeted_targets
                ):
                    total -= _decimal(split)
                paycheck_actual[key] = total
            counted.add(transaction_id)

    def line_actual(line: dict, position: int) -> Decimal | None:
        if line["kind"] == 0x10:
            return paycheck_actual.get((position, line["target"]), Decimal(0))
        if line["kind"] == 0x11:
            key = f"TO {line['account']}"
        elif line["kind"] == 0 and line["parent"]:
            prefix = line["category"] + ":"
            # A budgeted parent covers all spending under it. An unbudgeted
            # parent only sums its budgeted lines.
            covered = None
            if not line["selected"]:
                covered = {
                    other["category"]
                    for other in lines.values()
                    if other["kind"] == 0 and other["selected"] and not other["parent"]
                }
            amount = sum(
                (
                    value
                    for (index, label), value in actual.items()
                    if index == position
                    and (label == line["category"] or label.startswith(prefix))
                    and (covered is None or label in covered)
                ),
                Decimal(0),
            )
            return amount if line["income"] else -amount
        elif line["kind"] == 0:
            key = line["category"]
        else:
            key = line["label"]
        amount = actual.get((position, key), Decimal(0))
        return amount if line["income"] else -amount

    # A parent row's budget is the sum of the lines under it, unless it is a
    # whole-parent budget, whose own amount covers its subtree.
    for line in lines.values():
        if line["kind"] == 0 and line["parent"] and not line["whole"]:
            prefix = line["category"] + ":"
            line["budget"] = [
                sum(
                    (
                        other["budget"][position]
                        for other in lines.values()
                        if other["kind"] == 0
                        and (not other["parent"] or other["whole"])
                        and other is not line
                        and (
                            other["category"] == line["category"]
                            or other["category"].startswith(prefix)
                        )
                    ),
                    Decimal(0),
                )
                for position in range(len(periods))
            ]

    # Show budgeted lines, and parents with a budgeted line under them.
    def shown(line: dict) -> bool:
        if line["selected"]:
            return True
        if line["kind"] != 0 or not line["parent"]:
            return False
        prefix = line["category"] + ":"
        return any(
            other["selected"] and other["kind"] == 0 and other["category"].startswith(prefix)
            for other in lines.values()
        )

    rows = []
    for line in lines.values():
        if not shown(line):
            continue
        for position, (label, _, _) in enumerate(periods):
            spent = line_actual(line, position)
            planned = line["budget"][position].quantize(Decimal("0.01"))
            if spent is None:
                difference = None
            else:
                difference = spent - planned if line["income"] else planned - spent
            rows.append(
                (
                    label,
                    "Income" if line["income"] else "Expense",
                    line["label"],
                    spent,
                    planned,
                    difference,
                )
            )
    return ReportTable(("Period", "Section", "Line", "Actual", "Budget", "Difference"), tuple(rows))


def _render_tag_report(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(transactions)")}
    if "tag" not in columns:
        raise UnsupportedReportError(
            f"{component.name!r}: type 55 requires an exported transactions.tag column "
            "or transaction_tags table"
        )
    start, end = _type4_date_bounds(connection, component)
    rows = connection.execute(
        """
        SELECT t.transaction_date, COALESCE(t.tag, '(No tag)'), t.amount
        FROM transactions AS t
        WHERE t.transaction_date BETWEEN ? AND ?
        ORDER BY t.transaction_date, t.tag
        """,
        (start, end),
    ).fetchall()
    totals: dict[tuple[str, str], tuple[Decimal, int]] = {}
    for date_value, tag, amount in rows:
        key = (_report_period(component, date_value), tag)
        old_amount, old_count = totals.get(key, (Decimal(0), 0))
        totals[key] = (old_amount + _decimal(amount), old_count + 1)
    return ReportTable(
        ("Period", "Tag", "Amount", "Transaction Count"),
        tuple(
            (period, tag, amount, count)
            for (period, tag), (amount, count) in sorted(totals.items())
        ),
    )


class BalanceRenderer:
    """Render report types 1 and 2 from normalized balance periods."""

    def __init__(self, report_type: int):
        """Create a renderer for one decoded report type."""
        self.report_type = report_type

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the balance table and return its row count."""
        return _write_report_table(
            _render_balance_report(connection, component),
            destination,
            output_format,
            component.name,
        )


class ItemizedCategoryRenderer:
    """Render report type 7 as category totals."""

    report_type = 7

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the category table and return its row count."""
        return _write_report_table(
            _render_itemized(connection, component, "category"),
            destination,
            output_format,
            component.name,
        )


class CashFlowRenderer:
    """Render report types 13 and 29 as inflow/outflow tables."""

    def __init__(self, report_type: int):
        """Create a renderer for one decoded report type."""
        self.report_type = report_type

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the cash-flow table and return its row count."""
        return _write_report_table(
            _render_cash_flow(connection, component), destination, output_format, component.name
        )


class ExpenseSummaryRenderer:
    """Render report type 14 as positive expense totals."""

    report_type = 14

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the expense table and return its row count."""
        return _write_report_table(
            _render_expense_summary(connection, component),
            destination,
            output_format,
            component.name,
        )


class BudgetRenderer:
    """Render report type 20 as lossless budget-detail tables."""

    report_type = 20

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the report table and return its row count."""
        if not _table_exists(connection, "budgets"):
            raise UnsupportedReportError(f"{component.name!r}: SQLite export has no budgets table")
        return _write_report_table(
            _render_budget(connection, component), destination, output_format, component.name
        )


class SpendingRenderer:
    """Render report type 32 as positive spending totals."""

    report_type = 32

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the expense table and return its row count."""
        return _write_report_table(
            _render_expense_summary(connection, component),
            destination,
            output_format,
            component.name,
        )


class ItemizedPayeeRenderer:
    """Render report type 47 as payee totals."""

    report_type = 47

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the payee table and return its row count."""
        return _write_report_table(
            _render_itemized(connection, component, "payee"),
            destination,
            output_format,
            component.name,
        )


class ItemizedTagRenderer:
    """Render report type 55 when tag data was exported."""

    report_type = 55

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the tag table and return its row count."""
        return _write_report_table(
            _render_tag_report(connection, component), destination, output_format, component.name
        )


class TransactionDetailRenderer:
    """Render report type 4 as a transaction-detail table."""

    report_type = 4

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Compile and write one transaction-detail report."""
        if component.report_type != self.report_type:
            raise UnsupportedReportError(
                f"{component.name!r} is report type {component.report_type}, "
                f"not type {self.report_type}"
            )
        spec = compile_type4_report(connection, component)
        return _write_transactions(
            _render_type4_transactions(connection, spec), destination, output_format, component.name
        )


CAPITAL_GAINS_ACQUISITIONS = frozenset(
    {"Bought", "BoughtX", "Added", "ReinvDiv", "ReinvInt", "ReinvLg", "ReinvSh", "Vest"}
)
CAPITAL_GAINS_CLOSES = frozenset({"Sold", "SoldX", "Removed"})
# Cash-side actions that leave lots alone when they carry no shares.
CAPITAL_GAINS_CASH_ACTIONS = frozenset(
    {"CGLong", "CGShort", "ContribX", "Div", "IntInc", "IntIncX", "WithdrwX", "XIn", "XOut"}
)
CAPITAL_GAINS_COLUMNS = (
    "Term",
    "Account",
    "Security",
    "Symbol",
    "Shares",
    "Bought",
    "Sold",
    "Gross Proceeds",
    "Cost Basis",
    "Realized Gain/Loss",
    "Gain/Loss %",
)
_CENT = Decimal("0.01")
_SHARE_EPSILON = Decimal("0.00000001")
# Earlier partial sales store their basis rounded to the cent, so a replay can drift a little.
_BASIS_TOLERANCE = Decimal("0.02")
# A stored match whose two share units disagree with the replay's split factor by more.
_SPLIT_UNIT_TOLERANCE = Decimal("0.0001")


@dataclass
class _Lot:
    """One open acquisition, with its original size and basis for explicit matches."""

    acquired: date
    shares: Decimal
    basis: Decimal
    original_shares: Decimal
    original_basis: Decimal
    # Product of the split ratios applied since the lot opened: shares now / shares then.
    split_factor: Decimal = Decimal(1)


@dataclass(frozen=True)
class LotClose:
    """Shares of one acquisition that one close consumed, as the replay allocated them."""

    acquisition_ref: int
    closing_ref: int
    close_date: str
    shares_in_lot_terms: Decimal
    shares_in_close_terms: Decimal
    match_source: str  # specific | fifo
    close_kind: str  # sold | removed | transfer_out
    discrepancy: str | None  # over_assigned | split_units


@dataclass(frozen=True)
class CapitalGainRow:
    """One lot-level disposal line of the Capital Gains report."""

    term: str
    account: str
    security: str
    symbol: str
    shares: Decimal
    acquired: date
    sold: date
    proceeds: Decimal
    basis: Decimal

    @property
    def gain(self) -> Decimal:
        """Realized gain or loss, in dollars."""
        return self.proceeds - self.basis


def _money(value: Decimal) -> Decimal:
    """Round to the cent, halves away from zero."""
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _long_term(acquired: date, sold: date) -> bool:
    """Held more than one year: sold after the anniversary of the acquisition.

    A February 29 acquisition's anniversary is February 28, so March 1 of the
    following year is past it.
    """
    if acquired.month == 2 and acquired.day == 29:
        anniversary = date(acquired.year + 1, 2, 28)
    else:
        anniversary = acquired.replace(year=acquired.year + 1)
    return sold > anniversary


def _validate_capital_gains_definition(component: QdbReportDefinition) -> None:
    """Reject saved settings whose effect on this report is not implemented."""
    if component.transfer_mode_code != 1:
        raise UnsupportedReportError(
            f"{component.name!r}: unsupported Capital Gains transfer setting "
            f"{component.transfer_mode_code}"
        )
    if not component.status_filter_all:
        raise UnsupportedReportError(
            f"{component.name!r}: status filters other than all are not implemented"
        )
    if component.filter_group(7).values or component.filter_group(9).values:
        raise UnsupportedReportError(
            f"{component.name!r}: category and tag filters are not implemented"
        )
    if component.category_filter_mode not in (
        "Include all categories",
        "Include values with any categories",
    ):
        raise UnsupportedReportError(
            f"{component.name!r}: category filter mode {component.category_filter_mode!r} "
            "is not implemented"
        )


def _acquisition_lot(
    symbol: str,
    ref: int | None,
    day: str,
    acquired_day: str | None,
    action: str,
    quantity: Decimal,
    amount: object,
    basis: object,
) -> _Lot:
    """Build the lot an acquisition row opens, or raise when its cost is not stored."""
    if ref is None:
        raise UnsupportedReportError(f"capital gains: {symbol} {action} on {day} unlinked")
    if action == "Added":
        if basis is None:
            raise UnsupportedReportError(
                f"capital gains: {symbol} Added on {day} has no cost basis"
            )
        lot_basis = abs(Decimal(str(basis)))
        lot_date = date.fromisoformat(acquired_day or day)
    else:
        if amount is None:
            raise UnsupportedReportError(f"capital gains: {symbol} {action} on {day} has no amount")
        lot_basis = abs(Decimal(str(amount)))
        lot_date = date.fromisoformat(day)
    return _Lot(lot_date, quantity, lot_basis, quantity, lot_basis)


def _return_capital(
    lots: dict[int, _Lot], symbol: str, day: str, amount: object, basis: object
) -> None:
    """Lower the open lots' basis by a return of capital, shared in proportion to shares.

    Each lot takes its share rounded to the cent and the last lot the remainder.
    """
    stored = basis if basis is not None else amount
    if stored is None:
        raise UnsupportedReportError(f"capital gains: {symbol} RtrnCap on {day} has no amount")
    returned = abs(Decimal(str(stored)))
    open_lots = sorted(
        (item for item in lots.items() if item[1].shares > 0),
        key=lambda item: (item[1].acquired, item[0]),
    )
    if not open_lots:
        raise UnsupportedReportError(f"capital gains: {symbol} RtrnCap on {day} has no open lot")
    total = sum((lot.shares for _, lot in open_lots), Decimal(0))
    left = returned
    for position, (_, lot) in enumerate(open_lots):
        cut = left if position == len(open_lots) - 1 else _money(returned * lot.shares / total)
        if cut > lot.basis:
            raise UnsupportedReportError(
                f"capital gains: {symbol} RtrnCap on {day} exceeds a lot's cost basis"
            )
        lot.original_basis *= (lot.basis - cut) / lot.basis if lot.basis else 1
        lot.basis -= cut
        left -= cut


def _negligible(shares: Decimal, total_shares: Decimal, amount: object) -> bool:
    """Whether these shares of a close are worth under half a cent of its amount."""
    return bool(amount) and shares * abs(Decimal(str(amount))) / total_shares < _CENT / 2


def _capital_gains_for_security(
    connection: sqlite3.Connection,
    account_id: int,
    account_name: str,
    security_id: int,
    start: str,
    end: str,
    open_lots: dict[int, _Lot] | None = None,
    closes: list[LotClose] | None = None,
) -> list[CapitalGainRow]:
    """Replay one account's lots for one security in register order and allocate each close.

    Explicit lot assignments are authoritative. Other closes take lots first in,
    first out, or the average cost of the open lots when the security uses
    average cost. Transfer-out Removed rows consume lots but are not reported.
    A close that finds too few lots takes the rest from the next acquisitions,
    and only when that reproduces its stored cost basis. Any other history the
    replay cannot model raises instead of being skipped.
    ``open_lots``, when given, receives the lots still open after the replay, and
    ``closes`` every lot a close consumed, transfers included, in replay order.
    """
    security_name, symbol, uses_average_cost, security_type = connection.execute(
        "SELECT name, symbol, uses_average_cost, security_type FROM securities WHERE id = ?",
        (security_id,),
    ).fetchone()
    underlying_id = None
    if security_type == "ESPP":
        # An ESPP security's lots also follow the StkSplit rows of its underlying security.
        columns = {row[1] for row in connection.execute("PRAGMA table_info(securities)")}
        if "underlying_security_id" not in columns:
            raise UnsupportedReportError(
                f"capital gains: ESPP {symbol} lots are not modelled: the export does not say "
                "which security underlies them"
            )
        underlying_id = connection.execute(
            "SELECT underlying_security_id FROM securities WHERE id = ?", (security_id,)
        ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT transaction_id, transaction_date, acquired_date, transaction_type, shares,
               transaction_amount, cost_basis_amount, is_shares_transfer_out
        FROM investment_transactions
        WHERE account_id = ? AND transaction_date <= ?
          AND (security_id = ? OR (security_id = ? AND transaction_type = 'StkSplit'))
        ORDER BY transaction_date, register_key
        """,
        (account_id, end, security_id, underlying_id),
    ).fetchall()
    # Quicken sets aside every stored lot assignment, whatever its date, before it
    # matches FIFO: lot terms each assignment still has to take, by acquisition.
    claims: dict[int, Decimal] = {}
    close_refs = [row[0] for row in rows if row[3] in CAPITAL_GAINS_CLOSES and row[0] is not None]
    if close_refs:
        for lot_id, lot_terms in connection.execute(
            "SELECT acquisition_transaction_id, shares_in_lot_terms FROM security_lot_sales "
            f"WHERE closing_transaction_id IN ({', '.join('?' * len(close_refs))})",
            close_refs,
        ):
            claims[lot_id] = claims.get(lot_id, Decimal(0)) + abs(Decimal(str(lot_terms)))
    lots: dict[int, _Lot] = {}
    # Shares and basis that earlier closes took from an acquisition not yet reached.
    borrowed: dict[int, tuple[Decimal, Decimal]] = {}
    report: list[CapitalGainRow] = []
    replayed: list[LotClose] = []

    def open_lot(row: tuple) -> _Lot:
        lot = _acquisition_lot(
            symbol, row[0], row[1], row[2], row[3], abs(Decimal(str(row[4]))), row[5], row[6]
        )
        taken_shares, taken_basis = borrowed.get(row[0], (Decimal(0), Decimal(0)))
        lot.shares -= taken_shares
        lot.basis -= taken_basis
        return lot

    for index, row in enumerate(rows):
        ref, day, _, action, shares, amount, basis, transfer_out = row
        quantity = abs(Decimal(str(shares or 0)))
        if action in CAPITAL_GAINS_ACQUISITIONS and quantity:
            lots[ref] = open_lot(row)
            continue
        if action in CAPITAL_GAINS_CLOSES and quantity:
            if ref is None:
                raise UnsupportedReportError(f"capital gains: {symbol} {action} on {day} unlinked")
            closing_basis = None if basis is None else abs(Decimal(str(basis)))
            explicit = connection.execute(
                """
                SELECT acquisition_transaction_id, shares_in_lot_terms, shares_in_close_terms
                FROM security_lot_sales WHERE closing_transaction_id = ?
                ORDER BY seq, entry_index
                """,
                (ref,),
            ).fetchall()
            open_shares = sum((lot.shares for lot in lots.values()), Decimal(0))
            early: list[int] = []
            missing = quantity - open_shares
            if (
                not explicit
                and missing > _SHARE_EPSILON
                and not _negligible(missing, quantity, amount)
            ):
                # Quicken filled such a sale from acquisitions entered after it (a later Added
                # lot). Take them in order, up to the next split, which would change the terms.
                for later in rows[index + 1 :]:
                    if later[3] == "StkSplit" or missing <= _SHARE_EPSILON:
                        break
                    if later[3] in CAPITAL_GAINS_ACQUISITIONS and later[4]:
                        later_lot = open_lot(later)
                        if later_lot.shares > _SHARE_EPSILON:
                            lots[later[0]] = later_lot
                            early.append(later[0])
                            missing -= later_lot.shares
            open_shares = sum((lot.shares for lot in lots.values()), Decimal(0))
            open_basis = sum((lot.basis for lot in lots.values()), Decimal(0))
            average = open_basis / open_shares if open_shares else Decimal(0)
            if explicit:
                assignments = [
                    (lot_id, Decimal(str(lot_terms)), Decimal(str(close_terms)))
                    for lot_id, lot_terms, close_terms in explicit
                ]
            else:
                assignments = [
                    (lot_id, None, None)
                    for lot_id in sorted(lots, key=lambda k: (lots[k].acquired, k))
                    if lots[lot_id].shares > 0
                ]
            remaining = quantity
            allocated_basis = Decimal(0)
            for lot_id, lot_terms, close_terms in assignments:
                if remaining <= _SHARE_EPSILON:
                    break
                lot = lots.get(lot_id)
                if lot is None:
                    raise UnsupportedReportError(
                        f"capital gains: {symbol} {action} on {day} names an unknown lot"
                    )
                if explicit:
                    taken = min(abs(close_terms), remaining)
                    used = min(taken, lot.shares)
                    lot_share_basis = lot.basis * used / lot.shares if lot.shares else Decimal(0)
                    share_basis = lot.original_basis * abs(lot_terms) / lot.original_shares
                    basis_to_remove = lot_share_basis
                else:
                    free = lot.shares - claims.get(lot_id, Decimal(0)) * lot.split_factor
                    if free <= _SHARE_EPSILON:
                        continue
                    taken = min(free, remaining)
                    used = taken
                    lot_share_basis = lot.basis * used / lot.shares
                    share_basis = average * taken if uses_average_cost else lot_share_basis
                    basis_to_remove = share_basis
                allocated_basis += share_basis
                if explicit:
                    claims[lot_id] = claims.get(lot_id, Decimal(0)) - abs(lot_terms)
                    # The stored entry gives both units; the replay's split factor checks them.
                    lot_units, close_units = abs(lot_terms), taken
                    if used < taken - _SHARE_EPSILON:
                        discrepancy = "over_assigned"
                    elif abs(lot_units * lot.split_factor - close_units) > _SPLIT_UNIT_TOLERANCE:
                        discrepancy = "split_units"
                    else:
                        discrepancy = None
                else:
                    lot_units, close_units, discrepancy = used / lot.split_factor, used, None
                replayed.append(
                    LotClose(
                        lot_id,
                        ref,
                        day,
                        lot_units,
                        close_units,
                        "specific" if explicit else "fifo",
                        "transfer_out"
                        if transfer_out
                        else "removed"
                        if action == "Removed"
                        else "sold",
                        discrepancy,
                    )
                )
                if not transfer_out:
                    if action == "Removed" and uses_average_cost:
                        if closing_basis is None:
                            raise UnsupportedReportError(
                                f"capital gains: {symbol} Removed on {day} has no cost basis"
                            )
                        basis_cents = _money(closing_basis * taken / quantity)
                    else:
                        basis_cents = _money(share_basis)
                    if action == "Removed":
                        proceeds = basis_cents
                    else:
                        if amount is None:
                            raise UnsupportedReportError(
                                f"capital gains: {symbol} {action} on {day} has no amount"
                            )
                        proceeds = _money(abs(Decimal(str(amount))) * taken / quantity)
                    sold = date.fromisoformat(day)
                    if start <= day <= end:
                        report.append(
                            CapitalGainRow(
                                "Long term" if _long_term(lot.acquired, sold) else "Short term",
                                account_name,
                                security_name,
                                symbol,
                                taken,
                                lot.acquired,
                                sold,
                                proceeds,
                                basis_cents,
                            )
                        )
                lot.shares -= used
                lot.basis -= basis_to_remove
                remaining -= taken
            if remaining > _SHARE_EPSILON and not _negligible(remaining, quantity, amount):
                raise UnsupportedReportError(
                    f"capital gains: {symbol} {action} on {day} leaves {remaining} shares "
                    "without a lot"
                )
            if early:
                if closing_basis is None or abs(allocated_basis - closing_basis) > _BASIS_TOLERANCE:
                    raise UnsupportedReportError(
                        f"capital gains: {symbol} {action} on {day} finds too few lots, and the "
                        "later acquisitions do not reproduce its stored cost basis"
                    )
                for later_ref in early:
                    lot = lots.pop(later_ref)
                    borrowed[later_ref] = (
                        lot.original_shares - lot.shares,
                        lot.original_basis - lot.basis,
                    )
            continue
        if action == "StkSplit":
            # The stored shares is the account-local ratio (3 means 3-for-1). Open lots
            # scale; purchase shares and basis keep their original values.
            ratio = Decimal(str(shares or 0))
            if ratio <= 0:
                raise UnsupportedReportError(
                    f"capital gains: {symbol} StkSplit on {day} has no ratio"
                )
            for lot in lots.values():
                lot.shares *= ratio
                lot.split_factor *= ratio
            continue
        if action == "RtrnCap":
            _return_capital(lots, symbol, day, amount, basis)
            continue
        if action == "Div" and quantity and uses_average_cost:
            # A money-market dividend credited as shares opens a lot with no cost: the stored
            # basis of the sales that follow only adds up that way.
            if ref is None:
                raise UnsupportedReportError(f"capital gains: {symbol} Div on {day} unlinked")
            lots[ref] = _Lot(date.fromisoformat(day), quantity, Decimal(0), quantity, Decimal(0))
            continue
        if action in CAPITAL_GAINS_ACQUISITIONS or action in CAPITAL_GAINS_CLOSES:
            continue  # zero-share rows change neither lots nor basis
        if action in CAPITAL_GAINS_CASH_ACTIONS and not quantity:
            continue
        raise UnsupportedReportError(f"capital gains: {symbol} {action} on {day} is not modelled")
    if open_lots is not None:
        open_lots.update(lots)
    if closes is not None:
        closes.extend(replayed)
    return report


def _capital_gains_table(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    """Build the flat lot-level Capital Gains table for the saved selection and dates."""
    _validate_capital_gains_definition(component)
    start, end = _type4_date_bounds(connection, component)
    account_filter = _report_account_filter(connection, component, strict=True)
    accounts = {
        account_id: (name, handle)
        for account_id, name, handle in connection.execute(
            "SELECT id, name, qdb_handle FROM accounts"
        )
    }
    disposal_types = sorted(CAPITAL_GAINS_CLOSES | {"ShtSell"})
    disposals = connection.execute(
        f"""
        SELECT account_id, security_id, transaction_type, transaction_date
        FROM investment_transactions
        WHERE transaction_type IN ({", ".join("?" * len(disposal_types))})
          AND transaction_date BETWEEN ? AND ?
          AND NOT is_shares_transfer_out
        """,
        (*disposal_types, start, end),
    ).fetchall()
    pairs: set[tuple[int, int]] = set()
    for account_id, security_id, action, day in disposals:
        if account_id not in accounts:
            raise UnsupportedReportError(f"capital gains: {action} on {day} has no account")
        name, handle = accounts[account_id]
        if not account_filter.matches(name, handle):
            continue
        if action == "ShtSell":
            raise UnsupportedReportError(f"{name!r}: short sale on {day} is not modelled")
        if security_id is None:
            raise UnsupportedReportError(f"{name!r}: {action} on {day} has no security")
        pairs.add((account_id, security_id))
    found: list[CapitalGainRow] = []
    for account_id, security_id in sorted(pairs):
        found.extend(
            _capital_gains_for_security(
                connection, account_id, accounts[account_id][0], security_id, start, end
            )
        )
    found.sort(
        key=lambda row: (row.term != "Short term", row.account, row.symbol, row.sold, row.acquired)
    )
    table_rows = []
    for row in found:
        percent = _money(row.gain * 100 / row.basis) if row.basis else None
        table_rows.append(
            (
                row.term,
                row.account,
                row.security,
                row.symbol,
                format(row.shares.normalize(), "f"),
                row.acquired,
                row.sold,
                row.proceeds,
                row.basis,
                row.gain,
                percent,
            )
        )
    return ReportTable(CAPITAL_GAINS_COLUMNS, tuple(table_rows))


class CapitalGainsRenderer:
    """Render report type 11 as flat lot-level realized gains, short and long term."""

    report_type = 11

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the lot-level table and return its row count."""
        return _write_report_table(
            _capital_gains_table(connection, component), destination, output_format, component.name
        )


INVESTMENT_TRANSACTION_COLUMNS = (
    "Date",
    "Account",
    "Action",
    "Security",
    "Symbol",
    "Category",
    "Memo",
    "Quote/Price",
    "Shares",
    "Commission",
    "Cash",
    "Amount Invested",
    "Cash+Invest",
)
# Actions that move shares: Cash and Amount Invested carry the cost basis.
_INVESTMENT_SHARE_ACTIONS = frozenset(
    {
        "Added",
        "Bought",
        "BoughtX",
        "CvrShrt",
        "CvrShrtX",
        "ReinvDiv",
        "ReinvInt",
        "ReinvLg",
        "ReinvMd",
        "ReinvSh",
        "Removed",
        "ShtSell",
        "ShtSellX",
        "Sold",
        "SoldX",
    }
)
# Cash-only transfer actions: the amount is cash booked to the other account.
_INVESTMENT_CASH_ACTIONS = frozenset({"Cash", "ContribX", "WithdrwX", "XIn", "XOut"})
# Income and expense actions print one cash line in Quicken's own category (MiscInc
# and MiscExp in the row's); an X form adds the [account] line the cash moved to.
_INVESTMENT_INCOME_CATEGORIES = {
    "CGLong": "_LT CapGnDst",
    "CGMid": "_MT CapGnDst",
    "CGShort": "_ST CapGnDst",
    "Div": "_DivInc",
    "IntInc": "_IntInc",
    "MargInt": "_IntExp",
    "MiscExp": None,
    "MiscInc": None,
}
# A reinvestment's remainder is income in the category of the matching cash action.
_INVESTMENT_REINVEST_INCOME = {
    "ReinvDiv": "Div",
    "ReinvInt": "IntInc",
    "ReinvLg": "CGLong",
    "ReinvMd": "CGMid",
    "ReinvSh": "CGShort",
}


def _price_text(value: str | None) -> str | None:
    """Quote/Price and Shares print to three places, and blank when zero."""
    number = _decimal(value)
    return f"{number.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP):f}" if number else None


def _investment_transaction_rows(account: str, row: sqlite3.Row) -> list[tuple[object, ...]]:
    """Render one register entry as its main line and any continuation lines."""
    action = row["action"]
    memo = row["memo"]
    symbol = row["symbol"]
    transfer = f"[{row['transfer_account']}]" if row["transfer_account"] else None
    amount = _decimal(row["amount"])
    lines: list[tuple[object, ...]] = []

    def line(category, cash, invested, *, main=False):
        total = (cash or 0) + (invested or 0)
        main_cells = (
            (
                date.fromisoformat(row["transaction_date"]),
                account,
                action,
                row["security"] or "-Cash-",
            )
            if main
            else (None, None, None, None)
        )
        commission = _decimal(row["commission"]) if row["commission"] else None
        price = (_price_text(row["price"]), _price_text(row["shares"]), commission)
        lines.append(
            (
                *main_cells,
                symbol,
                category,
                memo,
                *(price if main else (None, None, None)),
                cash,
                invested,
                total or None,
            )
        )

    if action in _INVESTMENT_SHARE_ACTIONS:
        # The 0x0f8 cash legs: basis on the main row, remainder as the income or
        # gain line, transfer as the [account] line.
        basis_cash = _decimal(row["basis_leg"])
        remainder = _decimal(row["remainder_leg"])
        transferred = _decimal(row["transfer_leg"])
        if action in ("Added", "Removed"):
            # A share transfer is booked to the account itself; zero basis prints blank.
            own = f"[{account}]"
            line(own, basis_cash or None, -basis_cash or None, main=True)
            if transferred:
                line(own, transferred, None)
            return lines
        # ponytail: short-sale rows follow Sold/SoldX by analogy; no Quicken sample has one.
        moved = action.endswith("X")
        line(transfer if moved else None, basis_cash, -basis_cash, main=True)
        if action in _INVESTMENT_REINVEST_INCOME:
            line(
                _INVESTMENT_INCOME_CATEGORIES[_INVESTMENT_REINVEST_INCOME[action]], remainder, None
            )
        elif action in ("CvrShrt", "CvrShrtX", "Sold", "SoldX"):
            if remainder:
                line("_RlzdGain", remainder, Decimal(0))
        elif action in ("Bought", "BoughtX") and remainder:
            # ponytail: Quicken prints a small Bought remainder as a 0.00 line; why is unknown.
            line(None, Decimal(0), Decimal(0))
        if moved:
            line(transfer, transferred, Decimal(0))
        return lines
    base = action.removesuffix("X")
    if action in _INVESTMENT_CASH_ACTIONS:
        line(transfer or row["category"], amount or None, None, main=True)
        return lines
    if base in _INVESTMENT_INCOME_CATEGORIES:
        line(
            _INVESTMENT_INCOME_CATEGORIES[base] or row["category"], amount or None, None, main=True
        )
        if action != base:
            line(transfer, -amount, None)
        return lines
    if base == "RtrnCap":
        # Return of capital is cash out of the invested basis.
        line(transfer if action != base else None, amount, -amount, main=True)
        if action != base:
            line(transfer, -amount, Decimal(0))
        return lines
    if action == "StkSplit":
        # A split changes shares only: the main line, with no cash.
        line(None, None, None, main=True)
        return lines
    raise UnsupportedReportError(
        f"investment transactions: {action} on {row['transaction_date']} is not modelled"
    )


def _investment_transactions_table(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    """Build the account-then-date register listing with Quicken's total row."""
    # ponytail: transfer and subcategory settings are not decoded for this type and
    # are not checked; only one saved sample is known.
    if not component.status_filter_all:
        raise UnsupportedReportError(f"{component.name!r}: status filters are not implemented")
    if any(component.filter_group(index).values for index in range(16) if index != 6):
        raise UnsupportedReportError(f"{component.name!r}: only account filters are implemented")
    start, end = _type4_date_bounds(connection, component)
    account_filter = _report_account_filter(connection, component, strict=True)
    connection.row_factory = sqlite3.Row
    try:
        # Register rows with no investment action are Quicken's "Cash" action.
        entries = connection.execute(
            """
            SELECT a.name AS account, a.qdb_handle AS handle, t.transaction_date,
                   COALESCE(it.transaction_type, 'Cash') AS action,
                   s.name AS security, s.symbol, t.category, t.memo, it.price, it.shares,
                   t.commission, COALESCE(it.transaction_amount, t.amount) AS amount,
                   it.cash_basis_leg AS basis_leg, it.cash_remainder_leg AS remainder_leg,
                   it.cash_transfer_leg AS transfer_leg,
                   COALESCE(t.transfer_account, x.name) AS transfer_account
            FROM transactions AS t
            JOIN accounts AS a ON a.id = t.account_id
            LEFT JOIN investment_transactions AS it ON it.transaction_id = t.id
            LEFT JOIN securities AS s ON s.id = it.security_id
            LEFT JOIN accounts AS x ON x.id = it.transfer_account_id
            WHERE a.account_type = 'Investing' AND t.transaction_date BETWEEN ? AND ?
            ORDER BY a.name, t.transaction_date, t.id
            """,
            (start, end),
        ).fetchall()
    finally:
        connection.row_factory = None
    rows: list[tuple[object, ...]] = []
    for entry in entries:
        if account_filter.matches(entry["account"], entry["handle"]):
            rows.extend(_investment_transaction_rows(entry["account"], entry))
    totals = [sum((row[i] or Decimal(0) for row in rows), Decimal(0)) for i in (9, 10, 11, 12)]
    opening = date.fromordinal(date.fromisoformat(start).toordinal() - 1).isoformat()
    return ReportTable(
        INVESTMENT_TRANSACTION_COLUMNS,
        (
            _investment_balance_row(connection, account_filter, opening),
            *rows,
            (f"TOTAL {start} - {end}", *(None,) * 8, *totals),
            _investment_balance_row(connection, account_filter, end),
        ),
    )


def _investment_balance_row(
    connection: sqlite3.Connection, account_filter: EntityFilter, day: str
) -> tuple[object, ...]:
    """Cash and market value of the selected investment accounts at the end of a day."""
    # ponytail: Quicken's BALANCE rows differ from the export's cash and market value;
    # Quicken's rule for them is not known yet.
    cash = invested = Decimal(0)
    for name, handle, account_cash, account_value in connection.execute(
        """
        SELECT a.name, a.qdb_handle, p.cash_balance, p.investment_value
        FROM investment_account_balance_periods AS p
        JOIN accounts AS a ON a.id = p.account_id
        WHERE p.balance_date <= ? AND (p.next_balance_date IS NULL OR p.next_balance_date > ?)
        """,
        (day, day),
    ):
        if account_filter.matches(name, handle):
            cash += _decimal(account_cash)
            invested += _decimal(account_value)
    return (f"BALANCE {day}", *(None,) * 8, Decimal(0), cash, invested, cash + invested)


class InvestmentTransactionsRenderer:
    """Render report type 9 as Quicken's investment register listing."""

    report_type = 9

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the listing and return its row count, total and balances included."""
        return _write_report_table(
            _investment_transactions_table(connection, component),
            destination,
            output_format,
            component.name,
        )


PERFORMANCE_COLUMNS = ("Account", "Investments", "Returns", "Avg. Annual Return")


def _account_value(connection: sqlite3.Connection, account_id: int, day: str) -> Decimal:
    """Cash plus shares x price at the end of a day, rounded once; zero before the first row."""
    row = connection.execute(
        "SELECT cash_balance FROM investment_account_balance_periods WHERE account_id = ?"
        " AND balance_date <= ? AND (next_balance_date IS NULL OR ? < next_balance_date)",
        (account_id, day, day),
    ).fetchone()
    if row is None:
        return Decimal(0)
    value = _decimal(row[0])
    for shares, price, market_value in connection.execute(
        "SELECT shares, price, market_value FROM investment_position_balance_periods"
        " WHERE account_id = ? AND balance_date <= ? AND (next_balance_date IS NULL"
        " OR ? < next_balance_date)",
        (account_id, day, day),
    ):
        value += _decimal(shares) * _decimal(price) if price else _decimal(market_value)
    return _money(value)


def _performance_flows(
    connection: sqlite3.Connection, account_id: int, start: str, end: str
) -> list[tuple[str, Decimal]]:
    """(date, amount into the account) for every external flow in the range."""
    out: list[tuple[str, Decimal]] = []
    # Every cash transfer leg except the share rows below, which carry a cost basis
    # rather than money. Income, fees, buys, sells and reinvestments stay inside the
    # account value: an income row paid out to another account contributes only its
    # transfer leg.
    for day, amount in connection.execute(
        "SELECT transaction_date, cash_transfer_leg FROM investment_transactions"
        " WHERE account_id = ? AND transaction_type NOT IN ('Added', 'Removed')"
        " AND cash_transfer_leg IS NOT NULL AND transaction_date BETWEEN ? AND ?",
        (account_id, start, end),
    ):
        out.append((day, _decimal(amount)))
    # Register cash rows with no security and no investment row.
    for day, amount in connection.execute(
        "SELECT t.transaction_date, t.amount FROM transactions t WHERE t.account_id = ?"
        " AND t.security_id IS NULL AND t.transaction_date BETWEEN ? AND ?"
        " AND NOT EXISTS (SELECT 1 FROM investment_transactions i WHERE i.transaction_id = t.id)",
        (account_id, start, end),
    ):
        out.append((day, _decimal(amount)))
    # Share transfers at the latest close on or before the transfer date: every Added
    # row, and Removed rows flagged as transfers or with an exact Added partner in
    # another account on the same date.
    for day, action, security_id, shares in connection.execute(
        "SELECT i.transaction_date, i.transaction_type, i.security_id, i.shares"
        " FROM investment_transactions i WHERE i.account_id = ? AND i.security_id IS NOT NULL"
        " AND i.transaction_date BETWEEN ? AND ? AND (i.transaction_type = 'Added'"
        " OR (i.transaction_type = 'Removed' AND (i.is_shares_transfer_out = 1 OR EXISTS ("
        "   SELECT 1 FROM investment_transactions a WHERE a.transaction_type = 'Added'"
        "   AND a.security_id = i.security_id AND a.transaction_date = i.transaction_date"
        "   AND a.account_id <> i.account_id AND ABS(a.shares + i.shares) < 0.001))))",
        (account_id, start, end),
    ):
        price = connection.execute(
            "SELECT price FROM security_prices WHERE security_id = ? AND price_date <= ?"
            " ORDER BY price_date DESC LIMIT 1",
            (security_id, day),
        ).fetchone()
        if price is None:
            raise UnsupportedReportError(
                f"investment performance: no price for security {security_id} on or before {day}"
            )
        sign = 1 if action == "Added" else -1
        # Quicken cuts each transferred position to the cent rather than rounding it.
        value = sign * abs(_decimal(shares)) * _decimal(price[0])
        out.append((day, value.quantize(_CENT, rounding=ROUND_DOWN)))
    return out


def _annual_rate(events: list[tuple[date, float]]) -> float | None:
    """Rate where the events (investor sign: deposits negative) have zero value, 365-day year."""
    first = min(day for day, _ in events)

    def npv(rate: float) -> float:
        return sum(amount / (1 + rate) ** ((day - first).days / 365.0) for day, amount in events)

    low, high = -0.9999, 100.0
    if npv(low) * npv(high) > 0:
        return None
    for _ in range(300):
        mid = (low + high) / 2
        low, high = (low, mid) if npv(low) * npv(mid) <= 0 else (mid, high)
    return (low + high) / 2


def _performance_row(
    label: str, investments: Decimal, returns: Decimal, events: list[tuple[date, float]]
) -> tuple[object, ...]:
    rate = _annual_rate(events)
    percent = None if rate is None else _money(Decimal(rate * 100))
    return (label, _money(investments), _money(returns), percent)


def _performance_table(
    connection: sqlite3.Connection, component: QdbReportDefinition
) -> ReportTable:
    """Build Quicken's Investment Performance table: a row per account, then Overall Total."""
    if any(component.filter_group(index).values for index in range(16) if index != 6):
        raise UnsupportedReportError(f"{component.name!r}: only account filters are implemented")
    start, end = _type4_date_bounds(connection, component)
    account_filter = _report_account_filter(connection, component, strict=True)
    opening = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    rows: list[tuple[object, ...]] = []
    total_in = total_out = Decimal(0)
    total_events: list[tuple[date, float]] = []
    for account_id, name, handle in connection.execute(
        "SELECT id, name, qdb_handle FROM accounts WHERE account_type = 'Investing' ORDER BY name"
    ).fetchall():
        if not account_filter.matches(name, handle):
            continue
        begin, finish = (_account_value(connection, account_id, day) for day in (opening, end))
        flows = _performance_flows(connection, account_id, start, end)
        if not (begin or finish or flows):
            continue
        events = [(date.fromisoformat(opening), -float(begin))]
        events += [(date.fromisoformat(day), -float(amount)) for day, amount in flows]
        events.append((date.fromisoformat(end), float(finish)))
        investments = begin + sum((a for _, a in flows if a > 0), Decimal(0))
        returns = finish - sum((a for _, a in flows if a < 0), Decimal(0))
        rows.append(_performance_row(name, investments, returns, events))
        total_in += investments
        total_out += returns
        total_events += events
    if rows:
        rows.append(_performance_row("Overall Total", total_in, total_out, total_events))
    return ReportTable(PERFORMANCE_COLUMNS, tuple(rows))


class InvestmentPerformanceRenderer:
    """Render report type 22 as Quicken's Investment Performance table by account."""

    report_type = 22

    def write(
        self,
        connection: sqlite3.Connection,
        component: QdbReportDefinition,
        destination: str | Path,
        output_format: str = "tsv",
    ) -> int:
        """Render the per-account rows and Overall Total and return the row count."""
        return _write_report_table(
            _performance_table(connection, component), destination, output_format, component.name
        )


REPORT_RENDERERS: dict[int, ReportRenderer] = {
    1: BalanceRenderer(1),
    2: BalanceRenderer(2),
    4: TransactionDetailRenderer(),
    7: ItemizedCategoryRenderer(),
    9: InvestmentTransactionsRenderer(),
    11: CapitalGainsRenderer(),
    13: CashFlowRenderer(13),
    14: ExpenseSummaryRenderer(),
    20: BudgetRenderer(),
    22: InvestmentPerformanceRenderer(),
    29: CashFlowRenderer(29),
    32: SpendingRenderer(),
    47: ItemizedPayeeRenderer(),
    55: ItemizedTagRenderer(),
}


def get_report_renderer(report_type: int, report_name: str | None = None) -> ReportRenderer:
    """Return the registered renderer or fail with a report-type explanation."""
    renderer = REPORT_RENDERERS.get(report_type)
    if renderer is not None:
        return renderer
    name = f" ({report_type_name(report_type)})" if report_type else ""
    report_label = f" for {report_name!r}" if report_name else ""
    registered = ", ".join(str(value) for value in sorted(REPORT_RENDERERS))
    raise UnsupportedReportError(
        f"no renderer registered for report type {report_type}{name}{report_label}; "
        f"registered report types: {registered or 'none'}"
    )


def supported_report_types() -> tuple[int, ...]:
    """Return report types with an implemented renderer, in numeric order."""
    return tuple(sorted(REPORT_RENDERERS))


__all__ = [
    "GROCERY_REPORT_NAME",
    "OUTPUT_FORMATS",
    "REPORT_RENDERERS",
    "REPORT_TYPE_RULES",
    "UNCLEARED_REPORT_NAME",
    "BalanceRenderer",
    "CapitalGainsRenderer",
    "BudgetRenderer",
    "CashFlowRenderer",
    "EntityFilter",
    "ExpenseSummaryRenderer",
    "ItemizedCategoryRenderer",
    "ItemizedPayeeRenderer",
    "ItemizedTagRenderer",
    "InvestmentPerformanceRenderer",
    "InvestmentTransactionsRenderer",
    "ReportRenderer",
    "ReportTable",
    "ReproducedTransactionRow",
    "SpendingRenderer",
    "TransactionDetailRenderer",
    "TransactionReportSpec",
    "UnsupportedReportError",
    "compile_type4_report",
    "get_report_renderer",
    "reproduce_grocery_expenses",
    "reproduce_saved_report",
    "reproduce_type4_transactions",
    "reproduce_uncleared_transactions",
    "supported_report_types",
    "xlsx_sheet_name",
    "write_grocery_expenses_tsv",
    "write_uncleared_transactions_tsv",
]
