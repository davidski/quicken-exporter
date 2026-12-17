# Validation

This page records one end-to-end check of the exporter against a test data
file with known contents. The run took place on 2026-12-17.

## Summary

- The exporter read the test data file and wrote 1,292 transactions with
  `schema_version` 78.
- All 161 checks of the export against independently computed values pass.
  They cover account balances and row counts, splits, transfer pairing,
  category totals overall and per year, and yearly income, spending and net
  change.
- Eight saved report definitions were reproduced from a copy of the export.
  All 31 checks of their output against independently computed values pass.
  Every output row matches, not only the totals.
- The test data file was not opened in Quicken for this run. No Quicken-side
  checks are claimed.

Exporter version: commit `9cbe036` on `main` (`v0.4.0-2-g9cbe036`).

## Test data

The input is a test data file. It holds the banking records of an invented
household: two working adults and one child. Every name in it is invented.

| Item | Value |
| --- | --- |
| Accounts | Checking and Savings (banking) |
| Dates | 2025-01-01 to 2026-12-31 |
| Register rows | 1,292 (Checking 1,210, Savings 82) |
| Split rows | 94, with 277 split lines |
| Transfers | 31 plain transfers between the two accounts, plus 2 opening balances |
| Splits with a transfer line | 26 |
| Memorized payees | 5 |
| Size | 2,183,168 bytes |
| SHA-256 | `055ad5cad2fecbc32460a55bb380414ef7ec829edd0e75b09844cf2d955addce` |

The rows include pay deposits, a monthly 4-line mortgage split, weekly
groceries, utilities, child care, travel and monthly savings transfers. Splits
have 2, 3, 4 or 7 lines. In 24 Checking car-loan payments, one split line is a
transfer to Savings. In 2 Savings splits, one line is a transfer to Checking.

The file is not distributed.

## Method

1. Export the test data file with the exporter at commit `9cbe036`.
2. Compute the expected values independently from the known contents of the
   test file. None of this uses the exporter's code.
3. Query the export with plain SQL and compare each result with its expected
   value. Amounts must match to the cent.

The comparisons cover:

- account balances and row counts,
- split rows, split line counts and the line-count histogram,
- transfer pairing, including transfer lines inside splits,
- category totals over the whole file and per year,
- yearly income, spending and net change per account.

The first seven rows run from 2025-01-01 to 2025-01-05. They are the two
opening balances (5,000.00 in Checking and 10,000.00 in Savings) and five
other rows. They count toward the account balances, row counts and overall
category totals. The yearly figures and the per-year category totals cover
the rows from 2025-01-06 on.

## Results

### Accounts

| Account | Expected rows | Export rows | Expected balance | Export balance | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Checking | 1,210 | 1,210 | 20,560.99 | 20,560.99 | pass |
| Savings | 82 | 82 | 85,792.59 | 85,792.59 | pass |
| Total | 1,292 | 1,292 | 106,353.58 | 106,353.58 | sum of the rows above |

### Structure

| Check | Expected | Export | Result |
| --- | ---: | ---: | --- |
| Split rows | 94 | 94 | pass |
| Split lines | 277 | 277 | pass |
| Line count of every split row | same | same | pass |
| Split rows by line count | 2:37, 3:31, 4:24, 7:2 | 2:37, 3:31, 4:24, 7:2 | pass |
| Plain transfer pairs, each leg linked to the other with the opposite amount | 31 | 31 | pass |
| Transfer lines inside splits | 26 | 26 | pass |
| Split transfer lines linked to a counterpart in the right account with the opposite amount | 26 | 26 | pass |
| Counterparts linked back to their split line | 26 | 26 | pass |
| Opening balances (self-transfer, no link) | 2 | 2 | pass |
| Other unpaired transfer legs | 0 | 0 | pass |

### Categories

47 category totals over the whole file pass. 90 category totals per year
(45 categories in each of 2025 and 2026) pass. Each amount below is both the
expected value and the exported value. They agree to the cent.

"n/c" marks a category that appears only in the first seven rows. It has no
per-year check. Salary's total includes 2,500.00 from those rows.

| Category | All years | 2025 | 2026 | Result |
| --- | ---: | ---: | ---: | --- |
| Auto & Transport:Auto Insurance | -4,002.00 | -1,948.80 | -2,053.20 | pass |
| Auto & Transport:Auto Payment | -9,896.88 | -4,948.44 | -4,948.44 | pass |
| Auto & Transport:Gas & Fuel | -4,835.67 | -2,371.37 | -2,464.30 | pass |
| Auto & Transport:Service & Parts | -2,371.65 | -1,932.65 | -439.00 | pass |
| Bills & Utilities:Internet | -1,859.76 | -899.88 | -959.88 | pass |
| Bills & Utilities:Mobile Phone | -2,887.96 | -1,446.68 | -1,441.28 | pass |
| Bills & Utilities:Utilities | -6,722.74 | -3,238.72 | -3,484.02 | pass |
| Clothing | -20.00 | n/c | n/c | pass |
| Education:Books & Supplies | -248.34 | -142.44 | -105.90 | pass |
| Entertainment:Movies & DVDs | -975.37 | -509.07 | -466.30 | pass |
| Food & Dining:Alcohol & Bars | -116.46 | -63.95 | -52.51 | pass |
| Food & Dining:Coffee Shops | -1,558.89 | -784.16 | -774.73 | pass |
| Food & Dining:Groceries | -22,723.92 | -11,271.28 | -11,329.19 | pass |
| Food & Dining:Restaurants | -5,963.06 | -2,778.95 | -3,184.11 | pass |
| Gifts & Donations:Charity | -1,100.00 | -550.00 | -550.00 | pass |
| Gifts & Donations:Gift | -592.03 | -290.80 | -301.23 | pass |
| Health & Fitness:Dentist | -1,680.39 | -873.46 | -806.93 | pass |
| Health & Fitness:Doctor | -495.00 | -225.00 | -270.00 | pass |
| Health & Fitness:Gym | -1,536.00 | -768.00 | -768.00 | pass |
| Health & Fitness:Pharmacy | -603.56 | -304.35 | -299.21 | pass |
| Home:Furnishings | -118.36 | -65.59 | -52.77 | pass |
| Home:Home Improvement | -4,794.44 | -666.70 | -4,127.74 | pass |
| Home:Home Insurance | -3,444.00 | -1,656.00 | -1,788.00 | pass |
| Home:Home Services | -1,890.00 | -945.00 | -945.00 | pass |
| Home:Home Supplies | -2,941.36 | -1,462.53 | -1,478.83 | pass |
| Home:Mortgage | -9,310.94 | -4,510.41 | -4,800.53 | pass |
| Household | -30.00 | n/c | n/c | pass |
| Interest Exp | -47,579.38 | -23,934.75 | -23,644.63 | pass |
| Interest Inc | 3,269.45 | 1,108.44 | 2,161.01 | pass |
| Kids:Allowance | -480.00 | -240.00 | -240.00 | pass |
| Kids:Babysitter & Daycare | -16,345.00 | -8,060.00 | -8,285.00 | pass |
| Kids:Kids Activities | -2,476.05 | -1,225.09 | -1,250.96 | pass |
| Kids:Toys | -538.65 | -216.96 | -321.69 | pass |
| Net Salary | 140,181.60 | 68,788.20 | 71,393.40 | pass |
| Net Salary Spouse | 117,581.88 | 56,615.00 | 60,966.88 | pass |
| Personal Care | -472.48 | -253.09 | -219.39 | pass |
| Personal Care:Hair | -1,183.88 | -737.91 | -445.97 | pass |
| Salary | 10,665.86 | 4,092.56 | 4,073.30 | pass |
| Shopping:Books | -620.73 | -210.92 | -409.81 | pass |
| Shopping:Clothing | -2,816.64 | -1,343.42 | -1,473.22 | pass |
| Tax:Fed | 1,567.22 | 848.57 | 718.65 | pass |
| Tax:Property Tax | -10,125.00 | -4,950.00 | -5,175.00 | pass |
| Tax:State | 261.86 | 82.27 | 179.59 | pass |
| Travel:Air Travel | -2,203.20 | -1,117.03 | -1,086.17 | pass |
| Travel:Hotel | -2,774.67 | -1,387.68 | -1,386.99 | pass |
| Travel:Rental Car & Taxi | -882.97 | -418.05 | -464.92 | pass |
| Travel:Vacation | -956.86 | -526.31 | -430.55 | pass |

### Yearly totals

Income is the sum of Net Salary, Net Salary Spouse, Salary and Interest Inc.
Spending is the sum of the negative category totals. Net change is the
change in each account's balance over the year. Transfers between the two
accounts cancel in the combined net change.

| Check | 2025 expected | 2025 export | 2026 expected | 2026 export | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Income | 130,604.20 | 130,604.20 | 138,594.59 | 138,594.59 | pass |
| Spending | -89,275.44 | -89,275.44 | -92,725.40 | -92,725.40 | pass |
| Checking net change | 5,487.47 | 5,487.47 | 7,946.97 | 7,946.97 | pass |
| Savings net change | 36,772.13 | 36,772.13 | 38,820.46 | 38,820.46 | pass |
| Combined net change | 42,259.60 | 42,259.60 | 46,767.43 | 46,767.43 | sum of the two rows above |

The combined net change equals income plus spending plus the tax refund
categories (Tax:Fed and Tax:State). Those add 930.84 in 2025 and 898.24 in
2026.

## Saved reports

Eight saved report definitions were set up against the test data's accounts
and categories and added to a copy of the export. Each was reproduced from
that copy with `scripts/reproduce_qdb_report.py`. Every output row (labels and
amounts) was then compared with independently computed values. Row counts and
headline totals were compared too. All 31 checks pass.

| Report | Type | Filters and settings | Rows | Headline total | Status |
| --- | --- | --- | ---: | --- | --- |
| Net worth | Net Worth (1) | All accounts, 2025-01-01 to 2026-12-31, by year | 3 | 106,353.58 at 2026-12-31 (59,586.15 at 2025-12-31) | matches |
| Checking balance by month 2026 | Account Balances (2) | All accounts except Savings, 2026, by month | 13 | Checking 20,560.99 at 2026-12-31 | matches |
| Food shopping detail 2026 | Transactions (4) | Food & Dining:Groceries only (the other 106 categories excluded), 2026 | 95 | -11,329.19 over 95 entries | matches |
| Categories by month 2025 | Itemized Categories (7) | Checking and Savings selected, 2025, by month | 375 | Net 44,586.15 over 681 entries | matches |
| Itemized payees 2025 | Itemized Payees (47) | Checking and Savings selected, 2025, by month | 376 | Net 44,586.15 over 681 entries | matches |
| Checking cash flow 2026 | Cash Flow, table (29) | Checking only, 2026, by month, all subcategories hidden, self-transfers excluded | 190 | Inflows 144,031.82, outflows 136,084.85, transfers to Savings 43,700.00 | matches |
| Spending by category 2025 | Spending (32) | All categories except Home:Mortgage, 2025 | 40 | Spending 84,938.48 over 599 entries | matches |
| Checking expenses, last 12 months | Expense Summary, graph (14) | Checking only, all categories except Tax:Property Tax, last 12 months to 2026-12-17 (2025-12-18 to 2026-12-17), all transfers excluded, no subtotal | 38 | Spending 87,259.94 over 599 entries | matches |

The report totals agree with the export checks above:

- Net worth at 2025-12-31 is the 17,326.55 held after the first seven rows,
  plus the 2025 net changes of the two accounts.
- The net of Categories by month 2025 is that net worth less the 15,000.00 of
  opening balances.
- Food shopping detail 2026 equals the 2026 Groceries total.
- Checking cash flow 2026 nets to 7,946.97. That is the 2026 Checking net
  change.
- Spending by category 2025 is lower than the 2025 spending above. It leaves
  out Home:Mortgage and counts only payment entries.

## Limitations

- Banking only. The test data has no investments, loans, budgets, tags or
  scheduled transactions. Those parts of the export were not checked.
- The test file holds no saved reports of its own. The report definitions were
  added to a copy of the export, so the export of report definitions was not
  checked.
- Reports are reproduced by the exporter's own reproduction code. The report
  checks test consistency between that code and the expected values. They do
  not test how Quicken renders the same reports.
- The test data file was not opened in Quicken for this run.
