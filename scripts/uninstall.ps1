<#
Key Box uninstaller. Works in Windows PowerShell 5.1.

    powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1

Removes the PROGRAM only:
  - the folder %LOCALAPPDATA%\Programs\KeyBox (the private Python folder)
  - its entry on your user PATH
  - your scheduled task "KeyBox Check (your Windows name)"

It NEVER removes your keys. The vault in %LOCALAPPDATA%\KeyBox stays exactly
as it is, and works again as soon as Key Box is installed again.

Options:
  -Yes            do not ask here first. If Key Box set up your AI tools, its
                  own window still asks, so this can't run unattended.
  -InstallRoot P  the folder to remove, if it was installed somewhere else
#>
param(
    [string]$InstallRoot = "",
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$OnWindows = ($env:OS -eq "Windows_NT")
$TaskName = "KeyBox Check (" + $env:USERNAME + ")"
$OldTaskName = "KeyBox Check"  # before 29 Dec 2026: one name for the whole PC

function Say([string]$Text = "") { Write-Host $Text }

function Normalize-PathEntry([string]$Entry) {
    if ($null -eq $Entry) { return "" }
    $text = [Environment]::ExpandEnvironmentVariables($Entry).Trim().Trim('"')
    return $text.TrimEnd('\', '/').ToLowerInvariant()
}

function Remove-PathEntry([string]$Current, [string]$Entry) {
    # Returns the PATH text without $Entry. Everything else stays as it was.
    $want = Normalize-PathEntry $Entry
    $kept = @()
    foreach ($part in ([string]$Current -split ";")) {
        if ((Normalize-PathEntry $part) -ne $want) { $kept += $part }
    }
    return ($kept -join ";")
}

function Remove-FromUserPath($Key, [string[]]$Entries) {
    # $Key is HKCU:\Environment (a stand-in in the tests). PATH is read and
    # written raw, with its own type, so an entry like %USERPROFILE%\bin stays
    # as it is. Says whether anything changed.
    $now = [string]$Key.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    $new = $now
    foreach ($entry in $Entries) { $new = Remove-PathEntry $new $entry }
    if ($new -ceq $now) { return $false }
    $Key.SetValue("Path", $new, $Key.GetValueKind("Path"))
    return $true
}

function Test-LooksLikeVault([string]$Folder) {
    foreach ($name in @("vault.kbx", "meta.json", "guard.idx", "audit.log")) {
        if (Test-Path (Join-Path $Folder $name)) { return $true }
    }
    return $false
}

# Tests load the functions above with:  . ./uninstall.ps1
if ($MyInvocation.InvocationName -eq ".") { return }

if ($InstallRoot -eq "") {
    if ([string]::IsNullOrEmpty($env:LOCALAPPDATA)) {
        Say "STOPPED: LOCALAPPDATA is not set."
        Say "Next: run this in a normal PowerShell window on your Windows PC."
        exit 1
    }
    $InstallRoot = Join-Path (Join-Path $env:LOCALAPPDATA "Programs") "KeyBox"
}
$Venv = Join-Path $InstallRoot "venv"
$BinName = "bin"
if ($OnWindows) { $BinName = "Scripts" }
$VenvBin = Join-Path $Venv $BinName  # was on PATH before 1.3
$Bin = Join-Path $InstallRoot "bin"
$VaultDir = ""
if (-not [string]::IsNullOrEmpty($env:LOCALAPPDATA)) { $VaultDir = Join-Path $env:LOCALAPPDATA "KeyBox" }

Say "Key Box uninstaller"
Say ("This removes the program: " + $InstallRoot)
Say "It does NOT remove your keys. The vault stays where it is:"
Say ("    " + $VaultDir)

# Never delete a folder that holds a vault, whatever it is called.
if ((Test-LooksLikeVault $InstallRoot) -or (($VaultDir -ne "") -and ((Normalize-PathEntry $InstallRoot) -eq (Normalize-PathEntry $VaultDir)))) {
    Say ""
    Say "STOPPED: that folder holds a Key Box vault, and this script never deletes a vault."
    Say "Next: run this again without -InstallRoot."
    exit 1
}

if (-not $Yes) {
    try { $answer = Read-Host "Remove the Key Box program? (y/n)" } catch { $answer = "n" }
    if (-not ([string]$answer).Trim().ToLower().StartsWith("y")) {
        Say "Nothing was changed."
        exit 0
    }
}

Say ""
Say "Step 1: Put your AI tools' settings back"
# Amendment 1: a settings file unchanged since setup comes back byte for byte;
# a changed one loses only Key Box's marked text and entries.
$KeyboxPython = Join-Path $VenvBin "python.exe"
if (-not $OnWindows) { $KeyboxPython = Join-Path $VenvBin "python" }
if (Test-Path $KeyboxPython) {
    $ErrorActionPreference = "Continue"
    Say "    If Key Box set up your AI tools, its window asks first. Choose Yes."
    & $KeyboxPython -I -m keybox setup --undo
    $undone = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($undone -ne 0) {
        # Repair 8: failed or refused. The program is needed to put them back, so keep it.
        Say "    Could NOT put them back, so nothing was removed."
        Say ""
        Say "STOPPED: Key Box is still installed."
        Say "Next: run  keybox setup --undo  yourself in a plain PowerShell window, then run this again."
        exit 1
    }
} else {
    Say "    Skipped: Key Box's Python is already gone."
}

Say ""
Say "Step 2: Remove the daily check"
if ($OnWindows) {
    $ErrorActionPreference = "Continue"
    $null = & schtasks.exe /Query /TN $TaskName 2>$null
    if ($LASTEXITCODE -eq 0) {
        $null = & schtasks.exe /Delete /TN $TaskName /F 2>$null
        if ($LASTEXITCODE -eq 0) { Say ('    Removed the scheduled task "' + $TaskName + '".') }
        else { Say ('    Could NOT remove it. Fix:  schtasks /Delete /TN "' + $TaskName + '" /F') }
    } else {
        Say "    There was none."
    }
    # The old shared name: only when it starts this copy, never another person's.
    $oldTask = (& schtasks.exe /Query /TN $OldTaskName /XML 2>$null) -join "`n"
    if ($oldTask.ToLowerInvariant().Contains(($VenvBin + "\").ToLowerInvariant())) {
        $null = & schtasks.exe /Delete /TN $OldTaskName /F 2>$null
    }
    $ErrorActionPreference = "Stop"
} else {
    Say "    Skipped: not Windows."
}

Say ""
Say "Step 3: Take keybox off your PATH"
if (-not $OnWindows) {
    Say "    Skipped: not Windows."
} else {
    $userKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true)
    try { $changed = Remove-FromUserPath $userKey @($Bin, $VenvBin) } finally { $userKey.Close() }
    if ($changed) {
        # Clearing a name that isn't there changes nothing, but it makes
        # Windows tell open programs that the user's variables changed.
        [Environment]::SetEnvironmentVariable("KEYBOX_PATH_CHANGED", $null, "User")
        Say "    Removed."
    } else {
        Say "    It was not on your PATH."
    }
}

Say ""
Say "Step 4: Remove the program folder"
if (Test-Path $InstallRoot) {
    try {
        Remove-Item -LiteralPath $InstallRoot -Recurse -Force
        Say ("    Removed: " + $InstallRoot)
    } catch {
        Say ("    Could NOT remove all of it: " + $_.Exception.Message)
        Say "    Fix: close every Key Box window, then run this again."
        exit 1
    }
} else {
    Say "    It was already gone."
}

Say ""
Say "DONE. The Key Box program is removed."
Say "Your keys were NOT removed. The vault is still here:"
Say ("    " + $VaultDir)
Say "Two things to know:"
Say "  - Repos with the git guard will stop every commit until Key Box is back,"
Say "    or until you delete the lines between '# >>> keybox guard >>>' and"
Say "    '# <<< keybox guard <<<' in that repo's .git\hooks\pre-commit and commit-msg files."
Say "  - To use your keys again: run install.ps1 again. Nothing else is needed."
Say "Next: nothing. (To install again: powershell -ExecutionPolicy Bypass -File install.ps1)"
exit 0
