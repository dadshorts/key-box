# Key Box in an ordinary account (no administrator rights) whose name has a space and an accent,
# with Python installed "just for me", so it sits inside that person's own folder.
# Only for a throwaway machine: it makes a Windows account.
$ErrorActionPreference = "Stop"
$name = "Zo" + [char]0xEB + " Stranger"
$word = "Aa1!" + [guid]::NewGuid().ToString("N")
$secret = ConvertTo-SecureString $word -AsPlainText -Force
New-LocalUser $name -Password $secret | Out-Null
Add-LocalGroupMember -SID S-1-5-32-545 -Member $name
$login = New-Object System.Management.Automation.PSCredential($name, $secret)

$share = "C:\stranger-share"
New-Item -ItemType Directory $share | Out-Null
Copy-Item -Recurse $PSScriptRoot\..\.. "$share\keybox-main"
$ProgressPreference = "SilentlyContinue"
# python.org's own build, from its nuget package: its setup program can't run for an account that isn't signed in
Invoke-WebRequest https://www.nuget.org/api/v2/package/python/3.15.3 -OutFile "$share\python.zip" -UseBasicParsing
Expand-Archive "$share\python.zip" "$share\python"
icacls $share /grant "*S-1-5-32-545:(OI)(CI)M" /T /Q | Out-Null

@'
$ErrorActionPreference = "Continue"
Start-Transcript C:\stranger-share\said.txt | Out-Null
"I am $(whoami), home $HOME, local $env:LOCALAPPDATA"
"administrator: " + ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("Administrators")
$env:Path = "C:\Windows\System32;C:\Windows;C:\Windows\System32\WindowsPowerShell\v1.0"
$python = "$env:LOCALAPPDATA\Programs\Python\Python315"
New-Item -ItemType Directory $python -Force | Out-Null
Copy-Item C:\stranger-share\python\tools\* $python -Recurse
$env:Path = "$python;$env:Path"
"python: " + (Get-Command python).Source
Set-Location C:\stranger-share\keybox-main
powershell -ExecutionPolicy Bypass -File install.ps1 | Out-Host
"INSTALL EXIT $LASTEXITCODE"
$env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + $env:Path
keybox --version | Out-Host
keybox list 2>&1 | Out-Host
"LIST EXIT $LASTEXITCODE"
keybox check --install 2>&1 | Out-Host
Stop-Transcript | Out-Null
Set-Content C:\stranger-share\done.txt yes
'@ | Set-Content "$share\as-them.ps1" -Encoding UTF8

Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File $share\as-them.ps1" -Credential $login -LoadUserProfile -WorkingDirectory $share
$until = (Get-Date).AddMinutes(6)
while ((Get-Date) -lt $until -and -not (Test-Path "$share\done.txt")) { Start-Sleep 2 }
if (-not (Test-Path "$share\done.txt")) {
    Write-Host "  WRONG it never finished. What is still open:"
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "stranger-share|KeyBox" } | ForEach-Object { Write-Host "        | $($_.CommandLine)" }
}
$said = Get-Content "$share\said.txt" -Raw -Encoding UTF8
$said
$wrong = 0
foreach ($want in "administrator: False", "DONE. Key Box", "INSTALL EXIT 0", "keybox 1.", "LIST EXIT 4") {
    if ($said.Contains($want)) { Write-Host "  ok    $want" } else { Write-Host "  WRONG missing: $want"; $wrong++ }
}
exit $wrong
