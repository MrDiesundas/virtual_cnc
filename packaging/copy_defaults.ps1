# Fill <Target>\defaults\ with the files a release ships: everything in app_virtual_cnc
# (nc_machines with models and settings, start script, nc_programms, nc_tools) except
# SolidCraft locks, logs, backups and temporary files.
# The app copies them from there into its work folder at its start (see
# src\virtual_cnc\user_files.py); the files in <Target> itself are never touched here.
# A Python start does the same for dev_install\defaults\ by itself (user_files.refresh_defaults).
#
# Used by build_release.ps1, and to try a release folder in Python without building one:
#   powershell -ExecutionPolicy Bypass -File packaging\copy_defaults.ps1 -Target C:\Temp\cnc_test
#   .venv\Scripts\python.exe -m virtual_cnc --data C:\Temp\cnc_test
param(
    [Parameter(Mandatory = $true)][string]$Target
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$appFolder = Join-Path $root 'app_virtual_cnc'
$defaults = Join-Path $Target 'defaults'

function Test-Shipped([IO.FileInfo]$file) {
    $name = $file.Name.ToLower()
    -not ($name.StartsWith('.~') -or $name.EndsWith('.lock') -or $name.EndsWith('.bak') -or
          $name.EndsWith('.log') -or $name.Contains('.log.') -or $name.EndsWith('.tmp') -or
          $name -eq 'defaults_installed.json' -or $name -eq 'cnc_control.ini')
}

# defaults\ belongs to the release: replace it as a whole
if (Test-Path $defaults) { Remove-Item -Recurse -Force $defaults }
New-Item -ItemType Directory -Force $defaults | Out-Null
$appFull = (Resolve-Path $appFolder).Path.TrimEnd('\')
$count = 0
Get-ChildItem $appFolder -Recurse -File -Force |
    Where-Object { (Test-Shipped $_) } |
    ForEach-Object {
        $relative = $_.FullName.Substring($appFull.Length + 1)
        $destination = Join-Path $defaults $relative
        New-Item -ItemType Directory -Force (Split-Path -Parent $destination) | Out-Null
        Copy-Item $_.FullName $destination -Force
        $count++
    }
Write-Host "Copied $count default files to $defaults"
