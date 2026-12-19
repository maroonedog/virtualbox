"""Exercise the actual Nine managed uploads, LOD migration and autogen in isolation."""
from pathlib import Path
import shutil
import subprocess
import tempfile


GALLIUM = Path(__file__).resolve().parents[3] / "mesa/mesa-24.0.2/src/gallium"


def function(source, name):
    start = source.index("\n" + name + "(")
    start = source.rindex("\n", 0, start) + 1
    return source[start:source.index("\n}", start) + 2]


STUBS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

typedef int BOOL, HRESULT;
#define DBG(...)
#define ERR(...)
#define NINE_WINAPI
#define MIN2(a,b) ((a)<(b)?(a):(b))
#define MAX2(a,b) ((a)>(b)?(a):(b))
#define DIV_ROUND_UP(a,b) (((a)+(b)-1)/(b))
#define FAILED(hr) ((hr)<0)
#define BASETEX_REGISTER_UPDATE(t) ((void)0)
#define NINE_MAX_SAMPLERS 1
enum { D3DERR_OUTOFVIDEOMEMORY=-1, D3D_OK=0, D3DPOOL_MANAGED,
       D3DRTYPE_TEXTURE, D3DRTYPE_CUBETEXTURE, D3DRTYPE_VOLUMETEXTURE,
       D3DUSAGE_AUTOGENMIPMAP=1, D3DTEXF_POINT=1,
       PIPE_TEX_FILTER_NEAREST=1, PIPE_TEX_FILTER_LINEAR=2 };

struct pipe_box { int x, y, z, width, height, depth; };
struct pipe_resource {
    unsigned width0, height0, depth0, array_size, last_level, format;
    struct pipe_screen *screen;
};
struct nine_state { struct NineBaseTexture9 *texture[1]; };
struct device { struct nine_state state; };
struct NineBaseTexture9 {
    struct {
        struct { struct device *device; } base;
        struct pipe_resource info, *resource;
        unsigned type, pool, usage;
    } base;
    struct { unsigned lod, lod_resident; bool dirty; } managed;
    unsigned level_count, bind_count, mipfilter;
    bool dirty_mip;
    void *view[2];
};
struct subresource { struct pipe_box box; unsigned uploads; };
struct NineTexture9 {
    struct NineBaseTexture9 base;
    struct subresource surfaces[4];
    struct pipe_box dirty_rect;
};
struct NineCubeTexture9 {
    struct NineBaseTexture9 base;
    struct subresource surfaces[24];
    struct pipe_box dirty_rect[6];
};
struct NineVolumeTexture9 {
    struct NineBaseTexture9 base;
    struct subresource volumes[4];
    struct pipe_box dirty_box;
};
#define NineTexture9(t) ((struct NineTexture9 *)(t))
#define NineCubeTexture9(t) ((struct NineCubeTexture9 *)(t))
#define NineVolumeTexture9(t) ((struct NineVolumeTexture9 *)(t))
#define NineSurface9_SetResource(...)
#define NineVolume9_SetResource(...)
#define pipe_sampler_view_reference(...)
#define pipe_resource_reference(...)
#define nine_context_set_texture(...)
#define nine_context_get_pipe_release(...)
#define util_format_get_blockwidth(format) (format)
#define util_format_get_blockheight(format) (format)
static unsigned u_minify(unsigned x, unsigned l) { return MAX2(1u, x >> l); }
static HRESULT upload(struct subresource *s, const struct pipe_box *box) {
    s->box = *box;
    ++s->uploads;
    return D3D_OK;
}
#define NineSurface9_UploadSelf(s,b) upload(&(s),b)
#define NineVolume9_UploadSelf(v,b) upload(&(v),b)

struct pipe_context {
    void (*resource_copy_region)(struct pipe_context *, struct pipe_resource *,
        unsigned, unsigned, unsigned, unsigned, struct pipe_resource *,
        unsigned, const struct pipe_box *);
};
static unsigned copied[4][6], generated;
static void copy(struct pipe_context *pipe, struct pipe_resource *dst, unsigned l,
                 unsigned x, unsigned y, unsigned z, struct pipe_resource *src,
                 unsigned m, const struct pipe_box *box) {
    assert(src != dst && l <= dst->last_level && m <= src->last_level);
    assert(z < dst->array_size && (unsigned)box->z == z && !x && !y);
    assert(!box->x && !box->y && (unsigned)box->width == u_minify(src->width0, m));
    assert((unsigned)box->height == u_minify(src->height0, m));
    assert((unsigned)box->depth == u_minify(src->depth0, m));
    assert(!copied[l][z]);
    copied[l][z] = m + 1;
}
static struct pipe_context gpu = {copy};
#define nine_context_get_pipe_acquire(device) (&gpu)
static struct pipe_resource *allocate(struct pipe_resource *templ) {
    static struct pipe_resource resources[2];
    static unsigned slot;
    slot ^= 1;
    resources[slot] = *templ;
    return &resources[slot];
}
#define nine_resource_create_with_retry(d,s,t) allocate(t)
#define util_max_layer(res,level) ((res)->array_size-1)
#define nine_context_gen_mipmap(d,t,r,b,l,f,z,filter) do { \
    assert((r) && !(b) && (l)==3 && !(f) && (z)==5); ++generated; \
} while (0)
"""

CASES = r"""
int main(void) {
    struct NineTexture9 t = {0};
    struct NineCubeTexture9 cube = {0};
    struct NineVolumeTexture9 volume = {0};
    struct NineBaseTexture9 *b = &t.base;
    struct pipe_resource info = {8,8,1,1,3,1};
    struct pipe_box box;
    b->base.pool = D3DPOOL_MANAGED;
    b->base.type = D3DRTYPE_TEXTURE;
    b->base.info = info;
    b->level_count = 4;
    b->managed.dirty = true;
    /* mip0 [1,2) and mip1 [1,2) merge into [1,4) in base coordinates. */
    u_box_3d(1,1,0,3,3,1,&t.dirty_rect);
    assert(NineBaseTexture9_UploadSelf(b) == D3D_OK && !b->managed.dirty);
    box = t.surfaces[1].box;
    assert(!box.x && !box.y && box.width == 2 && box.height == 2);
    assert(t.surfaces[0].box.x == 1 && t.surfaces[0].box.width == 3);
    assert(t.surfaces[3].box.width == 1);

    /* A trailing odd texel does not justify a map beyond the mip extent. */
    memset(t.surfaces, 0, sizeof(t.surfaces));
    b->base.info.width0 = 5;
    b->level_count = 3;
    b->managed.dirty = true;
    u_box_3d(4,0,0,1,1,1,&t.dirty_rect);
    assert(NineBaseTexture9_UploadSelf(b) == D3D_OK);
    assert(t.surfaces[0].uploads == 1 && !t.surfaces[1].uploads && !t.surfaces[2].uploads);

    /* Compressed mip regions cover whole blocks, stopping at the edge. */
    b->base.info.width0 = 10;
    b->base.info.format = 4;
    b->managed.dirty = true;
    u_box_3d(4,4,0,6,4,1,&t.dirty_rect);
    assert(NineBaseTexture9_UploadSelf(b) == D3D_OK);
    box = t.surfaces[1].box;
    assert(!box.x && !box.y && box.width == 5 && box.height == 4);

    b = &cube.base;
    b->base.type = D3DRTYPE_CUBETEXTURE;
    b->base.pool = D3DPOOL_MANAGED;
    b->level_count = 4;
    info.array_size = 6;
    b->base.info = info;
    b->base.resource = &info;
    b->managed.lod = 1;
    assert(NineBaseTexture9_UploadSelf(b) == D3D_OK);
    for (unsigned l=0; l<3; ++l)
        for (unsigned face=0; face<6; ++face)
            assert(copied[l][face] == l+2);
    memset(copied, 0, sizeof(copied));
    b->managed.lod = 0;
    b->managed.dirty = true;
    u_box_3d(1,1,0,3,3,1,&cube.dirty_rect[5]);
    assert(NineBaseTexture9_UploadSelf(b) == D3D_OK);
    for (unsigned face=0; face<6; ++face) {
        assert(!copied[0][face] && cube.surfaces[face].uploads == 1);
        for (unsigned l=1; l<4; ++l)
            assert(copied[l][face] == l);
    }
    assert(cube.surfaces[11].box.width == 2 && !cube.surfaces[10].uploads);

    /* Neither the missing-resource path nor generation requires a sampler. */
    b->dirty_mip = true;
    b->base.resource = NULL;
    NineBaseTexture9_GenerateMipSubLevels(b);
    assert(b->dirty_mip && !generated);
    b->base.resource = &info;
    NineBaseTexture9_GenerateMipSubLevels(b);
    assert(!b->dirty_mip && generated == 1);

    memset(copied, 0, sizeof(copied));
    b = &volume.base;
    info.array_size = 1;
    info.depth0 = 8;
    b->base.info = info;
    b->base.resource = &info;
    b->base.type = D3DRTYPE_VOLUMETEXTURE;
    b->base.pool = D3DPOOL_MANAGED;
    b->level_count = 4;
    b->managed.lod = 1;
    b->managed.dirty = true;
    u_box_3d(1,1,1,3,3,3,&volume.dirty_box);
    assert(NineBaseTexture9_UploadSelf(b) == D3D_OK);
    assert(copied[0][0] == 2 && !volume.volumes[0].uploads);
    assert(!volume.volumes[1].box.z && volume.volumes[1].box.depth == 2);
    puts("Nine managed mip bounds, cube LOD, volume slices and autogen passed");
    return 0;
}
"""


def main():
    src = (GALLIUM / "frontends/nine/basetexture9.c").read_text(encoding="utf-8")
    boxes = (GALLIUM / "auxiliary/util/u_box.h").read_text(encoding="utf-8")
    code = "\n".join((STUBS, function(boxes, "u_box_3d"),
                      function(src, "nine_managed_mip_box"),
                      function(src, "NineBaseTexture9_CreatePipeResource"),
                      function(src, "NineBaseTexture9_UploadSelf"),
                      function(src, "NineBaseTexture9_GenerateMipSubLevels"), CASES))
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "probe.c").write_text(code, encoding="utf-8")
        if shutil.which("cl.exe"):
            command = ["cl.exe", "/nologo", "/std:c11", "/UNDEBUG", "probe.c"]
        else:
            command = [shutil.which("clang") or "cc", "-std=c11", "-UNDEBUG",
                       "probe.c", "-o", "probe.exe"]
        subprocess.run(command, cwd=work, check=True, timeout=90)
        subprocess.run([str(work / "probe.exe")], cwd=work, check=True, timeout=15)


if __name__ == "__main__":
    main()
