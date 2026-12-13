# Quicken exporter

> Create a [SQLite](https://www.sqlite.org/) database from your Quicken Classic
> for Windows data, giving you free (as in speech) access to your data.

I've been a Quicken user for over 30 (!) years and have a truly stupid amount of
data in the program. Getting access to it in a form I can analyze and blend with
other data sources has long been a goal of my recovering data scientist persona.

The exporter implements the record layouts documented in
[Quicken QDF format](https://github.com/davidski/quicken-qdf-format), an
unofficial reference for the QDF data file.

## Features

- Export Quicken QDF data to SQLite on Windows, either from a source checkout
  or the prebuilt release bundle.
- Export data from the deprecated but still functional Quicken Home Inventory
  program to a separate SQLite database.
- Export account subtypes, IRA designations, tax-deferred and single mutual
  fund flags, and credit card limits.
- Export spending and investment transactions, categories, and tags. Native
  QDF exports also include security price history and saved report definitions.
- Export budgets on calendar years or fiscal years (a custom start month), by
  calendar month and Quicken fiscal year.
- Reproduce supported saved reports as TSV, CSV, or XLSX files.

Quicken for Mac is unsupported because it uses encrypted SQLite;
[quicken-mac-mcp](https://github.com/dweekly/quicken-mac-mcp) may help connect
it to AI agents and other tools.

Transaction notes, flags and attachments are exported; follow-up alert dates
aren't, since Quicken keeps them outside the QDF. Detailed loan-payment and
net-paycheck budget calculations aren't fully supported. Paycheck definitions are exported, but
their record layout has been checked on one Quicken build only. Report
reproduction covers selected types; it produces tabular data, not a
Quicken-style display.

## AI disclosure

AI does a lot of the work here, especially the tedious scripts and Windows
particulars. I work with the agents to keep the slop down, review their work,
and validate the results. While these are tools I use myself, YMMV.

## Exporting

Exports read Quicken files without modifying them. Each writes a SQLite
database, replacing any file already at the output path. Quicken's `qdb.dll`
can write to a QDF it only reads, so the QDF export works from a temporary
copy (deleted afterwards; needs free space in `TEMP` the size of the QDF) and
fails if the original changes during the run.

On Windows with Quicken installed, install `uv` (for example,
`winget install --id=astral-sh.uv --exact`). The scripts run through `uv`, which
downloads and manages Python when needed; a separate Python install is not
required. This project targets Windows PowerShell 5.1; PowerShell 7 hasn't been
validated. The .NET Framework 4.x runtime is also required.

Before each QDF extraction, close Quicken and make sure no other process is
using the file. Otherwise, extraction may fail with a password error.

### Quick install from the latest release

Download `qdf-export-bundle.zip` from the
[latest release](https://github.com/davidski/quicken-exporter/releases/latest),
extract it to a stable location, and import the module:

```powershell
Expand-Archive -LiteralPath .\qdf-export-bundle.zip -DestinationPath C:\Tools
Import-Module 'C:\Tools\QdfExport\QdfExport.psd1'
Export-QdfFinancial -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite 'C:\path\to\quicken.sqlite'
```

The bundle includes four precompiled x86 helpers. Run them only if you trust
the code and release process. The accompanying SHA-256 detects download
mismatches; it does not prove the helpers match the published source.

### QDF on Windows from a source checkout

From the repository root, run the PowerShell wrapper:

```powershell
.\scripts\windows\Export-QdfFinancial.ps1 `
  -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite .\output\quicken.sqlite
```

This reads `C:\path\to\QData.QDF` and writes `output\quicken.sqlite`.

The wrapper compiles the C# helpers from `scripts/windows` on demand. This
workflow requires the .NET Framework compiler (`csc.exe`).

For a protected QDF, use `-PromptForPassword` or pass `-DatafilePassword` as a
`SecureString`; the password goes to the helper through standard input, not the
command line. `-KeepExtraction` preserves intermediates; `-StartDate` and
`-EndDate` limit the transaction window.

Attachment metadata is always exported. The files themselves are written only
with `-ExportAttachments`, to a directory beside the database:

```powershell
# Writes output\quicken.sqlite and output\quicken-attachments\<id>_<name>
.\scripts\windows\Export-QdfFinancial.ps1 `
  -QdfPath 'C:\path\to\QData.QDF' `
  -OutputSqlite .\output\quicken.sqlite -ExportAttachments
```

Without it, the export logs a warning with the number of attachments left out
and decrypts nothing. Attachment files are never deleted, including stale ones
whose attachment Quicken no longer has.

## Additional workflows

### Materialize an existing Windows extraction

After extracting a QDF on Windows, convert the complete extraction directory
to SQLite on another Python-supported platform:

```sh
uv run --script scripts/export_financial_sqlite.py \
  qdb-financial-extract output/quicken.sqlite --format qdb
```

[docs/extraction-files.md](docs/extraction-files.md) lists every file in the
directory and which ones are required.

### QHI/Home Inventory

Export a QHI file to SQLite:

```sh
uv run --script scripts/export_qhi_sqlite.py \
  "/path/to/your/QHI.IDB" "/path/to/home_inventory.sqlite"
```

[docs/qhi-sqlite-schema.md](docs/qhi-sqlite-schema.md) describes the output.

### Schedule recurring exports

Copy the sample config from the release bundle
(`QdfExport\scripts\windows\QdfScheduledExport.config.psd1.example`) or source
checkout (`scripts\windows\QdfScheduledExport.config.psd1.example`) and set
its absolute paths. The commands below assume the bundle is under `C:\Tools`.
To publish attachments beside the database too, add
`ExportAttachments = $true`; each run copies new or changed files and deletes
none.

For a protected QDF, sign in as the Windows user that will run the task and
create its encrypted password file before registration:

```powershell
New-Item -ItemType Directory -Force 'C:\ProgramData\QdfExport' | Out-Null
$password = Read-Host 'QDF password' -AsSecureString
$password | ConvertFrom-SecureString |
  Set-Content 'C:\ProgramData\QdfExport\qdf-password.dpapi'
```

Set `DatafilePasswordSecretPath` in the copied config to this file. Never store
the plaintext password in the config.

```powershell
DatafilePasswordSecretPath = 'C:\ProgramData\QdfExport\qdf-password.dpapi'
```

Then register and test the task:

```powershell
$configPath = 'C:\path\QdfScheduledExport.config.psd1'
Import-Module 'C:\Tools\QdfExport\QdfExport.psd1'
Register-QdfScheduledExport -ConfigPath $configPath -At '02:00'
Start-ScheduledTask -TaskName 'Daily QDF SQLite Export'
Get-ScheduledTaskInfo -TaskName 'Daily QDF SQLite Export'
```

For network shares, use a UNC destination. The task builds the database locally,
then copies and verifies it before replacing the destination.

### Update to a new release

Each [release](https://github.com/davidski/quicken-exporter/releases) includes
the bundle (`qdf-export-bundle.zip`) and its SHA-256 file. From the installed
bundle, run `Install-QdfRelease.ps1` with a tag from the release page, such as
`v0.1.0`:

```powershell
$version = Read-Host 'Release tag'
& 'C:\Tools\QdfExport\scripts\windows\Install-QdfRelease.ps1' `
  -Version $version `
  -BundleRoot 'C:\Tools' `
  -TaskName 'Daily QDF SQLite Export'
```

It verifies the hash, refuses to update during an export, replaces the current
bundle with the selected version, and writes its tag to `QdfExport\VERSION` so
you can identify the installed release. To go back, install an earlier tag.
Keep the config outside the bundle.

To run the latest code from `main`, use `-Version dev`. Every push to `main`
rebuilds the [`dev` prerelease](https://github.com/davidski/quicken-exporter/releases/tag/dev),
and `VERSION` records the installed build as `dev-<commit>`. It is untested
beyond CI, so go back to a tagged release for normal use.

### Reproduce a saved report

After importing the module, reproduce a supported report from an existing
export:

```powershell
Import-Module 'C:\Tools\QdfExport\QdfExport.psd1'
Get-QdfReport -Database C:\Exports\quicken.sqlite
Reproduce-QdfReport `
  -Database C:\Exports\quicken.sqlite `
  -Output C:\Exports\report.tsv `
  -Report 'Grocery expenses'
```

Reports can be exported as CSV, TSV, or XLSX. Outside the bundle, run the
script directly; uv installs its `openpyxl` dependency on first run:

```sh
uv run scripts/reproduce_qdb_report.py quicken.sqlite --list
uv run scripts/reproduce_qdb_report.py quicken.sqlite report.xlsx \
  --report 'Grocery expenses' --format xlsx
```

## Using the database with chat agents

See [docs/sqlite-schema.md](docs/sqlite-schema.md) for the financial schema and
[docs/qhi-sqlite-schema.md](docs/qhi-sqlite-schema.md) for Home Inventory.
The financial schema evolves as new Quicken data and useful queries are
supported, so table and column details can change between exporter versions.

The [`quicken-sqlite-query` skill](skills/quicken-sqlite-query/SKILL.md) gives
chat agents a read-only workflow for schema and provenance checks, transaction
and investment queries, balances, budgets, and register/download distinctions.
Keep the skill updated to give agents current guidance. For direct SQL queries,
read the skill first, then inspect the extract's `metadata.schema_version` and
actual table definitions instead of assuming a remembered schema still applies.

Install the query skill globally with the [Skills CLI](https://skills.sh/docs/cli):

```sh
npx skills add davidski/quicken-exporter --skill quicken-sqlite-query --global
```

Update or remove it later with `npx skills update --global` or
`npx skills remove --global quicken-sqlite-query`.

## Development

Install the locked development tools, then lint, check formatting, and test:

```sh
uv sync --group dev
uv run --group dev ruff check .
uv run --group dev ruff format --check .
uv run --group dev python -m pytest
```

Tests use synthetic fixtures; no Quicken data is needed.

Maintainers can find the release process in [docs/releasing.md](docs/releasing.md).

## Contact

Use [issues](https://github.com/davidski/quicken-exporter/issues) for questions,
bugs, and feature requests so others can benefit. Email
[code@deadheaven.com](mailto:code@deadheaven.com) about private or sensitive
matters; don't post that information in an issue.

## License and boundaries

This project helps licensed Quicken users access their own data. It does not
modify QDF files, redistribute Quicken software, or bypass licensing or access
controls. Quicken is a trademark of Quicken Inc.; this project is not affiliated
with or endorsed by Quicken Inc. See [LICENSE](LICENSE).
