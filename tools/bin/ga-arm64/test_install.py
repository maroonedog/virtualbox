# SPDX-License-Identifier: GPL-3.0-only
"""Exercise real cmd.exe and Windows PowerShell. Never invoke an installer or modify the registry."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PREFLIGHT = '02-Install.cmd'
VERIFY = '03-Verify.cmd'


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise AssertionError('Unexpected command: ' + old)
    return text.replace(old, new)


def fixture(name, case):
    text = (HERE / name).read_text('ascii')
    # Substitute external Windows inputs only. Keep all comparisons and exit handling.
    def sub(old, new):
        nonlocal text
        text = replace_once(text, old, new)

    sub('$env:PROCESSOR_ARCHITECTURE', "'ARM64'")
    text = text.replace('$env:windir', '$env:QA_WINDOWS')
    device = r"[pscustomobject]@{InstanceId='PCI\VEN_80EE&DEV_BEEF&TEST';Status='OK'}"
    sub('Get-PnpDevice -PresentOnly -Class Display',
        {'no-device': '$null', 'two-devices': device + ',' + device, 'cim-error': "throw 'access denied'"}.get(case, device))
    if name == PREFLIGHT:
        sub('$user.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)',
            '$false' if case == 'not-admin' else '$true')
    guest = "[pscustomobject]@{State='" + ('Stopped' if case == 'base-stopped' else 'Running') + "';StartMode='System'}"
    sub("Get-CimInstance Win32_SystemDriver -Filter 'Name=''VBoxGuest''' -OperationTimeoutSec 20",
        '$null' if case == 'base-absent' else guest)
    sub(r'Get-PfxCertificate -FilePath .\TestOnly.cer',
            "[pscustomobject]@{Thumbprint='test';NotBefore=(Get-Date).AddDays(-1);NotAfter=(Get-Date).AddDays("
            + ('-1' if case == 'expired' else '1') + ')}')
    sub(r"Test-Path -LiteralPath ('Cert:\LocalMachine\'+$store+'\'+$c.Thumbprint)", "($store -ne '"+case+"')")
    sub(r'Get-AuthenticodeSignature -LiteralPath .\Wddm\VBoxWddm.cat',
            "[pscustomobject]@{Status='" + ('NotTrusted' if case == 'bad-cat' else 'Valid')
            + "';SignerCertificate=@{Thumbprint='" + ('other' if case == 'wrong-signer' else 'test') + "'}}")
    if name == PREFLIGHT:
        sub(r'"%SystemBin%\choice.exe" /c YN /m "Install test WDDM driver"',
            'cmd.exe /d /c exit ' + ('2' if case == 'cancel' else '1'))
        sub(r'Get-AuthenticodeSignature -LiteralPath .\VBoxDrvInst.exe',
            "[pscustomobject]@{Status='" + ('NotTrusted' if case == 'bad-exe' else 'Valid')
            + "';SignerCertificate=@{Thumbprint='" + ('other' if case == 'wrong-exe' else 'test') + "'}}")
        sub(r'"%~dp0VBoxDrvInst.exe" install --require-wddm --inf-file "%~dp0Wddm\VBoxWddm.inf"',
            'echo PNP-MOCK\ncmd.exe /d /c exit %QA_RC%')
        if 'pnputil.exe' in text.lower() or '--require-wddm' in text.lower() or '/add-driver' in text.lower():
            raise AssertionError('Unsafe test fixture')
    else:
        for key, value in [('Service', 'BasicDisplay' if case == 'other' else 'VBoxWddm'),
                           ('DriverInfPath', 'oem42.inf'), ('Driver', '0000')]:
            sub('(Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_'+key+').Data',
                "'"+value+"'")
        state = 'Stopped' if case == 'stopped' else 'Running'
        driver = ("[pscustomobject]@{State='" + state + "';PathName='\\SystemRoot\\System32\\drivers\\"
                  + ('old.sys' if case == 'wrong-path' else 'VBoxWddm.sys') + "'}")
        driver = driver[:-1] + ";ServiceType='Kernel Driver';StartMode='Manual'}"
        if case == 'disabled':
            driver = driver.replace('Manual', 'Disabled')
        if case == 'wrong-type':
            driver = driver.replace('Kernel Driver', 'Adapter')
        sub("Get-CimInstance Win32_SystemDriver -Filter 'Name=''VBoxWddm''' -OperationTimeoutSec 20",
            '$null' if case == 'unregistered' else driver)
        reg = ("[pscustomobject]@{UserModeDriverName=[string[]]@('VBoxDispD3D.dll','VBoxDX.dll','VBoxDX.dll');"
               "UserModeDriverNameWow=[string[]]@('VBoxDispD3D-x86.dll','VBoxDX-x86.dll','VBoxDX-x86.dll');"
               "InstalledDisplayDrivers='VBoxDispD3D','VBoxDX','VBoxDispD3D-x86','VBoxDX-x86';"
               "'HardwareInformation.AdapterString'='VirtualBox Graphics Adapter (WDDM)';"
               "'HardwareInformation.ChipType'='VirtualBox Graphics Adapter';'HardwareInformation.DacType'='Virtual'}")
        if case == 'scalar':
            reg = reg.replace("[string[]]@('VBoxDispD3D.dll','VBoxDX.dll','VBoxDX.dll')",
                              "'VBoxDispD3D.dll,VBoxDX.dll,VBoxDX.dll'")
        if case == 'wow':
            reg = reg.replace('UserModeDriverNameWow=', 'Absent=')
        sub(r"Get-ItemProperty -LiteralPath ('HKLM:\SYSTEM\CurrentControlSet\Control\Class\'+$key)", reg)
    return text


@unittest.skipUnless(os.name == 'nt', 'Requires cmd and Windows PowerShell')
class InstallTest(unittest.TestCase):
    def check_case(self, case, expected, message, invoked=True, code=0, direct=False):
        with tempfile.TemporaryDirectory(prefix='GA fixture ') as tmp:
            root = Path(tmp)
            win = root / 'Windows'
            cd = root / 'Wddm'
            cd.mkdir()
            for name in [PREFLIGHT, VERIFY]:
                (root / name).write_bytes(fixture(name, case).replace('\n', '\r\n').encode('ascii'))
            for folder in ('System32/drivers', 'SysWOW64', 'INF'):
                (win / folder).mkdir(parents=True)
            if case != 'missing-exe':
                (root / 'VBoxDrvInst.exe').touch()
            (root / 'TestOnly.cer').touch()
            (cd / 'VBoxWddm.cat').touch()
            if case != 'no-base':
                (win / 'System32/drivers/VBoxGuest.sys').touch()
            pairs = {'VBoxWddm.inf': 'INF/oem42.inf', 'VBoxWddm.sys': 'System32/drivers/VBoxWddm.sys'}
            for dll in ('VBoxDispD3D', 'VBoxDX', 'VBoxGL', 'VBoxNine', 'VBoxSVGA'):
                pairs[dll+'.dll'] = 'System32/'+dll+'.dll'
                pairs[dll+'-x86.dll'] = 'SysWOW64/'+dll+'-x86.dll'
            for name, rel in pairs.items():
                (cd / name).write_bytes(name.encode())
                if case != 'missing-'+name:
                    (win / rel).write_bytes((name+'old' if case == name else name).encode())
            env = dict(os.environ, QA_WINDOWS=str(win), QA_RC=str(code))
            env.pop('PSModulePath', None)
            proc = subprocess.run(['cmd.exe', '/d', '/c', VERIFY if direct else PREFLIGHT],
                                  cwd=root, input=b'x\r\n', stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  env=env, timeout=40)
            log = proc.stdout.decode('ascii', 'replace')
            self.assertEqual(proc.returncode, expected, log)
            self.assertIn(message, log)
            self.assertEqual('PNP-MOCK' in log, invoked, log)
            self.assertEqual('PASS:' in log, direct and not expected, log)
            self.assertEqual('Selected driver verified' in log, not direct and not expected, log)

    def test_preflight(self):
        for key, msg in [('not-admin', 'administrator'), ('no-base', 'Base Guest'),
                         ('base-absent', 'service VBoxGuest'), ('base-stopped', 'service VBoxGuest'),
                         ('Root', 'LocalMachine'), ('TrustedPublisher', 'LocalMachine'),
                         ('expired', 'Outside certificate'), ('bad-cat', 'Catalog rejected'),
                         ('wrong-signer', 'Catalog signer'), ('missing-exe', 'Required file missing'),
                         ('bad-exe', 'Installer signature'), ('wrong-exe', 'Installer signature'), ('no-device', 'Expected one'),
                         ('two-devices', 'Expected one'), ('cim-error', 'access denied'), ('cancel', 'TEST VM')]:
            with self.subTest(key=key):
                self.check_case(key, 1, msg, invoked=False)

    def test_driver_installer_result(self):
        for rc in (-1, 1, 2, 3, 4, 5, 6, 259, 3010):
            with self.subTest(rc=rc):
                self.check_case('ok', 3010 if rc == 5 else 1,
                                'PENDING:' if rc == 5 else 'NOT VERIFIED', code=rc)

    def test_staged_but_not_active(self):
        for key, msg in [('other', 'did not select'), ('unregistered', 'not registered'),
                         ('disabled', 'service type'), ('wrong-type', 'service type'),
                         ('stopped', 'not active'), ('wrong-path', 'service binary'),
                         ('scalar', 'Wrong registration'), ('wow', 'Wrong registration'),
                         ('VBoxWddm.inf', 'Mismatch'), ('VBoxWddm.sys', 'Mismatch'),
                         ('VBoxDX-x86.dll', 'Mismatch'), ('missing-VBoxGL.dll', 'NOT VERIFIED')]:
            with self.subTest(key=key):
                self.check_case(key, 1, msg)

    def test_verify_after_reboot(self):
        for key in ('base-absent', 'Root', 'bad-cat', 'unregistered', 'VBoxWddm.inf'):
            with self.subTest(key=key):
                self.check_case(key, 1, 'NOT VERIFIED', invoked=False, direct=True)

    def test_success(self):
        self.check_case('ok', 0, 'Selected driver verified')
        self.check_case('ok', 0, 'PASS:', invoked=False, direct=True)


if __name__ == '__main__':
    unittest.main()
