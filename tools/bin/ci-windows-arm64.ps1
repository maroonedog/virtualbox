# SPDX-License-Identifier: GPL-3.0-only
# Build the Windows on Arm Guest Additions device and graphics packages.
$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
if ($root.Contains(' ') -or (Test-Path AutoConfig.kmk) -or (Test-Path LocalConfig.kmk)) {
    throw 'Use a fresh source directory without spaces.'
}
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (!$vs) { throw 'Visual Studio ARM64 toolchain missing' }
$ver = (Get-Content "$vs\VC\Auxiliary\Build\Microsoft.VCToolsVersion.default.txt" -Raw).Trim()
$vc = "$vs\VC\Tools\MSVC\$ver"
$kit = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots').KitsRoot10
$sdk = Get-ChildItem "$kit\Include" -Directory | Where-Object {
    (Test-Path "$($_.FullName)\km\ntddk.h") -and (Test-Path "$kit\Lib\$($_.Name)\km\arm64\ntoskrnl.lib")
} | Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1 -ExpandProperty Name
if (!$sdk) { throw 'ARM64 WDK and matching SDK required' }
Write-Host "MSVC $ver   SDK/WDK $sdk"
$null = New-Item -ItemType Junction -Path "$root\ci-vc" -Target $vc
$null = New-Item -ItemType Junction -Path "$root\ci-kit" -Target $kit
# An x64 assembler is required for the host-side build tools even on Arm targets.
$nasm = "$env:ProgramFiles\NASM"
if (!(Test-Path "$nasm\nasm.exe") -and !(Get-Command nasm.exe -ErrorAction SilentlyContinue)) {
    & choco install nasm --yes --no-progress
    if ($LASTEXITCODE -ne 0) { throw 'NASM installation failed' }
}
$env:Path = "$nasm;$env:Path"
& nasm.exe -v
& python.exe --version
# Run host-side fault injection before the cross-build without changing its environment.
$vcvars = "$vs\VC\Auxiliary\Build\vcvars64.bat"
& cmd.exe /d /s /c "call ""$vcvars"" >nul && python.exe src\VBox\Additions\win\Graphics\Video\mp\wddm\testcase\tstModeRejection.py && python.exe src\VBox\Additions\win\Graphics\Video\mp\wddm\testcase\tstVidPnReport.py && python.exe src\VBox\Additions\win\Graphics\Video\mp\wddm\testcase\tstDmaSubmission.py"
if ($LASTEXITCODE) { throw 'WDDM mode registration, display reporting or DMA submission tests failed' }
& cmd.exe /d /s /c "call ""$vcvars"" >nul && python.exe src\VBox\Additions\3D\win\VBoxNine\testcase\tstNineRendering.py && python.exe src\VBox\Additions\3D\win\VBoxNine\testcase\tstNineTransferProbe.py && python.exe src\VBox\Additions\3D\win\VBoxNine\testcase\tstNineMipProbe.py && python.exe src\VBox\Additions\3D\win\VBoxSVGA\testcase\tstWddmFenceSubmission.py"
if ($LASTEXITCODE) { throw 'VBoxNine rendering or transfer tests failed' }
$llvm = "$vs\VC\Tools\Llvm"
if (Test-Path "$llvm\x64\bin\clang.exe") {
    $null = New-Item -ItemType Junction -Path "$root\ci-llvm" -Target $llvm
} else {
    $null = New-Item -ItemType Directory -Path "$root\ci-llvm"
    $clang = (Get-Command clang.exe).Source
    $null = New-Item -ItemType Junction -Path "$root\ci-llvm\x64" -Target (Split-Path (Split-Path $clang))
}
$env:KBUILD_PATH = "$root\kBuild\kBuild"
$env:KBUILD_DEVTOOLS = "$root\tools"
$env:KBUILD_HOST = 'win'
$env:KBUILD_HOST_ARCH = 'amd64'
$env:KBUILD_TARGET = 'win'
$env:KBUILD_TARGET_ARCH = 'arm64'
$env:KBUILD_TYPE = 'release'
$env:Path = "$env:KBUILD_PATH\bin\win.amd64;$root\ci-vc\bin\Hostx64\x64;$root\ci-kit\bin\$sdk\x64;$env:Path"
$prefix = $root.Replace('\','/')
@"
VBOX_OSE := 1
VBOX_VCC_TOOL_STEM := VCC143
VBOX_WITH_NEW_VCC := 1
VBOX_BLD_PYTHON := python.exe
DONT_USE_YASM := 1
TOOL_NASM_AS := nasm.exe
PATH_TOOL_VCC143-CLANGXX_LLVM := $prefix/ci-llvm
PATH_TOOL_VCC143 := $prefix/ci-vc
PATH_TOOL_VCC143X86 := $prefix/ci-vc
PATH_TOOL_VCC143AMD64 := $prefix/ci-vc
PATH_TOOL_VCC143ARM64 := $prefix/ci-vc
PATH_SDK_WINSDK10 := $prefix/ci-kit
SDK_WINSDK10_VERSION := $sdk
"@ | Set-Content -Encoding ascii AutoConfig.kmk
$options = @('-j', '4', 'VBOX_ONLY_ADDITIONS=1', 'VBOX_WITHOUT_ADDITIONS_ISO=1', 'VBOX_WITH_TESTCASES=', 'VBOX_WITHOUT_DOCS=1', 'VBOX_SVN_REV=175245', 'VBOX_VCC_WERR=')
function Save-DriverBinary([string]$name, [string]$dest, [switch]$Wow64) {
    $tree = if ($Wow64) { 'amd64' } else { 'arm64' }
    $machine = if ($Wow64) { 0x14c } else { 0xaa64 }
    $file = Get-ChildItem "out\win.$tree\release" -Recurse -Filter $name -File | Select-Object -First 1
    if (!$file) { throw "Missing $name" }
    $bytes = [IO.File]::ReadAllBytes($file.FullName)
    $pe = [BitConverter]::ToInt32($bytes,60)
    if ([BitConverter]::ToUInt32($bytes,$pe) -ne 0x4550 -or [BitConverter]::ToUInt16($bytes,$pe+4) -ne $machine) {
        throw ("Expected PE machine 0x{0:x} for {1}" -f $machine, $name)
    }
    Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $dest $name)
}

# Check the CD entry points without elevating, installing a driver or changing trust.
& python.exe -B tools\bin\ga-arm64\test_package.py
if ($LASTEXITCODE -ne 0) { throw 'Guest Additions packaging regression tests failed' }
& python.exe -B tools\bin\ga-arm64\test_install.py
if ($LASTEXITCODE -ne 0) { throw 'Guest Additions installer regression tests failed' }

# The CD must run the installer built from this revision, not the stock
# helper embedded in the signed Oracle base package.
# VBoxDrvInstGuest_NAME is VBoxDrvInst. Request the installed file listed
# in VBOX_WINDOWS_ADDITIONS_OTHER_FILES, not the internal program variable.
$installer = "$prefix/out/win.arm64/release/bin/additions/VBoxDrvInst.exe"
& kmk.exe @options VBOX_WDDM_ARM64_PACKAGE_X86=1 $installer
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $installer -PathType Leaf)) {
    & kmk.exe @options -pn $installer 2>&1 | Select-String 'VBoxDrvInst(Guest)?(\.exe)?:|^VBoxDrvInstGuest_0_|^PATH_STAGE_BIN ' | Select-Object -First 30
    throw 'ARM64 driver installer build failed'
}

# VBoxGuest.inf also installs VBoxControl.exe and VBoxTray.exe in System32.
# Collect all three from the ARM64 tree before switching to WOW64 targets.
& kmk.exe @options VBOX_WDDM_ARM64_PACKAGE_X86=1 VBoxGuest VBoxGuest-inf VBoxControl VBoxTray
if ($LASTEXITCODE -ne 0) { throw "VBoxGuest package build failed ($LASTEXITCODE)" }
$null = New-Item -ItemType Directory -Path build-results\Guest
foreach ($name in 'VBoxGuest.sys','VBoxControl.exe','VBoxTray.exe') {
    Save-DriverBinary $name 'build-results\Guest'
}
$guestInf = Get-ChildItem 'out\win.arm64\release' -Recurse -Filter VBoxGuest.inf -File | Select-Object -First 1
if (!$guestInf) { throw 'Missing generated VBoxGuest.inf' }
Copy-Item -LiteralPath $guestInf.FullName -Destination build-results\Guest

# Build the modified driver targets. Keep their output separate from a complete package.
& kmk.exe @options VBOX_WDDM_ARM64_PACKAGE_X86=1 VBoxWddm VBoxDispD3D VBoxDX VBoxWddm-inf
if ($LASTEXITCODE -ne 0) { throw "WDDM build failed ($LASTEXITCODE)" }
$null = New-Item -ItemType Directory -Force verified-components
foreach ($name in 'VBoxWddm.sys','VBoxDispD3D.dll','VBoxDX.dll') {
    Save-DriverBinary $name 'verified-components'
}
Get-FileHash verified-components\* -Algorithm SHA256
& python.exe -m pip install --disable-pip-version-check --target "$root\ci-python" Mako==1.3.10 PyYAML==6.0.2 packaging==24.2
if ($LASTEXITCODE -ne 0) { throw 'Mesa Python dependencies failed' }
$env:PYTHONPATH = "$root\ci-python"
if (!(Get-Command win_bison.exe -ErrorAction SilentlyContinue)) {
    & choco install winflexbison3 --yes --no-progress
    if ($LASTEXITCODE -ne 0) { throw 'WinFlexBison installation failed' }
}
# Reuse the amd64 build's existing WOW64 targets, including the x86 Mesa
# libraries and DLL name selection. Never stage an amd64 miniport or INF.
$mesaOptions = @('TOOL_BISON_YACC=win_bison.exe', 'TOOL_FLEX_LEX=win_flex.exe')
$wowTargets = 'VBoxDispD3D-x86','VBoxDX-x86','VBoxNine-x86','VBoxSVGA-x86','VBoxGL-x86'
# Both trees generate Mesa sources under the unsuffixed target directory.
foreach ($arch in 'amd64','arm64') {
    $null = New-Item -ItemType Directory -Force "out\win.$arch\release\obj\VBoxMesaGalliumAuxLib\mesa-24.0.2\src\gallium\auxiliary"
}
& kmk.exe @options @mesaOptions KBUILD_TARGET_ARCH=amd64 @wowTargets
if ($LASTEXITCODE -ne 0) { throw "WOW64 graphics build failed ($LASTEXITCODE)" }
foreach ($target in $wowTargets) {
    Save-DriverBinary "$target.dll" 'verified-components' -Wow64
}
& kmk.exe @options @mesaOptions VBOX_WDDM_ARM64_PACKAGE_X86=1 VBoxNine VBoxSVGA VBoxGL
if ($LASTEXITCODE -ne 0) { throw "Mesa build failed ($LASTEXITCODE)" }
$null = New-Item -ItemType Directory -Path build-results\Wddm
Copy-Item verified-components\* build-results\Wddm
Save-DriverBinary 'VBoxDrvInst.exe' 'build-results'
foreach ($name in 'VBoxNine.dll','VBoxSVGA.dll','VBoxGL.dll') {
    Save-DriverBinary $name 'build-results\Wddm'
}
$inf = Get-ChildItem 'out\win.arm64\release' -Recurse -Filter VBoxWddm.inf -File | Select-Object -First 1
if (!$inf) { throw 'Missing generated VBoxWddm.inf' }
Copy-Item $inf.FullName build-results\Wddm
$driverInf = Get-Content build-results\Wddm\VBoxWddm.inf -Raw
# D3D version slots share VBoxDX, but the installed driver inventory lists each DLL once.
foreach ($key in 'InstalledDisplayDrivers','UserModeDriverName','UserModeDriverNameWow') {
    if ([regex]::Matches($driverInf, "(?im)^HKR,,\s*$key,").Count -ne 1) {
        throw "Expected a single INF registration for $key"
    }
}
foreach ($entry in 'HardwareInformation.AdapterString, %REG_SZ%, %VBoxWDDM.SvcDesc%',
                    'HardwareInformation.ChipType, %REG_SZ%, "VirtualBox Graphics Adapter"',
                    'HardwareInformation.DacType, %REG_SZ%, "Virtual"',
                    'NTARM64.6.0','VBoxWDDM.Display_wow64  = 10,SysWow64',
                    'InstalledDisplayDrivers, %REG_MULTI_SZ%, VBoxDispD3D, VBoxDX, VBoxDispD3D-x86, VBoxDX-x86',
                    'UserModeDriverNameWow,   %REG_MULTI_SZ%, VBoxDispD3D-x86.dll, VBoxDX-x86.dll, VBoxDX-x86.dll',
                    'OpenGLDriverNameWoW, %REG_MULTI_SZ%, VBoxGL-x86') {
    if (!$driverInf.Contains($entry)) { throw "Missing ARM64/WOW64 INF setting: $entry" }
}
foreach ($target in $wowTargets) {
    if (!$driverInf.Contains("$target.dll,,,") -or !$driverInf.Contains("$target.dll = 1")) {
        throw "Missing copy or source entry for $target"
    }
}
$revision = $env:GITHUB_SHA
if (!$revision) { $revision = git rev-parse HEAD }
& python.exe -B tools\bin\ga-arm64\package.py build-record build-results --commit $revision
if ($LASTEXITCODE -ne 0) { throw 'Incomplete or inconsistent ARM64 Guest Additions artifact' }
Get-FileHash build-results\build-files.json -Algorithm SHA256 | Select-Object -ExpandProperty Hash
