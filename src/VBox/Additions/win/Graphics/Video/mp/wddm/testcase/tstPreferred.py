# SPDX-License-Identifier: GPL-3.0-only
"""Compile the preference paths with a deterministic mock mode store (no WDK)."""
import os
from pathlib import Path
import subprocess
import tempfile

text = (Path(__file__).resolve().parents[1] / 'VBoxMPVModes.cpp').read_text(encoding='utf-8')


def function(signature):
    start = text.index(signature)
    return text[start:text.index('\n}', start) + 2]


source = r"""
#include <cstdint>
#include <cstdio>
#include <cstring>
#define VBOXWDDM_NEW_VIDPN
#define RT_SUCCESS(rc) ((rc) >= 0)
#define RT_ZERO(x) memset(&(x), 0, sizeof(x))
#define WARN(x) ((void)0)
#define VBoxCommonFromDeviceExt(x) (x)
#define CR_RSIZE2U64(s) ((uint64_t((s).cy) << 32) | (s).cx)
using BOOLEAN = bool;
struct Device { int cDisplays; };
using PVBOXMP_DEVEXT = Device *;
struct RTRECTSIZE { uint32_t cx, cy; };
struct CR_SORTARRAY { uint64_t only; };
struct VBOX_VMODES { uint32_t cTargets; CR_SORTARRAY aTargets[2]; };
struct VBOXWDDM_VMODES {
    VBOX_VMODES Modes;
    uint64_t aTransientResolutions[2], aPendingRemoveCurResolutions[2];
    RTRECTSIZE aPreferredModes[2];
};
static VBOXWDDM_VMODES g_VBoxWddmVModes;
enum { VINF_SUCCESS=0, VINF_ALREADY_INITIALIZED=1, VERR_INVALID_PARAMETER=-1, VERR_NOT_SUPPORTED=-2 };
void VBoxVModesCleanup(VBOX_VMODES *m) { RT_ZERO(*m); }
bool CrSaContains(const CR_SORTARRAY *a, uint64_t key) { return a->only == key; }
int vboxWddmVModesAdd(Device *, VBOXWDDM_VMODES *m, uint32_t id, const RTRECTSIZE *s, bool)
{
    if (id >= m->Modes.cTargets || !s->cx || !s->cy)
        return VERR_INVALID_PARAMETER;
    if (s->cx > 1920)
        return VERR_NOT_SUPPORTED;
    auto &a = m->Modes.aTargets[id];
    if (CrSaContains(&a, CR_RSIZE2U64(*s)))
        return VINF_ALREADY_INITIALIZED;
    a.only = CR_RSIZE2U64(*s);
    return VINF_SUCCESS;
}
"""
source += '\n'.join(function(s) for s in ('static void vboxWddmVModesCleanup(',
    'void VBoxWddmVModesQueryPreferred(', 'int VBoxWddmVModesAdd('))
source += r"""
int main()
{
    Device dev{2};
    auto &m = g_VBoxWddmVModes;
    m.Modes.cTargets = 2;
    RTRECTSIZE ok{1024,768}, bad{3000,2000}, other{1280,720}, clear{};
    int failed = 0;
    auto check = [&](bool pass, const char *name) {
        if (!pass) { std::printf("FAIL %s\n", name); ++failed; }
    };
    auto query = [&](unsigned id) {
        RTRECTSIZE r{};
        VBoxWddmVModesQueryPreferred(&dev, id, &r);
        return CR_RSIZE2U64(r);
    };
    auto add = [&](unsigned id, RTRECTSIZE r, bool preferred = true) {
        return VBoxWddmVModesAdd(&dev, id, &r, true, preferred);
    };
    check(add(0,ok) == 0 && query(0) == CR_RSIZE2U64(ok), "first preference");
    check(add(1,other) == 0, "second target");
    check(add(0,bad) == VERR_NOT_SUPPORTED && query(0) == CR_RSIZE2U64(ok), "rejected preference");
    check(query(1) == CR_RSIZE2U64(other), "targets independent");
    check(add(0,clear) == 0 && !query(0), "clear");
    check(add(0,ok) == VINF_ALREADY_INITIALIZED && query(0) == CR_RSIZE2U64(ok), "existing mode");
    check(add(0,other,false) == 0 && !query(0), "removed transient preference");
    check(add(0,clear) == 0 && !query(0), "clear stale preference");
    vboxWddmVModesCleanup(&m);
    check(!m.aPreferredModes[1].cx && !m.aPreferredModes[1].cy, "cleanup");
    std::printf("9 checks, %d failed\n", failed);
    return failed != 0;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    cc = Path(tmp) / 'test.cpp'
    exe = Path(tmp) / 'test'
    cc.write_text(source, encoding='utf-8')
    subprocess.run([os.environ.get('CXX', 'g++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    str(cc), '-o', str(exe)], check=True)
    raise SystemExit(subprocess.run([str(exe)]).returncode)
