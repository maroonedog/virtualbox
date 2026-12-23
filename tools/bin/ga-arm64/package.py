# SPDX-License-Identifier: GPL-3.0-only
"""One inventory for the ARM64 build, off-runner test signing and CD."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

PACKAGES = {
    'Guest': ('VBoxGuest', 'CAFE', ['VBoxGuest.sys', 'VBoxControl.exe', 'VBoxTray.exe']),
    'Wddm': ('VBoxWddm', 'BEEF', ['VBoxWddm.sys'] + [
        lib + suffix + '.dll' for lib in ('VBoxDispD3D', 'VBoxDX', 'VBoxNine', 'VBoxSVGA', 'VBoxGL')
        for suffix in ('', '-x86')]),
}
HELPER = 'VBoxDrvInst.exe'
CD_FILES = {'01-Readme.txt', '02-Install.cmd', '03-Verify.cmd', 'Check-Guest.cmd',
            'DisplayModes.ps1', 'VBoxWindowsAdditions-arm64.exe'}
MANIFEST = 'signed-files.json'
BUILD_RECORD = 'build-files.json'


def check_entries(folder, files, directories=(), optional=()):
    expected = set(files) | set(directories)
    actual = set()
    for p in (folder, *folder.iterdir()):
        if p.is_symlink() or getattr(p.stat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'Link or reparse point: {p}')
        if p == folder:
            continue
        if not (p.is_dir() if p.name in directories else p.is_file() and p.stat().st_size):
            raise ValueError(f'Empty file or wrong type: {p}')
        actual.add(p.name)
    if expected - actual or actual - expected - set(optional):
        raise ValueError(f'{folder}: missing {expected - actual}, extra {actual - expected - set(optional)}')


def check_machine(path):
    data = path.read_bytes()
    pos = int.from_bytes(data[60:64], 'little')
    machine = b'\x4c\x01' if path.name.endswith('-x86.dll') else b'\x64\xaa'
    if data[:2] != b'MZ' or pos < 64 or data[pos:pos + 6] != b'PE\x00\x00' + machine:
        raise ValueError(f'Wrong PE architecture: {path}')


def check_inf(path, signed):
    name, device, binaries = PACKAGES[path.parent.name]
    lines = [line.split(';', 1)[0].strip() for line in path.read_text('ascii').splitlines()]
    body = '\n'.join(line for line in lines if line)
    def matches(pattern):
        return re.findall(pattern, body, re.I | re.M)
    versions = matches(r'^DriverVer\s*=\s*[\d/]+,\s*(\d+\.\d+\.\d+\.\d+)')
    if (len(versions) != 1 or not versions[0].startswith('7.2.22.')
            or not matches(r'^\[VBox' + path.parent.name + r'\.NTARM64(?:\.6\.0)?\]$')
            or not matches(r',\s*PCI\\VEN_80EE&DEV_' + device + r'$')
            or not matches(r'^AddService\s*=\s*' + name + r'\s*,')
            or not matches(r'^ServiceBinary\s*=\s*%12%\\' + name + r'\.sys$')):
        raise ValueError(f'Unexpected ARM64 driver registration: {path}')
    if name == 'VBoxGuest':
        # Inf2Cat treats every line in the Models section as a device.
        # CopyFiles and AddReg belong to the referenced DDInstall section.
        models = matches(r'^\[VBoxGuestModels\.NTARM64\]\n([^\[]+)')
        if (not matches(r'^\[Manufacturer\]\n%ORACLE%\s*=\s*VBoxGuestModels\s*,\s*NTARM64$')
                or len(models) != 1
                or not re.fullmatch(r'%VBoxGuest_DeviceDesc%\s*=\s*VBoxGuest\s*,\s*PCI\\VEN_80EE&DEV_CAFE',
                                    models[0].strip(), re.I)):
            raise ValueError(f'Invalid ARM64 Guest Models section: {path}')
    sources = matches(r'^\[SourceDisksFiles\]\n([^\[]+)')
    if len(sources) != 1 or {line.split('=', 1)[0].strip() for line in sources[0].splitlines()} != set(binaries):
        raise ValueError(f'Unexpected driver dependencies: {path}')
    cats = matches(r'^CatalogFile[^=]*=\s*(\S+)$')
    if cats != ([name + '.cat'] if signed else []):
        raise ValueError(f'Unexpected catalog: {path}')
    return versions[0]


def validate(root, signed=False, cd=False):
    top = [HELPER] + (['TestOnly.cer'] if signed else [])
    optional = CD_FILES if cd else (() if signed else (BUILD_RECORD,))
    check_entries(root, top, PACKAGES, optional)
    check_machine(root / HELPER)
    paths = [root / p for p in top]
    versions = set()
    for folder, (name, _, binaries) in PACKAGES.items():
        directory = root / folder
        files = binaries + [name + '.inf'] + ([name + '.cat'] if signed else [])
        check_entries(directory, files)
        for binary in binaries:
            check_machine(directory / binary)
        versions.add(check_inf(directory / (name + '.inf'), signed))
        paths.extend(directory / f for f in files)
    if len(versions) != 1:
        raise ValueError('Guest and Wddm version mismatch')
    return paths


def hashes(root, files):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def record_build(source, commit):
    if not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('Invalid build revision')
    files = hashes(source, validate(source))
    with (source / BUILD_RECORD).open('x', encoding='ascii') as output:
        json.dump({'revision': commit, 'files': files}, output, indent=2, sort_keys=True)
    print('ARM64 Guest Additions revision', commit)
    for path in sorted(files):
        print(files[path], path)


def prepare(source, stage):
    # The fixed SVN revision in DriverVer does not identify a particular CI run.
    recorded = json.loads((source / BUILD_RECORD).read_text('ascii'))
    if not re.fullmatch('[a-f0-9]{40}', recorded['revision']):
        raise ValueError('Invalid build revision')
    if recorded['files'] != hashes(source, validate(source)):
        raise ValueError('Windows package files differ from the build record')
    print('Preparing ARM64 Guest Additions revision', recorded['revision'])
    shutil.copytree(source, stage, ignore=shutil.ignore_patterns(BUILD_RECORD))
    if recorded['files'] != hashes(stage, validate(stage)):
        raise ValueError('Windows package changed while staging')
    for folder, (name, _, _) in PACKAGES.items():
        inf = stage / folder / (name + '.inf')
        text = inf.read_text('ascii')
        if text.count('[Version]') != 1:
            raise ValueError(f'Missing or duplicate Version section: {inf}')
        inf.write_bytes(text.replace('[Version]', '[Version]\nCatalogFile=' + name + '.cat')
                        .replace('\n', '\r\n').encode('ascii'))


def inventory(stage, cd=False):
    # Detect stale or mixed files after signing. Windows checks trust separately.
    return hashes(stage, validate(stage, signed=True, cd=cd))


def check_staged(stage):
    recorded = json.loads((stage.parent / MANIFEST).read_text('ascii'))
    if recorded != inventory(stage, cd=True):
        raise ValueError('TestCD changed after signing')
    return recorded


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['build-record', 'prepare', 'record'])
    parser.add_argument('directory', type=Path)
    parser.add_argument('--commit', default='')
    args = parser.parse_args()
    if args.action == 'build-record':
        record_build(args.directory, args.commit)
    elif args.action == 'prepare':
        prepare(args.directory, Path('TestCD'))
    else:
        data = inventory(args.directory)
        with (args.directory.parent / MANIFEST).open('x', encoding='ascii') as output:
            json.dump(data, output, indent=2, sort_keys=True)
