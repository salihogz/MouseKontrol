# CI: installs dist\MouseKontrol-Setup.exe silently, starts the installed program, removes it.
$ErrorActionPreference = "Stop"
$app = "$env:LOCALAPPDATA\Programs\MouseKontrol"
$menu = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\MouseKontrol.lnk"
$log = "$env:LOCALAPPDATA\mousekontrol\mousekontrol.log"

function Run($file, $arguments, $seconds) {
    $process = Start-Process $file -ArgumentList $arguments -PassThru
    $null = $process.Handle    # without this ExitCode stays empty
    if (-not $process.WaitForExit($seconds * 1000)) { $process.Kill(); throw "$file did not end in $seconds s" }
    if ($process.ExitCode) { throw "$file ended with $($process.ExitCode)" }
}

foreach ($round in "install", "update") {
    Run "dist\MouseKontrol-Setup.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CURRENTUSER" 300
}
if (-not (Test-Path $menu)) { throw "no Start menu entry" }
"Installed size: $([int]((Get-ChildItem $app -Recurse | Measure-Object Length -Sum).Sum / 1MB)) MB"

foreach ($text in "README.txt", "LICENSE", "LGPL-3.0.txt", "python\LICENSE.txt", "mediapipe\LICENSE", "opencv-contrib-python") {
    if (-not (Test-Path "$app\_internal\licenses\$text")) { throw "no license text: $text" }
}

$report = "$env:RUNNER_TEMP\report.txt"
try { Run "$app\MouseKontrol.exe" "--self-test `"$report`"" 120 }
finally { if (Test-Path $report) { Get-Content $report } }

# A real start. There is no camera here: the window must stay open and keep looking for one.
$process = Start-Process "$app\MouseKontrol.exe" -PassThru
Start-Sleep 25
if ($process.HasExited) { throw "the program closed by itself ($($process.ExitCode))" }
$process.Refresh()
"Window: '$($process.MainWindowTitle)'"
$text = Get-Content $log -Raw
$text
if ($process.MainWindowTitle -ne "MouseKontrol") { throw "no window" }
foreach ($expected in "Win32Backend", "'pinch_click', 'scroll', 'right_click'", "camera open failed") {
    if (-not $text.Contains($expected)) { throw "not in the log: $expected" }
}
$null = $process.CloseMainWindow()
if (-not $process.WaitForExit(20000)) { throw "the program did not close" }

Run "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" 120
Start-Sleep 5     # the uninstaller finishes in a copy of itself
if (Test-Path "$app\MouseKontrol.exe") { throw "the program is still there" }
if (Test-Path $menu) { throw "the Start menu entry is still there" }
if (-not (Test-Path "$env:APPDATA\mousekontrol\config.yaml")) { throw "the settings were removed" }
"OK"
