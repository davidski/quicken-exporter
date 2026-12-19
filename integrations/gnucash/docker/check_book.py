#!/usr/bin/env python3
"""Open a book in GnuCash itself and check its balances against the export.

Usage, inside the container that docker/run.sh starts: check_book.py quicken.sqlite book.gnucash

Opens the book read-only with GnuCash's Python bindings, which fails on a book GnuCash cannot
load, and checks that every transaction balances. Then compares GnuCash's own account
balances and share counts with the export (compare_balances.from_db) and with what
compare_balances.py reads from the book's tables. Exits 1 on any difference. Also prints
Imbalance-USD's balance and how many transactions touch it, as GnuCash sees them.
"""

import sqlite3
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_balances  # noqa: E402
from gnucash import Session, SessionOpenMode  # noqa: E402
from gnucash.gnucash_core_c import ACCT_TYPE_MUTUAL, ACCT_TYPE_STOCK  # noqa: E402


def frac(n):
    """Return a GncNumeric as a Fraction."""
    return Fraction(n.num(), n.denom())


def from_gnucash(path):
    """Return what GnuCash sees in the book.

    That is ({name: balance}, {(investment, security): shares}, {txn: date}, unbalanced,
    (Imbalance-USD balance, its transaction count)).
    """
    session = Session(f"sqlite3://{path}", SessionOpenMode.SESSION_READ_ONLY)
    try:
        root = session.book.get_root_account()
        names, holdings, txns, unbalanced = {}, {}, {}, set()
        imbalance = Fraction(0), 0
        for a in root.get_descendants():
            parent = a.get_parent()
            if a.GetType() in (ACCT_TYPE_STOCK, ACCT_TYPE_MUTUAL):
                key = parent.GetName(), a.GetCommodity().get_fullname()
                holdings[key] = holdings.get(key, Fraction(0)) + frac(a.GetBalance())
            elif parent.GetName() in ("Assets", "Liabilities") and parent.get_parent().is_root():
                names[a.GetName()] = frac(a.GetBalance())
            elif a.GetName() == "Imbalance-USD" and parent.is_root():
                tx = {s.parent.GetGUID().to_string() for s in a.GetSplitList()}
                imbalance = frac(a.GetBalance()), len(tx)
            for s in a.GetSplitList():
                t = s.parent
                guid = t.GetGUID().to_string()
                txns[guid] = t.GetDate().date().isoformat()
                if not t.IsBalanced():
                    unbalanced.add(guid)
        return names, holdings, txns, unbalanced, imbalance
    finally:
        session.end()


def main():
    """Run the check."""
    export, path = sys.argv[1:3]
    names, holdings, txns, unbalanced, imbalance = from_gnucash(path)
    book = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    posted = {g: d[:10] for g, d in book.execute("select guid, post_date from transactions")}
    count = len(posted)
    db = sqlite3.connect(f"file:{export}?mode=ro", uri=True)
    problems = [f"unbalanced transaction {g}" for g in sorted(unbalanced)]
    if txns != posted:
        problems.append("GnuCash's transactions or posting dates differ from the book's tables")
    for source, (bn, bh) in (
        ("export", compare_balances.from_db(db)),
        ("book tables", compare_balances.from_book(book)),
    ):
        for label, a, b in (("balance", names, bn), ("shares", holdings, bh)):
            for k in sorted(set(a) | set(b), key=str):
                if a.get(k, 0) != b.get(k, 0):
                    problems.append(
                        f"{label} {k}: GnuCash {float(a.get(k, 0)):.8g}, "
                        f"{source} {float(b.get(k, 0)):.8g}"
                    )
    print(
        f"GnuCash opened the book: {len(names)} accounts, {len(holdings)} holdings, {count} transactions"
    )
    for k, v in sorted(names.items()):
        print(f"  {k}: {float(v):.2f}")
    for k, v in sorted(holdings.items()):
        print(f"  {k[0]} / {k[1]}: {float(v):.8g} shares")
    if imbalance != compare_balances.imbalance(book):
        problems.append("GnuCash's Imbalance-USD differs from the book's tables")
    print(f"Imbalance-USD: {float(imbalance[0]):.2f} in {imbalance[1]} transaction(s)")
    print("\n".join(problems))
    print(f"{len(problems)} problem(s)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
