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
    start = source.index("static bool\n" + name + "(")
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


CASES = r"""
int main() {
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
    puts("Nine NOOVERWRITE, shared map identity and managed texture recovery passed");
}
"""


def main():
    source = "\n".join((STUBS, sync_block(), "    return 0;\n}",
                        readback(),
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
