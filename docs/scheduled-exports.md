# Scheduled exports and updates

Run the export on a schedule and keep the installed bundle current.

## Schedule recurring exports

Copy the sample config from the release bundle
(`QdfExport\scripts\windows\QdfScheduledExport.config.psd1.example`) or source
checkout (`scripts\windows\QdfScheduledExport.config.psd1.example`) and set
its absolute paths. The commands below assume the bundle is under `C:\Tools`.
To publish attachments beside the database too, add
`ExportAttachments = $true`. Each run copies new or changed files and deletes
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

## Lenient exports

By default a row that refers to an unknown security fails the whole run. To
record such rows in `export_issues` and skip them instead, add
`Lenient = $true` to the config (see [lenient mode](export-options.md#lenient-mode)).
A degraded run is still published to the destination as normal. The run log
gets a warning and ends with `Succeeded with warnings (degraded export)`, and
the script exits with code 3, so a monitor can report a warning rather than a
success or a failure. Any other nonzero code is still a failure (exit code 1).
Without `Lenient`, the exit code is 0 or 1 as before.

## Update to a new release

Each [release](https://github.com/davidski/quicken-exporter/releases) includes
the bundle (`qdf-export-bundle.zip`) and its SHA-256 file. From the installed
bundle, run `Install-QdfRelease.ps1` with a tag from the release page, such as
`v0.2.0`:

```powershell
$version = Read-Host 'Release tag'
& 'C:\Tools\QdfExport\scripts\windows\Install-QdfRelease.ps1' `
  -Version $version `
  -BundleRoot 'C:\Tools' `
  -TaskName 'Daily QDF SQLite Export'
```

The installer verifies the hash, refuses to update during an export, replaces the current
bundle with the selected version, and writes its tag to `QdfExport\VERSION` so
you can identify the installed release. To go back, install an earlier tag.
Keep the config outside the bundle.

To run the latest pre-release code from `main`, use `-Version dev`. Pre-release
versions may be unstable.
