"""Exercise the WDDM winsys submission and ownership paths with C11 failure injection."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
GALLIUM = ROOT / "mesa/mesa-24.0.2/src/gallium"
DRM = GALLIUM / "winsys/svga/drm"
CONTEXT = (DRM / "vmw_context.c").read_text(encoding="utf-8")
FENCE = (DRM / "vmw_fence.c").read_text(encoding="utf-8")
IO = (ROOT / "win/VBoxSVGA/winsys/vmw_screen_ioctl.c").read_text(encoding="utf-8")


def function(text, name):
    start = text.index("\n" + name + "(")
    return text[text.rindex("\n", 0, start) + 1:text.index("\n}", start) + 2] + "\n"


def probe():
    # Use the real Windows branches. There is intentionally no wait function
    # in this harness: submission must not synchronously wait on a fence.
    return r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define VBOX_WITH_MESA3D_COMPILE
#define RT_OS_WINDOWS
#define SVGA_FENCE_FLAG_EXEC 1
#define SVGA_HINT_FLAG_CAN_PRE_FLUSH 1
#define SVGA_HINT_FLAG_EXPORT_FENCE_FD 2
#define p_atomic_set(p,v) (*(p)=(v))
#define p_atomic_dec_zero(p) (--*(p)==0)
#define p_atomic_inc(p) (++*(p))
#define p_atomic_dec(p) (--*(p))
#define list_inithead(p) ((void)0)
#define list_delinit(p) ((void)0)
#define mtx_lock(p) ((void)0)
#define mtx_unlock(p) ((void)0)
#define cnd_wait(p,m) assert(0)
#define cnd_broadcast(p) ((void)0)
#define close(fd) assert(0)
#define FREE(p) free(p)
#define CALLOC_STRUCT(type) (oom ? NULL : calloc(1, sizeof(struct type)))
enum pipe_error {PIPE_OK, PIPE_ERROR, PIPE_ERROR_RETRY, PIPE_ERROR_OUT_OF_MEMORY};
enum { GA_FENCE_STATUS_NULL, GA_FENCE_STATUS_SUBMITTED, GA_FENCE_STATUS_SIGNALED };
typedef struct { uint32_t u32FenceStatus, u32FenceHandle, u32SubmittedSeqNo; } GAFENCEQUERY;
struct pipe_fence_handle;
struct list_head { int dummy; };
struct pb_fence_ops { int dummy; };
struct vmw_fence_ops { int dummy; };
struct vmw_winsys_screen { struct pb_fence_ops *fence_ops; };
struct env {
   void *pvEnv;
   int (*pfnRender)(void *, unsigned, void *, unsigned, GAFENCEQUERY *);
   void (*pfnFenceUnref)(void *, unsigned);
};
struct vmw_winsys_screen_wddm { struct vmw_winsys_screen base; struct env *pEnv; };
struct pb_fence_ops ops;
struct vmw_winsys_screen_wddm screen;
bool oom, synced;
int fail, submits, unrefs, validated, fenced, retired, invalidated;
unsigned sizes[10], status;
struct pipe_fence_handle *gpu;
int render(void *e, unsigned cid, void *data, unsigned size, GAFENCEQUERY *q) {
   assert(cid==42 && q && submits<10);
   sizes[submits++] = size;
   if (fail>0) { --fail; return 1; }
   if (!synced) *q=(GAFENCEQUERY){status,77,123};
   return 0;
}
void unref(void *e, unsigned handle) { assert(handle==77); ++unrefs; }
""" + FENCE[FENCE.index("struct vmw_fence\n{"):FENCE.index("\n};", FENCE.index("struct vmw_fence\n{"))+3] + "\n" + (
        function(FENCE, "vmw_fence_ops") + function(FENCE, "vmw_fence") +
        function(FENCE, "vmw_fence_create") + function(FENCE, "vmw_fence_bind_wddm") +
        function(IO, "vmw_ioctl_fence_unref") + function(IO, "vmw_ioctl_command") +
        function(FENCE, "void vmw_fence_destroy") + function(FENCE, "vmw_fence_reference")
    ) + r"""
struct svga_winsys_context { unsigned cid, hints; int imported_fence_fd; };
struct item { int validated; };
struct vmw_ctx_validate_item { bool referenced; struct item *vsurf, *vshader; };
struct slots { unsigned used, reserved, size, staged; struct vmw_ctx_validate_item items[1]; };
struct SVGAGuestPtr { unsigned offset,gmrId; };
struct vmw_buffer_relocation {
   unsigned offset; bool is_mob; void *buffer;
   struct {unsigned *id,*offset_into_mob;} mob;
   struct {struct SVGAGuestPtr *where;} region;
};
struct vmw_svga_winsys_context {
   struct svga_winsys_context base;
   struct vmw_winsys_screen *vws;
   struct pipe_fence_handle *reserved_fence;
   bool submission_failed, preemptive_flush;
   struct { unsigned used,reserved,size; char buffer[32]; } command;
   struct { unsigned used,reserved,size,staged; struct vmw_buffer_relocation relocs[1]; } region;
   struct slots surface,shader;
   unsigned seen_surfaces,seen_mobs,seen_regions;
   void *validate,*hash;
};
struct pb_buffer {int dummy;};
enum pipe_error pb_validate(struct pb_buffer *b, void *v, int flags) {
   assert(!v && !flags); ++invalidated; return PIPE_OK;
}
void pb_validate_foreach(void *v, enum pipe_error (*fn)(struct pb_buffer*,void*), void *data) {
   if (v) fn(NULL,data);
}
enum pipe_error pb_validate_validate(void *v){++validated;return PIPE_OK;}
void pb_validate_fence(void *v,struct pipe_fence_handle *f) {
   assert(f && !gpu);
   vmw_fence_reference(&screen.base,&gpu,f);
   ++fenced;
}
void pb_validate_destroy(void *v) { if (invalidated) assert(retired); }
void vmw_ioctl_context_destroy(struct vmw_winsys_screen *v,unsigned cid){assert(cid==42 && !retired++);}
#define vmw_dma_bufmgr_region_ptr(b,p) (memset((p),0,sizeof(*(p))), true)
#define vmw_svga_winsys_surface_reference(a,b) assert(retired)
#define vmw_svga_winsys_shader_reference(a,b) assert(retired)
#define _mesa_hash_table_clear(a,b) ((void)0)
#define _mesa_hash_table_destroy(a,b) ((void)0)
""" + "".join(function(CONTEXT, name) for name in (
        "vmw_svga_winsys_context", "vmw_swc_prepare_fence", "vmw_swc_unvalidate",
        "vmw_swc_reserve", "vmw_swc_flush", "vmw_swc_destroy")) + r"""
int main(void) {
   struct env env = {NULL,render,unref};
   screen.base.fence_ops=&ops;
   screen.pEnv=&env;
   struct vmw_svga_winsys_context *c=calloc(1,sizeof(*c));
   c->vws=&screen.base;
   c->command.size=32;
   struct svga_winsys_context *s=&c->base;
   s->cid=42;
   s->imported_fence_fd=-1;
   struct pipe_fence_handle *out=NULL;
   oom=true;
   assert(!vmw_swc_reserve(s,4,0));
   assert(vmw_swc_flush(s,&out)==PIPE_ERROR_OUT_OF_MEMORY);
   assert(!out && !validated && !submits && !fenced);
   oom=false;
   fail=1;
   assert(vmw_swc_flush(s,&out)==PIPE_ERROR && !out && !c->submission_failed);
   assert(submits==1 && !sizes[0] && !fenced && !unrefs);
   submits=0;
   assert(vmw_swc_reserve(s,4,0));
   c->command.used=4;
   // A later allocation failure cannot lose the handle, even when its
   // initial status query failed. The validation list owns a separate ref.
   oom=true;
   assert(vmw_swc_reserve(s,4,0));
   assert(vmw_swc_flush(s,&out)==PIPE_OK && out && out==gpu);
   assert(sizes[0]==4 && vmw_fence(out)->handle==77 && !vmw_fence(out)->mask);
   vmw_fence_reference(c->vws,&out,NULL);
   assert(!unrefs);
   vmw_fence_reference(c->vws,&gpu,NULL);
   assert(unrefs==1);
   oom=false;
   status=GA_FENCE_STATUS_SIGNALED;
   assert(vmw_swc_flush(s,&out)==PIPE_OK && vmw_fence(out)->mask==SVGA_FENCE_FLAG_EXEC);
   vmw_fence_reference(c->vws,&out,NULL);
   vmw_fence_reference(c->vws,&gpu,NULL);
   assert(unrefs==2);
   synced=true;
   assert(vmw_swc_flush(s,&out)==PIPE_OK && vmw_fence(out)->mask==SVGA_FENCE_FLAG_EXEC);
   vmw_fence_reference(c->vws,&out,NULL);
   vmw_fence_reference(c->vws,&gpu,NULL);
   assert(unrefs==2);
   synced=false;
   status=GA_FENCE_STATUS_SUBMITTED;
   fail=1;
   assert(vmw_swc_reserve(s,8,0));
   c->command.used=8;
   assert(vmw_swc_flush(s,&out)==PIPE_ERROR && !out && gpu);
   assert(submits==5 && sizes[3]==8 && sizes[4]==0);
   assert(!vmw_fence(gpu)->mask && unrefs==2);
   vmw_fence_reference(c->vws,&gpu,NULL);
   assert(unrefs==3);
   fail=2;
   assert(vmw_swc_reserve(s,12,0));
   c->command.used=12;
   c->surface.used=1;
   c->validate=c;
   assert(vmw_swc_flush(s,&out)==PIPE_ERROR && !out && !gpu);
   assert(invalidated==1 && fenced==4 && submits==7 && unrefs==3);
   assert(!vmw_swc_reserve(s,4,0));
   assert(vmw_swc_flush(s,&out)==PIPE_ERROR && submits==7);
   vmw_swc_destroy(s);
   assert(retired==1 && unrefs==3);
   puts("WDDM: fence reservation, submission, ownership and failed retirement passed");
}
"""


if __name__ == "__main__":
    kmt = (ROOT / "win/VBoxGL/GaDrvEnvKMT.cpp").read_text(encoding="utf-8")
    assert "pFenceQuery, 0, false) ? 0 : 1;" in kmt
    context = (GALLIUM / "drivers/svga/svga_context.c").read_text(encoding="utf-8")
    assert "if (result == PIPE_OK)\n      svga_screen_cache_flush(" in context
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "probe.c").write_text(probe(), encoding="utf-8")
        compiler = (["cl.exe", "/nologo", "/std:c11", "/UNDEBUG", "probe.c"] if shutil.which("cl.exe")
                    else ["cc", "-std=c11", "-UNDEBUG", "probe.c", "-o", "probe.exe"])
        subprocess.run(compiler, cwd=work, check=True, timeout=90)
        subprocess.run([str(work / "probe.exe")], cwd=work, check=True, timeout=15)
