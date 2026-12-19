# Validation

This page records one end-to-end check of the exporter against a test data
file with known contents. The run took place on 2026-12-19.

## Summary

- The exporter read the test data file and wrote 1,482 transactions with
  `schema_version` 80. The file has banking, credit card and investment
  accounts.
- All 225 checks of the export against independently computed values pass.
  They cover account balances and row counts, splits, transfer pairing,
  category totals overall and per year, yearly income, spending and net
  change, investment actions per account, share holdings and open lots.
- The test data file was opened in Quicken, and Quicken's Validate file ran on
  a copy. Quicken's banking ending balances and
  investment cash balances match the export's to the cent, and Validate
  passed its internal consistency checks.
- Ten saved report definitions were reproduced from a copy of the export.
  All 12 checks of their output against independently computed values pass.
  Every output row matches, not only the totals. An eleventh, an Investment
  Transactions report, cannot be reproduced yet (see Limitations).

Exporter version: commit `57b53d1` on `main` (`v0.5.0-59-g57b53d1`).

## Test data

The input is a test data file. It holds the records of an invented household:
two working adults and one child. Every name in it is invented.

| Item | Value |
| --- | --- |
| Accounts | Checking and Savings (banking), Visa (credit card, limit 5,000.00), Brokerage, Brokerage 2 and IRA (investing) |
| Securities | Four invented securities: two stocks and two mutual funds |
| Dates | 2025-01-01 to 2026-12-31 |
| Register rows | 1,482 (Checking 871, Savings 84, Visa 390, Brokerage 39, Brokerage 2 11, IRA 87) |
| Split rows | 138, with 529 split lines |
| Transfers | 58 linked pairs, including card payments and investment cash moves, plus the opening balances |
| Splits with a transfer line | 78: 26 to a banking account and 52 paychecks with a line into the IRA |
| Investment rows | 132 actions, 52 of them paycheck contributions, and one share move between accounts |
| Memorized payees | 4 |
| Size | 2,641,920 bytes |
| SHA-256 | `d20261637aee3891bf075bd58f4968b1e40d8e1e8d7f2023a6450745cb38e25f` |

The banking rows include pay deposits, a monthly 4-line mortgage split, weekly
groceries, utilities, child care, travel and monthly savings transfers. Splits
have 2, 3, 4, 5, 6 or 7 lines. In 24 Checking car-loan payments, one split line
is a transfer to Savings. In 2 Savings splits, one line is a transfer to
Checking.

One adult's 52 biweekly paychecks are Checking splits of 5 or 6 lines, as a
paycheck appears in Quicken. Each has the gross salary (plus a bonus line in
some months), federal and state withholding, a health plan deduction and 6% of
gross into the IRA. The other adult's pay is a plain net deposit.

The Visa card carries coffee, eating out, fuel, cinema, books, clothing and a
3-line split purchase. It also has a refund and a finance charge. Each
month-end balance is paid in full from Checking. Seven of the payments were
entered in the card register, the rest in Checking.

The investment accounts hold these actions:

- IRA: a contribution (ContribX) from each paycheck's IRA line, a monthly fund
  purchase with the cash the account holds, a quarterly reinvested dividend
  and a long-term capital gain each December. There is no separate monthly
  contribution.
- Brokerage: funded from Savings, three purchases with commission, a sale and
  a sale of a specific lot, monthly interest, quarterly dividends, a share
  move to Brokerage 2 and a cash transfer back to Savings.
- Brokerage 2: a purchase paid from Checking, a 2-for-1 split, a sale paid
  into Checking and quarterly dividends on the moved shares.

Share counts are whole numbers. The file is not distributed.

## Method

1. Export the test data file with the exporter at commit `57b53d1`.
2. Compute the expected values independently from the known contents of the
   test file. None of this uses the exporter's code.
3. Query the export with plain SQL and compare each result with its expected
   value. Amounts must match to the cent and share counts exactly.
4. Open the file in Quicken and compare its account balances with the
   export's. Run Quicken's Validate file on a separate copy.

The comparisons cover:

- account balances and row counts (investment accounts by cash balance),
- split rows, split line counts and the line-count histogram,
- transfer pairing, including transfer lines inside splits,
- category totals over the whole file and per year,
- yearly income, spending and net change per account,
- investment action counts per account and final share holdings,
- open lots: each lot's acquisition, each sale's basis of record, and open
  shares and basis per account and security.

The first rows run from 2025-01-01 to 2025-01-05. They are the opening
balances (5,000.00 in Checking, 10,000.00 in Savings and zero in the other
accounts) and five other rows. They count toward the account balances, row
counts and overall category totals. The yearly figures and the per-year
category totals cover the rows from 2025-01-06 on.

## Results

### Accounts

| Account | Expected rows | Export rows | Expected balance | Export balance | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Checking | 871 | 871 | 9,460.75 | 9,460.75 | pass |
| Savings | 84 | 84 | 76,003.89 | 76,003.89 | pass |
| Visa | 390 | 390 | -610.43 | -610.43 | pass |
| Brokerage (cash) | 39 | 39 | 5,579.23 | 5,579.23 | pass |
| Brokerage 2 (cash) | 11 | 11 | 30.19 | 30.19 | pass |
| IRA (cash) | 87 | 87 | 329.33 | 329.33 | pass |

### Structure

| Check | Expected | Export | Result |
| --- | ---: | ---: | --- |
| Split rows | 138 | 138 | pass |
| Split lines | 529 | 529 | pass |
| Split rows by line count | 2:29, 3:31, 4:24, 5:44, 6:8, 7:2 | 2:29, 3:31, 4:24, 5:44, 6:8, 7:2 | pass |
| Transfer pairs, each leg linked to the other with the opposite amount | 58 | 58 | pass |
| Split transfer lines linked to a counterpart with the opposite amount | 78 | 78 | pass |

The 78 split transfer lines include the 52 paycheck lines into the IRA. Each is
linked to its contribution row in the IRA.

### Categories

47 category totals over the whole file pass, and the per-year totals for the
45 categories used after the first rows pass in each of 2025 and 2026. Each
amount below is both the expected value and the exported value. They agree to
the cent.

"n/c" marks a category that appears only in the first rows. It has no
per-year check. Salary's total includes 2,500.00 from those rows. Salary is
gross pay, and the paycheck deductions appear in Tax:Fed, Tax:State and
Health & Fitness:Health Insurance. Tax:Fed and Tax:State also include a tax
refund each April. Investment income is checked through the investment
accounts' cash, not as categories.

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
| Health & Fitness:Health Insurance | -10,920.00 | -5,460.00 | -5,460.00 | pass |
| Health & Fitness:Pharmacy | -603.56 | -304.35 | -299.21 | pass |
| Home:Furnishings | -118.36 | -65.59 | -52.77 | pass |
| Home:Home Improvement | -4,794.44 | -666.70 | -4,127.74 | pass |
| Home:Home Insurance | -3,444.00 | -1,656.00 | -1,788.00 | pass |
| Home:Home Services | -1,890.00 | -945.00 | -945.00 | pass |
| Home:Home Supplies | -2,941.36 | -1,462.53 | -1,478.83 | pass |
| Home:Mortgage | -9,310.94 | -4,510.41 | -4,800.53 | pass |
| Household | -30.00 | n/c | n/c | pass |
| Interest Exp | -47,583.55 | -23,938.92 | -23,644.63 | pass |
| Interest Inc | 2,480.75 | 706.43 | 1,774.32 | pass |
| Kids:Allowance | -480.00 | -240.00 | -240.00 | pass |
| Kids:Babysitter & Daycare | -16,345.00 | -8,060.00 | -8,285.00 | pass |
| Kids:Kids Activities | -2,476.05 | -1,225.09 | -1,250.96 | pass |
| Kids:Toys | -538.65 | -216.96 | -321.69 | pass |
| Net Salary Spouse | 117,581.88 | 56,615.00 | 60,966.88 | pass |
| Personal Care | -472.48 | -253.09 | -219.39 | pass |
| Personal Care:Hair | -1,183.88 | -737.91 | -445.97 | pass |
| Salary | 191,625.86 | 93,012.56 | 96,113.30 | pass |
| Shopping:Books | -620.73 | -210.92 | -409.81 | pass |
| Shopping:Clothing | -2,778.14 | -1,304.92 | -1,473.22 | pass |
| Tax:Fed | -20,147.98 | -9,821.83 | -10,326.15 | pass |
| Tax:Property Tax | -10,125.00 | -4,950.00 | -5,175.00 | pass |
| Tax:State | -7,881.34 | -3,919.13 | -3,962.21 | pass |
| Travel:Air Travel | -2,203.20 | -1,117.03 | -1,086.17 | pass |
| Travel:Hotel | -2,774.67 | -1,387.68 | -1,386.99 | pass |
| Travel:Rental Car & Taxi | -882.97 | -418.05 | -464.92 | pass |
| Travel:Vacation | -956.86 | -526.31 | -430.55 | pass |

### Yearly totals

Income is the sum of Salary, Net Salary Spouse and Interest Inc. Spending is
the sum of the negative category totals, so it includes the paycheck
withholding and health plan deductions. Net change is the change in each
account's balance over the year (cash for investment accounts).

| Check | 2025 expected | 2025 export | 2026 expected | 2026 export | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Income | 150,333.99 | 150,333.99 | 158,854.50 | 158,854.50 | pass |
| Spending | -108,442.07 | -108,442.07 | -112,473.76 | -112,473.76 | pass |
| Checking net change | -330.94 | -330.94 | 2,665.14 | 2,665.14 | pass |
| Savings net change | 24,370.12 | 24,370.12 | 41,433.77 | 41,433.77 | pass |
| Visa net change | -645.26 | -645.26 | 34.83 | 34.83 | pass |
| Brokerage net change | 7,980.15 | 7,980.15 | -2,400.92 | -2,400.92 | pass |
| Brokerage 2 net change | 10.94 | 10.94 | 19.25 | 19.25 | pass |
| IRA net change | 311.81 | 311.81 | 17.52 | 17.52 | pass |

### Investments

| Account | Actions (expected and export) | Result |
| --- | --- | --- |
| Brokerage | Bought 3, Div 8, IntInc 22, Removed 1, Sold 2, XIn 1, XOut 1 | pass |
| Brokerage 2 | Added 1, BoughtX 1, Div 6, SoldX 1, StkSplit 1 | pass |
| IRA | Bought 24, CGLong 2, ContribX 52, ReinvDiv 8 | pass |

The share move from Brokerage to Brokerage 2 appears as Removed in one and
Added in the other. Every IRA contribution comes from a paycheck split line.

| Account | Security | Expected shares | Export shares | Result |
| --- | --- | ---: | ---: | --- |
| Brokerage | ZZSYN2 | 70 | 70 | pass |
| Brokerage | ZZSYN4 | 150 | 150 | pass |
| Brokerage 2 | ZZSYN3 | 30 | 30 | pass |
| Brokerage 2 | ZZSYN4 | 50 | 50 | pass |
| IRA | ZZSYN1 | 266 | 266 | pass |

### Open lots

All 37 lots pass at acquisition (shares, date and basis), and all 4
disposals (two sales, a sale of a specific lot and the share move) pass by
their basis of record. Open shares and basis per account and security:

| Account | Security | Expected shares | Export shares | Expected open basis | Export open basis | Result |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Brokerage | ZZSYN2 | 70 | 70 | 1,632.42 | 1,632.42 | pass |
| Brokerage | ZZSYN4 | 150 | 150 | 1,562.21 | 1,562.21 | pass |
| Brokerage 2 | ZZSYN3 | 30 | 30 | 872.10 | 872.10 | pass |
| Brokerage 2 | ZZSYN4 | 50 | 50 | 520.74 | 520.74 | pass |
| IRA | ZZSYN1 | 266 | 266 | 11,048.06 | 11,048.06 | pass |

### Quicken

Quicken's figures were read for the balances below. Banking accounts were
compared at their ending balance, after the last row on 2026-12-31.
Investment accounts were compared by cash: Quicken's cash balance shows the
current date, 2026-12-19, which leaves out the late-December rows (dividends,
interest, the last paycheck contribution, a reinvested dividend and the
capital gain). The cash on each register's last row was also read. Investment
totals with market value were not read from Quicken.

| Account | Quicken | Export | Result |
| --- | ---: | ---: | --- |
| Checking, ending | 9,460.75 | 9,460.75 | pass |
| Savings, ending | 76,003.89 | 76,003.89 | pass |
| Visa, ending | -610.43 | -610.43 | pass |
| Brokerage cash, 2026-12-19 | 5,552.25 | 5,552.25 | pass |
| Brokerage cash, last row | 5,579.23 | 5,579.23 | pass |
| Brokerage 2 cash, 2026-12-19 | 25.90 | 25.90 | pass |
| Brokerage 2 cash, last row | 30.19 | 30.19 | pass |
| IRA cash, 2026-12-19 | 25.22 | 25.22 | pass |
| IRA cash, last row | 329.33 | 329.33 | pass |

First open and Validate file both passed. On first open, Quicken created six
reminders of its own. Validate file reported no read errors and passed all
internal consistency checks. It reported correcting the paycheck reminder,
but it changed no scheduled-transaction data. Its only warning was a security
price dated more than 10 days in the future.

## Saved reports

Eleven saved report definitions were set up against the test data's accounts
and categories and added to a copy of the export. Ten were reproduced from that
copy with `scripts/reproduce_qdb_report.py`. Every output row (labels, amounts
and counts) was then compared with values computed independently from the
test file's known contents. All 12 checks pass, covering 1,500 output rows.

| Report | Type | Filters and settings | Rows | Headline total | Status |
| --- | --- | --- | ---: | --- | --- |
| Net worth | Net Worth (1) | All accounts, 2025-01-01 to 2026-12-31, by year | 3 | 106,865.48 at 2026-12-31 (59,870.35 at 2025-12-31), holdings at their latest price | matches |
| Balances by month 2026 | Account Balances (2) | All accounts except Savings, 2026, by month | 65 | Checking 9,460.75, Visa -610.43, IRA 11,783.29 at 2026-12-31 | matches |
| Food shopping detail 2026 | Transactions (4) | Food & Dining:Groceries only, 2026 | 95 | -11,329.19 over 95 entries | matches |
| Visa detail 2026 | Transactions (4) | Visa only, 2026 | 199 | 34.83, the 2026 Visa net change | matches |
| Categories by month 2025 | Itemized Categories (7) | Checking, Savings and Visa selected, 2025, by month | 455 | Net 40,720.47 over 872 entries | matches |
| Itemized payees 2025 | Itemized Payees (47) | Checking, Savings and Visa selected, 2025, by month | 393 | Net 40,720.47 over 872 entries | matches |
| Checking cash flow 2026 | Cash Flow, table (29) | Checking only, 2026, by month, all subcategories hidden, self-transfers excluded | 200 | Inflows 164,953.82, outflows 162,288.68, card payments 7,905.50, transfers to Savings 43,700.00, paycheck lines to the IRA 5,522.40 | matches |
| Spending by category 2025 | Spending (32) | All categories except Home:Mortgage, 2025 | 49 | Spending 176,789.92 over 746 entries, transfers out included | matches |
| Checking expenses, last 12 months | Expense Summary, graph (14) | Checking only, all categories except Tax:Property Tax, last 12 months to the export date (2025-12-20 to 2026-12-19), all transfers excluded, no subtotal | 38 | Spending 100,246.30 over 488 entries | matches |
| Capital gains | Capital Gains (11) | Brokerage, Brokerage 2 and IRA, 2025-01-01 to 2026-12-31 | 3 | Realized gain 46.72: two short-term lots (one sold by specific lot) and one long-term lot after a 2-for-1 split | matches |
| Brokerage transactions 2025 | Investment Transactions (9) | Brokerage only, 2025 | | | not reproduced: the renderer does not model plain IntInc rows |

The report totals agree with the export checks above:

- Checking cash flow 2026 nets to 2,665.14. That is the 2026 Checking net
  change.
- Visa detail 2026 sums to the 2026 Visa net change.
- Food shopping detail 2026 equals the 2026 Groceries total.
- Categories by month and Itemized payees 2025 have the same net and entry
  count.
- Balances at 2026-12-31 equal the account balances above. Investment
  accounts add the market value of their holdings to cash.

## Limitations

- The test data has no loans, budgets, tags or scheduled transactions. Those
  parts of the export were not checked. The six reminders Quicken created on
  first open are only in the opened copy, not in the exported file.
- Fractional shares, employee stock actions and short sales are not in the
  test data.
- The export stores no open lots, so remaining cost basis is checked per
  account and security (open shares and basis), not lot by lot. Every lot's
  acquisition and every sale's basis of record are checked.
- Investment income categories are not compared as categories.
- The export does not carry the tax year of a contribution (ContribX), so the
  tax year of the 52 paycheck contributions was not checked.
- The Investment Transactions report renderer does not model plain IntInc,
  BoughtX or CGLong rows, so no investment account in the test data can be
  reproduced as that report type.
- The test file holds no saved reports of its own. The report definitions were added to
  a copy of the export, so the export of report definitions was not checked.
- Reports are reproduced by the exporter's own reproduction code. The report
  checks test consistency between that code and the expected values. They do
  not test how Quicken renders the same reports.
