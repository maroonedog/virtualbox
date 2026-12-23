# SPDX-License-Identifier: GPL-3.0-only
"""Test inventory and staging with inert PE headers, source INFs and mocked signing tools."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import package
import assemble

HERE = Path(__file__).resolve().parent
ADDITIONS = HERE.parents[2] / 'src/VBox/Additions'


def fixture_inf(path):
    text = path.read_text('ascii')
    text = text.replace('@COMMA-NT-ARCH@', ',NTARM64').replace('@DOT-NT-ARCH@', '.NTARM64')
    text = re.sub(r'^;edit-DriverVer.*', 'DriverVer = 12/23/2026,7.2.22.25245 ; r175245', text, flags=re.M)
    return re.sub(r'^(?:;wow64 +)?;(dispd3d|dispdx|mesa3d) +', '', text, flags=re.M)


def header(machine):
    return b'MZ' + bytes(58) + (64).to_bytes(4, 'little') + b'PE\0\0' + machine.to_bytes(2, 'little')


class KernelLinkTest(unittest.TestCase):
    def test_arm64_interlocked_runtime(self):
        # MSVC can emit out-of-line _Interlocked calls in RuntimeGuestR0.
        # Both native drivers link with -NoD and need the ARM64 kernel CRT.
        for target, directory in [('VBoxGuest', 'common/VBoxGuest'), ('VBoxWddm', 'win/Graphics/Video/mp')]:
            with self.subTest(target=target):
                text = (ADDITIONS / directory / 'Makefile.kmk').read_text(encoding='utf-8')
                lines = text.replace('\\\n', ' ').splitlines()
                libs = [word for line in lines if re.match(r'^\s*' + target + r'_LIBS\.arm64\s*\+?=', line)
                        for word in line.partition('#')[0].split()]
                self.assertIn('$(PATH_SDK_$(VBOX_WINDDK_GST)_LIB.$(KBUILD_TARGET_ARCH))/libcntpr.lib', libs)
                self.assertTrue(any(lib.endswith('/BufferOverflowFastFailK.lib') for lib in libs))


class PackageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='GA staging ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'build-results'
        self.stage = self.root / 'TestCD'
        self.source.mkdir()
        (self.source / package.HELPER).write_bytes(header(0xaa64))
        templates = {'Guest': 'common/VBoxGuest/win/VBoxGuest.inf',
                     'Wddm': 'win/Graphics/Video/mp/wddm/VBoxWddm.inf'}
        for folder, (name, _, binaries) in package.PACKAGES.items():
            output = self.source / folder
            output.mkdir()
            (output / (name + '.inf')).write_text(fixture_inf(ADDITIONS / templates[folder]), 'ascii')
            for filename in binaries:
                (output / filename).write_bytes(header(0x14c if filename.endswith('-x86.dll') else 0xaa64))

        with contextlib.redirect_stdout(io.StringIO()):
            package.record_build(self.source, 'a' * 40)

    def test_different_build_same_version(self):
        path = self.source / 'Guest/VBoxGuest.sys'
        path.write_bytes(path.read_bytes() + b'different build')
        with self.assertRaisesRegex(ValueError, 'differ from the build record'):
            package.prepare(self.source, self.stage)
        self.assertFalse(self.stage.exists())

    def mock_signed(self):
        package.prepare(self.source, self.stage)
        for folder in ('Guest', 'Wddm'):
            (self.stage / folder / ('VBox' + folder + '.cat')).write_bytes(b'fixture')
        (self.stage / 'TestOnly.cer').write_bytes(b'public fixture')
        (self.root / package.MANIFEST).write_text(json.dumps(package.inventory(self.stage)), 'ascii')

    def test_inventory(self):
        self.mock_signed()
        hashes = package.check_staged(self.stage)
        self.assertEqual(len(hashes), 20)
        for name in ('VBoxGuest.sys', 'VBoxGuest.inf', 'VBoxGuest.cat', 'VBoxTray.exe', 'VBoxControl.exe'):
            self.assertIn('Guest/' + name, hashes)
        self.assertIn('Wddm/VBoxDX-x86.dll', hashes)
        self.assertIn('Wddm/VBoxWddm.cat', hashes)
        self.assertNotIn(b'\nCatalogFile=', (self.source / 'Guest/VBoxGuest.inf').read_bytes())
        with self.assertRaises(FileExistsError):
            package.prepare(self.source, self.stage)
        for name in hashes:
            with self.subTest(missing=name):
                file = self.stage / name
                data = file.read_bytes()
                file.unlink()
                with self.assertRaises(ValueError):
                    package.check_staged(self.stage)
                file.write_bytes(data)

    def test_iso_inventory_and_readback(self):
        # Only record file operations. This does not create an ISO.
        class RecordingCD:
            def __init__(self):
                self.dirs = {}
                self.paths = {}

            def add_directory(self, iso_path, joliet_path):
                self.dirs[joliet_path] = iso_path

            def add_file(self, source, iso_path, joliet_path):
                self.paths[joliet_path] = Path(source).read_bytes()

            def get_file_from_iso_fp(self, buf, joliet_path):
                buf.write(self.paths[joliet_path])

        self.mock_signed()
        for filename in package.CD_FILES:
            (self.stage / filename).write_bytes(filename.encode())
        cd = RecordingCD()
        files = assemble.add_payload(cd, self.stage, package.check_staged(self.stage))
        self.assertEqual(cd.dirs, {'/Guest': '/GUEST', '/Wddm': '/WDDM'})
        self.assertEqual(len(files), 26)
        self.assertIn('/Check-Guest.cmd', files)
        self.assertIn('/Guest/VBoxGuest.sys', files)
        self.assertIn('/Guest/VBoxGuest.cat', files)
        self.assertIn('/Wddm/VBoxWddm.cat', files)
        assemble.verify_payload(cd, files)
        cd.paths['/Guest/VBoxGuest.sys'] = b'wrong driver'
        with self.assertRaisesRegex(ValueError, 'VBoxGuest.sys'):
            assemble.verify_payload(cd, files)

    def test_architecture(self):
        for name in ['Guest/VBoxGuest.sys', 'Guest/VBoxTray.exe', 'Guest/VBoxControl.exe',
                     'VBoxDrvInst.exe', 'Wddm/VBoxNine-x86.dll']:
            file = self.source / name
            data = file.read_bytes()
            for machine in (0x8664, 0xaa64 if '-x86' in name else 0x14c):
                with self.subTest(name=name, machine=machine):
                    file.write_bytes(header(machine))
                    with self.assertRaisesRegex(ValueError, 'architecture'):
                        package.validate(self.source)
            file.write_bytes(data)

    def test_guest_models_separate_from_install(self):
        path = self.source / 'Guest/VBoxGuest.inf'
        text = path.read_text('ascii')
        # A merged Models/DDInstall section used to pass validation and
        # produced three Inf2Cat warnings (22.9.3) during test signing.
        self.assertIn('[VBoxGuestModels.NTARM64]', text)
        self.assertIn('[VBoxGuest.NTARM64]', text)
        package.validate(self.source)
        for bad in (text.replace('[VBoxGuest.NTARM64]', '').replace('VBoxGuestModels', 'VBoxGuest'),
                    text.replace('[VBoxGuest.NTARM64]', 'CopyFiles=VBoxGuest_CopyFiles\n[VBoxGuest.NTARM64]'),
                    text.replace('%ORACLE%=VBoxGuestModels,', '%ORACLE%=VBoxGuest,')):
            path.write_text(bad, 'ascii')
            with self.assertRaisesRegex(ValueError, 'Models section'):
                package.validate(self.source)

    def test_wrong_inf(self):
        file = self.source / 'Guest/VBoxGuest.inf'
        text = file.read_text('ascii')
        for original, bad in [('NTARM64', 'NTAMD64'), ('DEV_cafe', 'DEV_beef'), ('VBoxControl.exe = 1', ''),
                              ('25245', '25244'), ('%12%', '%11%'), ('[Version]', '[Version]\nCatalogFile=old.cat')]:
            with self.subTest(original=original):
                self.assertIn(original, text)
                file.write_text(text.replace(original, bad), 'ascii')
                with self.assertRaises(ValueError):
                    package.validate(self.source)

    def test_mixed_or_extra(self):
        self.mock_signed()
        for name in ('Guest/VBoxGuest.sys', 'Guest/VBoxGuest.cat', 'TestOnly.cer', 'VBoxDrvInst.exe'):
            path = self.stage / name
            data = path.read_bytes()
            path.write_bytes(data + b'changed')
            with self.assertRaisesRegex(ValueError, 'changed after signing'):
                package.check_staged(self.stage)
            path.write_bytes(data)
        for name in ('key.pfx', 'Guest/unexpected.dll', 'Wddm/VBoxGuest.sys'):
            path = self.stage / name
            path.write_bytes(b'inert')
            with self.assertRaises(ValueError):
                package.check_staged(self.stage)
            path.unlink()

    @unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh.exe'), 'Requires PowerShell 7 on Windows')
    def test_signing_order(self):
        script = (HERE / 'stage.ps1').read_text('ascii')
        # Replace every external operation. Keep the actual staging and tool ordering.
        start = script.index('$cert = Get-Item')
        end = script.index('$now = Get-Date')
        script = script[:start] + r"""
$cert = [pscustomobject]@{HasPrivateKey=$true; NotBefore=(Get-Date).AddDays(-1);
    NotAfter=(Get-Date).AddDays(1); RawData=[byte[]](1,2,3);
    EnhancedKeyUsageList=@([pscustomobject]@{ObjectId='1.3.6.1.5.5.7.3.3'})}
function Invoke-MockSign {
    $file = $args[-1]
    Add-Content -LiteralPath order.txt -Value (Split-Path $file -Leaf)
    $global:LASTEXITCODE = 0
}
function Invoke-MockCat {
    $dir = $args[0].Substring(8)
    $name = 'VBox' + (Split-Path $dir -Leaf) + '.cat'
    Set-Content -LiteralPath (Join-Path $dir $name.ToLowerInvariant()) -Value 'fixture'
    $global:LASTEXITCODE = 0
}
function Get-AuthenticodeSignature { [pscustomobject]@{SignerCertificate=@{Thumbprint=$Thumbprint};Status='Valid'} }
""" + script[end:]
        (self.root / 'mock.ps1').write_text(script, 'ascii')
        shutil.copyfile(HERE / 'package.py', self.root / 'package.py')
        proc = subprocess.run(['pwsh.exe', '-NoProfile', '-NonInteractive', '-File', 'mock.ps1',
                               '-Source', str(self.source), '-Thumbprint', 'A' * 40,
                               '-SignTool', 'Invoke-MockSign', '-Inf2Cat', 'Invoke-MockCat'],
                              cwd=self.root, capture_output=True, text=True, timeout=45)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        order = (self.root / 'order.txt').read_text().splitlines()
        self.assertEqual(order[0], 'VBoxDrvInst.exe')
        self.assertEqual(len(order), 17)
        for name, _, binaries in package.PACKAGES.values():
            for file in binaries:
                self.assertLess(order.index(file), order.index(name + '.cat'))
        package.check_staged(self.stage)


if __name__ == '__main__':
    unittest.main()
