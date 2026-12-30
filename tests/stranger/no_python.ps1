# A PC with no Python: does the installer say so, and does it work after doing what it says?
# Only for a throwaway machine: it hides every Python that is on it.
$ErrorActionPreference = "Stop"
$wrong = 0
function Check([string]$What, [bool]$Ok) {
    if ($Ok) { Write-Host "  ok    $What" } else { Write-Host "  WRONG $What"; $script:wrong++ }
}
if (Test-Path "$env:LOCALAPPDATA\KeyBox") { throw "Key Box is already on this PC. This test is for a throwaway machine." }

# A clean PC's PATH, and no launcher left behind by the Pythons this machine came with.
Get-Item C:\Windows\py.exe, C:\Windows\pyw.exe -ErrorAction SilentlyContinue | Rename-Item -NewName { $_.Name + ".off" }
Remove-Item HKLM:\SOFTWARE\Python, HKCU:\SOFTWARE\Python, HKLM:\SOFTWARE\WOW6432Node\Python -Recurse -ErrorAction SilentlyContinue
$env:Path = "C:\Windows\System32;C:\Windows;C:\Windows\System32\WindowsPowerShell\v1.0;$env:LOCALAPPDATA\Microsoft\WindowsApps"

$said = (powershell -ExecutionPolicy Bypass -File install.ps1 | Out-String)
$said
Check "with no Python it stops and gives the link" (($LASTEXITCODE -eq 1) -and $said.Contains("python.org/downloads"))
Check "nothing was installed" (-not (Test-Path "$env:LOCALAPPDATA\Programs\KeyBox"))

Write-Host "`nNow python.org's own download, the install manager, and nothing else."
$ProgressPreference = "SilentlyContinue"
Invoke-WebRequest https://www.python.org/ftp/python/pymanager/python-manager-26.5.msix -OutFile "$env:RUNNER_TEMP\pymanager.msix" -UseBasicParsing
Add-AppxPackage "$env:RUNNER_TEMP\pymanager.msix"
$clock = [Diagnostics.Stopwatch]::StartNew()
$said = (powershell -ExecutionPolicy Bypass -File install.ps1 | Out-String)
$said
Check ("the installer finished ({0:0} s)" -f $clock.Elapsed.TotalSeconds) (($LASTEXITCODE -eq 0) -and $said.Contains("DONE. Key Box"))
$version = (& "$env:LOCALAPPDATA\Programs\KeyBox\bin\keybox.cmd" --version | Out-String)
Check "keybox answers: $version" $version.StartsWith("keybox 1.")
exit $wrong
