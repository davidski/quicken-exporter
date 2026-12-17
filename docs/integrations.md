# Integrations

Scripts in [`integrations/`](../integrations/) read an export's SQLite file and
load it into another app. They are not part of the Windows bundle; run them from
a source checkout. They only read the export.

| App | Status | Folder |
|---|---|---|
| [Sure](https://sure.am) | Experimental | [`integrations/sure/`](../integrations/sure/) |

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
