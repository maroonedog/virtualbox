# SPDX-License-Identifier: GPL-3.0-only
# python -m pip install pycdlib==1.14.0
from pathlib import Path
from hashlib import sha1, sha256
from io import BytesIO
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
if any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)()
       for p in (stage, *stage.rglob('*'))):
    raise ValueError('Links are not allowed in TestCD')

for script in ('02-Install.cmd', '03-Verify.cmd'):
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

# A missing or wrong-architecture installer must fail packaging.
helper = (stage/'VBoxDrvInst.exe').read_bytes()
pe = int.from_bytes(helper[60:64], 'little')
if helper[:2] != b'MZ' or helper[pe:pe+6] != b'PE\x00\x00\x64\xaa':
    raise ValueError('Expected an ARM64 VBoxDrvInst.exe')
cert = (stage/'TestOnly.cer').read_bytes()
guide = Path('guide.md').read_text(encoding='utf-8')
if 'TEST_THUMBPRINT' not in guide:
    raise ValueError('Missing TEST_THUMBPRINT in guide.md')
guide = ("02-Install.cmd の PENDING は再起動待ちです。再起動後に 03-Verify.cmd を実行してください。\n"
         "Stopped または NOT VERIFIED の場合は作業を中止し、表示されたエラーを記録してください。\n"
         "03-Verify.cmd の PASS は選択されたドライバーとCDの照合結果です。3Dの動作は別途確認が必要です。\n\n"
         + guide)
(stage/'01-Readme.txt').write_text(guide.replace('TEST_THUMBPRINT', sha1(cert).hexdigest().upper()), encoding='utf-8-sig')
iso = pycdlib.PyCdlib()
iso.new(interchange_level=3, joliet=3, vol_ident='VBOX_ARM64_DXMT')
iso.add_directory(iso_path='/WDDM', joliet_path='/Wddm')
required = {'VBoxWddm.inf', 'VBoxWddm.sys', 'VBoxWddm.cat'}
for lib in ('VBoxDispD3D', 'VBoxDX', 'VBoxNine', 'VBoxSVGA', 'VBoxGL'):
    required.update([lib + '.dll', lib + '-x86.dll'])
entries = list((stage/'Wddm').iterdir())
if (len(entries) != len(required) or not all(p.is_file() for p in entries)
        or {p.name.lower() for p in entries} != {n.lower() for n in required}):
    raise ValueError('Unexpected or missing Wddm files')
files = {}
for p in sorted(stage.rglob('*')):
    if not p.is_file():
        continue
    path = '/' + p.relative_to(stage).as_posix()
    if p.parent != stage/'Wddm' and path not in {
            '/TestOnly.cer', '/01-Readme.txt', '/02-Install.cmd', '/03-Verify.cmd',
            '/DisplayModes.ps1', '/VBoxWindowsAdditions-arm64.exe', '/VBoxDrvInst.exe'}:
        raise ValueError(path)
    iso.add_file(str(p), iso_path=path.upper().replace('-', '_')+';1', joliet_path=path)
    files[path] = p.read_bytes()
out = Path('VBoxGuestAdditions_7.2.22_DXMT.iso')
iso.write(str(out))
iso.close()
iso.open(str(out))
for path, data in files.items():
    buf = BytesIO()
    iso.get_file_from_iso_fp(buf, joliet_path=path)
    if buf.getvalue() != data:
        raise ValueError(path)
iso.close()
print(len(files), 'files verified', sha256(out.read_bytes()).hexdigest())

Path('導入手順.txt').write_bytes((stage/'01-Readme.txt').read_bytes())
