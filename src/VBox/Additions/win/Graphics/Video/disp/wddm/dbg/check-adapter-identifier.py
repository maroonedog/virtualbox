# SPDX-License-Identifier: GPL-3.0-only
"""Run in a Visual Studio developer shell. Test the real WDDM methods with a mock Nine adapter."""
from pathlib import Path
import subprocess
import tempfile

wddm = Path(__file__).resolve().parents[1]
nine = (wddm.parents[4] / '3D/win/VBoxNine/VBoxNine.c').read_text(encoding='utf-8')
gallium = (wddm / 'gallium/VBoxGallium.cpp').read_text(encoding='utf-8')


def function(src, signature):
    pos = src.index(signature)
    return src[pos:src.index('\n}', pos) + 2]


assert 'wddm_init_identifier(&ctx->base.identifier);' in nine
code = r"""
#include <windows.h>
#include <d3d9.h>
#include <cassert>
#include <cstring>
#define VBOX_VERSION_MAJOR 7
#define VBOX_VERSION_MINOR 2
#define VBOX_VERSION_BUILD 22
#define VBOX_SVN_REV 175245
struct GaDirect3D9Ex {
    D3DADAPTER_IDENTIFIER9 *mpD3DAdapter9;
    STDMETHOD_(UINT, GetAdapterCount)();
    STDMETHOD(GetAdapterIdentifier)(UINT, DWORD, D3DADAPTER_IDENTIFIER9 *);
};
static int calls;
static HRESULT result = D3D_OK;
static DWORD lastFlags;
static HRESULT D3DAdapter9_GetAdapterIdentifier(D3DADAPTER_IDENTIFIER9 *src, DWORD flags, D3DADAPTER_IDENTIFIER9 *out) {
    ++calls;
    lastFlags = flags;
    if (SUCCEEDED(result))
        *out = *src;
    return result;
}
"""
code += function(nine, 'static void\nwddm_init_identifier(') + '\n'
code += function(gallium, 'STDMETHODIMP_(UINT) GaDirect3D9Ex::GetAdapterCount(') + '\n'
code += function(gallium, 'STDMETHODIMP GaDirect3D9Ex::GetAdapterIdentifier(') + '\n'
code += r"""
int main() {
    GaDirect3D9Ex a;
    D3DADAPTER_IDENTIFIER9 src, id = {};
    memset(&src, 0xcc, sizeof(src));
    wddm_init_identifier(&src);
    a.mpD3DAdapter9 = nullptr;
    assert(a.GetAdapterCount() == 0);
    assert(a.GetAdapterIdentifier(0, 0, &id) == D3DERR_INVALIDCALL);
    a.mpD3DAdapter9 = &src;
    assert(a.GetAdapterCount() == 1);
    assert(a.GetAdapterIdentifier(1, 0, &id) == D3DERR_INVALIDCALL);
    assert(a.GetAdapterIdentifier(0, 0, nullptr) == D3DERR_INVALIDCALL);
    assert(a.GetAdapterIdentifier(0, 0x100, &id) == D3DERR_INVALIDCALL);
    assert(!calls);
    assert(a.GetAdapterIdentifier(0, 0, &id) == D3D_OK && calls == 1 && !lastFlags);
    assert(id.VendorId == 0x80ee && id.DeviceId == 0xbeef);
    assert(!strcmp(id.Description, "VirtualBox Graphics Adapter (WDDM)"));
#ifdef VBOX_WOW64
    assert(!strcmp(id.Driver, "VBoxDispD3D-x86.dll"));
#else
    assert(!strcmp(id.Driver, "VBoxDispD3D.dll"));
#endif
    assert(id.DriverVersion.HighPart == 0x70002 && id.DriverVersion.LowPart == (22 << 16 | 25245));
    assert(id.DeviceName[0] == 0 && id.WHQLLevel == 0);
    assert(a.GetAdapterIdentifier(0, D3DENUM_NO_DRIVERVERSION, &id) == D3D_OK);
    assert(!id.DriverVersion.QuadPart && src.DriverVersion.QuadPart);
    result = E_FAIL;
    assert(a.GetAdapterIdentifier(0, D3DENUM_WHQL_LEVEL, &id) == E_FAIL);
    assert(lastFlags == D3DENUM_WHQL_LEVEL && calls == 3);
}
"""
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp)
    (path / 'test.cpp').write_text(code, encoding='utf-8')
    for flags in ([], ['/DVBOX_WOW64']):
        subprocess.run(['cl.exe', '/nologo', '/std:c++17', '/W4', '/WX', '/EHsc',
                        *flags, 'test.cpp'], cwd=temp, check=True)
        subprocess.run([str(path / 'test.exe')], cwd=temp, check=True)
print('Native and WOW64 adapter identifier checks passed')
