# SQLite schema

This page describes the tables and views in the financial export database
and how to query them. The home inventory export is a separate database: see
[qhi-sqlite-schema.md](qhi-sqlite-schema.md).

Current `schema_version`: **98**. Every export has the same tables. The
saved-report tables are empty when the source has no saved reports. Schema
changes in each release are listed in the [changelog](../CHANGELOG.md).

**Reading the file requires SQLite 3.37 or later** (2021-11). Older libraries
cannot open a database with `STRICT` tables and report a malformed schema.

For maintainers: the schema is defined by `SCHEMA` in
`src/qdf_tools/sqlite_export.py` and `REPORT_SCHEMA` in
`src/qdf_tools/qdb_reports.py`. Update this page when either changes.

## Conventions

- **Each export writes a new file.** An existing file at the destination is
  replaced, not upgraded.
- **Every table is `STRICT`**, declared foreign keys always hold, and
  enumerated text columns have `CHECK` constraints. A value that breaks any of these fails the
  export instead of reaching your queries.
- **Rows have no guaranteed order.** Use `ORDER BY`. IDs are not stable
  across exports: join on them within one export, but don't save them. To
  match a row across exports, use its name or its `qdb_*` identifiers.
- **Split categories live in `transaction_splits`.** A split transaction's
  categories are on its split rows, not on the transaction itself.
- **Check `metadata.schema_version`** before reusing an old query. The schema
  can change between exporter versions.
- **Arrows mark links.** "→ `accounts.id`" means the column holds a
  foreign key to `accounts.id`. A few links are not declared as foreign keys,
  and their rows say so.
- **Dates are `TEXT`** in `YYYY-MM-DD` form.
- **Booleans are `INTEGER`** 0 or 1, in `is_*` columns.
- **Money, shares and prices are `TEXT`** decimal strings with a fixed scale:
  two places for money (`-42.10`), eight for shares and prices
  (`12.50000000`).
- **Generated columns for arithmetic.** Money columns have an `*_cents`
  `INTEGER` twin. Use it for money: it sums exactly. Most money, share and
  price columns also have a `*_numeric` `REAL` twin for sorting and comparing,
  but some money columns have cents only (for example
  `investment_transactions.cost_basis_amount` and its cash legs, and
  `security_open_lots.cost_basis_amount`). The column tables below leave the
  twins out. To see a table's generated columns, query
  `pragma_table_xinfo('<table>')`: `hidden` is 2 or 3 for generated columns.
- **`qdb_*` columns** are Quicken's own identifiers. Use them to trace a row
  back to Quicken. Join tables through the `*_id` foreign keys instead. A
  `qdb_handle` is scoped to its own table. Accounts, categories, paychecks and
  remainders each have their own handles, and one value can name an account in
  one table and a category or paycheck in another. `accounts` and `categories`
  declare their handles unique, but `tags` doesn't. `*_qdb_handle` columns hold
  handles and `*_qid` columns hold record IDs. For budget targets, use
  `budget_lines`, which resolves each line in the table its `target_kind`
  names.
- **Balance periods** have one row per date on which a balance changes. A row
  covers `balance_date` up to, not including, `next_balance_date`, which is
  `NULL` on the latest row. The balance on day `D` is the row where
  `balance_date <= D AND (next_balance_date IS NULL OR next_balance_date > D)`.
- **`WITHOUT ROWID` tables** (`budgets`, `security_prices`, `security_lot_sales`,
  `paycheck_splits`, `loan_payment_splits` and the balance periods) have no
  `rowid`. Use the primary key. `SELECT name FROM pragma_table_list WHERE wr = 1`
  lists them.

## Relationships

```mermaid
erDiagram
    accounts ||--o{ transactions : account_id
    accounts ||--o{ transaction_downloads : account_id
    accounts ||--o{ investment_transactions : account_id
    accounts ||--o{ banking_account_balance_periods : account_id
    accounts ||--o{ investment_account_balance_periods : account_id
    accounts ||--o{ investment_position_balance_periods : account_id
    accounts |o--o{ scheduled_transactions : account_id
    accounts ||--o| loans : account_id
    loans ||--o{ loan_rate_changes : loan_id
    loans ||--o{ loan_payment_splits : loan_id
    loans |o--o{ scheduled_transactions : loan_id
    category_groups |o--o{ categories : "group_id (not enforced)"
    scheduled_transactions ||--o{ scheduled_transaction_splits : scheduled_transaction_id
    scheduled_transactions ||--o{ scheduled_transaction_amount_history : scheduled_transaction_id
    scheduled_transactions ||--o{ scheduled_transaction_skipped_occurrences : scheduled_transaction_id
    scheduled_transactions ||--o{ scheduled_transaction_adjustments : scheduled_transaction_id
    transactions ||--o{ transaction_splits : transaction_id
    transactions ||--o| transaction_notes : transaction_id
    transactions ||--o{ transaction_attachments : transaction_id
    transactions ||--o{ security_lot_sales : acquisition_transaction_id
    transactions ||--o{ security_lot_sales : closing_transaction_id
    accounts ||--o{ security_open_lots : account_id
    securities ||--o{ security_open_lots : security_id
    transactions |o--o{ security_open_lots : acquisition_transaction_id
    accounts ||--o{ security_lot_closes : account_id
    securities ||--o{ security_lot_closes : security_id
    transactions ||--o{ security_lot_closes : acquisition_transaction_id
    transactions ||--o{ security_lot_closes : closing_transaction_id
    accounts ||--o{ security_lot_close_coverage : account_id
    securities ||--o{ security_lot_close_coverage : security_id
    transactions |o--o| transactions : transfer_transaction_id
    transactions |o--o{ transaction_splits : transfer_transaction_id
    categories |o--o{ categories : parent_id
    categories |o--o{ transactions : category_id
    categories |o--o{ transaction_splits : category_id
    categories |o--o{ scheduled_transactions : category_id
    categories |o--o{ scheduled_transaction_splits : category_id
    categories |o--o{ scheduled_transaction_adjustments : category_id
    tags |o--o{ transactions : tag_id
    tags |o--o{ transaction_splits : tag_id
    accounts |o--o{ transactions : transfer_account_id
    securities |o--o{ transactions : security_id
    transactions |o--o{ transaction_downloads : register_transaction_id
    transactions |o--o| investment_transactions : transaction_id
    securities ||--o{ security_prices : security_id
    securities |o--o{ investment_transactions : security_id
    securities ||--o{ investment_position_balance_periods : security_id
    securities |o--o{ securities : underlying_security_id
    accounts ||--o{ account_reconciliations : account_id
    account_reconciliations |o--o{ transactions : statement_id
    accounts |o--o{ transaction_splits : transfer_account_id
    accounts |o--o{ scheduled_transactions : transfer_account_id
    accounts |o--o{ scheduled_transaction_splits : transfer_account_id
    accounts |o--o{ scheduled_transaction_adjustments : transfer_account_id
    accounts |o--o{ loans : pay_from_account_id
    categories |o--o{ loans : interest_category_id
    accounts |o--o{ loan_payment_splits : account_id
    categories |o--o{ loan_payment_splits : category_id
    paychecks ||--o{ paycheck_splits : paycheck_qdb_handle
    accounts |o--o{ paycheck_splits : account_id
    categories |o--o{ paycheck_splits : category_id
    paychecks |o--o{ transactions : paycheck_qdb_handle
    categories ||--o{ budgets : "target_kind 0 only: qdb_handle = target_qdb_handle"
    accounts |o--o{ investment_transactions : transfer_account_id
    reports ||--o{ report_components : report_id
    report_components ||--o{ report_filter_groups : component_id
    report_filter_groups ||--o{ report_filter_values : filter_group_id
```

Name columns have an id foreign key beside them: `category_id`, `tag_id`,
`transfer_account_id` (→ `accounts.id`) and `transactions.security_id`. Prefer the ID for joins, since names
change when a category, tag or account is renamed. The ID is `NULL` when the
name is, and `security_id` is also `NULL` when two securities share the name.

## Tables

### `metadata`

Facts about the export, as `key` and `value` pairs.

| Key                   | Meaning                                                                                                                                                |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `schema_version`      | Version of this schema.                                                                                                                                |
| `export_date`         | Day the database was written.                                                                                                                          |
| `source_name`         | Name of the source file.                                                                                                                               |
| `source_as_of`        | Modification time of the source QDF (ISO 8601 with offset). Absent when the export was given neither the QDF file (`--qdf-path`) nor `--source-as-of`. |
| `tax_schedule_sha256` | SHA-256 of the `TAX.SCD` file used for tax-line labels. Absent when none was used.                                                                     |
| `*_count`             | Row counts, for example `transaction_count` and `security_count`.                                                                                      |
| `export_status`       | `complete`, or `degraded` when a lenient export skipped rows (see `export_issues`). Check it before relying on totals.                                 |
| `export_issue_count`  | Number of rows in `export_issues`.                                                                                                                     |

### `accounts`

One row per Quicken account, including closed and hidden ones.

| Column                                               | Meaning                                                                                                                                                                                                                                                                                          |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`                                                 | Primary key.                                                                                                                                                                                                                                                                                     |
| `name`                                               | Account name. Unique.                                                                                                                                                                                                                                                                            |
| `account_type`                                       | `Investing`, `Banking`, `Credit Card`, `Loan`, `Asset`, `Vehicle`, `House` or `Cash`. `NULL` when Quicken records no type, as for an account known only as a transfer target.                                                                                                                    |
| `account_subtype`                                    | Banking: `Savings`<br>Asset: `Customer Invoices`, `House`, `Vehicle`, `Home Inventory`, `Estimates` or `Tax Impact` (a tax-advantaged spending account such as an FSA)<br>Loan: `Vendor Invoices` or `Sales Tax`<br>Investing: `Brokerage`, `401(k)`, `IRA`, `DRIP` or `529`<br>Otherwise `NULL` |
| `ira_type`                                           | For IRA accounts: `Unspecified`, `Traditional`, `Roth`, `Coverdell ESA`, `Keogh`, `SEP` or `SIMPLE`.                                                                                                                                                                                             |
| `is_tax_deferred`                                    | Quicken's tax-deferred setting.                                                                                                                                                                                                                                                                  |
| `is_single_mutual_fund`                              | Account holds a single mutual fund.                                                                                                                                                                                                                                                              |
| `credit_limit_cents`                                 | Credit card limit. 0 means no limit: Quicken stores no separate unset value. `NULL` for other accounts.                                                                                                                                                                                          |
| `description`                                        | The account description from Account Details, with line breaks and runs of spaces collapsed. `NULL` when empty.                                                                                                                                                                                  |
| `fi_bid`                                             | The institution's "Quicken BID" from its contact details. Not an OFX `FID`. A disconnected account may keep its last BID.                                                                                                                                                                        |
| `is_positions_only`                                  | Investment account that uses positions-only (simple) tracking. `NULL` for other accounts.                                                                                                                                                                                                        |
| `is_reconciled`                                      | Account has been reconciled at least once.                                                                                                                                                                                                                                                       |
| `has_unfinished_reconciliation`                      | A reconciliation was started and left unfinished ("Finish Later").                                                                                                                                                                                                                               |
| `last_statement_date`                                | Ending date of the latest statement reconciled or in progress. `NULL` if never reconciled.                                                                                                                                                                                                       |
| `last_statement_balance_cents`                       | Ending balance of that statement. `NULL` for investment accounts and accounts never reconciled.                                                                                                                                                                                                  |
| `is_closed`                                          | Account is closed.                                                                                                                                                                                                                                                                               |
| `is_separate`                                        | Marked separate, which excludes it from reports and budgets.                                                                                                                                                                                                                                     |
| `is_hidden`, `is_hidden_in_bar`, `is_hidden_in_list` | `is_hidden_in_bar` and `is_hidden_in_list` are Quicken's two visibility settings: hidden from the account bar and from the account list. `is_hidden` is 1 when either is set.                                                                                                                    |
| `qdb_handle`                                         | Quicken's account handle. Unique.                                                                                                                                                                                                                                                                |
| `record_qid`                                         | Quicken's account record ID. Loan budget items refer to it.                                                                                                                                                                                                                                      |

Not yet seen in a real file: the `Savings`, `DRIP` and `529` subtypes, and
IRA types other than `Unspecified`, `Traditional` and `Roth`.

### `account_reconciliations`

One row per completed reconciliation (Finish, not Finish Later), from the
oldest stored statement on.

| Column                              | Meaning                                                                                                                               |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                                | Quicken's record key. Increases with each reconciliation.                                                                             |
| `account_id`                        | → `accounts.id`. `NULL` when the account no longer exists.                                                                            |
| `account_record_qid`                | The account's `record_qid`, kept when `account_id` is `NULL`.                                                                         |
| `last_cleared_date`                 | Date of the latest transaction marked in that reconciliation. Not the statement date, which is not stored for past statements.        |
| `opening_balance`, `ending_balance` | The statement's opening and ending balances.                                                                                          |
| `is_opening_statement`              | 1 on the statement Quicken writes itself when an account is created or restored. Leave these rows out when you count reconciliations. |

**Opening statements.** Quicken writes this statement itself, not when you
finish a reconciliation. Its opening balance is 0.00, and its ending balance
is the sum of the transactions already reconciled at that point: often 0.00
with a `NULL` `last_cleared_date`, otherwise the opening balance or an older
history with a date. No stored field marks it, so the flag is inferred: it is
1 when the row is the account's first statement (lowest `id` for its
`account_record_qid`) and `opening_balance` is 0.00, and 0 otherwise. A first
statement with a nonzero opening balance, and a later row with a `NULL` date,
are ordinary statements and get 0.

`transactions.statement_id` points back at a statement from the transactions
it reconciled.

Quicken also writes one row when an account is created, from 0.00 to the
opening balance. For one account, a statement's opening balance normally equals
the previous statement's ending balance. Ending balances often differ from the
register's current running balance because reconciled transactions were edited
or deleted later.

### `account_orphans`

Accounts that budgets or reports still refer to but that Quicken no longer
lists, usually because they were deleted. They have no `accounts` row:
`qdb_handle`, `name` and `account_type`. Budget lines that target one
get `budget_lines.category_status = 'orphaned_account'`.

### `categories`

One row per category, including hidden ones.

| Column                | Meaning                                                                                                                                                                                                                                      |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                  | Primary key.                                                                                                                                                                                                                                 |
| `name`                | Full name in Quicken's `Parent:Child` form. Unique.                                                                                                                                                                                          |
| `parent_id`           | → `categories.id` of the parent. `NULL` at the top level.                                                                                                                                                                                    |
| `depth`               | 0 at the top level, 1 for a child, and so on.                                                                                                                                                                                                |
| `description`         | Category description.                                                                                                                                                                                                                        |
| `group_id`            | → `category_groups.id`. Not a declared foreign key: it can name a group Quicken has deleted, so join with `LEFT JOIN` and fall back to `group_name`.                                                                                         |
| `group_name`          | Name of that group.                                                                                                                                                                                                                          |
| `tax_line_item_ref`   | Quicken's numeric tax-line code.                                                                                                                                                                                                             |
| `tax_line_item_label` | Tax-line label from Quicken's `TAX.SCD`. The Windows wrapper finds the file in the Quicken directory. Elsewhere, pass `--tax-schedule`. `NULL` without it.                                                                                   |
| `tax_line_item_level` | Level of that tax line in the schedule: `section`, `part` or `line`, from the first letter of its code in `TAX.SCD` (`S`, `P`, `L`). `NULL` without the schedule or for a reference the file lacks.                                          |
| `is_hidden`           | Hidden in Quicken's Category List.                                                                                                                                                                                                           |
| `is_income`           | 1 for an income category, 0 for an expense category. A sub-category has its top-level category's type. `NULL` for a category Quicken's catalog gives no income or expense type, such as a parent that exists only as part of a child's name. |
| `qdb_handle`          | Quicken's category handle. Unique. `NULL` for a parent that exists only as part of a child's name.                                                                                                                                           |

Text columns are `NULL` when Quicken's text for them can't be resolved.

### `category_groups`

Quicken's category groups: `id`, `name` and `sort_index` (display order, from
0). Deleted groups leave gaps in `id`.

### `tags`

| Column        | Meaning                       |
| ------------- | ----------------------------- |
| `id`          | Primary key.                  |
| `name`        | Tag name. Unique.             |
| `description` | Tag description, or `NULL`.   |
| `is_hidden`   | Hidden in Quicken's Tag List. |
| `qdb_handle`  | Quicken's tag handle.         |

### `transactions`

The register: one row per transaction in banking, credit card and asset
accounts, plus the cash side of investment entries.

| Column                                    | Meaning                                                                                                                                                                                  |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                                      | Primary key.                                                                                                                                                                             |
| `account_id`                              | → `accounts.id`.                                                                                                                                                                         |
| `transaction_date`                        | Posting date.                                                                                                                                                                            |
| `amount`                                  | Signed amount. Negative is money out. For investment rows, see the note below.                                                                                                           |
| `payee`                                   | Payee as shown in the register.                                                                                                                                                          |
| `downloaded_payee`                        | Payee as the bank sent it, when different.                                                                                                                                               |
| `payee_source`                            | Which source field `payee` came from. Often `NULL`.                                                                                                                                      |
| `memo`, `number`                          | Memo and check number as the register shows it: a number, text, or a code such as `DEP`, `ATM`, `EFT`, `TXFR`, `Send`, `Print` or `FIXED`. `NULL` when blank.                            |
| `fit_id`                                  | The bank's download ID (FITID).                                                                                                                                                          |
| `category`, `category_id`                 | Category name and → `categories.id`. `category_id` is `NULL` for transfers, splits and uncategorized rows.                                                                               |
| `tag`, `tag_id`                           | Tag name and → `tags.id`.                                                                                                                                                                |
| `transfer_account`, `transfer_account_id` | Other account of a transfer. An opening-balance row names its own account here and is not a transfer.                                                                                    |
| `transfer_transaction_id`                 | → `transactions.id` of the other leg of the transfer.                                                                                                                                    |
| `security`, `security_id`                 | Security name and → `securities.id`, on investment rows. `security_id` is `NULL` when two securities share the name.                                                                     |
| `price`, `quantity`                       | Price and shares, on investment rows.                                                                                                                                                    |
| `commission`                              | Commission or fee on a trade. `NULL` when zero. When shares are sold to pay a fee, the whole amount is here.                                                                             |
| `cleared`                                 | `R` reconciled, `c` cleared, `NULL` uncleared.                                                                                                                                           |
| `qdb_internal_id`, `qdb_register_ref`     | Quicken's IDs. `qdb_register_ref` is unique.                                                                                                                                             |
| `transfer_qdb_register_ref`               | Quicken's raw transfer reference. Also set on rows that are not transfers, so use `transfer_transaction_id`.                                                                             |
| `statement_id`                            | → `account_reconciliations.id`: the reconciliation that marked this transaction `R`. `NULL` when the row is not reconciled, or when Quicken kept no link (about 17% of reconciled rows). |
| `is_paycheck`                             | 1 for a paycheck deposit, including deposits of paychecks whose definition was later deleted.                                                                                            |
| `paycheck_qdb_handle`                     | → `paychecks.qdb_handle` of the paycheck that made this deposit. `NULL` when the row is not a paycheck or its definition no longer exists.                                               |

A split transaction has category `--Split--`, and its lines in
`transaction_splits` add up to its amount. Group by category with the split
lines, not the parent.

**Investment signs.** On a row with a security,
`amount` is the cash amount, signed by direction: `Bought`, `SoldX` and
`Removed` are negative. `Sold`, `BoughtX`, `Added`, dividends and the other
actions are zero or positive. Cash-only rows keep Quicken's sign.

Indexes: date, account and date, payee, `category_id`, `qdb_register_ref`,
`transfer_transaction_id` and `paycheck_qdb_handle`.

### `transaction_splits`

The lines of a split transaction.

| Column                                    | Meaning                                                        |
| ----------------------------------------- | -------------------------------------------------------------- |
| `id`                                      | Primary key.                                                   |
| `transaction_id`, `line_number`           | → `transactions.id`, and the line's position. Unique together. |
| `category`, `category_id`                 | As on `transactions`.                                          |
| `tag`, `tag_id`                           | As on `transactions`.                                          |
| `transfer_account`, `transfer_account_id` | As on `transactions`.                                          |
| `transfer_transaction_id`                 | → `transactions.id` of the other leg, for a transfer line.     |
| `memo`, `amount`                          | Line memo and amount.                                          |

`transfer_transaction_id` is set only when exactly one leg matches the line
(same account, opposite amount, pointing back at the parent) and that leg
matches no other line. Otherwise it is `NULL`, for example for two identical
lines to the same account.

### `transaction_notes`

Quicken's notes and flags. One row per transaction that has either.

| Column           | Meaning                                                                                                                             |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `transaction_id` | Primary key, → `transactions.id`.                                                                                                   |
| `note`           | Note text, or `NULL` for a flag without a note.                                                                                     |
| `is_flagged`     | Transaction is flagged.                                                                                                             |
| `flag_color`     | `Red`, `Yellow`, `Green`, `Blue` or `White`, or `NULL` when not flagged. Colors other than `Green` are not yet seen in a real file. |

Flag follow-up alert dates are not exported. Quicken keeps them outside the
QDF.

### `transaction_attachments`

Files attached to transactions. Rows are written even when the files are not.

| Column                 | Meaning                                                                                                                                |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                   | Primary key.                                                                                                                           |
| `transaction_id`       | → `transactions.id`.                                                                                                                   |
| `attachment_type`      | `statement`, `check`, `receipt`, `invoice`, `confirmation`, `warranty` or `other`.                                                     |
| `original_filename`    | Name of the file that was attached.                                                                                                    |
| `extension`            | Lower-case extension of Quicken's copy, such as `pdf`.                                                                                 |
| `attachment_date`      | Attachment date: the date in Quicken's stored file name.                                                                               |
| `second_date`          | Date added: the day Quicken created the attachment record. It equals `attachment_date` when the file was attached the day it is dated. |
| `size_bytes`, `sha256` | Size and SHA-256 of the file. `NULL` when the file was not exported.                                                                   |
| `exported_path`        | Path of the exported file relative to the database, as `<db-stem>-attachments/<qdb_qid>_<name>`. `NULL` when not exported.             |
| `qdb_qid`              | Quicken's attachment ID. Unique.                                                                                                       |

Quicken encrypts an attachment's stored file when the attachment's
encrypted flag is set. The export writes decrypted copies, so `size_bytes`
and `sha256` describe the original file, not Quicken's stored bytes. The
flag itself is not exported.

Files are written only with `-ExportAttachments` (`--export-attachments` for
the Python script). The export never deletes them, so files from earlier
exports remain. An attachment that can't be read is counted in the export's
warning and has `NULL` size, hash and path. Cloud-only attachments are
not yet seen in a real file.

### `transaction_downloads`

Transactions as downloaded from the bank, matched to the register where
possible.

| Column                                          | Meaning                                                                                                                                                                                                                                                                                             |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                                            | Primary key.                                                                                                                                                                                                                                                                                        |
| `account_id`                                    | → `accounts.id`.                                                                                                                                                                                                                                                                                    |
| `register_transaction_id`                       | → `transactions.id` of the matched register row, or `NULL`.                                                                                                                                                                                                                                         |
| `transaction_date`, `amount`, `payee`, `fit_id` | As downloaded.                                                                                                                                                                                                                                                                                      |
| `link_method`                                   | How the match was made: `quicken` (Quicken recorded the link), `fitid_match` (the only register row in the same account with the same FITID and amount), or `NULL` when unmatched.                                                                                                                  |
| `review_status`                                 | State in Quicken's Downloaded Transactions tab: `pending` (still waiting), `accepted`, `deleted` (removed without entering it), or `NULL` when the stored code is unknown, as on some downloads in very old files that record no review method. Pending and deleted rows get no `fitid_match` link. |
| `accept_method`                                 | For `accepted` rows: `new` when accepting created the register row, `matched` when it was matched to an entry already in the register (typed or scheduled). `NULL` otherwise.                                                                                                                       |
| `qdb_internal_id`, `qdb_register_ref`           | Quicken's IDs. `qdb_internal_id` is unique.                                                                                                                                                                                                                                                         |

### `securities`

| Column                                       | Meaning                                                                                                                                                                                                                                                                                                                                                                                                                 |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                                         | Primary key.                                                                                                                                                                                                                                                                                                                                                                                                            |
| `name`, `symbol`                             | Full name and ticker.                                                                                                                                                                                                                                                                                                                                                                                                   |
| `security_type`                              | Type label (see the table below).                                                                                                                                                                                                                                                                                                                                                                                       |
| `security_type_code`                         | Quicken's type code for `security_type`.                                                                                                                                                                                                                                                                                                                                                                                |
| `asset_class`, `asset_class_code`            | Asset class label and code. The labels are Quicken's US ones. Other country profiles may differ.                                                                                                                                                                                                                                                                                                                        |
| `cusip_id`                                   | The Security List's CUSIP field, which may hold a CUSIP, a ticker or another ID.                                                                                                                                                                                                                                                                                                                                        |
| `bond_type`, `bond_type_code`                | Bond type for `Bond` and `US Savings Bond` securities, otherwise `NULL`. Labels: Corporate (0), Fannie Mae (1), Freddie Mac (2), Ginnie Mae (3), Municipal (4), Treasury Bill (5), Treasury Bond (6), Treasury Note (7), Other (8), Zero Coupon (9). An unlisted code keeps `bond_type_code` with a `NULL` label. Quicken stores 0 (Corporate) as the default, so 0 on a bond may be unset. Needs `security_type_code`. |
| `coupon_rate`                                | Coupon rate from the security record; `NULL` when the stored value is 0. A nonzero rate is not yet seen in a real file.                                                                                                                                                                                                                                                                                                 |
| `uses_average_cost`                          | Security uses average cost (the Use Average Cost option in Quicken's Edit Security dialog). Sales then store the average-cost basis in `cost_basis_amount`.                                                                                                                                                                                                                                                             |
| `underlying_security_id`                     | The stock an `ESPP` or `Emp. Stock Opt.` security is based on (`securities.id`). `NULL` on other securities. An ESPP security's lots and shares also follow the `StkSplit` rows of its underlying security in the same account.                                                                                                                                                                                         |
| `is_watched`, `is_hidden`, `download_quotes` | Quicken's Watch, Hide and Download Quotes settings.                                                                                                                                                                                                                                                                                                                                                                     |
| `qdb_security_ref`                           | Quicken's security reference. Unique.                                                                                                                                                                                                                                                                                                                                                                                   |

The type, asset class, CUSIP and Watch, Hide and Download Quotes columns are
`NULL` when the extract lacks the security's details record.

| Code | Type            | Code | Type            |
| ---- | --------------- | ---- | --------------- |
| 1    | Other           | 8    | ESPP            |
| 2    | Bond            | 9    | US Savings Bond |
| 3    | CD              | 10   | Option          |
| 4    | Emp. Stock Opt. | 11   | Crypto          |
| 5    | Market Index    | 12   | Inv Partnership |
| 6    | Mutual Fund     | 13   | RSU             |
| 7    | Stock           |      |                 |

### `security_prices`

Price history, one row per security per date: `security_id` (→
`securities.id`), `price_date`, `price`, `high`, `low` and `volume`. Primary
key `(security_id, price_date)`.

### `export_issues`

Problems found during the export, one row each. Empty unless the export ran
in [lenient mode](export-options.md#lenient-mode) and skipped rows. The skipped
row is not in `investment_transactions` or any table built from it, so
totals for the listed accounts are incomplete. Its linked register row (the
cash leg) stays in `transactions` and in cash balances.

| Column           | Meaning                                                                                                                                     |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`             | Primary key.                                                                                                                                |
| `code`           | `investment_unknown_security` (an investment row names a security missing from the catalog) or `price_unknown_security` (a price row does). |
| `severity`       | `error`.                                                                                                                                    |
| `account`        | Account name, or `NULL` when the row has none (prices).                                                                                     |
| `native_ref`     | The skipped row's native reference: `<account handle>/<register key>` for an investment row, the QDB security reference for a price.        |
| `issue_date`     | The skipped row's date.                                                                                                                     |
| `amount`         | The skipped row's amount (investment amount, or price), as text. `NULL` when absent.                                                        |
| `transaction_id` | The register row (→ `transactions.id`) linked to a skipped investment row; `NULL` when none or for prices.                                  |
| `message`        | Description of the problem.                                                                                                                 |

### `investment_transactions`

Investment register actions.

| Column                                                      | Meaning                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                                                        | Primary key.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `account_id`                                                | → `accounts.id`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `transaction_id`                                            | → `transactions.id` of the matching register row, if any. Unique: a register row has at most one.                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `register_key`                                              | Position in the account's register. Unique per account.                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `transaction_date`                                          | Date.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `transaction_type`                                          | Quicken's action name, such as `Bought`, `Sold`, `ReinvDiv`, `Div`, `XIn`, `XOut`, `BoughtX`, `Added` or `Removed`. Not constrained.                                                                                                                                                                                                                                                                                                                                                                                 |
| `security_id`                                               | → `securities.id`. `NULL` for cash-only actions.                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `shares`, `price`                                           | Shares and price.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `investment_amount`                                         | Effect on the investment side. On share transfers this is the market value on the transfer date, not the basis.                                                                                                                                                                                                                                                                                                                                                                                                      |
| `transaction_amount`                                        | Quicken's signed cash amount. For `SoldX`, `Removed`, `Added` and `BoughtX` this isn't the effect on cash. Neither is `transactions.amount`, the register amount. The cash effect is the sum of the three `cash_*_leg` columns.                                                                                                                                                                                                                                                                                      |
| `native_cash_balance`                                       | Quicken's running cash balance after this row.                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `backfill_pair_ref`, `is_backfill_cash`                     | Pair the cash leg Quicken adds for some actions with its partner.                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `transfer_qdb_register_ref`                                 | `transactions.qdb_register_ref` of the other leg of a cash transfer (`XIn`, `XOut`, `BoughtX`, `SoldX` and similar). `NULL` when the row has none.                                                                                                                                                                                                                                                                                                                                                                   |
| `transfer_account_qdb_handle`                               | Other account of a cash transfer, as Quicken stores it (an `accounts.qdb_handle`). `NULL` when the row has none. Some non-transfer rows hold their own account's handle here.                                                                                                                                                                                                                                                                                                                                        |
| `transfer_account_id`                                       | → `accounts.id` of `transfer_account_qdb_handle`, matched by account handle only. `NULL` when the handle is `NULL` or matches no account.                                                                                                                                                                                                                                                                                                                                                                            |
| `is_shares_transfer_out`                                    | 1 on a `Removed` row that transferred shares to another account. Quicken leaves these out of realized gains. 0 on every other row. The incoming `Added` rows have no flag and no link back.                                                                                                                                                                                                                                                                                                                          |
| `acquired_date`                                             | Date Acquired of an `Added` lot. `NULL` on other actions, and on `Added` rows where it is unset.                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `contribution_tax_year`                                     | Tax year of a `ContribX` (an IRA contribution), as Quicken shows it in the contribution's Tax year field. Usually the row's year. A contribution made early in the year can count for the year before. `NULL` on other actions, and on `ContribX` rows where it is unset.                                                                                                                                                                                                                                            |
| `grant_ref`                                                 | Employee stock options: the register ref of the row's `Grant` (the `Grant` row has none). `NULL` when the row has no grant. On a security whose rows carry grant refs, `investment_position_balance_periods` and `security_open_lots` replay each grant instead of summing shares: a `Vest` adds its shares, `Exercise` and `ExercisX` take theirs off, an `Expire` (stored with 0 shares) zeroes only its own grant, and a `StkSplit` of the underlying security scales the open options of grants dated before it. |
| `cost_basis_amount`                                         | Cost basis Quicken carries on the row, signed as stored (`Added` positive, `Removed` and `Sold` negative). 0 on a `Sold` or `SoldX` out of lots with no basis. On share transfers it differs from `investment_amount`, which is the market value. `NULL` when the register row was not extracted.                                                                                                                                                                                                                    |
| `cash_basis_leg`, `cash_remainder_leg`, `cash_transfer_leg` | The row's effect on the account's cash, split the way Quicken's Investment Transactions report prints it. See **Cash legs** after this table. `NULL` when the register row was not extracted.                                                                                                                                                                                                                                                                                                                        |

**Cash legs.**

- `cash_basis_leg` is the cash paid for or received as basis. Quicken's
  Amount Invested is its negation.
- `cash_remainder_leg` is the realized gain, reinvested dividend, income or
  plain cash amount. On a `Sold` or `SoldX` with `investment_amount` 0 the
  legs net to zero and `cash_remainder_leg` is minus the basis, not the gain.
  Quicken reports a gain of 0 there.
- `cash_transfer_leg` is the amount moved to or from another account, or
  booked to the account itself on `Added` and `Removed`.

`cost_basis_amount` and `cash_basis_leg` are the basis Quicken stored on the
row, from two separate fields. On `Sold` and `SoldX` rows they are
negations of each other (`cost_basis_amount_cents = -cash_basis_leg_cents`).
Use them as the basis of record. A replay of lots (`security_lot_sales` and
the `Added`/buy rows) is only a cross-check, and it must follow
`securities.uses_average_cost`: on an average-cost security a first-in, first-out replay
differs from the stored basis by thousands, not cents.

Lots from `Added` rows: the acquired date is `COALESCE(acquired_date,
transaction_date)`, which can be earlier than the row date, and the basis is
`cost_basis_amount`. A share transfer writes one `Added` row per source lot,
carrying that lot's acquired date and basis.

### `security_lot_sales`

Sales matched to specific lots. Quicken stores these only when you chose lots
for a sale. Other sales are matched first in, first out, or at average cost,
when a report runs, and have no rows. See [`security_open_lots`](#security_open_lots) for the lots
still open, and `investment_transactions` for the acquired date and basis of
`Added` lots.

| Column                       | Meaning                                                                                             |
| ---------------------------- | --------------------------------------------------------------------------------------------------- |
| `acquisition_transaction_id` | → `transactions.id` of the lot: a `Bought`, `BoughtX`, `Added`, `ReinvDiv`, `ReinvSh` or `ReinvLg`. |
| `closing_transaction_id`     | → `transactions.id` of the `Sold`, `SoldX` or `Removed`.                                            |
| `close_date`                 | Date of the sale.                                                                                   |
| `shares_in_lot_terms`        | Shares taken, before any later split.                                                               |
| `shares_in_close_terms`      | The same shares after splits. For each sale they add up to its share count.                         |
| `seq`, `entry_index`         | Storage position. With `acquisition_transaction_id`, the primary key.                               |

### `security_open_lots`

The lots still open at the export, from the same replay that reproduces the
Capital Gains report: stored specific-lot matches first, then first in,
first out, or the average cost of the open lots when
`securities.uses_average_cost` is 1. It is derived, not read from Quicken, so
treat it as an estimate. One row per open lot. A holding the replay cannot
model is one row for the whole holding instead, so a holding never goes
missing. Holdings whose latest position is rounding dust (under 0.000001
shares) have no row.

For each account and security, the sum of `shares` equals the latest
`investment_position_balance_periods.shares`. Account, security and
`acquisition_transaction_id` are unique together; holding-level rows have a
`NULL` acquisition.

| Column                                         | Meaning                                                                                                                                                                                                                                                                                                 |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `account_id`                                   | → `accounts.id`.                                                                                                                                                                                                                                                                                        |
| `security_id`                                  | → `securities.id`.                                                                                                                                                                                                                                                                                      |
| `acquisition_transaction_id`                   | → `transactions.id` of the acquisition. `NULL` on a whole-holding row.                                                                                                                                                                                                                                  |
| `acquired_date`                                | `COALESCE(acquired_date, transaction_date)` of the acquisition. `NULL` on a whole-holding row.                                                                                                                                                                                                          |
| `shares`                                       | Open shares, after later splits. On a whole-holding row, the latest position's shares.                                                                                                                                                                                                                  |
| `cost_basis_amount`, `cost_basis_amount_cents` | Basis of the open shares. For an average-cost security, the holding's stored basis (the signed sum of `investment_transactions.cost_basis_amount` over its acquisitions and disposals) prorated by shares, or the replay's pooled basis when a row lacks a stored basis. `NULL` on a whole-holding row. |
| `basis_method`                                 | `specific` when a stored lot match closed shares from this lot, `fifo` otherwise, `average` for an average-cost security. `NULL` on a whole-holding row.                                                                                                                                                |
| `reason`                                       | `NULL` on a normal lot. Otherwise why detail is missing or weaker: see the list after this table.                                                                                                                                                                                                       |

Values of `reason`:

- `positions_only`: the account is positions-only, so Quicken derives its
  holdings from reported positions and the lots may not match Quicken's.
- On a whole-holding row: `short_sale` (a short sale, which takes no lots, or a
  cover the replay does not model), `espp`, `unmodelled_history` (a
  transaction type the replay does not model) or `shares_mismatch` (the replay
  finished but its shares differ from the latest position).

A modelling failure takes precedence over `positions_only`.

On an average-cost security the lots add up to the stored basis of the
holding. On other securities the basis comes from the replay and can differ
from the stored sum. The stored `cost_basis_amount` on the sales stays the
basis of record for realized gains.

### `security_lot_closes`

Every lot that a `Sold`, `SoldX` or `Removed` transaction consumed, from the
same replay as [`security_open_lots`](#security_open_lots), share transfers
included. It is derived, not read from Quicken: Quicken stores only the
specific-lot matches in [`security_lot_sales`](#security_lot_sales), which
this table repeats as `specific` rows. One row per allocation of a lot to a
close. A pair of acquisition and close normally has one row, but nothing
enforces that: a stored match can name the same lot twice for one close, and
each entry becomes its own row. Sum the share columns per pair rather than
assuming one row. The table has no key or row order.

A holding's closes appear only when its whole replay succeeded. Check
[`security_lot_close_coverage`](#security_lot_close_coverage) before reading a
missing row as "no close".

| Column                       | Meaning                                                                                                                                                                                                                                                   |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `account_id`                 | → `accounts.id`.                                                                                                                                                                                                                                          |
| `security_id`                | → `securities.id`.                                                                                                                                                                                                                                        |
| `acquisition_transaction_id` | → `transactions.id` of the lot that was closed.                                                                                                                                                                                                           |
| `closing_transaction_id`     | → `transactions.id` of the `Sold`, `SoldX` or `Removed`.                                                                                                                                                                                                  |
| `close_date`                 | Date of the close.                                                                                                                                                                                                                                        |
| `shares_in_lot_terms`        | Shares taken, in the acquisition's units, before any later split.                                                                                                                                                                                         |
| `shares_in_close_terms`      | The same shares in the closing transaction's units, after splits. For each close they add up to its share count.                                                                                                                                          |
| `match_source`               | `specific` for a stored lot match, `fifo` when the replay chose the lot first in, first out, skipping shares that stored matches claim, including matches on later sells. Average-cost securities also consume lots first in, first out.                  |
| `basis_method`               | `average` for an average-cost security, `lot` otherwise.                                                                                                                                                                                                  |
| `close_kind`                 | `sold` (`Sold`, `SoldX`), `removed` (a `Removed` that is not a share transfer, such as a fund conversion entered as shares out) or `transfer_out` (a `Removed` that moves the shares to another account). Capital Gains reports leave out `transfer_out`. |
| `discrepancy`                | `NULL` normally. `over_assigned`: the stored match takes more shares than the lot still had open. `split_units`: the stored match's two share units disagree with the splits in the history. Both come from `specific` rows.                              |

For an acquisition in a fully modelled holding, the sum of
`shares_in_lot_terms` plus its open shares in `security_open_lots`, divided
by the splits since it was acquired, equals its shares. Basis is not in this
table: use the transaction's stored `cost_basis_amount` for realized gains.

### `security_lot_close_coverage`

One row per account and security with any investment transaction, including
holdings that are fully sold.

| Column                      | Meaning                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `account_id`, `security_id` | The holding. Primary key.                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `is_replayed`               | 1 when the replay finished and the holding's closes are in `security_lot_closes`. 0 when it failed and none are.                                                                                                                                                                                                                                                                                                                                            |
| `close_count`               | Rows in `security_lot_closes` for the holding.                                                                                                                                                                                                                                                                                                                                                                                                              |
| `reason`                    | `NULL` when nothing needs attention. When `is_replayed` is 0: `short_sale`, `espp` or `unmodelled_history`, as in `security_open_lots`. When it is 1: `positions_only` (the account is positions-only and the closes may not match Quicken's), `short_sale` (shares differ from the position because a short sale takes no lots) or `shares_mismatch` (the replay's remaining shares differ from the latest position, so some history is missing or extra). |
| `detail`                    | The replay's message for a failure, or the share difference for `shares_mismatch`.                                                                                                                                                                                                                                                                                                                                                                          |

A lot history for one holding, as an example of using both tables.
`shares_closed` is `NULL`, not 0, when the replay failed, because the closes
are then unknown. A replay that succeeded with a `reason` still reports its
closes, so check `reason` too:

```sql
SELECT t.id AS acquisition_id, t.transaction_date,
       ABS(CAST(it.shares AS REAL)) AS shares_in,
       cov.is_replayed, cov.reason,
       CASE WHEN cov.is_replayed = 1
            THEN COALESCE(SUM(c.shares_in_lot_terms_numeric), 0) END AS shares_closed,
       GROUP_CONCAT(DISTINCT c.close_kind) AS closed_by
FROM investment_transactions AS it
JOIN transactions AS t ON t.id = it.transaction_id
LEFT JOIN security_lot_close_coverage AS cov
  ON cov.account_id = it.account_id AND cov.security_id = it.security_id
LEFT JOIN security_lot_closes AS c ON c.acquisition_transaction_id = t.id
WHERE it.account_id = :account AND it.security_id = :security
  AND it.transaction_type IN ('Bought', 'BoughtX', 'Added', 'ReinvDiv', 'ReinvInt',
                              'ReinvLg', 'ReinvSh', 'Vest')
GROUP BY t.id
ORDER BY t.transaction_date;
```

### `banking_account_balance_periods`

Balance history for the accounts in Quicken's Banking group: `Banking`, `Cash`
and `Credit Card`. Columns: `account_id`, `balance_date`, `next_balance_date`
and `balance_cents`. Primary key `(account_id, balance_date)`. A card balance
is negative when money is owed.

Loan, asset, house and vehicle accounts have no stored series. Compute them
from `transactions`.
Periods include future-dated rows, so cut at the date you want. A date before
an account's first transaction matches no row.

### `investment_account_balance_periods`

Investment account history: `cash_balance`, `investment_value` and
`total_value` per period. Primary key `(account_id, balance_date)`.
`total_value` is `cash_balance` plus `investment_value`, and
`investment_value` is the sum of that date's positions, exactly to the cent.

| Column                | Meaning                                                                                                                                   |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `cash_balance_status` | `anchored` when cash starts from a known balance, and `unanchored_opening_balance` when it doesn't, so cash may be off by a constant.     |
| `cash_balance_source` | How cash was computed: `native_qaccess_balance_series`, `native_transaction_types`, or `native_transaction_types+backfill_pair_metadata`. |

### `investment_position_balance_periods`

Holdings history per security: `account_id`, `security_id`, `shares`, `price`
and `market_value` per period. Primary key
`(account_id, security_id, balance_date)`.

### `paychecks`, `paycheck_splits`

Saved paycheck definitions and their lines. Decoded from Quicken 27.1 only.

#### `paychecks`

| Column         | Meaning                                                                                                                     |
| -------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `qdb_handle`   | Primary key. The paycheck ID that budgets and register rows refer to. It can equal an unrelated category or account handle. |
| `record_qid`   | Quicken's paycheck record ID.                                                                                               |
| `name`         | Paycheck name.                                                                                                              |
| `gross_amount` | Sum of lines with `line_type = 1`, or the stored gross when there are no lines.                                             |

#### `paycheck_splits`

| Column                               | Meaning                                                                                                                                                                                                                                                          |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `paycheck_qdb_handle`, `line_number` | Paycheck and line position. Primary key.                                                                                                                                                                                                                         |
| `target_kind`                        | `account`, `category` or `unresolved`. Generated from `account_id` and `category_id`, so it changes to `unresolved` when the target row is deleted. Not the integer `budgets.target_kind`.                                                                       |
| `account_id`, `category_id`          | The resolved target. At most one is set. When an account and a category share the handle, the account wins.                                                                                                                                                      |
| `target_qdb_handle`                  | Quicken's handle for the target.                                                                                                                                                                                                                                 |
| `line_type`                          | Quicken's line type. 1 counts toward gross, and 2 and 6 are 401(k) lines. Other values are unknown.                                                                                                                                                              |
| `line_type_name`                     | Name of the line type: `gross_pay` (1), `employee_deduction` (2, a deduction or contribution, negative) or `employer_contribution` (6, a transfer to the plan account and an offsetting income line). `NULL` for other types, whose roles are not yet confirmed. |
| `amount`                             | Line amount.                                                                                                                                                                                                                                                     |
| `memo`                               | Line memo. Paychecks entered from the definition copy it to their split lines. `NULL` when the line has none.                                                                                                                                                    |

### `scheduled_transactions`

Scheduled bills, deposits and transfers (Bills & Income). One row per
schedule. Past instances are ordinary rows in `transactions`.

| Column                                    | Meaning                                                                                                                                                                                                                                                                                                                                                                                                           |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                                      | Primary key.                                                                                                                                                                                                                                                                                                                                                                                                      |
| `account_id`                              | → `accounts.id` the transaction is entered into.                                                                                                                                                                                                                                                                                                                                                                  |
| `next_date`                               | Next due date.                                                                                                                                                                                                                                                                                                                                                                                                    |
| `end_date`                                | Last date, or `NULL` if the schedule doesn't end.                                                                                                                                                                                                                                                                                                                                                                 |
| `remaining_payments`                      | Payments left, or `NULL` if unlimited.                                                                                                                                                                                                                                                                                                                                                                            |
| `amount`                                  | Amount for the next instance.                                                                                                                                                                                                                                                                                                                                                                                     |
| `stored_amount`                           | Amount stored on the schedule. Differs from `amount` unless `amount_type` is `fixed`.                                                                                                                                                                                                                                                                                                                             |
| `amount_type`                             | `fixed`, `estimated` (from recent payments), `card_balance`, `invalid`, `prior_year` (the payee's amount about a year earlier) or `stored`. `amount` is the stored amount for `fixed` and `stored`. It is 0 for `invalid` and `prior_year`, which the export does not compute.                                                                                                                                    |
| `payee`, `memo`                           | As entered.                                                                                                                                                                                                                                                                                                                                                                                                       |
| `category`, `category_id`                 | Category name and → `categories.id`.                                                                                                                                                                                                                                                                                                                                                                              |
| `transfer_account`, `transfer_account_id` | Other account of a transfer.                                                                                                                                                                                                                                                                                                                                                                                      |
| `frequency`                               | Quicken's text, such as `Monthly` or `Every 4 weeks`.                                                                                                                                                                                                                                                                                                                                                             |
| `method`                                  | Quicken's transaction type: `Payment`, `Deposit`, `Printed Check`, `Transaction Group`, `Online Payment`, `Repeating Payment`, `Customer Invoice`, `Vendor Invoice`, `Customer Payment`, `Vendor Payment`, `Bill Manager`, `Transfer`, `Investment Txn`, `Paycheck Deposit`, `Dividend Deposit` or `Interest Deposit`. A `Repeating Payment` always reads as `amount_type` `fixed` (not yet seen in a real file). |
| `entry_mode`                              | `remind` or `auto_enter`.                                                                                                                                                                                                                                                                                                                                                                                         |
| `lead_days`                               | Days before `next_date` that Quicken reminds you or enters it.                                                                                                                                                                                                                                                                                                                                                    |
| `loan_id`                                 | → `loans.id` when this schedule is a loan's payment.                                                                                                                                                                                                                                                                                                                                                              |
| `schedule_group`                          | Schedule group number 1-14, or `NULL` for none. A grouped schedule is a `Transaction Group` whose `amount` is the sum of the memorized transactions in that group. Not yet seen in a real file.                                                                                                                                                                                                                   |
| `average_payment_count`                   | For `estimated` schedules, how many recent payments Quicken averages (the average uses the lesser of this and the stored history, see below). `NULL` when unset.                                                                                                                                                                                                                                                  |
| `qdb_qid`                                 | Quicken's schedule ID. Unique.                                                                                                                                                                                                                                                                                                                                                                                    |

A split schedule's lines are in `scheduled_transaction_splits`:
`scheduled_transaction_id`, `line_number`, `category`, `category_id`,
`transfer_account`, `transfer_account_id` and `amount`. Schedules with more
than ten lines continue in further records; their lines are numbered on
(`line_number` above 9 is not yet seen in a real file).

Quicken suggests schedules it detects in your register and keeps the ones you
decline. Those proposals (list states `candidate` and `rejected`) are not your
schedules, so they and their detail rows are not exported.

The remaining detail tables each have one row per entry, keyed by
`scheduled_transaction_id` and a position:

| Table                                       | Columns                                                                                                                     | Meaning                                                                                                                                                                                                                                                                                 |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scheduled_transaction_amount_history`      | `position`, `amount`                                                                                                        | The up to six amounts Quicken keeps for an `estimated` schedule, newest first (`position` 1). `amount_type` `estimated` averages the first `average_payment_count` of them.                                                                                                             |
| `scheduled_transaction_skipped_occurrences` | `line_number`, `occurrence_date`, `amount`                                                                                  | Occurrences of the schedule you skipped, as far as the layout is decoded (the amount and the occurrence date). Only written when the schedule says it has a skip list. Not yet seen in a real file.                                                                                     |
| `scheduled_transaction_adjustments`         | `line_number`, `scheduled_date`, `new_date`, `amount`, `category`, `category_id`, `transfer_account`, `transfer_account_id` | Changes to a single occurrence: it moves to `new_date`, or takes a different `amount` or category. A column is `NULL` when that part is not changed. Memo, tag and split changes are not exported. Only written when the schedule says it has adjustments. Not yet seen in a real file. |

### `loans`, `loan_rate_changes`, `loan_payment_splits`

Loan details for loan accounts. An account is a loan to Quicken only if it has
a `loans` row. Some `Loan` accounts are plain liability accounts.

Quicken computes the current balance, rate, next due date and remaining term,
so they aren't exported. The balance is the loan account's register balance.
The rate and payment are the latest `loan_rate_changes` row on or before a
date, or the earliest row when none is that early: a loan set up after its
opening date can have its only row dated at the first payment due after setup.
The next due date is the linked schedule's `next_date`.

A loan set up with a past opening date also gets a `Balance Adjustment` row in
its register, dated the day it was set up. It holds the principal of the
payments Quicken assumed were made since the opening date, and it is not a
payment.

#### `loans`

| Column                           | Meaning                                                                                                                                                                                                                                                                                                                            |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`                             | Primary key.                                                                                                                                                                                                                                                                                                                       |
| `account_id`                     | → `accounts.id` of the loan account.                                                                                                                                                                                                                                                                                               |
| `lender`                         | Payee entered for the loan.                                                                                                                                                                                                                                                                                                        |
| `original_balance_cents`         | Opening balance.                                                                                                                                                                                                                                                                                                                   |
| `original_length`, `length_unit` | Original term as entered: `original_length` in `length_unit` (`years`, `months`, `weeks` or `payment periods`).                                                                                                                                                                                                                    |
| `original_years`                 | `original_length` when `length_unit` is `years`, otherwise `NULL`.                                                                                                                                                                                                                                                                 |
| `compounding_period`             | `monthly`, `semi-annually` or `daily`.                                                                                                                                                                                                                                                                                             |
| `interest_category_id`           | → `categories.id`, the category of payment split line 1 when the loan was created or last saved with two or more lines. `NULL` when unset (common) or the category is gone. Probable meaning, not yet confirmed. `NULL` even on a new loan with an interest line, so read the interest category from `loan_payment_splits` line 1. |
| `payments_per_year`              | 12 for monthly.                                                                                                                                                                                                                                                                                                                    |
| `opening_date`                   | Opening date.                                                                                                                                                                                                                                                                                                                      |
| `payment_kind`                   | `scheduled` (see `scheduled_transactions.loan_id`) or `memorized`.                                                                                                                                                                                                                                                                 |
| `pay_from_account_id`            | → `accounts.id` the payment comes from.                                                                                                                                                                                                                                                                                            |
| `record_qid`                     | Quicken's loan record ID. Unique.                                                                                                                                                                                                                                                                                                  |

#### `loan_rate_changes`

| Column           | Meaning                                                                                                                                                                                                                                |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `record_qid`     | Primary key. Not in date order.                                                                                                                                                                                                        |
| `loan_id`        | → `loans.id`.                                                                                                                                                                                                                          |
| `effective_date` | Date the rate or payment takes effect. The earliest row is the initial rate, which may be dated after the opening date (at the first payment due after the loan was set up).                                                           |
| `rate_percent`   | Annual interest rate from this date, in percent as entered in Quicken: 6.8 means 6.8%, not 0.068. Stored as a floating-point `REAL`, so compare it with a tolerance rather than `=`. `loans.compounding_period` says how it compounds. |
| `payment_cents`  | Payment from that date.                                                                                                                                                                                                                |

#### `loan_payment_splits`

| Column                      | Meaning            |
| --------------------------- | ------------------ |
| `loan_id`, `line_number`    | Primary key.       |
| `account_id`, `category_id` | The line's target. |
| `amount_cents`              | Line amount.       |

Line 0 is principal (in practice it holds the whole payment), line 1 interest,
line 2 extra principal, and later lines other amounts such as escrow. These
are the last saved template, not the next payment.

### `budgets`

Monthly budget amounts. Primary key `(budget_qid, year, month, item_index)`.
Query them through [`budget_lines`](#views), which carries every row of this
table with its target resolved.

| Column                      | Meaning                                                                                                                                                                                                       |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `budget_qid`, `budget_name` | Which budget.                                                                                                                                                                                                 |
| `budget_date`               | First day of the budget year, such as `2026-04-01`.                                                                                                                                                           |
| `fiscal_year`               | Quicken's label for the budget year: the calendar year for a January start, otherwise the year it ends (an April 2026 start is 2027).                                                                         |
| `year`, `month`             | Calendar month of the amount.                                                                                                                                                                                 |
| `item_count`, `item_index`  | Line position within the budget.                                                                                                                                                                              |
| `target_kind`               | What the line budgets: Quicken's integer kind, kept as stored (see the `target_kind` table after this one).                                                                                                   |
| `target_qdb_handle`         | Key of the target in the table that `target_kind` names. For kind 17 it is an account's `record_qid`, not a handle, and on a group row it is the group ID. Use `budget_lines` rather than joining it by hand. |
| `group_id`                  | Budget group: the row's own ID on a group row, otherwise its group. 0 for no group.                                                                                                                           |
| `group_name`                | Group name: `category_groups.name`, or `Paychecks`, `Loan Payments` or `Savings Goals`.                                                                                                                       |
| `is_group_row`              | 1 for a budget group row.                                                                                                                                                                                     |
| `is_budgeted`               | 1 when the line is in the budget.                                                                                                                                                                             |
| `is_parent_rollup`          | 1 for a parent category's rollup line.                                                                                                                                                                        |
| `is_everything_else`        | 1 for a parent's own remainder line (Quicken's "Everything Else").                                                                                                                                            |
| `is_summary_row`            | 1 for a summary row: a group row, or a parent's "Other" line (`is_group_row = 0`). The role is inferred; the rows it marks are confirmed.                                                                     |
| `is_whole_parent`           | 1 for a budgeted rollup line whose remainder is not budgeted: its own amount is the budget for the whole subtree.                                                                                             |
| `is_income`                 | 1 for an income line.                                                                                                                                                                                         |
| `rollover_enabled`          | 1 when rollover is enabled.                                                                                                                                                                                   |
| `budget_amount`             | Budgeted amount, signed like register amounts (see **Sign** after the `target_kind` table).                                                                                                                   |
| `secondary_amount`          | Manual rollover amount, if set.                                                                                                                                                                               |

| `target_kind` | Target                    | Join                                                                |
| ------------- | ------------------------- | ------------------------------------------------------------------- |
| 0             | Category                  | `categories.qdb_handle`, or `budget_category_remainders.qdb_handle` |
| 1, 2          | Transfer in, transfer out | `accounts.qdb_handle`                                               |
| 16            | Paycheck                  | `paychecks.qdb_handle`                                              |
| 17            | Loan payment              | `accounts.record_qid`                                               |
| 18            | Savings goal              | `accounts.qdb_handle`                                               |

- **Sign.** Amounts carry the cash-flow sign whatever `is_income` says:
  outflows (expense categories, transfers out, loan payments) are negative
  and inflows (income categories, transfers in, paycheck lines) are
  positive. An expense category listed on the income side, such as a
  payroll deduction, is still negative. Quicken prints the magnitude. A few
  expense lines hold positive amounts (budgeted refunds).
- **Transfer in** is `target_kind = 1`. Quicken marks exactly those lines
  with a flag, so no separate column exists.
- **Rollup lines** (`is_parent_rollup = 1`) show what Quicken shows: the
  parent's own lines plus the lines of its in-budget descendants. Leave them
  out before summing, except whole-parent lines (`is_whole_parent = 1`): their
  amount is the parent's budget and nothing under them is budgeted.
- **A parent with subcategories has two more lines of its own**, both with
  the parent's `category_id`: Quicken's "Other" line (`is_summary_row = 1`) and
  "Everything Else" (`is_everything_else = 1`). Either can be budgeted, and
  both count toward the rollup along with the subcategories' lines.
- **Group membership is per year**, so a line can sit in a different group
  than its category's current `group_id`.
- **Budget years** have 12 months from the budget's start month. Only
  per-budget start months are seen in real files, not Quicken's file-wide
  fiscal year.
- **Keep old exports if you need budget history.** Quicken can
  [drop historical budget items](https://github.com/davidski/quicken-qdf-format/blob/main/docs/budgets.md#historical-budget-maintenance)
  without a budget edit. An item with no target stays, as `unresolved` in
  `budget_lines`.

### `budget_category_remainders`

Quicken's hidden `Parent:ZZZZZ` categories. Budgets use one to hold the rest
of a parent category, the part not under any of its subcategories. Columns:
`qdb_handle`, `name` (such as `Food:ZZZZZ`) and `parent_name` (such as
`Food`). They are never in `categories`, and `budget_lines` assigns their
lines to the parent.

### Saved reports

Quicken's saved reports, mainly for reproducing them.

| Table                  | Contents                                                                                                                                                                                                                                                                                                                                                                                           |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `reports`              | One row per report: `name`, `report_type` and `report_type_name`, Quicken's `qdb_index` and `qdb_qid`, and the two watermarks `next_record_qid` and `next_catalog_handle` (see **Watermarks** after this table).                                                                                                                                                                                   |
| `report_components`    | Each component's settings (date range, interval, grouping, rounding, sorting, filters), each as a raw `*_code` and a decoded text column. `status_filter_all` is 1 when every cleared status is included. `budget_qid` is a budget report's selected budget (`budgets.budget_qid`). `interval` is `Month` for a budget report with a column per month and `NULL` for one covering the whole range. |
| `report_filter_groups` | Filter lists per component (`component_id` → `report_components.id`), numbered by `group_index`. `semantic_kind` is `account`, `category` or `tag`. `slot_count` is the list's capacity and `selected_count` the number of entries in it.                                                                                                                                                          |
| `report_filter_values` | Entries in each list (`filter_group_id` → `report_filter_groups.id`) at position `slot`. `entity_ref` is the entry's account, category or tag handle, `entity_name` its name and `catalog_type` its catalog family. Both are `NULL` when the handle is no longer in the catalog. See **Filter lists** after this table.                                                                            |

**Watermarks.** `next_record_qid` is the next record ID Quicken would have
assigned when the report was saved. Accounts whose `record_qid` is at or above
it were created later, and an except-selected account list never includes
them. `next_catalog_handle` is the same for the account and category catalog:
categories whose `qdb_handle` is at or above it were created later, and
Quicken leaves them out only when you choose "View the report as I saved it"
in its Saved Report Alert.

**Filter lists.** `report_components.account_filter_mode` says whether the
account list holds the ticked accounts (`Only selected accounts`) or the
unticked ones (`All accounts except selected`). A populated category list holds
the unticked categories (`All categories except selected`).

**Custom date ranges.** A `date_range` of `Custom to date` runs from
`custom_start_date` to the export date, and `custom_end_date` is `NULL`.

## Views

| View                           | Contents                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `banking_account_balances`     | Banking, cash and credit card balance periods with `account_name`, `account_type` and `balance`.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `investment_account_balances`  | Investment account periods with account name and type.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `investment_position_balances` | Position periods with account name and type, `security_name` and `symbol`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `budget_lines`                 | `budgets` with each target resolved. See [`budget_lines` columns](#budget_lines-columns).                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `report_settings`              | Reports flattened with their components and selected filters.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `unpaired_transfers`           | Register transactions only: transfers with no linked other leg, excluding opening balances, with `account_name`. Split lines are not checked: see the query after this table. Some old or zero-amount rows always remain, so compare with an earlier export rather than expecting none. A transfer whose other account is gone, which Quicken's Validate and Repair points at its internal "Unspecified Account", appears here with that name in `transfer_account` and a `NULL` `transfer_account_id`: Quicken's internal accounts are not exported. |

`unpaired_transfers` does not cover split lines. A split line that transfers
to another account often has no `transfer_transaction_id` even though the other
account holds a transaction that links back to the parent. That proves the
parent is linked, not which line the other leg belongs to. Check split lines
separately, and never add these counts to `unpaired_transfers` as missing
transfers:

```sql
SELECT EXISTS (
         SELECT 1 FROM transactions AS leg
         WHERE leg.transfer_transaction_id = t.id
           AND leg.account_id = s.transfer_account_id
       ) AS has_parent_link,
       COUNT(*) AS lines
FROM transaction_splits AS s
JOIN transactions AS t ON t.id = s.transaction_id
JOIN accounts AS a ON a.id = t.account_id
WHERE s.transfer_account IS NOT NULL AND s.transfer_account IS NOT a.name
  AND s.transfer_transaction_id IS NULL
GROUP BY 1;
```

### `budget_lines` columns

`budget_lines` keeps every budget line and resolves each target only in the
table its `target_kind` names.

| Column                                                                                                                                  | Meaning                                                                                                            |
| --------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `budget_qid`, `budget_name`, `fiscal_year`, `year`, `month`, `item_index`, `target_kind`, `target_qdb_handle`, `group_id`, `group_name` | As in `budgets`.                                                                                                   |
| `budget_amount`, `secondary_amount`                                                                                                     | As in `budgets`.                                                                                                   |
| `is_budgeted`, `is_parent_rollup`, `is_everything_else`, `is_summary_row`, `is_whole_parent`, `is_income`, `rollover_enabled`           | As in `budgets`. `is_group_row` is not carried: use `category_status = 'budget_group'`.                            |
| `category_id`, `category_name`                                                                                                          | → `categories.id` and its name, for a category line. For a `:ZZZZZ` line, the parent category.                     |
| `is_parent_remainder`                                                                                                                   | 1 for a `:ZZZZZ` line.                                                                                             |
| `account_id`, `account_name`                                                                                                            | → `accounts.id` and its name, for transfer, loan and savings-goal lines. An orphaned account has a name but no ID. |
| `paycheck_name`                                                                                                                         | The paycheck's name, for a paycheck line.                                                                          |
| `has_manual_rollover_amount`                                                                                                            | 1 when `secondary_amount` is nonzero.                                                                              |
| `category_status`                                                                                                                       | What the line resolved to. See the next table.                                                                     |

| `category_status`  | Meaning                                              |
| ------------------ | ---------------------------------------------------- |
| `category`         | A category.                                          |
| `group`            | A `:ZZZZZ` group remainder, assigned to its parent.  |
| `budget_group`     | A group row.                                         |
| `account`          | A transfer, loan or savings-goal account.            |
| `orphaned_account` | An account found only in `account_orphans`.          |
| `paycheck`         | A paycheck.                                          |
| `unresolved`       | An unknown kind, or a handle missing from its table. |

## Example queries

Spending by expense category for a month, using split lines where present.
Transfers and uncategorized rows have no `category_id`, so the join leaves
them out:

```sql
SELECT COALESCE(s.category, t.category) AS category,
       SUM(COALESCE(s.amount_cents, t.amount_cents)) / 100.0 AS total
FROM transactions t
LEFT JOIN transaction_splits s ON s.transaction_id = t.id
JOIN categories c ON c.id = COALESCE(s.category_id, t.category_id)
WHERE t.transaction_date BETWEEN '2026-09-01' AND '2026-09-30'
  AND c.is_income = 0
GROUP BY 1
ORDER BY total;
```

Banking, cash and credit card balances on a date:

```sql
SELECT account_name, balance
FROM banking_account_balances
WHERE balance_date <= '2026-09-30'
  AND (next_balance_date IS NULL OR next_balance_date > '2026-09-30');
```

Investment account values on a date:

```sql
SELECT account_name, cash_balance, investment_value, total_value
FROM investment_account_balances
WHERE balance_date <= '2026-09-30'
  AND (next_balance_date IS NULL OR next_balance_date > '2026-09-30');
```

Loan, asset, house and vehicle accounts have no balance series. Sum their
`transactions.amount_cents` up to the date instead.
