@echo off
rem SPDX-License-Identifier: GPL-3.0-only
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
cd /d "%~dp0" || exit /b 1
set "SystemBin=%SystemRoot%\System32"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "SystemBin=%SystemRoot%\Sysnative"
"%SystemBin%\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') { throw 'Requires native Windows ARM64.' };" ^
  "$user=[Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent());" ^
  "if (!$user.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run 02-Install.cmd as administrator.' };" ^
  "if (!(Test-Path -LiteralPath ($env:windir+'\System32\drivers\VBoxGuest.sys') -PathType Leaf)) { throw 'Base Guest Additions driver missing.' };" ^
  "$base=Get-CimInstance Win32_SystemDriver -Filter 'Name=''VBoxGuest''' -OperationTimeoutSec 20;" ^
  "if (!$base -or $base.State -ne 'Running' -or $base.StartMode -eq 'Disabled') { throw 'Base Guest Additions service VBoxGuest is missing, disabled or stopped.' };" ^
  "foreach ($f in 'VBoxDrvInst.exe','03-Verify.cmd','TestOnly.cer','Wddm\VBoxWddm.cat','Wddm\VBoxWddm.inf') {" ^
  "  if (!(Test-Path -LiteralPath $f -PathType Leaf)) { throw ('Required file missing: '+$f) }" ^
  "};" ^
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
  "if ($sig.SignerCertificate.Thumbprint -ne $c.Thumbprint) { throw 'Catalog signer differs from TestOnly.cer.' };" ^
  "$exe=Get-AuthenticodeSignature -LiteralPath .\VBoxDrvInst.exe;" ^
  "if ($exe.Status -ne 'Valid' -or $exe.SignerCertificate.Thumbprint -ne $c.Thumbprint) { throw 'Installer signature rejected or does not match TestOnly.cer.' };" ^
  "$devices=@(Get-PnpDevice -PresentOnly -Class Display | Where-Object InstanceId -like 'PCI\VEN_80EE&DEV_BEEF*');" ^
  "if ($devices.Count -ne 1) { throw ('Expected one VBoxSVGA display device. Found: '+$devices.Count) }"
if not "%errorlevel%"=="0" goto failed
echo TEST VM ONLY. Confirm test signing is already active and a snapshot exists.
"%SystemBin%\choice.exe" /c YN /m "Install test WDDM driver"
if not "%errorlevel%"=="1" exit /b 1
"%~dp0VBoxDrvInst.exe" install --require-wddm --inf-file "%~dp0Wddm\VBoxWddm.inf"
set "installRC=%errorlevel%"
echo VBoxDrvInst exit code: %installRC%
rem VBoxDrvInst returns VBOXDRVINSTEXITCODE_REBOOT_NEEDED (RTEXITCODE_END = 5).
if "%installRC%"=="5" goto pending
if not "%installRC%"=="0" goto failed
call .\03-Verify.cmd /after-install
if not "%errorlevel%"=="0" goto failed
echo Selected driver verified. Restart Windows and run 03-Verify.cmd again.
pause
exit /b 0
:pending
echo PENDING: Restart required. Selection and registration are NOT verified.
echo After restarting Windows run 03-Verify.cmd. Only PASS confirms the checks.
pause
exit /b 3010
:failed
echo Stopped. NOT VERIFIED. Do not continue. See the error above and Windows\INF\setupapi.dev.log.
pause
exit /b 1
