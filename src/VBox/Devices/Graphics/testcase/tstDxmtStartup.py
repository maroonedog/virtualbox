"""Run selected production functions with injected failures, without a GPU."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


src = Path(__file__).resolve().parents[4]
gfx = src / "VBox/Devices/Graphics"
source = (gfx / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")


def run(code):
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "probe.cpp"
        path.write_text("#include <initializer_list>\n" + code, encoding="utf-8")
        exe = path.with_suffix(".exe")
        compiler = (["cl", "/nologo", "/std:c++17", "/EHsc", str(path)] if shutil.which("cl")
                    else ["c++", "-std=c++17", str(path), "-o", str(exe)])
        subprocess.run(compiler, cwd=work, check=True)
        subprocess.run([str(exe)], cwd=work, timeout=15, check=True)


def extract(name):
    a=re.search(r'static (?:int|void) '+name+r'\([^;{}]*\)\s*\{',source).start()
    return source[a:source.index('\n}',a)+2]
caps=extract('vmsvgaR3GetCaps')
pwr=extract('vmsvgaR3PowerOnDevice')
code=r"""
#include <cstdint>
#include <cassert>
#include <cstring>
#include <cstdlib>
#include <cstdio>
#define VBOX_WITH_VMSVGA3D
#define RT_FAILURE(rc) ((rc)<0)
#define RT_SUCCESS(rc) ((rc)>=0)
#define RT_ZERO(x) memset(x,0,sizeof(x))
#define VINF_SUCCESS 0
#define LogRel(x)
#define SVGA_FIFO_CAPABILITIES 0
#define SVGA_CAP2_NONE 0
static int failure, initFailure;
struct State { bool fVMSVGA10=true,fVmSvga3=false; struct {bool f3DEnabled=true,fVMSVGA2dGBO=false;uint32_t u32DeviceCaps=0,u32DeviceCaps2=0,au32DevCaps[1]={1};} svga; };
using PVGASTATE=State*;
using PPDMDEVINS=void*;
struct Backend {int pfnPowerOn(...){return failure;}} backend;
struct Interfaces {Backend *pFuncs3D=&backend;bool pFuncsGBO=true,pFuncsDX=true;};
using PVMSVGAR3STATE=Interfaces*;
struct Host {struct { Interfaces *pSvgaR3State;uint32_t pau32FIFO[1]; } svga;};
using PVGASTATECC=Host*;
int vmsvgaR3Init3dInterfaces(...){return initFailure;}
void vmsvgaR3InitFIFO(...){}
void vmsvgaR3Init3DCaps(...){}
void vmsvgaR3InitFIFO3D(...){}
"""
for prefix in ['SVGA_CAP_', 'SVGA_CAP2_', 'SVGA_FIFO_CAP_']:
    names=sorted(set(re.findall(prefix+r'[A-Z0-9_]+',caps))-{'SVGA_CAP2_NONE'})
    assert len(names)<32
    for bit,name in enumerate(names):
        code+=f'#define {name} (1u<<{bit})\n'
code+=caps+'\n'+pwr+r"""
int main(){
 for(bool v3 : {true,false}) {
    State vm; vm.fVmSvga3=v3;
    Interfaces table; Host cc={{&table,{0}}};
    auto &s=vm.svga;
    failure=0;
    vmsvgaR3PowerOnDevice(nullptr,&vm,&cc,false);
    const uint32_t accel=SVGA_CAP_DX|SVGA_CAP_3D|SVGA_CAP_GBOBJECTS;
    assert((s.u32DeviceCaps&accel)==accel && s.u32DeviceCaps2);
    failure=-1;
    vmsvgaR3PowerOnDevice(nullptr,&vm,&cc,false);
    assert(!s.f3DEnabled && !(s.u32DeviceCaps&accel) && !s.u32DeviceCaps2 && !s.au32DevCaps[0]);
    assert(s.u32DeviceCaps&SVGA_CAP_SCREEN_OBJECT_2);
    vmsvgaR3GetCaps(&vm,&cc,&s.u32DeviceCaps,&s.u32DeviceCaps2,cc.svga.pau32FIFO);
    assert(!(s.u32DeviceCaps&accel) && !s.u32DeviceCaps2);
    s.fVMSVGA2dGBO=true;table.pFuncs3D=nullptr;table.pFuncsDX=false;
    vmsvgaR3PowerOnDevice(nullptr,&vm,&cc,false);
    assert((s.u32DeviceCaps&accel)==SVGA_CAP_GBOBJECTS && (s.u32DeviceCaps2&SVGA_CAP2_CURSOR_MOB));
    table={};s.fVMSVGA2dGBO=false;s.f3DEnabled=true;
    s.u32DeviceCaps=123;s.u32DeviceCaps2=456;s.au32DevCaps[0]=789;
    assert(vmsvgaR3PowerOnDevice(nullptr,&vm,&cc,true)==failure);
    assert(s.u32DeviceCaps==123 && s.u32DeviceCaps2==456 && s.au32DevCaps[0]==789);
    initFailure=-2; s.f3DEnabled=true;
    assert(vmsvgaR3PowerOnDevice(nullptr,&vm,&cc,true)==initFailure);
    initFailure=0;
 }
 puts("SVGA2/3: success, backend failure, reset, 2D GBO, saved capability preservation passed");
}
"""

run(code)


def buffer(src):
    start=src.index('  dummy_cbuffer_info_.length = 65536;')
    return src[start:src.index('\n};', start)]
after=buffer((src / 'libs/dxmt-0.60/src/dxmt/dxmt_context.cpp').read_text(encoding='utf-8'))
code=r"""
#include <cstdint>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#define DXMT_NATIVE
#define DXMT_PAGE_SIZE 4096
namespace wsi {
void* aligned_malloc(size_t size,size_t alignment) { assert(size==65536&&alignment==4096);return nullptr; }
void aligned_free(void* p) {assert(!p);}
}
struct MTLD3DError{const char* why; MTLD3DError(const char* msg):why(msg){}};
unsigned char data[65538];
struct Info {
  uint64_t length;
  struct {void* p;void set(void*v){p=v;}void*get(){return p;}} memory;
  int options;
};
int mode, calls;
struct Device {
  void* newBuffer(Info &i){
    ++calls;assert(!i.memory.get()&&i.length==65536);
    if(mode!=2)i.memory.set(data+1);
    return mode==1?nullptr:data+1;
  }
} device;
enum {WMTResourceOptionCPUCacheModeWriteCombined=1,WMTResourceStorageModeShared=2,WMTResourceHazardTrackingModeUntracked=4,kEncodingContextCPUHeapSize=256};
void *alloc(size_t n){return mode==3?nullptr:std::malloc(n);}
#define malloc alloc
bool test(){
  Info dummy_cbuffer_info_{};
  void *dummy_cbuffer_host_=nullptr,*dummy_cbuffer_=nullptr,*cpu_buffer_=nullptr;
  try {
"""+after+r"""
    free(cpu_buffer_);
    return true;
  } catch (const MTLD3DError& e){printf("Expected error: %s\n",e.why);return false;}
}
int main(){
  for(mode=0;mode<4;++mode){
    calls=0;memset(data,0xaa,sizeof(data));
    assert(test()==(mode==0));assert(calls==1);
    assert(data[0]==0xaa && data[65537]==0xaa);
    for(int i=1;i<=65536;++i)assert(data[i]==(mode==0?0:0xaa));
  }
  puts("64 KiB startup path: zero fill, guard bytes, missing buffer/mapping/CPU heap passed");
}
"""

run(code)


def function(text, marker):
    start = text.index(marker)
    return text[start:text.index("\n}", start) + 2] + "\n"


main = (src / "VBox/Main/src-client/VMMDevInterface.cpp").read_text(encoding="utf-8")
vga = (gfx / "DevVGA.cpp").read_text(encoding="utf-8")
case = main.split("case VBOX_GRAPHICS_DEVCAP_3D:", 1)[1].split("} break;", 1)[0]
run(r"""
#include <cassert>
#include <cstdio>
#include <cstdint>
#define VBOX_WITH_VMSVGA
#define VBOX_WITH_VMSVGA3D
#define DECLCALLBACK(t) t
#define RT_FROM_MEMBER(base, type, member) (base)
#define PDMDEVINS_2_DATA(dev, type) (dev)
#define PDMIBASE_QUERY_INTERFACE(base, type) (hasStatus ? &status : nullptr)
#define RT_SUCCESS(rc) ((rc)>=0)
#define LogRelMax(n, args)
using BOOL = int;
enum { TRUE=1, FALSE=0, GraphicsFeature_Acceleration3D=1 };
struct State { bool fVMSVGAEnabled=true, f3DEnabled=true; struct {bool f3DEnabled;} svga; } state;
struct Port { State *pDevIns=&state; struct {void *p3dState;} svga; } port;
using PVGASTATECC=Port*;
using PVGASTATE=State*;
using PPDMIBASE=Port*;
""" + function(vga, "static DECLCALLBACK(bool) vgaR3PortIs3DEnabled(") + r"""
struct Status {bool (*pfnIsEnabled)(Port*)=vgaR3PortIs3DEnabled;} status;
using PPDMIDISPLAY3DSTATUS=Status*;
bool hasVM=true, hasPort=true, hasStatus=true;
struct Console {
    struct SafeVMPtrQuiet {
        SafeVMPtrQuiet(Console*){}
        bool isOk(){return hasVM;}
        void *rawUVM(){return nullptr;}
        SafeVMPtrQuiet *vtable(){return this;}
        int pfnPDMR3QueryDeviceLun(void*,const char*,int,int,Port**base){
            *base=hasPort?&port:nullptr;
            return hasPort?0:-1;
        }
    };
};
struct Graphics {
    void IsFeatureEnabled(int, BOOL *flag){*flag=state.f3DEnabled;}
} graphics;
unsigned guest(){
    Console *pConsole=nullptr;
    Graphics *pGraphicsAdapter=&graphics;
    uint32_t value=0, *pCapValue=&value;
""" + case + r"""
    }
    return value;
}
int main(){
    state.svga.f3DEnabled=true;
    assert(!guest());
    port.svga.p3dState=&state;
    assert(guest());
    state.svga.f3DEnabled=false;
    assert(!guest());
    state.svga.f3DEnabled=true;
    for(auto flag : {&hasVM,&hasPort,&hasStatus,&state.f3DEnabled}){
        *flag=false;assert(!guest());*flag=true;
    }
    puts("ARM guest capability: configured, unavailable, powered, failed and missing port passed");
}
""")

dx = (gfx / "DevVGA-SVGA3d-dx-dx11.cpp").read_text(encoding="utf-8")
run(r"""
#include <cstdint>
#include <cstdio>
#include <cassert>
#define VBOX_WITH_DXMT
#define SUCCEEDED(hr) ((hr)>=0)
#define LogRelMax(n,args)
struct VMSVGAHWSCREEN {
    bool fReadingBack=true,fReadbackRetried=false;
    uint64_t nsReadbackStarted=0,u64ReadbackFence=2;
    unsigned cUpdates=1,idxLastUpdate=0;
    struct {uint64_t u64ReadbackFence;} aUpdates[2]={{1},{0}};
};
#define RT_ELEMENTS(a) (sizeof(a)/sizeof(a[0]))
struct VMSVGASCREENOBJECT { VMSVGAHWSCREEN *pHwScreen; };
struct Device {int reason=0;int GetDeviceRemovedReason(){return reason;}};
struct DXDEVICE { Device *pDevice; };
uint64_t now;
int submissions;
uint64_t RTTimeNanoTS(){return now;}
void dxStartScreenReadback(VMSVGASCREENOBJECT *screen, DXDEVICE*){
    screen->pHwScreen->nsReadbackStarted=now;
    ++submissions;
}
""" + function(dx, "static void dxRequeueScreenUpdates(") +
    function(dx, "static void dxRetryScreenReadback(") +
    function(dx, "static bool dxReadbackTimedOut(") + r"""
int main(){
    Device device;
    DXDEVICE dx{&device};
    VMSVGAHWSCREEN hw;
    VMSVGASCREENOBJECT screen{&hw};
    now=4999999999ULL;
    assert(!dxReadbackTimedOut(&screen,&dx));
    ++now;
    assert(dxReadbackTimedOut(&screen,&dx) && hw.fReadingBack && submissions==1);
    now+=5000000000ULL;
    assert(dxReadbackTimedOut(&screen,&dx) && !hw.fReadingBack && submissions==1);
    assert(hw.cUpdates==1 && hw.aUpdates[0].u64ReadbackFence==2);
    hw={}; device.reason=-1;
    assert(dxReadbackTimedOut(&screen,&dx) && !hw.fReadingBack && submissions==1);
    hw={}; device.reason=0;
    dxRetryScreenReadback(&screen,&dx);
    assert(hw.fReadingBack && submissions==2);
    dxRetryScreenReadback(&screen,&dx);
    assert(!hw.fReadingBack && submissions==2 && hw.cUpdates==1);
    puts("Readback timeout, transient failure, bounded retry, removed device and dirty rectangles passed");
}
""")

gallium = src / "VBox/Additions/3D/mesa/mesa-24.0.2/src/gallium"
texture = (gallium / "drivers/svga/svga_resource_texture.c").read_text(encoding="utf-8")
nine = (gallium / "frontends/nine/surface9.c").read_text(encoding="utf-8")
run(r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#define PIPE_MAP_DONTBLOCK 1
int status, waits, drops;
struct svga_winsys_screen { int fence_signalled(svga_winsys_screen*,void*,int){return status;} };
struct pipe_screen {
    svga_winsys_screen *sws;
    bool fence_finish(pipe_screen*,void*,void*,uint64_t timeout) {
        assert(timeout==5000000000ULL);++waits;return true;
    }
    void fence_reference(pipe_screen*,void **ref,void*){*ref=nullptr;++drops;}
};
#define svga_screen(x) (x)
struct svga_texture {struct {pipe_screen *screen;} b;void *readback_fence;bool invalid=false;};
void svga_set_texture_rendered_to(svga_texture *tex){tex->invalid=true;}
""" + function(texture, "static bool\nsvga_texture_readback_ready(") + r"""
using HRESULT=int;
enum { D3D_OK=0,D3DERR_INVALIDCALL=-1,E_OUTOFMEMORY=-2,D3DPOOL_SYSTEMMEM,D3DPOOL_DEFAULT,PIPE_MAP_READ };
struct pipe_resource {};
struct pipe_transfer {int stride=4;} transfer;
struct pipe_box {unsigned z;};
int mode, copies, unmaps, releases;
uint8_t data[4];
struct pipe_context {
    uint8_t *texture_map(pipe_context*,pipe_resource*,int,int,pipe_box*,pipe_transfer **t){
        if(mode==1)return nullptr;
        *t=&transfer;return data;
    }
    void texture_unmap(pipe_context*,pipe_transfer *t){assert(t==&transfer);++unmaps;}
} ctx;
struct NineSurface9 {
    struct {int Width,Height;} desc;
    struct {pipe_resource *resource;int pool;struct {int format;} info;struct {NineSurface9 *device;} base;} base;
    int pending_uploads_counter,layer,level,stride,allocator,data;
};
void u_box_origin_2d(...){}
int p_atomic_read(int *v){return *v;}
void nine_csmt_process(...){}
pipe_context *NineDevice9_GetPipe(...){return &ctx;}
uint8_t *nine_get_pointer(...){return mode==2?nullptr:data;}
void util_copy_rect(...){++copies;}
void nine_pointer_weakrelease(...){++releases;}
""" + function(nine, "HRESULT\nNineSurface9_CopyDefaultToMem(") + r"""
int main(){
    svga_winsys_screen sws;
    pipe_screen screen{&sws};
    svga_texture tex{{&screen},&screen};
    status=1;
    assert(!svga_texture_readback_ready(&tex,PIPE_MAP_DONTBLOCK) && !waits && !drops);
    status=0;
    assert(svga_texture_readback_ready(&tex,PIPE_MAP_DONTBLOCK) && !waits && drops==1);
    tex.readback_fence=&screen;
    status=1;
    assert(svga_texture_readback_ready(&tex,0) && waits==1 && drops==2);
    tex.readback_fence=&screen;
    status=-1;
    assert(!svga_texture_readback_ready(&tex,PIPE_MAP_DONTBLOCK) && tex.invalid && drops==3);
    NineSurface9 dst={},src={};
    dst.base.base.device=&dst;
    dst.base.pool=D3DPOOL_SYSTEMMEM; src.base.pool=D3DPOOL_DEFAULT;
    mode=1;assert(NineSurface9_CopyDefaultToMem(&dst,&src)<0 && !unmaps && !copies);
    mode=2;assert(NineSurface9_CopyDefaultToMem(&dst,&src)<0 && unmaps==1 && !copies);
    mode=0;assert(NineSurface9_CopyDefaultToMem(&dst,&src)==0 && unmaps==2 && copies==1 && releases==1);
    puts("D3D9 pending, signalled and failed fences, map and destination failures passed");
}
""")
