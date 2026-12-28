[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$QdfPath,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$OutputSqlite,

    [Security.SecureString]$DatafilePassword,

    [switch]$PromptForPassword,

    [ValidatePattern('^\d{4}-\d{2}-\d{2}$')]
    [string]$StartDate,

    [ValidatePattern('^\d{4}-\d{2}-\d{2}$')]
    [string]$EndDate,

    [switch]$KeepExtraction,

    # Write decrypted transaction attachments to <db-stem>-attachments beside
    # the SQLite file. Attachment metadata is exported either way.
    [switch]$ExportAttachments,

    # Record rows that refer to an unknown security in the export_issues table
    # and skip them instead of failing. A degraded export exits with code 3.
    [switch]$Lenient,

    [string]$QuickenDirectory = 'C:\Program Files (x86)\Quicken',
    [string]$UvPath = 'uv'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Write-QdfProgress {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Message
    )

    # Keep human-readable progress visible in a console and transcript without
    # treating it as the command's pipeline output.
    Write-Information -MessageData $Message -InformationAction Continue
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
if (-not (Test-Path -LiteralPath $QdfPath -PathType Leaf)) {
    throw "QDF file not found: $QdfPath"
}
$qdf = (Resolve-Path -LiteralPath $QdfPath).Path
# qdb.dll needs write access and can rewrite pages of a QDF it only reads, so
# every stage reads a per-run snapshot copy and qdb.dll never opens the source.
# Source metadata comes from the original, read before the copy.
$sourceBefore = Get-Item -LiteralPath $qdf
$sourceAsOf = $sourceBefore.LastWriteTime.ToString(
    'yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture)
# The snapshot is the whole data file: always in TEMP, never kept.
$snapshotDirectory = Join-Path ([IO.Path]::GetTempPath()) (
    'qdf-snapshot-' + [guid]::NewGuid().ToString('N')
)
# Keep the file name: the price-history stage derives the .QPH name from it.
$snapshotQdf = Join-Path $snapshotDirectory ([IO.Path]::GetFileName($qdf))
$sqlite = [IO.Path]::GetFullPath($OutputSqlite)
$sqliteDirectory = [IO.Path]::GetDirectoryName($sqlite)
if ($KeepExtraction) {
    $extractDirectory = [IO.Path]::GetFullPath((Join-Path $sqliteDirectory 'qdb-financial-extract'))
    $extractionLockPath = Join-Path $sqliteDirectory 'qdb-financial-extract.lock'
}
else {
    # Use a per-run directory in TEMP so non-kept runs do not leave
    # intermediary files beside the requested SQLite output.
    $extractDirectory = Join-Path ([IO.Path]::GetTempPath()) (
        'qdb-financial-extract-' + [guid]::NewGuid().ToString('N')
    )
    $extractionLockPath = $null
}
$extractionMarker = Join-Path $extractDirectory '.qdf-export-extraction'
$extractionLock = $null
$ownsExtractionDirectory = $false
$helper = Join-Path $PSScriptRoot 'Extract-QdbFinancial.cs'
$mapHelper = Join-Path $PSScriptRoot 'Extract-QdbAccountMap.cs'
$reportHelper = Join-Path $PSScriptRoot 'Extract-QdbReports.cs'
$variableHelper = Join-Path $PSScriptRoot 'Extract-QdbVariableType.cs'
$passwordHelper = Join-Path $PSScriptRoot 'QdbPassword.cs'
$qaccessGlobalHelper = Join-Path $PSScriptRoot 'QaccessDatabaseGlobal.cs'
$assemblyInfo = Join-Path $PSScriptRoot 'QdfExportAssemblyInfo.cs'
$precompiledDirectory = Join-Path $exportRoot 'bin'
$precompiledHelperExe = Join-Path $precompiledDirectory 'Extract-QdbFinancial.exe'
$precompiledMapHelperExe = Join-Path $precompiledDirectory 'Extract-QdbAccountMap.exe'
$precompiledReportHelperExe = Join-Path $precompiledDirectory 'Extract-QdbReports.exe'
$precompiledVariableHelperExe = Join-Path $precompiledDirectory 'Extract-QdbVariableType.exe'
# A packaged module carries all four helpers. If this is a repository checkout
# or an incomplete bundle, retain the development-time compile-on-run path.
$missingPrecompiledHelpers = @(
    $precompiledHelperExe,
    $precompiledMapHelperExe,
    $precompiledReportHelperExe,
    $precompiledVariableHelperExe
) | ForEach-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Where-Object { -not $_ } | Measure-Object | Select-Object -ExpandProperty Count
$portableScript = Join-Path $exportRoot 'scripts\export_financial_sqlite.py'
$budgetScript = Join-Path $exportRoot 'scripts\export_qdb_budgets.py'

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

function ConvertTo-QdfPasswordPayload {
    param(
        [Parameter(Mandatory = $true)]
        [Security.SecureString]$Password
    )

    $bstr = [IntPtr]::Zero
    $characters = $null
    $utf8 = $null
    try {
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Password)
        $characters = New-Object char[] $Password.Length
        if ($characters.Length -gt 0) {
            [Runtime.InteropServices.Marshal]::Copy($bstr, $characters, 0, $characters.Length)
        }
        $utf8 = [Text.Encoding]::UTF8.GetBytes($characters)
        return [Convert]::ToBase64String($utf8)
    }
    finally {
        if ($null -ne $utf8) { [Array]::Clear($utf8, 0, $utf8.Length) }
        if ($null -ne $characters) { [Array]::Clear($characters, 0, $characters.Length) }
        if ($bstr -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
    }
}

function Invoke-QdfNativeStage {
    param(
        [Parameter(Mandatory = $true)] [string]$Name,
        [Parameter(Mandatory = $true)] [string]$Executable,
        [Parameter(Mandatory = $true)] [object[]]$Arguments,
        [Parameter(Mandatory = $true)] [string]$FailureMessage,
        [Security.SecureString]$DatafilePassword,
        [switch]$AllowPasswordRequired
    )

    Write-QdfProgress "[QDF export] $Name..."
    $started = Get-Date
    $nativeArguments = @($Arguments)
    $passwordPayload = $null
    if ($null -ne $DatafilePassword) {
        $nativeArguments += '--password-stdin'
        $passwordPayload = ConvertTo-QdfPasswordPayload $DatafilePassword
    }
    if ($VerbosePreference -eq 'Continue') {
        if ($null -ne $passwordPayload) {
            $passwordPayload | & $Executable @nativeArguments | ForEach-Object {
                Write-Verbose -Message ([string]$_)
            }
        }
        else {
            & $Executable @nativeArguments | ForEach-Object {
                Write-Verbose -Message ([string]$_)
            }
        }
    }
    else {
        # The native helpers have useful diagnostics, but their default output
        # is a per-record dump. Keep it available through -Verbose without
        # making the normal export log thousands of lines long.
        if ($null -ne $passwordPayload) {
            $passwordPayload | & $Executable @nativeArguments | Out-Null
        }
        else {
            & $Executable @nativeArguments | Out-Null
        }
    }
    $exitCode = $LASTEXITCODE
    if ($exitCode -eq 4 -and $AllowPasswordRequired) { return 4 }
    if ($exitCode -eq 5) { throw "$Name failed: this Quicken build's record layout is not supported (details above)." }
    if ($exitCode -ne 0) { throw $FailureMessage }
    $elapsed = ((Get-Date) - $started).TotalSeconds
    Write-QdfProgress ("[QDF export] {0} complete ({1:0.0}s)" -f $Name, $elapsed)
    return 0
}

if (-not (Test-Path -LiteralPath $QuickenDirectory -PathType Container)) { throw "Quicken directory not found: $QuickenDirectory" }
if (-not (Get-Command $UvPath -ErrorAction SilentlyContinue)) { throw "uv executable not found: $UvPath" }
if (-not (Test-Path -LiteralPath $portableScript -PathType Leaf)) { throw "portable export script not found: $portableScript" }
if (-not (Test-Path -LiteralPath $budgetScript -PathType Leaf)) { throw "budget export script not found: $budgetScript" }

if ($missingPrecompiledHelpers -eq 0) {
    $helperExe = $precompiledHelperExe
    $mapHelperExe = $precompiledMapHelperExe
    $reportHelperExe = $precompiledReportHelperExe
    $variableHelperExe = $precompiledVariableHelperExe
}
else {
    $compiler = Resolve-QdfCSharpCompiler
    if (-not (Test-Path -LiteralPath $compiler)) { throw "C# compiler not found: $compiler" }
    if (-not (Test-Path -LiteralPath $assemblyInfo -PathType Leaf)) {
        throw "assembly metadata source not found: $assemblyInfo"
    }
    $helperExe = Join-Path $extractDirectory 'Extract-QdbFinancial.exe'
    $mapHelperExe = Join-Path $extractDirectory 'Extract-QdbAccountMap.exe'
    $reportHelperExe = Join-Path $extractDirectory 'Extract-QdbReports.exe'
    $variableHelperExe = Join-Path $extractDirectory 'Extract-QdbVariableType.exe'
}

if ($missingPrecompiledHelpers -ne 0) {
    if (-not (Test-Path -LiteralPath $passwordHelper -PathType Leaf)) {
        throw "qdb password bridge source not found: $passwordHelper"
    }
    if (-not (Test-Path -LiteralPath $qaccessGlobalHelper -PathType Leaf)) {
        throw "qaccess database-global resolver source not found: $qaccessGlobalHelper"
    }
}

New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($sqlite)) | Out-Null

try {
    if ($null -ne $extractionLockPath) {
        try {
            $extractionLock = [IO.File]::Open(
                $extractionLockPath,
                [IO.FileMode]::OpenOrCreate,
                [IO.FileAccess]::ReadWrite,
                [IO.FileShare]::None
            )
        }
        catch {
            throw "Another QDF export appears to be using the extraction directory: $extractDirectory"
        }
    }

    # Always start from a fresh bundle. The marker prevents an unrelated
    # directory with the conventional name from being removed accidentally.
    if (Test-Path -LiteralPath $extractDirectory) {
        if (-not (Test-Path -LiteralPath $extractionMarker -PathType Leaf)) {
            throw "Refusing to remove an unrecognized extraction directory: $extractDirectory"
        }
        Remove-Item -LiteralPath $extractDirectory -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $extractDirectory | Out-Null
    Set-Content -LiteralPath $extractionMarker -Value 'QDF export extraction directory' -Encoding ASCII
    $ownsExtractionDirectory = $true

    $overallStarted = Get-Date
    Write-QdfProgress ("[QDF export] Starting: {0} -> {1}" -f $qdf, $sqlite)

    if ($missingPrecompiledHelpers -ne 0) {
        Write-QdfProgress '[QDF export] Preparing native extractors...'
        & $compiler /nologo /platform:x86 /target:exe /out:$helperExe $helper $passwordHelper $qaccessGlobalHelper $assemblyInfo
        if ($LASTEXITCODE -ne 0) { throw "Failed to compile the qdb financial extractor" }
        & $compiler /nologo /platform:x86 /target:exe /out:$mapHelperExe $mapHelper $passwordHelper $qaccessGlobalHelper $assemblyInfo
        if ($LASTEXITCODE -ne 0) { throw "Failed to compile the qdb account-index extractor" }
        & $compiler /nologo /platform:x86 /target:exe /out:$reportHelperExe $reportHelper $passwordHelper $qaccessGlobalHelper $assemblyInfo
        if ($LASTEXITCODE -ne 0) { throw "Failed to compile the qdb saved-report extractor" }
        & $compiler /nologo /platform:x86 /target:exe /out:$variableHelperExe $variableHelper $passwordHelper $qaccessGlobalHelper $assemblyInfo
        if ($LASTEXITCODE -ne 0) { throw "Failed to compile the qdb variable-type extractor" }
        Write-QdfProgress '[QDF export] Native extractors ready'
    }

    # Quicken keeps its open QDF locked for writing, so a read that denies
    # other writers fails exactly while Quicken (or another writer) has it.
    try {
        ([IO.File]::Open($qdf, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)).Dispose()
    }
    catch {
        throw "The QDF is open in another program, usually Quicken. Close it and run the export again: $qdf"
    }

    Write-QdfProgress '[QDF export] Copying the QDF to a temporary snapshot...'
    New-Item -ItemType Directory -Path $snapshotDirectory | Out-Null
    [IO.File]::Copy($qdf, $snapshotQdf)
    # Hash the copy before qdb.dll opens it; the end-of-run check compares the
    # source against it, which also catches a copy torn by a concurrent save.
    $snapshotHash = (Get-FileHash -LiteralPath $snapshotQdf -Algorithm SHA256).Hash

    Push-Location -LiteralPath $QuickenDirectory
    try {
        $financialArguments = @($snapshotQdf, $extractDirectory)
        # The helper reads the attachment streams from this snapshot too.
        if ($ExportAttachments) { $financialArguments += '--attachments' }
        $mapArguments = @($snapshotQdf, (Join-Path $extractDirectory 'qdb-account-map.bin'))
        $reportArguments = @($snapshotQdf, $extractDirectory)
        $financialStatus = Invoke-QdfNativeStage -Name 'Extracting financial records' -Executable $helperExe -Arguments $financialArguments -FailureMessage 'qdb.dll could not open the QDF. It may need a data-file password, or the Quicken DLL build may not match.' -DatafilePassword $DatafilePassword -AllowPasswordRequired
        if ($financialStatus -eq 4) {
            if (-not $PromptForPassword) {
                throw "QDF requires a data-file password. Supply -DatafilePassword (Read-Host 'QDF password' -AsSecureString) or use -PromptForPassword."
            }
            $DatafilePassword = Read-Host -Prompt 'QDF data-file password' -AsSecureString
            Invoke-QdfNativeStage -Name 'Extracting financial records' -Executable $helperExe -Arguments $financialArguments -FailureMessage 'qdb.dll rejected the data-file password or could not open the QDF.' -DatafilePassword $DatafilePassword | Out-Null
        }
        Invoke-QdfNativeStage -Name 'Building account and register indexes' -Executable $mapHelperExe -Arguments $mapArguments -FailureMessage 'qdb.dll account-index extraction failed. Check the data-file password and matching Quicken DLL build.' -DatafilePassword $DatafilePassword | Out-Null
        Invoke-QdfNativeStage -Name 'Extracting saved reports' -Executable $reportHelperExe -Arguments $reportArguments -FailureMessage 'qdb.dll saved-report extraction failed. Check the data-file password and matching Quicken DLL build.' -DatafilePassword $DatafilePassword | Out-Null
        Invoke-QdfNativeStage -Name 'Extracting budget metadata' -Executable $variableHelperExe -Arguments @(
            $snapshotQdf, 144, (Join-Path $extractDirectory 'qdb-type-144.bin')
        ) -FailureMessage 'qdb.dll budget-header extraction failed. Check the data-file password and matching Quicken DLL build.' -DatafilePassword $DatafilePassword | Out-Null
        Invoke-QdfNativeStage -Name 'Extracting budget years' -Executable $variableHelperExe -Arguments @(
            $snapshotQdf, '14b', (Join-Path $extractDirectory 'qdb-type-14b-full.bin')
        ) -FailureMessage 'qdb.dll budget-year extraction failed. Check the data-file password and matching Quicken DLL build.' -DatafilePassword $DatafilePassword | Out-Null
    }
    finally { Pop-Location }

    # Keep the Python stage uv-only.  --script uses the PEP 723 script runner
    # and does not create or depend on a project .venv.  qdb.dll extraction
    # remains the preceding Windows-only C# stage.
    $materializeArguments = @()
    if ($StartDate) { $materializeArguments += @('--start-date', $StartDate) }
    if ($EndDate) { $materializeArguments += @('--end-date', $EndDate) }
    if ($ExportAttachments) { $materializeArguments += '--export-attachments' }
    if ($Lenient) { $materializeArguments += '--lenient' }
    # TAX.SCD maps tax references to labels; without it the labels stay NULL.
    $taxSchedule = Join-Path $QuickenDirectory 'TAX.SCD'
    if (Test-Path -LiteralPath $taxSchedule -PathType Leaf) {
        $materializeArguments += @('--tax-schedule', $taxSchedule)
    }
    Write-QdfProgress '[QDF export] Building SQLite database...'
    $sqliteStarted = Get-Date
    # Native output bypasses Start-Transcript; re-emit warnings so the
    # scheduled export log records them.
    & $UvPath run --quiet --script $portableScript $extractDirectory $sqlite --format qdb --qdf-path $snapshotQdf --source-as-of $sourceAsOf @materializeArguments |
        ForEach-Object {
            $line = [string]$_
            if ($line.StartsWith('WARNING: ')) { Write-Warning $line.Substring(9) }
            else { Write-QdfProgress $line }
        }
    # Exit code 3 is a degraded lenient export: the database is complete but skipped rows.
    $degraded = $Lenient -and $LASTEXITCODE -eq 3
    if ($LASTEXITCODE -ne 0 -and -not $degraded) { throw "SQLite materialization failed" }
    Write-QdfProgress ("[QDF export] SQLite database complete ({0:0.0}s)" -f ((Get-Date) - $sqliteStarted).TotalSeconds)

    Write-QdfProgress '[QDF export] Adding budget data...'
    $budgetStarted = Get-Date
    $budgetArguments = @(
        'run'
        '--quiet'
        '--script'
        $budgetScript
        (Join-Path $extractDirectory 'qdb-type-144.bin')
        (Join-Path $extractDirectory 'qdb-type-14b-full.bin')
        (Join-Path $extractDirectory 'qdb-type-080.bin')
        $extractDirectory
    )
    & $UvPath @budgetArguments
    if ($LASTEXITCODE -ne 0) { throw "Budget export failed" }
    Write-QdfProgress ("[QDF export] Budget data complete ({0:0.0}s)" -f ((Get-Date) - $budgetStarted).TotalSeconds)

    $sourceAfter = Get-Item -LiteralPath $qdf
    if ($sourceAfter.Length -ne $sourceBefore.Length -or
        $sourceAfter.LastWriteTimeUtc -ne $sourceBefore.LastWriteTimeUtc -or
        (Get-FileHash -LiteralPath $qdf -Algorithm SHA256).Hash -ne $snapshotHash) {
        throw "The source QDF changed during the export, so the export may not match it. Close Quicken and rerun: $qdf"
    }

    Write-QdfProgress ("[QDF export] Complete ({0:0.0}s): {1}" -f (((Get-Date) - $overallStarted).TotalSeconds), $sqlite)
}
finally {
    try {
        if (Test-Path -LiteralPath $snapshotDirectory) {
            Remove-Item -LiteralPath $snapshotDirectory -Recurse -Force
        }
    }
    finally {
        try {
            if (-not $KeepExtraction -and $ownsExtractionDirectory -and (Test-Path -LiteralPath $extractDirectory)) {
                Remove-Item -LiteralPath $extractDirectory -Recurse -Force
            }
        }
        finally {
            if ($null -ne $extractionLock) {
                $extractionLock.Dispose()
            }
        }
    }
}
if ($degraded) { exit 3 }
