#!/usr/bin/env python3
"""Convert a quicken-exporter SQLite file into Sure's NDJSON import format.

Usage: quicken_to_sure.py quicken.sqlite out.ndjson [--budget NAME] [--start YYYY-MM-DD]

--budget picks the Quicken budget to import; default is the one with the latest month.
--start is the first date Sure gets as a dated entry (default: 29 years ago). Sure rejects
entries 30 or more years old. Earlier banking rows fold into each account's opening
balance the day before; earlier investment rows are moved to the start date.

Sure sign convention: entry amount > 0 is money out, < 0 is money in.
"""

import argparse
import calendar
import datetime
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from decimal import Decimal

LIABILITIES = {"CreditCard", "Loan"}
D = lambda v: Decimal(v or "0")  # noqa: E731

ACCOUNT_TYPES = {  # quicken account_type -> (Sure accountable_type, default subtype)
    "Banking": ("Depository", "checking"),
    "Cash": ("Depository", "checking"),
    "Credit Card": ("CreditCard", None),
    "Investing": ("Investment", "brokerage"),
    "Loan": ("Loan", None),
    "House": ("Property", None),
    "Vehicle": ("Vehicle", None),
    "Asset": ("OtherAsset", None),
}
SUBTYPES = {"Savings": "savings", "401(k)": "401k", "IRA": "ira", "Brokerage": "brokerage"}

# Investment action -> how it moves shares and cash. All amounts come from
# investment_amount (ia), whose sign is the cash effect in Quicken (+ = cash in).
TRADE_CASH = {"Bought", "BoughtX", "Sold", "SoldX", "ShtSell"}  # trade amount = -ia
REINVEST = {"ReinvDiv", "ReinvInt", "ReinvLg", "ReinvSh"}  # income in, then buy with it
NO_CASH_SHARES = {
    "Added",
    "Removed",
    "Grant",
    "Vest",
    "Exercise",
    "XIn",
    "XOut",
}  # shares only (XIn/XOut: if shares)
INCOME = {"Div", "IntInc", "CGLong", "CGShort", "RtrnCap", "MiscInc"}
VALUED = {
    "Property",
    "Vehicle",
    "OtherAsset",
}  # Sure values these from valuations, not transactions
CASH_MOVE = {"XIn", "XOut", "ContribX", "WithdrwX"}  # cash transfer, amount = -ia
X_LEG = {
    "BoughtX",
    "SoldX",
    "IntIncX",
    "DivX",
    "CGLongX",
    "CGShortX",
    "RtrnCapX",
    "MiscIncX",
}  # cash leaves/arrives via cash_transfer_leg


def default_start():
    """Return Jan 1 of the year 29 years ago, inside Sure's 30-year limit."""
    return f"{datetime.date.today().year - 29}-01-01"


def convert(db, budget_name, start):
    """Return (records, warnings) for a quicken-exporter SQLite connection."""
    opening_date = (datetime.date.fromisoformat(start) - datetime.timedelta(days=1)).isoformat()
    db.row_factory = sqlite3.Row
    q = lambda sql, *a: db.execute(sql, a).fetchall()  # noqa: E731
    out, warn = [], Counter()
    emit = lambda typ, data: out.append({"type": typ, "data": data})  # noqa: E731

    # Accounts. Opening balance 0: Quicken's opening-balance transactions carry it.
    # Banking rows before start fold into the opening balance (summed in Sure sign).
    accounts = q("select * from accounts")
    acct_type = {a["id"]: a["account_type"] for a in accounts}
    pre_start = defaultdict(Decimal)

    # Categories. Sure dedups by name and nests one level, so flatten depth 2 into
    # its top ancestor and qualify duplicate names with the parent name.
    cats = {c["id"]: c for c in q("select * from categories")}
    top = lambda c: c if c["parent_id"] is None else top(cats[c["parent_id"]])  # noqa: E731
    name_count = Counter(c["name"] for c in cats.values())
    cat_ids = set()
    for c in sorted(cats.values(), key=lambda c: c["depth"] or 0):
        name = c["name"]
        if c["parent_id"] is not None and (name_count[name] > 1 or c["depth"] == 2):
            name = f"{cats[c['parent_id']]['name']}: {name}"
        emit(
            "Category",
            {
                "id": f"c{c['id']}",
                "name": name,
                "parent_id": None
                if c["parent_id"] is None
                else f"c{top(cats[c['parent_id']])['id']}",
                "classification": "income"
                if "Income" in (top(c)["group_name"] or "")
                else "expense",
            },
        )
        cat_ids.add(c["id"])
    cat = lambda cid: f"c{cid}" if cid in cat_ids else None  # noqa: E731

    tag_ids = {t["id"] for t in q("select id from tags")}
    for t in q("select id, name from tags"):
        emit("Tag", {"id": f"g{t['id']}", "name": t["name"]})
    tags = lambda tid: [f"g{tid}"] if tid in tag_ids else []  # noqa: E731

    merchants = {}
    for (p,) in q(
        "select distinct payee from transactions where payee is not null and payee != ''"
    ):
        merchants[p] = f"m{len(merchants)}"
        emit("Merchant", {"id": merchants[p], "name": p})

    splits = defaultdict(list)
    for s in q("select * from transaction_splits order by transaction_id, line_number"):
        splits[s["transaction_id"]].append(s)

    # Emitted transaction or split line id -> (account, Sure amount, date, its record), and the
    # account each one names as its transfer account (None: names none).
    legs, xacct = {}, {}
    cash_legs = set()  # the cash side of investment actions

    valued = {
        a["id"]
        for a in accounts
        if ACCOUNT_TYPES.get(a["account_type"], ("OtherAsset",))[0] in VALUED
    }
    value_by_date = defaultdict(lambda: defaultdict(Decimal))

    def txn(tid, account_id, date, amount, name, **kw):
        if account_id in valued:
            value_by_date[account_id][max(date, start)] -= amount
            return
        if date < start:
            if acct_type[account_id] != "Investing":
                pre_start[account_id] += amount
                return
            date = start
        data = {
            "id": tid,
            "account_id": f"a{account_id}",
            "date": date,
            "amount": str(amount),
            "currency": "USD",
            "name": name or "(no payee)",
            **kw,
        }
        legs[tid] = (account_id, amount, date, data)
        for line in kw.get("split_lines", []):
            legs[line["id"]] = (account_id, D(line["amount"]), date, line)
        emit("Transaction", data)

    # Banking-style rows: everything not described by investment_transactions.
    inv_linked = {
        r[0]
        for r in q(
            "select transaction_id from investment_transactions where transaction_id is not null"
        )
    }
    tx = {t["id"]: t for t in q("select * from transactions order by id")}
    for t in tx.values():
        if t["id"] in inv_linked:
            continue
        amount = -D(t["amount"])
        lines = splits.get(t["id"], [])
        extra = {}
        if lines:
            if sum(D(s["amount"]) for s in lines) != D(t["amount"]):
                warn["split total != transaction amount (splits dropped)"] += 1
            else:
                extra["split_lines"] = [
                    {
                        "id": f"s{s['id']}",
                        "name": s["memo"]
                        or t["payee"]
                        or s["category"]
                        or s["transfer_account"]
                        or "Split",
                        "amount": str(-D(s["amount"])),
                        "category_id": cat(s["category_id"]),
                        "tag_ids": tags(s["tag_id"]),
                    }
                    for s in lines
                ]
                for s in lines:
                    xacct[f"s{s['id']}"] = s["transfer_account_id"]
        xacct[f"t{t['id']}"] = t["transfer_account_id"]
        txn(
            f"t{t['id']}",
            t["account_id"],
            t["transaction_date"],
            amount,
            t["payee"] or t["memo"],
            notes=t["memo"],
            category_id=None if lines else cat(t["category_id"]),
            merchant_id=merchants.get(t["payee"]),
            tag_ids=tags(t["tag_id"]),
            **extra,
        )

    # Investment actions -> trades plus the cash transactions that keep cash right.
    sec = {s["id"]: s for s in q("select * from securities")}

    income_made = []

    def income_cat(i):  # investment income Quicken leaves uncategorized gets its own category
        if cat(i["category_id"]):
            return cat(i["category_id"])
        if not income_made:
            income_made.append(True)
            emit(
                "Category",
                {"id": "c-income", "name": "Investment Income", "classification": "income"},
            )
        return "c-income"

    ticker = lambda sid: (sec[sid]["symbol"] or f"Q{sid}").upper() if sid in sec else None  # noqa: E731
    for i in q(
        "select i.*, t.payee, t.memo, t.category_id from investment_transactions i "
        "left join transactions t on t.id = i.transaction_id order by i.id"
    ):
        kind, ia, shares = i["transaction_type"], D(i["investment_amount"]), D(i["shares"])
        if kind == "RtrnCap":
            ia = -ia
        acct, date, tid = i["account_id"], i["transaction_date"], i["transaction_id"]
        name = f"{kind} {sec[i['security_id']]['name']}" if i["security_id"] in sec else kind

        def trade(amount, lot_cost=None):
            # A buy or sale of 0 shares for cash changes cost basis only: Sure keeps it as a
            # 0-share trade, as it does cash-only investment events.
            if not ticker(i["security_id"]) or shares == 0 and not (kind in TRADE_CASH and amount):
                if amount:
                    txn(f"r{i['id']}", acct, date, amount, name, notes=i["memo"])
                else:
                    warn[f"{kind} without shares or cash skipped"] += 1
                return
            data = {
                "id": f"r{i['id']}",
                "account_id": f"a{acct}",
                "date": max(date, start),
                "qty": str(shares),
                "price": str(D(i["price"])),
                "amount": str(amount),
                "currency": "USD",
                "ticker": ticker(i["security_id"]),
                "security_id": f"q{i['security_id']}",
                "security_name": sec[i["security_id"]]["name"],
            }
            if lot_cost is not None and shares > 0:
                data["lot_total_cost"] = str(lot_cost)
            emit("Trade", data)

        if kind in TRADE_CASH:
            trade(-ia)
        elif kind in REINVEST:  # a money fund can reinvest under a cent: shares for $0.00
            if ia:
                txn(f"i{i['id']}", acct, date, -ia, name, category_id=income_cat(i))
            trade(ia)
        elif kind in NO_CASH_SHARES and shares != 0:
            trade(Decimal(0), lot_cost=abs(ia) if kind == "Added" else None)
        elif kind in INCOME or kind in X_LEG and kind not in TRADE_CASH:
            txn(f"i{i['id']}", acct, date, -ia, name, category_id=income_cat(i))
            if shares:  # income paid in shares as well as cash
                trade(Decimal(0))
        elif kind in CASH_MOVE:
            xacct[f"t{tid}"] = tx[tid]["transfer_account_id"]
            cash_legs.add(f"t{tid}")
            txn(f"t{tid}", acct, date, -ia, i["payee"] or name, notes=i["memo"])
        elif kind == "StkSplit":
            same = [
                sid for sid in sec if ticker(sid) == ticker(i["security_id"])
            ]  # Sure merges by ticker
            held = (
                db.execute(
                    f"select sum(cast(shares as real)) from investment_transactions where account_id = ? "
                    f"and security_id in ({','.join('?' * len(same))}) and transaction_type != 'StkSplit' "
                    "and (transaction_date < ? or (transaction_date = ? and id < ?))",
                    (acct, *same, date, date, i["id"]),
                ).fetchone()[0]
                or 0
            )
            shares = Decimal(str(round(held, 8))) * (
                D(i["shares"]) - 1
            )  # shares column holds the ratio
            trade(Decimal(0))
        else:
            warn[f"{kind} not representable in Sure (skipped)"] += 1
        if kind in X_LEG:  # the matching cash transfer to/from another account
            leg = D(i["cash_transfer_leg"])
            if leg:
                xacct[f"t{tid}"] = tx[tid]["transfer_account_id"]
                cash_legs.add(f"t{tid}")
                txn(f"t{tid}", acct, date, -leg, i["payee"] or name, notes=i["memo"])

    # Transfers. Sure links two transactions in different accounts, with exactly opposite
    # amounts, at most 30 days apart (a confirmed transfer).
    paired = set()

    def link(a, b, aid=None):
        """Link legs a and b, b in account aid if given; return whether Sure accepts it."""
        if a in paired or b in paired or a not in legs or b not in legs:
            return False
        (acct_a, amt_a, day_a, _), (acct_b, amt_b, day_b, _) = legs[a], legs[b]
        apart = datetime.date.fromisoformat(day_a) - datetime.date.fromisoformat(day_b)
        if acct_a == acct_b or amt_a + amt_b or not amt_a or abs(apart.days) > 30:
            return False
        if aid is not None and acct_b != aid:
            return False
        paired.update((a, b))
        out_id, in_id = (a, b) if amt_a > 0 else (b, a)
        emit(
            "Transfer",
            {
                "inflow_transaction_id": in_id,
                "outflow_transaction_id": out_id,
                "status": "confirmed",
            },
        )
        return True

    # Split lines first. The row in the other account points at the line, or back at the
    # split's parent, or (a plan deposit for a paycheck line) only names the split's account.
    back, loose = defaultdict(list), defaultdict(list)
    for t in tx.values():
        if t["transfer_transaction_id"] in splits:
            back[t["transfer_transaction_id"]].append(t)
        elif t["transfer_account_id"] is not None and t["transfer_transaction_id"] is None:
            loose[t["account_id"], t["transaction_date"]].append(t)
    for pid, ls in splits.items():
        if f"s{ls[0]['id']}" not in legs:
            continue  # the lines were not imported
        home, day = tx[pid]["account_id"], tx[pid]["transaction_date"]
        unlinked = lambda: [  # noqa: E731
            s
            for s in ls
            if s["transfer_account_id"] not in (None, home) and f"s{s['id']}" not in paired
        ]
        for s in unlinked():
            link(f"s{s['id']}", f"t{s['transfer_transaction_id']}", s["transfer_account_id"])
        for s in unlinked():
            for c in back[pid]:
                if c["transaction_date"] == day and link(
                    f"s{s['id']}", f"t{c['id']}", s["transfer_account_id"]
                ):
                    break
        for s in unlinked():
            for c in loose[s["transfer_account_id"], day]:
                if c["transfer_account_id"] == home and link(f"s{s['id']}", f"t{c['id']}"):
                    break
        # Quicken keeps one row for several lines to the same account (principal plus extra
        # principal to a loan), for their sum. Sure links one line to one row, so the lines
        # become one line.
        groups = defaultdict(list)
        for s in unlinked():
            groups[s["transfer_account_id"]].append(f"s{s['id']}")
        for aid, ids in groups.items():
            total = sum(legs[x][1] for x in ids)
            for c in back[pid]:
                x = f"t{c['id']}"
                if (
                    len(ids) > 1
                    and c["account_id"] == aid
                    and c["transaction_date"] == day
                    and x in legs
                    and x not in paired
                    and legs[x][1] == -total
                ):
                    first, parent = legs[ids[0]][3], legs[f"t{pid}"][3]
                    first["name"] = " + ".join(dict.fromkeys(legs[i][3]["name"] for i in ids))
                    first["amount"] = str(total)
                    legs[ids[0]] = (home, total, legs[ids[0]][2], first)
                    for i in ids[1:]:
                        parent["split_lines"].remove(legs.pop(i)[3])
                    link(ids[0], x)
                    break
    for t in tx.values():
        if t["transfer_transaction_id"] not in splits:
            link(f"t{t['id']}", f"t{t['transfer_transaction_id']}")

    # A leg Sure can't link keeps a transfer kind, as in Quicken, so it stays out of income
    # and spending: a transfer whose other side is not imported or differs in amount, a row
    # or split line to its own account (an opening balance), and cash an investment action
    # moves to or from no account (it came from outside the file). Sure has no account for
    # either, so this is the closest it gets to an opening balance or an untracked transfer.
    sure_type = {
        a["id"]: ACCOUNT_TYPES.get(a["account_type"], ("OtherAsset",))[0] for a in accounts
    }
    for x, other in xacct.items():
        if x in paired or x not in legs:
            continue
        acct, amount, _, data = legs[x]
        if data.get("split_lines"):
            continue  # its lines carry the transfers
        if other is None and x not in cash_legs:
            # No category and no transfer in Quicken either: Sure's own Uncategorized.
            if amount and not data["category_id"]:
                warn["uncategorized row or split line (left uncategorized)"] += 1
            continue
        data["kind"] = "funds_movement"
        if other is None:
            why = "cash move with no transfer account"
        elif other == acct:
            why = "row or split line to its own account (opening balance)"
        else:
            why = "transfer with no matching row in the other account"
            if amount > 0:  # the outflow's kind follows the destination, as Sure does
                dest = sure_type.get(other)
                data["kind"] = {"Loan": "loan_payment", "CreditCard": "cc_payment"}.get(dest) or (
                    "investment_contribution"
                    if dest == "Investment" and sure_type[acct] != "Investment"
                    else "funds_movement"
                )
        if amount:
            warn[f"{why} (unlinked, kind {data['kind']})"] += 1

    # Budgets: one named Quicken budget, monthly, leaf (non-rollup) budgeted lines.
    if budget_name is None:
        row = db.execute(
            "select budget_name from budget_lines order by year desc, month desc limit 1"
        ).fetchone()
        budget_name = row[0] if row else None
    months = defaultdict(list)
    for r in q(
        "select * from budget_lines where budget_name = ? and is_budgeted = 1 and is_parent_rollup = 0 "
        "and category_id is not null",
        budget_name,
    ):
        if r["category_id"] in cat_ids:
            months[(r["year"], r["month"])].append(r)
    for (y, m), rows in sorted(months.items()):
        bid = f"b{y}{m:02d}"
        end = f"{y}-{m:02d}-{calendar.monthrange(y, m)[1]}"
        spend = sum(-r["budget_amount_cents"] for r in rows if not r["is_income"]) / 100
        income = sum(r["budget_amount_cents"] for r in rows if r["is_income"]) / 100
        emit(
            "Budget",
            {
                "id": bid,
                "start_date": f"{y}-{m:02d}-01",
                "end_date": end,
                "currency": "USD",
                "budgeted_spending": str(spend),
                "expected_income": str(income),
            },
        )
        per_cat = defaultdict(int)  # a category can have a regular and an "everything else" line
        for r in rows:
            if not r["is_income"]:
                per_cat[r["category_id"]] -= r["budget_amount_cents"]
        for cid, cents in per_cat.items():
            emit(
                "BudgetCategory",
                {
                    "id": f"{bid}-{cid}",
                    "budget_id": bid,
                    "currency": "USD",
                    "category_id": f"c{cid}",
                    "budgeted_spending": str(cents / 100),
                },
            )
    for aid, by_date in value_by_date.items():
        running = Decimal(0)
        for date in sorted(by_date):
            running += by_date[date]
            emit(
                "Valuation",
                {
                    "id": f"v{aid}-{date}",
                    "account_id": f"a{aid}",
                    "date": date,
                    "amount": str(running),
                    "currency": "USD",
                    "kind": "reconciliation",
                },
            )
    for a in accounts:
        typ, sub = ACCOUNT_TYPES.get(a["account_type"], ("OtherAsset", None))
        sub = SUBTYPES.get(a["account_subtype"], sub)
        opening = pre_start[a["id"]] * (1 if typ in LIABILITIES else -1)
        emit(
            "Account",
            {
                "id": f"a{a['id']}",
                "name": a["name"],
                "accountable_type": typ,
                "accountable": {"subtype": sub} if sub else {},
                "balance": str(opening),
                "currency": "USD",
                "opening_balance_date": opening_date,
                "status": "disabled" if a["is_hidden"] or a["is_closed"] else "active",
            },
        )
    return out, warn


def main():
    """Run the converter from the command line."""
    p = argparse.ArgumentParser()
    p.add_argument("sqlite")
    p.add_argument("out")
    p.add_argument(
        "--start", default=default_start(), help="first dated entry (default: 29 years ago)"
    )
    p.add_argument("--budget", help="Quicken budget name (default: the one with the latest month)")
    a = p.parse_args()
    db = sqlite3.connect(f"file:{a.sqlite}?mode=ro", uri=True)
    records, warn = convert(db, a.budget, a.start)
    with open(a.out, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    print(dict(Counter(r["type"] for r in records)))
    for k, v in warn.items():
        print(f"warning: {v} x {k}", file=sys.stderr)


if __name__ == "__main__":
    main()
