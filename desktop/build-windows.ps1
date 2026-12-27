# Run from the repository with 64-bit Python 3.12 and PyInstaller 6.16.0.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$version = python -c "from engine import VERSION; print(VERSION)"
if ($LASTEXITCODE -ne 0) { throw 'Cannot load ProxyTerm version.' }
python -c "import struct, tkinter; assert struct.calcsize('P') == 8"
if ($LASTEXITCODE -ne 0) { throw 'Python x64 with Tk is required.' }
python -m PyInstaller --clean --noconfirm --onedir --windowed --name ProxyTerm proxyterm_desktop.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
Copy-Item -LiteralPath '..\LICENSE', 'README.md' -Destination 'dist\ProxyTerm'
if (-not (Test-Path -LiteralPath 'dist\ProxyTerm\ProxyTerm.exe')) { throw 'Executable not found.' }
python -m zipfile -c "dist/ProxyTerm-$version-windows-x64.zip" dist/ProxyTerm
if ($LASTEXITCODE -ne 0) { throw 'Creating the portable ZIP failed.' }
