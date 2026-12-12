[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)] [ValidateNotNullOrEmpty()] [string]$Database,
    [Parameter(Mandatory = $true)] [ValidateNotNullOrEmpty()] [string]$Output,
    [string]$Report = 'Grocery expenses',
    [ValidateSet('tsv', 'csv', 'xlsx')] [string]$Format = 'tsv',
    [string]$UvPath = 'uv'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $Database -PathType Leaf)) {
    throw "SQLite export not found: $Database"
}
if (-not (Get-Command $UvPath -ErrorAction SilentlyContinue)) {
    throw "uv executable not found: $UvPath"
}

$scriptPath = Join-Path $PSScriptRoot '..\reproduce_qdb_report.py'
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    throw "report reproduction script not found: $scriptPath"
}

# XLSX needs openpyxl; keep the pin in step with the xlsx extra in pyproject.toml.
$withArgs = if ($Format -eq 'xlsx') { @('--with', 'openpyxl==3.1.5') } else { @() }
& $UvPath run --quiet @withArgs --script $scriptPath $Database $Output --report $Report --format $Format
if ($LASTEXITCODE -ne 0) {
    throw "Report reproduction failed"
}
