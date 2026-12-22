[CmdletBinding()]
param(
    [string]$OutputPath = '.\output\qdf-export-bundle.zip',
    [string]$CompilerPath
)

$ErrorActionPreference = 'Stop'

function Resolve-QdfOutputPath {
    param(
        [Parameter(Mandatory = $true)] [string]$Path
    )

    # Resolve relative paths against PowerShell's current location. .NET's
    # Path.GetFullPath uses the process working directory, which can differ
    # from the location shown by the PowerShell prompt.
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Resolve-QdfExportRoot {
    $candidate = (Resolve-Path -LiteralPath $PSScriptRoot).Path
    while ($null -ne $candidate) {
        $portableScript = Join-Path $candidate 'scripts\export_financial_sqlite.py'
        $sourceDirectory = Join-Path $candidate 'src\qdf_tools'
        if ((Test-Path -LiteralPath $portableScript -PathType Leaf) -and
            (Test-Path -LiteralPath $sourceDirectory -PathType Container)) {
            return $candidate
        }
        $parent = [IO.Directory]::GetParent($candidate)
        if ($null -eq $parent) { break }
        $candidate = $parent.FullName
    }
    throw "Could not locate the QDF export root from: $PSScriptRoot"
}

$exportRoot = Resolve-QdfExportRoot
$destination = Resolve-QdfOutputPath $OutputPath
$destinationDirectory = [IO.Path]::GetDirectoryName($destination)
$stagingRoot = Join-Path ([IO.Path]::GetTempPath()) ('qdf-export-bundle-' + [guid]::NewGuid().ToString('N'))
$moduleRoot = Join-Path $stagingRoot 'QdfExport'
$compiledDirectory = Join-Path $moduleRoot 'bin'

function Resolve-QdfCSharpCompiler {
    $frameworkRoot = Join-Path $env:WINDIR 'Microsoft.NET\Framework'
    $compiler = Get-ChildItem -LiteralPath $frameworkRoot -Directory -Filter 'v*' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^v\d' } |
        Sort-Object { [version]$_.Name.Substring(1) } -Descending |
        ForEach-Object {
            $candidate = Join-Path $_.FullName 'csc.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $candidate }
        } |
        Select-Object -First 1
    if ($null -eq $compiler) {
        throw "32-bit .NET Framework C# compiler not found under: $frameworkRoot"
    }
    return (Resolve-Path -LiteralPath $compiler).Path
}

# The archive is a self-contained PowerShell module directory. Keep the
# internal scripts/src layout because the wrapper resolves both paths relative
# to the module root.
$bundleFiles = @(
    @{ Source = 'LICENSE'; Target = 'LICENSE' },
    @{ Source = 'QdfExport\QdfExport.psd1'; Target = 'QdfExport.psd1' },
    @{ Source = 'QdfExport\QdfExport.psm1'; Target = 'QdfExport.psm1' },
    @{ Source = 'scripts\export_financial_sqlite.py'; Target = 'scripts\export_financial_sqlite.py' },
    @{ Source = 'scripts\export_qhi_sqlite.py'; Target = 'scripts\export_qhi_sqlite.py' },
    @{ Source = 'scripts\export_qdb_budgets.py'; Target = 'scripts\export_qdb_budgets.py' },
    @{ Source = 'scripts\reproduce_qdb_report.py'; Target = 'scripts\reproduce_qdb_report.py' },
    @{ Source = 'scripts\windows\Export-QdfFinancial.ps1'; Target = 'scripts\windows\Export-QdfFinancial.ps1' },
    @{ Source = 'scripts\windows\Export-QdfReport.ps1'; Target = 'scripts\windows\Export-QdfReport.ps1' },
    @{ Source = 'scripts\windows\Install-QdfRelease.ps1'; Target = 'scripts\windows\Install-QdfRelease.ps1' },
    @{ Source = 'scripts\windows\Invoke-QdfScheduledExport.ps1'; Target = 'scripts\windows\Invoke-QdfScheduledExport.ps1' },
    @{ Source = 'scripts\windows\Register-QdfScheduledExport.ps1'; Target = 'scripts\windows\Register-QdfScheduledExport.ps1' },
    @{ Source = 'scripts\windows\QdfScheduledExport.config.psd1.example'; Target = 'scripts\windows\QdfScheduledExport.config.psd1.example' },
    @{ Source = 'demos\README.md'; Target = 'demos\README.md' },
    @{ Source = 'demos\dashboard.html'; Target = 'demos\dashboard.html' },
    @{ Source = 'demos\wrapped.html'; Target = 'demos\wrapped.html' },
    @{ Source = 'demos\register.html'; Target = 'demos\register.html' },
    @{ Source = 'demos\lots.html'; Target = 'demos\lots.html' },
    @{ Source = 'demos\vendor\sql-wasm-inline.js'; Target = 'demos\vendor\sql-wasm-inline.js' },
    @{ Source = 'demos\vendor\sql.js-LICENSE.txt'; Target = 'demos\vendor\sql.js-LICENSE.txt' },
    @{ Source = 'demos\vendor\fonts\bricolage-grotesque-latin-500-normal.woff2'; Target = 'demos\vendor\fonts\bricolage-grotesque-latin-500-normal.woff2' },
    @{ Source = 'demos\vendor\fonts\bricolage-grotesque-latin-700-normal.woff2'; Target = 'demos\vendor\fonts\bricolage-grotesque-latin-700-normal.woff2' },
    @{ Source = 'demos\vendor\fonts\instrument-sans-latin-400-normal.woff2'; Target = 'demos\vendor\fonts\instrument-sans-latin-400-normal.woff2' },
    @{ Source = 'demos\vendor\fonts\instrument-sans-latin-500-normal.woff2'; Target = 'demos\vendor\fonts\instrument-sans-latin-500-normal.woff2' },
    @{ Source = 'demos\vendor\fonts\instrument-sans-latin-600-normal.woff2'; Target = 'demos\vendor\fonts\instrument-sans-latin-600-normal.woff2' },
    @{ Source = 'demos\vendor\fonts\bricolagegrotesque-OFL.txt'; Target = 'demos\vendor\fonts\bricolagegrotesque-OFL.txt' },
    @{ Source = 'demos\vendor\fonts\instrumentsans-OFL.txt'; Target = 'demos\vendor\fonts\instrumentsans-OFL.txt' }
)
# Every Python module of the package, so a new module cannot be left out.
$bundleFiles += Get-ChildItem -LiteralPath (Join-Path $exportRoot 'src\qdf_tools') -Filter '*.py' -File |
    ForEach-Object { @{ Source = "src\qdf_tools\$($_.Name)"; Target = "src\qdf_tools\$($_.Name)" } }

function Build-Extractor {
    param(
        [Parameter(Mandatory = $true)] [string]$Source,
        [Parameter(Mandatory = $true)] [string]$Output,
        [Parameter(Mandatory = $true)] [string]$Description
    )

    $passwordSource = Join-Path $exportRoot 'scripts\windows\QdbPassword.cs'
    $qaccessGlobalSource = Join-Path $exportRoot 'scripts\windows\QaccessDatabaseGlobal.cs'
    $assemblyInfo = Join-Path $exportRoot 'scripts\windows\QdfExportAssemblyInfo.cs'
    & $CompilerPath /nologo /platform:x86 /target:exe /out:$Output $Source $passwordSource $qaccessGlobalSource $assemblyInfo
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to compile the $Description"
    }
}

try {
    if ([string]::IsNullOrWhiteSpace($CompilerPath)) {
        $CompilerPath = Resolve-QdfCSharpCompiler
    }
    if (-not (Test-Path -LiteralPath $CompilerPath -PathType Leaf)) {
        throw "32-bit .NET Framework C# compiler not found: $CompilerPath"
    }
    $assemblyInfo = Join-Path $exportRoot 'scripts\windows\QdfExportAssemblyInfo.cs'
    if (-not (Test-Path -LiteralPath $assemblyInfo -PathType Leaf)) {
        throw "assembly metadata source not found: $assemblyInfo"
    }

    New-Item -ItemType Directory -Force -Path $destinationDirectory | Out-Null
    New-Item -ItemType Directory -Force -Path $moduleRoot | Out-Null
    New-Item -ItemType Directory -Force -Path $compiledDirectory | Out-Null

    $sourceDirectory = Join-Path $exportRoot 'scripts\windows'
    Build-Extractor -Source (Join-Path $sourceDirectory 'Extract-QdbFinancial.cs') `
        -Output (Join-Path $compiledDirectory 'Extract-QdbFinancial.exe') -Description 'qdb financial extractor'
    Build-Extractor -Source (Join-Path $sourceDirectory 'Extract-QdbAccountMap.cs') `
        -Output (Join-Path $compiledDirectory 'Extract-QdbAccountMap.exe') -Description 'qdb account-index extractor'
    Build-Extractor -Source (Join-Path $sourceDirectory 'Extract-QdbReports.cs') `
        -Output (Join-Path $compiledDirectory 'Extract-QdbReports.exe') -Description 'qdb saved-report extractor'
    Build-Extractor -Source (Join-Path $sourceDirectory 'Extract-QdbVariableType.cs') `
        -Output (Join-Path $compiledDirectory 'Extract-QdbVariableType.exe') -Description 'qdb variable-type extractor'

    foreach ($file in $bundleFiles) {
        $source = Join-Path $exportRoot $file.Source
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            throw "Bundle source file not found: $source"
        }
        $target = Join-Path $moduleRoot $file.Target
        New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($target)) | Out-Null
        Copy-Item -LiteralPath $source -Destination $target -Force
    }

    @'
QDF export PowerShell module

The QdfExport directory is a self-contained PowerShell 5.1 module directory.
Import it from the extracted bundle with:

    Import-Module .\QdfExport\QdfExport.psd1

Then run:

    Export-QdfFinancial -QdfPath C:\path\input.QDF `
        -OutputSqlite C:\path\quicken.sqlite `
        -QuickenDirectory 'C:\Program Files (x86)\Quicken' `
        -UvPath C:\Tools\uv\uv.exe

The four x86 C# qdb.dll helpers are precompiled in QdfExport\bin. The target
machine does not need csc.exe. The exporter requires Windows PowerShell 5.1,
.NET Framework 4.x, and uv; the native extraction boundary additionally
assumes the matching x86 Quicken DLL set. The Python materializer remains
source-based and is run through uv run --script; it is included under
QdfExport\scripts and QdfExport\src.

To explore an export, open QdfExport\demos\dashboard.html,
QdfExport\demos\wrapped.html or QdfExport\demos\register.html in a browser
and choose the SQLite file. Keep the vendor folder beside the pages. Updates replace the whole folder.

The standalone Home Inventory exporter is also included as
QdfExport\scripts\export_qhi_sqlite.py and reads QHI.IDB without Quicken DLLs.

For scheduled exports, copy
QdfExport\scripts\windows\QdfScheduledExport.config.psd1.example, edit it,
and run Register-QdfScheduledExport from the imported module.

To reproduce a saved report from an existing SQLite export, list the report
names with Get-QdfReport -Database C:\path\quicken.sqlite, then run
Export-QdfReport -Database C:\path\quicken.sqlite -Output C:\path\report.tsv
-Report '<name>' [-Format tsv|csv|xlsx]. This is a separate read-only post-processing
operation and does not open or modify the QDF. CSV output starts with a UTF-8
byte-order mark for Excel. XLSX output has one sheet named after the report,
with numbers and transaction dates as real Excel values.
'@ | Set-Content -LiteralPath (Join-Path $stagingRoot 'README.txt') -Encoding UTF8

    if (Test-Path -LiteralPath $destination) {
        Remove-Item -LiteralPath $destination -Force
    }
    Compress-Archive -Path (Join-Path $stagingRoot '*') -DestinationPath $destination -CompressionLevel Optimal -Force
    Write-Output "wrote precompiled QDF export module bundle: $destination"
}
finally {
    if (Test-Path -LiteralPath $stagingRoot) {
        Remove-Item -LiteralPath $stagingRoot -Recurse -Force
    }
}
