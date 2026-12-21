"""Run selected production functions with injected failures, without a GPU."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from svga_display_baseline import check_display


src = Path(__file__).resolve().parents[4]
gfx = src / "VBox/Devices/Graphics"
source = (gfx / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")


def run(code, capture=False):
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "probe.cpp"
        path.write_text("#include <initializer_list>\n" + code, encoding="utf-8")
        exe = path.with_suffix(".exe")
        compiler = (["cl", "/nologo", "/std:c++17", "/EHsc", str(path)] if shutil.which("cl")
                    else ["c++", "-std=c++17", str(path), "-o", str(exe)])
        subprocess.run(compiler, cwd=work, check=True)
        return subprocess.run([str(exe)], cwd=work, timeout=15, check=True,
                              stdout=subprocess.PIPE if capture else None).stdout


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
check_display(run, code)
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

# Inject failures on both sides of the map insertion. Never destroy an
# unrelated target on duplicate token or free guest-owned VRAM.
run(r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#define VBOX_WITH_VMSVGA3D
#define Assert(expr) ((void)0)
#define AssertReturn(expr,rc) do { if(!(expr)) return (rc); } while(0)
#define RT_SUCCESS(rc) ((rc)>=0)
enum {VERR_NO_MEMORY=-1,VERR_INVALID_PARAMETER=-2,VERR_NOT_SUPPORTED=-3,VERR_INVALID_HANDLE=-4,
      PDMDISPLAYOUTPUTTARGETFORMAT_B8G8R8X8_I=1,PDMDISPLAYOUTPUTTARGETFORMAT_YUVI420=2,
      PDM_DISPLAY_OUTPUT_TARGET_FIXED_SIZE=1,VMSVGA_VRAM_OFFSET_SCREEN_TARGET=42};
struct VMSVGAOUTPUTTARGETCREATEPARMS {
    unsigned idScreen=0,enmFormat=1,cWidth=10,cHeight=10,uFlags=0,u64OutputTargetToken=17;
};
struct VMSVGAOUTPUTTARGET {
    struct {uint64_t Key;} coreOutputTarget;
    struct {unsigned idScreen,enmFormat,cWidth,cHeight,cbOutputBuffer;
            uint64_t *pu64UpdateSequenceNumber;void *pvOutputBuffer;} desc;
    bool fAllocatedBuffer;
    uint64_t u64UpdateSequenceNumber;
};
struct VMSVGASCREENOBJECT {unsigned cWidth=10,cHeight=10,offVRAM=42;};
struct Map {int critSectOutputTargets,treeOutputTargets;};
using PVMSVGAR3STATE=Map*;
struct Host {struct {unsigned u32MaxWidth=100,u32MaxHeight=100;bool f3DEnabled=true;} svga;};
struct Context {struct {Map *pSvgaR3State;} svga;uint8_t pbVRam[400];};
using PVGASTATE=Host*;
using PVGASTATECC=Context*;
int fail,attempts,live;
void *RTMemAllocZ(size_t n){if(++attempts==fail)return nullptr; ++live;return calloc(1,n);}
void RTMemFree(void *p){assert(p && live>0);--live;free(p);}
int RTCritSectEnter(int*){return fail==3 ? -3 : 0;}
void RTCritSectLeave(int*){}
bool RTAvlU64Insert(int*,void*){return fail!=4;}
int vmsvga3dCreateOutputTarget(Host*,Context*,VMSVGAOUTPUTTARGET*){return fail==5 ? -5 : 0;}
""" + function(source, "static int vmsvgaR3CreateOutputTarget(") + r"""
int main(){
    Host host; Map map{}; Context cc{{&map}};
    VMSVGAOUTPUTTARGETCREATEPARMS params;
    VMSVGASCREENOBJECT screen;
    for(unsigned offset : {42u,0u}) {
        screen.offVRAM=offset;
        for(fail=1;fail<=6;++fail){
            if(!offset && fail==2) continue;
            attempts=0;
            VMSVGAOUTPUTTARGET *out=nullptr;
            int rc=vmsvgaR3CreateOutputTarget(&host,&cc,&params,&screen,&out,false);
            assert((rc==0)==(fail==6));
            if(fail<5) assert(!out);
            else {
                assert(out && out->fAllocatedBuffer==bool(offset));
                if(offset) RTMemFree(out->desc.pvOutputBuffer);
                else assert(out->desc.pvOutputBuffer==cc.pbVRam);
                RTMemFree(out);
            }
            assert(live==0);
        }
    }
    puts("SVGA: allocation, registration and backend failure ownership passed");
}
""")

dx = (gfx / "DevVGA-SVGA3d-dx-dx11.cpp").read_text(encoding="utf-8")
run(r"""
#include <cstdint>
#include <cstdio>
#include <cassert>
#include <algorithm>
#define VBOX_WITH_DXMT
#define FAILED(hr) ((hr)<0)
#define RT_SUCCESS(rc) ((rc)>=0)
#define RT_FAILURE(rc) ((rc)<0)
#define RT_MIN std::min
#define RT_MAX std::max
#define RT_ELEMENTS(a) (sizeof(a)/sizeof(a[0]))
#define RTListForEach(head,it,T,link) for (it=*(head); it; it=it->next)
#define LogRelMax(n,args)
#define LogRel(args)
#define Assert assert
#define AssertReturnVoid assert
#define AssertContinue assert
#define DECLINLINE(t) inline t
#define S_OK 0
#define S_FALSE 1
#define VINF_SUCCESS 0
#define VINF_TRY_AGAIN 1
#define VINF_CALLBACK_RETURN 2
#define D3D11_ASYNC_GETDATA_DONOTFLUSH 1
#define PDMDISPLAYOUTPUTTARGETFORMAT_B8G8R8X8_I 1
using HRESULT=int;
using BOOL=int;
struct SVGASignedRect { int left,top,right,bottom; };
#include <cstring>
#include <cstdlib>
#define RTMemAlloc std::malloc
""" + function(dx, "struct DXVramClips") + r""";
struct VMSVGAHWSCREEN {
    DXVramClips vramClips{};
    bool fReadingBack=false,fReadbackDeviceLost=false,fOverflow=false,fPrimaryCopied=false;
    bool fScreenEventReady=false;
    uint64_t cMapRetries=0,nsOutputCopies=0;
    uint64_t cScreenCopies=0,nsScreenCopies=0,nsSlowestCopy=0;
    uint64_t nsReadbackStarted=0,nsReadbackRetry=0,u64ReadbackFence=1;
    unsigned cUpdates=1,idxLastUpdate=0,cReadbackFailures=0,cHwScreenWidth=10,cHwScreenHeight=10;
    struct { SVGASignedRect rect; uint64_t u64ReadbackFence; } aUpdates[2]={{{2,3,5,7},1},{}};
    SVGASignedRect overflowRect{};
    void *pScreenTextureSRV=nullptr,*pScreenReadbackQuery=nullptr;
};
struct VMSVGAHWOUTPUTTARGET {};
struct VMSVGAOUTPUTTARGET {
    VMSVGAHWOUTPUTTARGET *pHwOutputTarget;
    struct {unsigned enmFormat,cWidth,cHeight;} desc{1,10,10};
    uint64_t u64UpdateSequenceNumber=0;
    VMSVGAOUTPUTTARGET *next=nullptr;
    int result=0;
};
struct VMSVGASCREENOBJECT {
    VMSVGAHWSCREEN *pHwScreen;
    VMSVGAOUTPUTTARGET *pScreenOutputTarget,*listOutputTargets;
    bool fDefined=true, fModified=false;
    unsigned cWidth=10, cHeight=10, fuScreen=0, offVRAM=0;
};
struct Device {int reason=0;int GetDeviceRemovedReason(){return reason;}};
struct Context {
    int submissions=0, queries=0, result=S_OK;
    void End(void*) {}
    void Flush() {++submissions;}
    int GetData(void*,BOOL*,unsigned,unsigned flags) {
        assert(flags==D3D11_ASYNC_GETDATA_DONOTFLUSH);
        ++queries;
        return result;
    }
};
struct DXDEVICE {Device *pDevice;Context *pImmediateContext;};
using PVMSVGA3DSTATE=DXDEVICE*;
struct State {struct {DXDEVICE *p3dState;bool f3DEnabled=true,fGFBRegisters=false,fVMSVGA2dGBO=false;} svga;};
using PVGASTATECC=State*;
using PVGASTATE=State*;
#define PDMDEVINS_2_DATA(ins,T) pThisCC
#define VMSVGA_VRAM_OFFSET_SCREEN_TARGET UINT32_MAX
#define SVGA_SCREEN_DEACTIVATE 1
#define SVGA_SCREEN_BLANKING 2
int allocations, refreshes, hwAllocations;
VMSVGAHWOUTPUTTARGET restoredHw;
VMSVGAOUTPUTTARGET restored{&restoredHw};
int vmsvgaR3CreateScreenOutputTarget(State*,State*,VMSVGASCREENOBJECT *screen,VMSVGAOUTPUTTARGET **out){
    assert(!*out && !screen->listOutputTargets);
    if(++allocations==1) return -1;
    *out=screen->listOutputTargets=&restored;
    return 0;
}
int vmsvga3dCreateOutputTarget(State*,State*,VMSVGAOUTPUTTARGET *out){
    assert(!out->pHwOutputTarget);
    ++hwAllocations;
    out->pHwOutputTarget=&restoredHw;
    return 0;
}
void vmsvgaR3VBVAResize(State*,State*,bool modeChange){
    assert(modeChange);
    ++refreshes;
}
""" + function(source, "void vmsvgaR3RecoverScreenOutputTarget(") + r"""
DXDEVICE *dxDeviceGet(DXDEVICE *dx){return dx;}
uint64_t now;
uint64_t RTTimeNanoTS(){return now;}
int notifications;
int dxHwOutputTargetConvert(VMSVGAOUTPUTTARGET*,Context*,void*,unsigned,unsigned,SVGASignedRect){return 0;}
unsigned copied;
int dxHwOutputTargetReadback(VMSVGAOUTPUTTARGET *target,Context*,SVGASignedRect const*,unsigned count,uint8_t const*){
    copied=count;
    return target->result;
}
void ASMAtomicWriteU64(uint64_t *p,uint64_t v){*p=v;}
void vmsvgaR3UpdateScreen(State*,VMSVGASCREENOBJECT*,int x,int y,int w,int h){
    assert(x==2 && y==3 && w==3 && h==4);
    ++notifications;
}
""" + "".join(function(dx, marker) for marker in (
    "DECLINLINE(int) dxFenceCmp64(", "static SVGASignedRect dxReadbackBounds(",
    "static uint64_t dxRectArea(", "static bool dxUseSparseReadback(",
    "static void dxStartScreenReadback(", "static void dxExpandScreenRect(",
    "static void dxDrainScreenOverflow(", "static void dxRequeueScreenUpdates(",
    "static uint32_t dxCollectCompletedRects(", "static bool dxReadbackDeviceLost(",
    "static void dxSubmitScreenReadback(", "static void dxRetryScreenReadback(",
    "static bool dxReadbackTimedOut(", "static void dxProcessPendingUpdates(")) + r"""
int main(){
    Device device;
    Context ctx;
    DXDEVICE dx{&device,&ctx};
    State state{{&dx}};
    VMSVGAHWSCREEN hw;
    VMSVGAHWOUTPUTTARGET target;
    VMSVGAOUTPUTTARGET primary{&target}, secondary{&target};
    VMSVGASCREENOBJECT screen{&hw,&primary,&primary};
    auto pump=[&](){dxProcessPendingUpdates(&state,&screen);};
    auto submit=[&](){dxSubmitScreenReadback(&screen,&dx);};
    submit();
    ctx.result=S_FALSE;
    now=4999999999ULL;
    pump();
    assert(ctx.submissions==1);
    ++now;
    pump();
    assert(hw.fReadingBack && ctx.submissions==2);
    now+=5000000000ULL;
    ctx.result=S_OK;
    primary.result=VINF_TRY_AGAIN;
    pump();
    assert(!hw.fReadingBack && ctx.submissions==2 && hw.nsReadbackRetry>now);
    assert(hw.cUpdates==1 && hw.aUpdates[0].u64ReadbackFence==hw.u64ReadbackFence);
    // Neither incoming draws nor the normal FIFO tick may bypass backoff.
    for(int i=0;i<20;++i){
        int before=ctx.submissions, queries=ctx.queries;
        assert(hw.nsReadbackRetry>now && hw.nsReadbackRetry-now<=2000000000ULL);
        if(i>=3) assert(hw.nsReadbackRetry-now==2000000000ULL);
        now=hw.nsReadbackRetry-1;
        for(int j=0;j<50;++j){pump();submit();}
        assert(ctx.submissions==before && ctx.queries==queries && !notifications);
        ++now;
        pump();
        assert(hw.fReadingBack && ctx.submissions==before+1);
        ctx.result=i%2 ? -1 : S_OK;
        primary.result=i%4 ? -1 : VINF_CALLBACK_RETURN;
        pump();
        assert(!hw.fReadingBack && hw.cUpdates==1 && !primary.u64UpdateSequenceNumber);
    }
    // No more guest draws. The next successful FIFO tick must publish once.
    now=hw.nsReadbackRetry;
    ctx.result=S_OK;
    primary.result=0;
    pump();pump();pump();
    assert(notifications==1 && primary.u64UpdateSequenceNumber==1);
    assert(!hw.cUpdates && !hw.cReadbackFailures && !hw.nsReadbackRetry);
    assert(hw.cScreenCopies==1 && hw.nsScreenCopies==hw.nsSlowestCopy);
    // A secondary still mapping must not force a second primary copy.
    hw={}; primary.next=&secondary; secondary.result=VINF_TRY_AGAIN;
    submit();pump();
    assert(notifications==1 && primary.u64UpdateSequenceNumber==2);
    primary.result=VINF_CALLBACK_RETURN;
    const int readyQueries=ctx.queries;
    for(int i=0;i<16;++i) pump();
    assert(ctx.queries==readyQueries && hw.cMapRetries==17 && notifications==1);
    secondary.result=0;
    pump();
    assert(ctx.queries==readyQueries);
    assert(notifications==2 && primary.u64UpdateSequenceNumber==2 && secondary.u64UpdateSequenceNumber==1);
    // Loss in flight or during backoff latches until the screen is recreated.
    for(bool delayed : {false,true}){
        hw={}; primary.next=nullptr; primary.result=0;
        ctx.result=-1; device.reason=0;
        submit();
        if(delayed){pump();pump();assert(hw.nsReadbackRetry);now=hw.nsReadbackRetry;}
        device.reason=-1; ctx.result=S_OK;
        int before=ctx.submissions,queries=ctx.queries;
        pump();
        device.reason=0;
        for(int j=0;j<100;++j){pump();submit();}
        assert(hw.fReadbackDeviceLost && hw.cUpdates==1 && !hw.nsReadbackRetry && !hw.fReadingBack);
        assert(ctx.submissions==before && ctx.queries==queries && notifications==2);
    }
    // Missing primary: no empty GPU batches, no false completion.
    hw={};screen.pScreenOutputTarget=screen.listOutputTargets=nullptr;
    int before=ctx.submissions;
    submit();pump();
    assert(hw.nsReadbackRetry && ctx.submissions==before && notifications==2);
    for(unsigned flags : {SVGA_SCREEN_DEACTIVATE, SVGA_SCREEN_BLANKING}){
        screen.fuScreen=flags;
        now=hw.nsReadbackRetry;
        pump();
        assert(!allocations && hw.nsReadbackRetry>now);
    }
    screen.fuScreen=0;
    now=hw.nsReadbackRetry;
    submit();pump(); // A draw on the deadline must not keep deferring recovery.
    assert(allocations==1 && !refreshes && hw.nsReadbackRetry>now && ctx.submissions==before);
    for(int j=0;j<50;++j) pump();
    assert(allocations==1 && !screen.fModified && notifications==2);
    now=hw.nsReadbackRetry;
    pump();pump();
    assert(allocations==2 && refreshes==1 && screen.fModified && notifications==3);
    assert(screen.pScreenOutputTarget==&restored && restored.u64UpdateSequenceNumber==1);
    hw={};restored.pHwOutputTarget=nullptr;
    submit();now=hw.nsReadbackRetry;pump();pump();
    assert(hwAllocations==1 && allocations==2 && refreshes==1 && notifications==4);
    assert(restored.u64UpdateSequenceNumber==2);
    hw={};hw.vramClips.pending().cRects=12;
    submit();
    hw.vramClips.pending().cRects=2;
    pump();
    assert(copied==12 && hw.vramClips.pending().cRects==2 && !hw.vramClips.submitted().cRects);
    puts("Readback timeouts, static recovery, bounded backoff, secondary map and device loss passed");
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

# Execute the production view lookup and upload paths with an instrumented D3D device.
run(r"""
#include <cassert>
#include <cstdint>
enum { VINF_SUCCESS = 0, VERR_INVALID_PARAMETER = -1, VERR_INVALID_STATE = -2,
       VERR_NOT_SUPPORTED = -3, VERR_NOT_AVAILABLE = -4, SVGA3D_INVALID_ID = -1,
       VMSVGA3D_VIEWTYPE_SHADERRESOURCE, VMSVGA3D_RESTYPE_TEXTURE_2D = 1,
       D3D11_USAGE_DEFAULT = 0, SVGA3D_SURFACE_BIND_DEPTH_STENCIL = 8 };
#define AssertReturn(c,r) do { if (!(c)) return (r); } while (0)
#define AssertRCReturn(c,r) AssertReturn((c) >= 0,r)
#define ASSERT_GUEST_RETURN AssertReturn
#define SUCCEEDED(c) ((c) >= 0)
#define FAILED(c) ((c) < 0)
#define RT_SUCCESS SUCCEEDED
#define RT_UNTRUSTED_VALIDATED_FENCE()
using UINT = uint32_t;
using HRESULT = int;
using SVGA3dShaderResourceViewId = int;
struct DXVIEW { struct { void *pView; } u; };
struct SVGACOTableDXSRViewEntry { int sid; };
struct Backend { DXVIEW paShaderResourceView[1]; };
struct Context { struct { SVGACOTableDXSRViewEntry paSRView[1]; } cot; Backend *pBackendDXContext; };
using PVMSVGA3DDXCONTEXT = Context*;
int dxShaderResourceViewId(Context*, int id) { return id; }
int svgaShaderResourceViewId(Context*, int id) { return id; }
enum Format {
""" + ", ".join(sorted(set(re.findall(r"case (DXGI_FORMAT_\w+):", function(dx, "static bool dxUploadLayout("))))) + r"""
};
struct ID3D11Resource {};
struct ID3D11ShaderResourceView {};
struct Texture {
    int enmResType;
    struct { ID3D11Resource *pResource; } u;
    int enmD3D11Usage;
    Format enmDxgiFormat;
};
using PVMSVGA3DBACKENDSURFACE = Texture*;
struct Surface {
    Texture *pBackendSurface;
    UINT multiSampleCount;
    struct { UINT surfaceFlags; } f;
    UINT cxBlock, cyBlock, cbBlock, cbPitchBlock, cLevels;
} surf;
using PVMSVGA3DSURFACE = Surface*;
struct State { bool pBackend; };
using PVMSVGA3DSTATE = State*;
struct Host { struct { State *p3dState; } svga; };
using PVGASTATECC = Host*;
int attempts, creates;
int dxEnsureResource(Host*, int, Surface **s, ID3D11Resource**) {
    *s = &surf;
    return ++attempts == 1 ? -7 : 0;
}
int dxShaderResourceViewCreate(Host*, const SVGACOTableDXSRViewEntry*, Surface*, ID3D11ShaderResourceView **v) {
    static ID3D11ShaderResourceView view;
    *v = &view;
    return ++creates == 1 ? -1 : 0;
}
int dxViewInit(DXVIEW *v, Surface*, Context*, int, int, ID3D11ShaderResourceView *p) {
    v->u.pView = p;
    return 0;
}
bool dxCanUploadColor2D(Surface*) { return false; }
struct SVGA3dSurfaceImageId { UINT sid, face, mipmap; };
struct SVGA3dBox { UINT x, y, z, w, h, d; };
struct VMSVGA3D_MAPPED_SURFACE { UINT cbRow; const void *pvData; };
struct Size { UINT width, height; };
struct Mip { Size mipmapSize; } mip;
using PVMSVGA3DMIPMAPLEVEL = Mip*;
int vmsvga3dSurfaceFromSid(State*, UINT, Surface **p) { *p = &surf; return 0; }
int vmsvga3dMipmapLevel(Surface*, UINT, UINT, Mip **m) { *m = &mip; return 0; }
void vmsvgaR3ClipBox(Size*, SVGA3dBox*) {}
struct D3D11_BOX { UINT left, top, front, right, bottom, back; } last;
UINT D3D11CalcSubresource(UINT level, UINT face, UINT levels) { return level + face * levels; }
struct Device {
    int calls, error;
    int GetDeviceRemovedReason() { return error; }
    void UpdateSubresource(ID3D11Resource*, UINT, const D3D11_BOX *box, const void*, UINT, UINT) {
        ++calls;
        last = *box;
    }
} dev;
struct DXDEVICE { Device *pImmediateContext, *pDevice; } backend{&dev, &dev};
DXDEVICE *dxDeviceGet(State*) { return &backend; }
""" + function(dx, "static int dxEnsureShaderResourceView(") + function(dx, "static bool dxUploadLayout(")
    + "int " + function(dx, "vmsvga3dBackUploadTexture2D(") + r"""
int main() {
    State state{true};
    Host host{{&state}};
    Backend b{};
    Context ctx{{}, &b};
    DXVIEW *view = nullptr;
    assert(dxEnsureShaderResourceView(&host, &ctx, 0, &view) == -7 && !view && !creates);
    assert(dxEnsureShaderResourceView(&host, &ctx, 0, &view) == VERR_INVALID_STATE && !view);
    assert(!dxEnsureShaderResourceView(&host, &ctx, 0, &view) && view && view->u.pView);
    assert(!dxEnsureShaderResourceView(&host, &ctx, 0, &view) && attempts == 4 && creates == 2);
    ID3D11Resource resource;
    Texture tex{1, {&resource}, 0, DXGI_FORMAT_BC1_UNORM};
    surf = {&tex, 1, {}, 4, 4, 8, 8, 1};
    mip = {{7, 5}};
    SVGA3dSurfaceImageId id{};
    uint8_t data[64]{};
    VMSVGA3D_MAPPED_SURFACE buffer{42, data};
    SVGA3dBox box{0, 0, 0, 7, 5, 1};
    auto upload = [&](UINT pitch){ return vmsvga3dBackUploadTexture2D(&host, &id, &box, &buffer, 2, pitch); };
    assert(!upload(24) && last.right == 8 && last.bottom == 8 && dev.calls == 1);
    buffer.cbRow--;
    assert(upload(24) == VERR_INVALID_PARAMETER && dev.calls == 1);
    assert(upload(15) == VERR_NOT_SUPPORTED);
    box.w = 3;
    assert(upload(24) == VERR_NOT_SUPPORTED);
    box.x = 4;
    assert(!upload(8) && last.left == 4 && last.right == 8);
    surf.cbPitchBlock = 4;
    assert(upload(8) == VERR_NOT_SUPPORTED);
    surf = {&tex, 1, {}, 1, 1, 2, 2, 1};
    tex.enmDxgiFormat = DXGI_FORMAT_B5G5R5A1_UNORM;
    assert(!upload(8) && last.right == 7 && last.bottom == 5);
    surf.multiSampleCount = 2;
    assert(upload(8) == VERR_NOT_SUPPORTED);
    surf.multiSampleCount = 1;
    dev.error = -1;
    assert(upload(8) == VERR_NOT_AVAILABLE);
}
""")
