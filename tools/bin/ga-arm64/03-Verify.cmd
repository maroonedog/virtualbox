@echo off
rem SPDX-License-Identifier: GPL-3.0-only
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
set "Standalone=1"
if /i "%~1"=="/after-install" set "Standalone=0"
cd /d "%~dp0" || exit /b 1
set "SystemBin=%SystemRoot%\System32"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "SystemBin=%SystemRoot%\Sysnative"
"%SystemBin%\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') { throw 'Requires native Windows ARM64.' };" ^
  "if ($env:Standalone -eq '1' -and [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SOFTWARE\maroonedog.VBoxGuestTestPending')) { throw 'PENDING: Restart Windows and run 03-Verify.cmd again.' };" ^
  "$devices=@(Get-PnpDevice -PresentOnly -Class Display | Where-Object InstanceId -like 'PCI\VEN_80EE&DEV_BEEF*');" ^
  "if ($devices.Count -ne 1) { throw ('Expected one VBoxSVGA display device. Found: '+$devices.Count) };" ^
  "$d=$devices[0];" ^
  "$svc=(Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_Service).Data;" ^
  "$inf=(Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_DriverInfPath).Data;" ^
  "Write-Host ('Display: '+$d.FriendlyName+' Status='+$d.Status+' Service='+$svc);" ^
  "Write-Host ('Active display INF: '+$inf);" ^
  "$driver=Get-CimInstance Win32_SystemDriver -Filter 'Name=''VBoxWddm''' -OperationTimeoutSec 20;" ^
  "if ($driver) { Write-Host ('VBoxWddm: '+$driver.State+' '+$driver.PathName) } else { Write-Host 'VBoxWddm not registered.' };" ^
  "if ($svc -ne 'VBoxWddm') { throw 'Windows did not select VBoxWddm. Staging alone does not install the driver.' };" ^
  "if (!$driver) { throw 'The selected device has no VBoxWddm service.' };" ^
  "if ($d.Status -ne 'OK' -or $driver.State -ne 'Running') { throw 'VBoxWddm not active.' };" ^
  "if ($driver.ServiceType -ne 'Kernel Driver' -or $driver.StartMode -eq 'Disabled') { throw 'Invalid VBoxWddm service type or disabled startup.' };" ^
  "$sys=([string]$driver.PathName).Trim().Trim([char]34);" ^
  "$sys=[Environment]::ExpandEnvironmentVariables($sys);" ^
  "if ($sys.StartsWith('\??\')) { $sys=$sys.Substring(4) };" ^
  "if ($sys -like '\SystemRoot\*') { $sys=$env:windir+$sys.Substring(11) };" ^
  "if ($sys -like 'System32\*') { $sys=$env:windir+'\'+$sys };" ^
  "if ($sys -ne ($env:windir+'\System32\drivers\VBoxWddm.sys')) { throw 'Wrong VBoxWddm service binary path.' };" ^
  "if (!$inf -or $inf -notmatch '^[a-zA-Z0-9_.-]+\.inf$') { throw 'No valid active display INF.' };" ^
  "$active=$env:windir+'\INF\'+$inf;" ^
  "function Get-DriverDigest($path) {" ^
  "  $sha=[Security.Cryptography.SHA256]::Create();" ^
  "  try { $fs=[IO.File]::OpenRead($path); try { return [BitConverter]::ToString($sha.ComputeHash($fs)) } finally { $fs.Dispose() } } finally { $sha.Dispose() }" ^
  "};" ^
  "function Compare-DriverFile($name,$path) {" ^
  "  $cd=Get-DriverDigest (Join-Path $PWD ('Wddm\'+$name));" ^
  "  if (!$cd -or (Get-DriverDigest $path) -ne $cd) { throw ('Mismatch: '+$name+' differs from this CD.') }" ^
  "};" ^
  "Select-String -LiteralPath $active -Pattern '^\s*DriverVer\s*=' | ForEach-Object { Write-Host $_.Line };" ^
  "try { Compare-DriverFile 'VBoxWddm.inf' $active } catch { throw ('Active INF differs from this CD or could not be read: '+$_.Exception.Message) };" ^
  "Compare-DriverFile 'VBoxWddm.sys' $sys;" ^
  "foreach ($n in 'VBoxDispD3D','VBoxDX','VBoxNine','VBoxSVGA','VBoxGL') {" ^
  "  Compare-DriverFile ($n+'.dll') ($env:windir+'\System32\'+$n+'.dll');" ^
  "  Compare-DriverFile ($n+'-x86.dll') ($env:windir+'\SysWOW64\'+$n+'-x86.dll')" ^
  "};" ^
  "$key=(Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_Driver).Data;" ^
  "if (!$key) { throw 'Missing display driver key.' };" ^
  "$r=Get-ItemProperty -LiteralPath ('HKLM:\SYSTEM\CurrentControlSet\Control\Class\'+$key);" ^
  "foreach ($suffix in '','-x86') {" ^
  "  $field=if ($suffix) { 'UserModeDriverNameWow' } else { 'UserModeDriverName' };" ^
  "  $names=$r.$field;" ^
  "  if ($names -isnot [string[]] -or $names.Count -ne 3 -or $names[0] -ne ('VBoxDispD3D'+$suffix+'.dll') -or $names[1] -ne ('VBoxDX'+$suffix+'.dll') -or $names[2] -ne $names[1]) { throw ('Wrong registration: '+$field) };" ^
  "  foreach ($n in 'VBoxDispD3D','VBoxDX') {" ^
  "    if ($r.InstalledDisplayDrivers -notcontains ($n+$suffix)) { throw ('Missing display driver: '+$n+$suffix) }" ^
  "  }" ^
  "};" ^
  "Write-Host ('AdapterString: '+$r.'HardwareInformation.AdapterString');" ^
  "if ($r.'HardwareInformation.AdapterString' -ne 'VirtualBox Graphics Adapter (WDDM)' -or $r.'HardwareInformation.ChipType' -ne 'VirtualBox Graphics Adapter' -or $r.'HardwareInformation.DacType' -ne 'Virtual') { throw 'Wrong display hardware information.' };" ^
  "Write-Host 'Display driver and files match. Checking certificate and catalog...';" ^
  "$c=Get-PfxCertificate -FilePath .\TestOnly.cer;" ^
  "if (!$c.Thumbprint) { throw 'Cannot read CD certificate.' };" ^
  "Write-Host ('CD signing certificate: '+$c.Thumbprint);" ^
  "$now=Get-Date;" ^
  "if ($now -lt $c.NotBefore -or $now -gt $c.NotAfter) { throw ('Outside certificate validity: '+$c.NotBefore+' - '+$c.NotAfter) };" ^
  "foreach ($store in 'Root','TrustedPublisher') {" ^
  "  if (!(Test-Path -LiteralPath ('Cert:\LocalMachine\'+$store+'\'+$c.Thumbprint))) { throw ('CD certificate missing from LocalMachine\'+$store) }" ^
  "};" ^
  "$sig=Get-AuthenticodeSignature -LiteralPath .\Wddm\VBoxWddm.cat;" ^
  "if ($sig.Status -ne 'Valid') { throw ('Catalog rejected: '+$sig.StatusMessage) };" ^
  "if ($sig.SignerCertificate.Thumbprint -ne $c.Thumbprint) { throw 'Catalog signer differs from TestOnly.cer.' };"
set "verifyRC=%errorlevel%"
if not "%verifyRC%"=="0" goto result
call .\Check-Guest.cmd /active
set "verifyRC=%errorlevel%"
:result
if not "%verifyRC%"=="0" echo NOT VERIFIED. Check the selected driver and Windows\INF\setupapi.dev.log.
if /i "%~1"=="/after-install" exit /b %verifyRC%
if "%verifyRC%"=="0" echo PASS: VBoxGuest and VBoxWddm active INFs, services, registration and 14 binaries match this CD.
pause
exit /b %verifyRC%
