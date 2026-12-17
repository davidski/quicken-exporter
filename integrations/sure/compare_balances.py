#!/usr/bin/env python3
"""Compare Sure's synced balances with Quicken's, per account.

Usage: compare_balances.py quicken.sqlite [--compose-dir DIR]

DIR is the folder holding Sure's compose.yml (default: the current folder).
Banking-type accounts: balance. Investment accounts: cash balance and share totals
(market value differs until Sure has security prices).
"""

import argparse
import json
import sqlite3
import subprocess
from collections import defaultdict

RUBY = r"""
out = Account.includes(:accountable).map do |a|
  h = a.current_holdings rescue a.holdings.where(date: a.holdings.maximum(:date))
  { name: a.name, type: a.accountable_type, balance: a.balance.to_f, cash: a.cash_balance.to_f,
    shares: h.group_by { |x| x.security.ticker }.transform_values { |v| v.sum(&:qty).to_f } }
end
puts "JSON" + out.to_json
"""

args = argparse.ArgumentParser()
args.add_argument("sqlite")
args.add_argument("--compose-dir", default=".")
args = args.parse_args()

sure_raw = subprocess.run(
    ["docker", "compose", "exec", "-T", "web", "bin/rails", "runner", RUBY],
    cwd=args.compose_dir,
    capture_output=True,
    text=True,
    check=True,
).stdout
sure = {a["name"]: a for a in json.loads(sure_raw.split("JSON", 1)[1])}

db = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)
bad = 0
for aid, name, typ in db.execute("select id, name, account_type from accounts order by name"):
    s = sure.get(name)
    if s is None:
        print(f"MISSING  {name}")
        bad += 1
        continue
    if typ == "Investing":
        row = db.execute(
            "select cash_balance_numeric from investment_account_balances where account_id = ? "
            "order by balance_date desc limit 1",
            (aid,),
        ).fetchone()
        q_cash = row[0] if row else 0.0
        q_shares = defaultdict(float)
        for sym, sid, sh in db.execute(
            "select s.symbol, p.security_id, p.shares_numeric from investment_position_balances p "
            "join securities s on s.id = p.security_id where p.account_id = ? and p.next_balance_date is null",
            (aid,),
        ):
            if abs(sh) > 1e-6:
                q_shares[(sym or f"Q{sid}").upper()] += sh
        s_shares = {k: v for k, v in s["shares"].items() if abs(v) > 1e-6}
        share_diff = {
            k: (round(q_shares.get(k, 0), 4), round(s_shares.get(k, 0), 4))
            for k in set(q_shares) | set(s_shares)
            if abs(q_shares.get(k, 0) - s_shares.get(k, 0)) > 1e-3
        }
        ok = abs(q_cash - s["cash"]) < 0.01 and not share_diff
        if not ok:
            bad += 1
            print(
                f"DIFF     {name}: cash quicken {q_cash:.2f} sure {s['cash']:.2f}; shares (quicken, sure) {share_diff}"
            )
    else:
        q_bal = (
            db.execute(
                "select sum(cast(amount as real)) from transactions where account_id = ? "
                "and transaction_date <= date('now', 'localtime')",
                (aid,),
            ).fetchone()[0]
            or 0.0
        )
        if s["type"] in ("CreditCard", "Loan"):
            q_bal = -q_bal
        if abs(q_bal - s["balance"]) >= 0.01:
            bad += 1
            print(f"DIFF     {name}: quicken {q_bal:.2f} sure {s['balance']:.2f}")
print(f"{len(sure)} accounts in Sure, {bad} differ")
