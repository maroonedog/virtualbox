# SPDX-License-Identifier: GPL-3.0-only
# python -m pip install pycdlib==1.14.0
from pathlib import Path
from hashlib import sha1, sha256
from io import BytesIO
import re
from package import CD_FILES, PACKAGES, check_staged


def add_payload(iso, stage, recorded):
    for folder in PACKAGES:
        iso.add_directory(iso_path='/' + folder.upper(), joliet_path='/' + folder)
    files = {}
    for rel in sorted(set(recorded) | CD_FILES):
        p = stage / rel
        path = '/' + rel
        data = p.read_bytes()
        if rel in recorded and sha256(data).hexdigest() != recorded[rel]:
            raise ValueError(f'Package changed during assembly: {rel}')
        iso.add_file(str(p), iso_path=path.upper().replace('-', '_')+';1', joliet_path=path)
        files[path] = data
    return files


def verify_payload(iso, files):
    for path, data in files.items():
        buf = BytesIO()
        iso.get_file_from_iso_fp(buf, joliet_path=path)
        if buf.getvalue() != data:
            raise ValueError(path)


def main():
    import pycdlib

    base = Path('../oracle.iso').read_bytes()
    if sha256(base).hexdigest() != 'fc41354d8b974051fa33ca5a4f9c999a58c6e0dfc595b02a924a544392234b3d':
        raise ValueError('Expected Oracle VBoxGuestAdditions_7.2.22.iso')
    # Read the Joliet root of this exact ISO. Its Rock Ridge SP entry fails pycdlib parsing.
    def extent(record):
        start = int.from_bytes(record[2:6], 'little') * 2048
        return base[start:start + int.from_bytes(record[10:14], 'little')]

    root = extent(base[17*2048+156:])
    name = 'VBoxWindowsAdditions-arm64.exe'
    stage = Path('TestCD')
    here = Path(__file__).resolve().parent
    recorded = check_staged(stage)

    for script in ('02-Install.cmd', '03-Verify.cmd', 'Check-Guest.cmd'):
        (stage / script).write_bytes((here / script).read_text(encoding='ascii').replace('\n', '\r\n').encode('ascii'))
    modes = here.parents[2] / 'src/VBox/Additions/win/Graphics/Video/disp/wddm/dbg/DisplayModes.ps1'
    (stage / 'DisplayModes.ps1').write_bytes(modes.read_bytes())
    pos = 0
    while pos < len(root):
        size = root[pos]
        if not size:
            pos = (pos//2048 + 1)*2048
            continue
        entry = root[pos:pos+size]
        if entry[33:33+entry[32]] == name.encode('utf-16-be'):
            (stage/name).write_bytes(extent(entry))
            break
        pos += size
    else:
        raise ValueError('ARM64 installer missing')

    cert = (stage/'TestOnly.cer').read_bytes()
    guide = Path('guide.md').read_text(encoding='utf-8')
    if 'TEST_THUMBPRINT' not in guide:
        raise ValueError('Missing TEST_THUMBPRINT in guide.md')
    # Replace the previous WDDM-only instructions in existing staging guides.
    install = (here / 'install-ja.md').read_text(encoding='utf-8').strip() + '\n\n'
    legacy = r'(?ms)^## フォークの描画修正を適用する[^\n]*\n.*?(?=^## |\Z)'
    guide, count = re.subn(legacy, lambda _: install, guide)
    if not count:
        guide = guide.replace('TEST_INSTALL_STEPS', install) if 'TEST_INSTALL_STEPS' in guide else install + guide
    (stage/'01-Readme.txt').write_text(guide.replace('TEST_THUMBPRINT', sha1(cert).hexdigest().upper()), encoding='utf-8-sig')
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, joliet=3, vol_ident='VBOX_ARM64_DXMT')
    files = add_payload(iso, stage, recorded)
    out = Path('VBoxGuestAdditions_7.2.22_DXMT.iso')
    tmp = out.with_suffix('.iso.tmp')
    iso.write(str(tmp))
    iso.close()
    iso.open(str(tmp))
    verify_payload(iso, files)
    iso.close()
    tmp.replace(out)
    print(len(files), 'files verified', sha256(out.read_bytes()).hexdigest())

    Path('導入手順.txt').write_bytes((stage/'01-Readme.txt').read_bytes())


if __name__ == '__main__':
    main()
