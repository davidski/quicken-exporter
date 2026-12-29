# Data-quality checks and recurring charges

Read-only checks that show how far other totals can be trusted, and recipes
for recurring charges and price increases. Report what they find; fixes happen
in Quicken, by the user. Never offer to edit the extract.

## Contents

- [Data-quality checks](#data-quality-checks)
- [Recurring charges](#recurring-charges)
- [Price increases](#price-increases)

## Data-quality checks

Run every check, then lead with the ones that return rows. For each, say what
it means for the numbers:

| Check                    | Effect on totals                         | Fix in Quicken                   |
| ------------------------ | ---------------------------------------- | -------------------------------- |
| Uncategorized lines      | Category totals are understated          | Categorize them                  |
| Possible duplicates      | Spending or income is counted twice      | Delete one copy                  |
| Unpaired transfers       | A transfer looks like spending or income | Re-link or recreate the transfer |
| Stale accounts           | Balances and net worth are out of date   | Update or download the account   |
| Old uncleared rows       | The register may disagree with the bank  | Reconcile the account            |
| Held securities unpriced | Market values use an old price, or none  | Update quotes                    |

Also check `metadata.export_status` and `export_issues` (SKILL.md rule 3).
For unpaired transfers use the `unpaired_transfers` view and the split-line
diagnostic in the main reference; compare with an earlier extract, since some
residue always remains. All checks apply the default account filter
(`is_closed = 0 AND is_separate = 0`). Stale-account checks also skip hidden
accounts: hiding an account is a deliberate retirement.

Checks measure age from `metadata.export_date`, not today, so an old extract
does not make every account look stale.

### Uncategorized lines

Register rows and split lines with no category and no transfer account,
excluding `--Split--` parents and investment rows:

```sql
-- check: uncategorized
WITH lines AS (
  SELECT t.account_id, t.transaction_date, t.payee, t.amount_cents
  FROM transactions t
  WHERE t.category_id IS NULL AND t.transfer_account IS NULL
    AND t.category IS NOT '--Split--' AND t.security IS NULL
    AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id)
  UNION ALL
  SELECT t.account_id, t.transaction_date, t.payee, s.amount_cents
  FROM transaction_splits s
  JOIN transactions t ON t.id = s.transaction_id
  WHERE s.category_id IS NULL AND s.transfer_account IS NULL
)
SELECT a.name AS account, l.transaction_date, l.payee, l.amount_cents / 100.0 AS amount
FROM lines l
JOIN accounts a ON a.id = l.account_id
WHERE a.is_closed = 0 AND a.is_separate = 0 AND l.amount_cents <> 0
ORDER BY abs(l.amount_cents) DESC
LIMIT 50;
```

### Possible duplicates

The same account, date, payee and amount more than once. These are
candidates: two identical coffees on one day are normal. Groups where every
copy has its own `fit_id` were each downloaded from the bank and are left out
as real repeats.

```sql
-- check: possible_duplicates
SELECT a.name AS account, t.transaction_date, t.payee, t.amount_cents / 100.0 AS amount,
       COUNT(*) AS copies
FROM transactions t
JOIN accounts a ON a.id = t.account_id
WHERE a.is_closed = 0 AND a.is_separate = 0 AND t.amount_cents <> 0
GROUP BY t.account_id, t.transaction_date, t.payee, t.amount_cents
HAVING COUNT(*) > 1 AND COUNT(DISTINCT t.fit_id) < COUNT(*)
ORDER BY abs(t.amount_cents) DESC
LIMIT 50;
```

### Stale accounts

Visible, open non-investment accounts with no register row in the 60 days before the export:

```sql
-- check: stale_accounts
SELECT a.name AS account, a.account_type, MAX(t.transaction_date) AS last_transaction
FROM accounts a
LEFT JOIN transactions t ON t.account_id = a.id
WHERE a.is_closed = 0 AND a.is_separate = 0 AND a.is_hidden = 0
  AND a.account_type IS NOT 'Investing'
GROUP BY a.id
HAVING last_transaction IS NULL
    OR last_transaction < date((SELECT value FROM metadata WHERE key = 'export_date'), '-60 days')
ORDER BY last_transaction;
```

Asset, house, vehicle and loan accounts often change rarely; mention them
separately rather than as problems. Buy-and-hold investment accounts can go
months without a register row, so they are left out; the unpriced-holdings
check covers them.

### Old uncleared rows

Uncleared rows older than 90 days, per banking and credit card account:

```sql
-- check: old_uncleared
SELECT a.name AS account, COUNT(*) AS uncleared_rows,
       MIN(t.transaction_date) AS oldest, SUM(t.amount_cents) / 100.0 AS total
FROM transactions t
JOIN accounts a ON a.id = t.account_id
WHERE a.is_closed = 0 AND a.is_separate = 0
  AND a.account_type IN ('Banking', 'Credit Card', 'Cash')
  AND t.cleared IS NULL AND t.amount_cents <> 0
  AND t.transaction_date < date((SELECT value FROM metadata WHERE key = 'export_date'), '-90 days')
GROUP BY a.id
ORDER BY uncleared_rows DESC;
```

### Held securities without a recent price

Securities held in the latest position period with no price, or none in the
30 days before the export:

```sql
-- check: unpriced_holdings
SELECT a.name AS account, sec.name AS security, p.shares,
       (SELECT MAX(sp.price_date) FROM security_prices sp
        WHERE sp.security_id = p.security_id) AS last_price_date
FROM investment_position_balance_periods p
JOIN accounts a ON a.id = p.account_id
JOIN securities sec ON sec.id = p.security_id
WHERE p.next_balance_date IS NULL AND p.shares_numeric <> 0
  AND a.is_closed = 0 AND a.is_separate = 0
  AND (last_price_date IS NULL
       OR last_price_date < date((SELECT value FROM metadata WHERE key = 'export_date'), '-30 days'))
ORDER BY last_price_date;
```

For lots that disagree with positions, use `security_lot_close_coverage` and
`security_open_lots.reason` (see Security lot sales in the main reference).

## Recurring charges

Payees charged at least three times, roughly monthly, at a steady amount (largest within 25% of smallest, so a
price increase does not drop it).
Uses register rows, so a payee inside split lines is missed. Pass ISO
`:start_date` and `:end_date` (default: the last 12 months of data).

```sql
-- check: recurring_charges
WITH charges AS (
  SELECT t.payee, t.transaction_date, -t.amount_cents AS cents
  FROM transactions t
  JOIN accounts a ON a.id = t.account_id
  WHERE a.is_closed = 0 AND a.is_separate = 0
    AND t.amount_cents < 0 AND t.transfer_account IS NULL AND t.security IS NULL
    AND t.payee IS NOT NULL
    AND t.transaction_date BETWEEN :start_date AND :end_date
),
grouped AS (
  SELECT payee, COUNT(*) AS n, MIN(transaction_date) AS first_date,
         MAX(transaction_date) AS last_date, AVG(cents) AS avg_cents,
         MIN(cents) AS min_cents, MAX(cents) AS max_cents,
         (julianday(MAX(transaction_date)) - julianday(MIN(transaction_date)))
           / (COUNT(*) - 1) AS cadence_days
  FROM charges
  GROUP BY payee
  HAVING COUNT(*) >= 3
)
SELECT payee, n AS charges, round(cadence_days) AS every_days,
       round(avg_cents / 100.0, 2) AS avg_amount, first_date, last_date,
       CASE WHEN last_date < date(:end_date, '-45 days') THEN 'maybe cancelled'
            ELSE 'active' END AS state
FROM grouped
WHERE cadence_days BETWEEN 25 AND 35 AND max_cents <= min_cents * 1.25
ORDER BY avg_cents DESC;
```

For annual or quarterly charges, change the cadence window (about 350–380 or
85–95 days). Payee spellings vary; group loosely only after showing the user
the variants.

## Price increases

Recurring payees whose latest charge is above the average of earlier ones.
Earlier charges must be steady (largest within 25% of smallest) so a different
item from the same payee is not read as a price increase; jumps above 100% are
treated as noise.

```sql
-- check: price_increases
WITH charges AS (
  SELECT t.payee, t.transaction_date, -t.amount_cents AS cents,
         ROW_NUMBER() OVER w_desc AS rn,
         COUNT(*) OVER w AS n,
         (julianday(MAX(t.transaction_date) OVER w) - julianday(MIN(t.transaction_date) OVER w))
           / (COUNT(*) OVER w - 1) AS cadence_days
  FROM transactions t
  JOIN accounts a ON a.id = t.account_id
  WHERE a.is_closed = 0 AND a.is_separate = 0
    AND t.amount_cents < 0 AND t.transfer_account IS NULL AND t.security IS NULL
    AND t.payee IS NOT NULL
    AND t.transaction_date BETWEEN :start_date AND :end_date
  WINDOW w AS (PARTITION BY t.payee),
         w_desc AS (PARTITION BY t.payee ORDER BY t.transaction_date DESC, t.id DESC)
),
prior AS (
  SELECT payee, AVG(cents) AS avg_cents, MIN(cents) AS min_cents,
         MAX(cents) AS max_cents, MAX(transaction_date) AS previous_date
  FROM charges WHERE rn > 1 GROUP BY payee
)
SELECT c.payee, c.n AS charges, round(c.cadence_days) AS every_days,
       p.previous_date, round(p.avg_cents / 100.0, 2) AS previous_avg,
       c.transaction_date AS latest_date, c.cents / 100.0 AS latest_amount,
       round(100.0 * (c.cents - p.avg_cents) / p.avg_cents, 1) AS increase_pct
FROM charges c
JOIN prior p ON p.payee = c.payee
WHERE c.rn = 1 AND c.n >= 3 AND c.cadence_days BETWEEN 20 AND 40
  AND p.max_cents <= p.min_cents * 1.25
  AND c.cents > p.avg_cents * 1.02 AND c.cents <= p.avg_cents * 2
ORDER BY increase_pct DESC;
```
