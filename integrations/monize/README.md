# Monize integration (experimental)

See [integrations](../README.md) for what these scripts share.

[Monize](https://github.com/kenlasko/monize) is a self-hosted personal finance
app with a native KMyMoney importer. `quicken_to_monize.py` writes a KMyMoney
file, plain `.xml` or gzipped `.kmy`, and Monize imports it with its own
importer. It is meant for a **mirror**: export nightly, upload the new file, and
Monize's sync adds and updates what changed. It is experimental: it has been
checked against one real Quicken file and the synthetic test, and that file has
been read by Monize's own parser, but not imported into a running Monize. Expect
to adjust it. The file is in KMyMoney's format, but it has not been opened in
KMyMoney itself.

## What it imports

| Export                     | KMyMoney file                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Accounts                   | Accounts. Banking, cash, credit card, loan and asset-style accounts (house, vehicle, asset) map to the matching KMyMoney type, and savings accounts to savings. Loans are plain liabilities. Hidden and closed accounts are closed.                                                                                                                                                                                                                                                                                                                |
| Investment accounts        | An investment account, its `<name> (Brokerage)` cash account, which is the name Monize pairs on, and one stock account per security.                                                                                                                                                                                                                                                                                                                                                                                                               |
| Categories                 | An income and expense tree, nested as in Quicken.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Payees, tags               | Payees and tags                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Transactions and splits    | Transactions with splits and exact fractions. A linked transfer is one transaction with a split on each account, dated by the earlier leg when Quicken dates the two legs apart. A split line's transfer is in the same transaction, with its counterpart row folded into the parent. That row may stand for several lines to one account (principal and extra principal to a loan), or be a deposit with no link back that names the split's account (a paycheck's deposit to a retirement plan).                                                 |
| Opening balances           | A split against an `Opening Balances` equity account, which Monize folds into the account's opening balance. A split line that transfers to its own account is a split against it too. Monize folds only a two-split transaction, so in a split transaction it is an `Opening Balances` category leg.                                                                                                                                                                                                                                              |
| Investment actions         | Buys, sells and short sells (`Buy`), reinvestments (`Reinvest`, a reinvestment of under a cent too: shares for $0.00), dividends, interest and other income (`Dividend`, `IntIncome`, with any shares the row also carries), share moves (`Add`, negative for removed) and stock splits (`Split`). A stock split also splits every other holding in the same account with that symbol, such as an ESPP lot kept as its own security, as Quicken does. Cash moves and the cash side of `X` actions are ordinary transfers to the brokerage account. |
| Cash from outside the file | An `X` action or cash move whose transfer account is empty moves cash in or out of the file. Its cash side is an `Untracked Transfers` equity account. Monize imports such a trade as shares and cost with no cash movement (`tradeFundedFromEquity`), and a cash move as a row in an `Untracked Transfers` category, or as the opening balance when it is the account's first transaction.                                                                                                                                                        |
| Securities, prices         | Securities with their full price history, priced in USD                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Scheduled transactions     | Schedules, for every frequency except `Estimated Tax`: once, daily, weekly, twice a month, monthly, quarterly, twice a year, yearly and `Every n` days, weeks, months or years                                                                                                                                                                                                                                                                                                                                                                     |
| Reconcile state            | Each split's cleared or reconciled flag, and for a reconciled one the date of the first reconciliation that covers it. An export without reconciliation history gives the flag only.                                                                                                                                                                                                                                                                                                                                                               |

## Ids stay the same between exports

Monize matches an upload to the earlier one by KMyMoney id, so an id must not
depend on the order of rows or on the export's own `id` columns. Ids come from
Quicken's record numbers instead:

| Thing         | Id comes from                                                                                                                                             |
| ------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Account       | `accounts.record_qid`. Its brokerage account and stock accounts add the suffix `B` or `S<security>`.                                                      |
| Category, tag | `qdb_handle`                                                                                                                                              |
| Transaction   | `qdb_register_ref`. A transfer between two accounts uses the lower of the two. A stock split of a second holding with the same symbol adds `s<security>`. |
| Security      | `qdb_security_ref`                                                                                                                                        |
| Schedule      | `qdb_qid`                                                                                                                                                 |
| Payee         | A hash of the payee text. Quicken has no payee record, so a payee renamed in Quicken is a new payee in Monize.                                            |
| File          | `kmm-id`, a UUID derived from the export's `source_name`. Use `--file-id` to set it. If it changes, Monize treats the upload as a different file.         |

Keep `--file-id` fixed if the QDF's name may change. Converting the same export
twice gives the same bytes, and a new export only changes the rows whose data
changed, so a repeat upload is a no-op in Monize.
The export's documentation says Quicken handles are not guaranteed to be the
same in every export. This has only been checked within one export. If a
nightly upload ever shows every row as new, that is the cause.

## Limits

- **Currency:** everything is USD, and so is the base currency.
- **Commissions.** A trade's total includes its commission. There is no separate
  fee. Monize's cost basis matches Quicken's, but its commission column is empty.
- **Cost basis on share moves.** Added and Removed shares carry no cost, as in
  KMyMoney. Monize pairs an Added and a Removed of the same security, date and
  quantity into a transfer that keeps the basis, and reports the others.
- **Investment income** has no category, because Quicken's investment rows have
  none. Where a row has one, it is kept.
- **Cash effect.** An investment action's cash effect is its
  `investment_amount`, not the register row's amount, which can differ: some
  sales show proceeds in the register but leave cash unchanged.
- **Uncategorized rows** (no category and no transfer in Quicken) are one
  split, which Monize imports with no category, as Quicken shows them. Monize
  warns that the transaction has a single split. Split lines with no category
  are left out, and Monize adds an uncategorized leg for them and warns. $0.00
  lines and rows are not counted. The converter prints a count of each.
- **Unmatched transfers** (no row in the other account) are one split, or, for a
  split line, part of Monize's uncategorized leg. When a paycheck's transfer
  line and the deposit it went to disagree in amount, both keep their own
  amount and Monize's uncategorized leg holds the difference. The converter
  prints a count of each.
- **Cost-basis changes.** Quicken records a cost-basis change as a buy or sale
  of 0 shares. Monize has no such change: it imports a 0-share trade as cash
  only and flags its value as unexplained. The converter writes it as a plain
  cash row in the brokerage account, with no category, and prints a count.
- **Order within a day.** Monize replays a day's investment rows in id order,
  which here is the register reference, not Quicken's register position. A
  stock split and a buy on the same day may replay in a different order.
- **Oversold holdings.** The export's own position series stops at zero when
  sales exceed the shares held. The file keeps the negative count, so such a
  holding differs from `compare_balances.py` by that amount.
- **Skipped:** budgets, saved reports, attachments, lots, Home Inventory data,
  loan terms, credit limits, institutions, reconciliation history, and
  schedules with the `Estimated Tax` frequency. The
  converter prints a count for each skipped row it can count.

## Run it

1. Convert the export:

   ```sh
   python3 integrations/monize/quicken_to_monize.py quicken.sqlite quicken.kmy
   ```

   A `.kmy` name writes gzip, anything else plain XML. Add `--file-id <uuid>` to
   pin the file's identity.

2. Optionally check the file against the export:

   ```sh
   python3 integrations/monize/compare_balances.py quicken.sqlite quicken.kmy
   ```

   It adds up every account's splits the way KMyMoney does and prints each
   account balance, brokerage cash balance and holding that differs from the
   export, then a count. It checks the file, not Monize.

3. In Monize, open Import, choose KMyMoney and upload the file. The first
   upload imports everything. Later uploads of a fresh export add new
   transactions and update changed ones. See Monize's own
   [sync notes](https://github.com/kenlasko/monize/blob/main/docs/specs/kmymoney-sync.md)
   for what a sync keeps, reports and never deletes. A transaction edited in
   Monize is kept as it is, and one deleted in Quicken stays in Monize.

Import into an empty Monize profile the first time. A profile that already has
KMyMoney data without sync keys needs Monize's start-fresh option.
