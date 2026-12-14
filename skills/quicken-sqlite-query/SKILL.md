---
name: quicken-sqlite-query
description: Query user-selected SQLite databases containing Quicken extracts for transactions, accounts, budgets, reports, and related ledger data. Use for read-only inspection or financial analysis of an existing extract; never query a network-mounted (non-local) extract directly (cache it first). Do not use for editing Quicken files or reverse-engineering protected QDF files.
---

# Quicken SQLite Query

## Rules

1. **Read-only.** Never modify the database or source evidence. Do not run
   `INSERT`, `UPDATE`, `DELETE`, `REPLACE`, `MERGE`, DDL, `VACUUM`, `ANALYZE`,
   `REINDEX`, or a write-capable pragma. Open SQLite with
   `file:/absolute/path/export.sqlite?mode=ro&immutable=1` or `sqlite3 -readonly`.
   Refuse database changes and offer a read-only alternative.
2. **Resolve and cache the database first.** Prefer a user-provided path, then
   `QUICKEN_DB_PATH`. If neither exists, ask for a path or search only an
   explicitly agreed scope; never search broad personal storage. Confirm the
   selected file is the intended SQLite extract before querying it. Never query
   the network-mounted (non-local) file directly: run `scripts/cache_sqlite.py`
   on it and query only the printed local path (see Network snapshot).
3. **Validate the extract.** On one read-only connection, inspect
   `PRAGMA database_list`, `PRAGMA quick_check` (or `integrity_check`),
   `sqlite_master`, relevant schemas, and `metadata`.
   - Record the SQLite and schema versions, source format and name,
     `export_date` (`extract_date` before schema 50), `source_as_of`, row counts, optional tables,
     budget and report counts, FI/register links, and balance provenance.
   - `export_date` is the date the database was
     written. `source_as_of` is the source QDF's modification time. Neither is
     the end of the data's date coverage.
   - Report fields the extract does not have.
4. **Use the right ledger.** Use `transactions` as the register-first surface
   for ordinary analysis and `transactions.payee` for displayed payees. Use
   `fi_transactions` only for download-specific data or explicit reconciliation
   through `register_transaction_id`; use `investment_transactions` for native
   shares, prices, types, and transfer metadata, and `transactions.amount` for the
   cash effect of investment rows. Never union or deduplicate these families by
   date and amount.
5. **Keep identifiers distinct.** Join ordinary foreign keys through
   `accounts.id`. Use native `accounts.qdb_handle` for QDB references, report
   filters, budget/category references, and
   `investment_transactions.transfer_account_qdb_handle` (`transfer_account`
   before schema 50);
   it is not stable across exports.
6. **Respect account and transaction semantics.**
   - Accounts: exclude closed and separate accounts by default with
     `a.is_closed = 0 AND a.is_separate = 0`. When the user opts into one of
     those classes, remove only that predicate.
   - From schema 55, use `account_subtype`, `ira_type` and `is_tax_deferred`
     instead of guessing from account names. Credit card limits are in
     `credit_limit_cents`. See the schema reference for missing values.
   - Schema 66+ `is_positions_only = 1` investment accounts take holdings from
     reported positions; share and cost figures computed from their
     transactions may not match Quicken. `fi_bid` groups accounts by institution.
   - Flags: treat `is_*` and `is_backfill_cash` as booleans, and `NULL` as
     unknown. Decode budget `flags` as a bitmask.
   - Splits: aggregate split rows and exclude the `--Split--` parent. For
     unsplit transactions, use the transaction row.
   - Categories (schema 58+): `categories.description` is the description,
     `group_name` is the resolved category group when available (correct from
     schema 65, which adds `category_groups`, budget group names and loan
     tables; see the reference), and
     `tax_line_item_ref` is a numeric tax reference; `tax_line_item_label` (schema
     60+) is its displayed label, `NULL` when the export had no tax schedule or the
     reference is unknown. These fields may be `NULL` for non-native exports or
     unresolved references. On schema 61+, `categories.is_hidden` is 1 when the
     category is hidden in Quicken's Category List and is always 0 or 1. Hidden
     categories remain in the export.
     Resolve a bracketed transfer category through
     `transfer_account` before calling it missing. On schema 33+, join through
     `category_id` and roll up through `categories.parent_id` and `depth`, not
     name prefixes.
   - Transfers: on schema 35+, pair transfer legs with
     `transfer_transaction_id`. On schema 37+, a transfer line inside a split
     uses `transaction_splits.transfer_transaction_id`, which is `NULL` when
     the pairing is ambiguous.
   - Older extracts: fall back to the text columns, and say so.
7. **Use effective balances.** For an as-of date, bind `:account_name` and
   ISO `:as_of_date`, validate the date, and apply both interval boundaries.
   Allow a null `balance_date` only for the initial banking interval of an
   extract before schema 50 (schema 50+ has none); never
   substitute a future balance. Use integer banking cents for arithmetic and
   divide by `100.0` only for display. Use investment account totals and
   position periods for their respective results, and report unanchored cash
   provenance when present.
8. **Disambiguate budgets and limit report claims.** Enumerate budget coverage
   before reading amounts; if multiple budgets overlap the requested range, ask
   the user to choose. Preserve category hierarchy: parent categories carry
   a rollup row (`flags & 0x0020`) alongside their own-amount row. The rollup
   is computed from the parent's rows and those of its in-budget descendants
   and is not additive with them, so exclude rollup rows before summing (see the
   reference). Saved reports may lack
   date, grouping, subtotal, or filter semantics; reproduce them only when the
   requested semantics are confirmed.
9. **Preserve precision and unknowns.** Prefer integer cents (`*_cents`, e.g.
   `amount_cents`, schema 41+) or exact decimal text for totals; `*_numeric`
   generated columns are query conveniences. Do not
   place undated rows into as-of calculations or turn missing dates, prices,
   categories, or cleared values into false/zero.
10. **Reuse the connection.** Keep one persistent read-only SQLite connection
    for the interactive task. Reopen only after a connection error, database
    replacement, or explicit refresh request, then revalidate the schema.

## Supported schema

The extract normally contains these table families; inspect the actual schema
before using them and report deliberate differences:

- Core: `accounts`, `orphaned_accounts`, `transactions`,
  `transaction_splits`, `categories`, `tags`, `metadata`
- Notes and attachments (schema 56+): `transaction_notes`,
  `transaction_attachments`
- FI and investment: `fi_transactions`, `investment_transactions`,
  `securities`, `security_prices`, `security_lot_sales` (schema 68+; `lot_assignments` in 59–67)
- Scheduled: `scheduled_transactions`, `scheduled_transaction_splits`
  (upcoming bills/deposits; not posted ledger rows)
- Balances: `banking_account_balance_periods`,
  `investment_account_balance_periods`,
  `investment_position_balance_periods`
- Plans and reports: `budgets`, `reports`, `report_components`,
  `report_filter_groups`, `report_filter_values`, `report_readable`
- Paycheck definitions: `paychecks`, `paycheck_items`
- Optional convenience views: `banking_account_balance_intervals`,
  `investment_account_balance_intervals`,
  `investment_position_balance_intervals`, `budget_analytics`,
  `unpaired_transfers` (transfer rows with no linked other leg; may hold a
  residue of historical or zero-amount rows, so compare against a prior extract
  rather than expecting zero)

Exports write `schema_version` 68; the saved-report tables always exist and are
empty when the source has none. Rows have no guaranteed order (before schema 50,
`transactions` happened to come back newest-first), so always use `ORDER BY`. Schema 43+ tables are `STRICT` and need SQLite
3.37 or later. Native exports fill `transactions.tag` and
`transaction_splits.tag` from the `tags` catalog. The catalog includes `qdb_handle`,
`is_hidden` (0 or 1), and optional `description` (NULL when absent). A report's tag selection is stored in
`report_filter_values` by native handle and name; map it to `tags` by hand and
state the mapping used.

Read [references/schema-and-semantics.md](references/schema-and-semantics.md)
for the column map and focused query patterns.

## Effective-dated balances

Use bound `:account_name` and ISO `:as_of_date` parameters, validate the date,
and apply both effective-date boundaries. Never substitute a future balance;
if no effective row exists, report that the extract has no balance for that
account/date. See the reference for the SQL pattern and position lookup.

## Investment flows and performance

For cash effects, use `transactions.amount` on investment rows: in native exports,
`Bought`, `SoldX`, and `Removed` are negative or zero. `investment_transactions.transaction_amount`
is not the cash effect for `SoldX`, `Removed`, `Added`, or `BoughtX`.

`investment_transactions` may not contain every cash movement in an investment
account. Income, fees and some transfers can exist only in `transactions`. For
external flows or performance, read the cash-side `transactions` rows too, and
reconcile against `investment_transactions` by `transaction_id`. Don't call a
purchase unfunded until you've checked the register for that account and date.

Stored investment values and `security_prices` can be stale, so don't use them
as market values without checking their dates. Value holdings as shares from the
effective position rows × dated closes from a market data source, at both the
start and end dates. Also check for:

- Deposits categorized as a transfer to their own account, which can be real
  inflows.
- Transfers between accounts whose amounts reflect cost basis rather than market
  value. Check that shares carry over instead.
- Unusually high implied returns, which should trigger a search for missing
  flows before reporting.

## Query workflow

1. Resolve, validate, and if needed snapshot the exact database path.
2. Establish one read-only connection; inspect schema, provenance, and relevant
   representative rows without exposing unrelated financial data.
3. Choose the narrowest ledger/table query, applying account, split, transfer,
   date, and source-family rules.
4. Validate the result with an independent grouping or reconciliation (for
   transfer-sensitive totals, check `unpaired_transfers` when present and compare
   its count with a prior extract); state
   date coverage, exclusions, assumptions, and optional-data limits.
5. Return only the needed rows or aggregates, enough evidence to reproduce any
   non-obvious classification, and clear distinctions between facts and
   Quicken-semantic assumptions.

## Network snapshot

For a network-mounted (non-local) extract, resolve the bundled helper and
run it once with the exact path to the found database:

```sh
python3 /path/to/quicken-sqlite-query/scripts/cache_sqlite.py \
  "/absolute/path/to/found/quicken.sqlite"
```

If the database is local, skip the helper and use the found path. Otherwise,
use the path printed on standard output as the only SQLite path for the task.
The helper reuses a cache only when the source and SQLite sidecar signatures
match, uses SQLite's read-only backup API when `-wal`, `-shm`, or `-journal`
exists, and rejects a source that changes during its bounded snapshot retries.
Open the selected file read-only and keep the same connection for the task.
