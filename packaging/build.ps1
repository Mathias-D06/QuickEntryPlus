# Builds dist\QuickEntryPlus.exe (one file, no console) and runs its self-test.
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"

& $py (Join-Path $root "packaging\make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "make_icon.py failed" }
# the UI Automation wrapper is generated on first use; generate it now so it gets bundled
& $py -c "import comtypes.client; comtypes.client.GetModule('UIAutomationCore.dll')"
if ($LASTEXITCODE -ne 0) { throw "generating the UI Automation wrapper failed" }

# options, and the trim of what QtWebEngine drags in, are in the spec
& $py -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $root "dist") `
    --workpath (Join-Path $root "build") `
    (Join-Path $root "packaging\QuickEntryPlus.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$exe = Join-Path $root "dist\QuickEntryPlus.exe"
$log = Join-Path $env:APPDATA "QuickEntryPlus\qeplus.log"
$before = if (Test-Path $log) { (Get-Content $log).Count } else { 0 }
$p = Start-Process $exe -ArgumentList "--selftest" -Wait -PassThru
Get-Content $log | Select-Object -Skip $before | Select-String "selftest"  # this run's lines
if ($p.ExitCode -ne 0) { throw "self-test failed (exit $($p.ExitCode)); see $log" }
"{0:N1} MB  {1}" -f ((Get-Item $exe).Length / 1MB), $exe
