# Build a release of the virtual CNC control:
#   releases\CNC_Control_<version>\      copy of app_virtual_cnc + CNC_Control.exe + CHANGELOG.md
#   releases\CNC_Control_<version>.zip   the same folder zipped (left out with -NoZip)
# The settings file in the release is packaging\cnc_settings.default.ini, not the
# one in app_virtual_cnc (that one holds your own G54 and screen settings).
#
#   powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1 [-NoZip] [-Force]
param(
    [switch]$NoZip,  # skip the zip (the model makes it large and slow)
    [switch]$Force   # replace a release folder of the same version
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$appFolder = Join-Path $root 'app_virtual_cnc'

$version = (& $python -c 'import virtual_cnc; print(virtual_cnc.__version__)').Trim()
if ($LASTEXITCODE -ne 0 -or -not $version) { throw 'Could not read the version: is the package installed (pip install -e .)?' }
$name = "CNC_Control_$version"
$out = Join-Path $root "releases\$name"
$zip = "$out.zip"
if ((Test-Path $out) -and -not $Force) { throw "$out already exists: raise the version or use -Force." }

Write-Host "Running the tests..."
& $python -m unittest discover -s (Join-Path $root 'tests') -q
if ($LASTEXITCODE -ne 0) { throw 'Tests failed: no release built.' }

Write-Host "Building CNC_Control.exe $version..."
& $python -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $root 'build\dist') --workpath (Join-Path $root 'build\work') `
    (Join-Path $PSScriptRoot 'CNC_Control.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }

Write-Host "Assembling $out..."
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force $out | Out-Null
Get-ChildItem $appFolder -Force | Where-Object { $_.Name -notlike '*.bak' -and $_.Name -notlike '*.log*' -and $_.Name -notlike '.~*' -and $_.Name -notlike '*.lock' } |
    Copy-Item -Destination $out -Recurse -Force
Copy-Item (Join-Path $PSScriptRoot 'cnc_settings.default.ini') (Join-Path $out 'cnc_settings.ini') -Force
Copy-Item (Join-Path $root 'build\dist\CNC_Control.exe') $out -Force
Copy-Item (Join-Path $root 'CHANGELOG.md') $out -Force

if (-not $NoZip) {
    Write-Host "Zipping $zip..."
    if (Test-Path $zip) { Remove-Item -Force $zip }
    Compress-Archive -Path $out -DestinationPath $zip
}
Write-Host "Done: $out"
