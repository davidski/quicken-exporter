# Quicken exporter

> Create a [SQLite](https://www.sqlite.org/) database from your Quicken Classic
> for Windows data, giving you free (as in speech) access to your data.

I've been a Quicken user for over 30 (!) years and have a truly stupid amount of
data in the program. Getting access to it in a form I can analyze and blend with
other data sources has long been a goal of my recovering data scientist persona.

Once your data is in SQLite, you can explore it in your browser, write your
own queries, build custom reports, or ask an AI agent questions about your
finances.

![Spending tab of the browser dashboard, showing monthly outflows for an invented household](docs/images/dashboard.png)

*The browser dashboard, showing an invented household's export.*

## Features

The exporter captures the following data from your Quicken QDF file:

- **Transactions** - Spending and investment transactions, splits, categories,
  tags, notes, flags, and attachments.
- **Accounts** - Account subtypes, IRA designations, tax-deferred and single
  mutual fund flags, and credit card limits.
- **Investments** - Security price history, asset classes, security types,
  CUSIP IDs, and lot-to-sale matches. Also includes the average-cost, watch,
  hide, and download-quotes flags. Each investment transaction carries its
  stored cost basis, the acquired date of added shares, and whether a share
  removal is a transfer to another account. With these, realized gains and
  holding periods can be rebuilt lot by lot, including lots moved between
  accounts. Open lots and cost basis are not computed in the export itself.
- **Categories** - Category groups and tax-line assignments, with tax-line
  labels from the `TAX.SCD` file in your Quicken program directory.
- **Budgets** - Calendar-year and fiscal-year budgets, including custom start
  months and the category group each budget line belongs to.
- **Loans** - Lender, original balance and term, rate and payment history,
  the saved payment split, and the linked payment schedule. Current balances
  are not computed.
- **Paychecks** - Saved paycheck definitions.
- **Reports** - Saved report definitions.

Exported saved reports can be rerun to produce TSV, CSV, or XLSX output. This
should work for the following report types:

- Net Worth, Account Balances, Transactions, Budget, and Spending.
- Itemized Categories, Itemized Payees, and Itemized Tags.
- Cash Flow (graph and table) and Expense Summary (graph).
- Capital Gains and Investment Transactions. The opening and closing balance
  rows of Investment Transactions show the export's cash and market value,
  which can differ from Quicken's.

You can also export data from the deprecated (but still working) Quicken
Home Inventory into a standalone SQLite database.

[Validation](docs/validation.md) documents a check of the export against a test data file with known contents.

### Not supported

- Follow-up alert dates (Quicken stores them outside the QDF).
- Detailed loan-payment and net-paycheck budget calculations.
- Quicken for Mac. QMac uses an encrypted SQLite DB.
  [quicken-mac-mcp](https://github.com/dweekly/quicken-mac-mcp) may help connect
  it to AI agents and other tools. I have no affiliation with the Mac MCP project.

## How it works

1. The PowerShell module makes a temporary copy of your QDF. The exporter
   works only on that copy. Quicken's libraries never open your original file.
   Opening the copy can modify it even when you make no edits or save: Quicken
   performs routine housekeeping and can make other changes, including to
   scheduled-transaction links.
2. Small C# helpers load the libraries of your installed Quicken, so Quicken
   itself reads the snapshot, and write its records and streams to an
   extraction directory. That is why the export needs Windows and Quicken,
   and why the helpers are 32-bit, like Quicken.
3. Python decodes those records, following the layouts in the
   [Quicken QDF format](https://github.com/davidski/quicken-qdf-format)
   reference. It writes the decoded records to a SQLite database shaped for
   analysis. This step runs on any platform (see
   [Materialize an existing Windows extraction](#materialize-an-existing-windows-extraction)).

Home Inventory is simpler: a Python script reads the `QHI.IDB` file directly,
on any platform.

See [docs/sqlite-schema.md](docs/sqlite-schema.md) for the financial schema and
[docs/qhi-sqlite-schema.md](docs/qhi-sqlite-schema.md) for Home Inventory.
Table and column details can change between exporter versions.

## Getting started

### Requirements

- A Windows 10 or 11 host with Quicken installed (both include the .NET
  Framework 4.x the helpers need).
- `uv` (for example, `winget install --id=astral-sh.uv --exact`).
- Windows PowerShell 5.1, included with Windows. The scripts have been
  reviewed for PowerShell 7 compatibility but not yet tested on it.

> [!IMPORTANT]
> Close Quicken before each export and make sure no other process is using the
> QDF. Otherwise, extraction can fail with a misleading password error.

### Quick install from the latest release

The bundle includes several precompiled x86 helpers. Run them only if you trust
the code and release process, or build them yourself from a
[source checkout](#running-from-a-source-checkout). The accompanying SHA-256
detects download mismatches. It does not prove the helpers match the published
source.

> [!WARNING]
> Each export replaces any existing database at the `-OutputSqlite` path.

Download the [latest release](https://github.com/davidski/quicken-exporter/releases/latest),
extract it to a stable location, import the module, and run an export:

```powershell
Invoke-WebRequest -OutFile .\qdf-export-bundle.zip `
  -Uri https://github.com/davidski/quicken-exporter/releases/latest/download/qdf-export-bundle.zip
Expand-Archive -LiteralPath .\qdf-export-bundle.zip -DestinationPath C:\Tools
Import-Module 'C:\Tools\QdfExport\QdfExport.psd1'
Export-QdfFinancial -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite 'C:\path\to\quicken.sqlite'
```

You now have a SQLite database containing your Quicken data.
[Explore it in your browser](#browser-dashboard),
[run your own queries](#roll-your-own-queries), or
[connect an AI agent](#using-ai-agents).

To check the download before extracting it, run
`(Get-FileHash .\qdf-export-bundle.zip).Hash` and compare the result with the
hash in `qdf-export-bundle.zip.sha256` on the release page.

### Running from a source checkout

From the repository root, run the PowerShell wrapper:

```powershell
.\scripts\windows\Export-QdfFinancial.ps1 `
  -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite .\output\quicken.sqlite
```

This reads `C:\path\to\QData.QDF` and writes `output\quicken.sqlite`.

The wrapper compiles the C# helpers from `scripts/windows` on demand. This
uses the .NET Framework compiler included with Windows, so no additional installs
are needed.

### Export options

These work with both `Export-QdfFinancial` from the bundle and the
source-checkout wrapper.

For a protected QDF, use `-PromptForPassword` or pass `-DatafilePassword` as a
`SecureString`. The password goes to the helper through standard input, not the
command line. `-KeepExtraction` preserves intermediates, and `-StartDate` and
`-EndDate` limit the transaction window.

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

## Explore your data

### Browser dashboard

Open `demos\dashboard.html` in your installed bundle (for example
`C:\Tools\QdfExport\demos\dashboard.html`) in a browser (shown above).
Choose **Choose SQLite export** and select the SQLite file you created, such
as `output\quicken.sqlite`. All analysis happens only in your browser. The
database is never uploaded or saved by the dashboard. Select the file again
after making a new export to refresh the dashboard. From a source checkout,
open [`demos/dashboard.html`](demos/dashboard.html) instead.

The same folder has `wrapped.html`, a year-in-review deck. To use the pages
on another computer, copy the whole `demos` folder, including `vendor`. See
[`demos/`](demos/README.md) for details.

### Roll your own queries

The export is a plain SQLite file, so any SQLite client works: the `sqlite3`
shell, DB Browser for SQLite, DuckDB, or Python's built-in `sqlite3` module.
Open it read-only (`sqlite3 -readonly quicken.sqlite`) so a stray statement
can't change it. The next export replaces the file anyway.

[docs/sqlite-schema.md](docs/sqlite-schema.md) describes every table and view
and ends with example queries. A few conventions to know before writing your
own:

- Money is stored as exact decimal text (`-42.10`). Sum the `*_cents` columns
  for exact totals, or use the `*_numeric` columns for sorting and comparing.
- A split transaction's categories are in `transaction_splits`, not on the
  transaction itself.
- IDs change between exports, so don't save them. Join on names or the `qdb_*`
  columns instead.
- Check `metadata.schema_version` before reusing an old query. The schema can
  change between exporter versions.

For example, net activity by category for one month, using splits where present
and leaving out transfers:

```sql
SELECT COALESCE(s.category, t.category) AS category,
       SUM(COALESCE(s.amount_cents, t.amount_cents)) / 100.0 AS total
FROM transactions t
LEFT JOIN transaction_splits s ON s.transaction_id = t.id
WHERE t.transaction_date BETWEEN '2026-09-01' AND '2026-09-30'
  AND COALESCE(s.transfer_account, t.transfer_account) IS NULL
GROUP BY 1
ORDER BY total;
```

### Reproduce a saved report

Run a saved report against the exported DB:

```powershell
Import-Module 'C:\Tools\QdfExport\QdfExport.psd1'
Get-QdfReport -Database C:\Exports\quicken.sqlite
Export-QdfReport `
  -Database C:\Exports\quicken.sqlite `
  -Output C:\Exports\report.tsv `
  -Report 'Grocery expenses'
```

You can also run the Python script directly. Add `--as-saved` to match a
report Quicken opens with "View the report as I saved it": categories created
after the report was saved are then left out.

```sh
uv run --script scripts/reproduce_qdb_report.py quicken.sqlite --list
uv run --script scripts/reproduce_qdb_report.py quicken.sqlite report.xlsx \
  --report 'Grocery expenses' --format xlsx
```

### Using AI agents

AI agents may send your financial information to their providers, even when
they open the database read-only. Check what your agent shares before giving
it access to your export.

The [`quicken-sqlite-query` skill](skills/quicken-sqlite-query/SKILL.md) helps
agents query your export read-only.

Install the query skill globally with the [Skills CLI](https://skills.sh/docs/cli):

```sh
npx skills add davidski/quicken-exporter --skill quicken-sqlite-query --global
```

After installing the skill, tell your agent where to find your export.
Try asking a question like this:

> How has my spending on groceries changed over the last five years?

Update or remove it later with `npx skills update --global` or
`npx skills remove --global quicken-sqlite-query`.

## Additional workflows

### Schedule exports and update releases

To run the export as a Windows scheduled task, including for a protected QDF
or a network-share destination, and to update the installed bundle, see
[docs/scheduled-exports.md](docs/scheduled-exports.md).

### Home Inventory

Export a QHI file to SQLite:

```sh
uv run --script scripts/export_qhi_sqlite.py \
  "/path/to/your/QHI.IDB" "/path/to/home_inventory.sqlite"
```

[docs/qhi-sqlite-schema.md](docs/qhi-sqlite-schema.md) describes the output.

### Materialize an existing Windows extraction

Run the Windows export with `-KeepExtraction`. It leaves the extraction in a
`qdb-financial-extract` directory beside the database. You can then convert
that complete directory to SQLite on another Python-supported platform. The
`--tax-schedule` line is optional: copy `TAX.SCD` from the Quicken directory
to fill category tax-line labels.

```sh
uv run --script scripts/export_financial_sqlite.py \
  qdb-financial-extract output/quicken.sqlite --format qdb \
  --tax-schedule path/to/TAX.SCD
```

[docs/extraction-files.md](docs/extraction-files.md) lists every file in the
directory and which ones are required.

### Read an already-decrypted QDF

If you already have a decrypted copy of a QDF, the exporter can read its
records directly, with no Windows host. Pass the original QDF's modification
time so the metadata is accurate. Attachment metadata is always exported; add
`--export-attachments` to copy attachment streams that are present and decrypted
in the input QDF into a directory beside the database. Without it, only the
metadata is exported. Streams that are missing or are not decrypted are skipped
and reported in the command's warning.

```sh
uv run --script scripts/export_financial_sqlite.py \
  --decrypted-qdf path/to/decrypted.QDF output/quicken.sqlite \
  --export-attachments \
  --source-as-of 2026-01-31T18:00:00
```

## AI disclosure

AI does a lot of the work here, especially the tedious scripts and Windows
particulars. I work with the agents to keep the slop down, review their work,
and validate the results. While these are tools I use myself, YMMV. Always
keep backups.

## Contact

Use [issues](https://github.com/davidski/quicken-exporter/issues) for questions,
bugs, and feature requests so others can benefit. Email
[code@deadheaven.com](mailto:code@deadheaven.com) about private or sensitive
matters. Never post your financial information in a public GitHub location!

## License and boundaries

This project helps licensed Quicken users access their own data. It does not
redistribute Quicken software or bypass licensing or access controls. Quicken
is a trademark of Quicken Inc. This project is not affiliated with or endorsed
by Quicken Inc. See [LICENSE](LICENSE).
