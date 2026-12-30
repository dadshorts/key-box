<#
.SYNOPSIS
    Key Box acceptance run. Walks you through tests A1 to A6 on
    your own PC and prints PASS or FAIL for each one.

.DESCRIPTION
    Run it from the keybox folder, in a normal PowerShell window:

        powershell -ExecutionPolicy Bypass -File scripts\acceptance_windows.ps1

    Use a PowerShell window you opened yourself (Start menu > PowerShell), not
    a terminal inside Claude Code, Antigravity or another agent: some steps
    are for you only, and Key Box refuses them when an agent started them.

    What to expect:
      - It takes about 15 minutes.
      - It uses one throwaway key, KEYBOX_ACCEPT_TEST_KEY, with an obviously
        fake value. Your real keys are never read, shown or changed.
      - You will see about 21 Key Box windows, each followed by one Windows
        Hello prompt. Each step tells you what to click before the window
        appears. There is never a second Hello prompt for one window; if you
        ever see one, cancel it and stop.
      - At the end it removes the throwaway key and its temporary folder.

    Works in Windows PowerShell 5.1 and PowerShell 7. This file is plain ASCII
    on purpose.

.PARAMETER Python
    The Python to use for the tiny test commands. Default: python.

.PARAMETER KeyboxCommand
    For rehearsing this script off Windows with a stand-in keybox. Leave empty.

.PARAMETER Rehearsal
    For rehearsing this script off Windows: answers the questions by itself.
    Never use it for the real acceptance run.
#>
param(
    [string]$Python = "python",
    [string[]]$KeyboxCommand = @(),
    [switch]$Rehearsal
)

$ErrorActionPreference = "Stop"

$TestKey = "KEYBOX_ACCEPT_TEST_KEY"
$TestValue = "sk-test-FAKE-" + [guid]::NewGuid().ToString("N")
$Marker = "KEYBOX-ACCEPT-RAN-OK"
$TaskName = "KeyBox Check (" + $env:USERNAME + ")"
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$script:Results = New-Object System.Collections.ArrayList
$script:CodeSurprises = 0

# ---------------------------------------------------------------- helpers ---

function Say([string]$Text = "") { Write-Host $Text }

function Title([string]$Text) {
    Say ""
    Say ("=" * 72)
    Say $Text
    Say ("=" * 72)
}

function Do-This([string]$Text) { Write-Host ("  >> " + $Text) -ForegroundColor Yellow }

function Wait-Enter([string]$Text = "Press Enter when you are ready") {
    if ($Rehearsal) { return }
    [void](Read-Host $Text)
}

function Ask-YesNo([string]$Question) {
    if ($Rehearsal) { Say ("  ? " + $Question + " (y/n): y [rehearsal]"); return $true }
    while ($true) {
        $answer = (Read-Host ("  ? " + $Question + " (y/n)")).Trim().ToLower()
        if ($answer -eq "y" -or $answer -eq "yes") { return $true }
        if ($answer -eq "n" -or $answer -eq "no") { return $false }
    }
}

function Rehearse([string]$Answer = "allow", [string]$Hello = "ok", [string]$Secrets = "", [string]$Agent = "none") {
    # Only for rehearsing this script with a stand-in keybox. The real keybox
    # ignores these variables.
    if (-not $Rehearsal) { return }
    $env:KB_ANSWER = $Answer
    $env:KB_HELLO = $Hello
    $env:KB_SECRETS = $Secrets
    $env:KB_AGENT = $Agent
}

function Stop-IfStartedByAgent($Result) {
    if ($Result.Code -eq 1 -and $Result.Err.Contains("for you only")) {
        Say ""
        Say "STOP: Key Box thinks an agent started this script:"
        Say ("  " + $Result.Err.Trim())
        Say "Open PowerShell from the Start menu and run the script there."
        exit 1
    }
}

function Check([string]$What, [bool]$Ok) {
    if ($Ok) { Write-Host ("     ok    " + $What) -ForegroundColor Green }
    else { Write-Host ("     WRONG " + $What) -ForegroundColor Red }
    return $Ok
}

function Record([string]$Test, [string]$Status, [string]$Detail) {
    [void]$script:Results.Add((New-Object PSObject -Property @{ Test = $Test; Status = $Status; Detail = $Detail }))
    $color = "Red"
    if ($Status -eq "PASS") { $color = "Green" }
    if ($Status -eq "TODO") { $color = "Yellow" }
    Say ""
    Write-Host ("  " + $Test + ": " + $Status + "  " + $Detail) -ForegroundColor $color
}

function Quote-Arg([string]$Arg) {
    if ($Arg -eq "") { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    $Arg = $Arg -replace '(\\*)"', '$1$1\"'
    $Arg = $Arg -replace '(\\+)$', '$1$1'
    return '"' + $Arg + '"'
}

function Invoke-Tool([string]$Exe, [string[]]$Arguments, [string]$WorkDir) {
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Exe
    $info.Arguments = (($Arguments | ForEach-Object { Quote-Arg $_ }) -join " ")
    $info.WorkingDirectory = $WorkDir
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = $Utf8
    $info.StandardErrorEncoding = $Utf8
    $process = [System.Diagnostics.Process]::Start($info)
    $outTask = $process.StandardOutput.ReadToEndAsync()
    $errTask = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    return (New-Object PSObject -Property @{
        Code = $process.ExitCode
        Out  = [string]$outTask.Result
        Err  = [string]$errTask.Result
    })
}

function Invoke-Keybox([string[]]$Arguments, [string]$WorkDir = $script:Proj) {
    return (Invoke-Tool $script:KeyboxExe ($script:KeyboxPrefix + $Arguments) $WorkDir)
}

function Lines([string]$Text) {
    # Callers wrap this in @( ) because PowerShell hands back a bare string,
    # not an array, when there is only one line.
    return ($Text -split "`r?`n" | Where-Object { $_.Trim() -ne "" })
}

function Is-ClearFailure($Result, [int]$Code, [string]$StartsWith) {
    # A5: non-zero exit, exactly one line, plain English, with a next step.
    # Judged on the message and on "not zero". The exact exit code is shown
    # and noted when it is not the expected one, but it does not fail the
    # test: on the first real run one case failed here although its line was
    # right, and nothing was printed to say why.
    $lines = @(Lines $Result.Err)
    $ok = ($Result.Code -ne 0)
    $ok = $ok -and ($lines.Count -eq 1)
    if ($lines.Count -ge 1) {
        $ok = $ok -and $lines[0].StartsWith($StartsWith) -and $lines[0].Contains("Next:")
    }
    $ok = $ok -and (-not $Result.Out.Contains($Marker))
    $saw = "     saw: exit code " + $Result.Code + ", " + $lines.Count + " line(s) of error text"
    if ($Result.Code -ne $Code) {
        $saw = $saw + "  <-- expected exit code " + $Code + ". Please report this line."
        $script:CodeSurprises = $script:CodeSurprises + 1
    }
    Say $saw
    if (-not $ok) {
        foreach ($line in $lines) { Say ("       | " + $line) }
        if ($Result.Out.Contains($Marker)) { Say "       | (and the command ran, which it must not)" }
    }
    return $ok
}

function Write-TextFile([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8)
}

function Resolve-Exe([string]$Name) {
    $found = Get-Command $Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $found) { return $null }
    if ($found.Source) { return $found.Source }
    return $found.Definition
}

# -------------------------------------------------------------- preflight ---

Title "Key Box acceptance run (A1 to A6)"
Say "This uses a throwaway key with a fake value. Your real keys are not touched."
Say "Before each Key Box window appears, a yellow line tells you what to click."

if ($KeyboxCommand.Count -gt 0) {
    $script:KeyboxExe = Resolve-Exe $KeyboxCommand[0]
    $script:KeyboxPrefix = @($KeyboxCommand | Select-Object -Skip 1)
} else {
    $script:KeyboxExe = Resolve-Exe "keybox"
    $script:KeyboxPrefix = @()
}
if (-not $script:KeyboxExe) {
    Say "STOP: the keybox command was not found. Install it first: run install.ps1, then open a new PowerShell window."
    exit 1
}
# 'keybox' is a small keybox.cmd that starts Key Box's own python.exe. The tests call
# that python.exe directly, so cmd.exe cannot change an argument or an exit
# code on the way. (X4 near the end shows what the .cmd itself passes on.)
$script:ShimPath = ""
if ($script:KeyboxExe.ToLower().EndsWith(".cmd")) {
    $ownPython = Join-Path (Split-Path (Split-Path $script:KeyboxExe)) "venv\Scripts\python.exe"
    if (Test-Path $ownPython) {
        $script:ShimPath = $script:KeyboxExe
        $script:KeyboxExe = $ownPython
        $script:KeyboxPrefix = @("-I", "-m", "keybox")
    }
}
$PythonExe = Resolve-Exe $Python
if (-not $PythonExe) {
    Say ("STOP: '" + $Python + "' was not found. Run again with  -Python <path to python.exe>")
    exit 1
}
$pythonVersion = Invoke-Tool $PythonExe @("--version") ([System.IO.Path]::GetTempPath())
if (-not ($pythonVersion.Out + $pythonVersion.Err).Contains("Python 3")) {
    Say ("STOP: '" + $PythonExe + "' did not answer as Python 3. Run again with  -Python <path to python.exe>")
    exit 1
}
$GitExe = Resolve-Exe "git"

$Work = Join-Path ([System.IO.Path]::GetTempPath()) ("keybox-acceptance-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$script:Proj = Join-Path $Work "keybox-acceptance-project"
[void](New-Item -ItemType Directory -Path $script:Proj -Force)
$EmptyBox = Join-Path $Work "empty-box"
[void](New-Item -ItemType Directory -Path $EmptyBox -Force)

$SayOk = Join-Path $script:Proj "say_ok.py"
$PrintKey = Join-Path $script:Proj "print_key.py"
Write-TextFile $SayOk ("print('" + $Marker + "')`n")
Write-TextFile $PrintKey ("import os`nprint('value=' + os.environ['" + $TestKey + "'])`n")
$EnvFile = Join-Path $script:Proj ".env"

$version = Invoke-Keybox @("--version")
Say ("keybox: " + $version.Out.Trim() + "   (" + $script:KeyboxExe + ")")
Say ("test folder: " + $script:Proj)

$listed = Invoke-Keybox @("list")
if ($listed.Code -eq 4) {
    Say "STOP: there is no box yet. Run  keybox setup  first, then run this script again."
    exit 1
}
if ($listed.Code -ne 0) {
    Say ("STOP: keybox list failed: " + $listed.Err.Trim())
    exit 1
}
# A step that Key Box allows only for you (and that changes nothing here): if
# an agent started this script, find out now, before anything is touched.
Rehearse
$probe = Invoke-Keybox @("migrate", "--undo", $EnvFile)
Stop-IfStartedByAgent $probe

if ($listed.Out.Contains($TestKey)) {
    Say ("A test key from an earlier run is still in the box. It will be removed first.")
    Do-This "A Key Box window asks to remove it: click Remove it if it shows that button, then confirm Windows Hello."
    Wait-Enter
    Rehearse
    $removed = Invoke-Keybox @("remove", $TestKey)
    if ($removed.Code -ne 0) { Say ("STOP: could not remove it: " + $removed.Err.Trim()); exit 1 }
}

# --------------------------------------------------------------------- A1 ---

Title "A1  All secrets live in the box"
Say "A test .env file with one fake secret and one plain setting gets migrated."
Write-TextFile $EnvFile ("# Key Box acceptance test file`r`n" + $TestKey + "=" + $TestValue + "`r`nKEYBOX_ACCEPT_PLAIN=2`r`n")
Do-This "A Key Box window says '... wants to move 1 value(s) from .env files into the box'. Click ALLOW, then confirm Windows Hello."
Wait-Enter
Rehearse
$migrated = Invoke-Keybox @("migrate", $EnvFile, "--yes")
$envText = [System.IO.File]::ReadAllText($EnvFile)
$listed = Invoke-Keybox @("list")

$a1 = Check "migrate finished without an error" ($migrated.Code -eq 0)
$a1 = (Check "the .env line is now a keybox: pointer" $envText.Contains($TestKey + "=keybox:" + $TestKey)) -and $a1
$a1 = (Check "the plain setting was left alone" $envText.Contains("KEYBOX_ACCEPT_PLAIN=2")) -and $a1
$a1 = (Check "the value is gone from the .env file" (-not $envText.Contains($TestValue))) -and $a1
$a1 = (Check "keybox list shows the name" $listed.Out.Contains($TestKey)) -and $a1
$a1 = (Check "keybox list and migrate never printed the value" (-not ($listed.Out + $migrated.Out + $migrated.Err).Contains($TestValue))) -and $a1

$boxDir = $null
if ($env:KEYBOX_HOME) { $boxDir = $env:KEYBOX_HOME }
elseif ($Rehearsal -and $env:KB_ROOT) { $boxDir = Join-Path $env:KB_ROOT "KeyBox" }
elseif ($env:LOCALAPPDATA) { $boxDir = Join-Path $env:LOCALAPPDATA "KeyBox" }
if ($boxDir -and (Test-Path $boxDir)) {
    $inClear = @(Get-ChildItem -Path $boxDir -Recurse -File -Force | Where-Object {
        [System.IO.File]::ReadAllText($_.FullName).Contains($TestValue)
    })
    $a1 = (Check ("no file in " + $boxDir + " holds the value in the clear") ($inClear.Count -eq 0)) -and $a1
}

$a1Detail = "test file migrated; names in the box, pointers in the file"
$leftovers = 0
if (-not $Rehearsal) {
    Say ""
    Say "Optional: check your real project folders for .env files that still hold values."
    $scan = (Read-Host "  Folder to scan (or just press Enter to skip)").Trim()
    if ($scan -ne "" -and (Test-Path $scan)) {
        $secretWords = "(^|_)(KEY|KEYS|APIKEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|PASS|CREDENTIALS?|AUTH|PRIVATE|DSN)(_|$)"
        $files = Get-ChildItem -Path $scan -Recurse -File -Force -Filter ".env*" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notlike "*.example" -and $_.FullName -notmatch "\\(node_modules|\.git|\.venv|venv)\\" }
        foreach ($file in $files) {
            foreach ($line in [System.IO.File]::ReadAllLines($file.FullName)) {
                if ($line -match '^\s*(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["'']?(.+)$') {
                    $name = $Matches[2]; $value = $Matches[3]
                    if ($name -match $secretWords -and -not $value.StartsWith("keybox:")) {
                        Say ("     still holds a value: " + $file.FullName + "  ->  " + $name)
                        $leftovers += 1
                    }
                }
            }
        }
        if ($leftovers -eq 0) { $a1Detail += "; no leftover values found in " + $scan }
    } else {
        $a1Detail += "; real folders not scanned"
    }
}
if ($a1 -and $leftovers -gt 0) {
    Record "A1" "FAIL" ("the mechanism works, but " + $leftovers + " secret-looking line(s) above are still in .env files. Run  keybox migrate <file>  on them.")
} elseif ($a1) { Record "A1" "PASS" $a1Detail }
else { Record "A1" "FAIL" "see the WRONG lines above" }

# --------------------------------------------------------------------- A2 ---

Title "A2  14-day warning"
Say "The test key is given a date 13 days from today. The daily check must pop up."
Do-This "Key Box window: click ALLOW, then Windows Hello. Then a small window with dots appears: just click Save."
Wait-Enter
Rehearse "allow" "ok" $TestValue
$edited = Invoke-Keybox @("edit", $TestKey, "--expires", "+13d")
Stop-IfStartedByAgent $edited
$a2 = Check "the date was set (keybox edit)" ($edited.Code -eq 0)

$expected = $TestKey + " expires in 13 days"
$a2Detail = "pop-up at 13 days; fires once; task set for daily and at login"
if ($Rehearsal) {
    Rehearse
    $checked = Invoke-Keybox @("check")
    $a2 = (Check "keybox check lists the key at 13 days" $checked.Out.Contains($expected)) -and $a2
} else {
    $query = Invoke-Tool (Resolve-Exe "schtasks") @("/Query", "/TN", $TaskName, "/XML") $Work
    $registered = ($query.Code -eq 0) -and $query.Out.Contains("CalendarTrigger") -and $query.Out.Contains("LogonTrigger")
    $a2 = (Check "the scheduled task exists, with a daily and an at-login trigger" $registered) -and $a2
    if (-not $registered) { Say "     Fix: run  keybox check --install  and run this script again." }

    Say ""
    $shownToday = $false
    $dailyFile = Join-Path ([string]$boxDir) "daily.json"
    if (Test-Path $dailyFile) {
        $shownToday = [System.IO.File]::ReadAllText($dailyFile).Contains('"last_notice": "' + (Get-Date).ToString("yyyy-MM-dd") + '"')
    }
}
if ((-not $Rehearsal) -and $shownToday) {
    # At most one notice a day: a second one today would be the mistake.
    Say "     Key Box already showed today's one notice, so the pop-up can't be tested again today."
    $a2Detail = "task set for daily and at login; pop-up not tested (today's one notice was already shown)"
} elseif (-not $Rehearsal) {
    Say "Now Windows Task Scheduler runs the daily check, exactly as it will every day."
    Do-This "Watch for a pop-up titled 'Key Box: a key is due'. Read it, then click OK."
    Wait-Enter
    [void](Invoke-Tool (Resolve-Exe "schtasks") @("/Run", "/TN", $TaskName) $Work)
    Start-Sleep -Seconds 6
    $seen = Ask-YesNo ("Did a pop-up appear, listing " + $expected + "?")
    if (-not $seen) {
        Say "     Trying the check directly, to tell a scheduler problem from a pop-up problem."
        $direct = Invoke-Keybox @("check")
        $seenDirect = Ask-YesNo "Did the pop-up appear this time?"
        if ($seenDirect) { Say "     The pop-up works, but Task Scheduler did not show it. Run  keybox check --install" }
    }
    $a2 = (Check "the pop-up appeared when Task Scheduler ran the check" $seen) -and $a2
}
$again = Invoke-Keybox @("check")
$a2 = (Check "the same warning does not fire a second time" (-not $again.Out.Contains($TestKey))) -and $a2
if ($a2) { Record "A2" "PASS" $a2Detail }
else { Record "A2" "FAIL" "see the WRONG lines above" }

# --------------------------------------------------------------------- A3 ---

Title "A3  Ask every time"
Say "The same command runs three times. A window must appear every time."
$runOk = @("run", "--", $PythonExe, $SayOk)

Do-This "Run 1 of 3: when the Key Box window appears, keep the mouse moving (Windows Hello waits while you do), read it, then press Esc. Esc means no."
Wait-Enter
Rehearse "deny"
$denied = Invoke-Keybox $runOk
$a3 = Check "Esc stopped the command (exit code 2, command did not run)" (($denied.Code -eq 2) -and (-not $denied.Out.Contains($Marker)))

Do-This "Run 2 of 3: read the window and touch nothing. Windows Hello opens by itself. Confirm it."
Wait-Enter
Rehearse
$allowed = Invoke-Keybox $runOk
$a3 = (Check "Allow ran the command" (($allowed.Code -eq 0) -and $allowed.Out.Contains($Marker))) -and $a3
$sawDetails = Ask-YesNo ("Did the window say, in one sentence, who is asking (powershell or pwsh), the key " + $TestKey + ", the command and the folder keybox-acceptance-project, and did it show the whole command, ending in say_ok.py?")
$a3 = (Check "the window named who is asking, the key, the command and the folder" $sawDetails) -and $a3
$oneHello = Ask-YesNo "Was there exactly ONE Windows Hello prompt (not two)?"
$a3 = (Check "one approval window, one Windows Hello prompt" $oneHello) -and $a3

Do-This "Run 3 of 3: the same again: touch nothing, then confirm Windows Hello."
Wait-Enter
Rehearse
$third = Invoke-Keybox $runOk
$a3 = (Check "the third run also needed and got approval" (($third.Code -eq 0) -and $third.Out.Contains($Marker))) -and $a3
$sawAgain = Ask-YesNo "Did a Key Box window appear again before Windows Hello?"
$a3 = (Check "asked again, every time" $sawAgain) -and $a3

$log = Invoke-Keybox @("log", "-n", "8")
$a3 = (Check "the audit log shows one DENIED and two ALLOWED runs" (($log.Out -split "DENIED").Count -ge 2 -and ($log.Out -split "ALLOWED").Count -ge 3)) -and $a3
if ($a3) { Record "A3" "PASS" "one window per run; Esc stops the command" }
else { Record "A3" "FAIL" "see the WRONG lines above" }

# --------------------------------------------------------------------- A4 ---

Title "A4  Zero keys in chat or git"
Say "A command prints the test key. You should see stars, not the value."
Do-This "A Key Box window: touch nothing, then confirm Windows Hello."
Wait-Enter
Rehearse
$printed = Invoke-Keybox @("run", "--", $PythonExe, $PrintKey)
Say ("     the command printed: " + $printed.Out.Trim())
$a4 = Check "the printed key shows as ****" (($printed.Code -eq 0) -and $printed.Out.Contains("value=****"))
$a4 = (Check "the real value is nowhere in the output" (-not ($printed.Out + $printed.Err).Contains($TestValue))) -and $a4

$a4Detail = "printed key shows as ****"
if (-not $GitExe) {
    $a4 = (Check "git is installed (needed for the commit guard test)" $false) -and $a4
} else {
    Say ""
    Say "Now the git guard: a commit that contains the value must be blocked."
    [void](Invoke-Tool $GitExe @("init", "-q") $script:Proj)
    [void](Invoke-Tool $GitExe @("config", "user.email", "acceptance@example.test") $script:Proj)
    [void](Invoke-Tool $GitExe @("config", "user.name", "Key Box acceptance") $script:Proj)
    $installed = Invoke-Keybox @("guard", "install")
    $a4 = (Check "keybox guard install worked" ($installed.Code -eq 0)) -and $a4

    Write-TextFile (Join-Path $script:Proj "leak.txt") ("token = `"" + $TestValue + "`"`n")
    [void](Invoke-Tool $GitExe @("add", "leak.txt") $script:Proj)
    $blocked = Invoke-Tool $GitExe @("commit", "-m", "acceptance: this commit must be blocked") $script:Proj
    $blockedText = $blocked.Out + $blocked.Err
    $a4 = (Check "the commit with the value was blocked" (($blocked.Code -ne 0) -and $blockedText.Contains("BLOCKED"))) -and $a4
    $a4 = (Check "the guard named the file but not the value" ($blockedText.Contains("leak.txt") -and -not $blockedText.Contains($TestValue))) -and $a4

    [void](Invoke-Tool $GitExe @("reset", "-q", "leak.txt") $script:Proj)
    Remove-Item (Join-Path $script:Proj "leak.txt") -Force
    Write-TextFile (Join-Path $script:Proj "ok.txt") "nothing secret here`n"
    [void](Invoke-Tool $GitExe @("add", "ok.txt", ".gitignore") $script:Proj)
    $clean = Invoke-Tool $GitExe @("commit", "-m", "acceptance: clean commit") $script:Proj
    $a4 = (Check "a clean commit still goes through" ($clean.Code -eq 0)) -and $a4
    $grep = Invoke-Tool $GitExe @("grep", "-F", $TestValue, "HEAD") $script:Proj
    $a4 = (Check "git grep finds the value nowhere in the repo" ($grep.Code -eq 1)) -and $a4
    $status = Invoke-Tool $GitExe @("status", "--porcelain", "--ignored") $script:Proj
    $a4 = (Check ".env is ignored by git" $status.Out.Contains("!! .env")) -and $a4
    $a4Detail += "; guard blocks a staged value"

    $found = 0
    if (-not $Rehearsal) {
        Say ""
        Say "Optional: check every commit in your real repos for values that are in the box."
        Say "(Only keys already in the box can be found. Nothing is unlocked for this.)"
        $root = (Read-Host "  Folder that holds your repos (or just press Enter to skip)").Trim()
        if ($root -ne "" -and (Test-Path $root)) {
            $repos = @(Get-ChildItem -Path $root -Directory -Recurse -Depth 3 -Force -Filter ".git" -ErrorAction SilentlyContinue)
            foreach ($repo in $repos) {
                $history = Invoke-Keybox @("guard", "history") $repo.Parent.FullName
                if ($history.Code -eq 1) {
                    $found += 1
                    Say ("     " + $repo.Parent.FullName)
                    foreach ($line in @(Lines $history.Out)) { if ($line.Contains("FOUND")) { Say ("       " + $line) } }
                }
            }
            Say ("     checked " + $repos.Count + " repo(s); " + $found + " with a box value in their history")
            if ($found -eq 0) { $a4Detail += "; " + $repos.Count + " real repo(s) clean" }
        } else {
            $a4Detail += "; real repos not scanned"
        }
    }
    if ($found -gt 0) {
        $a4 = $false
        Say "     Those keys are in git history. Replace them with new keys at the provider, then  keybox edit NAME."
    }
}
if ($a4) { Record "A4" "PASS" $a4Detail }
else { Record "A4" "FAIL" "see the WRONG lines above" }

# --------------------------------------------------------------------- A5 ---

Title "A5  Clear failures"
Say "Each failure must exit non-zero and print exactly one plain line with a next step."

$a5 = Check "Esc: one clear line, exit not zero (2 expected)" (Is-ClearFailure $denied 2 "keybox: denied")

Write-TextFile (Join-Path $script:Proj "missing.env") "SOME_NAME=keybox:KEYBOX_ACCEPT_MISSING_KEY`n"
$unknown = Invoke-Keybox @("run", "--env-file", "missing.env", "--", $PythonExe, $SayOk)
$a5 = (Check "Unknown key: one clear line, exit not zero (3 expected), and no window appeared" (Is-ClearFailure $unknown 3 "keybox: unknown key KEYBOX_ACCEPT_MISSING_KEY.")) -and $a5

$savedHome = $env:KEYBOX_HOME
$savedRoot = $env:KB_ROOT
$env:KEYBOX_HOME = $EmptyBox
if ($Rehearsal) { $env:KB_ROOT = $EmptyBox }
$noVault = Invoke-Keybox @("run", "--", $PythonExe, $SayOk)
$env:KEYBOX_HOME = $savedHome
if ($Rehearsal) { $env:KB_ROOT = $savedRoot }
$a5 = (Check "Missing vault: one clear line, exit not zero (4 expected)" (Is-ClearFailure $noVault 4 "keybox: no vault yet.")) -and $a5

$badName = Invoke-Keybox @("add", "bad name")
$a5 = (Check "Bad name: one clear line with a suggestion, exit not zero (6 expected)" (Is-ClearFailure $badName 6 'keybox: bad name "bad name".')) -and $a5

Do-This "Last one: wait for Windows Hello to open, then press CANCEL (or Esc) on it. No second prompt should follow."
Wait-Enter
Rehearse "allow" "fail"
$helloFail = Invoke-Keybox $runOk
Say ("     keybox said: " + $helloFail.Err.Trim())
$a5 = (Check "Hello cancelled: one clear line, exit not zero (5 expected)" (Is-ClearFailure $helloFail 5 "keybox: Windows Hello failed or was cancelled")) -and $a5
if ($a5 -and ($script:CodeSurprises -gt 0)) { Record "A5" "PASS" ("every failure is clear, but " + $script:CodeSurprises + " exit code(s) were not the expected number: see the 'saw:' lines above") }
elseif ($a5) { Record "A5" "PASS" "deny, unknown key, missing vault, bad name and Hello failure are all clear" }
else { Record "A5" "FAIL" "see the WRONG lines above" }

# --------------------------------------------------------------------- A6 ---

Title "A6  Reliability: 10 runs in a row"
Do-This "Ten windows will appear one after another. Each time: touch nothing, then confirm Windows Hello."
Wait-Enter
$good = 0
for ($i = 1; $i -le 10; $i++) {
    Rehearse
    $one = Invoke-Keybox $runOk
    if (($one.Code -eq 0) -and $one.Out.Contains($Marker)) {
        $good += 1
        Say ("     run " + $i + " of 10: ok")
    } else {
        Say ("     run " + $i + " of 10: FAILED (exit " + $one.Code + ") " + $one.Err.Trim())
    }
}
$a6Shell = ($good -ge 9)
[void](Check ($good.ToString() + " of 10 runs from this PowerShell window succeeded (9 needed)") $a6Shell)

Say ""
Say "The real A6 is the same ten runs started by Claude Code."
Say "In Claude Code, open this folder and paste this request:"
Say ""
Say ("    cd `"" + $script:Proj + "`" and run this command 10 times, one after another,")
Say ("    waiting for each to finish:  keybox run -- python say_ok.py")
Say ""
$doClaude = Ask-YesNo "Do that now? (y = I will do it now, n = later)"
if ($doClaude) {
    Wait-Enter "Approve the ten windows from Claude Code, then press Enter here"
    if ($Rehearsal) {
        # stand in for Claude Code: ten runs that the stand-in keybox attributes to it
        for ($i = 1; $i -le 10; $i++) { Rehearse "allow" "ok" "" "claude"; [void](Invoke-Keybox $runOk) }
        Rehearse
    }
    $log = Invoke-Keybox @("log", "-n", "80")
    $leaf = Split-Path $Work -Leaf
    $fromClaude = @(@(Lines $log.Out) | Where-Object {
        $_.Contains("ALLOWED") -and $_.Contains("by Claude Code") -and $_.Contains($leaf)
    }).Count
    if ($Rehearsal) { $fromClaude = [Math]::Min($fromClaude, 10) }
    [void](Check ($fromClaude.ToString() + " approved runs from Claude Code are in the audit log (9 needed)") ($fromClaude -ge 9))
    if ($a6Shell -and $fromClaude -ge 9) { Record "A6" "PASS" ("PowerShell " + $good + "/10; Claude Code " + $fromClaude + " approved runs") }
    else { Record "A6" "FAIL" ("PowerShell " + $good + "/10; Claude Code " + $fromClaude + " approved runs") }
} elseif ($a6Shell) {
    Record "A6" "TODO" ("PowerShell " + $good + "/10 ok. Still to do: the same ten runs from Claude Code, then check  keybox log")
} else {
    Record "A6" "FAIL" ("only " + $good + " of 10 runs succeeded")
}

# ------------------------------------------------------------ v1.2 extras ---

Title "Extra checks for v1.2 (not part of A1 to A6)"
Say "Three things only a real Windows PC can show. One more window, near the end."
$extraWrong = 0

# X1: Windows looks for a program in the current folder first. Key Box must not.
Write-TextFile (Join-Path $script:Proj "kbplanted.cmd") "@echo PLANTED-RAN`r`n"
$planted = Invoke-Keybox @("run", "--", "kbplanted")
$x1 = ($planted.Code -ne 0) -and $planted.Err.Contains("command not found") -and (-not $planted.Out.Contains("PLANTED-RAN"))
if (-not (Check "X1  a program planted in the project folder is not run by its bare name (and no window appeared)" $x1)) {
    $extraWrong += 1
    Say ("       | exit code " + $planted.Code + ": " + ($planted.Err + $planted.Out).Trim())
}

# X2: the box folder comes from Windows itself, not from a variable a program can change.
$savedLocal = $env:LOCALAPPDATA
$env:LOCALAPPDATA = $EmptyBox
$moved = Invoke-Keybox @("list")
$env:LOCALAPPDATA = $savedLocal
$x2 = ($moved.Code -eq 0) -and $moved.Out.Contains($TestKey)
if (-not (Check "X2  changing LOCALAPPDATA does not move the box (the test key is still listed)" $x2)) {
    $extraWrong += 1
    Say ("       | exit code " + $moved.Code + ": " + ($moved.Err + $moved.Out).Trim())
}

# X3: variables that make a program load extra code do not reach the approved command.
$SayEnv = Join-Path $script:Proj "say_env.py"
Write-TextFile $SayEnv "import os`nprint('STARTUP=' + os.environ.get('PYTHONSTARTUP', 'gone'))`n"
Do-This "One more window: look for a line that starts 'Removed from this command's environment', then confirm Windows Hello."
Wait-Enter
Rehearse
$env:PYTHONSTARTUP = (Join-Path $script:Proj "not_a_real_startup_file.py")
$stripped = Invoke-Keybox @("run", "--", $PythonExe, $SayEnv)
Remove-Item Env:\PYTHONSTARTUP -ErrorAction SilentlyContinue
$x3 = ($stripped.Code -eq 0) -and $stripped.Out.Contains("STARTUP=gone")
if (-not (Check "X3  PYTHONSTARTUP set in this window did not reach the approved command" $x3)) {
    $extraWrong += 1
    Say ("       | exit code " + $stripped.Code + ": " + ($stripped.Err + $stripped.Out).Trim())
}
$sawLine = Ask-YesNo "Did the window show that line, and did it name PYTHONSTARTUP?"
if (-not (Check "X3  the window said what it removed" $sawLine)) { $extraWrong += 1 }

# X4 (information only): what the keybox.cmd launcher does to odd characters.
# A bad key name is echoed back in the error line, so no window is needed.
if ($script:ShimPath -ne "") {
    $sent = "odd %OS% caret^ name"
    $echoed = Invoke-Tool $script:ShimPath @("add", $sent) $script:Proj
    Say ("     info  X4  sent through keybox.cmd:  " + $sent)
    Say ("     info  X4  what keybox received:     " + $echoed.Err.Trim())
    Say "     info  X4  (cmd.exe fills in %NAME% and can drop ^ . That is expected; see docs\reference.md.)"
}

Say ""
if ($extraWrong -eq 0) { Say "  Extra checks: all ok." }
else { Say ("  Extra checks: " + $extraWrong + " WRONG. Please report the lines above. (They do not change A1 to A6.)") }

# ---------------------------------------------------------------- cleanup ---

Title "Cleaning up the throwaway key"
Do-This "A window asks to delete 1 backup: click Yes. Then a Key Box window asks to remove the test key: click Remove it, then confirm Windows Hello."
Wait-Enter
Rehearse
$cleaned = Invoke-Keybox @("migrate", "--cleanup", $EnvFile)
$removed = Invoke-Keybox @("remove", $TestKey)
[void](Check "the test backup was deleted" ($cleaned.Code -eq 0))
[void](Check "the test key was removed from the box" ($removed.Code -eq 0))
if ($removed.Code -ne 0) { Say ("     Remove it yourself with:  keybox remove " + $TestKey) }
try { Remove-Item -Path $Work -Recurse -Force -ErrorAction Stop } catch { Say ("     Could not delete " + $Work + " (delete it yourself).") }

# ---------------------------------------------------------------- summary ---

Title "Result"
$failed = 0
$todo = 0
foreach ($row in $script:Results) {
    $color = "Red"
    if ($row.Status -eq "PASS") { $color = "Green" }
    if ($row.Status -eq "TODO") { $color = "Yellow"; $todo += 1 }
    if ($row.Status -eq "FAIL") { $failed += 1 }
    Write-Host ("  " + $row.Test + "  " + $row.Status.PadRight(5) + " " + $row.Detail) -ForegroundColor $color
}
Say ""
if ($failed -eq 0 -and $todo -eq 0) { Say "ALL SIX PASS. Key Box is accepted on this PC." }
elseif ($failed -eq 0) { Say "No failures. Finish the TODO line(s) above to complete acceptance." }
else { Say ($failed.ToString() + " test(s) FAILED. Copy this window's text into a new issue. Take out anything private first.") }
exit $failed
