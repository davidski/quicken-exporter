<#
.SYNOPSIS
Installs a released QdfExport bundle, keeping the previous one for rollback.

.EXAMPLE
.\Install-QdfRelease.ps1 -Version v0.1.0

.EXAMPLE
.\Install-QdfRelease.ps1 -Version dev
Installs the latest build of main. VERSION records it as dev-<commit>.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^(v\d+\.\d+\.\d+|dev)$')]
    [string]$Version,

    [string]$BundleRoot = 'C:\scripts\qdf-export-bundle',
    [string]$TaskName = 'Daily QDF SQLite Export',
    [string]$BaseUrl = 'https://github.com/davidski/quicken-exporter/releases/download'
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol =
    [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$BundleRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BundleRoot).TrimEnd('\')
$current = Join-Path $BundleRoot 'QdfExport'
$staging = "$BundleRoot.staging"

# A running export locks the helper executables and would mix old and new files.
function Assert-ExportIdle {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task) { Write-Warning "No scheduled task '$TaskName'; pass -TaskName to check yours is idle." }
    $busy = Get-CimInstance Win32_Process |
        Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like "*$current\*" }
    if (($task -and $task.State -eq 'Running') -or $busy) {
        throw 'An export is running; retry when it has finished.'
    }
}

if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
New-Item -ItemType Directory -Force -Path $staging, $BundleRoot | Out-Null
try {
    $zip = Join-Path $staging 'qdf-export-bundle.zip'
    $web = New-Object Net.WebClient
    $web.DownloadFile("$BaseUrl/$Version/qdf-export-bundle.zip", $zip)
    $web.DownloadFile("$BaseUrl/$Version/qdf-export-bundle.zip.sha256", "$zip.sha256")
    $expected = ((Get-Content -LiteralPath "$zip.sha256" -Raw) -split '\s+')[0]
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) {
        throw "SHA-256 mismatch for $Version; nothing was changed."
    }
    $installed = $Version
    if ($Version -eq 'dev') {
        $web.DownloadFile("$BaseUrl/dev/qdf-export-bundle.commit", "$zip.commit")
        $installed = 'dev-' + (Get-Content -LiteralPath "$zip.commit" -Raw).Trim().Substring(0, 7)
    }

    Expand-Archive -LiteralPath $zip -DestinationPath $staging
    $new = Join-Path $staging 'QdfExport'
    if (-not (Test-Path -LiteralPath (Join-Path $new 'QdfExport.psd1'))) {
        throw 'The archive does not contain a QdfExport module; nothing was changed.'
    }
    Set-Content -LiteralPath (Join-Path $new 'VERSION') -Value $installed -Encoding Ascii

    Assert-ExportIdle
    $backup = $null
    if (Test-Path -LiteralPath $current) {
        $old = 'unknown'
        $versionFile = Join-Path $current 'VERSION'
        if (Test-Path -LiteralPath $versionFile) { $old = (Get-Content -LiteralPath $versionFile -Raw).Trim() }
        $name = 'rollback-qdf-export-{0}-{1:yyyyMMdd-HHmmss-fff}' -f $old, (Get-Date)
        $backup = Join-Path (Split-Path -Parent $BundleRoot) $name
        New-Item -ItemType Directory -Path $backup | Out-Null
        # Directory.Move is a same-volume rename: it moves everything or nothing.
        [IO.Directory]::Move($current, (Join-Path $backup 'QdfExport'))
    }
    try {
        [IO.Directory]::Move($new, $current)
    }
    catch {
        if ($backup) { [IO.Directory]::Move((Join-Path $backup 'QdfExport'), $current) }
        throw
    }
    Copy-Item -LiteralPath (Join-Path $staging 'README.txt') -Destination $BundleRoot -Force
    Write-Output "Installed $installed to $current"
    if ($backup) { Write-Output "Previous bundle: $backup" }
}
finally {
    Remove-Item -LiteralPath $staging -Recurse -Force
}
