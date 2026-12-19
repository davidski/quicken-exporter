#!/usr/bin/env python3
"""Convert a quicken-exporter SQLite file into a KMyMoney file that Monize imports.

Usage: quicken_to_monize.py quicken.sqlite out.xml|out.kmy [--file-id UUID]

A `.kmy` output is gzipped; anything else is plain XML. Monize syncs a re-uploaded file by
KMyMoney id, so every id here comes from a Quicken record id in the export (account record
ID, category and tag handle, register reference, security reference, schedule ID) or from a
hash of a name (payees), never from row order. Rows that are not stable (SQLite `id`s) are
never used in an id. `--file-id` fixes the file identity (`kmm-id`) that Monize matches
uploads with; the default is derived from the export's source name.

KMyMoney sign convention: a split's `shares` is its effect on its own account, and the
splits of a transaction add up to zero.
"""

import argparse
import gzip
import hashlib
import re
import sqlite3
import sys
import uuid
from bisect import bisect_left
from collections import Counter, defaultdict
from fractions import Fraction
from xml.sax.saxutils import quoteattr

F = lambda v: Fraction(v or "0")  # noqa: E731
rat = lambda f: f"{f.numerator}/{f.denominator}"  # noqa: E731
BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

KTYPE = {"Banking": 1, "Cash": 3, "Credit Card": 4, "Loan": 10, "Investing": 7}  # else Asset (9)
LIABILITY = {4, 10}
# Investment actions. `investment_amount` is an action's own effect on the account's cash (the
# register row's amount is not: some sales show proceeds there but net to nothing). An X row's
# register row is the transfer to or from another account, so a trade or income that has an X
# draws on cash that the transfer supplies.
CASH_MOVE = {"XIn", "XOut", "ContribX", "WithdrwX"}  # plain cash rows in the brokerage account
TRADE = {"Bought", "Sold", "ShtSell", "BoughtX", "SoldX"}
REINVEST = {"ReinvDiv", "ReinvInt", "ReinvLg", "ReinvSh"}
INCOME = {"Div", "IntInc", "CGLong", "CGShort", "RtrnCap", "MiscInc"}
IX = {k + "X" for k in INCOME}  # income whose cash goes to another account
X_LEG = {"BoughtX", "SoldX"} | IX
SHARES_ONLY = {"Added", "Removed", "Grant", "Vest", "Exercise"}
SEC_TYPE = {"Stock": 0, "Mutual Fund": 1, "Bond": 2}  # else 4 (none)
FREQ = {  # Quicken's frequency text -> (KMyMoney occurrence, multiplier); "Every n ..." is handled below
    "Only Once": (1, 1),
    "Daily": (2, 1),
    "Weekly": (4, 1),
    "Twice a month": (18, 1),
    "Monthly": (32, 1),
    "Quarterly": (32, 3),
    "Twice a year": (32, 6),
    "Yearly": (16384, 1),
}
EVERY = {"day": 2, "week": 4, "month": 32, "year": 16384}
STD = {"asset": "AStd::Asset", "liability": "AStd::Liability"}
OPENING = "AEquityOpening"
UNTRACKED = "AEquityUntracked"


def h(text, n=12):
    """Return a short stable hash of text."""
    return hashlib.sha1(text.encode()).hexdigest()[:n]


def tag(name, attrs, body=""):
    """Render one XML element; an empty body makes it self-closing."""
    a = "".join(f" {k}={quoteattr(BAD.sub('', str(v)))}" for k, v in attrs.items())
    return f"<{name}{a}>{body}</{name}>" if body else f"<{name}{a}/>"


def kvp(pairs):
    """Render a KEYVALUEPAIRS element, or nothing for no pairs."""
    return tag("KEYVALUEPAIRS", {}, "".join(tag("PAIR", {"key": k, "value": v}) for k, v in pairs))


def frequency(text):
    """Return (occurrence code, multiplier) for a Quicken frequency, or None."""
    if text in FREQ:
        return FREQ[text]
    m = re.fullmatch(r"Every (\d+) (day|week|month|year)s?", text or "")
    return (EVERY[m[2]], int(m[1])) if m else None


def convert(db, file_id=None):
    """Return (xml text, warning counter) for a quicken-exporter SQLite connection."""
    db.row_factory = sqlite3.Row
    rows = lambda sql: db.execute(sql).fetchall()  # noqa: E731
    warn = Counter()
    meta = dict(db.execute("select key, value from metadata").fetchall())
    day = meta.get("export_date") or "1970-01-01"
    file_id = file_id or str(
        uuid.uuid5(uuid.NAMESPACE_URL, "quicken-exporter:" + meta.get("source_name", ""))
    )

    # --- ids: Quicken record ids only -------------------------------------------------
    payees = {}

    def pid(name):
        name = (name or "").strip()
        if not name:
            return ""
        return payees.setdefault(name, f"P{h(name)}")

    tags = {t["id"]: f"G{t['qdb_handle']}" for t in rows("select id, qdb_handle from tags")}
    tg = lambda tid: [tags[tid]] if tid in tags else []  # noqa: E731

    # --- accounts ----------------------------------------------------------------------
    acct_out, cash_of, inv_of = [], {}, {}  # xml parts; db id -> split account; db id -> kmy id
    last_date = {
        r[0]: r[1]
        for r in db.execute("select account_id, max(transaction_date) from transactions group by 1")
    }
    accounts = [dict(a) for a in rows("select * from accounts order by id")]
    for a in accounts:  # an older export has no last_statement_date or reconciliation history
        a.setdefault("last_statement_date", None)
        aid = f"A{a['record_qid']:06d}" if a["record_qid"] is not None else f"Ah{a['qdb_handle']}"
        typ = (
            2
            if a["account_subtype"] == "Savings" and a["account_type"] == "Banking"
            else KTYPE.get(a["account_type"], 9)
        )
        closed = []
        if a["is_closed"] or a["is_hidden"]:
            closed = [
                ("mm-closed", "yes"),
                ("mm-closed-date", last_date.get(a["id"]) or "1900-01-01"),
            ]
        parent = STD["liability" if typ in LIABILITY else "asset"]
        cash_of[a["id"]] = aid
        inv_of[a["id"]] = aid
        if (
            typ == 7
        ):  # a brokerage cash sibling, named the way Monize pairs it with the investment account
            cash_of[a["id"]] = f"{aid}B"
            acct_out.append(
                account(f"{aid}B", parent, f"{a['name']} (Brokerage)", 1, "USD", closed)
            )
            closed = closed + [("kmm-brokerage-account", f"{aid}B")]
        acct_out.append(
            account(aid, parent, a["name"], typ, "USD", closed, a["last_statement_date"] or "")
        )

    # --- categories: income/expense tree under the standard roots ------------------------
    cats = {c["id"]: c for c in rows("select * from categories")}

    def cat_id(c):
        return f"AC{c['qdb_handle']}" if c["qdb_handle"] is not None else f"ACn{h(c['name'])}"

    top = lambda c: c if c["parent_id"] is None else top(cats[c["parent_id"]])  # noqa: E731
    cat_acct = {}
    for c in sorted(cats.values(), key=lambda c: c["depth"] or 0):
        income = "Income" in (top(c)["group_name"] or "")
        parent = cat_acct.get(c["parent_id"]) or ("AStd::Income" if income else "AStd::Expense")
        cat_acct[c["id"]] = cat_id(c)
        acct_out.append(
            account(
                cat_id(c), parent, c["name"].rsplit(":", 1)[-1], 12 if income else 13, "USD", []
            )
        )
    acct_out.append(
        account(
            OPENING,
            "AStd::Equity",
            "Opening Balances",
            16,
            "USD",
            [("OpeningBalanceAccount", "Yes")],
        )
    )

    # --- securities and prices -----------------------------------------------------------
    secs = {s["id"]: s for s in rows("select * from securities order by qdb_security_ref, name")}

    def sec_id(s):
        return (
            f"E{s['qdb_security_ref']}"
            if s["qdb_security_ref"] is not None
            else f"Eh{h(s['name'])}"
        )

    sec_out = [
        tag(
            "SECURITY",
            {
                "id": sec_id(s),
                "name": s["name"],
                "symbol": s["symbol"] or "",
                "type": SEC_TYPE.get(s["security_type"], 4),
                "rounding-method": 7,
                "saf": 100000000,
                "pp": 8,
                "trading-currency": "USD",
                "trading-market": "",
            },
        )
        for s in secs.values()
    ]
    price_out = defaultdict(list)
    for p in rows(
        "select security_id, price_date, price from security_prices order by security_id, price_date"
    ):
        if p["security_id"] in secs and F(p["price"]) > 0:
            price_out[p["security_id"]].append(
                tag(
                    "PRICE",
                    {"date": p["price_date"], "price": rat(F(p["price"])), "source": "Quicken"},
                )
            )

    stock_acct = {}  # (db account id, db security id) -> kmy stock account id

    def stock(aid, sid):
        if (aid, sid) not in stock_acct:
            s = secs[sid]
            stock_acct[aid, sid] = f"{inv_of[aid]}S{sec_id(s)[1:]}"
            acct_out.append(
                account(stock_acct[aid, sid], inv_of[aid], s["name"], 15, sec_id(s), [])
            )
        return stock_acct[aid, sid]

    # --- transactions ---------------------------------------------------------------------
    tx = {t["id"]: t for t in rows("select * from transactions order by qdb_register_ref")}
    lines = defaultdict(list)
    for s in rows("select * from transaction_splits order by transaction_id, line_number"):
        lines[s["transaction_id"]].append(s)
    invs = rows("select * from investment_transactions order by id")
    back = defaultdict(list)  # split parent id -> counterpart rows that point back at it
    for t in tx.values():
        if t["transfer_transaction_id"] in lines:
            back[t["transfer_transaction_id"]].append(t)
    rec = defaultdict(list)
    if db.execute("select 1 from sqlite_master where name = 'account_reconciliations'").fetchone():
        for r in rows(
            "select account_id, last_cleared_date from account_reconciliations"
            " where account_id is not null"
        ):
            rec[r["account_id"]].append(r["last_cleared_date"])
    stmt = {a["id"]: a["last_statement_date"] for a in accounts}
    ref = lambda t: f"{t['qdb_register_ref']:010d}"  # noqa: E731

    def info(t):
        """Return the per-split fields a register row carries."""
        flag = {"R": 2, "c": 1}.get(t["cleared"], 0)
        when = ""
        if (
            flag == 2
        ):  # first statement that covers the row, else the latest statement, else its own date
            dates = sorted(d for d in rec[t["account_id"]] if d)
            k = bisect_left(dates, t["transaction_date"])
            when = dates[k] if k < len(dates) else (stmt[t["account_id"]] or t["transaction_date"])
        return {
            "payee": pid(t["payee"]),
            "memo": t["memo"] or "",
            "number": t["number"] or "",
            "flag": flag,
            "rdate": when,
        }

    def split(account, shares, value=None, price=None, action="", **kw):
        return {
            "account": account,
            "shares": shares,
            "value": shares if value is None else value,
            "price": price if price is not None else Fraction(1),
            "action": action,
            "tags": [],
            **kw,
        }

    def cash(t, shares=None):
        return split(
            cash_of[t["account_id"]],
            F(t["amount"]) if shares is None else shares,
            tags=tg(t["tag_id"]),
            **info(t),
        )

    def other(t, account, shares, tag_id=None, memo=None):
        d = info(t)
        return split(
            account, shares, tags=tg(tag_id), **{**d, "memo": d["memo"] if memo is None else memo}
        )

    # Pair transfers into one transaction; absorb a split line's counterpart row into its parent.
    def partner(t):
        b = tx.get(t["transfer_transaction_id"])
        if (
            b
            and b["id"] != t["id"]
            and t["id"] not in lines
            and b["id"] not in lines
            and b["transfer_transaction_id"] == t["id"]
            and b["account_id"] != t["account_id"]
            and F(b["amount"]) == -F(t["amount"])
        ):  # the two legs can be dated days apart; the transaction takes the earlier date
            return b
        return None

    # A transfer row that names the other account but has no link to a row there.
    loose = defaultdict(list)  # (account id, date) -> rows
    for t in tx.values():
        if t["transfer_account_id"] is not None and t["transfer_transaction_id"] is None:
            loose[t["account_id"], t["transaction_date"]].append(t)
    absorbed, line_cp = set(), {}  # row ids consumed; (parent id, line number) -> counterpart row
    for pidx, ls in lines.items():
        pday, home = tx[pidx]["transaction_date"], tx[pidx]["account_id"]
        # Rows that point back at the split (by the line's own link first), then loose rows in
        # the line's account that name the split's account (a paycheck's 401(k) deposit).
        for pass_ in (0, 1, 2):
            for s in ls:
                if s["transfer_account_id"] is None or (pidx, s["line_number"]) in line_cp:
                    continue
                pool = back[pidx] if pass_ < 2 else loose[s["transfer_account_id"], pday]
                for c in pool:
                    if (
                        c["id"] not in absorbed
                        and c["account_id"] == s["transfer_account_id"]
                        and F(c["amount"]) == -F(s["amount"])
                        and c["transaction_date"] == pday
                        and (pass_ != 0 or c["id"] == s["transfer_transaction_id"])
                        and (pass_ != 2 or c["transfer_account_id"] == home)
                    ):
                        absorbed.add(c["id"])
                        line_cp[pidx, s["line_number"]] = c
                        break
        # Quicken keeps one row for several lines to the same account (principal plus extra
        # principal to a loan), for their sum.
        rest = defaultdict(list)
        for s in ls:
            if (
                s["transfer_account_id"] not in (None, home)
                and (pidx, s["line_number"]) not in line_cp
            ):
                rest[s["transfer_account_id"]].append(s)
        for aid, group in rest.items():
            total = sum(F(s["amount"]) for s in group)
            for c in back[pidx]:
                if (
                    c["id"] not in absorbed
                    and c["account_id"] == aid
                    and F(c["amount"]) == -total
                    and c["transaction_date"] == pday
                ):
                    absorbed.add(c["id"])
                    line_cp.update(((pidx, s["line_number"]), c) for s in group)
                    group.clear()
                    break
            # A line and the one row there that names the split's account, amounts differing:
            # Quicken keeps each side's own amount, so Monize gets the difference uncategorized.
            cands = [
                c
                for c in back[pidx] + loose[aid, pday]
                if c["id"] not in absorbed
                and c["account_id"] == aid
                and c["transaction_date"] == pday
                and c["transfer_account_id"] == home
            ]
            if len(group) == 1 and len(cands) == 1:
                absorbed.add(cands[0]["id"])
                line_cp[pidx, group[0]["line_number"]] = cands[0]
    paired = {t["id"] for t in tx.values() if partner(t)}
    linked = lambda t: t["id"] in paired or t["id"] in absorbed  # noqa: E731

    out = []  # (date, id, [splits])

    def emit(t, key, splits):
        if splits:
            out.append((t["transaction_date"], key, splits))

    # Cash an investment action moves to or from no account at all (a BoughtX, XIn or similar
    # with an empty transfer account): it enters or leaves the file, like an owner's equity.
    # Monize imports a trade paid from an equity account as shares and cost with no cash side.
    def untracked():
        if UNTRACKED not in acct_ids:
            acct_ids.add(UNTRACKED)
            acct_out.append(
                account(UNTRACKED, "AStd::Equity", "Untracked Transfers", 16, "USD", [])
            )
        return UNTRACKED

    acct_ids = set()
    # Where each holding first moves, so a stock split reaches only holdings it can scale.
    first = {}
    for i in invs:
        t = tx.get(i["transaction_id"])
        if t is not None and i["security_id"] in secs:
            k, when = (i["account_id"], i["security_id"]), (t["transaction_date"], ref(t))
            first[k] = min(first.get(k, when), when)

    # Investment actions. An X row's cash row stays a plain transfer; the trade draws on it.
    claimed, moves = set(), set()  # register rows written here; rows of plain cash actions
    x_rows = {i["transaction_id"] for i in invs if i["transaction_type"] in X_LEG}
    for i in invs:
        t, kind = tx.get(i["transaction_id"]), i["transaction_type"]
        if t is None:
            warn["investment row without register row skipped"] += 1
            continue
        if kind in CASH_MOVE:
            moves.add(t["id"])
            continue
        x = kind in X_LEG
        cashless = x and not linked(t)
        if not x or cashless:
            claimed.add(t["id"])
        shares, ia = F(i["shares"]), F(i["investment_amount"])
        gross = c = -ia if kind == "RtrnCap" else ia  # the action's own cash effect
        sid, base, key = i["security_id"], info(t), f"T{ref(t)}" + ("x" if x else "")
        out_leg = []  # the transfer's other side when no partner row was paired with this one
        if cashless:  # no partner row carries the transfer, so net it against the trade
            leg = F(i["cash_transfer_leg"])
            c += leg
            b = tx.get(t["transfer_transaction_id"])
            if (
                b
                and b["transfer_transaction_id"] == t["id"]
                and not linked(b)
                and b["id"] not in x_rows
                and leg
            ):
                # The other leg points back, but this row's amount is its net cash (an
                # IntIncX paid out the same day nets to 0), so the two never paired.
                out_leg = [cash(b)]
                claimed.add(b["id"])
            elif leg and t["transfer_account_id"] is None:
                out_leg = [split(untracked(), -leg, **base)]
                warn[f"{kind} with no transfer account (cash in Untracked Transfers)"] += 1
        a = [cash(t, c)] if c else []
        if kind in SHARES_ONLY and shares != 0 and sid in secs:
            emit(
                t, key, [split(stock(i["account_id"], sid), shares, 0, Fraction(0), "Add", **base)]
            )
        elif kind == "StkSplit" and shares > 0 and sid in secs:  # shares holds the ratio
            # Quicken splits every holding in the account with the security's symbol, such as
            # an ESPP lot entered as its own security; each is its own one-split transaction.
            aid, sym, when = i["account_id"], secs[sid]["symbol"], (t["transaction_date"], ref(t))
            for s2 in sorted(secs, key=lambda s2: sec_id(secs[s2])):
                if s2 == sid or (
                    sym and secs[s2]["symbol"] == sym and first.get((aid, s2), when) < when
                ):
                    k = key if s2 == sid else f"{key}s{sec_id(secs[s2])[1:]}"
                    emit(t, k, [split(stock(aid, s2), shares, 0, Fraction(0), "Split", **base)])
        elif kind in REINVEST and shares > 0 and ia >= 0 and sid in secs:
            # A money-market fund can reinvest a dividend under a cent: shares for $0.00.
            s = [split(stock(i["account_id"], sid), shares, ia, ia / shares, "Reinvest", **base)]
            if ia and t["category_id"] in cat_acct:
                s.append(split(cat_acct[t["category_id"]], -ia, **base))
            emit(t, key, s)
        elif kind in TRADE and shares != 0 and sid in secs:
            value = -gross if gross * shares < 0 else Fraction(0)
            if gross and not value:
                warn["trade cash and shares disagree in sign (recorded without value)"] += 1
            s = [
                split(
                    stock(i["account_id"], sid), shares, value, abs(value / shares), "Buy", **base
                )
            ]
            emit(t, key, a + s + out_leg)
        elif kind in INCOME | IX and gross != 0:
            s = a + out_leg
            if sid in secs:  # income paid in shares as well as cash adds them at no cost
                act = "IntIncome" if kind.startswith("IntInc") else "Dividend"
                s.append(split(stock(i["account_id"], sid), shares, 0, Fraction(0), act, **base))
            if t["category_id"] in cat_acct:
                s.append(split(cat_acct[t["category_id"]], -sum(x["value"] for x in s), **base))
            emit(t, key, s)
        elif a and kind not in SHARES_ONLY:  # a trade or income row without shares: plain cash
            # A buy or sale of 0 shares is Quicken's cost-basis change. Monize has none: it
            # imports a 0-share trade as cash only and flags its value as unexplained.
            if kind in TRADE:
                warn["0-share trade (a cost basis change) imported as cash only"] += 1
            if t["category_id"] in cat_acct:
                a.append(split(cat_acct[t["category_id"]], -c, **base))
            emit(t, key, a)
        elif not x and kind not in SHARES_ONLY | {"StkSplit"}:
            warn[f"{kind} row with no shares or cash skipped"] += 1

    # Register rows: one transaction each, a linked pair or a split and its counterparts in one.
    # A remainder is left for Monize, which gives it its own uncategorized leg.
    order = lambda r: (r["transaction_date"], ref(r))  # noqa: E731
    for t in tx.values():
        if t["id"] in absorbed or t["id"] in claimed:
            continue
        b = partner(t)
        if b and b["id"] in claimed:
            b = None
        if b and order(t) > order(b):
            continue  # the pair is emitted from its earlier row
        key = f"T{min(ref(t), ref(b))}" if b else f"T{ref(t)}"
        s = [cash(t)]
        if b:
            s.append(cash(b))
        elif t["id"] in lines:
            ls, done = lines[t["id"]], set()
            for ln in ls:
                c = line_cp.get((t["id"], ln["line_number"]))
                if c is not None:
                    if c["id"] in done:
                        continue  # one row for several lines
                    done.add(c["id"])
                    s.append(cash(c))
                    mine = [x for x in ls if line_cp.get((t["id"], x["line_number"])) is c]
                    if sum(F(x["amount"]) for x in mine) != -F(c["amount"]):
                        warn["split line and its transfer row disagree in amount"] += 1
                elif ln["category_id"] in cat_acct and ln["transfer_account_id"] is None:
                    s.append(
                        other(
                            t,
                            cat_acct[ln["category_id"]],
                            -F(ln["amount"]),
                            ln["tag_id"],
                            ln["memo"] or "",
                        )
                    )
                elif not F(ln["amount"]):
                    pass  # a $0.00 line moves nothing
                elif ln["transfer_account_id"] == t["account_id"]:  # an opening balance line
                    s.append(other(t, OPENING, -F(ln["amount"]), memo=ln["memo"] or ""))
                elif ln["transfer_account_id"] is not None:
                    warn["split transfer line without a matching row"] += 1
                else:
                    warn["uncategorized split line (Monize's uncategorized leg)"] += 1
        elif t["transfer_account_id"] == t["account_id"] and t["transfer_transaction_id"] is None:
            s.append(other(t, OPENING, -F(t["amount"])))
        elif t["category_id"] in cat_acct:
            s.append(other(t, cat_acct[t["category_id"]], -F(t["amount"]), t["tag_id"]))
        elif not F(t["amount"]):
            pass
        elif t["transfer_account_id"] is not None:
            warn["transfer without a matching row (one split)"] += 1
        elif t["id"] in moves:  # an XIn, XOut or similar that names no account
            s.append(other(t, untracked(), -F(t["amount"])))
            warn["cash move with no transfer account (in Untracked Transfers)"] += 1
        else:
            warn["uncategorized row (one split, uncategorized in Monize)"] += 1
        emit(t, key, s)

    # Scheduled bills.
    sched_out = []
    sls = defaultdict(list)
    for s in rows(
        "select * from scheduled_transaction_splits order by scheduled_transaction_id, line_number"
    ):
        sls[s["scheduled_transaction_id"]].append(s)
    for s in rows("select * from scheduled_transactions order by qdb_qid"):
        freq = frequency(s["frequency"])
        if freq is None or s["qdb_qid"] is None or s["account_id"] not in cash_of:
            warn["scheduled transaction skipped (frequency or account not representable)"] += 1
            continue
        amt = F(s["amount"])
        sp = [split(cash_of[s["account_id"]], amt, payee=pid(s["payee"]), memo=s["memo"] or "")]
        for ln in sls[s["id"]] or [s]:
            target = cat_acct.get(ln["category_id"]) or cash_of.get(ln["transfer_account_id"])
            if target:
                sp.append(split(target, -F(ln["amount"]), payee=sp[0]["payee"]))
        kind = {"Payment": 1, "Transfer": 4}.get(s["method"], 2)
        sched_out.append(
            tag(
                "SCHEDULED_TX",
                {
                    "id": f"SCH{s['qdb_qid']:06d}",
                    "name": (s["payee"] or s["memo"] or f"Scheduled {s['qdb_qid']}").strip(),
                    "type": kind,
                    "occurence": freq[0],
                    "occurenceMultiplier": freq[1],
                    "paymentType": {1: 8, 2: 4, 4: 64}[kind],
                    "startDate": s["next_date"],
                    "endDate": s["end_date"] or "",
                    "fixed": int(s["amount_type"] == "fixed"),
                    "lastDayInMonth": 0,
                    "autoEnter": int(s["entry_mode"] == "auto_enter"),
                    "lastPayment": "",
                    "weekendOption": 2,
                },
                tag(
                    "TRANSACTION",
                    {
                        "id": "",
                        "postdate": s["next_date"],
                        "memo": "",
                        "entrydate": "",
                        "commodity": "USD",
                    },
                    tag("SPLITS", {}, "".join(render_split(x, n) for n, x in enumerate(sp, 1))),
                ),
            )
        )

    # --- assemble ---------------------------------------------------------------------------
    seen = [a for a in re.findall(r' id="([^"]*)"', "".join(acct_out))]
    assert len(seen) == len(set(seen)), "duplicate account ids"
    keys = [k for _, k, _ in out]
    assert len(keys) == len(set(keys)), "duplicate transaction ids"
    txn_out = [
        tag(
            "TRANSACTION",
            {"id": k, "postdate": d, "memo": "", "entrydate": d, "commodity": "USD"},
            tag("SPLITS", {}, "".join(render_split(x, n) for n, x in enumerate(s, 1))),
        )
        for d, k, s in sorted(out, key=lambda x: (x[0], x[1]))
    ]
    roots = [
        ("AStd::Asset", 9, "Asset"),
        ("AStd::Liability", 10, "Liability"),
        ("AStd::Expense", 13, "Expense"),
        ("AStd::Income", 12, "Income"),
        ("AStd::Equity", 16, "Equity"),
    ]
    root_out = [account(i, "", n, t, "USD", []) for i, t, n in roots]
    price_xml = "".join(
        tag("PRICEPAIR", {"from": sec_id(secs[sid]), "to": "USD"}, "".join(price_out[sid]))
        for sid in secs
        if sid in price_out
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE KMYMONEY-FILE>\n<KMYMONEY-FILE>\n'
        + tag(
            "FILEINFO",
            {},
            tag("CREATION_DATE", {"date": day})
            + tag("LAST_MODIFIED_DATE", {"date": day})
            + tag("VERSION", {"id": 1})
            + tag("FIXVERSION", {"id": 12})
            + tag("APPVERSION", {"id": "quicken-exporter"}),
        )
        + "\n"
        + tag("USER", {"name": "", "email": ""})
        + "\n"
        + tag(
            "PAYEES",
            {},
            "".join(
                tag(
                    "PAYEE",
                    {
                        "id": i,
                        "name": n,
                        "reference": "",
                        "email": "",
                        "matchingenabled": 1,
                        "usingmatchkey": 0,
                        "matchignorecase": 0,
                        "matchkey": "^$",
                    },
                )
                for n, i in sorted(payees.items())
            ),
        )
        + "\n"
        + tag(
            "TAGS",
            {},
            "".join(
                tag(
                    "TAG",
                    {"id": tags[t["id"]], "name": t["name"], "closed": int(bool(t["is_hidden"]))},
                )
                for t in rows("select id, name, is_hidden from tags order by qdb_handle")
            ),
        )
        + "\n"
        + tag(
            "ACCOUNTS",
            {},
            "".join(root_out + sorted(acct_out, key=lambda x: re.search(r' id="([^"]*)"', x)[1])),
        )
        + "\n"
        + tag("TRANSACTIONS", {}, "\n".join(txn_out))
        + "\n"
        + tag(
            "KEYVALUEPAIRS",
            {},
            tag("PAIR", {"key": "kmm-baseCurrency", "value": "USD"})
            + tag("PAIR", {"key": "kmm-id", "value": "{" + file_id + "}"}),
        )
        + "\n"
        + tag("SCHEDULES", {}, "".join(sched_out))
        + "\n"
        + tag("SECURITIES", {}, "".join(sec_out))
        + "\n"
        + tag(
            "CURRENCIES",
            {},
            tag(
                "CURRENCY",
                {
                    "id": "USD",
                    "name": "US Dollar",
                    "symbol": "$",
                    "type": 3,
                    "rounding-method": 7,
                    "saf": 100,
                    "pp": 4,
                    "scf": 100,
                },
            ),
        )
        + "\n"
        + tag("PRICES", {}, price_xml)
        + "\n</KMYMONEY-FILE>\n"
    )
    return xml, warn


def account(aid, parent, name, typ, currency, pairs, last_reconciled=""):
    """Render one ACCOUNT element."""
    attrs = {
        "id": aid,
        "parentaccount": parent,
        "lastreconciled": last_reconciled,
        "lastmodified": "",
        "institution": "",
        "opened": "",
        "number": "",
        "type": typ,
        "name": name,
        "description": "",
        "currency": currency,
    }
    return tag("ACCOUNT", attrs, kvp(pairs) if pairs else "")


def render_split(s, n):
    """Render one SPLIT element."""
    attrs = {
        "id": f"S{n:04d}",
        "payee": s.get("payee", ""),
        "reconciledate": s.get("rdate", ""),
        "action": s["action"],
        "reconcileflag": s.get("flag", 0),
        "value": rat(s["value"]),
        "shares": rat(s["shares"]),
        "price": rat(s["price"]),
        "memo": s.get("memo", ""),
        "account": s["account"],
        "number": s.get("number", ""),
        "bankid": "",
    }
    return tag("SPLIT", attrs, "".join(tag("TAG", {"id": t}) for t in s["tags"]))


def main():
    """Run the converter from the command line."""
    p = argparse.ArgumentParser()
    p.add_argument("sqlite")
    p.add_argument("out", help="output path; .kmy is gzipped, anything else is plain XML")
    p.add_argument("--file-id", help="stable UUID that identifies the file to Monize's sync")
    a = p.parse_args()
    db = sqlite3.connect(f"file:{a.sqlite}?mode=ro", uri=True)
    xml, warn = convert(db, a.file_id)
    data = xml.encode()
    if a.out.endswith(".kmy"):
        data = gzip.compress(data, mtime=0)
    with open(a.out, "wb") as f:
        f.write(data)
    print(f"{xml.count('<TRANSACTION ')} transactions, {xml.count('<ACCOUNT ')} accounts")
    for k, v in warn.items():
        print(f"warning: {v} x {k}", file=sys.stderr)


if __name__ == "__main__":
    main()
