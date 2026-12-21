# Export scope

The export is an opinionated analytical export, not a full copy of a Quicken
file. It covers financial history, current exposure and future obligations.
This page lists data that we deliberately leave out. A missing table or
column for one of these is a design decision, not a gap.

## What the export leaves out

- **Memorized transactions and renaming rules.** Memorized payees and the
  rules that categorize or rename payees describe data entry, not finances.
- **Reconciliation statements.** The current statement and statement history
  are left out. `transactions.cleared` carries each transaction's
  reconciliation status.
- **Payee addresses.** The mailing address on a check (the QIF `A` lines) and
  the address book are contact details, not finances.
- **Tax treatments and Tax Planner.** Quicken's tax treatment settings and Tax
  Planner data are left out. Factual retirement account types and tax-line
  labels are exported.
- **Multicurrency.** Every amount is treated as the home currency. The export
  never converts amounts or adds them up across currencies.
- **Bond and asset-mix details.** Asset-mix percentages, maturity and call
  dates, coupon frequency and credit rating are left out. The `securities`
  table in [the SQLite schema](sqlite-schema.md#securities) lists the security
  fields that are exported.
- **Report folders.** The folders that saved reports are filed under in the
  Reports menu are left out. Saved reports and their settings are exported.
- **Other features.** Savings goals, financial planners, online banking
  connection settings, and business and rental features are left out.

If you need one of these, [open an issue](https://github.com/davidski/quicken-exporter/issues).
