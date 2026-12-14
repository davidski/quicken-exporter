# SQLite schema

What the export database contains. The source of truth is `SCHEMA` in
`src/qdf_tools/sqlite_export.py` and `REPORT_SCHEMA` in
`src/qdf_tools/qdb_reports.py`; update this page when those change.
The home inventory export is a separate database; see
[qhi-sqlite-schema.md](qhi-sqlite-schema.md).

Current `schema_version`: **65**. Every export has the same tables; the saved-report tables are empty when
the source has no saved reports.
Version 51 added decoded paycheck definitions and line items, plus paycheck
resolution in `budget_analytics`.
Version 52 accepts the native scheduled transaction method `Paycheck Deposit`.
Version 53 added `budgets.target_kind` and `budgets.group_id`. `budget_analytics`
now resolves each budget row only in the table its target kind names, adds the
`budget_group` status, and drops `ambiguous` (also from
`paycheck_items.target_kind`). It also made `paychecks.qdb_handle` the paycheck
ID that budgets reference and added `paychecks.record_qid`.
Version 54 added `catalog_only_accounts` and the `catalog_account` status in
`budget_analytics`.
Version 55 added account subtypes, IRA designations, tax-deferred and single
mutual fund flags, and credit limits to `accounts`.
Version 56 added `transaction_notes` and `transaction_attachments`.
Version 57 adds `accounts.record_qid` and resolves loan budget targets through it.
Version 58 adds native category descriptions, group handles and names, and tax-line reference codes to `categories`.
Version 59 adds `lot_assignments` and `securities.uses_average_cost`.
Version 60 adds `categories.tax_line_item_label` and `metadata.tax_schedule_sha256`.
Version 61 adds `categories.is_hidden`, the Category List hidden status from the native category record.
Version 62 adds `tags.is_hidden` and `tags.description` from the native tag record.
Version 63 removes the always-NULL `fi_transactions.cleared` column; cleared
status belongs to the linked register transaction.
Version 64 adds the per-security fields from the native
0x0f2 record to `securities`: investment-type index, decoded type code and label, asset class,
`cusip_id_fallback`, `cusip_cache_count`, and the Watch, Hide and Download Quotes flags. It
also adds the per-BID CUSIP cache table `security_cusip_ids`. These are NULL for an extract
without the 0x0f2 record (and `cusip_cache_count` without a 0x0f3 record for that security).
The type code and label need `qdb-security-types.tsv`, and the cache needs `qdb-type-0f3.bin`.
Version 65 adds `category_groups`, `budgets.group_name`, `loans`,
`loan_rate_changes`, `loan_payment_splits` and `scheduled_transactions.loan_id`.
It renames `categories.group_qdb_handle` to `group_id`. `categories.group_name`
now comes from the category-group record; earlier versions took it from the
tag catalog, which only shares the numbering, so it was wrong.
Version 37 added `transaction_splits.transfer_transaction_id`.
Version 38 added `budget_analytics.category_status`.
Version 41 fixed the decimal scale of money, shares and prices; added the
`*_cents` columns and the `export_date` and `source_as_of` metadata keys; made
`qdb_register_ref` unique; and limited `cleared` to `c` and `R`.
Version 43 made every table `STRICT` and `transactions.account_id` `NOT NULL`,
and added `*_numeric` and `*_cents` columns for `fi_transactions.amount` and
`scheduled_transactions.stored_amount`.
Version 45 removed the constant `source_format`, `security_price_source` and
`account_*_source` metadata keys, and the constant `qdb_record_type` column
from `transactions` and `fi_transactions`. Version 46 made the saved-report
tables part of every export, so there is one schema version instead of a
base/with-reports pair (earlier exports without reports wrote one less), and
removed the undecoded `reports.format_word_04/08/0c`, `reports.record_size` and
the always-empty `report_components.budget`.
Version 47 added `scheduled_transactions.entry_mode` and renamed
`reminder_lead_days` to `lead_days`.
Version 48 removed the raw `report_component_setting_words` and
`report_filter_header_words` tables and the `unknown` filter groups, labelled
filter group 9 `tag`, and added `report_components.status_filter_all`.
Version 49 made `budgets.year` and `month` the calendar month of each amount
(they were the storage slot, which is only the calendar month for a budget
starting in January) and added `budgets.fiscal_year` and
`budget_analytics.fiscal_year`.
Version 50 (breaking):

- Renamed `investment_transactions.transfer_account` to
  `transfer_account_qdb_handle`, `budgets.category_qid` (and the
  `budget_analytics` column) to `category_qdb_handle`,
  `report_components.report_definition_id` to `report_id`, and the REAL
  columns of the investment interval views to `*_numeric`
  (`cash_balance_value`, `investment_value_amount`, `total_value_amount`,
  `share_balance`, `price_value` and `market_value_amount` before).
- Removed the `extract_date` metadata key (use `export_date`),
  `security_prices.id`, and the `NULL`-dated opening row of
  `banking_account_balance_periods`.
- Made `security_prices`, `budgets` and the balance-period tables
  `WITHOUT ROWID`, keyed by their natural primary key, and dropped indexes
  that repeated a key.
- Added `security_id`, `tag_id` and `transfer_account_id` beside the name
  columns; `shares_numeric` on `investment_transactions` and
  `investment_position_balance_periods`; `transactions.quantity_numeric`; and
  `*_cents` in the interval views and `budget_analytics`.
- Made `accounts.qdb_handle` and `categories.qdb_handle` unique;
  `transaction_date` and `amount` on `transactions` and `fi_transactions`, and
  `fi_transactions.account_id`, `NOT NULL`; and added `CHECK`s on dates,
  booleans, `account_type`, `amount_type`, `method`, `semantic_kind` and
  period order. `account_type` is `NULL` instead of a placeholder such as
  `Bank` or `Transfer`.
- Stopped writing `transactions` newest-first and `categories` and `tags` in
  name order.

**Reading the file requires SQLite 3.37 or later** (2021-11). Older libraries
cannot open a database with `STRICT` tables and report a malformed schema.

## Conventions

- **Every table is `STRICT`**, so a value of the wrong type fails the export.
- **Each export writes a new file.** An existing file at the destination is
  replaced, never upgraded in place.
- **Rows have no guaranteed order.** Use `ORDER BY`; ids are assigned in
  write order and are not stable across exports.
- **Foreign keys hold.** The export fails if any foreign key points at a
  missing row.
- **Planner statistics are included.** The export ends with `ANALYZE`, so
  `sqlite_stat1` exists and read-only readers get index choices from it.
- **Money, prices, shares are `TEXT`** holding fixed-scale decimal strings:
  money always has two decimal places (`-42.10`, `0.00`); shares and prices
  always have eight (`12.50000000`). Derived values (market and investment
  values) are rounded half-even to that scale. `NaN` and infinite values fail
  the export. Every such column has a
  `*_numeric` `REAL` generated column (`CAST(x AS REAL)`) for comparing and
  sorting.
- **Exact money arithmetic uses `*_cents`**, `INTEGER` generated columns
  (`NULL` when the source is `NULL`): `amount_cents` on `transactions`,
  `transaction_splits`, `scheduled_transactions` and
  `scheduled_transaction_splits`; `transactions.commission_cents`;
  `fi_transactions.amount_cents`; `scheduled_transactions.stored_amount_cents`;
  `budget_amount_cents` and `secondary_amount_cents` on `budgets`;
  `investment_amount_cents`, `transaction_amount_cents` and
  `native_cash_balance_cents` on `investment_transactions`;
  `cash_balance_cents`, `investment_value_cents` and `total_value_cents` on
  `investment_account_balance_periods`; and
  `investment_position_balance_periods.market_value_cents`.
  `banking_account_balance_periods.balance_cents` is a stored integer. The
  balance-interval views and `budget_analytics` pass the `*_cents` columns
  through.
- **`WITHOUT ROWID` tables** (`budgets`, `security_prices` and the
  balance-period tables) have no `rowid`; use their primary key.
- **Dates are `TEXT`**, ISO `YYYY-MM-DD`. A `CHECK` rejects any other form or
  an impossible date.
- **Booleans are `INTEGER`** 0/1 (`is_*` columns), enforced by a `CHECK`.
- **`qdb_*` columns** are raw Quicken database (QDB) identifiers: handles,
  internal IDs, register refs. Use them to trace a row back to the source or
  to join tables that share a QDB key (for example `budgets.category_qdb_handle` →
  `categories.qdb_handle`).
- **Enumerated text columns** (`accounts.account_type`, `cleared`,
  `payee_source`, `link_method`, `cash_balance_status`, `cash_balance_source`,
  `scheduled_transactions.amount_type`, `method` and `entry_mode`,
  `report_filter_groups.semantic_kind`) have `CHECK` constraints, so an
  unexpected decoded value fails the export instead of reaching queries.
  `investment_transactions.transaction_type` is Quicken's action name passed
  through as is, so it has no `CHECK`.
- **Balance periods** hold one row per date where a balance changes. A
  row is valid from `balance_date` (inclusive) to `next_balance_date`
  (exclusive), and `next_balance_date` is always later than `balance_date`;
  it is `NULL` on the latest row. To get the
  balance on day `D`:
  `balance_date <= D AND (next_balance_date IS NULL OR next_balance_date > D)`.

## Relationships

```mermaid
erDiagram
    accounts ||--o{ transactions : account_id
    accounts ||--o{ fi_transactions : account_id
    accounts ||--o{ investment_transactions : account_id
    accounts ||--o{ banking_account_balance_periods : account_id
    accounts ||--o{ investment_account_balance_periods : account_id
    accounts ||--o{ investment_position_balance_periods : account_id
    accounts |o--o{ scheduled_transactions : account_id
    accounts ||--o| loans : account_id
    loans ||--o{ loan_rate_changes : loan_id
    loans ||--o{ loan_payment_splits : loan_id
    loans |o--o{ scheduled_transactions : loan_id
    category_groups |o--o{ categories : group_id
    scheduled_transactions ||--o{ scheduled_transaction_splits : scheduled_transaction_id
    transactions ||--o{ transaction_splits : transaction_id
    transactions ||--o| transaction_notes : transaction_id
    transactions ||--o{ transaction_attachments : transaction_id
    transactions ||--o{ lot_assignments : acquisition_transaction_id
    transactions ||--o{ lot_assignments : closing_transaction_id
    transactions |o--o| transactions : transfer_transaction_id
    transaction_splits |o--o| transactions : transfer_transaction_id
    categories |o--o{ categories : parent_id
    categories |o--o{ transactions : category_id
    categories |o--o{ transaction_splits : category_id
    categories |o--o{ scheduled_transactions : category_id
    categories |o--o{ scheduled_transaction_splits : category_id
    tags |o--o{ transactions : tag_id
    tags |o--o{ transaction_splits : tag_id
    accounts |o--o{ transactions : transfer_account_id
    securities |o--o{ transactions : security_id
    transactions |o--o{ fi_transactions : register_transaction_id
    transactions |o--o{ investment_transactions : transaction_id
    securities ||--o{ security_prices : security_id
    securities |o--o{ investment_transactions : security_id
    securities ||--o{ investment_position_balance_periods : security_id
    categories ||--o{ budgets : "qdb_handle = category_qdb_handle"
    reports ||--o{ report_components : report_id
    report_components ||--o{ report_filter_groups : component_id
    report_filter_groups ||--o{ report_filter_values : filter_group_id
```

Name columns have an id foreign key beside them: `category_id`, `tag_id`,
`transfer_account_id` (→ `accounts.id`) and `transactions.security_id`
(schema 50+ for all but `category_id`). Prefer the id for joins, since names
change when a category, tag or account is renamed. The id is `NULL` when the
name is, and `security_id` is also `NULL` when two securities share the name.

## Tables

### `metadata`

Key/value facts about the export (`key` primary key, `value` text).
Common keys: `schema_version`, `source_name`, `export_date`, `source_as_of`,
`transaction_count`, `paycheck_count`, `paycheck_item_count`, `security_count`, `security_price_count`,
`budget_count`, `budget_year_count`, `saved_report_count`.

- `export_date`: the day the database was written. Exports before schema 50
  also hold it as `extract_date`.
- `tax_schedule_sha256` (schema 60+): SHA-256 of the `TAX.SCD` file that filled
  `categories.tax_line_item_label`. Absent when the export had no tax schedule.
- `source_as_of`: the source QDF file's modification time (ISO 8601 with UTC
  offset), so an old source stays visible even in a new export. Absent when the
  export ran from an extraction directory without `--qdf-path`.

### `accounts`

One row per Quicken account, including closed and hidden ones.

| Column | Meaning |
|---|---|
| `id` | Primary key. |
| `name` | Account name (unique). |
| `account_type` | `Investing`, `Banking`, `Credit Card`, `Loan`, `Asset`, `Vehicle`, `House`, `Cash`; `NULL` when the account catalog has no type for it (an account known only as a transfer target, say). |
| `record_qid` | Unique account record ID used by loan budget items. NULL when unavailable. |
| `qdb_handle` | Account handle in the QDB (unique; `NULL` for a name with no catalog entry). |
| `account_subtype` | `Savings`, `House`, `Vehicle`, `Brokerage`, `401(k)`, `IRA`, `DRIP` or `529`. Unknown or unavailable subtypes are `NULL`. The broad `account_type` is unchanged. |
| `ira_type` | For the IRA subtype, `Unspecified`, `Traditional`, `Roth`, `Coverdell ESA`, `Keogh`, `SEP` or `SIMPLE`. `Unspecified` is a stored designation. `NULL` means unavailable, unrecognized or inapplicable. |
| `is_tax_deferred` | Quicken's account setting. Independent of IRA designation. |
| `is_single_mutual_fund` | Independent of subtype. Quicken's IRA test requires `account_subtype = 'IRA'` and `is_single_mutual_fund = 0`. |
| `credit_limit_cents` | Credit card limit in integer cents. Zero is preserved and may mean unset. `NULL` for other accounts or missing data. |
| `is_closed` | Account is closed. |
| `is_separate` | Marked "separate" (excluded from reports/budgets). |
| `is_hidden`, `is_hidden_in_bar`, `is_hidden_in_list` | Quicken visibility flags. Hidden usually means retired, not junk. |

Older account status extracts supply the subtype only. The other four new
columns are `NULL` for those extracts. Savings, DRIP, 529 and IRA designations
beyond Unspecified, Traditional and Roth have not been checked in real files.

`catalog_only_accounts` lists account records in Quicken's name catalog that
Quicken's own account list leaves out, so they have no `accounts` row:
`qdb_handle`, `name` and `account_type` (from the catalog). One seen in practice
had a placeholder name, no transactions and only zero budget lines, which
fits a deleted account that a budget still references (Inferred). Budget lines
that target one get `budget_analytics.category_status = 'catalog_account'`.

### `categories`, `tags`

Name lists. `id`, unique `name`, `qdb_handle` (unique in `categories`). Tags also have
`is_hidden` (non-null integer 0 or 1; 1 means hidden in the Tag List) and
optional `description` (NULL when absent or empty). Source formats without
native tag metadata use the default hidden value 0 and NULL description.
Category names use Quicken's
`Parent:Child` form. `categories` also has `parent_id` (→ `categories.id`,
`NULL` at the top level) and `depth` (0 at the top level). A parent that
appears only inside a child's name is added as its own row, with no
`qdb_handle`. Native QDB exports also provide `description`, `group_id`
(→ `category_groups.id`), `group_name`, `tax_line_item_ref` and `is_hidden`. `is_hidden` is a non-null
integer: 1 when the category is hidden in Quicken's Category List, else 0.
Hidden categories remain in the export. Native categories read this status from
the QDF category record; categories without a native record use the default 0.
The tax field is a numeric reference code.
`tax_line_item_label` is its displayed label, taken from Quicken's `TAX.SCD` file
when the export runs with `--tax-schedule` (the Windows wrapper passes it when the
file is in the Quicken directory). It is `NULL` when no schedule was given or the
reference is not in that file. The column is `NULL` for source formats without
this metadata. Descriptions and
group names are also `NULL` when their text cannot be resolved; the group ID
is retained when available. See the [QDF category record reference](https://github.com/davidski/quicken-qdf-format/blob/main/docs/categories.md)
for the underlying record fields.

`category_groups` lists Quicken's category groups (Category List →
Category Groups): `id`, `sort_index` (zero-based display order) and `name`.
IDs are not dense; deleted groups leave gaps.

`category_group_sentinels` holds Quicken's hidden
`Parent:ZZZZZ` group-remainder entries: `qdb_handle`, `name` (the sentinel,
e.g. `Food:ZZZZZ`) and `parent_name` (the name minus `:ZZZZZ`, e.g. `Food`;
nested sentinels keep their full parent, e.g. `A:B:ZZZZZ` → `A:B`). Sentinels
are never in `categories`. Budget lines that target one are
attributed to the parent through `budget_analytics`.

### `paychecks`, `paycheck_items`

`paychecks` stores each native paycheck definition, keyed by
`qdb_handle`: the paycheck ID that budget items (`budgets.target_kind = 16`) and
register paycheck rows reference. It is its own numbering and can equal a
category or account handle. `record_qid` is the paycheck record's own QDB ID,
a different number that only Quicken's paycheck lookups use. `gross_amount` follows Quicken's gross getter: it sums line
amounts with `line_type = 1`, or uses the stored gross when the definition has
no lines. `paycheck_items` stores each ordered line's target handle, amount,
raw flags, and line type. `target_kind` is `account` or `category` (both come
from one catalog numbering; an account record also kept as a category, such as
`Cash`, resolves as `account`), or `unresolved` for any other handle. Join
`category_id` or `account_id` for the resolved name. The record layout was
decoded from one Quicken build (27.1) and has not been checked on others. `amount` and `gross_amount` are fixed two-decimal
strings with numeric and cents columns for querying. The QDB line-type values
are retained as integers; type 1 contributes to gross, and Quicken's 401(k)
account updater recognizes types 2 and 6. Other line-type meanings are not
assigned.

| Table | Important columns |
|---|---|
| `paychecks` | `qdb_handle` (primary key), `record_qid`, `name`, `gross_amount`, `gross_amount_numeric`, `gross_amount_cents` |
| `paycheck_items` | `paycheck_qdb_handle`, `line_number` (composite primary key), `target_qdb_handle`, `target_kind`, `category_id`, `account_id`, `line_type`, `flags`, `amount`, `amount_numeric`, `amount_cents` |

### `transactions`

The register: one row per transaction in banking, credit, and asset
accounts (plus cash-side investment register entries).

| Column | Meaning |
|---|---|
| `id` | Primary key. |
| `account_id` | → `accounts.id`. Never `NULL`. |
| `transaction_date` | Posting date. Never `NULL`. |
| `amount` / `amount_numeric` | Signed amount, never `NULL`; negative is money out. For investment rows with a security, the magnitude is the cash amount and the sign is the direction: `Bought`, `SoldX` and `Removed` are negative (cash or shares leave the account); other security actions (`Sold`, `BoughtX`, `Added`, dividends, …) are non-negative. Cash-only rows keep Quicken's signed amount. |
| `payee` | Payee as shown in the register. |
| `downloaded_payee` | Payee as the bank sent it, when different. |
| `payee_source` | Which source field `payee` came from (often `NULL`). |
| `memo`, `number` | Memo and check number. |
| `fit_id` | Bank's download ID (FITID), when downloaded. |
| `security`, `price`, `quantity` | Investment details when the row is an investment action. |
| `security_id` | → `securities.id` of `security`. |
| `commission` / `commission_numeric` | Commission or fee on an investment trade (`Bought`, `Sold`, `BoughtX`, `SoldX`), from register offset `0xAB`; `NULL` when zero or not a trade. A sale of shares to pay a fee carries the whole gross amount here. |
| `category`, `tag` / `tag_id` | Category/tag name; `tag_id` → `tags.id`. A split parent has category `--Split--` and its lines in `transaction_splits` sum to its amount. |
| `category_id` | → `categories.id`; `NULL` for transfers, splits, and uncategorized rows. |
| `transfer_account` / `transfer_account_id` | Other account's name (and `accounts.id`) if this is a transfer. An opening-balance row names its own account here; it is not a transfer. |
| `transfer_transaction_id` | → `transactions.id` of the other transfer leg. Set when the legs point at each other, or when this row points at a row in its `transfer_account`. A split parent can carry a parent-level link here, since a split can transfer to several accounts; its transfer lines link through `transaction_splits.transfer_transaction_id` instead. A split parent is never used as a line-link leg. |
| `cleared` | `R` reconciled, `c` cleared, `NULL` uncleared. |
| `qdb_internal_id`, `qdb_register_ref` | Source identifiers. `qdb_register_ref` is unique when set; a duplicate fails the export. |
| `transfer_qdb_register_ref` | Raw `GetTransferQid` value (register offset `0x56`). Quicken reuses it on non-transfer rows; use `transfer_transaction_id` instead. |

Indexed on date, (account, date), payee, `category_id`, `qdb_register_ref`,
and `transfer_transaction_id`.

### `transaction_splits`

Split lines of a transaction. `transaction_id` → `transactions.id`,
`line_number` (unique per transaction), `category`, `category_id`
(→ `categories.id`), `transfer_account` / `transfer_account_id`, `memo`, `tag` / `tag_id`
(as on `transactions`), `amount` / `amount_numeric`. Use split amounts, not the parent,
when grouping by category.

`transfer_transaction_id` (schema 37+) → `transactions.id` of the leg in
`transfer_account` for a transfer line. It is set only when the pair is unique
in both directions: the line has exactly one candidate leg, and the leg has
exactly one candidate line. A candidate leg is a non-split-parent row whose
`transfer_transaction_id` points at this line's parent, whose account name is
this line's `transfer_account`, and whose amount is the negative of the line's
(within half a cent). Otherwise it is `NULL`, including two identical
lines to one account, two legs against one line, and a leg equal to the sum of
several lines. The parent-level link on `transactions` is unaffected.

### `transaction_notes`

Quicken's Notes and Flags for a register transaction (schema 56+). One row per
transaction that has a note or a flag; most have neither.

| Column | Meaning |
|---|---|
| `transaction_id` | Primary key, → `transactions.id`. |
| `note` | Note text, or `NULL` for a flag with no note. |
| `is_flagged` | Transaction is flagged. |
| `flag_color` | `Red`, `Yellow`, `Green`, `Blue` or `White` when flagged, else `NULL`. Green has been checked against a saved file; the others follow the order of Quicken's colour list (Inferred). |

The flag's follow-up alert date is not exported: Quicken keeps it in a
per-user alerts file, not in the QDF.

### `transaction_attachments`

Files attached to a register transaction (schema 56+). Rows are written
whether or not the files themselves are exported.

| Column | Meaning |
|---|---|
| `id` | Primary key. |
| `transaction_id` | → `transactions.id`. |
| `qdb_qid` | Quicken's attachment ID (unique). |
| `attachment_type` | `statement`, `check`, `receipt`, `invoice`, `confirmation`, `warranty` or `other`, as chosen in Quicken. |
| `original_filename` | Name of the file the user attached, as Quicken recorded it. |
| `extension` | Lower-case extension of Quicken's stored copy, for example `pdf`. |
| `attachment_date` | Date Quicken recorded for the attachment. |
| `second_date` | A second date in the record; equal to `attachment_date` in every file checked, role unconfirmed. |
| `size_bytes`, `sha256` | Size and SHA-256 (lower-case hex) of the decrypted file. `NULL` when the file was not exported: attachments are decrypted only with `-ExportAttachments`. |
| `exported_path` | Where the export wrote the file, relative to the database's directory (`<db-stem>-attachments/<qdb_qid>_<name>`, `/`-separated), or `NULL` when it was not exported. |

Files are written only with `-ExportAttachments` (`--export-attachments` in
`export_financial_sqlite.py`); without it the export prints a warning with the
number left out. The file name is the original name reduced to letters,
digits, `.`, `_`, `-` and spaces. Attachment files are never deleted, by
either the export or the scheduled publish (`ExportAttachments` in its
config, which copies new or changed files): stale files from earlier exports
stay.

Untested: unencrypted, cloud-only and password-protected-file attachments,
and the two other attachment-list record types Quicken uses for some
transaction kinds (not read). An attachment that fails to decrypt is counted
in the warning, with `NULL` size, hash and path.

### `fi_transactions`

Downloaded bank (financial institution) records, matched to the register
where possible.

| Column | Meaning |
|---|---|
| `register_transaction_id` | → `transactions.id` that this download was matched to, or `NULL`. |
| `account_id` | → `accounts.id`. Never `NULL`. |
| `transaction_date`, `amount` / `amount_numeric`, `payee`, `fit_id` | As downloaded. `transaction_date` and `amount` are never `NULL`. |
| `qdb_internal_id` (unique), `qdb_register_ref` | Source identifiers. |
| `link_method` | How the match was made: `FITID/0x086`, `0x096` (register link), or `NULL` (unmatched). |

### `securities`

`id`, `qdb_security_ref` (unique), `name`, `symbol`, `uses_average_cost`,
`security_type_index`, `security_type_code`, `security_type`, `asset_class_code`, `asset_class`,
`cusip_id_fallback`, `cusip_cache_count`, `is_watched`, `is_hidden`, `download_quotes`.
Related table: `security_cusip_ids`, below.

`name` is the full security name. The qaccess name API stops at 32 bytes, so
when the extracted name is a prefix of the name in `qdb-type-0f2.bin`, the
longer one is used.

`uses_average_cost` (schema 59+) is 1 when the security is set to average
cost. Probable: it is the bit Quicken's own average-cost check reads, set
only on funds in the file checked, but it has not been compared with
Quicken's UI.

Schema 64+ fields. All are NULL when the extract has no `qdb-type-0f2.bin` record
for the security (older extracts).

- `is_watched`, `is_hidden`, `download_quotes` (0/1): the Watch, Hide and Download
  Quotes flags. The qaccess serializer key names and the Quicken screenshots
  confirm them; Hide matched all 25 visible rows.

- `security_type_index`: the raw byte at 0xB3, 1-based. It is not a label. Use
  `security_type` for the name.

- `security_type_code`: the code `_SEC_GetTypeID@8` in `qaccess.dll` returns for that
  index. The extractor calls it with `index - 1` after `FHGetHeader`, which loads the QDB
  header resource. The code is the high byte of the 6-byte investment-table entry at
  header offset 0x46 + 6 × (index − 1) + 5. `FHGetHeader` does not report success, so a
  header that did not load would read as 0 (unset), not as a label. Indices above 32 are
  NULL: the table is inferred to hold 32 entries (0x46–0x105), and past that qaccess reads
  the next table. Raw 0 and code 0 are NULL. Codes outside the table are kept as numbers
  with a NULL label. Codes 1–13 are covered by the table below.

- `security_type`: the label for the code, from `qwmain.dll`'s en-US string table
  (resource IDs 0x2f1e–0x2f36, selected by the switch at RVA 0x254841 that the only caller,
  RVA 0x26043b, uses with record byte 0xB3):

  | code | label | code | label |
  |---|---|---|---|
  | 1 | Other | 8 | ESPP |
  | 2 | Bond | 9 | US Savings Bond |
  | 3 | CD | 10 | Option |
  | 4 | Emp. Stock Opt. | 11 | Crypto |
  | 5 | Market Index | 12 | Inv Partnership |
  | 6 | Mutual Fund | 13 | RSU |
  | 7 | Stock | | |

  These are the strings Quicken uses for the security type in those dialogs, abbreviations
  included. Not checked against a screenshot. A second label function in `qwmain.dll`
  (`MapInvSecTypeEnumToString`) was not reconciled with this table.

- `asset_class_code` is the u16 at 0xC0 and is authoritative. `asset_class` is its
  label from Quicken's US table (0 Unclassified through 0xFFFF Asset Mixture,
  with 14-21 as Custom1-Custom8). Codes outside that table, and any non-US
  country profile, may have different labels, so `asset_class` can be NULL or
  wrong for those. The profile country is not exported.

- `cusip_id_fallback`: the text the string-pool reference at 0xD4 resolves to through
  `qdb-string-map.tsv`. This is the fallback value, not the CUSIP that the Security List
  shows. Quicken uses it only when no `security_cusip_ids` row for the BID has a nonzero
  ref. It matched 16 of 17 nonblank and 8 of 8 blank screenshot cells, from the older
  export. One nonblank, untruncated value is unexplained, so treat it as unverified.

- `cusip_cache_count`: the raw u16 entry count at +4 of the security's 0x0f3 record. NULL
  when the extract has no 0x0f3 record for the security (no per-BID overrides recorded,
  or an older extract). It is not the number of rows. Compare it with the rows in
  `security_cusip_ids` as described below.

### `security_cusip_ids`

Per-BID CUSIP cache from the 0x0f3 record (parent 0x0f2, 278 bytes). `security_id` →
`securities.id`, `bid` (the raw BID key), `entry_index` (slot 0–9), `cusip_string_ref`
(raw u32 string-pool reference), `cusip_id` (its text, NULL when the ref is 0, 0xFFFFFFFF,
or absent from `qdb-string-map.tsv`). Primary key `(security_id, bid)`, WITHOUT ROWID.

How it is read: qaccess's `_GetSecurityCusipForBID@8` finds the first entry whose BID
matches. A nonzero ref is the cached CUSIP. A zero ref falls through to the 0xf2
fallback. Entry `i` has its ref at `0x26 + 24·i` and its BID at `0x2a + 24·i`, and
the record's count is at `+4`. The layout was checked against the existing extract:
764 entries from 91 securities, and 740 of those refs equal the security's own 0xD4
ref. The other 24 differ, which is what a per-BID override looks like. The BID's meaning
is not known. Do not assume it matches an account or the Security List's selection.

Limits:

- Duplicate BIDs: only the first slot for a BID is stored. That matches the native
  first-match lookup, so the stored row is the one Quicken would return. Later
  duplicates are dropped. A duplicate can make `cusip_cache_count` larger than the row
  count for a security, even with no over-capacity count.
- Over capacity: the record is 278 bytes and holds ten entry slots (0–9). A count above 10
  means the raw count exceeds the ten slots visible in the fixed record. The entries
  past slot 9 are not in the file, and their format is unresolved. In this extract 42
  securities have a count above 10 (up to 18). This is inferred from the record size; it
  has not been checked against Quicken.
- To tell the two causes apart, compare `cusip_cache_count` with `security_cusip_ids`
  rows: a count above 10 means over-capacity; a count of 10 or less with fewer rows means
  duplicate BIDs.
- Securities with no 0x0f3 record have no rows here. A zero or unmapped ref keeps its
  row, with `cusip_id` NULL.

### `security_prices`

Price history. `security_id` → `securities.id`, `price_date`, `price`,
`high`, `low`, `volume`, plus `*_numeric`. Primary key
`(security_id, price_date)`: one row per security per date. There is no `id`
column (schema 50+).

### `investment_transactions`

Investment register actions.

| Column | Meaning |
|---|---|
| `account_id` | → `accounts.id`. |
| `transaction_id` | → `transactions.id` for the matching register row, if any. |
| `register_key` | Position in the account's register (unique per account). |
| `transaction_date`, `transaction_type` | Date and Quicken action (`Bought`, `Sold`, `ReinvDiv`, `Div`, `XIn`, `XOut`, `BoughtX`, `Added`, `Removed`, …). |
| `security_id` | → `securities.id`; `NULL` for cash-only actions. |
| `shares`, `price` | Share count and price. |
| `investment_amount` | Effect on the investment side. |
| `transaction_amount` | Quicken's signed cash amount for the row. It is not the effect on cash for `SoldX`, `Removed`, `Added` or `BoughtX`; use `transactions.amount` for the exported sign. |
| `backfill_pair_ref`, `is_backfill_cash` | Links the synthetic cash leg Quicken creates for some actions to its partner. |
| `transfer_qdb_register_ref` | Other side of a cash transfer (`transactions.qdb_register_ref` of the other leg). |
| `transfer_account_qdb_handle` | QDB account handle of the other side, not `accounts.id`. Join `accounts.qdb_handle`. Self-referencing handles are not transfers. The name is `transactions.transfer_account`. Called `transfer_account` before schema 50. |
| `native_cash_balance` | Quicken's own running cash balance after this row. |

### `lot_assignments`

Sells matched to specific lots (schema 59+). Quicken stores a match only when
the user chose lots for a sell; every other sell is matched first-in first-out,
or at average cost, when a report runs, and has no rows here. Open lots,
remaining shares and cost basis are not stored and are not computed.

| Column | Meaning |
|---|---|
| `acquisition_transaction_id` | → `transactions.id` of the lot: a `Bought`, `BoughtX`, `Added`, `ReinvDiv`, `ReinvSh` or `ReinvLg`. |
| `seq`, `entry_index` | Storage order. Quicken keeps up to 10 entries per record (`entry_index` 0–9) and continues in `seq` 1, 2, … With the acquisition they form the primary key. |
| `closing_transaction_id` | → `transactions.id` of the `Sold`, `SoldX` or `Removed` that took shares from the lot. |
| `close_date` | Date of the close. |
| `shares_in_lot_terms` | Shares taken, in the lot's own terms (before any later split). |
| `shares_in_close_terms` | The same shares in the closing transaction's terms (after splits). For each closing transaction they sum to its share count. |

Rows are written only when both transactions are exported.

### `banking_account_balance_periods`

Daily balance history for `Banking` and `Cash` accounts only.
`account_id`, `balance_date`, `next_balance_date`, `balance_cents` (integer
cents). Credit card, loan, asset, house, and vehicle accounts have no stored
series; compute their balances from `transactions` (see "Example queries").
Periods include future-dated rows, so as-of queries must cut at the date.
The first row is the account's first transaction date; a date before it
matches no row. Primary key `(account_id, balance_date)`. Before schema 50
each account also had a row with a `NULL` `balance_date` and balance 0.

### `investment_account_balance_periods`

Account-level investment balance history: `cash_balance`,
`investment_value`, `total_value` (+ `*_numeric`), over balance periods.
Primary key `(account_id, balance_date)`.

Each position's `market_value` is rounded to cents first, so `investment_value`
equals the sum of that date's positions and `total_value` equals
`cash_balance` + `investment_value`, exactly in cents (schema 43+; earlier
versions rounded the unrounded sum and could differ by a few cents).

- `cash_balance_status`: `anchored` when the cash series starts from a known
  balance; `unanchored_opening_balance` when the starting cash is unknown, so
  cash figures may be offset by a constant.
- `cash_balance_source`: how cash was computed (`native_qaccess_balance_series`,
  `native_transaction_types`, or `native_transaction_types+backfill_pair_metadata`).

### `investment_position_balance_periods`

Per-security holdings history: `account_id`, `security_id`, `shares`,
`price`, `market_value` (+ `*_numeric`), over balance periods.
Primary key `(account_id, security_id, balance_date)`.

### `scheduled_transactions`

Quicken's scheduled bills, deposits, and transfers (Bills & Income
reminders), read through qaccess's `SchedTransaction` object. One row per
schedule; past instances are ordinary rows in `transactions`.

| Column | Meaning |
|---|---|
| `qdb_qid` | Quicken's schedule ID (unique). |
| `account_id` | → `accounts.id` the transaction is entered into. |
| `next_date` | Next due date. |
| `end_date` | Last scheduled date, or `NULL` if the schedule never ends. |
| `remaining_payments` | Payments left, or `NULL` if unlimited. |
| `amount` / `amount_numeric` | Amount Quicken shows for the next instance. |
| `stored_amount` / `stored_amount_numeric` | Amount stored on the schedule; differs from `amount` when `amount_type` is not `fixed`. |
| `amount_type` | `fixed`, `estimated` (from recent payments), or `card_balance` (from the credit card balance). |
| `payee`, `memo` | As entered on the schedule. |
| `category`, `transfer_account` / `transfer_account_id` | Category name, or the other account's name (and id) for a transfer. A split schedule has its lines in `scheduled_transaction_splits`. |
| `category_id` | → `categories.id`; `NULL` for transfers. |
| `frequency` | Quicken's text, e.g. `Monthly`, `Every 4 weeks`, `Only Once`. |
| `method` | `Payment`, `Paycheck Deposit`, `Deposit`, or `Transfer`. |
| `entry_mode` | `remind` (Quicken reminds you to enter it) or `auto_enter` (Quicken enters it automatically). |
| `lead_days` | Days before `next_date` that Quicken reminds you or enters the transaction, depending on `entry_mode`. |
| `loan_id` | → `loans.id` when this schedule is the loan's payment: Quicken's loan-payment flag is set and the schedule pays that loan's account. Otherwise `NULL`. |

### `scheduled_transaction_splits`

Split lines of a schedule: `scheduled_transaction_id` →
`scheduled_transactions.id`, `line_number`, `category`, `category_id`,
`transfer_account` / `transfer_account_id`, `amount` / `amount_numeric`.

### `loans`, `loan_rate_changes`, `loan_payment_splits`

The loan setup Quicken stores for each loan account (Loan Details). An account
is a loan to Quicken only when it has a `loans` row. Some `Loan` accounts are
plain liability accounts with none. The current balance, current rate, next
due date and remaining term are computed by Quicken's loan engine. They are
not stored and not exported. The balance is the loan account's register
balance; the current rate and payment are the latest `loan_rate_changes` row on
or before a date; the next due date is the linked schedule's `next_date`.

| `loans` column | Meaning |
|---|---|
| `id` | Primary key. |
| `record_qid` | Quicken's loan record ID (unique). |
| `account_id` | → `accounts.id` of the loan account. |
| `lender` | Payee name entered for the loan. |
| `original_balance_cents` | Opening balance, integer cents. |
| `original_years` | Original length in years. Inferred from the data (stored as hundredths of a year), not confirmed against Quicken's code. |
| `payments_per_year` | Payment frequency (12 = monthly). |
| `opening_date` | Loan opening date. |
| `payment_kind` | `scheduled` (paid by a scheduled transaction, see `scheduled_transactions.loan_id`) or `memorized` (paid by a memorized payee). |
| `pay_from_account_id` | → `accounts.id` the payment comes from. |

`loan_rate_changes` has one row per entry in the loan's rate history:
`record_qid` (primary key), `loan_id` → `loans.id`, `effective_date`,
`rate_percent` (6.8 means 6.8%) and `payment_cents` (the payment from that
date). The first row by date is the initial rate. Rows also record payment-only
changes at the same rate. Sort by `effective_date`, not `record_qid`.

`loan_payment_splits` is the payment split Quicken saved with the loan:
`loan_id`, `line_number` (primary key together), `account_id` or
`category_id` for the line's target, and `amount_cents`. Line 0 is the loan
account (principal), line 1 the interest category, line 2 the loan account
again (extra principal), and later lines are other amounts such as escrow.
The amounts are the last saved template, not the next payment's split. In
observed data, line 0 holds the full principal-and-interest payment.

### `budgets`

Monthly budget amounts. Primary key `(budget_qid, year, month, item_index)`.

Keep earlier exports if you need a history of planned amounts. Quicken can
[change historical budget item lists](https://github.com/davidski/quicken-qdf-format/blob/main/docs/budgets.md#historical-budget-maintenance)
even when you haven't edited the budget. If a stored item has no matching
target, `budget_analytics` keeps the row and its amounts with
`category_status = 'unresolved'`. Fewer unresolved rows in a later export
can mean that items disappeared from the QDF.

Quicken stores each budget year as 12 amounts starting from the budget's
"Start budget on" month. A budget year that would overlap another year of the
same budget fails the export. Only the per-budget start month has been checked
against Quicken; a file-wide fiscal year (Edit → Preferences) has not been
tested.

| Column | Meaning |
|---|---|
| `budget_qid`, `budget_name` | Which budget. |
| `budget_date` | First day of this budget year (its start month), for example `2026-04-01`. |
| `fiscal_year` | Quicken's label for this budget year: the calendar year for a January start, else the year it ends (an April 2026 start is `2027`, shown as "2027 (FY)"). |
| `year`, `month` | Calendar year and month (1–12) of this amount. An April 2026 start covers 2026-04 through 2027-03. |
| `item_count`, `item_index` | Line position within the budget. |
| `category_qdb_handle` | Target handle. Its table depends on `target_kind`; handles from different tables can be equal. |
| `flags` | Raw flags; bit `0x0001` = budget group row, bit `0x0010` = category is in the budget (shown in Quicken's budget), bit `0x0020` = a parent's rollup line, bit `0x0800` = rollover enabled. |
| `target_kind` | Which table `category_qdb_handle` belongs to: `0` category (→ `categories.qdb_handle`, or `category_group_sentinels.qdb_handle` for a `:ZZZZZ` line), `1`/`2` account (transfer in/out), `0x10` (16) paycheck (→ `paychecks.qdb_handle`), `0x11` (17) loan account (→ `accounts.record_qid`), `0x12` (18) savings goal account. On group rows, the kind of item the group holds. |
| `group_id` | Budget group: the row's own group ID on a group row, else its parent group. `0` means the line is in no group. |
| `group_name` | The group's name. The year's group row with this `group_id` decides the source: for kind `0` it is `category_groups.name` (`NULL` when that group was deleted); for kinds `0x10`, `0x11` and `0x12` it is Quicken's fixed label `Paychecks`, `Loan Payments` or `Savings Goals`. `NULL` when `group_id` is 0. Budget membership is per year, so a line can sit in a different group than its category's current `categories.group_id`. |
| `budget_amount` | Budgeted amount. On a rollup line (flag `0x0020`) it is computed, as Quicken displays it: the sum of the parent category's own lines and the lines of each descendant category that is in the budget, along with every category between it and the parent, for the same budget and month. A category is in the budget for a budget year when any of its non-rollup lines has flag `0x0010`; one that is not hides its whole subtree. Rollups are not additive with their lines; exclude them before summing. |
| `secondary_amount` | Manual rollover amount, if set. On rollup lines, computed like `budget_amount` (sum of in-budget lines). |

### Saved reports

Decoded Quicken saved reports. Mostly useful for reproducing a report's
settings.

- `reports`: one row per saved report (`name`, `report_type_name`,
  `component_count`).
- `report_components`: each component's settings: date range, interval,
  organization, rounding, subtotal, sort, transfer and subcategory modes,
  cleared-status filters, filter modes. Each setting has a raw `*_code` and
  a decoded text column. `status_filter_all` is 1 when the cleared-status
  filter admits every status. Report reproduction reads these columns.
- `report_filter_groups`: per-component filter lists (`semantic_kind` is `account`,
  `category`, or `tag`).
- `report_filter_values`: selected entries in each filter group
  (`entity_ref`, resolved `entity_name`).

## Views

| View | What it adds |
|---|---|
| `banking_account_balance_intervals` | Banking balance periods with `account_name`, `account_type`, and `balance` in dollars. |
| `investment_account_balance_intervals` | Investment account periods with account name/type and `cash_balance_numeric`, `investment_value_numeric` and `total_value_numeric` (REAL), and their `*_cents`. |
| `investment_position_balance_intervals` | Position periods with account and security name/symbol and `shares_numeric`, `price_numeric` and `market_value_numeric` (REAL), and `market_value_cents`. |
| `budget_analytics` | Budgets joined to category, account, and paycheck targets, with `fiscal_year`, `year` and `month` as in `budgets`. `category_name` and `category_id` (→ `categories.id`; join `categories` for the parent's `qdb_handle`) come from `categories`, or from the parent for a `:ZZZZZ` sentinel. `paycheck_name` resolves a paycheck target through `paychecks.qdb_handle`. Each row is looked up only in the table its `target_kind` names, so `category_name` and `paycheck_name` are never both set. `is_parent_remainder` is 1 for a sentinel line, else 0. `target_kind`, `group_id` and `group_name` are copied from `budgets`. `category_status` is `budget_group` (flag `0x0001`; the handle is a group ID and is not looked up), `group` (a `:ZZZZZ` sentinel), `category`, `account` (kinds 1, 2, `0x11` loan and `0x12` savings goal), `catalog_account` (a transfer or savings goal whose handle is only in `catalog_only_accounts`), `paycheck`, or `unresolved` (an unknown kind, or a handle missing from its table). Every budget row and amount is kept. `budget_amount_cents`, `secondary_amount_cents`, and the `rollover_enabled` and `has_manual_rollover_amount` flags are included. |
| `report_readable` | Reports flattened with their components. |
| `unpaired_transfers` | Transfer rows with no linked other leg (opening balances excluded), plus `account_name`. May hold a residue of historical or zero-amount rows, so compare against a prior extract rather than expecting zero; new rows point to a decoding gap or a missing leg. |

## Example queries

Spending by category for a month, using splits where present and excluding
transfers (including transfer lines inside a split):

```sql
SELECT COALESCE(s.category, t.category) AS category,
       SUM(COALESCE(s.amount_cents, t.amount_cents)) / 100.0 AS total
FROM transactions t
LEFT JOIN transaction_splits s ON s.transaction_id = t.id
WHERE t.transaction_date BETWEEN '2026-09-01' AND '2026-09-30'
  AND COALESCE(s.transfer_account, t.transfer_account) IS NULL
GROUP BY 1
ORDER BY total;
```

Every account's balance on a date:

```sql
SELECT account_name, balance
FROM banking_account_balance_intervals
WHERE balance_date <= '2026-09-30'
  AND (next_balance_date IS NULL OR next_balance_date > '2026-09-30');
```
