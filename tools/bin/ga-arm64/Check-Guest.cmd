@echo off
rem SPDX-License-Identifier: GPL-3.0-only
rem Shared CD check. /preflight allows the installed Oracle or previous driver.
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
cd /d "%~dp0" || exit /b 1
set "GuestCheck=active"
if /i "%~1"=="/preflight" set "GuestCheck=preflight"
set "SystemBin=%SystemRoot%\System32"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "SystemBin=%SystemRoot%\Sysnative"
"%SystemBin%\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') { throw 'Requires native Windows ARM64.' };" ^
  "$devices=@(Get-PnpDevice -PresentOnly -Class System | Where-Object InstanceId -like 'PCI\VEN_80EE&DEV_CAFE*');" ^
  "if ($devices.Count -ne 1) { throw ('Expected one VBoxGuest device. Found: '+$devices.Count) };" ^
  "$d=$devices[0];" ^
  "$svc=(Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_Service).Data;" ^
  "$inf=(Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_DriverInfPath).Data;" ^
  "Write-Host ('Active guest INF: '+$inf+' Status='+$d.Status+' Service='+$svc);" ^
  "$base=Get-CimInstance Win32_SystemDriver -Filter 'Name=''VBoxGuest''' -OperationTimeoutSec 20;" ^
  "if (!$base -or $base.State -ne 'Running' -or $base.StartMode -eq 'Disabled') { throw 'Base Guest Additions service VBoxGuest is missing, disabled or stopped. Install the official ARM64 Guest Additions and restart first.' };" ^
  "if ($d.Status -ne 'OK' -or $svc -ne 'VBoxGuest' -or $base.ServiceType -ne 'Kernel Driver') { throw 'VBoxGuest is not the active kernel driver.' };" ^
  "$sys=[Environment]::ExpandEnvironmentVariables(([string]$base.PathName).Trim().Trim([char]34));" ^
  "if ($sys.StartsWith('\??\')) { $sys=$sys.Substring(4) };" ^
  "if ($sys -like '\SystemRoot\*') { $sys=$env:windir+$sys.Substring(11) };" ^
  "if ($sys -like 'System32\*') { $sys=$env:windir+'\'+$sys };" ^
  "if ($sys -ne ($env:windir+'\System32\drivers\VBoxGuest.sys') -or !(Test-Path -LiteralPath $sys -PathType Leaf)) { throw 'Base Guest Additions driver missing or wrong VBoxGuest binary path. Install the official ARM64 Guest Additions and restart first.' };" ^
  "$c=Get-PfxCertificate -FilePath .\TestOnly.cer;" ^
  "if (!$c.Thumbprint) { throw 'Cannot read CD certificate.' };" ^
  "foreach ($file in 'VBoxGuest.cat','VBoxGuest.sys','VBoxControl.exe','VBoxTray.exe') {" ^
  "  $sig=Get-AuthenticodeSignature -LiteralPath (Join-Path $PWD ('Guest\'+$file));" ^
  "  if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Thumbprint -ne $c.Thumbprint) { throw ('Guest signature rejected: '+$file) }" ^
  "};" ^
  "$cdInf=Join-Path $PWD 'Guest\VBoxGuest.inf';" ^
  "if (!(Select-String -LiteralPath $cdInf -Pattern '^\s*%%VBoxGuest_DeviceDesc%%\s*=\s*VBoxGuest,\s*PCI\\VEN_80EE&DEV_CAFE\s*$' -Quiet)) { throw 'Invalid Guest INF hardware ID.' };" ^
  "if ($env:GuestCheck -eq 'preflight') { exit 0 };" ^
  "if ($base.StartMode -ne 'Boot') { throw 'Wrong VBoxGuest startup type.' };" ^
  "if (!$inf -or $inf -notmatch '^oem[0-9]+\.inf$') { throw 'No valid active guest INF.' };" ^
  "function Get-DriverDigest($path) {" ^
  "  $sha=[Security.Cryptography.SHA256]::Create();" ^
  "  try { $fs=[IO.File]::OpenRead($path); try { return [BitConverter]::ToString($sha.ComputeHash($fs)) } finally { $fs.Dispose() } } finally { $sha.Dispose() }" ^
  "};" ^
  "function Compare-GuestFile($name,$path) {" ^
  "  $hash=Get-DriverDigest (Join-Path $PWD ('Guest\'+$name));" ^
  "  if (!$hash -or (Get-DriverDigest $path) -ne $hash) { throw ('Mismatch: '+$name+' differs from this CD.') }" ^
  "};" ^
  "Compare-GuestFile 'VBoxGuest.inf' ($env:windir+'\INF\'+$inf);" ^
  "Compare-GuestFile 'VBoxGuest.sys' $sys;" ^
  "foreach ($file in 'VBoxControl.exe','VBoxTray.exe') { Compare-GuestFile $file ($env:windir+'\System32\'+$file) };" ^
  "Write-Host 'VBoxGuest service, active INF, kernel driver and utilities match this CD.'"
exit /b %errorlevel%
