#!/usr/bin/env python3
"""Check a KMyMoney file from quicken_to_monize.py against the export it came from.

Usage: compare_balances.py quicken.sqlite out.xml|out.kmy

Sums every account's splits the way KMyMoney does (a stock split multiplies the holding) and
compares them with the export: each account's balance, each brokerage account's cash, and each
holding's share count. It checks the file, not Monize: to check Monize after an import, compare
Monize's balances with this output. Prints one line per difference and exits 1 if there is any.
"""

import gzip
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from fractions import Fraction


def from_file(xml_bytes):
    """Return ({account name: balance}, {(investment name, security name): shares})."""
    if xml_bytes[:2] == b"\x1f\x8b":
        xml_bytes = gzip.decompress(xml_bytes)
    root = ET.fromstring(xml_bytes)
    accounts = {a.get("id"): a for a in root.iterfind("ACCOUNTS/ACCOUNT")}
    journal = []
    for t in root.iterfind("TRANSACTIONS/TRANSACTION"):
        splits = t.findall("SPLITS/SPLIT")
        journal += [
            (t.get("postdate"), t.get("id"), n, s, len(splits)) for n, s in enumerate(splits)
        ]
    journal.sort(key=lambda j: j[:3])
    bal = defaultdict(Fraction)
    for _, _, _, s, count in journal:
        shares = Fraction(s.get("shares"))
        if count == 1 and s.get("action") == "Split":
            bal[s.get("account")] *= shares
        else:
            bal[s.get("account")] += shares
    names, holdings = {}, {}
    for aid, a in accounts.items():
        if a.get("type") == "15":
            holdings[a.get("parentaccount"), a.get("name")] = bal[aid]
        elif not aid.startswith("AStd::") and a.get("type") not in ("12", "13", "16"):
            names[a.get("name")] = bal[aid]
    inv = {aid: a.get("name") for aid, a in accounts.items() if a.get("type") == "7"}
    return names, {(inv[k[0]], k[1]): v for k, v in holdings.items()}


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
        names[f"{name} (Brokerage)"] = Fraction(row[0] if row else "0")
        names[name] = Fraction(0)
        for sec, shares in db.execute(
            "select s.name, p.shares from investment_position_balance_periods p "
            "join securities s on s.id = p.security_id "
            "where p.account_id = ? and p.next_balance_date is null",
            (aid,),
        ):
            holdings[name, sec] = holdings.get((name, sec), Fraction(0)) + Fraction(shares)
    return names, holdings


def compare(db, xml_bytes):
    """Return a list of differences between the file's balances and the export's."""
    (fn, fh), (dn, dh) = from_file(xml_bytes), from_db(db)
    out = []
    for label, a, b in (("balance", fn, dn), ("shares", fh, dh)):
        for k in sorted(set(a) | set(b), key=str):
            if a.get(k, 0) != b.get(k, 0):
                out.append(
                    f"{label} {k}: file {float(a.get(k, 0)):.8g}, export {float(b.get(k, 0)):.8g}"
                )
    return out


def main():
    """Run the comparison from the command line."""
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    with open(sys.argv[2], "rb") as f:
        diffs = compare(db, f.read())
    print("\n".join(diffs))
    print(f"{len(diffs)} difference(s)")
    sys.exit(1 if diffs else 0)


if __name__ == "__main__":
    main()
