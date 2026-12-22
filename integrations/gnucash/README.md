# GnuCash integration (experimental)

See [integrations](../README.md) for what these scripts share.

[GnuCash](https://gnucash.org) is a desktop double-entry accounting app.
`quicken_to_gnucash.py` writes a new GnuCash book in GnuCash's SQLite format,
which GnuCash opens directly. It uses only Python's standard library, so it
needs neither GnuCash nor piecash. It is experimental: it has been checked in
GnuCash 5.10 against the synthetic test data and one real Quicken file, whose
balances and share counts all matched. Expect to adjust it.

## What it imports

| Export                  | GnuCash book                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Accounts                | Accounts under `Assets` and `Liabilities`. Banking becomes Bank, cash becomes Cash, credit card becomes Credit Card and loan becomes Liability. Investment, house, vehicle and other asset accounts become Asset. Hidden and closed accounts are hidden. Closed accounts are not placeholders, because a placeholder can't hold transactions.                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Categories              | An income and expense tree under `Income` and `Expenses`, nested as in Quicken. A category takes its top-level category's income or expense type. Hidden categories are hidden.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Transactions and splits | Transactions with one split per account or category, memos, check numbers, and cleared (`c`) or reconciled (`y`) state.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Linked transfers        | One transaction with a split in each account, including a split line's transfer, with its counterpart row folded into the parent. Also matched: the one row Quicken keeps for several split lines to the same account (principal and extra principal to a loan), and a row that names the split's account but has no link back (a paycheck's 401(k) deposit).                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Opening balances        | A split against `Equity:Opening Balances`, also for a split line that transfers to its own account.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Uncategorized           | Rows and split lines with neither a category nor a transfer go to `Expenses:Uncategorized`, as Quicken reports them.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Securities, prices      | Commodities with the ticker (or the name), full name and CUSIP field, and their full price history in USD. Mutual funds are in GnuCash's `FUND` namespace, other securities in a `Quicken` namespace.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Investment accounts     | The Asset account holds the cash. Each security gets a child Stock or Mutual Fund account that holds its shares.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Investment actions      | Buys, sells and short sells, reinvestments, income (dividends, interest, capital gains, return of capital, other income), shares added and removed, and stock splits, with share quantities. A stock split adds the shares that the ratio implies to every holding in the account with the security's symbol, such as an ESPP lot kept as its own security. A buy or sale of 0 shares changes the holding's cost only. Shares reinvested for $0.00 and income paid partly in shares keep their shares. Cash moves and the cash side of `X` actions are ordinary transfers. An action whose cash moves to or from no account (a `BoughtX`, `SoldX`, `XIn` or `XOut` with an empty transfer account, often a 401(k) contribution) is balanced against `Equity:Untracked Transfers`: the cash enters or leaves the file. |

## Limits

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

## Run it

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
