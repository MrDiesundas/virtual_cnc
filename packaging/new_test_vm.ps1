# Create a Hyper-V test VM with Windows 10 that matches a small target PC
# (8 GB RAM, 2 cores), to try a release of the virtual CNC control there.
#
# Needs Hyper-V and either an elevated PowerShell or membership in the local group
# "Hyper-V Administrators". The Windows 10 ISO must be downloaded first:
#   https://www.microsoft.com/software-download/windows10ISO
#
#   powershell -ExecutionPolicy Bypass -File packaging\new_test_vm.ps1 -IsoPath <path to .iso>
#
# Then install Windows in the window that opens (press a key when it says
# "Press any key to boot from CD or DVD"). The VM has no real graphics card:
# SolidCraft draws in software there, so it is slower than on a real PC.
param(
    [Parameter(Mandatory = $true)][string]$IsoPath,
    [string]$Name = 'Win10-CNC-Test',
    [int]$MemoryGB = 8,
    [int]$Cores = 2,
    [int]$DiskGB = 64,
    [string]$Folder = (Join-Path $env:PUBLIC 'Documents\Hyper-V\Win10-CNC-Test')
)
$ErrorActionPreference = 'Stop'

if (-not (Test-Path $IsoPath)) { throw "ISO not found: $IsoPath" }
if (Get-VM -Name $Name -ErrorAction SilentlyContinue) { throw "A VM named $Name already exists." }
$switch = Get-VMSwitch -Name 'Default Switch' -ErrorAction SilentlyContinue
if (-not $switch) { throw 'The Hyper-V "Default Switch" (NAT to the host network) was not found.' }

New-Item -ItemType Directory -Force $Folder | Out-Null
$disk = Join-Path $Folder "$Name.vhdx"

Write-Host "Creating $Name ($MemoryGB GB RAM, $Cores cores, $DiskGB GB disk) in $Folder..."
New-VM -Name $Name -Generation 2 -MemoryStartupBytes ($MemoryGB * 1GB) `
    -NewVHDPath $disk -NewVHDSizeBytes ($DiskGB * 1GB) -SwitchName $switch.Name -Path $Folder | Out-Null
# Fixed memory and cores, like the target PC (no dynamic memory)
Set-VMMemory -VMName $Name -DynamicMemoryEnabled $false
Set-VMProcessor -VMName $Name -Count $Cores
Set-VM -Name $Name -AutomaticCheckpointsEnabled $false -CheckpointType Standard
Set-VMFirmware -VMName $Name -EnableSecureBoot On -SecureBootTemplate 'MicrosoftWindows'
Enable-VMIntegrationService -VMName $Name -Name 'Guest Service Interface'  # Copy-VMFile into the VM

$dvd = Add-VMDvdDrive -VMName $Name -Path $IsoPath -Passthru
Set-VMFirmware -VMName $Name -FirstBootDevice $dvd

Start-VM -Name $Name
Start-Process vmconnect.exe -ArgumentList 'localhost', $Name
Write-Host "Started $Name. Install Windows 10 in the VM window (no product key: 'I don't have a product key')."
