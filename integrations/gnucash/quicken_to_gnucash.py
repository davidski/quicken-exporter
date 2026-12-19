#!/usr/bin/env python3
"""Convert a quicken-exporter SQLite file into a GnuCash SQLite book.

Usage: quicken_to_gnucash.py quicken.sqlite out.gnucash

Writes GnuCash 5's own SQLite tables with Python's sqlite3, so it needs neither GnuCash nor
piecash. Every GUID is derived from a Quicken record id in the export (account record ID,
category handle, register reference, security reference) or from a name, never from row order,
so converting the same export twice gives the same book.

GnuCash sign convention: a split's quantity is its effect on its own account, in that account's
commodity (USD, or shares in a stock account), and its value is in USD. The values of a
transaction add up to zero; anything that would not is put in `Imbalance-USD`, as GnuCash does.
"""

import argparse
import os
import sqlite3
import sys
import uuid
from collections import Counter, defaultdict
from fractions import Fraction

F = lambda v: Fraction(v or "0")  # noqa: E731
CENT, SHARE = 100, 10**8  # smallest units: USD cents, and shares to the export's eight places
NS = uuid.UUID("6f1d3c52-0b6e-4a43-9a8e-2c5f6b1f0a77")
TIME = " 10:59:00"  # GnuCash's neutral time of day for a posting date
NOT_SET = "1970-01-01 00:00:00"
ISO_FEATURE = (
    "ISO-8601 formatted date strings in SQLite3 databases.",
    "Use ISO formatted date-time strings in SQLite3 databases (requires at least GnuCash 2.6.20)",
)

GTYPE = {"Banking": "BANK", "Cash": "CASH", "Credit Card": "CREDIT", "Loan": "LIABILITY"}
LIABILITY = {"CREDIT", "LIABILITY"}  # everything else, investing accounts included, is ASSET
STATE = {"R": "y", "c": "c"}
# Investment actions, as in the Monize converter. `investment_amount` is an action's own effect
# on the account's cash. An X row's register row is the transfer to or from another account, so
# a trade or income that has an X draws on cash that the transfer supplies.
CASH_MOVE = {"XIn", "XOut", "ContribX", "WithdrwX"}  # plain cash rows in the investment account
TRADE = {"Bought", "Sold", "ShtSell", "BoughtX", "SoldX"}
REINVEST = {"ReinvDiv", "ReinvInt", "ReinvLg", "ReinvSh"}
INCOME = {"Div", "IntInc", "CGLong", "CGShort", "RtrnCap", "MiscInc"}
IX = {k + "X" for k in INCOME}  # income whose cash goes to another account
X_LEG = {"BoughtX", "SoldX"} | IX
SHARES_ONLY = {"Added", "Removed", "Grant", "Vest", "Exercise"}

# GnuCash 5.10's empty SQLite book, as it creates one. The business tables stay empty.
SCHEMA = """
CREATE TABLE gnclock ( Hostname varchar(255), PID int );
CREATE TABLE versions(table_name text(50) PRIMARY KEY NOT NULL, table_version integer NOT NULL);
CREATE TABLE books(guid text(32) PRIMARY KEY NOT NULL, root_account_guid text(32) NOT NULL,
 root_template_guid text(32) NOT NULL);
CREATE TABLE commodities(guid text(32) PRIMARY KEY NOT NULL, namespace text(2048) NOT NULL,
 mnemonic text(2048) NOT NULL, fullname text(2048), cusip text(2048), fraction integer NOT NULL,
 quote_flag integer NOT NULL, quote_source text(2048), quote_tz text(2048));
CREATE TABLE accounts(guid text(32) PRIMARY KEY NOT NULL, name text(2048) NOT NULL,
 account_type text(2048) NOT NULL, commodity_guid text(32), commodity_scu integer NOT NULL,
 non_std_scu integer NOT NULL, parent_guid text(32), code text(2048), description text(2048),
 hidden integer, placeholder integer);
CREATE TABLE budgets(guid text(32) PRIMARY KEY NOT NULL, name text(2048) NOT NULL,
 description text(2048), num_periods integer NOT NULL);
CREATE TABLE budget_amounts(id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
 budget_guid text(32) NOT NULL, account_guid text(32) NOT NULL, period_num integer NOT NULL,
 amount_num bigint NOT NULL, amount_denom bigint NOT NULL);
CREATE TABLE prices(guid text(32) PRIMARY KEY NOT NULL, commodity_guid text(32) NOT NULL,
 currency_guid text(32) NOT NULL, date text(19) NOT NULL, source text(2048), type text(2048),
 value_num bigint NOT NULL, value_denom bigint NOT NULL);
CREATE TABLE transactions(guid text(32) PRIMARY KEY NOT NULL, currency_guid text(32) NOT NULL,
 num text(2048) NOT NULL, post_date text(19), enter_date text(19), description text(2048));
CREATE INDEX tx_post_date_index ON transactions(post_date);
CREATE TABLE splits(guid text(32) PRIMARY KEY NOT NULL, tx_guid text(32) NOT NULL,
 account_guid text(32) NOT NULL, memo text(2048) NOT NULL, action text(2048) NOT NULL,
 reconcile_state text(1) NOT NULL, reconcile_date text(19), value_num bigint NOT NULL,
 value_denom bigint NOT NULL, quantity_num bigint NOT NULL, quantity_denom bigint NOT NULL,
 lot_guid text(32));
CREATE INDEX splits_tx_guid_index ON splits(tx_guid);
CREATE INDEX splits_account_guid_index ON splits(account_guid);
CREATE TABLE slots(id integer PRIMARY KEY AUTOINCREMENT NOT NULL, obj_guid text(32) NOT NULL,
 name text(4096) NOT NULL, slot_type integer NOT NULL, int64_val bigint, string_val text(4096),
 double_val float8, timespec_val text(19), guid_val text(32), numeric_val_num bigint,
 numeric_val_denom bigint, gdate_val text(8));
CREATE INDEX slots_guid_index ON slots(obj_guid);
CREATE TABLE recurrences(id integer PRIMARY KEY AUTOINCREMENT NOT NULL, obj_guid text(32) NOT NULL,
 recurrence_mult integer NOT NULL, recurrence_period_type text(2048) NOT NULL,
 recurrence_period_start text(8) NOT NULL, recurrence_weekend_adjust text(2048) NOT NULL);
CREATE TABLE schedxactions(guid text(32) PRIMARY KEY NOT NULL, name text(2048),
 enabled integer NOT NULL, start_date text(8), end_date text(8), last_occur text(8),
 num_occur integer NOT NULL, rem_occur integer NOT NULL, auto_create integer NOT NULL,
 auto_notify integer NOT NULL, adv_creation integer NOT NULL, adv_notify integer NOT NULL,
 instance_count integer NOT NULL, template_act_guid text(32) NOT NULL);
CREATE TABLE lots(guid text(32) PRIMARY KEY NOT NULL, account_guid text(32),
 is_closed integer NOT NULL);
CREATE TABLE billterms(guid text(32) PRIMARY KEY NOT NULL, name text(2048) NOT NULL,
 description text(2048) NOT NULL, refcount integer NOT NULL, invisible integer NOT NULL,
 parent text(32), type text(2048) NOT NULL, duedays integer, discountdays integer,
 discount_num bigint, discount_denom bigint, cutoff integer);
CREATE TABLE customers(guid text(32) PRIMARY KEY NOT NULL, name text(2048) NOT NULL,
 id text(2048) NOT NULL, notes text(2048) NOT NULL, active integer NOT NULL,
 discount_num bigint NOT NULL, discount_denom bigint NOT NULL, credit_num bigint NOT NULL,
 credit_denom bigint NOT NULL, currency text(32) NOT NULL, tax_override integer NOT NULL,
 addr_name text(1024), addr_addr1 text(1024), addr_addr2 text(1024), addr_addr3 text(1024),
 addr_addr4 text(1024), addr_phone text(128), addr_fax text(128), addr_email text(256),
 shipaddr_name text(1024), shipaddr_addr1 text(1024), shipaddr_addr2 text(1024),
 shipaddr_addr3 text(1024), shipaddr_addr4 text(1024), shipaddr_phone text(128),
 shipaddr_fax text(128), shipaddr_email text(256), terms text(32), tax_included integer,
 taxtable text(32));
CREATE TABLE employees(guid text(32) PRIMARY KEY NOT NULL, username text(2048) NOT NULL,
 id text(2048) NOT NULL, language text(2048) NOT NULL, acl text(2048) NOT NULL,
 active integer NOT NULL, currency text(32) NOT NULL, ccard_guid text(32),
 workday_num bigint NOT NULL, workday_denom bigint NOT NULL, rate_num bigint NOT NULL,
 rate_denom bigint NOT NULL, addr_name text(1024), addr_addr1 text(1024), addr_addr2 text(1024),
 addr_addr3 text(1024), addr_addr4 text(1024), addr_phone text(128), addr_fax text(128),
 addr_email text(256));
CREATE TABLE entries(guid text(32) PRIMARY KEY NOT NULL, date text(19) NOT NULL,
 date_entered text(19), description text(2048), action text(2048), notes text(2048),
 quantity_num bigint, quantity_denom bigint, i_acct text(32), i_price_num bigint,
 i_price_denom bigint, i_discount_num bigint, i_discount_denom bigint, invoice text(32),
 i_disc_type text(2048), i_disc_how text(2048), i_taxable integer, i_taxincluded integer,
 i_taxtable text(32), b_acct text(32), b_price_num bigint, b_price_denom bigint, bill text(32),
 b_taxable integer, b_taxincluded integer, b_taxtable text(32), b_paytype integer,
 billable integer, billto_type integer, billto_guid text(32), order_guid text(32));
CREATE TABLE invoices(guid text(32) PRIMARY KEY NOT NULL, id text(2048) NOT NULL,
 date_opened text(19), date_posted text(19), notes text(2048) NOT NULL, active integer NOT NULL,
 currency text(32) NOT NULL, owner_type integer, owner_guid text(32), terms text(32),
 billing_id text(2048), post_txn text(32), post_lot text(32), post_acc text(32),
 billto_type integer, billto_guid text(32), charge_amt_num bigint, charge_amt_denom bigint);
CREATE TABLE jobs(guid text(32) PRIMARY KEY NOT NULL, id text(2048) NOT NULL,
 name text(2048) NOT NULL, reference text(2048) NOT NULL, active integer NOT NULL,
 owner_type integer, owner_guid text(32));
CREATE TABLE orders(guid text(32) PRIMARY KEY NOT NULL, id text(2048) NOT NULL,
 notes text(2048) NOT NULL, reference text(2048) NOT NULL, active integer NOT NULL,
 date_opened text(19) NOT NULL, date_closed text(19) NOT NULL, owner_type integer NOT NULL,
 owner_guid text(32) NOT NULL);
CREATE TABLE taxtables(guid text(32) PRIMARY KEY NOT NULL, name text(50) NOT NULL,
 refcount bigint NOT NULL, invisible integer NOT NULL, parent text(32));
CREATE TABLE taxtable_entries(id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
 taxtable text(32) NOT NULL, account text(32) NOT NULL, amount_num bigint NOT NULL,
 amount_denom bigint NOT NULL, type integer NOT NULL);
CREATE TABLE vendors(guid text(32) PRIMARY KEY NOT NULL, name text(2048) NOT NULL,
 id text(2048) NOT NULL, notes text(2048) NOT NULL, currency text(32) NOT NULL,
 active integer NOT NULL, tax_override integer NOT NULL, addr_name text(1024),
 addr_addr1 text(1024), addr_addr2 text(1024), addr_addr3 text(1024), addr_addr4 text(1024),
 addr_phone text(128), addr_fax text(128), addr_email text(256), terms text(32),
 tax_inc text(2048), tax_table text(32));
"""
VERSIONS = [
    ("Gnucash", 5000010),
    ("Gnucash-Resave", 19920),
    ("books", 1),
    ("commodities", 1),
    ("accounts", 1),
    ("budgets", 1),
    ("budget_amounts", 1),
    ("prices", 3),
    ("transactions", 4),
    ("splits", 5),
    ("slots", 4),
    ("recurrences", 2),
    ("schedxactions", 1),
    ("lots", 2),
    ("billterms", 2),
    ("customers", 2),
    ("employees", 2),
    ("entries", 4),
    ("invoices", 4),
    ("jobs", 1),
    ("orders", 1),
    ("taxtables", 2),
    ("taxtable_entries", 3),
    ("vendors", 1),
]


def gid(*key):
    """Return a stable GnuCash GUID for a key."""
    return uuid.uuid5(NS, "/".join(map(str, key))).hex


def num(x, denom):
    """Return (numerator, denominator) of x in units of 1/denom; x must be exact there."""
    n = x * denom
    assert n.denominator == 1, f"{x} is not a multiple of 1/{denom}"
    return int(n), denom


def convert(db, book):
    """Write a GnuCash book into an empty sqlite3 connection; return (counts, warnings)."""
    db.row_factory = sqlite3.Row
    rows = lambda sql: db.execute(sql).fetchall()  # noqa: E731
    warn = Counter()
    meta = dict(db.execute("select key, value from metadata").fetchall())
    entered = (meta.get("export_date") or "1970-01-01") + " 00:00:00"
    book.executescript(SCHEMA)
    book.executemany("insert into versions values (?, ?)", VERSIONS)

    def slot(guid, name, text=None, gdate=None, frame=None):
        """Add a string slot (type 4), a date slot (type 10) or a frame slot (type 9)."""
        typ = 9 if frame else 10 if gdate else 4
        book.execute(
            "insert into slots (obj_guid, name, slot_type, int64_val, string_val, timespec_val,"
            " guid_val, numeric_val_num, numeric_val_denom, gdate_val)"
            " values (?, ?, ?, 0, ?, ?, ?, 0, 1, ?)",
            (guid, name, typ, text, NOT_SET, frame, gdate),
        )

    usd = gid("commodity", "USD")
    book.execute(
        "insert into commodities values (?, 'CURRENCY', 'USD', 'US Dollar', '840', 100, 1,"
        " 'currency', null)",
        (usd,),
    )
    root, template_root = gid("root"), gid("template root")
    book.execute("insert into books values (?, ?, ?)", (gid("book"), root, template_root))
    slot(gid("book"), "features", frame=gid("features"))  # GnuCash adds this on its first save
    slot(gid("features"), f"features/{ISO_FEATURE[0]}", ISO_FEATURE[1])
    for g in (root, template_root):
        name = "Root Account" if g == root else "Template Root"
        book.execute(
            "insert into accounts values (?, ?, 'ROOT', null, 0, 0, null, '', '', 0, 0)", (g, name)
        )

    def account(guid, name, typ, parent, commodity=usd, scu=CENT, hidden=False, placeholder=False):
        book.execute(
            "insert into accounts values (?, ?, ?, ?, ?, 0, ?, '', '', ?, ?)",
            (guid, name, typ, commodity, scu, parent, int(hidden), int(placeholder)),
        )
        for key, on in (("hidden", hidden), ("placeholder", placeholder)):
            if on:
                slot(guid, key, "true")
        return guid

    top = {
        name: account(gid("group", name), name, typ, root, placeholder=True)
        for name, typ in (
            ("Assets", "ASSET"),
            ("Liabilities", "LIABILITY"),
            ("Income", "INCOME"),
            ("Expenses", "EXPENSE"),
            ("Equity", "EQUITY"),
        )
    }
    lazy = {}  # accounts made on first use

    def opening():
        if "opening" not in lazy:
            lazy["opening"] = account(gid("opening"), "Opening Balances", "EQUITY", top["Equity"])
            slot(lazy["opening"], "equity-type", "opening-balance")
        return lazy["opening"]

    def made(key, name, typ, parent):
        if key not in lazy:
            lazy[key] = account(gid(key), name, typ, parent)
        return lazy[key]

    # Where GnuCash itself puts an unbalanced remainder: only what the export can't explain.
    imbalance = lambda: made("imbalance", "Imbalance-USD", "BANK", root)  # noqa: E731
    investment_income = lambda: made(  # noqa: E731
        "investment income", "Investment Income", "INCOME", top["Income"]
    )
    # A row Quicken itself leaves uncategorized: no category and no transfer account.
    uncategorized = lambda: made(  # noqa: E731
        "uncategorized", "Uncategorized", "EXPENSE", top["Expenses"]
    )
    # Cash an investment action moves to or from no account at all (a BoughtX, XIn or similar
    # with an empty transfer account): it enters or leaves the file, like an owner's equity.
    untracked = lambda: made(  # noqa: E731
        "untracked transfers", "Untracked Transfers", "EQUITY", top["Equity"]
    )

    # --- accounts --------------------------------------------------------------------------
    acct, closed = {}, {}  # db id -> GUID; db id -> (hidden, placeholder)
    for a in rows("select * from accounts order by name"):
        typ = GTYPE.get(a["account_type"], "ASSET")
        key = a["record_qid"] if a["record_qid"] is not None else ("h", a["qdb_handle"])
        # Closed accounts are hidden, not placeholders: a placeholder can't hold transactions.
        closed[a["id"]] = (bool(a["is_hidden"] or a["is_closed"]), False)
        acct[a["id"]] = account(
            gid("account", key),
            a["name"],
            typ,
            top["Liabilities" if typ in LIABILITY else "Assets"],
            hidden=closed[a["id"]][0],
            placeholder=closed[a["id"]][1],
        )

    # --- categories: an income and expense tree; a category takes its top level's type ------
    cats = {c["id"]: c for c in rows("select * from categories")}
    top_of = lambda c: c if c["parent_id"] is None else top_of(cats[c["parent_id"]])  # noqa: E731

    def is_income(c):
        t = top_of(c)
        if "is_income" in t.keys() and t["is_income"] is not None:  # older exports lack it
            return bool(t["is_income"])
        return "Income" in (t["group_name"] or "")

    cat = {}
    for c in sorted(cats.values(), key=lambda c: (c["depth"] or 0, c["name"])):
        inc = is_income(c)
        key = c["qdb_handle"] if c["qdb_handle"] is not None else c["name"]
        cat[c["id"]] = account(
            gid("category", key),
            c["name"].rsplit(":", 1)[-1],
            "INCOME" if inc else "EXPENSE",
            cat.get(c["parent_id"]) or top["Income" if inc else "Expenses"],
            hidden=bool(c["is_hidden"]),
        )

    # --- securities and prices -------------------------------------------------------------
    secs, sec_guid, mnemonics = {}, {}, set()
    for s in rows("select * from securities order by qdb_security_ref, name"):
        secs[s["id"]] = s
        sec_guid[s["id"]] = g = gid("security", s["qdb_security_ref"] or s["name"])
        # GnuCash's own FUND namespace for mutual funds. The export has no exchange, so
        # other securities go in a custom namespace. Quote fetching follows quote_flag.
        ns = "FUND" if s["security_type"] == "Mutual Fund" else "Quicken"
        mnemonic = s["symbol"] or s["name"]
        if (ns, mnemonic) in mnemonics:  # GnuCash needs it unique within the namespace
            mnemonic = f"{mnemonic} #{s['qdb_security_ref']}"
        mnemonics.add((ns, mnemonic))
        quotes = bool(s["symbol"]) and bool(s["download_quotes"])
        book.execute(
            "insert into commodities values (?, ?, ?, ?, ?, ?, ?, ?, null)",
            (
                g,
                ns,
                mnemonic,
                s["name"],
                s["cusip_id"],
                SHARE,
                int(quotes),
                "yahoo_json" if quotes else None,
            ),
        )
    prices = 0
    for p in rows("select security_id, price_date, price from security_prices"):
        if p["security_id"] in secs and F(p["price"]) > 0:
            v = F(p["price"])
            book.execute(
                "insert into prices values (?, ?, ?, ?, 'user:price', 'last', ?, ?)",
                (
                    gid("price", sec_guid[p["security_id"]], p["price_date"]),
                    sec_guid[p["security_id"]],
                    usd,
                    p["price_date"] + TIME,
                    v.numerator,
                    v.denominator,
                ),
            )
            prices += 1

    stock_acct = {}  # (db account id, db security id) -> GUID

    def stock(aid, sid):
        if (aid, sid) not in stock_acct:
            s = secs[sid]
            stock_acct[aid, sid] = account(
                gid("stock", acct[aid], sec_guid[sid]),
                s["name"],
                "MUTUAL" if s["security_type"] == "Mutual Fund" else "STOCK",
                acct[aid],
                sec_guid[sid],
                SHARE,
                *closed[aid],
            )
        return stock_acct[aid, sid]

    # --- transactions ------------------------------------------------------------------------
    tx = {t["id"]: t for t in rows("select * from transactions order by qdb_register_ref")}
    lines = defaultdict(list)
    for s in rows("select * from transaction_splits order by transaction_id, line_number"):
        lines[s["transaction_id"]].append(s)
    back = defaultdict(list)  # split parent id -> counterpart rows that point back at it
    for t in tx.values():
        if t["transfer_transaction_id"] in lines:
            back[t["transfer_transaction_id"]].append(t)

    def sp(account, value, qty=None, memo=None, action="", t=None):
        """Return one split: account GUID, USD value, quantity, memo, action, reconcile state."""
        state = STATE.get(t["cleared"], "n") if t is not None else "n"
        memo = (t["memo"] if t is not None and memo is None else memo) or ""
        return (account, value, value if qty is None else qty, memo, action, state)

    def cash(t, value=None):
        return sp(acct[t["account_id"]], F(t["amount"]) if value is None else value, t=t)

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
    # Row ids consumed; (parent id, line number) -> (counterpart row, its amount for the line).
    absorbed, line_cp = set(), {}
    for pidx, ls in lines.items():
        day, home = tx[pidx]["transaction_date"], tx[pidx]["account_id"]
        # Rows that point back at the split (by the line's own link first), then loose rows in
        # the line's account that name the split's account (a paycheck's 401(k) deposit).
        for pass_ in (0, 1, 2):
            for s in ls:
                if s["transfer_account_id"] is None or (pidx, s["line_number"]) in line_cp:
                    continue
                pool = back[pidx] if pass_ < 2 else loose[s["transfer_account_id"], day]
                for c in pool:
                    if (
                        c["id"] not in absorbed
                        and c["account_id"] == s["transfer_account_id"]
                        and F(c["amount"]) == -F(s["amount"])
                        and c["transaction_date"] == day
                        and (pass_ != 0 or c["id"] == s["transfer_transaction_id"])
                        and (pass_ != 2 or c["transfer_account_id"] == home)
                    ):
                        absorbed.add(c["id"])
                        line_cp[pidx, s["line_number"]] = c, -F(s["amount"])
                        break
        # Quicken keeps one row for several lines to the same account (principal plus extra
        # principal to a loan), for their sum.
        rest = defaultdict(list)
        for s in ls:
            if s["transfer_account_id"] is not None and (pidx, s["line_number"]) not in line_cp:
                rest[s["transfer_account_id"]].append(s)
        for aid, group in rest.items():
            total = sum(F(s["amount"]) for s in group)
            for c in back[pidx]:
                if (
                    c["id"] not in absorbed
                    and c["account_id"] == aid
                    and F(c["amount"]) == -total
                    and c["transaction_date"] == day
                ):
                    absorbed.add(c["id"])
                    line_cp.update(((pidx, s["line_number"]), (c, -F(s["amount"]))) for s in group)
                    group.clear()
                    break
            # A line and the one row there that names the split's account, amounts differing:
            # Quicken keeps each side's own amount, so the difference goes to Imbalance-USD.
            cands = [
                c
                for c in back[pidx] + loose[aid, day]
                if c["id"] not in absorbed
                and c["account_id"] == aid
                and c["transaction_date"] == day
                and c["transfer_account_id"] == home
            ]
            if len(group) == 1 and len(cands) == 1:
                absorbed.add(cands[0]["id"])
                line_cp[pidx, group[0]["line_number"]] = cands[0], F(cands[0]["amount"])
    paired = {t["id"] for t in tx.values() if partner(t)}
    linked = lambda t: t["id"] in paired or t["id"] in absorbed  # noqa: E731

    out = {}  # transaction GUID -> (row, description, splits)

    def emit(t, key, splits, why, description=None):
        """Record a transaction, balancing any remainder to Imbalance-USD."""
        rest = -sum(s[1] for s in splits)
        if rest:
            splits.append(sp(imbalance(), rest, t=t))
            warn[f"{why} (remainder in Imbalance-USD)"] += 1
        if splits:
            assert key not in out, f"duplicate transaction {key}"
            out[key] = (t, description or t["payee"] or "", splits)

    # Investment actions, in date order, so a stock split can scale the shares held before it.
    held = defaultdict(Fraction)  # (db account id, db security id) -> shares

    def shares_split(i, shares, value, action, base, sid=None):
        k = i["account_id"], sid or i["security_id"]
        held[k] += shares
        return sp(stock(*k), value, shares, action=action, t=base)

    claimed, moves = set(), set()  # register rows written here; rows of plain cash actions
    invs = rows("select * from investment_transactions order by transaction_date, register_key, id")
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
        shares, ia, sid = F(i["shares"]), F(i["investment_amount"]), i["security_id"]
        gross = c = -ia if kind == "RtrnCap" else ia  # the action's own cash effect
        out_leg = []  # the transfer when no account was named: cash from outside the file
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
                out_leg = [sp(untracked(), -leg, t=t)]
                warn[f"{kind} with no transfer account (cash in Untracked Transfers)"] += 1
        a = [cash(t, c)] if c else []
        key = gid("investment", t["qdb_register_ref"])
        what = f"{kind} {secs[sid]['name']}" if sid in secs else kind
        desc = t["payee"] or what
        if kind in SHARES_ONLY and shares != 0 and sid in secs:
            emit(t, key, [shares_split(i, shares, Fraction(0), kind, t)], what, desc)
        elif kind == "StkSplit" and shares > 0 and sid in secs:  # shares holds the ratio
            # Quicken splits every holding in the account with the security's symbol, such as
            # an ESPP lot entered as its own security.
            aid, sym = i["account_id"], secs[sid]["symbol"]
            same = {sid} | {
                s2 for a2, s2 in held if a2 == aid and sym and secs[s2]["symbol"] == sym
            }
            s = []
            for s2 in sorted(same, key=sec_guid.get):  # stable across exports
                added = Fraction(round(held[aid, s2] * (shares - 1) * SHARE), SHARE)
                if added or s2 == sid:
                    s.append(shares_split(i, added, Fraction(0), "Split", t, s2))
            emit(t, key, s, what, desc)
        elif kind in REINVEST and shares > 0 and ia >= 0 and sid in secs:
            # A money-market fund can reinvest a dividend under a cent: shares for $0.00.
            counter = cat.get(t["category_id"]) or investment_income()
            s = [shares_split(i, shares, ia, "Buy", t)] + ([sp(counter, -ia, t=t)] if ia else [])
            emit(t, key, s, what, desc)
        elif kind in TRADE and (shares != 0 or gross != 0) and sid in secs:
            # A buy or sale of 0 shares for cash changes the holding's cost basis only.
            value = -gross if gross * shares < 0 or shares == 0 else Fraction(0)
            if gross and not value:
                warn["trade cash and shares disagree in sign"] += 1
            action = "Buy" if shares > 0 or (shares == 0 and gross < 0) else "Sell"
            s = a + [shares_split(i, shares, value, action, t)] + out_leg
            emit(t, key, s, f"{kind} trade", desc)
        elif kind in INCOME | IX and gross != 0:
            counter = cat.get(t["category_id"]) or investment_income()
            s = a + [sp(counter, -gross, t=t)] + out_leg
            if shares and sid in secs:  # income paid in shares as well as cash
                s.append(shares_split(i, shares, Fraction(0), "Buy", t))
            emit(t, key, s, what, desc)
        elif a and kind not in SHARES_ONLY:  # a trade or income row without shares: plain cash
            counter = cat.get(t["category_id"])
            emit(t, key, a + ([sp(counter, -c, t=t)] if counter else []), f"{kind} row", desc)
        elif not x and kind not in SHARES_ONLY | {"StkSplit"}:
            warn[f"{kind} row with no shares or cash skipped"] += 1

    # Register rows: one transaction each, a linked pair or a split and its counterparts in one.
    order = lambda r: (r["transaction_date"], r["qdb_register_ref"])  # noqa: E731
    for t in tx.values():
        if t["id"] in absorbed or t["id"] in claimed:
            continue
        b = partner(t)
        if b and b["id"] in claimed:
            b = None
        if b and order(t) > order(b):
            continue  # the pair is written from its earlier row
        s, why = [cash(t)], "transfer without a matching row"
        if b:
            s.append(cash(b))
        elif t["id"] in lines:
            why = "split transfer line without a matching row"
            for ln in lines[t["id"]]:
                c, amount = line_cp.get((t["id"], ln["line_number"]), (None, None))
                if c is not None:
                    s.append(sp(acct[c["account_id"]], amount, t=c))
                    if amount != -F(ln["amount"]):
                        why = "split line and its transfer row disagree in amount"
                elif ln["transfer_account_id"] == t["account_id"]:  # an opening balance line
                    s.append(sp(opening(), -F(ln["amount"]), memo=ln["memo"], t=t))
                elif ln["transfer_account_id"] is None:
                    counter = cat.get(ln["category_id"])
                    if counter is None and F(ln["amount"]):
                        warn["uncategorized split line (in Uncategorized)"] += 1
                        counter = uncategorized()
                    if counter:
                        s.append(sp(counter, -F(ln["amount"]), memo=ln["memo"], t=t))
        elif t["transfer_account_id"] == t["account_id"] and t["transfer_transaction_id"] is None:
            s.append(sp(opening(), -F(t["amount"]), t=t))
        elif t["category_id"] in cat:
            s.append(sp(cat[t["category_id"]], -F(t["amount"]), t=t))
        elif t["transfer_account_id"] is not None:
            pass  # the other account has no row for it: the remainder goes to Imbalance-USD
        elif not F(t["amount"]):
            pass
        elif t["id"] in moves:  # an XIn, XOut or similar that names no account
            s.append(sp(untracked(), -F(t["amount"]), t=t))
            warn["cash move with no transfer account (in Untracked Transfers)"] += 1
        else:
            s.append(sp(uncategorized(), -F(t["amount"]), t=t))
            warn["uncategorized row (in Uncategorized)"] += 1
        emit(t, gid("transaction", t["qdb_register_ref"]), s, why)

    # --- write transactions --------------------------------------------------------------------
    scu = dict(book.execute("select guid, commodity_scu from accounts"))
    for key, (t, description, splits) in sorted(
        out.items(), key=lambda kv: kv[1][0]["transaction_date"]
    ):
        day = t["transaction_date"]
        book.execute(
            "insert into transactions values (?, ?, ?, ?, ?, ?)",
            (key, usd, t["number"] or "", day + TIME, entered, description),
        )
        slot(key, "date-posted", gdate=day.replace("-", ""))
        for n, (account_guid, value, qty, memo, action, state) in enumerate(splits):
            book.execute(
                "insert into splits values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, null)",
                (
                    gid(key, n),
                    key,
                    account_guid,
                    memo,
                    action,
                    state,
                    day + TIME if state == "y" else NOT_SET,
                    *num(value, CENT),
                    *num(qty, scu[account_guid]),
                ),
            )
    book.commit()
    counts = {
        "accounts": len(acct),
        "categories": len(cat),
        "securities": len(secs),
        "prices": prices,
        "transactions": len(out),
    }
    return counts, warn


def main():
    """Run the converter from the command line."""
    p = argparse.ArgumentParser()
    p.add_argument("sqlite")
    p.add_argument("out", help="new GnuCash book to write (SQLite); must not exist")
    a = p.parse_args()
    if os.path.exists(a.out):  # never overwrite: it may be a book someone has been working in
        sys.exit(f"{a.out} already exists; remove it or choose another name")
    db = sqlite3.connect(f"file:{a.sqlite}?mode=ro", uri=True)
    book = sqlite3.connect(a.out)
    counts, warn = convert(db, book)
    book.close()
    print(", ".join(f"{v} {k}" for k, v in counts.items()))
    for k, v in warn.items():
        print(f"warning: {v} x {k}", file=sys.stderr)


if __name__ == "__main__":
    main()
