#!/usr/bin/env python3
"""Project a Quicken loan's amortization from a read-only SQLite extract.

Starts from the loan account's register balance on the as-of date, the rate
and payment in effect then, and the loan's compounding. Prints remaining
interest, payoff date and, with --extra, the effect of extra principal.
Projections are this script's own, not Quicken's figures.

    loan_schedule.py DB "Mortgage" [--as-of 2026-12-22] [--extra 200]
        [--value-account "House"] [--schedule]
"""

from __future__ import annotations

import argparse
import datetime as dt
import sqlite3
import sys
from pathlib import Path

PERIODS_PER_YEAR_FOR = {"monthly": 12, "semi-annually": 2, "daily": 365}


def period_rate(annual_percent: float, compounding: str, payments_per_year: int) -> float:
    """Effective interest rate per payment period."""
    r = annual_percent / 100
    n = PERIODS_PER_YEAR_FOR.get(compounding, payments_per_year)
    return (1 + r / n) ** (n / payments_per_year) - 1


def amortize(balance_cents: int, rate: float, payment_cents: int, extra_cents: int = 0):
    """Yield (period, interest, principal, balance) in cents until paid off."""
    period = 0
    while balance_cents > 0:
        period += 1
        interest = round(balance_cents * rate)
        principal = min(payment_cents + extra_cents - interest, balance_cents)
        if principal <= 0:
            raise ValueError("payment does not cover interest; loan never pays off")
        balance_cents -= principal
        yield period, interest, principal, balance_cents


def add_months(day: dt.date, months: int) -> dt.date:
    """Add calendar months, clamping to the month's last day."""
    y, m = divmod(day.month - 1 + months, 12)
    year, month = day.year + y, m + 1
    last = (dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(year, month, min(day.day, last))


def register_balance(con, account_id: int, as_of: str) -> int:
    """Sum an account's register rows up to the as-of date, in cents."""
    row = con.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions"
        " WHERE account_id = ? AND transaction_date <= date(?)",
        (account_id, as_of),
    ).fetchone()
    return row[0]


def load(con, account: str, as_of: str):
    """Read the loan's terms, rate row in effect and amount owed."""
    loan = con.execute(
        "SELECT l.id, l.account_id, l.compounding_period, l.payments_per_year"
        " FROM loans l JOIN accounts a ON a.id = l.account_id WHERE a.name = ?",
        (account,),
    ).fetchone()
    if not loan:
        sys.exit(f"no loan for account {account!r}")
    loan_id, account_id, compounding, ppy = loan
    # Latest rate row on or before as_of, else the earliest row.
    rate_row = con.execute(
        "SELECT rate_percent, payment_cents, effective_date FROM loan_rate_changes"
        " WHERE loan_id = ? ORDER BY effective_date <= date(?) DESC,"
        " CASE WHEN effective_date <= date(?) THEN effective_date END DESC,"
        " effective_date LIMIT 1",
        (loan_id, as_of, as_of),
    ).fetchone()
    if not rate_row:
        sys.exit("loan has no rate rows")
    next_date = con.execute(
        "SELECT next_date FROM scheduled_transactions WHERE loan_id = ? ORDER BY next_date LIMIT 1",
        (loan_id,),
    ).fetchone()
    owed = -register_balance(con, account_id, as_of)  # loans are negative
    return {
        "compounding": compounding,
        "ppy": ppy or 12,
        "rate_percent": rate_row[0],
        "payment_cents": rate_row[1],
        "rate_date": rate_row[2],
        "next_date": next_date[0] if next_date else None,
        "owed_cents": owed,
    }


def main(argv=None) -> None:
    """Print the projection for one loan."""
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("db", type=Path)
    p.add_argument("account", help="loan account name")
    p.add_argument("--as-of", default=dt.date.today().isoformat())
    p.add_argument("--extra", type=float, default=0, help="extra principal per payment")
    p.add_argument("--value-account", help="asset account for loan-to-value")
    p.add_argument("--schedule", action="store_true", help="print every period")
    a = p.parse_args(argv)

    con = sqlite3.connect(f"file:{a.db.resolve()}?mode=ro&immutable=1", uri=True)
    d = load(con, a.account, a.as_of)
    rate = period_rate(d["rate_percent"], d["compounding"], d["ppy"])
    start = dt.date.fromisoformat(d["next_date"] or a.as_of)

    def due(period: int) -> str:
        if d["ppy"] != 12:
            return f"period {period}"
        return add_months(start, period - 1 if d["next_date"] else period).isoformat()

    print(
        f"as of {a.as_of}: owed {d['owed_cents'] / 100:,.2f}, "
        f"rate {d['rate_percent']:g}% {d['compounding']} (from {d['rate_date']}), "
        f"payment {d['payment_cents'] / 100:,.2f} x {d['ppy']}/yr"
    )
    if a.value_account:
        acct = con.execute("SELECT id FROM accounts WHERE name = ?", (a.value_account,)).fetchone()
        if not acct:
            sys.exit(f"no account {a.value_account!r}")
        value = register_balance(con, acct[0], a.as_of)
        print(f"loan-to-value: {d['owed_cents'] / value:.1%} of {value / 100:,.2f}")

    for label, extra in [("as scheduled", 0), (f"extra {a.extra:,.2f}", round(a.extra * 100))]:
        if label != "as scheduled" and not extra:
            break
        rows = list(amortize(d["owed_cents"], rate, d["payment_cents"], extra))
        interest = sum(r[1] for r in rows)
        print(
            f"{label}: {len(rows)} payments, payoff {due(len(rows))}, "
            f"remaining interest {interest / 100:,.2f}"
        )
        if a.schedule:
            for period, i, pr, bal in rows:
                print(
                    f"  {due(period)}  interest {i / 100:>10,.2f}  "
                    f"principal {pr / 100:>10,.2f}  balance {bal / 100:>12,.2f}"
                )


if __name__ == "__main__":
    main()
