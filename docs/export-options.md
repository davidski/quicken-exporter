# Export options

These options work with both `Export-QdfFinancial` from the release bundle and
the `scripts\windows\Export-QdfFinancial.ps1` wrapper in a source checkout.

> [!WARNING]
> Each export replaces any existing database at the `-OutputSqlite` path.

## Protected files

For a password-protected QDF, use `-PromptForPassword` or pass
`-DatafilePassword` as a `SecureString`. The password goes to the helper
through standard input, not the command line.

## Date range

`-StartDate` and `-EndDate` limit the transaction window.

## Keep intermediate files

`-KeepExtraction` preserves the extraction directory the helpers write. To
convert it later, on any platform, see [other export inputs](other-inputs.md).

## Attachments

Attachment metadata is always exported. The files themselves are written only
with `-ExportAttachments`, to a directory beside the database:

```powershell
# Writes output\quicken.sqlite and output\quicken-attachments\<id>_<name>
Export-QdfFinancial `
  -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite .\output\quicken.sqlite -ExportAttachments
```

Without it, the export logs a warning with the number of attachments left out
and decrypts nothing. Exported attachment files are never deleted. If you
delete an attachment in Quicken, remove its file from the export directory
yourself.

## Lenient mode

By default, a row that refers to something missing stops the whole export,
even when only that row is affected. Two cases can be downgraded: an
investment transaction that refers to a security missing from the security
catalog, and a price that does so. Pass `-Lenient` (`--lenient` for
`scripts/export_financial_sqlite.py`; `lenient=True` for
`export_qdb_financial_to_sqlite`) to record each such row in the
[`export_issues`](sqlite-schema.md#export_issues) table and skip it:

```powershell
Export-QdfFinancial `
  -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite .\output\quicken.sqlite -Lenient
```

Balances and other derived tables are built from the rows that were kept, so
totals for the listed accounts are incomplete. A skipped investment row's
register row (the cash leg) stays in `transactions` and in cash balances;
only its security leg is missing, and `export_issues.transaction_id` names
the register row when one is linked. When any row was skipped,
`metadata.export_status` is `degraded` and `export_issue_count` says how many;
otherwise they are `complete` and `0`. Check `export_status` before trusting
totals.

A degraded export still writes the database, then exits with code 3 (the
`Export-QdfFinancial.ps1` script and `scripts/export_financial_sqlite.py`).
`Export-QdfFinancial` in the module warns instead of throwing. Scheduled-task
wrappers can report code 3 as a warning rather than a success or a failure.
Code 1 and any other nonzero code remain failures.

The script prints a `WARNING:` line for each skipped row, up to 20, then
`...and N more issues`; the full list is in `export_issues`.

For a scheduled export, set `Lenient = $true` in the config (see
[scheduled exports](scheduled-exports.md#lenient-exports)).

Structural errors (a truncated extract, unexpected headers, length mismatches,
unknown record layouts) stay fatal in every mode.

### Alternative: Validate and Repair

Quicken's Validate and Repair can remove the corruption in the source file,
but it changes data. In testing it renamed securities generically and dropped
their symbols and price history, cleared some security links, and changed
unrelated historical transactions. Work on a copy of the file, and compare
the result with the original before relying on it. Lenient mode leaves the
source untouched and lists exactly what it skipped.
