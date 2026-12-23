# SPDX-License-Identifier: GPL-3.0-only
# Run outside CI, in a fresh staging directory. No key export or certificate store changes.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][ValidatePattern('^[0-9A-Fa-f]{40}$')][string]$Thumbprint,
    [string]$SignTool = 'signtool.exe',
    [string]$Inf2Cat = 'Inf2Cat.exe'
)
$ErrorActionPreference = 'Stop'
$package = Join-Path $PSScriptRoot 'package.py'
$stage = Join-Path $PWD 'TestCD'
if ((Test-Path -LiteralPath $stage) -or (Test-Path -LiteralPath 'signed-files.json')) {
    throw 'Use a fresh staging directory.'
}
$cert = Get-Item -LiteralPath "Cert:\CurrentUser\My\$Thumbprint"
$now = Get-Date
if (!$cert.HasPrivateKey -or $now -lt $cert.NotBefore -or $now -gt $cert.NotAfter -or
    $cert.EnhancedKeyUsageList.ObjectId -notcontains '1.3.6.1.5.5.7.3.3') {
    throw 'Expected a current test code-signing certificate with a private key.'
}
function Set-TestDriverSignature([string]$Path) {
    & $SignTool sign /fd SHA256 /s My /sha1 $Thumbprint $Path
    if ($LASTEXITCODE -ne 0) { throw "SignTool failed for $Path" }
    # The staging host need not trust the test root. Check the selected signer here.
    $sig = Get-AuthenticodeSignature -LiteralPath $Path
    if ($sig.SignerCertificate.Thumbprint -ne $Thumbprint -or $sig.Status -in 'NotSigned','HashMismatch') {
        throw "Missing or incorrect signature on $Path"
    }
}
& python.exe -B $package prepare $Source
if ($LASTEXITCODE -ne 0) { throw 'Invalid Windows ARM64 artifact.' }
[IO.File]::WriteAllBytes((Join-Path $stage 'TestOnly.cer'), $cert.RawData)
Set-TestDriverSignature (Join-Path $stage 'VBoxDrvInst.exe')
foreach ($name in 'Guest','Wddm') {
    $dir = Join-Path $stage $name
    foreach ($file in Get-ChildItem -LiteralPath $dir -File) {
        if ($file.Extension -in '.exe','.sys','.dll') { Set-TestDriverSignature $file.FullName }
    }
    & $Inf2Cat "/driver:$dir" /os:10_NI_ARM64,10_GE_ARM64 /uselocaltime
    if ($LASTEXITCODE -ne 0) { throw "Inf2Cat failed for $dir" }
    # Inf2Cat may lowercase the catalog name. Keep the ISO inventory canonical.
    $cat = "VBox$name.cat"
    $generated = @(Get-ChildItem -LiteralPath $dir -Filter '*.cat' -File)
    if ($generated.Count -ne 1 -or $generated[0].Name -ne $cat) { throw "Expected $cat" }
    if ($generated[0].Name -cne $cat) {
        Rename-Item -LiteralPath $generated[0].FullName -NewName 'catalog.tmp'
        Rename-Item -LiteralPath (Join-Path $dir 'catalog.tmp') -NewName $cat
    }
    Set-TestDriverSignature (Join-Path $dir $cat)
}
& python.exe -B $package record $stage
if ($LASTEXITCODE -ne 0) { throw 'Could not validate the signed packages.' }
Write-Host "Test certificate $Thumbprint. Both catalogs ready for assemble.py."
