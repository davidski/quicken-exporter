# Validation

This page records one end-to-end check of the exporter against a test data
file with known contents. The run took place on 2026-12-19.

## Summary

- The exporter read the test data file and wrote 1,507 transactions with
  `schema_version` 81. The file has banking, credit card, investment, loan and
  asset accounts.
- All 263 checks of the export against independently computed values pass.
  They cover account balances and row counts, splits, transfer pairing,
  category totals overall and per year, yearly income, spending and net
  change, investment actions per account, share holdings, open lots and the
  mortgage: each payment's principal and interest and the loan balance after
  it, from an amortization of the loan's exported terms.
- The test data file was opened in Quicken, and Quicken's Validate file ran on
  a copy. Quicken's ending balances match the export's to the cent in all
  eight accounts. The file Quicken saved exports with the same accounts,
  categories and rows, and Validate passed its internal consistency checks.
- Eleven saved report definitions were reproduced from a copy of the export.
  All 13 checks of their output against independently computed values pass.
  Every output row matches, not only the totals. In the Investment
  Transactions report, only the cash is checked (see Limitations).

Exporter version: commit `a29706d` on `main` (`v0.5.0-61-ga29706d`).

## Test data

The input is a test data file. It holds the records of an invented household:
two working adults and one child. Every name in it is invented.

| Item | Value |
| --- | --- |
| Accounts | Checking and Savings (banking), Visa (credit card, limit 5,000.00), Brokerage, Brokerage 2 and IRA (investing), Hearthstone Lending (loan) and House (asset) |
| Securities | Four invented securities: two stocks and two mutual funds |
| Dates | 2025-01-01 to 2026-12-31 |
| Register rows | 1,507 (Checking 870, Savings 84, Visa 390, Brokerage 39, Brokerage 2 11, IRA 87, Hearthstone Lending 24, House 2) |
| Split rows | 137, with 525 split lines |
| Transfers | 58 linked pairs, including card payments and investment cash moves, plus the opening balances |
| Splits with a transfer line | 101: 26 to a banking account, 52 paychecks with a line into the IRA and 23 mortgage payments with a line into the loan |
| Investment rows | 132 actions, 52 of them paycheck contributions, and one share move between accounts |
| Memorized payees | 3 |
| Size | 2,736,128 bytes |
| SHA-256 | `5e08ccc7613cc462e6352b4366ae576f8baaccc30dad609264bcf381683d61b2` |

The banking rows include pay deposits, weekly groceries, utilities, child
care, travel and monthly savings transfers. Splits have 2, 3, 4, 5, 6 or 7
lines. In 24 Checking car-loan payments, one split line
is a transfer to Savings. In 2 Savings splits, one line is a transfer to
Checking.

One adult's 52 biweekly paychecks are Checking splits of 5 or 6 lines, as a
paycheck appears in Quicken. Each has the gross salary (plus a bonus line in
some months), federal and state withholding, a health plan deduction and 6% of
gross into the IRA. The other adult's pay is a plain net deposit.

A mortgage was set up in Quicken: a loan account of 300,000.00 at 6.5% over
30 years, opened 2025-01-01 and paid monthly from Checking (payment
1,896.20), and a house asset account of 310,000.00, updated to 320,000.00 on
2026-12-19. Quicken also kept a payment reminder due 2027-01-01. The 23
payments from 2025-02-01 to 2026-12-01 are Checking splits, as Quicken stores
a loan payment: a transfer line into the loan for the principal and an
interest line to Home:Mortgage:Interest, plus two escrow lines: property tax
(Tax:Property Tax) and home insurance (Home:Home Insurance). Interest is the
balance times 6.5% / 12, rounded half up to the cent.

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

1. Export the test data file with the exporter at commit `a29706d`.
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
  shares and basis per account and security,
- the mortgage, amortized from the export's `loans` and `loan_rate_changes`
  rows: each payment's principal and interest lines, the loan balance after
  it, yearly interest and the ending balance.

The first rows run from 2025-01-01 to 2025-01-05. They are the opening
balances (5,000.00 in Checking, 10,000.00 in Savings, -300,000.00 in the
loan, 310,000.00 in the house and zero in the other accounts) and five other
rows. The house's 10,000.00 update on 2026-12-19 also came with the file, and
counts in the 2026 net change. They count toward the account balances, row
counts and overall category totals. The yearly figures and the per-year
category totals cover the rows from 2025-01-06 on.

## Results

### Accounts

| Account | Expected rows | Export rows | Expected balance | Export balance | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Checking | 870 | 870 | 23,288.97 | 23,288.97 | pass |
| Savings | 84 | 84 | 76,003.89 | 76,003.89 | pass |
| Visa | 390 | 390 | -610.43 | -610.43 | pass |
| Brokerage (cash) | 39 | 39 | 5,579.23 | 5,579.23 | pass |
| Brokerage 2 (cash) | 11 | 11 | 30.19 | 30.19 | pass |
| Hearthstone Lending | 24 | 24 | -293,376.28 | -293,376.28 | pass |
| House | 2 | 2 | 320,000.00 | 320,000.00 | pass |
| IRA (cash) | 87 | 87 | 329.33 | 329.33 | pass |

### Structure

| Check | Expected | Export | Result |
| --- | ---: | ---: | --- |
| Split rows | 137 | 137 | pass |
| Split lines | 525 | 525 | pass |
| Split rows by line count | 2:29, 3:31, 4:23, 5:44, 6:8, 7:2 | 2:29, 3:31, 4:23, 5:44, 6:8, 7:2 | pass |
| Transfer pairs, each leg linked to the other with the opposite amount | 58 | 58 | pass |
| Split transfer lines linked to a counterpart with the opposite amount | 101 | 101 | pass |

The 101 split transfer lines include the 52 paycheck lines into the IRA, each
linked to its contribution row in the IRA, and the 23 principal lines into the
loan, each linked to its row in the loan account.

### Categories

47 category totals over the whole file pass, and so do the per-year totals of
the 45 categories used after the first rows in 2025 and the 44 used in 2026.
Each amount below is both the expected value and the exported value. They agree to
the cent.

"n/c" marks a year in which a category has no rows after the first rows. It
has no per-year check. Salary's total includes 2,500.00 from those rows. Salary is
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
| Home:Home Insurance | -3,306.00 | -1,518.00 | -1,788.00 | pass |
| Home:Home Services | -1,890.00 | -945.00 | -945.00 | pass |
| Home:Home Supplies | -2,941.36 | -1,462.53 | -1,478.83 | pass |
| Home:Mortgage:Interest | -36,988.88 | -17,792.88 | -19,196.00 | pass |
| Household | -30.00 | n/c | n/c | pass |
| Interest Exp | -4.17 | -4.17 | n/c | pass |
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
| Tax:Property Tax | -9,712.50 | -4,537.50 | -5,175.00 | pass |
| Tax:State | -7,881.34 | -3,919.13 | -3,962.21 | pass |
| Travel:Air Travel | -2,203.20 | -1,117.03 | -1,086.17 | pass |
| Travel:Hotel | -2,774.67 | -1,387.68 | -1,386.99 | pass |
| Travel:Rental Car & Taxi | -882.97 | -418.05 | -464.92 | pass |
| Travel:Vacation | -956.86 | -526.31 | -430.55 | pass |

### Yearly totals

Income is the sum of Salary, Net Salary Spouse and Interest Inc. Spending is
the sum of the negative category totals, so it includes the paycheck
withholding and health plan deductions. Net change is the change in each
account's balance over the year (cash for investment accounts). Spending
includes the mortgage interest and escrow.

| Check | 2025 expected | 2025 export | 2026 expected | 2026 export | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Income | 150,333.99 | 150,333.99 | 158,854.50 | 158,854.50 | pass |
| Spending | -97,239.29 | -97,239.29 | -103,224.60 | -103,224.60 | pass |
| Checking net change | 7,806.52 | 7,806.52 | 8,355.90 | 8,355.90 | pass |
| Savings net change | 24,370.12 | 24,370.12 | 41,433.77 | 41,433.77 | pass |
| Visa net change | -645.26 | -645.26 | 34.83 | 34.83 | pass |
| Brokerage net change | 7,980.15 | 7,980.15 | -2,400.92 | -2,400.92 | pass |
| Brokerage 2 net change | 10.94 | 10.94 | 19.25 | 19.25 | pass |
| IRA net change | 311.81 | 311.81 | 17.52 | 17.52 | pass |
| Hearthstone Lending net change | 3,065.32 | 3,065.32 | 3,558.40 | 3,558.40 | pass |
| House net change | 0.00 | 0.00 | 10,000.00 | 10,000.00 | pass |

### Mortgage

The expected payments are amortized from the loan's terms as the export holds
them (original balance, rate, payment and opening date), not from the test
file's contents. Each export figure is the Checking split's line or the loan
account's register balance after the payment.

| Date | Principal | Export principal | Interest | Export interest | Balance after | Export balance | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2025-02-01 | 271.20 | 271.20 | 1,625.00 | 1,625.00 | -299,728.80 | -299,728.80 | pass |
| 2025-03-01 | 272.67 | 272.67 | 1,623.53 | 1,623.53 | -299,456.13 | -299,456.13 | pass |
| 2025-04-01 | 274.15 | 274.15 | 1,622.05 | 1,622.05 | -299,181.98 | -299,181.98 | pass |
| 2025-05-01 | 275.63 | 275.63 | 1,620.57 | 1,620.57 | -298,906.35 | -298,906.35 | pass |
| 2025-06-01 | 277.12 | 277.12 | 1,619.08 | 1,619.08 | -298,629.23 | -298,629.23 | pass |
| 2025-07-01 | 278.63 | 278.63 | 1,617.57 | 1,617.57 | -298,350.60 | -298,350.60 | pass |
| 2025-08-01 | 280.13 | 280.13 | 1,616.07 | 1,616.07 | -298,070.47 | -298,070.47 | pass |
| 2025-09-01 | 281.65 | 281.65 | 1,614.55 | 1,614.55 | -297,788.82 | -297,788.82 | pass |
| 2025-10-01 | 283.18 | 283.18 | 1,613.02 | 1,613.02 | -297,505.64 | -297,505.64 | pass |
| 2025-11-01 | 284.71 | 284.71 | 1,611.49 | 1,611.49 | -297,220.93 | -297,220.93 | pass |
| 2025-12-01 | 286.25 | 286.25 | 1,609.95 | 1,609.95 | -296,934.68 | -296,934.68 | pass |
| 2026-01-01 | 287.80 | 287.80 | 1,608.40 | 1,608.40 | -296,646.88 | -296,646.88 | pass |
| 2026-02-01 | 289.36 | 289.36 | 1,606.84 | 1,606.84 | -296,357.52 | -296,357.52 | pass |
| 2026-03-01 | 290.93 | 290.93 | 1,605.27 | 1,605.27 | -296,066.59 | -296,066.59 | pass |
| 2026-04-01 | 292.51 | 292.51 | 1,603.69 | 1,603.69 | -295,774.08 | -295,774.08 | pass |
| 2026-05-01 | 294.09 | 294.09 | 1,602.11 | 1,602.11 | -295,479.99 | -295,479.99 | pass |
| 2026-06-01 | 295.68 | 295.68 | 1,600.52 | 1,600.52 | -295,184.31 | -295,184.31 | pass |
| 2026-07-01 | 297.28 | 297.28 | 1,598.92 | 1,598.92 | -294,887.03 | -294,887.03 | pass |
| 2026-08-01 | 298.90 | 298.90 | 1,597.30 | 1,597.30 | -294,588.13 | -294,588.13 | pass |
| 2026-09-01 | 300.51 | 300.51 | 1,595.69 | 1,595.69 | -294,287.62 | -294,287.62 | pass |
| 2026-10-01 | 302.14 | 302.14 | 1,594.06 | 1,594.06 | -293,985.48 | -293,985.48 | pass |
| 2026-11-01 | 303.78 | 303.78 | 1,592.42 | 1,592.42 | -293,681.70 | -293,681.70 | pass |
| 2026-12-01 | 305.42 | 305.42 | 1,590.78 | 1,590.78 | -293,376.28 | -293,376.28 | pass |

| Check | Expected | Export | Result |
| --- | ---: | ---: | --- |
| Payments | 23 | 23 | pass |
| Principal paid | 6,623.72 | 6,623.72 | pass |
| Interest 2025 (Home:Mortgage:Interest) | 17,792.88 | 17,792.88 | pass |
| Interest 2026 (Home:Mortgage:Interest) | 19,196.00 | 19,196.00 | pass |
| Ending balance = Quicken's own figure at setup | -293,376.28 | -293,376.28 | pass |
| Ending balance Hearthstone Lending | -293,376.28 | -293,376.28 | pass |
| Ending balance House | 320,000.00 | 320,000.00 | pass |

The ending balance equals the balance Quicken computed itself when the loan
was set up, before the payments were added.

### Investments

| Account | Actions (expected and export) | Result |
| --- | --- | --- |
| Brokerage | Bought 3, Div 8, IntInc 22, Removed 1, Sold 2, XIn 1, XOut 1 | pass |
| Brokerage 2 | Added 1, BoughtX 1, Div 6, SoldX 1, StkSplit 1 | pass |
| IRA | Bought 24, CGLong 2, ContribX 52, ReinvDiv 8 | pass |

The share move from Brokerage to Brokerage 2 appears as Removed in one and
Added in the other. Every IRA contribution comes from a paycheck split line,
and its tax year is the paycheck's year.

| Contribution tax year | Expected rows | Export rows | Result |
| --- | ---: | ---: | --- |
| 2025 | 26 | 26 | pass |
| 2026 | 26 | 26 | pass |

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

The file was opened in Quicken and saved, and a second copy was checked with
Validate file. The opened copy exports with the same accounts, categories and
rows as the original, so its balances are the ones above. The validated copy
differs only in two transfers between Brokerage and Savings, whose category
now names the other account. Their amounts and links are unchanged.

Quicken's Account Bar, set to ending balances, matches the export in every
account. Investment accounts show cash plus holdings at the latest price.

| Account | Quicken | Export | Result |
| --- | ---: | ---: | --- |
| Checking | 23,288.97 | 23,288.97 | pass |
| Savings | 76,003.89 | 76,003.89 | pass |
| Visa | -610.43 | -610.43 | pass |
| Brokerage | 8,850.85 | 8,850.85 | pass |
| Brokerage 2 | 1,377.13 | 1,377.13 | pass |
| IRA | 11,783.29 | 11,783.29 | pass |
| House | 320,000.00 | 320,000.00 | pass |
| Hearthstone Lending | -293,376.28 | -293,376.28 | pass |

First open and Validate file both passed. On first open, Quicken changed no
transaction, loan or loan reminder record. It created six reminders of its own.
The loan reminder's split keeps the two zero lines Quicken saved with it (extra
principal and an other amount). The 23 payments have four lines each. Validate
file reported no read errors and passed all internal consistency checks. It
reported correcting the paycheck reminder, but it changed no
scheduled-transaction data. Its only warning was a security price dated more
than 10 days in the future.

## Saved reports

Eleven saved report definitions were set up against the test data's accounts
and categories and added to a copy of the export. All eleven were reproduced
from that copy with `scripts/reproduce_qdb_report.py`. Every output row
(labels, amounts and counts) was then compared with values computed
independently from the test file's known contents. All 13 checks pass,
covering 1,549 output rows. In Brokerage transactions 2025, the check covers
each entry's cash, the net cash of each day, the total and the closing
balance row.

| Report | Type | Filters and settings | Rows | Headline total | Status |
| --- | --- | --- | ---: | --- | --- |
| Net worth | Net Worth (1) | All accounts, 2025-01-01 to 2026-12-31, by year | 3 | 147,317.42 at 2026-12-31 (81,073.13 at 2025-12-31), holdings at their latest price | matches |
| Balances by month 2026 | Account Balances (2) | All accounts except Savings, 2026, by month | 91 | Checking 23,288.97, Visa -610.43, IRA 11,783.29, House 320,000.00, Hearthstone Lending -293,376.28 at 2026-12-31 | matches |
| Food shopping detail 2026 | Transactions (4) | Food & Dining:Groceries only, 2026 | 95 | -11,329.19 over 95 entries | matches |
| Visa detail 2026 | Transactions (4) | Visa only, 2026 | 199 | 34.83, the 2026 Visa net change | matches |
| Categories by month 2025 | Itemized Categories (7) | Checking, Savings and Visa selected, 2025, by month | 452 | Net 48,857.93 over 868 entries | matches |
| Itemized payees 2025 | Itemized Payees (47) | Checking, Savings and Visa selected, 2025, by month | 392 | Net 48,857.93 over 868 entries | matches |
| Checking cash flow 2026 | Cash Flow, table (29) | Checking only, 2026, by month, all subcategories hidden, self-transfers excluded | 200 | Inflows 164,953.82, outflows 156,597.92, card payments 7,905.50, transfers to Savings 43,700.00, paycheck lines to the IRA 5,522.40, mortgage principal 3,558.40 | matches |
| Spending by category 2025 | Spending by Category (32) | All categories except Home:Mortgage, 2025 | 51 | Spending 473,162.87 over 755 entries, transfers out included (303,065.32 of it to the loan, see Limitations) | matches |
| Checking expenses, last 12 months | Expense Summary, graph (14) | Checking only, all categories except Tax:Property Tax, last 12 months to the export date (2025-12-20 to 2026-12-19), all transfers excluded, no subtotal | 37 | Spending 90,997.14 over 476 entries | matches |
| Capital gains | Capital Gains (11) | Brokerage, Brokerage 2 and IRA, 2025-01-01 to 2026-12-31 | 3 | Realized gain 46.72: two short-term lots (one sold by specific lot) and one long-term lot after a 2-for-1 split | matches |
| Brokerage transactions 2025 | Investment Transactions (9) | Brokerage only, 2025 | 26 | Cash 7,980.15 over 21 entries, equal to the 2025-12-31 cash balance | cash matches |

The report totals agree with the export checks above:

- Checking cash flow 2026 nets to 8,355.90. That is the 2026 Checking net
  change.
- Visa detail 2026 sums to the 2026 Visa net change.
- Food shopping detail 2026 equals the 2026 Groceries total.
- Categories by month and Itemized payees 2025 have the same net and entry
  count.
- Balances at 2026-12-31 equal the account balances above. Investment
  accounts add the market value of their holdings to cash.

## Limitations

- The test data has one loan, with regular payments only: no extra principal,
  escrow change, rate change or payment entered from the reminder. It has no
  budgets or tags. Its only scheduled transaction is the loan reminder, which
  was not checked.
  The six reminders Quicken created on first open are only in the opened
  copy, not in the exported file.
- The reproduced Spending report counts the loan's -300,000.00 opening
  balance as a transfer out to the loan. That was not compared with the same
  report rendered by Quicken.
- Fractional shares, employee stock actions and short sales are not in the
  test data.
- The export stores no open lots, so remaining cost basis is checked per
  account and security (open shares and basis), not lot by lot. Every lot's
  acquisition and every sale's basis of record are checked.
- Investment income categories are not compared as categories.
- Every paycheck contribution has its own year as its tax year. A prior-year
  contribution was checked only by a typed Quicken control, not in this file.
- The Brokerage transactions 2025 check covers cash only. Its Shares and
  Amount Invested columns were not checked.
- The test file holds no saved reports of its own. The report definitions were added to
  a copy of the export, so the export of report definitions was not checked.
- Reports are reproduced by the exporter's own reproduction code. The report
  checks test consistency between that code and the expected values. They do
  not test how Quicken renders the same reports.

### Planned coverage

The test data generator is complete for the household above. These gaps are
added only when an exporter feature needs them checked:

- Tags and fractional shares.
- Budget actuals compared with a reproduced budget report.
- A completed reconciliation.
- Scheduled transactions beyond Quicken's own reminders, and a check of them.
- An extra principal payment and an escrow change on the mortgage.
- Investment Transactions report Shares and Amount Invested, and Quicken-rendered
  samples for short sales, return of capital, stock splits and most transfer
  and reinvest actions.
