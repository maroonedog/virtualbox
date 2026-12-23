@echo off
rem SPDX-License-Identifier: GPL-3.0-only
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
set "guestRC="
cd /d "%~dp0" || exit /b 1
set "SystemBin=%SystemRoot%\System32"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "SystemBin=%SystemRoot%\Sysnative"
"%SystemBin%\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') { throw 'Requires native Windows ARM64.' };" ^
  "$user=[Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent());" ^
  "if (!$user.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run 02-Install.cmd as administrator.' };" ^
  "foreach ($f in 'VBoxDrvInst.exe','03-Verify.cmd','Check-Guest.cmd','TestOnly.cer','Guest\VBoxGuest.inf','Guest\VBoxGuest.sys','Guest\VBoxGuest.cat','Guest\VBoxControl.exe','Guest\VBoxTray.exe','Wddm\VBoxWddm.cat','Wddm\VBoxWddm.inf') {" ^
  "  if (!(Test-Path -LiteralPath $f -PathType Leaf)) { throw ('Required file missing: '+$f) }" ^
  "};" ^
  "if ([Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SOFTWARE\maroonedog.VBoxGuestTestPending')) { throw 'Restart Windows before running the installer again.' };" ^
  "foreach ($n in 'VBoxWddm.sys','VBoxDispD3D.dll','VBoxDX.dll','VBoxNine.dll','VBoxSVGA.dll','VBoxGL.dll','VBoxDispD3D-x86.dll','VBoxDX-x86.dll','VBoxNine-x86.dll','VBoxSVGA-x86.dll','VBoxGL-x86.dll') {" ^
  "  if (!(Test-Path -LiteralPath ('Wddm\'+$n) -PathType Leaf)) { throw ('Required file missing: '+$n) }" ^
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
call .\Check-Guest.cmd /preflight
if not "%errorlevel%"=="0" goto failed
echo TEST VM ONLY. Confirm test signing is already active and a snapshot exists.
"%SystemBin%\choice.exe" /c YN /m "Install test VBoxGuest and WDDM drivers"
if not "%errorlevel%"=="1" exit /b 1
rem An in-use SYS can be renamed while its old image is still loaded.
rem Record the start of the update until a full guest restart unloads HKLM.
"%SystemBin%\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$mutex=[Threading.Mutex]::new($false,'Global\maroonedog.VBoxGuestTestUpdate');" ^
  "try {" ^
  "  if (!$mutex.WaitOne(0)) { throw 'Another Guest Additions update is starting.' };" ^
  "  try {" ^
  "    if (Test-Path -LiteralPath 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\maroonedog.VBoxGuestTestPending') { throw 'Another update started. Restart Windows before retrying.' };" ^
  "    $marker=[Microsoft.Win32.Registry]::LocalMachine.CreateSubKey('SOFTWARE\maroonedog.VBoxGuestTestPending',$true,[Microsoft.Win32.RegistryOptions]::Volatile);" ^
  "    if (!$marker) { throw 'Could not mark the pending restart.' }; $marker.Close()" ^
  "  } finally { $mutex.ReleaseMutex() }" ^
  "} finally { $mutex.Dispose() }"
if not "%errorlevel%"=="0" goto failed
echo Updating VBoxGuest first...
"%~dp0VBoxDrvInst.exe" install --inf-file "%~dp0Guest\VBoxGuest.inf"
set "guestRC=%errorlevel%"
echo VBoxGuest installer exit code: %guestRC%
if "%guestRC%"=="5" goto display
if not "%guestRC%"=="0" goto failed
rem Code 0 can include staging only. Require actual device selection before continuing.
call .\Check-Guest.cmd /active
if not "%errorlevel%"=="0" goto failed
:display
echo Updating VBoxWddm...
"%~dp0VBoxDrvInst.exe" install --require-wddm --inf-file "%~dp0Wddm\VBoxWddm.inf"
set "installRC=%errorlevel%"
echo VBoxWddm installer exit code: %installRC%
rem VBoxDrvInst returns VBOXDRVINSTEXITCODE_REBOOT_NEEDED (RTEXITCODE_END = 5).
if "%installRC%"=="5" goto pending
if not "%installRC%"=="0" goto failed
if "%guestRC%"=="5" goto pending
call .\03-Verify.cmd /after-install
if not "%errorlevel%"=="0" goto failed
echo Selected drivers verified. Restart Windows and run 03-Verify.cmd again.
pause
exit /b 0
:pending
echo PENDING: Restart required. Selection and registration are NOT verified.
echo After restarting Windows run 03-Verify.cmd. Only PASS confirms the checks.
pause
exit /b 3010
:failed
if defined guestRC echo The VM may be partially updated. Do not retry blindly.
echo Stopped. NOT VERIFIED. Do not continue. See the error above and Windows\INF\setupapi.dev.log.
pause
exit /b 1
