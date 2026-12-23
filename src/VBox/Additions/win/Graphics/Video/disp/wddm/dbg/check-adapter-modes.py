# SPDX-License-Identifier: GPL-3.0-only
"""Compile the Gallium D3D9 mode queries against the Windows SDK and a fake GDI desktop."""
from pathlib import Path
import subprocess
import tempfile

src = (Path(__file__).resolve().parents[1] / "gallium/VBoxGallium.cpp").read_text(encoding="utf-8")
code = r"""
#include <windows.h>
#include <d3d9.h>
#include <cassert>
#include <cstring>
#define RTStrNICmp _strnicmp
static bool connected = true;
static bool resized = false;
static bool primary = true;
static BOOL devices(LPCSTR, DWORD index, DISPLAY_DEVICEA *dev, DWORD) {
    assert(dev->cb == sizeof(*dev));
    if (index > 4) return FALSE;
    dev->StateFlags = DISPLAY_DEVICE_ATTACHED_TO_DESKTOP;
    strcpy_s(dev->DeviceID, "PCI\\VEN_80EE&DEV_BEEF&SUBSYS_00000000");
    strcpy_s(dev->DeviceName, "secondary");
    switch (index) {
        case 0: strcpy_s(dev->DeviceID, "PCI\\VEN_80EE&DEV_BEEF0"); break;
        case 1: dev->StateFlags |= DISPLAY_DEVICE_MIRRORING_DRIVER; break;
        case 2: dev->StateFlags = 0; break;
        case 3: if (!connected) return FALSE; break;
        case 4:
            if (primary) dev->StateFlags |= DISPLAY_DEVICE_PRIMARY_DEVICE;
            strcpy_s(dev->DeviceName, "primary");
            break;
    }
    return TRUE;
}
static BOOL settings(LPCSTR name, DWORD i, DEVMODEA *dm, DWORD flags) {
    assert(!strcmp(name, primary ? "primary" : "secondary"));
    assert(dm->dmSize == sizeof(*dm) && flags == 0);
    if (i == ENUM_CURRENT_SETTINGS) i = 1;
    if (i >= (resized ? 3u : 5u)) return FALSE;
    dm->dmPelsWidth = i == 1 ? 1280 : 1920;
    dm->dmPelsHeight = i == 1 ? 720 : 1080;
    dm->dmBitsPerPel = i == 0 ? 16 : i == 2 ? 24 : 32;
    dm->dmDisplayFrequency = i == 1 ? 1 : 60;
    dm->dmDisplayOrientation = DMDO_90;
    if (i == 3) dm->dmDisplayFlags = DM_INTERLACED;
    if (i == 4) dm->dmPelsHeight = 0;
    return TRUE;
}
#define EnumDisplayDevicesA devices
#define EnumDisplaySettingsExA settings
struct GaDirect3D9Ex {
    UINT GetAdapterCount() {return 1;}
    STDMETHOD_(UINT, GetAdapterModeCount)(UINT,D3DFORMAT);
    STDMETHOD(EnumAdapterModes)(UINT,D3DFORMAT,UINT,D3DDISPLAYMODE *);
    STDMETHOD(GetAdapterDisplayMode)(UINT,D3DDISPLAYMODE *);
    STDMETHOD_(UINT, GetAdapterModeCountEx)(UINT,CONST D3DDISPLAYMODEFILTER *);
    STDMETHOD(EnumAdapterModesEx)(UINT,CONST D3DDISPLAYMODEFILTER *,UINT,D3DDISPLAYMODEEX *);
    STDMETHOD(GetAdapterDisplayModeEx)(UINT,D3DDISPLAYMODEEX *,D3DDISPLAYROTATION *);
};
"""
code += src[src.index('static bool gaFindDisplay('):src.index('STDMETHODIMP GaDirect3D9Ex::CheckDeviceType(')]
code += src[src.index('STDMETHODIMP_(UINT) GaDirect3D9Ex::GetAdapterModeCountEx('):src.index('STDMETHODIMP GaDirect3D9Ex::CreateDeviceEx(')]
code += r"""
int main() {
    GaDirect3D9Ex a;
    D3DDISPLAYMODE m = {};
    D3DFORMAT f = D3DFMT_X8R8G8B8;
    assert(a.GetAdapterModeCount(0,f)==2);
    assert(a.GetAdapterModeCount(0,D3DFMT_R5G6B5)==1);
    assert(a.GetAdapterModeCount(0,D3DFMT_UNKNOWN)==0);
    assert(a.GetAdapterModeCount(1,f)==0);
    assert(a.EnumAdapterModes(0,f,0,&m)==D3D_OK && m.Width==1280 && m.Height==720 && m.RefreshRate==0);
    assert(a.EnumAdapterModes(0,f,1,&m)==D3D_OK && m.Width==1920 && m.RefreshRate==60);
    assert(a.EnumAdapterModes(0,f,2,&m)==D3DERR_INVALIDCALL && m.Width==1920);
    assert(a.EnumAdapterModes(0,f,0,nullptr)==D3DERR_INVALIDCALL);
    assert(a.GetAdapterDisplayMode(0,&m)==D3D_OK && m.Width==1280 && m.Format==f);
    D3DDISPLAYMODEFILTER filter = {sizeof(filter), f, D3DSCANLINEORDERING_INTERLACED};
    D3DDISPLAYMODEEX ex = {};
    assert(a.GetAdapterModeCountEx(0,&filter)==1);
    assert(a.EnumAdapterModesEx(0,&filter,0,&ex)==D3DERR_INVALIDCALL);
    ex.Size=sizeof(ex);
    assert(a.EnumAdapterModesEx(0,&filter,0,&ex)==D3D_OK && ex.Width==1920);
    D3DDISPLAYROTATION rotation;
    assert(a.GetAdapterDisplayModeEx(0,&ex,&rotation)==D3D_OK && rotation==D3DDISPLAYROTATION_90);
    filter.Size=0;
    assert(!a.GetAdapterModeCountEx(0,&filter) && !a.GetAdapterModeCountEx(0,nullptr));
    resized=true;
    primary=false;
    assert(a.GetAdapterModeCount(0,f)==1 && a.EnumAdapterModes(0,f,1,&m)==D3DERR_INVALIDCALL);
    connected=false;
    assert(a.GetAdapterModeCount(0,f)==0);
    assert(a.GetAdapterDisplayMode(0,&m)==D3DERR_NOTAVAILABLE);
}
"""
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp)
    (path / "modes.cpp").write_text(code, encoding="utf-8")
    subprocess.run(["cl.exe", "/nologo", "/std:c++17", "/W4", "/WX", "/EHsc", "modes.cpp"], cwd=temp, check=True)
    subprocess.run([str(path / "modes.exe")], cwd=temp, check=True)
print("D3D9 and D3D9Ex mode enumeration passed")
