# Reproduce a saved report

You can rerun a Quicken saved report against the exported database and write
the result as TSV, CSV or XLSX.

## Supported report types

- Net Worth, Account Balances, Transaction, Current Budget, and Spending by
  Category.
- Itemized Categories, Itemized Payees, and Itemized Tags.
- Cash Flow (graph), Income and Expense by Category, and Banking Summary.
- Capital Gains, Investment Transactions, and Investment Performance.

## Limitations

- Investment Transactions: the opening and closing balance rows use the
  export's cash and market value, which can differ from Quicken's. Employee
  stock option actions and Reminder rows are left out.
- Investment Performance can differ from Quicken by a few cents.

## From PowerShell

`Get-QdfReport` lists the saved reports in an export. `Export-QdfReport` runs
one:

```powershell
Import-Module 'C:\Tools\QdfExport\QdfExport.psd1'
Get-QdfReport -Database C:\Exports\quicken.sqlite
Export-QdfReport `
  -Database C:\Exports\quicken.sqlite `
  -Output C:\Exports\report.tsv `
  -Report 'Grocery expenses'
```

## From Python

You can also run the Python script directly, on any platform. Add `--as-saved`
to match a report Quicken opens with "View the report as I saved it":
categories created after the report was saved are then left out.

```sh
uv run --script scripts/reproduce_qdb_report.py quicken.sqlite --list
uv run --script scripts/reproduce_qdb_report.py quicken.sqlite report.xlsx \
  --report 'Grocery expenses' --format xlsx
```
