# Quicken query patterns and semantics

The parent `SKILL.md` names the supported table families. Use these focused query patterns after opening the user-selected database read-only, adapting names only if schema inspection shows a deliberate variant.

## Contents

- [Inventory](#inventory)
- [Transaction analysis](#transaction-analysis)
- [Evidence boundaries](#evidence-boundaries)
- [Export-specific provenance](#export-specific-provenance)
- [Account details](#account-details)
- [Banking balance provenance](#banking-balance-provenance)
- [Tags](#tags)
- [Notes, flags and attachments](#notes-flags-and-attachments)
- [Security lot sales](#security-lot-sales)
- [Category hierarchy and transfer pairing](#category-hierarchy-and-transfer-pairing)
- [Transaction, investment, and balance provenance](#transaction-investment-and-balance-provenance)
- [Budgets](#budgets)
- [Paycheck definitions](#paycheck-definitions)
- [Loans](#loans)
- [Saved reports](#saved-reports)
- [Source-family reconciliation](#source-family-reconciliation)

## Inventory

```sql
PRAGMA quick_check;
SELECT type, name, tbl_name, sql
FROM sqlite_master
WHERE type IN ('table', 'view')
ORDER BY type, name;
```

For each relevant table:

```sql
PRAGMA table_info("table_name");
PRAGMA foreign_key_list("table_name");
PRAGMA index_list("table_name");
SELECT COUNT(*) AS rows FROM "table_name";
```

Use quoted identifiers and parameterized values for user-supplied text. Avoid selecting an entire financial table when a few columns and a `LIMIT` answer the inspection question.

## Transaction analysis

Common extract designs include:

- `transactions` with one parent row per transaction and `transaction_splits` containing category/payee/amount detail;
- the revised native export's register-first `transactions` rows (QDB register records) with parallel FI/download rows in `transaction_downloads`;
- canonical posting tables such as `transaction_lines`;
- `scheduled_transactions` / `scheduled_transaction_splits` for Quicken's scheduled bills, deposits, and transfers (future instances only; never add them to ledger totals). `entry_mode` says whether Quicken only reminds (`remind`) or enters the transaction itself (`auto_enter`), `lead_days` days before `next_date`; `loan_id` marks a loan's payment schedule; `schedule_group` (1-14) marks a transaction-group schedule (not yet seen in a real file); `average_payment_count` is how many of the up to six amounts in `scheduled_transaction_amount_history` (newest `position` 1) an `estimated` schedule averages; `scheduled_transaction_adjustments` and `scheduled_transaction_skipped_occurrences` hold per-occurrence changes and skips (not yet seen in a real file). Candidate and rejected schedule suggestions are not exported;
- specialized tables for investments, balances, or reports.

Determine which design is present before aggregating. If splits exist, do not sum a `--Split--` parent together with its split rows. Confirm whether amounts are stored as decimal values, integer minor units such as cents, or signed values whose direction must be inferred from account type and transaction type.

For a category or spending total, inspect these relationships when available:

- transaction to split/posting;
- category to category hierarchy;
- `transfer_account` or equivalent to accounts;
- account type and account name;
- cleared status, transaction date, and posting date;
- investment transaction type, security, quantity, and cash movement.

Bracketed categories such as `[Account Name]` may be Quicken transfer notation rather than missing categories. Treat a category as unresolved only after checking both the category table and the linked transfer account.

For ordinary operating-spending analysis, make exclusions explicit rather than silently applying them. Typical exclusions include internal transfers, credit-card payments, reimbursements, rewards, investment contributions/withdrawals, and future-dated activity. These are not universal rules for every cash-flow question; retain them when the user asks for household spending and show them separately when material.

Unless the user explicitly requests each account class, exclude accounts with
`is_closed = 1` or `is_separate = 1` from account-based totals, aggregates, and
report output. Join through `accounts` and apply
`a.is_closed = 0 AND a.is_separate = 0`; remove only the requested predicate
when opting into one class. Do not assume that a saved report's account
selection overrides this default.

## Evidence boundaries

`PRAGMA quick_check = ok`, foreign-key checks, and amount reconciliation support structural consistency. They do not prove that the export contains every Quicken table, that semantic labels match the Quicken UI, or that the extract faithfully represents a full QDF. Say "the extract contains" rather than "Quicken contains" unless independently verified.

## Export-specific provenance

The supported input is a complete extracted QDF directory (produced on Windows)
materialized to SQLite. A standalone transaction-only binary is not
enough to establish the account, balance, budget, or report context needed by
this skill. The Quicken Home Inventory (QHI) data family is separate from the
financial SQLite schema and should not be treated as financial transactions.

Before relying on a result, inspect the export metadata:

```sql
SELECT key, value
FROM metadata
WHERE key IN (
  'schema_version', 'source_name', 'source',
  'export_date', 'source_as_of',
  'balance_source', 'saved_report_count', 'budget_count',
  'account_count', 'transaction_count', 'fi_transaction_count',
  'fi_linked_count', 'export_status', 'export_issue_count'
)
ORDER BY key;
```

`export_date` is the ISO (`YYYY-MM-DD`) date on which the SQLite database
was written. Validate it with
`date(value) IS NOT NULL` and report it as unavailable when the key is absent
or invalid. Do not use the latest transaction date or the database file
timestamp as a substitute.
`source_as_of` is the source QDF's modification time: use it to say
how fresh the data is, and report it as unavailable when absent.
When `export_status` is `degraded`, the export skipped rows listed in
`export_issues`: report totals for those accounts as incomplete.

`schema_version` identifies the export; this reference describes 98. Tables
are `STRICT`; a `malformed database schema` error means the reader's SQLite is
older than 3.37. The saved-report tables always exist (empty without
reports). Native account handles appear only when the QDF
extraction contains them. Do not infer that a missing optional
table means an empty Quicken feature. Report it as unavailable in this export.

For a quick availability check:

```sql
SELECT name, type
FROM sqlite_master
WHERE type IN ('table', 'view')
  AND name IN (
    'investment_transactions', 'reports', 'report_settings',
    'report_filter_values', 'budgets', 'budget_lines'
  )
ORDER BY type, name;
```

`accounts.id` is only the SQLite export-local key. Native QDB account handles
are stored in `accounts.qdb_handle`; report and budget entity references use
that native handle. A handle should not be treated as stable across different
exports of the same file.

## Account details

`accounts.account_type` is `Investing` for investment
accounts. Use `account_subtype` for Brokerage, 401(k), IRA, DRIP or 529.
Asset accounts keep `account_type = 'Asset'` for the Home Inventory,
Tax Impact (FSA-style), Customer Invoices and Estimates subtypes; only House
and Vehicle also set `account_type`.
To reproduce Quicken's IRA test, also require `is_single_mutual_fund = 0`.
Keep `ira_type = 'Unspecified'` distinct from Traditional, Roth and NULL.
`is_tax_deferred` records Quicken's setting independently of the designation.
NULL flags mean unknown.

Use positive `credit_limit_cents` values for credit utilization. A limit of 0
means the card has no limit, so leave those cards out of utilization and say so.
Match balance units before dividing. The limit
is a snapshot, so historical utilization needs independent limit history.

`accounts.fi_bid` is Quicken's financial-institution ID (the
"Quicken BID" in the institution's contact info), not an OFX `FID`. Use it to
group accounts by institution; the export has no institution names, and a
disconnected account may keep an old BID. NULL means none recorded.

`accounts.is_positions_only` = 1 marks an investment account in
Quicken's positions-only (simple) tracking mode (NULL for other account types).
These accounts still have downloaded transactions, but Quicken derives their
holdings from the positions the institution reports, so share and cost figures
computed from transactions may not match Quicken. Say so when reporting
holdings or cost basis for them.

Reconciliation: `accounts.is_reconciled`, `has_unfinished_reconciliation`,
`last_statement_date` and `last_statement_balance_cents` describe the latest
statement (balance `NULL` for investment accounts). `account_reconciliations`
holds one row per completed reconciliation with opening and ending balances,
ordered by `id` within an account. Quicken also writes one itself when an
account is created or restored, with opening balance 0.00 and the sum of the
transactions already reconciled as the ending balance (often 0.00 with no
date). `is_opening_statement` = 1 marks it, inferred as the account's first
statement with a 0.00 opening; leave those rows out when counting
reconciliations. `transactions.statement_id` links a reconciled (`R`) row to
the statement that marked it; it is `NULL` on unreconciled rows and on some
reconciled ones. `last_cleared_date` is the latest marked transaction's date,
not the statement date; don't call it a statement date. `account_id` is `NULL`
for deleted accounts.

Treat the ending balances as a signal, not a strict test. In a real file,
about 45% of non-investment statements equal the running balance of the
register's transactions at a cutoff between `last_cleared_date` and the next
statement. Later edits, deletions and re-downloads of reconciled transactions
explain the rest, so a mismatch shows that history changed, not that the
export is wrong. A gap between one statement's ending balance and the next
statement's opening balance (about 4% of statements) also marks changed
history.

## Banking balance provenance

Use the interval predicate for every as-of query. A date before an account's
first transaction matches nothing: the account had no activity yet. Bind `:account_name` and ISO `:as_of_date`, validate the date, and
apply both boundaries. For positions, select the latest effective row per
security. If no effective row exists, report that the extract has no balance
for that account/date.

```sql
SELECT a.name,
       b.balance_date,
       b.next_balance_date,
       b.balance_cents,
       b.balance_cents / 100.0 AS balance_dollars
FROM accounts AS a
JOIN banking_account_balance_periods AS b ON b.account_id = a.id
WHERE a.name = :account_name
  AND a.is_closed = 0
  AND a.is_separate = 0
  AND date(:as_of_date) IS NOT NULL
  AND b.balance_date <= date(:as_of_date)
  AND (b.next_balance_date IS NULL OR date(:as_of_date) < b.next_balance_date);
```

`balance_cents` is authoritative for arithmetic. The displayed dollar value
is derived only for presentation. Inspect `metadata.balance_source`: native
QDF exports generally use the account-register `0xf7` amount stream when it is
valid and use a transaction-derived fallback otherwise. The canonical
financial `0x13c` rows are in `transaction_downloads`; they must not be added to a
register-backed balance when they represent the same ledger entries.

### Other non-investment accounts

`banking_account_balance_periods` covers `Banking`, `Cash` and `Credit Card`
accounts. Card balances are negative when money is owed.
For loan, asset, house and vehicle accounts, sum `transactions`
up to the date. Opening balances are ordinary rows, so they are included.
Split parents carry the full amount, so do not add their split lines.

- Sign is the register's: money owed (cards, loans) is negative, assets are
  positive. Summing all accounts gives net worth directly; negate only for
  display of "amount owed".
- Some accounts have no opening-balance row (e.g. assets entered by later
  revaluation, loans set up mid-life). Their computed balance is right today
  but can be wrong for early dates; say so when reporting history.

```sql
-- Balance of one account as of a date
SELECT SUM(t.amount_cents) / 100.0 AS balance
FROM transactions AS t
JOIN accounts AS a ON a.id = t.account_id
WHERE a.name = :account_name
  AND t.transaction_date <= date(:as_of_date);

-- Net worth as of a date: register sums for non-investment accounts plus
-- investment total_value from its balance periods.
SELECT SUM(cents) / 100.0 AS net_worth FROM (
  SELECT SUM(t.amount_cents) AS cents
  FROM transactions AS t
  JOIN accounts AS a ON a.id = t.account_id
  WHERE a.account_type <> 'Investing'
    AND t.transaction_date <= date(:as_of_date)
  UNION ALL
  SELECT SUM(p.total_value_cents)
  FROM investment_account_balance_periods AS p
  WHERE p.balance_date <= date(:as_of_date)
    AND (p.next_balance_date IS NULL OR date(:as_of_date) < p.next_balance_date)
);
```

## Tags

`tags` is the catalog (`name`, `qdb_handle`, `is_hidden`, `description`).
`is_hidden` is a non-null integer (0 or 1); `description` is NULL when absent.
`transactions.tag` and
`transaction_splits.tag` are tag names resolved through the catalog; join
`tag_id` → `tags.id`. Likewise
`transfer_account_id` (→ `accounts.id`) sits beside every `transfer_account`
and `transactions.security_id` (→ `securities.id`) beside `security`. For tag
totals, apply SKILL.md rule 6 (split rows; exclude the `--Split--` parent).

## Notes, flags and attachments

`transaction_notes` has one row per transaction with a Quicken
note or flag (`transaction_id` primary key → `transactions.id`; `note`,
`is_flagged`, `flag_color` `Red`/`Yellow`/`Green`/`Blue`/`White`, `NULL` when
unflagged). Only Green is confirmed from a saved file; say so when a colour
matters. Follow-up alert dates are not in the export.

`transaction_attachments` lists each attached file: `transaction_id`,
`qdb_qid`, `attachment_type`, `original_filename`, `extension`,
`attachment_date` (the file-name date), `second_date` (the date Quicken
added the attachment), and `exported_path` (relative to the database's
directory). `exported_path`, `size_bytes` and `sha256` are `NULL` unless the
export wrote the file (`-ExportAttachments`).
Quicken stores the files encrypted; exported copies are decrypted, so
`size_bytes` and `sha256` describe the original file.
Never open an exported file unless the user asks; it may hold private
documents.

```sql
SELECT t.transaction_date, t.payee, t.amount, n.note, n.flag_color
FROM transaction_notes n JOIN transactions t ON t.id = n.transaction_id
ORDER BY t.transaction_date DESC;
```

## Security lot sales

`security_lot_sales` holds only the sell-to-lot matches the user
chose (specific ID): `acquisition_transaction_id` and `closing_transaction_id`
(→ `transactions.id`), `close_date`, `shares_in_lot_terms` (before later
splits) and `shares_in_close_terms` (the sell's terms; per sell they sum to
its share count). Sells with no rows were matched FIFO, or at average cost
when `securities.uses_average_cost` = 1 (probable meaning), at report time.
FIFO skips shares that stored matches claim, including matches on later sells.
`security_open_lots` holds the replayed open lots (see below).

`security_open_lots` has one row per open lot as of the export:
`account_id`, `security_id`, `acquisition_transaction_id`, `acquired_date`,
`shares`, `cost_basis_amount` (with `_cents`), `basis_method` (`specific`,
`fifo` or `average`) and `reason`. It is a replay, not data Quicken stores, so
call it an estimate. For an average-cost security each lot carries the
holding's stored basis (the signed sum of `investment_transactions
.cost_basis_amount`) prorated by shares, so the lots add up to the stored basis;
the replay's pool is the fallback when a row has no stored basis. A holding the replay cannot model is one row
with `NULL` acquisition, date, basis and method, the latest position's shares
and a `reason` (`short_sale`, `espp`, `unmodelled_history`
or `shares_mismatch`). `reason = 'positions_only'` marks lots in a
positions-only account, which may not match Quicken. Per account and security,
`SUM(shares)` equals the latest `investment_position_balance_periods` shares.
Dust positions (under 0.000001 shares) have no row. Count lots with
`acquisition_transaction_id IS NOT NULL`, and report holdings with a `reason`
other than `positions_only` as lacking lot detail. For realized gains and basis
of record, use the stored `cost_basis_amount` on the sales.

`security_lot_closes` is the same replay's closes: one row per allocation of a
lot to a `Sold`, `SoldX` or `Removed` (normally one per acquisition and close,
but not enforced, so sum per pair; no row order), share transfers included, for every holding
(fully sold ones too). Columns: `account_id`, `security_id`,
`acquisition_transaction_id`, `closing_transaction_id`, `close_date`,
`shares_in_lot_terms` and `shares_in_close_terms` (with `_numeric`),
`match_source` (`specific` = a stored match from `security_lot_sales`, `fifo`
= chosen by the replay; average-cost securities also consume FIFO),
`basis_method` (`lot` or `average`), `close_kind` (`sold`, `removed` = shares
out that are not a transfer, `transfer_out` = moved to another account) and
`discrepancy` (`over_assigned` or `split_units` on a stored match that does
not tie out). It is derived, so call it the replay's attribution, and it has no
basis: use the sale's stored `cost_basis_amount`. A holding's closes are present
only when its whole replay succeeded. `security_lot_close_coverage` has one row
per account and security with `is_replayed`, `close_count`, `reason`
(`short_sale`, `espp`, `unmodelled_history` when not replayed;
`positions_only`, `short_sale` or `shares_mismatch` when replayed with a
caveat) and
`detail`. Join to it on both `account_id` and `security_id` before treating a
missing close as "never closed": when `is_replayed = 0` report closed shares
as `NULL` (unknown), not 0, and show `reason`:

```sql
SELECT t.id AS acquisition_id, t.transaction_date, cov.is_replayed, cov.reason,
       CASE WHEN cov.is_replayed = 1
            THEN COALESCE(SUM(c.shares_in_lot_terms_numeric), 0) END AS shares_closed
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

IRA contributions: `investment_transactions.contribution_tax_year` is the
tax year of a `ContribX` row (`NULL` elsewhere and when unset). For
contributions per tax year, group by it, not by `transaction_date`: a
contribution made early in the year can count for the year before.

Lot rules for `investment_transactions`:

- An `Added` lot's acquired date is `COALESCE(acquired_date,
  transaction_date)`; use it for holding period. It can be earlier than the
  row date. Its basis is `cost_basis_amount`, not `investment_amount`, which is
  the market value on share transfers.
- A share transfer writes one `Removed` row in the source account with
  `is_shares_transfer_out = 1`, and one `Added` row per source lot in the
  destination, carrying that lot's acquired date and basis. Nothing links the
  two legs except memo text; do not pair them by shares.
- A `Removed` row with `is_shares_transfer_out = 1` is a transfer, not a sale.
  Any other `Removed` row is a disposal that a realized-gains report counts at
  zero gain (proceeds equal basis).
- Quicken may also leave positions-only accounts (`accounts.is_positions_only
  = 1`) out of realized gains. This is not confirmed; say so if it matters.

`securities` also has `is_watched`, `is_hidden`, `download_quotes`,
`asset_class_code`/`asset_class` (US labels; the code is authoritative), and
`security_type` (label from the code qaccess returns; NULL when unresolved, zero, or
unknown; `security_type_code` is the code). These
are NULL for extracts without the 0x0f2 record.

`securities.underlying_security_id` (→ `securities.id`) names the stock under an ESPP or
employee stock option security, and is `NULL` on other securities. An ESPP security's shares
also follow the `StkSplit` rows of its underlying security in the same account.

Employee stock options: `investment_transactions.grant_ref` is the register ref of the row's
`Grant` (`NULL` when none). Where rows carry it, positions and open lots replay each grant: a
`Vest` adds its shares, `Exercise` and `ExercisX` take theirs off, an `Expire` (stored with 0
shares) zeroes only its own grant, and a `StkSplit` of the underlying security scales the open
options of grants dated before it. Summing `shares` over such a security gives the wrong count.

`securities.bond_type` (with `bond_type_code`) is set only for Bond and US Savings
Bond securities (Corporate, Municipal, Treasury Note, Zero Coupon and so on); a
default 0 reads as Corporate, so it may be unset. `securities.coupon_rate` is
NULL when the stored value is 0 and has not yet been seen nonzero in a real file.

`securities.cusip_id` is the security's current ID from the Security List
CUSIP field. It may hold a CUSIP, a ticker or another ID, so check its shape
before treating it as a CUSIP.

```sql
SELECT c.transaction_date, a.transaction_date AS acquired,
       l.shares_in_close_terms, c.security
FROM security_lot_sales l
JOIN transactions a ON a.id = l.acquisition_transaction_id
JOIN transactions c ON c.id = l.closing_transaction_id
ORDER BY c.transaction_date, acquired;
```

### Unrealized gain by lot and term

Price each open lot at the latest `security_prices` close on or before the
as-of date. A lot is long term when acquired before the as-of date minus one
year. Lots with no price, and whole-holding rows, drop out of the join; list
them separately.

```sql
WITH latest AS (
  SELECT security_id, price
  FROM (SELECT security_id, price_numeric AS price,
               ROW_NUMBER() OVER (PARTITION BY security_id
                                  ORDER BY price_date DESC) AS rn
        FROM security_prices WHERE price_date <= date(:as_of))
  WHERE rn = 1
)
SELECT a.name AS account, s.symbol, l.acquired_date, l.shares_numeric AS shares,
       l.cost_basis_amount_cents / 100.0 AS basis,
       ROUND(l.shares_numeric * latest.price, 2) AS market_value,
       ROUND(l.shares_numeric * latest.price
             - l.cost_basis_amount_cents / 100.0, 2) AS unrealized_gain,
       CASE WHEN l.acquired_date < date(:as_of, '-1 year')
            THEN 'long' ELSE 'short' END AS term
FROM security_open_lots l
JOIN accounts a ON a.id = l.account_id
JOIN securities s ON s.id = l.security_id
JOIN latest ON latest.security_id = l.security_id
WHERE l.acquisition_transaction_id IS NOT NULL
ORDER BY a.name, s.symbol, l.acquired_date;
```

### Income by security and year

`cash_remainder_leg` is the income amount on each of these actions,
including reinvested dividends and capital-gain distributions.

```sql
SELECT CAST(substr(i.transaction_date, 1, 4) AS INTEGER) AS year,
       s.symbol, s.name,
       SUM(i.cash_remainder_leg_cents) / 100.0 AS income
FROM investment_transactions i
LEFT JOIN securities s ON s.id = i.security_id
WHERE i.transaction_type IN ('Div', 'ReinvDiv', 'IntInc', 'IntIncX', 'ReinvInt',
                             'CGShort', 'CGLong', 'ReinvSh', 'ReinvLg')
GROUP BY year, i.security_id
ORDER BY year DESC, income DESC;
```

## Category hierarchy and transfer pairing

- Category metadata: `categories.description`, `group_name` and `group_id`
  describe the native category catalog; `group_id` → `category_groups.id`
  (`sort_index`, `name`). `tax_line_item_ref`
  is a numeric tax reference; `tax_line_item_label` is the displayed
  line-item label from Quicken's tax schedule, and `tax_line_item_level` is
  that line's level in the schedule (`section`, `part` or `line`). Both can be
  `NULL` when unavailable; label and level are `NULL` unless the export had
  the schedule. Check
  `metadata.tax_schedule_sha256` to see whether one was used.
- `categories.is_hidden` is 1 when Quicken hides the category in
  the Category List and 0 otherwise. It is non-null, and hidden categories
  remain in the export.
- `categories.is_income` is 1 for an income category and 0 for an expense
  category; a sub-category has its top-level category's type. It is `NULL`
  for a category with no type in Quicken's catalog, such as a parent known
  only from a child's name. Use it instead of guessing from names or signs.
- `category_id` on `transactions`, `transaction_splits`,
  `scheduled_transactions`, and `scheduled_transaction_splits` →
  `categories.id`. It is `NULL` for transfers, `--Split--` parents, and
  uncategorized rows.
- `categories.parent_id` and `depth` encode `Parent:Child`.
  Every ancestor exists as its own row, even if Quicken stored no handle for it.
- `transactions.transfer_transaction_id` → the other transfer leg.
  A split-parent leg stays `NULL` because one split can transfer to several
  accounts. `transfer_qdb_register_ref` is raw Quicken data reused on
  non-transfer rows; do not join on it.
- `transaction_splits.transfer_transaction_id` → the leg for a
  transfer line inside a split. It is set only for a unique account-and-opposite-amount
  pair in both directions; `NULL` otherwise, so do not read `NULL` as "no leg".
  Use it to find the leg for one line: `SELECT * FROM transaction_splits WHERE
  transfer_transaction_id = :leg_id`.
- A `transfer_account` equal to the row's own account name marks an opening
  balance, not a transfer.
- A row in `unpaired_transfers` is usually a link lost inside Quicken, not
  an export error: Quicken itself stores no link for the pair. An investment
  deposit whose paycheck split line has the same date and minus the amount is
  most likely its other side. Report such pairs as inferred, never as linked.
- `unpaired_transfers` checks register transactions only. Check split lines
  separately. A line with a `NULL` link whose target account holds a
  transaction linked back to the parent has a parent link, but which line that
  leg belongs to is unknown. Never add these counts to `unpaired_transfers` as
  missing transfers:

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

Roll spending up to top-level categories:

```sql
WITH RECURSIVE lineage(id, top_id) AS (
  SELECT id, id FROM categories WHERE parent_id IS NULL
  UNION ALL
  SELECT c.id, l.top_id FROM categories c JOIN lineage l ON c.parent_id = l.id
),
lines AS (
  SELECT t.transaction_date, COALESCE(s.category_id, t.category_id) AS category_id,
         COALESCE(s.amount_cents, t.amount_cents) AS cents
  FROM transactions t
  LEFT JOIN transaction_splits s ON s.transaction_id = t.id
)
SELECT top.name AS category, SUM(lines.cents) / 100.0 AS total
FROM lines
JOIN lineage ON lineage.id = lines.category_id
JOIN categories top ON top.id = lineage.top_id
WHERE lines.transaction_date BETWEEN :start_date AND :end_date
GROUP BY top.name
ORDER BY total;
```

Transfers between two included accounts net to zero; a transfer to an
excluded account (closed, separate, or outside the requested set) is a real
flow for the included side:

```sql
SELECT t.transaction_date, a.name AS account, t.amount, oa.name AS other_account
FROM transactions t
JOIN accounts a ON a.id = t.account_id
JOIN transactions o ON o.id = t.transfer_transaction_id
JOIN accounts oa ON oa.id = o.account_id
WHERE oa.is_closed = 1 OR oa.is_separate = 1;
```

## Transaction, investment, and balance provenance

There are three deliberately different transaction representations:

- `transactions` is the register-first primary ledger surface. It contains
  the displayed payee, memo, category, transfer destination, cleared state,
  common amount/date, and split details used for ordinary analysis.
- `transaction_downloads` contains canonical FI/download rows. It preserves the
  downloaded payee, posted date and amount, FITID, FI record type, register
  reference, and the nullable `register_transaction_id` plus `link_method`
  (`quicken` when Quicken recorded the link, `fitid_match` when inferred from a
  unique FITID, account and amount match, `NULL` when unmatched), and
  `review_status`: the Downloaded Transactions tab state (`pending` still
  waiting, `accepted`, `deleted` without entering it, `NULL` when unknown, as on some downloads
  in very old files).
  `accept_method` splits accepted rows into `new` (the download created the
  register row) and `matched` (matched to an entry already typed or
  scheduled). Pending and deleted rows are never FITID-matched. A pending row can repeat
  the FITID of an accepted one: the bank sent the transaction again.
  It is used for download-specific reporting and explicit reconciliation, not
  as an additional spending ledger.
- `investment_transactions` preserves native register rows, including rows
  with no common `transactions` match. It is the source for shares, prices,
  native amounts, transaction types, transfer IDs, and opening or
  backfill metadata.

The safe optional join is:

```sql
SELECT i.transaction_date,
       i.transaction_type,
       i.security_id,
       i.shares,
       i.price,
       t.amount_numeric AS cash_amount,
       t.payee,
       t.memo,
       t.category,
       t.cleared
FROM investment_transactions AS i
LEFT JOIN transactions AS t ON t.id = i.transaction_id
WHERE i.account_id = :account_id
ORDER BY i.transaction_date, i.id;
```

Investment amounts and transfer names:

- `transactions.amount` on an investment row is the register amount, as the
  register shows it: in native exports, `Bought`, `SoldX`, and `Removed` are
  negative or zero; other security actions (`Sold`, `BoughtX`, `Added`,
  dividends) are never negative. It is not the cash effect: a reinvested
  dividend or a transfer-funded purchase has a nonzero amount but leaves cash
  unchanged.
- `investment_transactions.transaction_amount` is Quicken's native signed
  amount. It is not the cash effect for `SoldX`, `Removed`, `Added`, or `BoughtX`.
- The account's cash effect is the sum of the three cash legs below. Register
  rows with no linked investment row are ordinary cash rows: count their
  `amount_cents` once. See the daily cash-effect query after this list.
- `cash_basis_leg`, `cash_remainder_leg` and `cash_transfer_leg` split the
  row's cash effect the way Quicken's Investment Transactions report does:
  basis paid or received, then gain, dividend, income or plain cash, then the
  transfer to or from another account. Realized gain on a `Sold` is
  `cash_remainder_leg`, except when `investment_amount` is 0: the legs then
  net to zero, `cash_remainder_leg` is minus the basis and Quicken reports a
  gain of 0. Use `ABS(transaction_amount) - ABS(cost_basis_amount)` for gains.
- `cost_basis_amount` is 0 on a `Sold` or `SoldX` out of lots with no basis. On
  `Sold` and `SoldX` it equals `-cash_basis_leg`; use it as the stored basis,
  not a replay of lots. A replay must follow `securities.uses_average_cost`:
  on an average-cost security a FIFO replay differs by thousands.
- `transactions.transfer_account` names the other account on investment rows,
  from the linked leg or the transfer handle. It is never the row's own account.
- `investment_transactions.transfer_account_id` → `accounts.id` is the other
  account of a cash transfer; join on it. It is resolved from the raw
  `transfer_account_qdb_handle` by account handle only and is `NULL` when that
  handle matches no account. On some non-transfer rows Quicken reuses the field
  for the row's own account, so compare it with `account_id` when that matters.
  The handle and `transfer_qdb_register_ref` are the cash-transfer link and are
  `NULL` when the row has none; they never link the legs of a share transfer.

Daily cash effect per investment account. It equals the day's change in
`investment_account_balance_periods.cash_balance_cents`. Report a day with
`rows_missing_legs > 0` as incomplete, not as its sum.

```sql
WITH flows AS (
  SELECT t.account_id, t.transaction_date,
         CASE WHEN i.id IS NULL THEN t.amount_cents
              ELSE i.cash_basis_leg_cents + i.cash_remainder_leg_cents
                   + i.cash_transfer_leg_cents END AS cash_cents
  FROM transactions AS t
  JOIN accounts AS a ON a.id = t.account_id AND a.account_type = 'Investing'
  LEFT JOIN investment_transactions AS i ON i.transaction_id = t.id
)
SELECT account_id, transaction_date,
       sum(cash_cents) AS cash_cents,
       count(*) - count(cash_cents) AS rows_missing_legs
FROM flows
GROUP BY account_id, transaction_date
ORDER BY account_id, transaction_date;
```

For FI/register reconciliation, join only through the recorded register link:

```sql
SELECT f.transaction_date AS fi_date,
       f.amount AS fi_amount,
       f.payee AS downloaded_payee,
       f.fit_id,
       f.link_method,
       t.id AS register_transaction_id,
       t.transaction_date AS register_date,
       t.amount AS register_amount,
       t.payee,
       t.category
FROM transaction_downloads AS f
LEFT JOIN transactions AS t
  ON t.id = f.register_transaction_id
ORDER BY f.transaction_date, f.id;
```

Do not infer a missing register transaction from a NULL
`register_transaction_id`. Check `review_status` instead: `deleted` rows were
dropped by the user, `pending` rows still wait in Quicken, and `accepted` rows
whose register entry was later removed also stay unlinked.

Never deduplicate investment rows by date, amount, or payee. Native rows may
be register-only, and a date/amount match is not an identity match.

For investment account totals, use
`investment_account_balance_periods`; for per-security shares and market
values, use `investment_position_balance_periods`. Both use the same effective
interval boundary as banking balances. If `cash_balance_status` is
`unanchored_opening_balance`, label the cash and total as transaction-derived
from an unanchored opening point. Include `cash_balance_source` when reporting
that caveat. `StkSplit` rows represent split ratios in the export's native
investment materialization, not ordinary signed share deltas.

## Budgets

Identify the budget, period grain, category/account dimension, and whether amounts are planned, actual, or variance. Do not compare budget and actual totals until their date range, sign convention, and category hierarchy are aligned.

`budget_amount` carries the register's cash-flow sign, whatever `is_income`
says: outflows (expense categories, transfers out, loan payments) are
negative, and inflows (income categories, transfers in, paycheck lines) are
positive. An expense category on the income side, such as a payroll
deduction, is still negative. Quicken prints magnitudes, so negate expense
lines to match its reports. A few expense lines are positive (budgeted
refunds). Transfer-in lines are `target_kind = 1`.

`year` and `month` are the calendar month of each amount.
A budget can start in any month: `budget_date` is the first day of each budget
year and `fiscal_year` is Quicken's label for it, the calendar year for a
January start, else the year it ends (an April 2026 start is `2027`, covering
2026-04 through 2027-03).

Query budgets through the `budget_lines` view. It has every `budgets` row
with its target already resolved (`category_status`, `category_id`,
`account_id`, `paycheck_name`, `is_parent_remainder`). Use the `budgets`
table only for `budget_date` and `item_count`, and never join
`budgets.target_qdb_handle` to another table by hand: the handle means
something different for each `target_kind`.

First discover budget candidates covering the requested year range:

```sql
SELECT budget_qid,
       budget_name,
       MIN(year) AS first_year,
       MAX(year) AS last_year,
       COUNT(DISTINCT year) AS covered_years,
       GROUP_CONCAT(DISTINCT fiscal_year) AS fiscal_years
FROM budget_lines
WHERE year BETWEEN :year_from AND :year_to
GROUP BY budget_qid, budget_name
ORDER BY budget_name, budget_qid;
```

If this returns more than one `budget_qid`, ask the user which budget to use
before reading amounts. `rollover_enabled` marks rollover lines, and
`secondary_amount` can hold a manual rollover amount.

A parent category with children has three rows per month:

- `is_parent_rollup = 1`: rollup row. Its `budget_amount` is
  computed, as Quicken displays it: the parent's own rows plus the rows of
  each descendant category that is in the budget, along with every category
  between it and the parent.
- `is_everything_else = 1`: the parent's own amount (Quicken's "Everything
  Else" line under that parent).
- `is_summary_row = 1` with `is_group_row = 0`: Quicken's "Other" line for the
  parent. Like the Everything Else row, it can be budgeted and counts toward
  the rollup.

Exception: a rollup row with `is_whole_parent = 1` is a budget for the whole
parent. Its `budget_amount` is the parent's stored budget, its subcategories
and Everything Else row are not budgeted, and all spending under the parent
counts against it.

A category is in the budget (listed in Quicken's budget view) for a budget year
when any of its non-rollup rows has `is_budgeted = 1`. A category that is not
hides its whole subtree from the parent's rollup, even budgeted children.

Child and childless rows are neither rollup nor Everything Else rows. Rollups are not additive with their
rows: summing every row counts the parent and each child twice. For a total or a per-top-level rollup,
exclude the rollup rows except whole-parent rows, and sum the rest:

```sql
SELECT category_status,
       COALESCE(category_name, account_name, paycheck_name) AS target,
       SUM(budget_amount_cents) / 100.0 AS planned
FROM budget_lines
WHERE budget_qid = :budget_qid AND year = :year
  AND (is_parent_rollup = 0 OR is_whole_parent = 1)
  AND category_status <> 'budget_group'
GROUP BY category_status, target
ORDER BY category_status, target;
```

This sums a calendar year. For the budget year Quicken shows (for example
"2027 (FY)"), filter on `fiscal_year` instead of `year`. It also counts
categories that are not in the budget and their subtrees, which Quicken does
not list; drop them to match Quicken's totals.

Alternatively, read only the rollup rows for top-level parents;
each equals its own rows plus its in-budget descendants' rows.
`target_kind` in budgets is Quicken's integer, kept as stored: 0 category or
`:ZZZZZ` remainder handle, 1 and 2 transfer account handle, 16 paycheck
handle, 17 an account's `record_qid` (loan payment), 18 savings-goal account
handle. A group row's `target_qdb_handle` is its group ID. So
`target_qdb_handle` is a key whose table depends on the kind, not always a
handle. `paycheck_splits.target_kind` is different: a text label
(`account`, `category`, `unresolved`) generated from that row's `account_id`
and `category_id`. `budget_lines.account_id` and
`account_name` resolve transfer, loan and savings-goal targets (an orphaned
account has a name but no id); use them instead of joining by hand.
Use `budget_lines.category_status` to classify each line
instead of guessing: `category`, `group` (a `:ZZZZZ` sentinel, `category_name`
is its parent), `account` (a transfer, loan, or savings-goal account),
`orphaned_account` (a transfer or savings goal whose handle is only in
`account_orphans`, an account Quicken no longer lists, likely deleted, with
no `accounts` row),
`paycheck` (`paycheck_name` is set), `budget_group` (a group row,
`budgets.is_group_row = 1`; its handle is a group ID, not a target), or `unresolved` (the handle
is missing from the table its kind names, or the kind is unknown).
`category_name` is NULL for every status except `category` and `group`. What a
group row's amounts mean is not decoded; leave `budget_group` rows out of
per-target sums unless you have checked them.
`unresolved` rows keep their `budget_amount`; include or exclude them
explicitly and say which you did.

Budget groups: `budgets.group_name` (also in `budget_lines`)
names each line's group for that budget year: a category group from
`category_groups`, or Quicken's fixed `Paychecks`, `Loan Payments` or
`Savings Goals`. It is `NULL` when `group_id` is 0 (no group) or the category
group was deleted. Group by `group_name` for a budget-by-group view, not by
`categories.group_id`: a line's budget group can differ from its category's
current group.

## Paycheck definitions

`paychecks` contains native definitions keyed by `qdb_handle`, the paycheck ID
that budget rows reference (`record_qid` is the record's own QDB ID, a different
number; don't join on it). `gross_amount`
is computed from line type 1 amounts, falling back to Quicken's stored gross
when the definition has no lines. `paycheck_splits` preserves every ordered
line, its raw target handle, `line_type`, signed amount and `memo` (`NULL` when
the line has none). Resolve
`category_id` or `account_id` to the target name (`target_kind` is `category`
or `account`). `target_kind = 'unresolved'` retains a target not present in
either catalog. `line_type_name` names the confirmed types: `gross_pay` (1),
`employee_deduction` (2, a deduction or contribution, negative) and
`employer_contribution` (6, a transfer to the plan account plus an offsetting
income line). It is `NULL` for the other types, whose roles are unknown. The
layout was decoded from one Quicken build; treat values from other builds with
care.

Budget rows that target a paycheck have `budgets.target_kind = 16` (`0x10`),
`budget_lines.category_status = 'paycheck'` and `paycheck_name` set. A
paycheck handle can equal an account or category handle; `target_kind` decides
which one a row means, so never join `budgets` to `paychecks`, `accounts` or
`categories` on the handle alone.

Posted paychecks are ordinary `transactions` rows with `is_paycheck = 1`;
`paycheck_qdb_handle` names the definition when it still exists. A paycheck
budget line's actual, as Quicken reports it, is the net deposit of the linked
rows less any split lines whose category (or transfer account) is budgeted on
its own in that budget; those lines count toward their own budget lines.
Gross pay and the definition's lines are not used.

```sql
-- Paycheck actual per month for one paycheck and budget
SELECT strftime('%Y-%m', t.transaction_date) AS month,
       (SUM(t.amount_cents) - COALESCE(SUM(c.carved), 0)) / 100.0 AS actual
FROM transactions AS t
LEFT JOIN (
  SELECT s.transaction_id, SUM(s.amount_cents) AS carved
  FROM transaction_splits AS s
  JOIN transactions AS p ON p.id = s.transaction_id
  WHERE EXISTS (
    SELECT 1 FROM budget_lines AS b
    WHERE b.budget_qid = :budget_qid AND b.is_budgeted = 1
      AND b.year = CAST(strftime('%Y', p.transaction_date) AS INTEGER)
      AND ((s.transfer_account_id IS NULL AND b.target_kind = 0
            AND b.category_id = s.category_id)
        OR (s.transfer_account_id IS NOT NULL AND b.target_kind IN (1, 2)
            AND b.account_id = s.transfer_account_id))
  )
  GROUP BY s.transaction_id
) AS c ON c.transaction_id = t.id
WHERE t.paycheck_qdb_handle = :paycheck_qdb_handle
GROUP BY month
ORDER BY month;
```

```sql
SELECT p.qdb_handle, p.name, p.gross_amount,
       i.line_number, i.target_kind, i.category_id, i.account_id,
       i.line_type, i.line_type_name, i.amount
FROM paychecks AS p
LEFT JOIN paycheck_splits AS i ON i.paycheck_qdb_handle = p.qdb_handle
ORDER BY p.name, p.qdb_handle, i.line_number;
```

## Loans

`loans` has one row per loan account (`account_id`), with
`lender`, `original_balance_cents`, `original_length` in `length_unit`
(`original_years` only when that unit is years; inferred),
`compounding_period` (`monthly`, `semi-annually`, `daily`),
`interest_category_id` (category of payment line 1; usually NULL, so read
`loan_payment_splits` line 1 instead), `payments_per_year`, `opening_date`, `payment_kind` and `pay_from_account_id`.
`loan_rate_changes` (`loan_id`, `effective_date`, `rate_percent`,
`payment_cents`) is the rate and payment history; the current rate is the
latest row dated on or before the as-of date, else the earliest row (a loan
set up after its opening date can have its only row at the first payment due
after setup). `loan_payment_splits` is the saved payment template (line 0 the
loan account, holding the full payment; line 1 the interest category, holding
the next payment's interest; line 2 extra principal; then other amounts); it
is not the next payment's split. `scheduled_transactions.loan_id` marks the loan's payment
schedule; its `next_date` is the next due date. Balances are not stored: use
the loan account's register balance (see Other non-investment accounts), which
matches Quicken's balance reports. `original_balance_cents` is already in the
register as the opening row or rows, so never add it again. Payments post only
principal to the loan register; interest is a category line on the paying
account. A loan set up with a past opening date has a `Balance Adjustment` row
in its register, dated the setup day: the principal of the payments Quicken
assumed since opening, not a payment. Label any amortization you compute as
your own.

For amortization, payoff and extra-principal questions, run
`scripts/loan_schedule.py <db> "<loan account>" [--as-of DATE] [--extra AMOUNT]
[--value-account "<asset account>"] [--schedule]`. It starts from the register
balance on the as-of date and the rate row in effect then, compounds per
`compounding_period`, and prints remaining interest, payoff date, loan-to-value
and optionally each period. It treats `payment_cents` as principal and interest
only (escrow excluded), assumes the rate stays fixed, and dates periods from
the schedule's `next_date` (else the as-of date). Present its figures as
projections, not Quicken's.

## Saved reports

Inspect report definitions and budget periods before trusting a saved report total. Check whether a report stores filters, an expression, cached results, or only metadata. Reproduce the report from ledger rows when possible and compare the reproduced scope with the saved definition. State when a report cannot be reconstructed because the extract lacks category, account, split, or period detail.

Report extraction is optional. When present, start with the readable view:

```sql
SELECT qdb_qid,
       report_name,
       report_type_name,
       component_name,
       selected_accounts,
       selected_categories
FROM report_settings
ORDER BY report_name, qdb_qid, component_index;
```

Then inspect `report_components`, `report_filter_groups`, and
`report_filter_values` for the requested report. Filter groups have
`semantic_kind` `account`, `category` or `tag`. Filter
values use native `entity_ref` handles; resolve accounts through
`accounts.qdb_handle` and categories through `categories.qdb_handle`.
A stored list is not always the selection. `account_filter_mode` is
`Only selected accounts` when the list holds the ticked accounts and
`All accounts except selected` when it holds the unticked ones. A populated
category list holds the unticked categories. For an except-selected account
list, also leave out accounts with `record_qid >= reports.next_record_qid`:
they were created after the report was saved. Categories with
`qdb_handle >= reports.next_catalog_handle` are also newer than the report;
Quicken leaves them out only when its Saved Report Alert is answered with
"View the report as I saved it".
When reproducing report totals, exclude resolved accounts where
`accounts.is_closed = 1` or `accounts.is_separate = 1` unless the user
explicitly requests those accounts. This is a result filter only; never modify
the saved report definition.
Budget reports select one budget through `report_components.budget_qid`. Their
budget lines are the items flagged `0x10` in the months the report covers. A
one-column budget report uses the whole budget year of its start date; a
monthly one prorates partial months by day.
`report_settings` is a decoded convenience view, not a complete renderer:
date ranges, columns, grouping, subtotals, and some filter semantics may not
be fully decoded. Reproduce a report from ledger data only after confirming
its scope, and state when exact Quicken UI semantics are unavailable.

## Source-family reconciliation

The revised native export retains parallel representations:

- `transactions`: account-register objects with
  displayed payee, memo, category, transfer destination, cleared state, and
  split accessors. This is the primary analysis family.
- `transaction_downloads`: canonical FI/download
  objects with downloaded payee, posted date/amount, FITID, and optional
  register links. This is the download/reconciliation family.

Legacy or alternate source families may also share FITIDs or reverse amounts.
Use the declared source family and recorded link fields; do not union all
families into a larger ledger. When a total is sensitive to the choice, report
which family was used and validate it independently.
