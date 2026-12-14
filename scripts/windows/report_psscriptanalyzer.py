import shutil
import subprocess
import sys

powershell = shutil.which("pwsh") or shutil.which("powershell")
if not powershell:
    print("PSScriptAnalyzer skipped: PowerShell is not installed.")
    sys.exit(0)

result = subprocess.run(
    [powershell, "-NoProfile", "-File", "scripts/windows/Invoke-PSScriptAnalyzerReport.ps1"],
    check=False,
)
if result.returncode:
    print("PSScriptAnalyzer failed; report-only hook will not block the commit.", file=sys.stderr)
