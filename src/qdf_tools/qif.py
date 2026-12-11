"""In-memory transaction records shared by the native extraction and the SQLite writer.

The class names keep their historical QIF prefix; they no longer describe a file format.
"""

from __future__ import annotations

import datetime as dt
import decimal
from dataclasses import dataclass, field


@dataclass
class QifSplit:
    """Represent one category or transfer split within a transaction."""

    category: str | None = None
    memo: str | None = None
    amount: decimal.Decimal | None = None
    tag: str | None = None
    raw: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class QifTransaction:
    """Represent a normalized transaction and its preserved raw fields."""

    account: str | None = None
    account_type: str | None = None
    section: str = "Bank"
    date: dt.date | None = None
    amount: decimal.Decimal | None = None
    payee: str | None = None
    downloaded_payee: str | None = None
    payee_source: str | None = None
    memo: str | None = None
    number: str | None = None
    fit_id: str | None = None
    security: str | None = None
    price: decimal.Decimal | None = None
    quantity: decimal.Decimal | None = None
    commission: decimal.Decimal | None = None
    category: str | None = None
    tag: str | None = None
    cleared: str | None = None
    address: list[str] = field(default_factory=list)
    splits: list[QifSplit] = field(default_factory=list)
    raw: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class QifCategory:
    """Represent a category catalog entry."""

    name: str
    description: str | None = None
