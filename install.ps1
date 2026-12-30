<#
Key Box installer and upgrader. Works in Windows PowerShell 5.1.

    powershell -ExecutionPolicy Bypass -File install.ps1

What it does, every time you run it (running it again is safe):
  1. finds Python 3.12 or newer
  2. makes Key Box its own private Python folder (a "venv") in
         %LOCALAPPDATA%\Programs\KeyBox\venv
     so its packages can never clash with other Python tools
  3. installs (or upgrades) Key Box into it, and makes the 'keybox' command a
     small keybox.cmd (Windows Smart App Control blocks pip's unsigned keybox.exe)
  4. puts its bin folder on YOUR user PATH (once). Only keybox.cmd is in there,
     so your own 'python' and 'pip' stay the ones you had
  5. points the daily check ("KeyBox Check") and your git guard hooks at it
  6. offers to remove an older copy installed with pip

It never touches your keys. They live in %LOCALAPPDATA%\KeyBox, which is a
different folder, and nothing in this script writes there.

Options:
  -RemoveOld      remove an older pip-installed Key Box without asking
  -KeepOld        keep it without asking
  -Python PATH    use this python.exe instead of looking for one
  -InstallRoot P  install somewhere else (used by the tests)
#>
param(
    [string]$InstallRoot = "",
    [string]$Python = "",
    [switch]$RemoveOld,
    [switch]$KeepOld
)

$ErrorActionPreference = "Stop"
$OnWindows = ($env:OS -eq "Windows_NT")
# Where another Python is started from when -I can't be used (it hides copies
# installed with pip --user). Python loads modules from the folder it starts in,
# so this is one that only Windows can write to, never the temp folder.
$SafeDir = [Environment]::SystemDirectory
if ($SafeDir -eq "") { $SafeDir = "/" }
$script:StepNo = 0

# ---------------------------------------------------------------- helpers ---

function Say([string]$Text = "") { Write-Host $Text }

function Step([string]$Text) {
    $script:StepNo = $script:StepNo + 1
    Say ""
    Say ("Step " + $script:StepNo + ": " + $Text)
}

function Note([string]$Text) { Say ("    " + $Text) }

function Stop-Install([string]$Problem, [string]$Next) {
    Say ""
    Say ("STOPPED: " + $Problem)
    Say ("Next: " + $Next)
    exit 1
}

function Quote-Arg([string]$Arg) {
    if ($Arg -eq "") { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    $Arg = $Arg -replace '(\\*)"', '$1$1\"'
    $Arg = $Arg -replace '(\\+)$', '$1$1'
    return '"' + $Arg + '"'
}

function Invoke-Tool([string]$Exe, [string[]]$Arguments, [string]$WorkDir = "") {
    # Runs a program and hands back its exit code and output. Done this way,
    # not with "& exe 2>&1", because Windows PowerShell 5.1 turns a program's
    # error text into a script error when $ErrorActionPreference is "Stop".
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Exe
    $info.Arguments = (($Arguments | ForEach-Object { Quote-Arg $_ }) -join " ")
    if ($WorkDir -ne "") { $info.WorkingDirectory = $WorkDir }
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    try {
        $process = [System.Diagnostics.Process]::Start($info)
    } catch {
        return (New-Object PSObject -Property @{ Code = -1; Out = ""; Err = [string]$_.Exception.Message })
    }
    $outTask = $process.StandardOutput.ReadToEndAsync()
    $errTask = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    return (New-Object PSObject -Property @{
        Code = $process.ExitCode
        Out  = [string]$outTask.Result
        Err  = [string]$errTask.Result
    })
}

function Explain-Block([string]$Text) {
    # Windows Smart App Control (and other Application Control policies) refuse
    # to start files that came from the internet or that are not signed.
    if ($Text -match "Application Control|blocked this file|blocked by your organization|0x800711C7") {
        Say ""
        Say "Windows Smart App Control blocked a file. That is Windows being careful with"
        Say "files that came from a download. Fix: in this folder, run this, then run the"
        Say "installer again:"
        Say "    Get-ChildItem -Recurse | Unblock-File"
    }
}

function Get-ShimText() {
    # The 'keybox' command. Windows Smart App Control blocks the small
    # keybox.exe that pip writes (it is not signed), but lets the signed
    # python.exe run. So 'keybox' is a one-line .cmd that starts Key Box's own
    # python.exe, found from where the .cmd is (%~dp0, not a variable a program
    # could change).
    # -I: never load code from the folder you happen to be in, or from PYTHONPATH.
    return '@"%~dp0..\venv\Scripts\python.exe" -I -m keybox %*' + "`r`n"
}

function Last-Lines([string]$Text, [int]$Count = 6) {
    $lines = @($Text -split "`r?`n" | Where-Object { $_.Trim() -ne "" })
    if ($lines.Count -le $Count) { return $lines }
    return $lines[($lines.Count - $Count)..($lines.Count - 1)]
}

# --- PATH (pure text functions, so they can be tested) ---

function Normalize-PathEntry([string]$Entry) {
    if ($null -eq $Entry) { return "" }
    $text = [Environment]::ExpandEnvironmentVariables($Entry).Trim().Trim('"')
    return $text.TrimEnd('\', '/').ToLowerInvariant()
}

function Test-PathHasEntry([string]$Current, [string]$Entry) {
    $want = Normalize-PathEntry $Entry
    foreach ($part in ([string]$Current -split ";")) {
        if ((Normalize-PathEntry $part) -eq $want) { return $true }
    }
    return $false
}

function Add-PathEntry([string]$Current, [string]$Entry) {
    # Returns the PATH text with $Entry at the front. If it is already in
    # there (any letter case, with or without a trailing \), nothing changes.
    if (Test-PathHasEntry $Current $Entry) { return $Current }
    if ([string]::IsNullOrEmpty($Current)) { return $Entry }
    return ($Entry + ";" + $Current)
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

function Update-UserPath($Key, [string]$Add, [string]$Old) {
    # $Key is HKCU:\Environment (a stand-in in the tests). PATH is read and
    # written raw, with its own type, so an entry like %USERPROFILE%\bin stays
    # as it is. Says whether anything changed.
    $now = [string]$Key.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    $new = Add-PathEntry (Remove-PathEntry $now $Old) $Add
    if ($new -ceq $now) { return $false }
    $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString
    if (@($Key.GetValueNames()) -contains "Path") { $kind = $Key.GetValueKind("Path") }
    $Key.SetValue("Path", $new, $kind)
    return $true
}

# --- Python ---

function Get-PythonInfo([string]$Exe, [string[]]$Prefix) {
    # Returns @{ Exe; Version } for a working Python, or $null.
    # The path comes back as base64: a name like "Zoe" with dots on the e would be
    # garbled on the way, because Python and PowerShell read such letters differently.
    # One marked line, because python.org's install manager first prints its own
    # progress when "py" has to download Python.
    $code = "import base64, sys; print('KBPY', '%d.%d' % sys.version_info[:2], " +
        "base64.b64encode(sys.executable.encode()).decode(), " +
        "int('windowsapps' in sys.base_prefix.lower()), int(sys.maxsize < 2**32))"
    $result = Invoke-Tool $Exe ($Prefix + @("-I", "-c", $code))
    if ($result.Code -ne 0) { return $null }
    if ($result.Out -notmatch '(?m)^KBPY ([0-9.]+) (\S+) ([01]) ([01])\s*$') { return $null }
    $path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[2]))
    return @{ Exe = $path; Version = $Matches[1]; Store = ($Matches[3] -eq "1"); Bits32 = ($Matches[4] -eq "1") }
}

function Get-PythonProblem($Info) {
    # Why Key Box can't use this Python, or "".
    if ($Info.Store) {
        # Windows quietly moves what a Store app writes in AppData to a folder of
        # its own, so Key Box's program and box would not be where they should be.
        return "This Python is the Microsoft Store one; Windows keeps its files apart, so Key Box can't use it."
    }
    if ($Info.Bits32) { return "This Python is the 32-bit one, and Key Box needs the 64-bit one." }
    if (-not (Test-PythonNewEnough $Info.Version)) { return "Python " + $Info.Version + " is too old; Key Box needs 3.12 or newer." }
    return ""
}

function Test-PythonNewEnough([string]$Version) {
    $parts = $Version.Split(".")
    return (([int]$parts[0] -gt 3) -or (([int]$parts[0] -eq 3) -and ([int]$parts[1] -ge 12)))
}

function Find-Python() {
    if ($Python -ne "") {
        $info = Get-PythonInfo $Python @()
        if ($null -eq $info) { Stop-Install ("could not run " + $Python + ".") "check the -Python path and run this again." }
        return $info
    }
    # The versions Key Box was tested with first, then whatever is newest.
    $script:Unusable = ""
    $tries = @( @("py", "-3.13"), @("py", "-3.12"), @("py", "-3"), @("python"), @("python3") )
    foreach ($try in $tries) {
        $prefix = @()
        if ($try.Count -gt 1) { $prefix = @($try[1]) }
        $info = Get-PythonInfo $try[0] $prefix
        if ($null -eq $info) { continue }
        $problem = Get-PythonProblem $info
        if ($problem -eq "") { return $info }
        if ($script:Unusable -eq "") { $script:Unusable = $problem }
    }
    return $null
}

function Find-OtherPythons() {
    # Every python.exe the "py" launcher knows about (for finding old copies).
    $found = @()
    $listed = Invoke-Tool "py" @("-0p")
    if ($listed.Code -eq 0) {
        foreach ($line in ($listed.Out -split "`r?`n")) {
            if ($line -match '([A-Za-z]:\\.*python[0-9.]*\.exe)\s*$') { $found += $Matches[1] }
        }
    }
    return $found
}

function Get-InstalledKeybox([string]$PythonExe) {
    # Is a pip-installed Key Box sitting in this Python? Returns @{ Version; Where } or $null.
    $code = "import importlib.metadata as m; d = m.distribution('keybox'); print(d.version); print(d.locate_file(''))"
    $result = Invoke-Tool $PythonExe @("-c", $code) $SafeDir
    if ($result.Code -ne 0) { return $null }
    $lines = @($result.Out -split "`r?`n" | Where-Object { $_.Trim() -ne "" })
    if ($lines.Count -lt 2) { return $null }
    return @{ Version = $lines[0].Trim(); Where = $lines[1].Trim() }
}

# Tests load the functions above with:  . ./install.ps1
if ($MyInvocation.InvocationName -eq ".") { return }

# ------------------------------------------------------------------- main ---

$Source = $PSScriptRoot
$Project = Join-Path $Source "pyproject.toml"
$Constraints = Join-Path $Source "constraints.txt"
if (-not ((Test-Path $Project) -and (Test-Path (Join-Path $Source "src")) -and (Test-Path $Constraints))) {
    Stop-Install "the rest of Key Box is not next to this script (it looks like it was run from inside the zip)." `
        "right-click the zip, choose Extract All, open the extracted keybox folder, and run install.ps1 there."
}
$Wanted = ""
if ((Get-Content $Project -Raw) -match '(?m)^version\s*=\s*"([^"]+)"') { $Wanted = $Matches[1] }

if ($InstallRoot -eq "") {
    if ([string]::IsNullOrEmpty($env:LOCALAPPDATA)) { Stop-Install "LOCALAPPDATA is not set." "run this in a normal PowerShell window on your Windows PC." }
    $InstallRoot = Join-Path (Join-Path $env:LOCALAPPDATA "Programs") "KeyBox"
}
$Venv = Join-Path $InstallRoot "venv"
$BinName = "bin"
$Ext = ""
if ($OnWindows) { $BinName = "Scripts"; $Ext = ".exe" }
$VenvBin = Join-Path $Venv $BinName  # was on PATH before 1.3; it also holds python.exe and pip.exe
$VenvPython = Join-Path $VenvBin ("python" + $Ext)
$KeyboxExe = Join-Path $VenvBin ("keybox" + $Ext)
$Bin = Join-Path $InstallRoot "bin"  # on PATH: keybox.cmd and nothing else
$Shim = Join-Path $Bin "keybox.cmd"
# What "keybox" is from now on: the .cmd on Windows, pip's script elsewhere.
$Launcher = $KeyboxExe
if ($OnWindows) { $Launcher = $Shim }
$KeyboxArgs = @("-I", "-m", "keybox")

$VaultDir = $env:KEYBOX_HOME
if ([string]::IsNullOrEmpty($VaultDir)) {
    $VaultDir = ""
    if (-not [string]::IsNullOrEmpty($env:LOCALAPPDATA)) { $VaultDir = Join-Path $env:LOCALAPPDATA "KeyBox" }
}
$HasVault = (($VaultDir -ne "") -and (Test-Path (Join-Path $VaultDir "meta.json")))

Say ("Key Box " + $Wanted + " installer")
Say ("Program goes in: " + $InstallRoot)
if ($HasVault) { Say ("Your keys stay in: " + $VaultDir + "  (not touched)") }

# 1 ---------------------------------------------------------------------------
Step "Find Python"
if ($OnWindows) {
    # Files from a downloaded zip carry a "came from the internet" mark that
    # Smart App Control acts on. Clearing it here saves doing it by hand.
    try { Get-ChildItem -LiteralPath $Source -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue } catch { }
}
$Base = Find-Python
$GetPython = "install Python from https://www.python.org/downloads/ (if its installer offers to add Python to PATH, say yes), then open a new window and run this again."
if ($null -eq $Base) {
    if ($script:Unusable -ne "") { Stop-Install $script:Unusable $GetPython }
    Stop-Install "Python 3.12 or newer was not found." $GetPython
}
$problem = Get-PythonProblem $Base
if ($problem -ne "") { Stop-Install $problem $GetPython }
Note ("Using Python " + $Base.Version + ": " + $Base.Exe)

# 2 ---------------------------------------------------------------------------
Step "Make Key Box its own private Python folder"
$venvWorks = $false
if (Test-Path $VenvPython) {
    # Also the parts Key Box needs: if Windows refuses one of this Python's files,
    # the folder is made again with the Python found above.
    $needs = "import pip, ctypes, ssl; from hashlib import scrypt"
    if ($OnWindows) { $needs = $needs + "; import tkinter" }
    $venvWorks = ((Invoke-Tool $VenvPython @("-I", "-c", $needs)).Code -eq 0)
}
if ($venvWorks) {
    Note ("Already there, keeping it: " + $Venv)
} else {
    $made = Invoke-Tool $Base.Exe @("-I", "-m", "venv", "--clear", $Venv)
    if (($made.Code -ne 0) -or (-not (Test-Path $VenvPython))) {
        Last-Lines ($made.Out + "`n" + $made.Err) | ForEach-Object { Note $_ }
        Explain-Block ($made.Out + $made.Err)
        Stop-Install "could not create the private Python folder." "close any open Key Box window, then run this again."
    }
    Note ("Created: " + $Venv)
}

# 3 ---------------------------------------------------------------------------
Step "Install Key Box into it (downloads one build tool; can take a minute)"
$pip = Invoke-Tool $VenvPython @("-I", "-m", "pip", "install", "--upgrade", "--disable-pip-version-check",
    "--no-warn-script-location", "-c", $Constraints, $Source) $InstallRoot
if ($pip.Code -ne 0) {
    Last-Lines ($pip.Out + "`n" + $pip.Err) 8 | ForEach-Object { Note $_ }
    Explain-Block ($pip.Out + $pip.Err)
    Stop-Install "pip could not install Key Box." `
        "check the internet connection and close any open Key Box window, then run this again. Nothing was changed outside the program folder."
}
if ($OnWindows) {
    # Make 'keybox' the .cmd, and take pip's unsigned keybox.exe out of the way:
    # a window opened before an update still looks there, would pick the .exe
    # first, and Smart App Control blocks it.
    try {
        $null = [System.IO.Directory]::CreateDirectory($Bin)
        [System.IO.File]::WriteAllText($Shim, (Get-ShimText), (New-Object System.Text.ASCIIEncoding))
        if (Test-Path $KeyboxExe) {
            $parked = $KeyboxExe + ".blocked"
            if (Test-Path $parked) { [System.IO.File]::Delete($parked) }
            [System.IO.File]::Move($KeyboxExe, $parked)
        }
    } catch {
        Explain-Block ([string]$_.Exception.Message)
        Stop-Install ("could not set up the keybox command (" + $_.Exception.Message + ").") "close any open Key Box window, then run this again."
    }
    Note "The 'keybox' command is keybox.cmd, which starts the signed python.exe."
}
# The self-test uses what you will use: the .cmd, never keybox.exe.
$version = Invoke-Tool $Launcher @("--version")
if (($version.Code -ne 0) -or ($version.Out.Trim() -ne ("keybox " + $Wanted))) {
    Explain-Block ($version.Out + $version.Err)
    Stop-Install ("the new keybox did not answer as expected (" + ($version.Out + $version.Err).Trim() + ").") `
        "run this again; if it repeats, send this whole output to whoever supports Key Box."
}
Note ("Installed: " + $version.Out.Trim())

# 4 ---------------------------------------------------------------------------
Step "Put keybox on your PATH (yours only, not the whole PC)"
# Straight in the registry: [Environment] would write every %NAME% in PATH back
# as plain text, and setx cuts PATH off at 1024 characters.
if (-not $OnWindows) {
    Note "Skipped: not Windows."
} else {
    $userKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true)
    try { $changed = Update-UserPath $userKey $Bin $VenvBin } finally { $userKey.Close() }
    if ($changed) {
        # Clearing a name that isn't there changes nothing, but it makes
        # Windows tell open programs that the user's variables changed.
        [Environment]::SetEnvironmentVariable("KEYBOX_PATH_CHANGED", $null, "User")
        Note ("On your PATH now: " + $Bin)
    } else {
        Note ("Already on your PATH: " + $Bin)
    }
}
$env:Path = Add-PathEntry (Remove-PathEntry $env:Path $VenvBin) $Bin

# 5 ---------------------------------------------------------------------------
Step "Point the daily check and your git guard hooks at this install"
if (-not $HasVault) {
    Note "No vault yet, so there is nothing to re-point. 'keybox setup' sets up the daily check."
} else {
    $task = Invoke-Tool $VenvPython ($KeyboxArgs + @("check", "--install")) $InstallRoot
    if ($task.Code -eq 0) {
        Note ("Daily check: " + $task.Out.Trim())
    } else {
        Note ("Daily check NOT updated: " + ($task.Err + $task.Out).Trim())
        Note "Fix: open a new PowerShell window and run:  keybox check --install"
    }
    $hooks = Invoke-Tool $VenvPython ($KeyboxArgs + @("guard", "refresh")) $InstallRoot
    if (($hooks.Code -eq 0) -or ($hooks.Out.Trim() -ne "")) {
        ($hooks.Out -split "`r?`n") | Where-Object { $_.Trim() -ne "" } | ForEach-Object { Note ("Git guard: " + $_) }
    } else {
        Note ("Git guard hooks NOT updated: " + $hooks.Err.Trim())
        Note 'Fix, in each repo that has the guard:  cd "<that repo>"; keybox guard install'
    }
}

# 6 ---------------------------------------------------------------------------
Step "Look for an older copy of Key Box"
$candidates = @($Base.Exe) + @(Find-OtherPythons)
$seen = @{}
$old = @()
foreach ($candidate in $candidates) {
    $key = Normalize-PathEntry $candidate
    if ($seen.ContainsKey($key)) { continue }
    $seen[$key] = $true
    if ((Normalize-PathEntry $candidate).StartsWith((Normalize-PathEntry $Venv))) { continue }
    $info = Get-InstalledKeybox $candidate
    if ($null -ne $info) { $old += @{ Python = $candidate; Version = $info.Version; Where = $info.Where } }
}
if ($old.Count -eq 0) {
    Note "None found."
}
foreach ($copy in $old) {
    Note ("Found Key Box " + $copy.Version + " in: " + $copy.Where)
    Note "Why remove it: with two copies, the old 'keybox' can be the one that runs,"
    Note "and the old copy forces exact package versions on your everyday Python"
    Note "(that is what clashed with msal). Your keys are not part of it."
    $remove = [bool]$RemoveOld
    if ((-not $RemoveOld) -and (-not $KeepOld)) {
        try { $answer = Read-Host "    Remove the old copy now? (y/n)" } catch { $answer = "n" }
        $remove = ([string]$answer).Trim().ToLower().StartsWith("y")
    }
    if ($remove) {
        $gone = Invoke-Tool $copy.Python @("-m", "pip", "uninstall", "-y", "--disable-pip-version-check", "keybox") $SafeDir
        if ($gone.Code -eq 0) {
            Note "Removed the old copy. (Its other packages were left alone: other tools may use them.)"
            Note "If a commit somewhere is now stopped with 'No module named keybox', fix it with:"
            Note '    cd "<that repo>"; keybox guard install'
        } else {
            Note ("Could NOT remove it: " + ((Last-Lines ($gone.Err + $gone.Out) 1) -join " "))
            Note ('Fix:  & "' + $copy.Python + '" -m pip uninstall keybox')
        }
    } else {
        Note "Kept. To remove it later:"
        Note ('    & "' + $copy.Python + '" -m pip uninstall keybox')
    }
}

# done ------------------------------------------------------------------------
if ($OnWindows) {
    $first = Get-Command keybox -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (($null -ne $first) -and ((Normalize-PathEntry (Split-Path $first.Path)) -ne (Normalize-PathEntry $Bin))) {
        Say ""
        Say ("WARNING: another keybox comes first on PATH: " + $first.Path)
        Say "Remove that copy (see step 6), or it will run instead of the new one."
    }
}
Say ""
Say ("DONE. Key Box " + $Wanted + " is installed.")
if ($HasVault) {
    Say ("Your keys were not touched: " + $VaultDir)
    Say "Next: open a NEW PowerShell window and run:"
    Say "    keybox list"
} else {
    Say "Next: open a NEW PowerShell window and run:"
    Say "    keybox setup"
}
exit 0
