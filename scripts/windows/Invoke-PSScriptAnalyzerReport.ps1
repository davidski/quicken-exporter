$ErrorActionPreference = 'Stop'
Import-Module PSScriptAnalyzer -RequiredVersion 1.24.0

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$findings = @(
    foreach ($path in @('QdfExport', 'scripts/windows')) {
        Invoke-ScriptAnalyzer -Path (Join-Path $repoRoot $path) -Recurse
    }
)

if ($findings.Count -eq 0) {
    Write-Output 'PSScriptAnalyzer: no findings.'
} else {
    Write-Output "PSScriptAnalyzer report: $($findings.Count) finding(s)."
    $findings |
        Sort-Object ScriptName, Line |
        Format-Table RuleName, Severity, ScriptName, Line, Column, Message -AutoSize -Wrap
}
