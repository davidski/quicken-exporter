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
