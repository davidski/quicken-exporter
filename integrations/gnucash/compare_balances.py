#!/usr/bin/env python3
"""Check a GnuCash book from quicken_to_gnucash.py against the export it came from.

Usage: compare_balances.py quicken.sqlite book.gnucash

Adds up every account's split quantities in the book and compares them with the export: each
account's balance (an investment account's own balance is its cash) and each holding's share
count. It reads the book's SQLite tables directly, not through GnuCash. Prints one line per
difference and exits 1 if there is any. Also prints the balance of Imbalance-USD and how many
transactions touch it: what the converter could not place, which the balances alone can hide.
"""

import sqlite3
import sys
from collections import defaultdict
from fractions import Fraction


def from_book(book):
    """Return ({account name: balance}, {(investment name, security name): shares})."""
    accounts = {
        r[0]: r[1:]
        for r in book.execute(
            "select guid, name, account_type, parent_guid, commodity_guid from accounts"
        )
    }
    security = dict(book.execute("select guid, fullname from commodities"))
    bal = defaultdict(Fraction)
    for guid, n, d in book.execute("select account_guid, quantity_num, quantity_denom from splits"):
        bal[guid] += Fraction(n, d)
    root = {g for g, (_, typ, _, _) in accounts.items() if typ == "ROOT"}
    groups = {
        g
        for g, (name, _, parent, _) in accounts.items()
        if parent in root and name in ("Assets", "Liabilities")
    }
    names, holdings = {}, {}
    for guid, (name, typ, parent, commodity) in accounts.items():
        if typ in ("STOCK", "MUTUAL"):
            key = accounts[parent][0], security[commodity]
            holdings[key] = holdings.get(key, Fraction(0)) + bal[guid]
        elif parent in groups:
            names[name] = bal[guid]
    return names, holdings


def from_db(db):
    """Return the export's ({account name: balance}, {(investment name, security name): shares})."""
    names, holdings = {}, {}
    for aid, name, typ in db.execute("select id, name, account_type from accounts"):
        if typ != "Investing":
            (cents,) = db.execute(
                "select coalesce(sum(amount_cents), 0) from transactions where account_id = ?",
                (aid,),
            ).fetchone()
            names[name] = Fraction(cents, 100)
            continue
        row = db.execute(
            "select cash_balance from investment_account_balance_periods "
            "where account_id = ? and next_balance_date is null",
            (aid,),
        ).fetchone()
        names[name] = Fraction(row[0] if row else "0")
        for sec, shares in db.execute(
            "select s.name, p.shares from investment_position_balance_periods p "
            "join securities s on s.id = p.security_id "
            "where p.account_id = ? and p.next_balance_date is null",
            (aid,),
        ):
            holdings[name, sec] = holdings.get((name, sec), Fraction(0)) + Fraction(shares)
    return names, holdings


def imbalance(book):
    """Return Imbalance-USD's balance and the number of transactions with a split in it."""
    splits = book.execute(
        "select s.tx_guid, s.quantity_num, s.quantity_denom from splits s"
        " join accounts a on a.guid = s.account_guid where a.name = 'Imbalance-USD'"
    ).fetchall()
    return sum((Fraction(n, d) for _, n, d in splits), Fraction(0)), len({g for g, _, _ in splits})


def compare(db, book):
    """Return a list of differences between the book's balances and the export's."""
    (bn, bh), (dn, dh) = from_book(book), from_db(db)
    out = []
    for label, a, b in (("balance", bn, dn), ("shares", bh, dh)):
        for k in sorted(set(a) | set(b), key=str):
            if a.get(k, 0) != b.get(k, 0):
                out.append(
                    f"{label} {k}: book {float(a.get(k, 0)):.8g}, export {float(b.get(k, 0)):.8g}"
                )
    return out


def main():
    """Run the comparison from the command line."""
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    book = sqlite3.connect(f"file:{sys.argv[2]}?mode=ro", uri=True)
    diffs = compare(db, book)
    print("\n".join(diffs))
    print(f"{len(diffs)} difference(s)")
    balance, count = imbalance(book)
    print(f"Imbalance-USD: {float(balance):.2f} in {count} transaction(s)")
    sys.exit(1 if diffs else 0)


if __name__ == "__main__":
    main()
