# SPDX-License-Identifier: GPL-3.0-only
# Build the Windows on Arm WDDM graphics targets in a fresh runner workspace.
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
$targets = @('VBoxWddm','VBoxDispD3D','VBoxDX','VBoxNine','VBoxSVGA','VBoxGL','VBoxWddm-inf')
& kmk.exe -j 3 VBOX_ONLY_ADDITIONS=1 VBOX_WITHOUT_ADDITIONS_ISO=1 VBOX_WITH_TESTCASES= VBOX_WITHOUT_DOCS=1 VBOX_SVN_REV=175245 VBOX_VCC_WERR= @targets
if ($LASTEXITCODE -ne 0) { throw "kmk failed ($LASTEXITCODE)" }
$null = New-Item -ItemType Directory -Force build-results
foreach ($name in 'VBoxWddm.sys','VBoxDispD3D.dll','VBoxDX.dll','VBoxNine.dll','VBoxSVGA.dll','VBoxGL.dll') {
    $file = Get-ChildItem 'out\win.arm64\release' -Recurse -Filter $name -File | Select-Object -First 1
    if (!$file) { throw "Missing $name" }
    $bytes = [IO.File]::ReadAllBytes($file.FullName)
    $pe = [BitConverter]::ToInt32($bytes,60)
    if ([BitConverter]::ToUInt32($bytes,$pe) -ne 0x4550 -or [BitConverter]::ToUInt16($bytes,$pe+4) -ne 0xaa64) {
        throw "Expected ARM64 PE for $name"
    }
    Copy-Item $file.FullName build-results
}
$inf = Get-ChildItem 'out\win.arm64\release' -Recurse -Filter VBoxWddm.inf -File | Select-Object -First 1
if (!$inf) { throw 'Missing generated VBoxWddm.inf' }
Copy-Item $inf.FullName build-results
Get-FileHash build-results\* -Algorithm SHA256
