---
name: quicken-sqlite-query
description: "Use when answering questions from a Quicken SQLite extract (QUICKEN_DB_PATH or a user-given .sqlite export): spending, transactions, splits, categories, transfers, account balances, investments and lots, budgets, scheduled bills, paychecks, saved reports, data-quality checks (uncategorized, duplicates, stale accounts), or recurring charges and price increases. Not for editing Quicken files or reverse-engineering QDF files."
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
     `export_date`, `source_as_of`, row counts, budget and report counts,
     download/register links, and balance provenance.
   - `export_date` is the date the database was
     written. `source_as_of` is the source QDF's modification time. Neither is
     the end of the data's date coverage.
   - Check `metadata.export_status` first. If it is `degraded`, the export
     skipped rows it could not resolve: read `export_issues` and report totals
     for the accounts listed there as incomplete.
   - If `schema_version` is not 98, say that this skill's table and column
     names may not match, and check the actual schema before every query.
4. **Use the right ledger.** Use `transactions` as the register-first surface
   for ordinary analysis and `transactions.payee` for displayed payees. Use
   `transaction_downloads` only for download-specific data or explicit reconciliation
   through `register_transaction_id`; use `investment_transactions` for native
   shares, prices, types, and transfer metadata, and its three cash legs for the
   cash effect of investment rows (see Investment flows). Never union or deduplicate these families by
   date and amount.
5. **Keep identifiers distinct.** Join through the `*_id` foreign keys, such
   as `investment_transactions.transfer_account_id` → `accounts.id`. Native
   `qdb_handle` values are for tracing rows back to Quicken and for report
   filters. A handle is unique only within its own table (`tags.qdb_handle` is
   not declared unique): an account, a category and a paycheck can share one.
   Resolve budget targets through `budget_lines`, not by joining
   `target_qdb_handle`. Handles are not stable across exports.
6. **Respect account and transaction semantics.**
   - Accounts: exclude closed and separate accounts by default with
     `a.is_closed = 0 AND a.is_separate = 0`. When the user opts into one of
     those classes, remove only that predicate.
   - Use `account_subtype`, `ira_type` and `is_tax_deferred`
     instead of guessing from account names. Credit card limits are in
     `credit_limit_cents`, and the user's account description in
     `description`. See the schema reference for missing values.
   - `is_positions_only = 1` investment accounts take holdings from
     reported positions; share and cost figures computed from their
     transactions may not match Quicken. `fi_bid` groups accounts by institution.
   - Flags: treat `is_*` and `is_backfill_cash` as booleans, and `NULL` as
     unknown.
   - Splits: aggregate split rows and exclude the `--Split--` parent. For
     unsplit transactions, use the transaction row.
   - Categories: join through `category_id` and roll up through
     `categories.parent_id` and `depth`, not name prefixes. `group_id` and
     `group_name` give the category group; `tax_line_item_label` is the tax
     line, `NULL` when the export had no tax schedule. Hidden categories
     (`is_hidden = 1`) remain in the export. Resolve a bracketed transfer
     category through `transfer_account` before calling it missing.
   - Transfers: pair transfer legs with `transfer_transaction_id`. A transfer
     line inside a split uses `transaction_splits.transfer_transaction_id`,
     which is `NULL` when the pairing is ambiguous.
7. **Use effective balances.** Follow Effective-dated balances below. Use
   integer banking cents for arithmetic and divide by `100.0` only for display.
   Use investment account totals and position periods for their respective
   results, and report unanchored cash provenance when present.
8. **Disambiguate budgets and limit report claims.** Enumerate budget coverage
   before reading amounts; if multiple budgets overlap the requested range, ask
   the user to choose. Preserve category hierarchy: parent categories carry
   a rollup row (`is_parent_rollup = 1`) alongside their own-amount row. The
   rollup is computed from the parent's rows and those of its in-budget
   descendants and is not additive with them, so exclude rollup rows before
   summing, but keep whole-parent rows (`is_whole_parent = 1`), which carry the
   parent's only budget (see the reference). Saved reports may lack
   date, grouping, subtotal, or filter semantics; reproduce them only when the
   requested semantics are confirmed.
9. **Preserve precision and unknowns.** Prefer integer cents (`*_cents`, e.g.
   `amount_cents`) or exact decimal text for totals; `*_numeric`
   generated columns are query conveniences, and some money columns
   (`cost_basis_amount`, the investment cash legs) have only `*_cents`. Check
   generated columns with `pragma_table_xinfo('<table>')` and `WITHOUT ROWID`
   tables with `pragma_table_list` (`wr = 1`) instead of assuming. Do not
   place undated rows into as-of calculations or turn missing dates, prices,
   categories, or cleared values into false/zero.
10. **Reuse the connection.** Keep one persistent read-only SQLite connection
    for the interactive task. Reopen only after a connection error, database
    replacement, or explicit refresh request, then revalidate the schema.

## Supported schema

The extract normally contains these table families; inspect the actual schema
before using them and report deliberate differences:

- Core: `accounts`, `account_orphans`, `account_reconciliations`, `transactions`,
  `transaction_splits`, `categories`, `tags`, `metadata`, `export_issues`
  (rows the export skipped; empty when `export_status` is `complete`)
- Notes and attachments: `transaction_notes`,
  `transaction_attachments`
- Downloads and investments: `transaction_downloads`, `investment_transactions`,
  `securities`, `security_prices`, `security_lot_sales`, `security_open_lots`,
  `security_lot_closes`, `security_lot_close_coverage`
- Scheduled: `scheduled_transactions`, `scheduled_transaction_splits`,
  `scheduled_transaction_amount_history`, `scheduled_transaction_skipped_occurrences`,
  `scheduled_transaction_adjustments`
  (upcoming bills/deposits; not posted ledger rows)
- Balances: `banking_account_balance_periods`,
  `investment_account_balance_periods`,
  `investment_position_balance_periods`
- Plans and reports: `budgets`, `budget_category_remainders`, `reports`, `report_components`,
  `report_filter_groups`, `report_filter_values`, `report_settings`
- Paycheck definitions: `paychecks`, `paycheck_splits`
- Views: `banking_account_balances`,
  `investment_account_balances`,
  `investment_position_balances`, `budget_lines`,
  `unpaired_transfers` (register transactions only: transfer rows with no
  linked other leg; may hold a residue of historical or zero-amount rows, so
  compare against a prior extract rather than expecting zero. Split-line
  transfers need the separate split diagnostic in the reference;
  never add the two counts)

**This skill describes `schema_version` 98.** The saved-report tables always
exist and are empty when the source has none. Rows have no guaranteed order,
so always use `ORDER BY`. Tables are `STRICT` and need SQLite 3.37 or later. Native exports fill `transactions.tag` and
`transaction_splits.tag` from the `tags` catalog. The catalog includes `qdb_handle`,
`is_hidden` (0 or 1), and optional `description` (NULL when absent). A report's tag selection is stored in
`report_filter_values` by native handle and name; map it to `tags` by hand and
state the mapping used.

Read [references/schema-and-semantics.md](references/schema-and-semantics.md)
for the column map and focused query patterns.

## Data quality and recurring charges

For "check my data", "what needs categorizing", duplicates, stale accounts,
unpriced holdings, or before trusting a total that looks wrong, run the checks
in [references/data-quality.md](references/data-quality.md). Lead with the
checks that return rows, say how each affects the totals, and suggest the fix
in Quicken. Duplicates are candidates, not certainties. The same file has the
recurring-charge and price-increase recipes ("which subscriptions went up?").

## Effective-dated balances

Use bound `:account_name` and ISO `:as_of_date` parameters, validate the date,
and apply both effective-date boundaries. Never substitute a future balance;
if no effective row exists, report that the extract has no balance for that
account/date. See the reference for the SQL pattern and position lookup.

## Loans

For amortization, remaining interest, payoff dates, extra-principal scenarios
or loan-to-value, run `scripts/loan_schedule.py` (see Loans in the reference)
instead of hand-writing the schedule. Label its output as a projection.

## Investment flows and performance

For an investment account's cash effect, sum `cash_basis_leg_cents +
cash_remainder_leg_cents + cash_transfer_leg_cents` on rows linked to
`investment_transactions`, and use `transactions.amount_cents` only for register
rows with no linked investment row. A linked row with a `NULL` leg makes the
total incomplete: report it. Neither `transactions.amount` (the register amount:
nonzero on reinvestments and transfer-funded purchases that leave cash
unchanged) nor `investment_transactions.transaction_amount` is the cash effect.
The reference has the daily query, which matches the change in
`investment_account_balance_periods.cash_balance`.

For lots, an `Added` row's acquired date is `COALESCE(acquired_date,
transaction_date)` and its basis is `cost_basis_amount`. A `Removed` row with
`is_shares_transfer_out = 1` is a share transfer, not a sale; other `Removed`
rows are zero-gain disposals. See the reference's lot rules.

`investment_transactions` may not contain every cash movement in an investment
account. Income, fees and some transfers can exist only in `transactions`. For
external flows or performance, read the cash-side `transactions` rows too, and
reconcile against `investment_transactions` by `transaction_id`. Don't call a
purchase unfunded until you've checked the register for that account and date.

For an account's return, reproduce a saved Investment Performance report
(type 22) with the script in [Saved reports](#saved-reports) rather than
hand-rolling the maths, and
change the report's account or dates in a copy of the extract to ask another
question. It follows Quicken's rule. Investments is the value at the end of the
day before the start date plus the flows into the account, and Returns is the
flows out plus the value at the end date. The rate is the IRR of those flows on
a 365-day year. Flows are cash transfer legs (any type but `Added` and
`Removed`), register cash rows with no security and no investment row, and
share transfers valued at the latest close on or before the date. Income, fees,
buys, sells and reinvestments stay inside the account. A `Removed` row with an
exact `Added` partner in another account on the same date is a share transfer
even when `is_shares_transfer_out` is 0.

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

## Saved reports

To rerun a saved report against the extract, use the exporter's
`scripts/reproduce_qdb_report.py`. It isn't installed with this skill: it needs
an exporter checkout or the release bundle, because it imports the bundled
`qdf_tools` package.

```sh
uv run --script <exporter>/scripts/reproduce_qdb_report.py <db> --list
uv run --script <exporter>/scripts/reproduce_qdb_report.py <db> out.tsv \
  --report 'Report name' [--format tsv|csv|xlsx] [--as-saved]
```

`--list` prints each saved report's name and type. `--as-saved` leaves out
accounts and categories created after the report was saved, like Quicken's
"View the report as I saved it". Report types the script can't reproduce exit
with an error. Don't fall back to an approximation. On Windows, the bundle's
`Get-QdfReport` and `Export-QdfReport` do the same. The exporter's
`docs/saved-reports.md` lists the supported types and known differences.

## Common mistakes

| Mistake                                                                | Instead                                                                  |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| Summing the `--Split--` parent and its split rows                      | Sum split rows; use the transaction row only when unsplit                |
| Adding parent rollup budget rows to their children                     | Exclude `is_parent_rollup = 1` unless `is_whole_parent = 1`              |
| Matching categories by name prefix                                     | Walk `categories.parent_id`                                              |
| Using `transactions.amount` or `transaction_amount` as investment cash | Sum the three `cash_*_leg_cents`; register amount only for unlinked rows |
| Joining across exports on `qdb_handle`                                 | Join on `accounts.id`; handles change between exports                    |
| Reading `export_date` as the end of the data                           | Check `MAX(transaction_date)` for coverage                               |
| Treating `NULL` flags, dates or prices as false or zero                | Report them as unknown                                                   |
| Querying the NAS file directly                                         | Cache it first (Network snapshot)                                        |

## Query workflow

1. Apply rules 2, 3 and 10: resolve, cache if needed, open one read-only
   connection and validate. Look at representative rows only as needed, without
   exposing unrelated financial data.
2. Choose the narrowest ledger/table query, applying account, split, transfer,
   date, and source-family rules.
3. Validate the result with an independent grouping or reconciliation (for
   transfer-sensitive totals, check `unpaired_transfers` when present and compare
   its count with a prior extract); state
   date coverage, exclusions, assumptions, and optional-data limits.
4. Return only the needed rows or aggregates, enough evidence to reproduce any
   non-obvious classification, and clear distinctions between facts and
   Quicken-semantic assumptions.

## Network snapshot

For a network-mounted (non-local) extract, run the bundled helper once with
the exact path to the found database. The helper is `scripts/cache_sqlite.py`
in this skill's base directory (the directory that holds this `SKILL.md`):

```sh
python3 <skill-base-dir>/scripts/cache_sqlite.py \
  "/absolute/path/to/found/quicken.sqlite"
```

If the database is local, skip the helper and use the found path. Otherwise,
use the path printed on standard output as the only SQLite path for the task.
The helper reuses a cache only when the source and SQLite sidecar signatures
match, uses SQLite's read-only backup API when `-wal`, `-shm`, or `-journal`
exists, and rejects a source that changes during its bounded snapshot retries.
Open the selected file read-only and keep the same connection for the task.
