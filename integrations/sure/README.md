# Sure integration (experimental)

See [integrations](../README.md) for what these scripts share.

[Sure](https://github.com/we-promise/sure) is a self-hosted personal finance
app. `quicken_to_sure.py` writes Sure's NDJSON backup format, and Sure's own
importer loads it. It is experimental: it has been checked against one real
Quicken file, and Sure's format changes often. Expect to adjust it.

## What it imports

| Export                                  | Sure                                                                                                                                                                                                             |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Accounts                                | Accounts. Banking and cash become depository accounts, and credit card, investment, loan, house, vehicle and other asset accounts map to Sure's matching types. Hidden and closed accounts are disabled.         |
| Categories                              | Categories. Sure nests one level, so third-level categories go under their top-level parent as `Parent: Name`.                                                                                                   |
| Tags, payees                            | Tags, merchants                                                                                                                                                                                                  |
| Transactions and splits                 | Transactions with split lines                                                                                                                                                                                    |
| Linked transfers                        | Transfers. See [Transfers](#transfers) for how the two sides are found.                                                                                                                                          |
| Investment actions                      | Trades for buys, sells, reinvestments, share moves and stock splits. Cash transactions for income, cash moves and the cash side of `X` actions. Income with no category goes to an `Investment Income` category. |
| House, vehicle and other asset accounts | Valuations: the running balance on each day it changes. Sure values these accounts from valuations.                                                                                                              |
| One budget                              | Monthly budgets with category amounts. A parent's Other and Everything Else lines are added together into the parent.                                                                                            |

## Transfers

Sure links two transactions in different accounts whose amounts are exactly
opposite and at most 30 days apart. The converter finds the other side of a
transfer this way:

- **Rows** link to the row they point at, even when the two are dated a few
  days apart. The cash side of an `X` action links even when its own register
  row nets to 0.00, such as an `IntIncX` paid out on the same day.
- **Split lines** link to the row the line points at, then to a row on the same
  day that points back at the split, then to a row on the same day that only
  names the split's account. A 401(k) deposit for a paycheck line is often
  recorded that last way.
- **Several split lines to one account** that Quicken keeps as one row for their
  sum, such as principal and extra principal to a loan, become one split line,
  `Principal + Extra principal`, linked to that row.

A transfer that can't be linked keeps a transfer kind, as in Quicken, so it
stays out of income and spending. Sure has no equity or holding account to put
the other side in, so the kind is the closest match. The converter prints a
count of each case:

- The other side is not imported (a house, vehicle or other asset account, or a
  row before `--start`), or its amount differs: the leg keeps
  `funds_movement`, or Sure's own kind for a payment out to a loan, credit card
  or investment account.
- A row or split line whose transfer account is its own account is an opening
  balance: `funds_movement`.
- Cash that an `X` action (`BoughtX`, `SoldX`, `XIn`, `XOut`, and others) moves
  to or from no account came from outside the file, for example payroll
  contributions to a 401(k): `funds_movement`.

A row or split line with no category and no transfer stays uncategorized, in
Sure's own Uncategorized, which is how Quicken reports it.

## Investments

- A stock split scales every holding in the account with the security's
  symbol, because Sure merges securities by ticker. Holdings in other accounts
  are not changed.
- A reinvestment of under a cent (shares for $0.00) and a dividend paid in
  shares as well as cash add their shares at no cost.
- A buy or sale of 0 shares for cash becomes a 0-share trade: it moves cash
  only, as Sure does for cash-only investment events. Sure keeps cost basis in
  lots, so it can't add the amount to the holding's cost basis.

## Limits

- **Dates.** Sure rejects entries 30 or more years old. Anything before
  `--start` (default: January 1, 29 years ago) is folded in. Banking rows go
  into each account's opening balance on the day before `--start`.
  Investment rows keep their amounts but are moved to `--start`.
- **Prices.** No security prices are imported, so Sure values holdings at
  trade prices. Cash balances and share counts match. Market values do not.
- **Transfers into house, vehicle and other asset accounts** keep only the
  paying side, because those accounts take valuations, not transactions. That
  side keeps a transfer kind.
- **Transfers Sure can't link** (amounts that differ, more than 30 days apart,
  0.00) are imported unlinked, with a transfer kind.
- **Skipped:** investment actions with neither shares nor cash, saved reports, attachments,
  scheduled transactions, lots and Home Inventory data. The converter prints
  a count for each skipped kind.
- **Currency:** everything is imported as USD.

## Run it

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
