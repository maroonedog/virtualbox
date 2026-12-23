"""Check the working tree against the fork before display optimizations.

tstDxmtStartup.py always checks the expected cold-boot and display behavior.
Pass --compare-baseline there to also execute the original functions locally.
The normal CI path works with a shallow checkout and needs no Git history.
"""
from pathlib import Path
import os
import re
import subprocess
import sys

GFX = Path(__file__).resolve().parent.parent
# Build #17. Its display sources also match the later guest-only build #25.
BASE = "dbfd2fac5dd2c062c19033d023a698c7ead905b9"


def reference(path):
    # CI uses a second, shallow checkout of the immutable base. Never
    # substitute the current file when history is missing.
    repo = os.environ.get("VBOX_DISPLAY_REFERENCE", GFX.parents[3])
    return subprocess.check_output(["git", "show", f"{BASE}:{path.as_posix()}"],
                                   cwd=repo, encoding="utf-8")


def extract(source, name):
    start = re.search(r"^.*\b" + name + r"\([^;{}]*\)\s*\{", source, re.MULTILINE).start()
    return source[start:source.index("\n}", start) + 2] + "\n"


def check_display(run, support):
    def read(name, old):
        path = GFX / name
        if old:
            return reference(path.relative_to(GFX.parents[3]))
        return path.read_text(encoding="utf-8")

    def scenario(old):
        svga = read("DevVGA-SVGA.cpp", old)
        display = read("DevVGA-SVGA3d.cpp", old)
        return (support + extract(svga, "vmsvgaR3GetCaps") + extract(svga, "vmsvgaR3PowerOnDevice")
                + ("" if old else "#define TEST_ASYNC_READBACK\n")
                + DISPLAY + extract(display, "vmsvga3dScreenUpdateFromScreenTarget")
                + extract(display, "vmsvga3dScreenUpdateFromSurface") + CASES)

    current = run(scenario(False), capture=True)
    if "--compare-baseline" in sys.argv:
        before = run(scenario(True), capture=True)
        if before != current:
            raise AssertionError(f"Display behavior changed from {BASE}:\n{before!r}\n{current!r}")
        print(f"SVGA: cold-boot capabilities and display notifications match {BASE[:7]}")
    else:
        print("SVGA: cold-boot capabilities and first display notifications passed")

    dx = read("DevVGA-SVGA3d-dx-dx11.cpp", False)
    run(DEBUG + extract(dx, "dxDeviceGet") + extract(dx, "vmsvga3dBackProcessPendingTasks") + POLL)


DISPLAY = r"""
namespace display {
struct SVGA3dRect { int x, y, w, h; };
struct SVGASignedRect { int left, top, right, bottom; };
using SVGA3dSurfaceImageId = int;
struct VMSVGASCREENOBJECT { bool pHwScreen; };
enum { VINF_CALLBACK_RETURN = 77 };
static int status, notified, software;
static SVGA3dRect last;
struct Backend {
    int pfnScreenTargetUpdate(...) { return status; }
    int pfnSurfaceBlitToScreen(...) { return status; }
};
struct Table { Backend *pFuncs3D, *pFuncsGBO; };
using PVMSVGAR3STATE = Table *;
struct VM { struct { Table *pSvgaR3State; } svga; };
using PVGASTATECC = VM *;
void vmsvgaR3UpdateScreen(VM *, VMSVGASCREENOBJECT *, int x, int y, int w, int h) {
    ++notified;
    last = {x, y, w, h};
}
int vmsvga3dScreenUpdate(PVGASTATE, VM *vm, VMSVGASCREENOBJECT *s, SVGASignedRect dst,
                         int, SVGASignedRect, uint32_t, SVGASignedRect *) {
    ++software;
    vmsvgaR3UpdateScreen(vm, s, dst.left, dst.top, dst.right-dst.left, dst.bottom-dst.top);
    return VINF_SUCCESS;
}
"""


CASES = r"""
void check(State *state, bool accelerated) {
    Backend b;
    Table table{&b, &b};
    VM vm{{&table}};
    VMSVGASCREENOBJECT screen{accelerated};
    // Initial VGA size, Windows switch, host resize and a partial repaint.
    for (auto r : {SVGA3dRect{0,0,640,480}, {0,0,800,600}, {0,0,1024,768}, {0,0,1439,814}, {17,9,77,31}}) {
        SVGASignedRect dst{r.x, r.y, r.x + r.w, r.y + r.h};
        for (bool target : {true, false}) {
#ifdef TEST_ASYNC_READBACK
            // Only the new backend defers notification until the GPU copy completes.
            if (accelerated) {
                status = VINF_CALLBACK_RETURN;
                notified = software = 0;
                int result = target ? vmsvga3dScreenUpdateFromScreenTarget(state, &vm, &screen, r, 1)
                                    : vmsvga3dScreenUpdateFromSurface(state, &vm, &screen, dst, 1, dst, 0, nullptr);
                assert(result == VINF_SUCCESS && !notified && !software);
            }
#endif
            for (int rc : {0, -1}) {
                status = rc;
                notified = software = 0;
                int result = target ? vmsvga3dScreenUpdateFromScreenTarget(state, &vm, &screen, r, 1)
                                    : vmsvga3dScreenUpdateFromSurface(state, &vm, &screen, dst, 1, dst, 0, nullptr);
                assert(result == 0 && notified == 1 && software == int(!accelerated || rc != 0));
                assert(last.x == r.x && last.y == r.y && last.w == r.w && last.h == r.h);
                printf("%d: %d %d %d %d\n", software, last.x, last.y, last.w, last.h);
            }
        }
    }
}
}
int main() {
    for (bool v3 : {false, true}) {
        for (bool accelerated : {false, true}) {
            State vm;
            vm.fVmSvga3 = v3;
            vm.svga.f3DEnabled = accelerated;
            Interfaces table;
            if (!accelerated) table = {nullptr, false, false};
            Host cc{{&table, {0}}};
            vmsvgaR3PowerOnDevice(nullptr, &vm, &cc, false);
            const auto &s = vm.svga;
            const uint32_t features = SVGA_CAP_3D | SVGA_CAP_DX | SVGA_CAP_GBOBJECTS;
            assert(s.f3DEnabled == accelerated && (s.u32DeviceCaps & SVGA_CAP_SCREEN_OBJECT_2));
            assert((s.u32DeviceCaps & features) == (accelerated ? features : 0u));
            printf("%u %u %u\n", s.u32DeviceCaps, s.u32DeviceCaps2, cc.svga.pau32FIFO[0]);
            display::check(&vm, accelerated);
        }
    }
}
"""

DEBUG = r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#define DEBUG
#define VBOX_WITH_DXMT
#define DECLCALLBACK(t) t
#define Assert assert
#define FAILED(hr) ((hr) < 0)
#define LogRelMax(n, args) ((void)0)
#define RTListIsEmpty(list) true
#define RTListForEachSafe(list, it, next, type, member) for ((it) = nullptr; (it); )
#define RTListNodeRemove(node) ((void)0)
using HRESULT = int;
unsigned probes, polls;
struct Device { HRESULT GetDeviceRemovedReason() { ++probes; return 0; } };
struct Context { void Flush() { assert(false); } };
struct DXDEVICE {
    Device *pDevice;
    Context *pImmediateContext;
    bool fSubmitQueries;
    uint64_t nsQueryBatch;
};
struct Backend { DXDEVICE dxDevice; };
struct State { Backend *pBackend; };
using PVMSVGA3DSTATE = State *;
struct VM { struct { bool f3DEnabled; } svga; unsigned cMonitors = 1; };
using PVGASTATE = VM *;
struct CC { struct { State *p3dState; } svga; };
using PVGASTATECC = CC *;
struct VMSVGAHWSCREEN { bool fReadingBack = true; uint64_t nsReadbackStarted = 0; } hw;
struct VMSVGASCREENOBJECT { VMSVGAHWSCREEN *pHwScreen = &hw; } screen;
VMSVGASCREENOBJECT *vmsvgaR3GetScreenObject(CC *, unsigned) { return &screen; }
void dxProcessPendingUpdates(CC *, VMSVGASCREENOBJECT *) { ++polls; }
uint64_t RTTimeNanoTS() { return 1; }
struct DXQUERY { unsigned u32QueryFlags; };
enum { DX_QUERY_F_PENDING=1, VINF_TRY_AGAIN=2 };
int dxCheckQueryCompletion(CC *, DXQUERY *) { assert(false); return 0; }
"""

POLL = r"""
int main() {
    VM vm{{true}};
    CC cc{};
    State state{};
    Backend backend{};
    Device device;
    Context context;
    auto poll = [&] { return vmsvga3dBackProcessPendingTasks(&vm, &cc); };
    assert(!poll());
    cc.svga.p3dState = &state;
    assert(!poll());
    state.pBackend = &backend;
    assert(!poll() && !probes && !polls);
    backend.dxDevice.pDevice = &device;
    assert(!poll() && !polls);
    backend.dxDevice.pImmediateContext = &context;
    vm.svga.f3DEnabled = false;
    probes = 0;
    assert(!poll() && !probes && !polls);
    vm.svga.f3DEnabled = true;
    assert(poll() && probes == 1 && polls == 1);
    puts("SVGA: debug polling before startup, after fallback and on recovery passed");
}
"""
