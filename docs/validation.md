# Validation

This page records one end-to-end check of the exporter against a test data
file with known contents. The run took place on 2026-12-22.

## Summary

- The exporter read the test data file and wrote 1,468 transactions with
  `schema_version` 94. The file has banking, credit card, investment, loan and
  asset accounts, a budget and eleven saved reports.
- All 384 checks of the export against independently computed values pass.
  They cover account balances and row counts, splits, transfer pairing,
  category totals overall and per year, yearly income, spending and net
  change, investment actions per account, share holdings, open lots and the
  mortgage: each payment's principal and interest and the loan balance after
  it, from an amortization of the loan's exported terms. They also cover the
  budget: the budgeted amounts and each budgeted category's monthly actual.
- The test data file was opened in Quicken, and Quicken's Validate file ran on
  a copy. Quicken's ending balances match the export's to the cent in all
  eight accounts. The file Quicken saved exports with the same accounts,
  categories and rows, and Validate passed its internal consistency checks.
- The file's eleven saved report definitions were reproduced from the export.
  All 13 checks of their output against independently computed values pass.
  Every output row matches, not only the totals. In the Investment
  Transactions report, only the cash is checked (see Limitations).

Exporter version: commit `2eee7d6` on `main` (`v0.6.0-63-g2eee7d6`).

## Test data

The input is a test data file. It holds the records of an invented household:
two working adults and one child. Every name in it is invented.

The file was generated from a seed file that Quicken created, with two
banking accounts and five rows. Every other account, category, security,
row, budget and report was written by the test data generator. None was
entered in Quicken. Quicken then opened and validated the result (see
[Quicken](#quicken)).

| Item                        | Value                                                                                                                                                        |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Accounts                    | Checking and Savings (banking), Visa (credit card, limit 5,000.00), Brokerage, Brokerage 2 and IRA (investing), Hearthstone Lending (loan) and House (asset) |
| Securities                  | Four invented securities: two stocks and two mutual funds                                                                                                    |
| Dates                       | 2025-01-01 to 2026-12-31                                                                                                                                     |
| Register rows               | 1,468 (Checking 839, Savings 84, Visa 382, Brokerage 39, Brokerage 2 11, IRA 87, Hearthstone Lending 24, House 2)                                            |
| Split rows                  | 137, with 525 split lines                                                                                                                                    |
| Transfers                   | 58 linked pairs, including card payments and investment cash moves, plus the opening balances                                                                |
| Splits with a transfer line | 101: 26 to a banking account, 52 paychecks with a line into the IRA and 23 mortgage payments with a line into the loan                                       |
| Investment rows             | 132 actions, 52 of them paycheck contributions, and one share move between accounts                                                                          |
| Budget                      | One budget, five categories, every month of 2025 and 2026                                                                                                    |
| Saved reports               | 11                                                                                                                                                           |
| Size                        | 2,838,528 bytes                                                                                                                                              |
| SHA-256                     | `83eb2d36c6032f9765b485520717122b9d46f3a9243f1390c4f4707a3265491a`                                                                                           |

The banking rows include pay deposits, weekly groceries, utilities, child
care, travel and monthly savings transfers. Splits have 2, 3, 4, 5, 6 or 7
lines. In 24 Checking car-loan payments, one split line
is a transfer to Savings. In 2 Savings splits, one line is a transfer to
Checking.

One adult's 52 biweekly paychecks are Checking splits of 5 or 6 lines, as a
paycheck appears in Quicken. Each has the gross salary (plus a bonus line in
some months), federal and state withholding, a health plan deduction and 6% of
gross into the IRA. The other adult's pay is a plain net deposit.

The mortgage is stored as Quicken's loan setup stores one: a loan account of
300,000.00 at 6.5% over 30 years, opened 2025-01-01 and paid monthly from
Checking (payment 1,896.20), with a payment reminder due 2027-01-01, and a
house asset account of 310,000.00, updated to 320,000.00 on 2026-12-19. The 23
payments from 2025-02-01 to 2026-12-01 are Checking splits, as Quicken stores
a loan payment: a transfer line into the loan for the principal and an
interest line to Home:Mortgage:Interest, plus two escrow lines: property tax
(Tax:Property Tax) and home insurance (Home:Home Insurance). Interest is the
balance times 6.5% / 12, rounded half up to the cent.

The Visa card carries coffee, eating out, fuel, cinema, books, clothing and a
3-line split purchase. It also has a refund and a finance charge. Each
month-end balance is paid in full from Checking. Some of the payments were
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

One budget covers five categories in every month of 2025 and 2026: Salary
5,000.00, Home:Home Supplies 150.00 (300.00 in February 2025), Home:Home
Insurance 100.00, Auto & Transport:Gas & Fuel 200.00 and
Home:Mortgage:Interest 1,600.00.

The eleven saved reports listed under Saved reports were added to the file
from report templates that Quicken saved.

Share counts are whole numbers. The file is not distributed.

## Method

1. Export the test data file with the exporter at commit `2eee7d6`.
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
  it, yearly interest and the ending balance,
- the budget: the budgeted amounts and each budgeted category's actual per
  month, from the transactions in that category.

The first rows run from 2025-01-01 to 2025-01-05. They are the opening
balances (5,000.00 in Checking, 10,000.00 in Savings, -300,000.00 in the
loan, 310,000.00 in the house and zero in the other accounts) and five other
rows. The house's 10,000.00 update on 2026-12-19 is part of the account
setup, and counts in the 2026 net change. They count toward the account balances, row
counts and overall category totals. The yearly figures and the per-year
category totals cover the rows from 2025-01-06 on.

## Results

### Accounts

| Account             | Expected rows | Export rows | Expected balance | Export balance | Result |
| ------------------- | ------------: | ----------: | ---------------: | -------------: | ------ |
| Checking            |           839 |         839 |        26,637.71 |      26,637.71 | pass   |
| Savings             |            84 |          84 |        75,931.46 |      75,931.46 | pass   |
| Visa                |           382 |         382 |          -697.61 |        -697.61 | pass   |
| Brokerage (cash)    |            39 |          39 |         5,512.13 |       5,512.13 | pass   |
| Brokerage 2 (cash)  |            11 |          11 |            34.14 |          34.14 | pass   |
| Hearthstone Lending |            24 |          24 |      -293,376.28 |    -293,376.28 | pass   |
| House               |             2 |           2 |       320,000.00 |     320,000.00 | pass   |
| IRA (cash)          |            87 |          87 |           323.75 |         323.75 | pass   |

### Structure

| Check                                                                 |                         Expected |                           Export | Result |
| --------------------------------------------------------------------- | -------------------------------: | -------------------------------: | ------ |
| Split rows                                                            |                              137 |                              137 | pass   |
| Split lines                                                           |                              525 |                              525 | pass   |
| Split rows by line count                                              | 2:29, 3:31, 4:23, 5:44, 6:8, 7:2 | 2:29, 3:31, 4:23, 5:44, 6:8, 7:2 | pass   |
| Transfer pairs, each leg linked to the other with the opposite amount |                               58 |                               58 | pass   |
| Split transfer lines linked to a counterpart with the opposite amount |                              101 |                              101 | pass   |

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

| Category                          |  All years |       2025 |       2026 | Result |
| --------------------------------- | ---------: | ---------: | ---------: | ------ |
| Auto & Transport:Auto Insurance   |  -4,002.00 |  -1,948.80 |  -2,053.20 | pass   |
| Auto & Transport:Auto Payment     |  -9,896.88 |  -4,948.44 |  -4,948.44 | pass   |
| Auto & Transport:Gas & Fuel       |  -5,151.03 |  -2,615.79 |  -2,535.24 | pass   |
| Auto & Transport:Service & Parts  |  -2,397.99 |  -1,895.10 |    -502.89 | pass   |
| Bills & Utilities:Internet        |  -1,859.76 |    -899.88 |    -959.88 | pass   |
| Bills & Utilities:Mobile Phone    |  -2,870.50 |  -1,451.36 |  -1,419.14 | pass   |
| Bills & Utilities:Utilities       |  -6,676.81 |  -3,293.86 |  -3,382.95 | pass   |
| Clothing                          |     -20.00 |        n/c |        n/c | pass   |
| Education:Books & Supplies        |    -240.96 |    -118.41 |    -122.55 | pass   |
| Entertainment:Movies & DVDs       |    -895.09 |    -337.99 |    -557.10 | pass   |
| Food & Dining:Alcohol & Bars      |    -113.68 |     -54.04 |     -59.64 | pass   |
| Food & Dining:Coffee Shops        |  -1,529.41 |    -747.83 |    -781.58 | pass   |
| Food & Dining:Groceries           | -21,911.59 | -11,173.15 | -10,614.99 | pass   |
| Food & Dining:Restaurants         |  -5,647.72 |  -2,549.89 |  -3,097.83 | pass   |
| Gifts & Donations:Charity         |  -1,100.00 |    -550.00 |    -550.00 | pass   |
| Gifts & Donations:Gift            |    -566.48 |    -265.03 |    -301.45 | pass   |
| Health & Fitness:Dentist          |  -1,656.84 |    -776.94 |    -879.90 | pass   |
| Health & Fitness:Doctor           |    -465.00 |    -330.00 |    -135.00 | pass   |
| Health & Fitness:Gym              |  -1,536.00 |    -768.00 |    -768.00 | pass   |
| Health & Fitness:Health Insurance | -10,920.00 |  -5,460.00 |  -5,460.00 | pass   |
| Health & Fitness:Pharmacy         |    -518.64 |    -281.25 |    -237.39 | pass   |
| Home:Furnishings                  |     -97.96 |     -28.94 |     -69.02 | pass   |
| Home:Home Improvement             |  -4,607.71 |    -395.30 |  -4,212.41 | pass   |
| Home:Home Insurance               |  -3,306.00 |  -1,518.00 |  -1,788.00 | pass   |
| Home:Home Services                |  -1,890.00 |    -945.00 |    -945.00 | pass   |
| Home:Home Supplies                |  -2,583.19 |  -1,332.24 |  -1,250.95 | pass   |
| Home:Mortgage:Interest            | -36,988.88 | -17,792.88 | -19,196.00 | pass   |
| Household                         |     -30.00 |        n/c |        n/c | pass   |
| Interest Exp                      |      -4.17 |      -4.17 |        n/c | pass   |
| Interest Inc                      |   2,480.45 |     707.06 |   1,773.39 | pass   |
| Kids:Allowance                    |    -480.00 |    -240.00 |    -240.00 | pass   |
| Kids:Babysitter & Daycare         | -16,345.00 |  -8,060.00 |  -8,285.00 | pass   |
| Kids:Kids Activities              |  -2,456.81 |  -1,254.86 |  -1,201.95 | pass   |
| Kids:Toys                         |    -438.50 |    -198.97 |    -239.53 | pass   |
| Net Salary Spouse                 | 117,581.88 |  56,615.00 |  60,966.88 | pass   |
| Personal Care                     |    -481.76 |    -221.32 |    -260.44 | pass   |
| Personal Care:Hair                |    -794.79 |    -436.33 |    -358.46 | pass   |
| Salary                            | 192,955.32 |  94,014.77 |  96,440.55 | pass   |
| Shopping:Books                    |    -329.88 |    -188.28 |    -141.60 | pass   |
| Shopping:Clothing                 |  -2,990.12 |  -1,305.12 |  -1,685.00 | pass   |
| Tax:Fed                           | -20,470.43 | -10,193.27 | -10,277.16 | pass   |
| Tax:Property Tax                  |  -9,712.50 |  -4,537.50 |  -5,175.00 | pass   |
| Tax:State                         |  -7,830.97 |  -3,872.41 |  -3,958.56 | pass   |
| Travel:Air Travel                 |  -2,387.17 |  -1,125.99 |  -1,261.18 | pass   |
| Travel:Hotel                      |  -2,684.88 |  -1,393.16 |  -1,291.72 | pass   |
| Travel:Rental Car & Taxi          |    -813.98 |    -395.24 |    -418.74 | pass   |
| Travel:Vacation                   |  -1,028.99 |    -496.44 |    -532.55 | pass   |

### Yearly totals

Income is the sum of Salary, Net Salary Spouse and Interest Inc. Spending is
the sum of the negative category totals, so it includes the paycheck
withholding and health plan deductions. Net change is the change in each
account's balance over the year (cash for investment accounts). Spending
includes the mortgage interest and escrow.

| Check                          | 2025 expected | 2025 export | 2026 expected | 2026 export | Result |
| ------------------------------ | ------------: | ----------: | ------------: | ----------: | ------ |
| Income                         |    151,336.83 |  151,336.83 |    159,180.82 |  159,180.82 | pass   |
| Spending                       |    -96,401.18 |  -96,401.18 |   -102,155.44 | -102,155.44 | pass   |
| Brokerage net change           |      7,801.77 |    7,801.77 |     -2,289.64 |   -2,289.64 | pass   |
| Brokerage 2 net change         |         11.67 |       11.67 |         22.47 |       22.47 | pass   |
| Checking net change            |      9,192.82 |    9,192.82 |     10,318.34 |   10,318.34 | pass   |
| Hearthstone Lending net change |      3,065.32 |    3,065.32 |      3,558.40 |    3,558.40 | pass   |
| House net change               |          0.00 |        0.00 |     10,000.00 |   10,000.00 | pass   |
| IRA net change                 |        329.08 |      329.08 |         -5.33 |       -5.33 | pass   |
| Savings net change             |     24,400.62 |   24,400.62 |     41,330.84 |   41,330.84 | pass   |
| Visa net change                |       -304.71 |     -304.71 |       -392.90 |     -392.90 | pass   |

### Mortgage

The expected payments are amortized from the loan's terms as the export holds
them (original balance, rate, payment and opening date), not from the test
file's contents. Each export figure is the Checking split's line or the loan
account's register balance after the payment.

| Date       | Principal | Export principal | Interest | Export interest | Balance after | Export balance | Result |
| ---------- | --------: | ---------------: | -------: | --------------: | ------------: | -------------: | ------ |
| 2025-02-01 |    271.20 |           271.20 | 1,625.00 |        1,625.00 |   -299,728.80 |    -299,728.80 | pass   |
| 2025-03-01 |    272.67 |           272.67 | 1,623.53 |        1,623.53 |   -299,456.13 |    -299,456.13 | pass   |
| 2025-04-01 |    274.15 |           274.15 | 1,622.05 |        1,622.05 |   -299,181.98 |    -299,181.98 | pass   |
| 2025-05-01 |    275.63 |           275.63 | 1,620.57 |        1,620.57 |   -298,906.35 |    -298,906.35 | pass   |
| 2025-06-01 |    277.12 |           277.12 | 1,619.08 |        1,619.08 |   -298,629.23 |    -298,629.23 | pass   |
| 2025-07-01 |    278.63 |           278.63 | 1,617.57 |        1,617.57 |   -298,350.60 |    -298,350.60 | pass   |
| 2025-08-01 |    280.13 |           280.13 | 1,616.07 |        1,616.07 |   -298,070.47 |    -298,070.47 | pass   |
| 2025-09-01 |    281.65 |           281.65 | 1,614.55 |        1,614.55 |   -297,788.82 |    -297,788.82 | pass   |
| 2025-10-01 |    283.18 |           283.18 | 1,613.02 |        1,613.02 |   -297,505.64 |    -297,505.64 | pass   |
| 2025-11-01 |    284.71 |           284.71 | 1,611.49 |        1,611.49 |   -297,220.93 |    -297,220.93 | pass   |
| 2025-12-01 |    286.25 |           286.25 | 1,609.95 |        1,609.95 |   -296,934.68 |    -296,934.68 | pass   |
| 2026-01-01 |    287.80 |           287.80 | 1,608.40 |        1,608.40 |   -296,646.88 |    -296,646.88 | pass   |
| 2026-02-01 |    289.36 |           289.36 | 1,606.84 |        1,606.84 |   -296,357.52 |    -296,357.52 | pass   |
| 2026-03-01 |    290.93 |           290.93 | 1,605.27 |        1,605.27 |   -296,066.59 |    -296,066.59 | pass   |
| 2026-04-01 |    292.51 |           292.51 | 1,603.69 |        1,603.69 |   -295,774.08 |    -295,774.08 | pass   |
| 2026-05-01 |    294.09 |           294.09 | 1,602.11 |        1,602.11 |   -295,479.99 |    -295,479.99 | pass   |
| 2026-06-01 |    295.68 |           295.68 | 1,600.52 |        1,600.52 |   -295,184.31 |    -295,184.31 | pass   |
| 2026-07-01 |    297.28 |           297.28 | 1,598.92 |        1,598.92 |   -294,887.03 |    -294,887.03 | pass   |
| 2026-08-01 |    298.90 |           298.90 | 1,597.30 |        1,597.30 |   -294,588.13 |    -294,588.13 | pass   |
| 2026-09-01 |    300.51 |           300.51 | 1,595.69 |        1,595.69 |   -294,287.62 |    -294,287.62 | pass   |
| 2026-10-01 |    302.14 |           302.14 | 1,594.06 |        1,594.06 |   -293,985.48 |    -293,985.48 | pass   |
| 2026-11-01 |    303.78 |           303.78 | 1,592.42 |        1,592.42 |   -293,681.70 |    -293,681.70 | pass   |
| 2026-12-01 |    305.42 |           305.42 | 1,590.78 |        1,590.78 |   -293,376.28 |    -293,376.28 | pass   |

| Check                                  |    Expected |      Export | Result |
| -------------------------------------- | ----------: | ----------: | ------ |
| Payments                               |          23 |          23 | pass   |
| Principal paid                         |    6,623.72 |    6,623.72 | pass   |
| Interest 2025 (Home:Mortgage:Interest) |   17,792.88 |   17,792.88 | pass   |
| Interest 2026 (Home:Mortgage:Interest) |   19,196.00 |   19,196.00 | pass   |
| Ending balance = the balance at setup  | -293,376.28 | -293,376.28 | pass   |
| Ending balance Hearthstone Lending     | -293,376.28 | -293,376.28 | pass   |
| Ending balance House                   |  320,000.00 |  320,000.00 | pass   |

The ending balance equals the balance the loan setup recorded for 2026-12-19,
before the payments were added. The generator computes that balance as
Quicken's loan setup does, which matched Quicken to the cent when Quicken set
up the same loan.

### Budget

Each budgeted amount is the one the file stores. Each actual is the month's
total of that category's transactions and split lines, computed from the test
file's contents. One check compares the full set of nonzero budgeted amounts
with the export, and each row below is a check of one month's actual.

| Month   |                    Category | Budget written | Budget export | Actual expected | Actual export | Result |
| ------- | --------------------------: | -------------: | ------------: | --------------: | ------------: | ------ |
| 2025-01 |                      Salary |       5,000.00 |      5,000.00 |        9,340.00 |      9,340.00 | pass   |
| 2025-01 |          Home:Home Supplies |        -150.00 |       -150.00 |          -44.63 |        -44.63 | pass   |
| 2025-01 |         Home:Home Insurance |        -100.00 |       -100.00 |            0.00 |          0.00 | pass   |
| 2025-01 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -206.35 |       -206.35 | pass   |
| 2025-01 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |            0.00 |          0.00 | pass   |
| 2025-02 |                      Salary |       5,000.00 |      5,000.00 |        6,840.00 |      6,840.00 | pass   |
| 2025-02 |          Home:Home Supplies |        -300.00 |       -300.00 |         -201.45 |       -201.45 | pass   |
| 2025-02 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-02 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -170.86 |       -170.86 | pass   |
| 2025-02 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,625.00 |     -1,625.00 | pass   |
| 2025-03 |                      Salary |       5,000.00 |      5,000.00 |        8,213.04 |      8,213.04 | pass   |
| 2025-03 |          Home:Home Supplies |        -150.00 |       -150.00 |          -88.11 |        -88.11 | pass   |
| 2025-03 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-03 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -265.44 |       -265.44 | pass   |
| 2025-03 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,623.53 |     -1,623.53 | pass   |
| 2025-04 |                      Salary |       5,000.00 |      5,000.00 |        6,840.00 |      6,840.00 | pass   |
| 2025-04 |          Home:Home Supplies |        -150.00 |       -150.00 |         -145.87 |       -145.87 | pass   |
| 2025-04 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-04 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -221.69 |       -221.69 | pass   |
| 2025-04 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,622.05 |     -1,622.05 | pass   |
| 2025-05 |                      Salary |       5,000.00 |      5,000.00 |       10,260.00 |     10,260.00 | pass   |
| 2025-05 |          Home:Home Supplies |        -150.00 |       -150.00 |          -85.55 |        -85.55 | pass   |
| 2025-05 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-05 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -246.20 |       -246.20 | pass   |
| 2025-05 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,620.57 |     -1,620.57 | pass   |
| 2025-06 |                      Salary |       5,000.00 |      5,000.00 |        7,892.21 |      7,892.21 | pass   |
| 2025-06 |          Home:Home Supplies |        -150.00 |       -150.00 |          -84.51 |        -84.51 | pass   |
| 2025-06 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-06 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -260.27 |       -260.27 | pass   |
| 2025-06 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,619.08 |     -1,619.08 | pass   |
| 2025-07 |                      Salary |       5,000.00 |      5,000.00 |        6,840.00 |      6,840.00 | pass   |
| 2025-07 |          Home:Home Supplies |        -150.00 |       -150.00 |         -122.01 |       -122.01 | pass   |
| 2025-07 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-07 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -206.41 |       -206.41 | pass   |
| 2025-07 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,617.57 |     -1,617.57 | pass   |
| 2025-08 |                      Salary |       5,000.00 |      5,000.00 |        6,840.00 |      6,840.00 | pass   |
| 2025-08 |          Home:Home Supplies |        -150.00 |       -150.00 |          -60.25 |        -60.25 | pass   |
| 2025-08 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-08 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -218.32 |       -218.32 | pass   |
| 2025-08 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,616.07 |     -1,616.07 | pass   |
| 2025-09 |                      Salary |       5,000.00 |      5,000.00 |        8,218.34 |      8,218.34 | pass   |
| 2025-09 |          Home:Home Supplies |        -150.00 |       -150.00 |         -125.20 |       -125.20 | pass   |
| 2025-09 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-09 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -176.22 |       -176.22 | pass   |
| 2025-09 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,614.55 |     -1,614.55 | pass   |
| 2025-10 |                      Salary |       5,000.00 |      5,000.00 |       10,260.00 |     10,260.00 | pass   |
| 2025-10 |          Home:Home Supplies |        -150.00 |       -150.00 |          -50.97 |        -50.97 | pass   |
| 2025-10 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-10 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -271.29 |       -271.29 | pass   |
| 2025-10 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,613.02 |     -1,613.02 | pass   |
| 2025-11 |                      Salary |       5,000.00 |      5,000.00 |        6,840.00 |      6,840.00 | pass   |
| 2025-11 |          Home:Home Supplies |        -150.00 |       -150.00 |         -208.02 |       -208.02 | pass   |
| 2025-11 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-11 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -165.23 |       -165.23 | pass   |
| 2025-11 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,611.49 |     -1,611.49 | pass   |
| 2025-12 |                      Salary |       5,000.00 |      5,000.00 |        8,131.18 |      8,131.18 | pass   |
| 2025-12 |          Home:Home Supplies |        -150.00 |       -150.00 |         -115.67 |       -115.67 | pass   |
| 2025-12 |         Home:Home Insurance |        -100.00 |       -100.00 |         -138.00 |       -138.00 | pass   |
| 2025-12 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -207.51 |       -207.51 | pass   |
| 2025-12 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,609.95 |     -1,609.95 | pass   |
| 2026-01 |                      Salary |       5,000.00 |      5,000.00 |        7,080.00 |      7,080.00 | pass   |
| 2026-01 |          Home:Home Supplies |        -150.00 |       -150.00 |         -146.02 |       -146.02 | pass   |
| 2026-01 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-01 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -214.60 |       -214.60 | pass   |
| 2026-01 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,608.40 |     -1,608.40 | pass   |
| 2026-02 |                      Salary |       5,000.00 |      5,000.00 |        7,080.00 |      7,080.00 | pass   |
| 2026-02 |          Home:Home Supplies |        -150.00 |       -150.00 |         -109.07 |       -109.07 | pass   |
| 2026-02 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-02 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -184.01 |       -184.01 | pass   |
| 2026-02 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,606.84 |     -1,606.84 | pass   |
| 2026-03 |                      Salary |       5,000.00 |      5,000.00 |        8,349.97 |      8,349.97 | pass   |
| 2026-03 |          Home:Home Supplies |        -150.00 |       -150.00 |          -96.18 |        -96.18 | pass   |
| 2026-03 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-03 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -171.08 |       -171.08 | pass   |
| 2026-03 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,605.27 |     -1,605.27 | pass   |
| 2026-04 |                      Salary |       5,000.00 |      5,000.00 |        7,080.00 |      7,080.00 | pass   |
| 2026-04 |          Home:Home Supplies |        -150.00 |       -150.00 |         -123.89 |       -123.89 | pass   |
| 2026-04 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-04 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -149.24 |       -149.24 | pass   |
| 2026-04 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,603.69 |     -1,603.69 | pass   |
| 2026-05 |                      Salary |       5,000.00 |      5,000.00 |       10,620.00 |     10,620.00 | pass   |
| 2026-05 |          Home:Home Supplies |        -150.00 |       -150.00 |         -114.00 |       -114.00 | pass   |
| 2026-05 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-05 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -286.92 |       -286.92 | pass   |
| 2026-05 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,602.11 |     -1,602.11 | pass   |
| 2026-06 |                      Salary |       5,000.00 |      5,000.00 |        8,096.24 |      8,096.24 | pass   |
| 2026-06 |          Home:Home Supplies |        -150.00 |       -150.00 |          -91.22 |        -91.22 | pass   |
| 2026-06 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-06 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -175.64 |       -175.64 | pass   |
| 2026-06 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,600.52 |     -1,600.52 | pass   |
| 2026-07 |                      Salary |       5,000.00 |      5,000.00 |        7,080.00 |      7,080.00 | pass   |
| 2026-07 |          Home:Home Supplies |        -150.00 |       -150.00 |          -68.49 |        -68.49 | pass   |
| 2026-07 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-07 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -237.21 |       -237.21 | pass   |
| 2026-07 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,598.92 |     -1,598.92 | pass   |
| 2026-08 |                      Salary |       5,000.00 |      5,000.00 |        7,080.00 |      7,080.00 | pass   |
| 2026-08 |          Home:Home Supplies |        -150.00 |       -150.00 |          -84.99 |        -84.99 | pass   |
| 2026-08 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-08 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -207.48 |       -207.48 | pass   |
| 2026-08 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,597.30 |     -1,597.30 | pass   |
| 2026-09 |                      Salary |       5,000.00 |      5,000.00 |        8,389.23 |      8,389.23 | pass   |
| 2026-09 |          Home:Home Supplies |        -150.00 |       -150.00 |         -172.54 |       -172.54 | pass   |
| 2026-09 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-09 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -263.19 |       -263.19 | pass   |
| 2026-09 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,595.69 |     -1,595.69 | pass   |
| 2026-10 |                      Salary |       5,000.00 |      5,000.00 |       10,620.00 |     10,620.00 | pass   |
| 2026-10 |          Home:Home Supplies |        -150.00 |       -150.00 |          -80.58 |        -80.58 | pass   |
| 2026-10 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-10 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -235.04 |       -235.04 | pass   |
| 2026-10 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,594.06 |     -1,594.06 | pass   |
| 2026-11 |                      Salary |       5,000.00 |      5,000.00 |        7,080.00 |      7,080.00 | pass   |
| 2026-11 |          Home:Home Supplies |        -150.00 |       -150.00 |          -58.90 |        -58.90 | pass   |
| 2026-11 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-11 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -149.00 |       -149.00 | pass   |
| 2026-11 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,592.42 |     -1,592.42 | pass   |
| 2026-12 |                      Salary |       5,000.00 |      5,000.00 |        7,885.11 |      7,885.11 | pass   |
| 2026-12 |          Home:Home Supplies |        -150.00 |       -150.00 |         -105.07 |       -105.07 | pass   |
| 2026-12 |         Home:Home Insurance |        -100.00 |       -100.00 |         -149.00 |       -149.00 | pass   |
| 2026-12 | Auto & Transport:Gas & Fuel |        -200.00 |       -200.00 |         -261.83 |       -261.83 | pass   |
| 2026-12 |      Home:Mortgage:Interest |      -1,600.00 |     -1,600.00 |       -1,590.78 |     -1,590.78 | pass   |

### Investments

| Account     | Actions (expected and export)                                | Result |
| ----------- | ------------------------------------------------------------ | ------ |
| Brokerage   | Bought 3, Div 8, IntInc 22, Removed 1, Sold 2, XIn 1, XOut 1 | pass   |
| Brokerage 2 | Added 1, BoughtX 1, Div 6, SoldX 1, StkSplit 1               | pass   |
| IRA         | Bought 24, CGLong 2, ContribX 52, ReinvDiv 8                 | pass   |

The share move from Brokerage to Brokerage 2 appears as Removed in one and
Added in the other. Every IRA contribution comes from a paycheck split line,
and its tax year is the paycheck's year.

| Contribution tax year | Expected rows | Export rows | Result |
| --------------------- | ------------: | ----------: | ------ |
| 2025                  |            26 |          26 | pass   |
| 2026                  |            26 |          26 | pass   |

| Account     | Security | Expected shares | Export shares | Result |
| ----------- | -------- | --------------: | ------------: | ------ |
| Brokerage   | CLWROB   |              70 |            70 | pass   |
| Brokerage   | PCIBND   |             150 |           150 | pass   |
| Brokerage 2 | NBMSEM   |              30 |            30 | pass   |
| Brokerage 2 | PCIBND   |              50 |            50 | pass   |
| IRA         | JRTMKT   |             260 |           260 | pass   |

### Open lots

All 37 lots pass at acquisition (shares, date and basis), and all 4
disposals (two sales, a sale of a specific lot and the share move) pass by
their basis of record. Open shares and basis per account and security:

| Account     | Security | Expected shares | Export shares | Expected open basis | Export open basis | Result |
| ----------- | -------- | --------------: | ------------: | ------------------: | ----------------: | ------ |
| Brokerage   | CLWROB   |              70 |            70 |            1,810.72 |          1,810.72 | pass   |
| Brokerage   | PCIBND   |             150 |           150 |            1,493.21 |          1,493.21 | pass   |
| Brokerage 2 | NBMSEM   |              30 |            30 |              934.80 |            934.80 | pass   |
| Brokerage 2 | PCIBND   |              50 |            50 |              497.74 |            497.74 | pass   |
| IRA         | JRTMKT   |             260 |           260 |           11,053.29 |         11,053.29 | pass   |

### Quicken

The file was opened in Quicken, and a second copy was checked with Validate
file. The validated copy exports with the same accounts, categories, rows
and budget lines, apart from two transfers between Brokerage and Savings,
whose category now names the other account. Their amounts and links are
unchanged.

Quicken's ending balances match the export in every account. Investment
accounts show cash plus holdings at the latest price.

| Account             |      Export |
| ------------------- | ----------: |
| Checking            |   26,637.71 |
| Savings             |   75,931.46 |
| Visa                |     -697.61 |
| Brokerage           |    9,015.75 |
| Brokerage 2         |    1,466.98 |
| IRA                 |   11,919.75 |
| House               |  320,000.00 |
| Hearthstone Lending | -293,376.28 |

Quicken also showed the Visa's 5,000.00 credit limit and the IRA as a
traditional IRA. Both copies keep every report record unchanged, and the
validated copy's export passes all 384 checks.

First open showed no message, and neither did opening the file a second time.
Validate file reported no errors. On first open, Quicken created six
reminders of its own. Validate reported correcting the paycheck reminder, and
its only warning was a security price dated more than 10 days in the future.

## Saved reports

The test file holds eleven saved report definitions. They were exported with
the rest of the file and reproduced from the export with
`scripts/reproduce_qdb_report.py`. Every output row (labels, amounts and
counts) was then compared with values computed independently from the test
file's known contents. All 13 checks pass, covering 796 output rows. In
Brokerage transactions 2025, the check covers each entry's cash, the net cash
of each day, the total and the closing balance row.

Itemized Categories and Itemized Payees keep no interval for a custom range,
so they total over 2025. Their default of excluding internal transfers drops
transfers among Checking, Savings and Visa. Spending by Category with every
account selected has no transfer rows.

| Report                            | Type                        | Filters and settings                                                                                                                      | Rows | Headline total                                                                                                                                                   | Status       |
| --------------------------------- | --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---: | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------ |
| Net worth                         | Net Worth (1)               | All accounts, 2025-01-01 to 2026-12-31, by year                                                                                           |    3 | 150,897.76 at 2026-12-31 (83,150.67 at 2025-12-31), holdings at their latest price                                                                               | matches      |
| Balances by month 2026            | Account Balances (2)        | All accounts except Savings, 2026, by month                                                                                               |   91 | Checking 26,637.71, Visa -697.61, IRA 11,919.75, House 320,000.00, Hearthstone Lending -293,376.28 at 2026-12-31                                                 | matches      |
| Food shopping detail 2026         | Transactions (4)            | Food & Dining:Groceries only, 2026                                                                                                        |   86 | -10,614.99 over 86 entries                                                                                                                                       | matches      |
| Visa detail 2026                  | Transactions (4)            | Visa only, 2026                                                                                                                           |  201 | -392.90, the 2026 Visa net change                                                                                                                                | matches      |
| Categories by month 2025          | Itemized Categories (7)     | Checking, Savings and Visa selected, 2025                                                                                                 |   51 | Net 35,615.28 over 760 entries                                                                                                                                   | matches      |
| Itemized payees 2025              | Itemized Payees (47)        | Checking, Savings and Visa selected, 2025                                                                                                 |   54 | Net 35,615.28 over 760 entries                                                                                                                                   | matches      |
| Checking cash flow 2026           | Cash Flow, table (29)       | Checking only, 2026, by month, all subcategories hidden, self-transfers excluded                                                          |  200 | Inflows 165,370.01, outflows 155,051.67, card payments 7,510.64, transfers to Savings 43,700.00, paycheck lines to the IRA 5,522.40, mortgage principal 3,558.40 | matches      |
| Spending by category 2025         | Spending by Category (32)   | All categories except Home:Mortgage, 2025                                                                                                 |   44 | Spending 97,219.25 over 650 entries                                                                                                                              | matches      |
| Checking expenses, last 12 months | Expense Summary, graph (14) | Checking only, all categories except Tax:Property Tax, the 12 months to the export date (2026-12-22), all transfers excluded, no subtotal |   37 | Spending 89,448.42 over 457 entries                                                                                                                              | matches      |
| Capital gains                     | Capital Gains (11)          | Brokerage, Brokerage 2 and IRA, 2025-01-01 to 2026-12-31                                                                                  |    3 | Realized gain 59.52: two short-term lots (one sold by specific lot) and one long-term lot after a 2-for-1 split                                                  | matches      |
| Brokerage transactions 2025       | Investment Transactions (9) | Brokerage only, 2025                                                                                                                      |   26 | Cash 7,801.77 over 21 entries, equal to the 2025-12-31 cash balance                                                                                              | cash matches |

The report totals agree with the export checks above:

- Checking cash flow 2026 nets to 10,318.34. That is the 2026 Checking net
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
  tags. Its only scheduled transaction is the loan reminder, which
  was not checked.
  The six reminders Quicken created on first open are only in the opened
  copy, not in the exported file.
- The budget's actuals are checked per category and month, not against a
  reproduced budget report.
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
- Reports are reproduced by the exporter's own reproduction code. The report
  checks test consistency between that code and the expected values. They do
  not test how Quicken renders the same reports.

### Planned coverage

The test data generator is complete for the household above. These gaps are
added only when an exporter feature needs them checked:

- Tags and fractional shares.
- A budget report reproduced and compared with the budget actuals.
- A completed reconciliation.
- Scheduled transactions beyond Quicken's own reminders, and a check of them.
- An extra principal payment and an escrow change on the mortgage.
- Investment Transactions report Shares and Amount Invested, and Quicken-rendered
  samples for short sales, return of capital, stock splits and most transfer
  and reinvest actions.
