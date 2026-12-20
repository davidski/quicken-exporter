#!/usr/bin/env python3
"""Money-weighted return of one investment account, as Quicken reports it.

It reproduces the Investment Performance report. Read-only, standard library only.

usage: account_return.py DB ACCOUNT_NAME START END [--flows]

START and END are the report's date range, inclusive (ISO dates).

- Begin value: the account's total value (cash and securities) at the end of
  the day before START. End value: the total value at the end of END.
- External flows: cash transfer legs (XIn, XOut, BoughtX, SoldX, ContribX,
  WithdrwX), register cash rows with no security and no investment row, and
  share transfers (every Added row, and Removed rows flagged as transfers or
  with an exact Added partner in another account on the same date) valued at
  shares x the latest close on or before the transfer date.
- Income, fees, buys, sells and reinvestments stay inside the account value.
- IRR on a 365-day year.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import date, timedelta
from decimal import Decimal

TRANSFER_TYPES = ("XIn", "XOut", "BoughtX", "SoldX", "ContribX", "WithdrwX")


def value_at(connection: sqlite3.Connection, account_id: int, day: str) -> Decimal:
    """Total account value, cash included, at the end of the day."""
    row = connection.execute(
        "SELECT total_value FROM investment_account_balance_periods WHERE account_id = ?"
        " AND balance_date <= ? AND (next_balance_date IS NULL OR ? < next_balance_date)",
        (account_id, day, day),
    ).fetchone()
    if row is None:
        raise SystemExit(f"no balance for account {account_id} on {day}")
    return Decimal(row[0])


def flows(connection: sqlite3.Connection, account_id: int, start: str, end: str) -> list:
    """(date, label, amount into the account) for every external flow."""
    out = []
    marks = ",".join("?" * len(TRANSFER_TYPES))
    for day, kind, amount in connection.execute(
        "SELECT transaction_date, transaction_type, cash_transfer_leg FROM investment_transactions"
        f" WHERE account_id = ? AND transaction_type IN ({marks})"
        " AND cash_transfer_leg IS NOT NULL AND transaction_date BETWEEN ? AND ?",
        (account_id, *TRANSFER_TYPES, start, end),
    ):
        out.append((day, kind, Decimal(amount)))
    for day, amount in connection.execute(
        "SELECT t.transaction_date, t.amount FROM transactions t WHERE t.account_id = ?"
        " AND t.security_id IS NULL AND t.transaction_date BETWEEN ? AND ?"
        " AND NOT EXISTS (SELECT 1 FROM investment_transactions i WHERE i.transaction_id = t.id)",
        (account_id, start, end),
    ):
        out.append((day, "register", Decimal(amount)))
    for day, kind, security_id, shares in connection.execute(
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
            raise SystemExit(f"no price for security {security_id} on or before {day}")
        sign = 1 if kind == "Added" else -1
        out.append((day, kind, sign * abs(Decimal(shares)) * Decimal(price[0])))
    return sorted(out)


def irr(events: list[tuple[date, float]]) -> float | None:
    """Rate where the events (investor sign: deposits negative) have zero value."""
    first = min(day for day, _ in events)

    def npv(rate: float) -> float:
        return sum(a / (1 + rate) ** ((d - first).days / 365.0) for d, a in events)

    low, high = -0.9999, 100.0
    if npv(low) * npv(high) > 0:
        return None
    for _ in range(300):
        mid = (low + high) / 2
        low, high = (low, mid) if npv(low) * npv(mid) <= 0 else (mid, high)
    return (low + high) / 2


def account_return(connection: sqlite3.Connection, account_id: int, start: str, end: str) -> dict:
    """Begin and end values, Investments, Returns, flows and IRR for the range."""
    day0 = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    begin, finish = value_at(connection, account_id, day0), value_at(connection, account_id, end)
    found = flows(connection, account_id, start, end)
    events = [(date.fromisoformat(day0), -float(begin))]
    events += [(date.fromisoformat(d), -float(a)) for d, _, a in found]
    events.append((date.fromisoformat(end), float(finish)))
    return {
        "begin": begin,
        "investments": begin + sum((a for *_, a in found if a > 0), Decimal(0)),
        "returns": finish - sum((a for *_, a in found if a < 0), Decimal(0)),
        "end": finish,
        "irr": irr(events),
        "flows": found,
    }


def main(argv: list[str]) -> None:
    """Print the return of the named account for the range."""
    database, name, start, end = argv[:4]
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    row = connection.execute("SELECT id FROM accounts WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise SystemExit(f"no account named {name!r}")
    result = account_return(connection, row[0], start, end)
    rate = "no rate" if result["irr"] is None else f"{result['irr'] * 100:.2f}%"
    print(
        f"begin {result['begin']:,.2f}  end {result['end']:,.2f}  investments"
        f" {result['investments']:,.2f}  returns {result['returns']:,.2f}  IRR {rate}"
    )
    if "--flows" in argv:
        for day, label, amount in result["flows"]:
            print(f"  {day}  {label:9} {amount:>14,.2f}")


if __name__ == "__main__":
    main(sys.argv[1:])
