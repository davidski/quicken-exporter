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

## Recover unknown investment securities

The exporter normally stops if an investment transaction refers to a
security missing from the catalog. For a **diagnostic export**, choose a
new output path and pass `-RecoverUnknownSecurities` to the manual Windows
command or `--recover-unknown-securities` to `scripts/export_financial_sqlite.py`.
The Python API accepts `recover_unknown_securities=True`.

Each missing positive reference gets one placeholder across all accounts.
The transaction keeps its date, action, shares, execution price and amounts.
Zero still means no security. Other validation errors still stop the export.

> [!WARNING]
> If recovery was needed, the command warns and the database records
> `unresolved_security_refs` in `metadata`. The exporter omits **all**
> investment account and position balance periods for each affected
> account, including cash and otherwise known holdings. Portfolio totals
> are incomplete. Do not use this database for valuation or performance.

### Exception report

Run this query privately in SQLite with JSON support. It returns one row
per affected transaction, using the stored references to identify placeholders.

```sql
SELECT s.qdb_security_ref, a.name AS account_name, i.transaction_date,
       i.transaction_type, i.shares, i.price, i.investment_amount, i.transaction_amount
FROM metadata AS m, json_each(m.value) AS ref
JOIN securities AS s ON s.qdb_security_ref = ref.value
JOIN investment_transactions AS i ON i.security_id = s.id
JOIN accounts AS a ON a.id = i.account_id
WHERE m.key = 'unresolved_security_refs'
ORDER BY s.qdb_security_ref, a.id, i.transaction_date, i.id;
```

Reconcile the transactions against independent records. Run a new strict
export after resolving the references. Keep the diagnostic database private.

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
