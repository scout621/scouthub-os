<#
SCOUTHUB Switch Check - run on the Windows PC you want to move from.

What it does: lists installed programs and printers, and saves them to
SwitchCheck-report.json on your Desktop. It changes nothing on the PC and
sends nothing anywhere. No passwords, files or browsing history are read.

How to run:
  1. Right-click SwitchCheck.ps1 > Run with PowerShell
     (or in PowerShell:  powershell -ExecutionPolicy Bypass -File .\SwitchCheck.ps1)
  2. Copy SwitchCheck-report.json to SCOUTHUB OS and open it in
     SCOUTHUB Home > Tools > Switch Check, or run:  scouthub switch-check SwitchCheck-report.json
#>

$ErrorActionPreference = 'SilentlyContinue'

$keys = @(
  'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
)

$programs = foreach ($k in $keys) {
  Get-ItemProperty $k | Where-Object {
    $_.DisplayName -and -not $_.SystemComponent -and -not $_.ParentKeyName -and
    $_.ReleaseType -notin @('Update', 'Hotfix', 'Security Update')
  } | Select-Object DisplayName, DisplayVersion, Publisher
}
$programs = $programs | Sort-Object DisplayName -Unique

$store = Get-AppxPackage -PackageTypeFilter Main |
  Where-Object { -not $_.IsFramework -and $_.SignatureKind -eq 'Store' } |
  ForEach-Object { [pscustomobject]@{ DisplayName = $_.Name; DisplayVersion = $_.Version; Publisher = 'Microsoft Store' } }

$printers = Get-Printer | Where-Object { $_.Type -eq 'Local' -and $_.Name -notmatch 'PDF|XPS|OneNote|Fax' } |
  Select-Object Name, DriverName

$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem

$report = [ordered]@{
  tool       = 'SCOUTHUB Switch Check 1.0'
  created    = (Get-Date).ToString('s')
  windows    = "$($os.Caption) $($os.Version)"
  pc         = "$($cs.Manufacturer) $($cs.Model)"
  memoryGB   = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
  programs   = @($programs) + @($store)
  printers   = @($printers)
}

$out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'SwitchCheck-report.json'
$report | ConvertTo-Json -Depth 4 | Out-File -FilePath $out -Encoding utf8

Write-Host ""
Write-Host "Switch Check finished: $($report.programs.Count) programs and $($report.printers.Count) printers found." -ForegroundColor Green
Write-Host "Saved to: $out"
Write-Host "Copy this file to SCOUTHUB OS to see which programs will work."
Read-Host "Press Enter to close"
