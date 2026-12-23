"""Compile and run the Nine/SVGA transfer paths against fake resources and fences.

Uses the host compiler only. Run in an x64 MSVC developer prompt or with
clang++/c++ on PATH. No guest drivers, Metal runtime or VM are required.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile


GALLIUM = Path(__file__).resolve().parents[3] / "mesa/mesa-24.0.2/src/gallium"
NINE = GALLIUM / "frontends/nine"
SVGA = GALLIUM / "drivers/svga"


def function(path, name):
    source = path.read_text(encoding="utf-8")
    start = source.rindex("static bool\n" + name + "(")
    return source[start:source.index("\n}", start) + 2]


def sync_block():
    source = (NINE / "buffer9.c").read_text(encoding="utf-8")
    start = source.index("    if (This->need_sync_if_nooverwrite")
    release = source.index("    if (This->nooverwrite_fence) {", start)
    return source[start:source.index("\n    }", release) + 6]


STUBS = r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <initializer_list>

struct pipe_box { int x, y, z, width, height, depth; };
struct pipe_screen;
struct pipe_fence_handle;
struct svga_texture {
    uintptr_t readback_context;
    unsigned readback_cid, readback_level, readback_usage;
    pipe_box readback_box;
    struct { int target, last_level, usage, nr_samples, bind; pipe_screen *screen; } b;
    bool imported, exported, readback_retry;
    pipe_fence_handle *readback_fence;
    int surface_state;
    uint64_t readback_flush;
    int64_t readback_started;
};
struct winsys { unsigned cid; bool force_coherent; };
struct svga_context { winsys *swc; struct { uint64_t num_flushes; } hud; };

enum {
    D3DLOCK_DISCARD = 1, D3DLOCK_NOOVERWRITE = 2, D3DLOCK_DONOTWAIT = 4,
    D3DERR_DRIVERINTERNALERROR = -1, D3DERR_WASSTILLDRAWING = -2,
    PIPE_MAP_WRITE = 1, PIPE_MAP_DISCARD_RANGE = 2
};
struct pipe_fence_handle {} fence;
int submissions = 0, releases = 0;
int64_t now = 20, last_wait = -1;
bool complete = false, no_fence = false;
int64_t os_time_get_nano() { return now; }
struct pipe_screen {
    bool fence_finish(pipe_screen *, void *, pipe_fence_handle *f, uint64_t t) {
        assert(f == &fence);
        last_wait = t;
        return complete;
    }
    void fence_reference(pipe_screen *, pipe_fence_handle **f, void *) {
        assert(*f == &fence);
        ++releases;
        *f = nullptr;
    }
} screen;

enum pipe_format { FMT };
struct pipe_resource { pipe_format format; };
struct pipe_transfer { unsigned stride, layer_stride; };
unsigned char data[64];
int unmaps = 0;
bool map_ok = true, convert_ok = true;
struct pipe_context {
    void flush(pipe_context *, pipe_fence_handle **f, int) {
        ++submissions;
        *f = no_fence ? nullptr : &fence;
    }
    unsigned char *texture_map(pipe_context *, pipe_resource *, unsigned, unsigned,
                               const pipe_box *, pipe_transfer **t) {
        static pipe_transfer x{4, 16};
        if (!map_ok)
            return nullptr;
        *t = &x;
        return data;
    }
} gpu;
void pipe_texture_unmap(pipe_context *, pipe_transfer *) { ++unmaps; }
bool is_ATI1_ATI2(pipe_format) { return false; }
unsigned util_format_get_blockwidth(pipe_format) { return 4; }
unsigned util_format_get_blockheight(pipe_format) { return 4; }
bool util_format_translate_3d(...) { return convert_ok; }
struct nine_context { pipe_context *pipe; };
struct NineDevice9 { nine_context context{&gpu}; } dev;
struct NineBuffer9 {
    bool need_sync_if_nooverwrite = true;
    pipe_fence_handle *nooverwrite_fence = nullptr;
    int64_t nooverwrite_start = 0;
};
pipe_screen *NineDevice9_GetScreen(NineDevice9 *) { return &screen; }
pipe_context *NineDevice9_GetPipe(NineDevice9 *) { return &gpu; }
int attempt(NineBuffer9 *This, unsigned Flags) {
    NineDevice9 *device = &dev;
    pipe_context *pipe;
"""

def readback():
    source = (SVGA / "svga_resource_texture.c").read_text(encoding="utf-8")
    helpers = source.index("static inline bool\nsvga_can_reuse_readback")
    start = source.index("   unsigned usage = st->base.usage;", source.index("svga_texture_transfer_map_direct(struct"))
    return r"""
#define VBOX_WITH_MESA3D_NINE_SVGA 1
enum { PIPE_MAP_READ = 4, PIPE_MAP_DONTBLOCK = 8, PIPE_MAP_DISCARD_WHOLE_RESOURCE = 16,
       PIPE_TEXTURE_2D, PIPE_USAGE_DYNAMIC, PIPE_BIND_SAMPLER_VIEW, SVGA_SURFACE_STATE_UPDATED };
struct svga_transfer { struct { unsigned usage; svga_texture *resource; pipe_box box; } base; };
struct svga_winsys_screen {
    int fence_signalled(svga_winsys_screen *, pipe_fence_handle *, int) { return complete ? 0 : 1; }
} ws;
struct Screen { svga_winsys_screen *sws = &ws; } screen_obj;
Screen *svga_screen(pipe_screen *) { return &screen_obj; }
void svga_set_texture_rendered_to(svga_texture *tex) { tex->readback_retry = false; }
bool svga_was_texture_rendered_to(svga_texture *) { return false; }
void svga_clear_texture_rendered_to(svga_texture *) {}
bool readback_texture_surface(void *, void *) { ++submissions; return true; }
void svga_context_flush(void *, pipe_fence_handle **f) { complete = false; *f = &fence; }
void svga_surfaces_flush(void *) {}
#define svga_texture(x) (x)
#ifdef VBOX_WITH_MESA3D_NINE_SVGA
""" + source[helpers:source.index("static bool\nreadback_texture_surface", helpers)] + r"""
void *read_attempt(svga_context *svga, svga_transfer *st) {
    auto transfer = &st->base;
    auto tex = transfer->resource;
    auto texture = &tex->b;
    unsigned level = 0;
    void *surf = nullptr;
""" + source[start:source.index("   else if (usage & PIPE_MAP_WRITE)", start)] + r"""
    return tex;
}
#undef svga_texture
struct NineSurface9 {
    unsigned poll_usage;
    pipe_box poll_box;
    int64_t poll_started, poll_last;
};
""" + function(NINE / "surface9.c", "nine_surface_poll_expired") + r"""
void check_retries() {
    winsys w{1, false};
    svga_context ctx{&w};
    for (int mode = 0; mode < 3; ++mode) {
        svga_texture t{};
        t.imported = mode == 1;
        t.exported = mode == 2;
        t.b.screen = &screen;
        svga_transfer st{{PIPE_MAP_READ | PIPE_MAP_DONTBLOCK, &t, {0,0,0,16,16,1}}};
        submissions = releases = 0;
        for (int i = 0; i < 100; ++i) {
            assert(!read_attempt(&ctx, &st));
            assert(!read_attempt(&ctx, &st));
            complete = true;
            assert(read_attempt(&ctx, &st) == &t);
            assert(submissions == i + 1 && releases == i + 1 && !t.readback_retry);
        }
        if (mode) {
            assert(!read_attempt(&ctx, &st));
            complete = true;
            ++ctx.hud.num_flushes;
            assert(!read_attempt(&ctx, &st));
            complete = true;
            now += 5000000000LL;
            assert(!read_attempt(&ctx, &st));
            complete = true;
            assert(read_attempt(&ctx, &st) == &t);
            assert(submissions == 103 && releases == 103);
            NineSurface9 surface{};
            for (int step = 0; step <= 50; ++step) {
                ++ctx.hud.num_flushes;
                complete = true;
                now += 100000000;
                assert(!read_attempt(&ctx, &st));
                assert(nine_surface_poll_expired(&surface, st.base.usage, &st.base.box) == (step == 50));
            }
            ++st.base.box.x;
            assert(!nine_surface_poll_expired(&surface, st.base.usage, &st.base.box));
        }
    }
}
"""


def event_query():
    ddi = (Path(__file__).resolve().parents[4] / "win/Graphics/Video/disp/wddm/gallium/GaDdi.cpp").read_text(encoding="utf-8")
    def debug_check(name):
        body = ddi.split("HRESULT APIENTRY " + name + "(", 1)[1].split("\n}", 1)[0]
        start = body.index("Assert(hr ==")
        return body[start:body.index(";", start) + 1]

    # Use the real Issue/GetData entry points and the event branches of the
    # SVGA driver. A fake winsys rejects any attempt to poll a missing fence.
    src = (NINE / "query9.c").read_text(encoding="utf-8")
    nine = src[src.index("HRESULT NINE_WINAPI\nNineQuery9_Issue("):src.index("IDirect3DQuery9Vtbl NineQuery9_vtable")]
    end = function(SVGA / "svga_pipe_query.c", "svga_end_query")
    end = end.split("case PIPE_QUERY_GPU_FINISHED:")[1].split("break;")[0]
    get = function(SVGA / "svga_pipe_query.c", "svga_get_query_result")
    get = get.split("case PIPE_QUERY_GPU_FINISHED: {")[1].split("} break;")[0]
    return r"""
#include <cstring>
namespace events {
#define VBOX_WITH_MESA3D_NINE_SVGA 1
#define VBOX_WITH_MESA3D_SVGA_GPU_FINISHED 1
#define DBG(...) ((void)0)
#define NINE_WINAPI
#define user_assert(test,hr) if (!(test)) return hr
#define FAILED(hr) ((hr) < 0)
#define MIN2(a,b) ((a)<(b)?(a):(b))
using HRESULT = int;
using DWORD = unsigned;
using UINT64 = uint64_t;
using BOOL = int;
enum { D3D_OK=0, S_OK=0, S_FALSE=1, D3DERR_INVALIDCALL=-2, D3DISSUE_BEGIN=1, D3DISSUE_END=2,
       D3DGETDATA_FLUSH=1, D3DQUERYTYPE_EVENT, D3DQUERYTYPE_OCCLUSION, D3DQUERYTYPE_TIMESTAMP,
       D3DQUERYTYPE_TIMESTAMPDISJOINT, D3DQUERYTYPE_TIMESTAMPFREQ, D3DQUERYTYPE_VERTEXSTATS,
       NINE_QUERY_STATE_FRESH=0, NINE_QUERY_STATE_RUNNING, NINE_QUERY_STATE_ENDED, NINE_QUERY_STATE_FAILED,
       OS_TIMEOUT_INFINITE=-1, SVGA_FENCE_FLAG_QUERY=1 };
struct D3DDEVINFO_D3DVERTEXSTATS { unsigned NumRenderedTriangles, NumExtraClippingTriangles; };
union pipe_query_result {
    uint64_t u64;
    bool b;
    struct {bool disjoint;} timestamp_disjoint;
    struct {unsigned c_invocations, c_primitives;} pipeline_statistics;
};
struct pipe_query { bool active; pipe_fence_handle *fence; };
struct NineDevice9 {};
struct NineQuery9 {
    struct {NineDevice9 *device;} base;
    pipe_query *pq;
    unsigned counter, type;
    int state;
    bool instant;
};
int polls;
struct svga_winsys_screen {
    int fence_signalled(void *, pipe_fence_handle *f, int) {
        assert(f); ++polls; return complete ? 0 : 1;
    }
    int fence_finish(void *, pipe_fence_handle *f, int, int) { return fence_signalled(this, f, 0); }
} fake;
struct pipe_context {
    bool end_query(pipe_context *svga, pipe_query *sq) {
        auto svga_context_flush = [](void *, pipe_fence_handle **out) { *out = no_fence ? nullptr : &fence; };
""" + end + r"""
        return true;
    }
} pipe;
pipe_context *nine_context_get_pipe_multithread(NineDevice9 *) { return &pipe; }
void nine_context_begin_query(NineDevice9 *, unsigned *, pipe_query *) { assert(false); }
void nine_context_end_query(NineDevice9 *, unsigned *, pipe_query *) { assert(false); }
bool nine_context_get_query_result(NineDevice9 *, pipe_query *sq, unsigned *, bool, bool wait,
                                   pipe_query_result *vresult) {
    struct {svga_winsys_screen *sws;} screen{&fake};
    struct {struct {void *screen;} pipe;} ctx{};
    auto svga = &ctx;
    auto svga_screen = [&](void *) { return &screen; };
""" + get + r"""
    return true;
}
""" + nine + r"""
void check() {
    NineDevice9 dev;
    pipe_query q{};
    NineQuery9 event{{&dev}, &q, 0, D3DQUERYTYPE_EVENT, NINE_QUERY_STATE_FRESH, true};
    BOOL value = 77;
    no_fence = true;
    assert(NineQuery9_GetData(&event, nullptr, 0, 0) == D3DERR_DRIVERINTERNALERROR);
    assert(NineQuery9_GetData(&event, &value, sizeof(value), 0) == D3DERR_DRIVERINTERNALERROR);
    assert(value == 77 && !polls);
    no_fence = false;
    complete = false;
    assert(NineQuery9_Issue(&event, D3DISSUE_END) == D3D_OK);
    assert(NineQuery9_GetData(&event, nullptr, 0, 0) == S_FALSE);
    now += 6000000000LL;
    assert(NineQuery9_GetData(&event, nullptr, 0, D3DGETDATA_FLUSH) == S_FALSE);
    complete = true;
    assert(NineQuery9_GetData(&event, &value, sizeof(value), 0) == S_OK && value == 1);
    no_fence = true;
    assert(NineQuery9_Issue(&event, D3DISSUE_END) == D3DERR_DRIVERINTERNALERROR);
    assert(NineQuery9_GetData(&event, nullptr, 0, 0) == D3DERR_DRIVERINTERNALERROR);
    assert(!q.fence && polls == 3);
    // Exercise the DDI debug assertions with the actual Nine HRESULTs.
    constexpr int D3DDDIQUERYTYPE_EVENT = 8;
    struct { int enmType; } query{D3DDDIQUERYTYPE_EVENT};
    auto pQuery = &query;
#define Assert assert
    HRESULT hr = NineQuery9_Issue(&event, D3DISSUE_END);
    """ + debug_check("GaDdiIssueQuery") + r"""
    hr = NineQuery9_GetData(&event, &value, sizeof(value), 0);
    """ + debug_check("GaDdiGetQueryData") + r"""
#undef Assert
    assert(hr == D3DERR_DRIVERINTERNALERROR && value == 1);
}
}
"""


ddi = (Path(__file__).resolve().parents[4] / "win/Graphics/Video/disp/wddm/gallium/GaDdi.cpp").read_text(encoding="utf-8")
layout = ddi.index("static bool gaSharedAlphaLayout(")
upload = ddi.index("static HRESULT gaUploadMip(")
MIP_LAYOUT = r"""
#include <cstring>
namespace mip_layout {
using UINT = unsigned;
struct Alloc { struct { UINT d3dWidth, height, pitch, width, format, cbSize; } SurfDesc; void *pvMem; };
struct Resource { Alloc *aAllocations; UINT cAllocations; };
using PVBOXWDDMDISP_RESOURCE = Resource*;
using PVBOXWDDMDISP_ALLOCATION = Alloc*;
""" + ddi[layout:ddi.index("\n}", layout) + 2] + r"""
using HANDLE = void*;
using HRESULT = int;
enum { E_FAIL = -1, E_INVALIDARG = -2, D3DPOOL_SYSTEMMEM = 2 };
struct RECT { int left, top, right, bottom; };
struct POINT {};
bool SUCCEEDED(int hr) { return hr >= 0; }
UINT vboxWddmCalcRowSize(UINT x, UINT w, UINT bpp) { return (w-x) * bpp; }
UINT vboxDDI2D3DFormat(UINT f) { return f; }
struct D3DLOCKED_RECT { int Pitch; void *pBits; };
struct IDirect3DSurface9 {
    int releases = 0;
    void Release() { ++releases; }
};
struct IDirect3DTexture9 {
    int releases = 0, unlock = 0;
    uint8_t bytes[32]{};
    IDirect3DSurface9 surface;
    int LockRect(UINT, D3DLOCKED_RECT *lock, const RECT *r, UINT) {
        *lock = {8, bytes + 8*r->top + r->left};
        return 0;
    }
    int UnlockRect(UINT) { return unlock; }
    int GetSurfaceLevel(UINT, IDirect3DSurface9 **p) { *p = &surface; return 0; }
    void Release() { ++releases; }
};
struct IDirect3DDevice9 {
    IDirect3DTexture9 tex;
    int updates = 0, result = 0;
    HANDLE alias = nullptr;
    int CreateTexture(UINT,UINT,UINT,UINT,UINT,int,IDirect3DTexture9 **out,HANDLE *ptr) {
        alias = ptr ? *ptr : nullptr;
        *out = &tex;
        return 0;
    }
    int UpdateSurface(IDirect3DSurface9*, const RECT*, IDirect3DSurface9*, const POINT*) {
        ++updates;
        return result;
    }
};
""" + ddi[upload:ddi.index("\n}", upload) + 2] + r"""
void check() {
    uint8_t data[72]{};
    data[5] = 37;
    Alloc src{{5,2,5,5,1,10}, data};
    IDirect3DDevice9 dev;
    RECT rect{0,0,5,2};
    auto send = [&](){ return gaUploadMip(&dev, &src, &rect, nullptr, nullptr); };
    assert(!send() && !dev.alias && dev.tex.bytes[8] == 37 && dev.tex.bytes[5] == 0);
    dev.tex.unlock = -9;
    assert(send() == -9 && dev.updates == 1 && dev.tex.releases == 2);
    rect.right = 2;
    src.SurfDesc = {2,2,4,2,2,8};
    src.pvMem = data + 48;
    dev.result = -7;
    assert(send() == -7 && dev.alias == data + 48 && dev.updates == 2);
    assert(dev.tex.releases == 3 && dev.tex.surface.releases == 2);
    src.SurfDesc.cbSize = 7;
    assert(send() == E_INVALIDARG && dev.updates == 2);
    src = {{5,2,5,5,1,10}, data};
    rect = {1,1,3,2};
    data[5] = 11;
    data[6] = 27;
    data[8] = 39;
    dev.tex.unlock = dev.result = 0;
    assert(!send() && dev.tex.bytes[8] == 37 && dev.tex.bytes[9] == 27 && dev.tex.bytes[11] == 0);
    rect.left = -1;
    assert(send() == E_INVALIDARG && dev.updates == 3);
    Alloc mips[] = {{{6,4,12},data}, {{2,2,4},data+48}, {{1,1,4},data+56}};
    Resource r{mips, 3};
    assert(!gaSharedAlphaLayout(&r, 2)); // A8L8, logical width 5. Nine predicts offset 64.
    mips[1].SurfDesc.pitch = 8;
    assert(!gaSharedAlphaLayout(&r, 2)); // Right pitch but different pointer.
    mips[2].pvMem = data+64;
    assert(gaSharedAlphaLayout(&r, 2));
    mips[2].pvMem = nullptr;
    assert(!gaSharedAlphaLayout(&r, 2));
    r.cAllocations = 1;
    mips[0].SurfDesc = {5,4,5};
    assert(!gaSharedAlphaLayout(&r, 1)); // Unaligned A4L4.
    mips[0].SurfDesc.pitch = 8;
    assert(gaSharedAlphaLayout(&r, 1));
}
}
"""

IDLE = r"""
namespace idle {
enum { PIPE_OK = 0, SVGA_HINT_FLAG_EXPORT_FENCE_FD = 1 };
struct svga_winsys_context { int imported_fence_fd = -1; unsigned hints = 0; };
struct vmw_svga_winsys_context {
    svga_winsys_context base;
    struct Counts { unsigned used, reserved, staged; } command, surface, shader, region;
    int batch_error;
    bool preemptive_flush, reserved_fence, must_flush;
};
#define vmw_svga_winsys_context(p) reinterpret_cast<struct vmw_svga_winsys_context *>(p)
""" + function(GALLIUM / "winsys/svga/drm/vmw_context.c", "vmw_swc_batch_idle") + r"""
#undef vmw_svga_winsys_context
void check() {
    vmw_svga_winsys_context v{};
    assert(vmw_swc_batch_idle(&v.base));
    for (auto *item : {&v.command.used, &v.command.reserved, &v.surface.used, &v.surface.staged,
                       &v.surface.reserved, &v.region.staged, &v.region.used, &v.region.reserved,
                       &v.shader.used, &v.shader.reserved, &v.shader.staged, &v.base.hints}) {
        *item = 1;
        assert(!vmw_swc_batch_idle(&v.base));
        *item = 0;
    }
    v.base.imported_fence_fd = 0;
    assert(!vmw_swc_batch_idle(&v.base));
    v.base.imported_fence_fd = -1;
    v.batch_error = -1;
    assert(!vmw_swc_batch_idle(&v.base));
    v.batch_error = 0;
    for (auto *flag : {&v.reserved_fence, &v.preemptive_flush}) {
        *flag = true;
        assert(!vmw_swc_batch_idle(&v.base));
        *flag = false;
    }
    assert(vmw_swc_batch_idle(&v.base));
}
}
"""

CASES = MIP_LAYOUT + IDLE + r"""
int main() {
    mip_layout::check();
    idle::check();
    NineBuffer9 b;
    const int poll = D3DLOCK_NOOVERWRITE | D3DLOCK_DONOTWAIT;
    no_fence = true;
    assert(attempt(&b, poll) == D3DERR_DRIVERINTERNALERROR);
    no_fence = false;
    for (int i = 0; i < 6; ++i)
        assert(attempt(&b, poll) == D3DERR_WASSTILLDRAWING);
    assert(last_wait == 0 && submissions == 2 && !releases);
    now += 5000000001LL;
    assert(attempt(&b, poll) == D3DERR_DRIVERINTERNALERROR);
    complete = true;
    assert(attempt(&b, poll) == 0 && releases == 1);
    complete = false;
    assert(attempt(&b, D3DLOCK_NOOVERWRITE) == D3DERR_DRIVERINTERNALERROR);
    assert(last_wait == 5000000000LL);
    assert(attempt(&b, D3DLOCK_DISCARD) == 0 && releases == 2);

    winsys w{8};
    svga_context ctx{&w}, other_ctx{&w};
    pipe_box box{1, 2, 3, 4, 5, 6};
    svga_texture t{(uintptr_t)&ctx, 8, 2, 33, box};
    assert(svga_same_readback(&t, &ctx, 2, 33, &box));
    assert(!svga_same_readback(&t, &other_ctx, 2, 33, &box));
    assert(!svga_same_readback(&t, &ctx, 2, 32, &box));
    assert(!svga_same_readback(&t, &ctx, 3, 33, &box));
    ++w.cid;
    assert(!svga_same_readback(&t, &ctx, 2, 33, &box));
    --w.cid;
    for (auto field : {&pipe_box::x, &pipe_box::y, &pipe_box::z,
                       &pipe_box::width, &pipe_box::height, &pipe_box::depth}) {
        pipe_box other = box;
        ++(other.*field);
        assert(!svga_same_readback(&t, &ctx, 2, 33, &other));
    }

    pipe_resource tex{FMT};
    map_ok = false;
    assert(!upload_box(&dev, &tex, 0, &box, FMT, data, 4, 0, &box) && !unmaps);
    map_ok = true;
    convert_ok = false;
    assert(!upload_box(&dev, &tex, 0, &box, FMT, data, 4, 0, &box) && unmaps == 1);
    convert_ok = true;
    assert(upload_box(&dev, &tex, 0, &box, FMT, data, 4, 0, &box) && unmaps == 2);
    check_retries();
    events::check();
    puts("Nine events, NOOVERWRITE, shared map identity and managed texture recovery passed");
}
"""


def main():
    source = "\n".join((STUBS, sync_block(), "    return 0;\n}",
                        readback(), event_query(),
                        function(NINE / "nine_state.c", "upload_box"), CASES))
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "probe.cpp").write_text(source, encoding="utf-8")
        if shutil.which("cl.exe"):
            command = ["cl.exe", "/nologo", "/std:c++17", "/EHsc", "/UNDEBUG", "probe.cpp"]
        else:
            compiler = shutil.which("clang++") or shutil.which("c++")
            if not compiler:
                raise RuntimeError("An x64 MSVC environment, clang++ or c++ is required")
            command = [compiler, "-std=c++17", "-UNDEBUG", "probe.cpp", "-o", "probe.exe"]
        subprocess.run(command, cwd=work, check=True, timeout=90)
        subprocess.run([str(work / "probe.exe")], cwd=work, check=True, timeout=15)


if __name__ == "__main__":
    main()
