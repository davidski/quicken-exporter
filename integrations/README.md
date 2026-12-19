# Integrations

These scripts read an export's SQLite file and load it into another app. They
are not part of the Windows bundle. Run them from the root of a source checkout.
They only read the export.

All three are experimental and best-effort. Each carries over accounts,
categories, transactions with their splits and transfers, and investment
activity, and the Sure script adds budgets. All three have been checked
against a real Quicken file and the synthetic test data, GnuCash in GnuCash 5
in Docker. Each comes
with a script that compares balances after conversion. None has been tested in
depth, and the apps change, so expect to adjust a script for your file or a
newer app version. Each section below lists what has and hasn't been checked.

| App | Status | Folder |
|---|---|---|
| [Sure](https://sure.am) | Experimental | [`sure/`](sure/) |
| [Monize](https://github.com/kenlasko/monize) | Experimental | [`monize/`](monize/) |
| [GnuCash](https://gnucash.org) | Experimental | [`gnucash/`](gnucash/) |

## Sure (experimental)

[Sure](https://github.com/we-promise/sure) is a self-hosted personal finance
app. `quicken_to_sure.py` writes Sure's NDJSON backup format, and Sure's own
importer loads it. It is experimental: it has been checked against one real
Quicken file, and Sure's format changes often. Expect to adjust it.

### What it imports

| Export | Sure |
|---|---|
| Accounts | Accounts. Banking and cash become depository accounts, and credit card, investment, loan, house, vehicle and other asset accounts map to Sure's matching types. Hidden and closed accounts are disabled. |
| Categories | Categories. Sure nests one level, so third-level categories go under their top-level parent as `Parent: Name`. |
| Tags, payees | Tags, merchants |
| Transactions and splits | Transactions with split lines |
| Linked transfers | Transfers, including transfers from a split line |
| Investment actions | Trades for buys, sells, reinvestments, share moves and stock splits. Cash transactions for income, cash moves and the cash side of `X` actions. |
| House, vehicle and other asset accounts | Valuations: the running balance on each day it changes. Sure values these accounts from valuations. |
| One budget | Monthly budgets with category amounts. A parent's Other and Everything Else lines are added together into the parent. |

### Limits

- **Dates.** Sure rejects entries 30 or more years old. Anything before
  `--start` (default: January 1, 29 years ago) is folded in. Banking rows go
  into each account's opening balance on the day before `--start`.
  Investment rows keep their amounts but are moved to `--start`.
- **Prices.** No security prices are imported, so Sure values holdings at
  trade prices. Cash balances and share counts match. Market values do not.
- **Transfers into house, vehicle and other asset accounts** keep only the
  paying side, because those accounts take valuations, not transactions.
- **Skipped:** investment actions with neither shares nor cash, transfer
  pairs whose two sides do not match to the cent, saved reports, attachments,
  scheduled transactions, lots and Home Inventory data. The converter prints
  a count for each skipped kind.
- **Currency:** everything is imported as USD.

### Run it

1. Start Sure with Docker. Use the `compose.example.yml` from Sure's latest
   release, which matches the `stable` image, and follow Sure's
   [Docker hosting guide](https://github.com/we-promise/sure/blob/main/docs/hosting/docker.md).
   Raise the import limits on both the `web` and `worker` services, because a
   long history passes Sure's defaults of 10 MB and 100,000 rows:

   ```yaml
   SURE_IMPORT_MAX_ROWS: 2000000
   SURE_IMPORT_MAX_NDJSON_SIZE_MB: 1000
   ```

2. Sign up in Sure. This creates your family, the household that the import
   goes into.

3. Convert the export:

   ```sh
   python3 integrations/sure/quicken_to_sure.py quicken.sqlite quicken.ndjson
   ```

   `--budget NAME` picks the Quicken budget (default: the one with the latest
   month), and `--start YYYY-MM-DD` sets the first dated entry.

4. Import it with Sure's importer, from the folder holding Sure's
   `compose.yml`:

   ```sh
   docker compose cp quicken.ndjson web:/tmp/quicken.ndjson
   docker compose exec -T -u root web chmod 644 /tmp/quicken.ndjson
   docker compose exec -T web bin/rails runner '
     f = Family.first
     pp Family::DataImporter.new(f, File.read("/tmp/quicken.ndjson")).import![:summary]
     f.sync_later'
   ```

   The import takes a few minutes. Sure then syncs every account in the
   background, which takes longer on a long history. Watch it at
   `/sidekiq` while signed in as an admin.

5. Once the syncs finish, compare balances with the export:

   ```sh
   python3 integrations/sure/compare_balances.py quicken.sqlite --compose-dir <sure-folder>
   ```

   It prints each account whose balance differs from the export (cash and share
   counts for investment accounts), then a count.

Import into an empty Sure family. Importing into one that already has data has not
been tested.

## Monize (experimental)

[Monize](https://github.com/kenlasko/monize) is a self-hosted personal finance
app with a native KMyMoney importer. `quicken_to_monize.py` writes a KMyMoney
file, plain `.xml` or gzipped `.kmy`, and Monize imports it with its own
importer. It is meant for a **mirror**: export nightly, upload the new file, and
Monize's sync adds and updates what changed. It is experimental: it has been
checked against one real Quicken file and the synthetic test, not against a
running Monize. Expect to adjust it.

### What it imports

| Export | KMyMoney file |
|---|---|
| Accounts | Accounts. Banking, cash, credit card, loan and asset-style accounts (house, vehicle, asset) map to the matching KMyMoney type, and savings accounts to savings. Loans are plain liabilities. Hidden and closed accounts are closed. |
| Investment accounts | An investment account, its `<name> (Brokerage)` cash account, which is the name Monize pairs on, and one stock account per security. |
| Categories | An income and expense tree, nested as in Quicken. |
| Payees, tags | Payees and tags |
| Transactions and splits | Transactions with splits and exact fractions. A linked transfer is one transaction with a split on each account, so is a split line's transfer, with its counterpart row folded into the parent. |
| Opening balances | A split against an `Opening Balances` equity account, which Monize folds into the account's opening balance. |
| Investment actions | Buys, sells and short sells (`Buy`), reinvestments (`Reinvest`), dividends, interest and other income (`Dividend`, `IntIncome`), share moves (`Add`, negative for removed) and stock splits (`Split`). Cash moves and the cash side of `X` actions are ordinary transfers to the brokerage account. |
| Securities, prices | Securities with their full price history, priced in USD |
| Scheduled transactions | Schedules, for every frequency except `Estimated Tax`: once, daily, weekly, twice a month, monthly, quarterly, twice a year, yearly and `Every n` days, weeks, months or years |
| Reconcile state | Each split's cleared or reconciled flag, and for a reconciled one the date of the first reconciliation that covers it |

### Ids stay the same between exports

Monize matches an upload to the earlier one by KMyMoney id, so an id must not
depend on the order of rows or on the export's own `id` columns. Ids come from
Quicken's record numbers instead:

| Thing | Id comes from |
|---|---|
| Account | `accounts.record_qid`. Its brokerage account and stock accounts add the suffix `B` or `S<security>`. |
| Category, tag | `qdb_handle` |
| Transaction | `qdb_register_ref`. A transfer between two accounts uses the lower of the two. |
| Security | `qdb_security_ref` |
| Schedule | `qdb_qid` |
| Payee | A hash of the payee text. Quicken has no payee record, so a payee renamed in Quicken is a new payee in Monize. |
| File | `kmm-id`, a UUID derived from the export's `source_name`. Use `--file-id` to set it. If it changes, Monize treats the upload as a different file. |

Keep `--file-id` fixed if the QDF's name may change. Converting the same export
twice gives the same bytes, and a new export only changes the rows whose data
changed, so a repeat upload is a no-op in Monize.
The export's documentation says Quicken handles are not guaranteed to be the
same in every export. This has only been checked within one export. If a
nightly upload ever shows every row as new, that is the cause.

### Limits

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
- **Unmatched transfers** (the other leg is missing, or is in the same account) are one
  split. Monize reports the transaction as having a single split. Split lines
  with no category and no matching transfer are left out, and Monize adds an
  uncategorized leg for the difference and warns. The converter prints a count
  of each.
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

### Run it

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

## GnuCash (experimental)

[GnuCash](https://gnucash.org) is a desktop double-entry accounting app.
`quicken_to_gnucash.py` writes a new GnuCash book in GnuCash's SQLite format,
which GnuCash opens directly. It uses only Python's standard library, so it
needs neither GnuCash nor piecash. It is experimental: it has been checked in
GnuCash 5.10 against the synthetic test data and one real Quicken file, whose
balances and share counts all matched. Expect to adjust it.

### What it imports

| Export | GnuCash book |
|---|---|
| Accounts | Accounts under `Assets` and `Liabilities`. Banking becomes Bank, cash becomes Cash, credit card becomes Credit Card and loan becomes Liability. Investment, house, vehicle and other asset accounts become Asset. Hidden and closed accounts are hidden. Closed accounts are not placeholders, because a placeholder can't hold transactions. |
| Categories | An income and expense tree under `Income` and `Expenses`, nested as in Quicken. A category takes its top-level category's income or expense type. Hidden categories are hidden. |
| Transactions and splits | Transactions with one split per account or category, memos, check numbers, and cleared (`c`) or reconciled (`y`) state. |
| Linked transfers | One transaction with a split in each account, including a split line's transfer, with its counterpart row folded into the parent. Also matched: the one row Quicken keeps for several split lines to the same account (principal and extra principal to a loan), and a row that names the split's account but has no link back (a paycheck's 401(k) deposit). |
| Opening balances | A split against `Equity:Opening Balances`, also for a split line that transfers to its own account. |
| Uncategorized | Rows and split lines with neither a category nor a transfer go to `Expenses:Uncategorized`, as Quicken reports them. |
| Securities, prices | Commodities with the ticker (or the name), full name and CUSIP field, and their full price history in USD. Mutual funds are in GnuCash's `FUND` namespace, other securities in a `Quicken` namespace. |
| Investment accounts | The Asset account holds the cash. Each security gets a child Stock or Mutual Fund account that holds its shares. |
| Investment actions | Buys, sells and short sells, reinvestments, income (dividends, interest, capital gains, return of capital, other income), shares added and removed, and stock splits, with share quantities. A stock split adds the shares that the ratio implies to every holding in the account with the security's symbol, such as an ESPP lot kept as its own security. A buy or sale of 0 shares changes the holding's cost only. Shares reinvested for $0.00 and income paid partly in shares keep their shares. Cash moves and the cash side of `X` actions are ordinary transfers. An action whose cash moves to or from no account (a `BoughtX`, `SoldX`, `XIn` or `XOut` with an empty transfer account, often a 401(k) contribution) is balanced against `Equity:Untracked Transfers`: the cash enters or leaves the file. |

### Limits

- **New book only.** The converter writes a new file and refuses to
  overwrite one. It cannot update a book you have changed in GnuCash.
- **Imbalance-USD** holds only what the export can't explain, as GnuCash does
  for an unbalanced entry: a transfer whose other account has no row for it,
  and a split line whose row in the other account has a different amount (each
  account keeps its own amount, and the difference is the imbalance). The
  converter prints a count of each, and of the rows it puts in
  `Uncategorized` and `Untracked Transfers`. Both check scripts print
  Imbalance-USD's balance and how many transactions touch it.
- **Transfer dates.** A transfer whose two legs have different dates is one
  transaction on the earlier date, so the other account's balance changes a
  few days early.
- **Investment income** goes to its category when the register row has one,
  and otherwise to `Income:Investment Income`, because Quicken's investment
  rows usually have none.
- **Cost basis and gains.** Added and removed shares carry no cost, and a
  sale's value is its proceeds. The book has no lots, so it records no
  realized gains; GnuCash's Lot Viewer can assign lots and record them. Share
  counts and cash match the export. Gains and cost basis do not.
- **Commissions** are part of the trade's amount, not a separate fee split.
- **Order within a day.** Investment actions are replayed in date order, then
  in register order. The shares a stock split adds can differ if a split and
  a trade of the same security fall on the same day.
- **Reconcile dates.** A reconciled split's reconcile date is its posting date,
  because Quicken does not store when each transaction was reconciled.
- **Skipped:** tags (GnuCash has none), budgets, scheduled transactions, saved
  reports, attachments, notes and flags, lots, loan terms, credit limits,
  Home Inventory data, and investment actions with neither shares nor cash.
- **Currency:** everything is USD.

### Run it

1. Convert the export:

   ```sh
   python3 integrations/gnucash/quicken_to_gnucash.py quicken.sqlite quicken.gnucash
   ```

2. Check the book against the export:

   ```sh
   python3 integrations/gnucash/compare_balances.py quicken.sqlite quicken.gnucash
   ```

   It adds up every account's splits from the book's tables and prints each
   account balance and holding that differs from the export, then a count,
   then Imbalance-USD's balance and the number of transactions in it.

3. Open `quicken.gnucash` in GnuCash with **File > Open**.

To check the book in GnuCash itself without installing it, run
`integrations/gnucash/docker/run.sh` with Docker. It builds a GnuCash 5 image,
converts the synthetic test export (or the export you pass), runs
`compare_balances.py`, opens the book read-only with GnuCash's Python bindings,
and compares GnuCash's own balances, share counts and posting dates with the
export. Then it runs the Balance Sheet report with `gnucash-cli`.
