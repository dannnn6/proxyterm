# Run from the repository with 64-bit Python 3.12 and PyInstaller 6.16.0.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$version = python -c "from engine import VERSION; print(VERSION)"
if ($LASTEXITCODE -ne 0) { throw 'Cannot load ProxyTerm version.' }
python -c "import struct, tkinter; assert struct.calcsize('P') == 8"
if ($LASTEXITCODE -ne 0) { throw 'Python x64 with Tk is required.' }
python -m PyInstaller --clean --noconfirm --onedir --windowed --name ProxyTerm `
    --icon proxyterm-desktop.ico --add-data "proxyterm-desktop.png:." proxyterm_desktop.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
Copy-Item -LiteralPath '..\LICENSE', 'README.md' -Destination 'dist\ProxyTerm'
if (-not (Test-Path -LiteralPath 'dist\ProxyTerm\ProxyTerm.exe')) { throw 'Executable not found.' }
$exe = (Resolve-Path -LiteralPath 'dist\ProxyTerm\ProxyTerm.exe').Path
python tests/verify_windows_icon.py $exe
if ($LASTEXITCODE -ne 0) { throw 'Packaged Windows icon verification failed.' }
$env:PROXYTERM_TEST_REPORT = Join-Path $env:TEMP ("proxyterm-" + [Guid]::NewGuid().ToString() + ".txt")
$smoke = [System.Diagnostics.Process]::Start($exe, '--self-test')
try {
    if (-not $smoke.WaitForExit(30000)) {
        $smoke.Kill()
        throw 'ProxyTerm.exe --self-test timed out after 30 seconds.'
    }
    if ($smoke.ExitCode -ne 0) {
        if (Test-Path -LiteralPath $env:PROXYTERM_TEST_REPORT) {
            Get-Content -LiteralPath $env:PROXYTERM_TEST_REPORT -Encoding UTF8
        }
        throw "Desktop self-test failed with exit code $($smoke.ExitCode)."
    }
    Write-Output 'Packaged Windows GUI self-test passed.'
} finally {
    $smoke.Dispose()
    Remove-Item -LiteralPath $env:PROXYTERM_TEST_REPORT -ErrorAction SilentlyContinue
    Remove-Item Env:PROXYTERM_TEST_REPORT
}
python -m zipfile -c "dist/ProxyTerm-$version-windows-x64.zip" dist/ProxyTerm
if ($LASTEXITCODE -ne 0) { throw 'Creating the portable ZIP failed.' }
