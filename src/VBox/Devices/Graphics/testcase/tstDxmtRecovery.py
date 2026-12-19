"""Exercise actual SVGA restore and save paths with injected failures, without Metal."""
from pathlib import Path
import shutil
import subprocess
import tempfile


gfx = Path(__file__).resolve().parents[1]
dx = (gfx / "DevVGA-SVGA3d-dx-savedstate.cpp").read_text(encoding="utf-8")
svga = (gfx / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")


def function(text, marker):
    start = text.index(marker)
    return text[start:text.index("\n}", start) + 2] + "\n"


save_case = svga.split("case VMSVGA_FIFO_EXTCMD_SAVESTATE:", 1)[1].split("case VMSVGA_FIFO_EXTCMD_LOADSTATE:", 1)[0]
save_end = svga.split("VMSVGA_STATE_SAVE SaveState =", 1)[1].split("\n}", 1)[0]
mapped = dx.split("VMSVGA3D_MAPPED_SURFACE map;", 1)[1].split("\n            }", 1)[0]
# Exercise the real command-buffer preamble, stopping before command dispatch.
cmd_start = function(svga, "static SVGACBStatus vmsvgaR3CmdBufProcessCommands(").split("#ifdef VMSVGA_CMD_STATS", 1)[0]
code = r"""
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <vector>
#define RT_NOREF(...)
#define RT_FAILURE(rc) ((rc)<0)
#define RT_SUCCESS(rc) ((rc)>=0)
#define RT_ALIGN(n,a) (((n)+(a)-1)&~((a)-1))
#define AssertReturn(cond,rc) do { if (!(cond)) return (rc); } while (0)
#define AssertPtrReturn AssertReturn
#define AssertFailedReturn(rc) return (rc)
#define AssertRCReturn(rc,ret) AssertReturn(RT_SUCCESS(rc),ret)
#define AssertLogRelRCReturn AssertRCReturn
#define AssertLogRelMsgBreak(c,args) assert(c)
#define RT_VALID_PTR(p) ((p)!=nullptr)
#define Log(args)
#define LogFlow(args)
#define LogRelMax(limit,args)
enum SVGACBStatus {SVGA_CB_STATUS_COMPLETED,SVGA_CB_STATUS_COMMAND_ERROR};
constexpr int VINF_NOT_IMPLEMENTED=1;
#define VBOX_WITH_VMSVGA3D
#define VMSVGA3D_DX
enum { VINF_SUCCESS=0,VERR_NO_MEMORY=-1,VERR_INVALID_STATE=-2,VERR_SSM_DATA_UNIT_FORMAT_CHANGED=-3,
       SVGA3D_MAX_SURFACE_IDS=64, SVGA3D_MAX_CONTEXT_IDS=32, VGA_SAVEDSTATE_VERSION_VMSVGA_DX=1,
       VMSVGA_FIFO_EXTCMD_SAVESTATE=1,RT_INDEFINITE_WAIT=0,VMSVGA3D_SURFACE_MAP_READ=1,VMSVGA3D_MAP_F_NONE=0 };
constexpr uint32_t SVGA3D_INVALID_ID=~0u, SVGA_ID_INVALID=~0u;
using PSSMHANDLE=void*;
struct Surface {uint32_t id;};
struct Context {uint32_t cid;};
using PVMSVGA3DSURFACE=Surface*;
using PVMSVGA3DDXCONTEXT=Context*;
struct State {uint32_t cSurfaces=0,cDXContexts=0; Surface **papSurfaces=nullptr; Context **papDXContexts=nullptr;};
struct Svga {uint32_t idDXContextCurrent=SVGA_ID_INVALID;};
using PVMSVGA3DSTATE=State*;
using PVMSVGAR3STATE=Svga*;
struct CC {struct {State *p3dState; Svga *pSvgaR3State; void *pvFIFOExtCmdParam;} svga;};
using PVGASTATECC=CC*;
struct VGA {struct {bool f3DEnabled=true,fVMSVGA2dGBO=false;} svga;};
using PVGASTATE=VGA*;

int allocations,failAlloc,failLoad,failRead,reads,failWrite,unmaps;
std::vector<uint8_t> bytes;
struct Helper {
    int pfnSSMGetU32(PSSMHANDLE,uint32_t *p) {
        if (++reads==failRead) return -4;
        *p=2;
        return 0;
    }
    int pfnSSMPutBool(PSSMHANDLE,bool value) { assert(value); return failWrite==1?-8:0; }
    int pfnSSMPutMem(PSSMHANDLE,const void *data,size_t len) {
        if (failWrite==2) return -9;
        auto p=static_cast<const uint8_t*>(data);
        bytes.insert(bytes.end(),p,p+len);
        return 0;
    }
};
using PCPDMDEVHLPR3=Helper*;
struct Dev {Helper *pHlpR3;};
using PPDMDEVINS=Dev*;
void *RTMemAllocZ(size_t n){return ++allocations==failAlloc ? nullptr:calloc(1,n);}
int vmsvga3dDXLoadSurface(...) {return failLoad==1?-5:0;}
int vmsvga3dDXLoadContext(...) {return failLoad==2?-6:0;}
int switchResult,switchCalls,dispatched;
uint32_t fromCid,toCid;
int vmsvga3dDXSwitchContext(CC*,uint32_t from,uint32_t to) {
    ++switchCalls;
    fromCid=from;
    toCid=to;
    return switchResult;
}
""" + cmd_start + r"""
    ++dispatched;
    return CBstatus;
}
""" + function(dx,"int vmsvga3dDXLoadExec(") + r"""
struct VMSVGA_STATE_SAVE {PSSMHANDLE pSSM; int rc;};
using PVMSVGA_STATE_SAVE=VMSVGA_STATE_SAVE*;
bool legacy;
int transport,fifo,backend,calls;
bool vmsvga3dIsLegacyBackend(...) {return legacy;}
int vmsvgaR3SaveExecFifo(...){return fifo;}
int vmsvga3dSaveExec(...){assert(legacy);++calls;return backend;}
int vmsvga3dDXSaveExec(...){assert(!legacy);++calls;return backend;}
int vmsvgaR3RunExtCmdOnFifoThread(Dev *pDevIns,VGA *pThis,CC *pThisCC,int cmd,void *param,int) {
    if (transport) return transport;
    pThisCC->svga.pvFIFOExtCmdParam=param;
    switch(cmd) {
        case VMSVGA_FIFO_EXTCMD_SAVESTATE:
""" + save_case + r"""
    }
    pThisCC->svga.pvFIFOExtCmdParam=nullptr;
    return 0;
}
int save(Dev *pDevIns,VGA *pThis,CC *pThisCC,PSSMHANDLE pSSM) {
    int rc;
    VMSVGA_STATE_SAVE SaveState =""" + save_end + r"""
}

struct Mapping {uint8_t *pvData; uint32_t cbRow,cbRowPitch,cbDepthPitch,cRows;struct {unsigned d;} box;};
uint8_t pixels[]={1,2,3,4,99,99,5,6,7,8};
int vmsvga3dSurfaceMap(CC*,int*,void*,int,int,Mapping *m) {
    *m={pixels,2,2,6,2,{2}};
    return failWrite==3?-10:0;
}
int vmsvga3dSurfaceUnmap(...) {++unmaps;return failWrite==4?-11:0;}
int saveMapped(Helper *pHlp,CC *pThisCC,PSSMHANDLE pSSM){
    int rc,image=0;
    struct Mip {unsigned cbSurface;} mip{8},*pMipmapLevel=&mip;
    struct {unsigned cbRow;} dims{2};
    Mapping map;
""" + mapped + r"""
    return 0;
}
int main(){
    State state;
    Svga svga;
    CC cc{{&state,&svga,nullptr}};
    VGA vga;
    Helper helper;
    Dev dev{&helper};
    for(int i=0;i<14;++i){
        svga.idDXContextCurrent=i==0 ? SVGA_ID_INVALID:1;
        switchCalls=0;
        switchResult=i==11?-15:i==12?VINF_NOT_IMPLEMENTED:0;
        failAlloc=i>=1 && i<=6 ? i:0;
        failRead=i==7?1:i==8?2:0;
        failLoad=i==9?1:i==10?2:0;
        allocations=reads=0;
        int rc=vmsvga3dDXLoadExec(&dev,&vga,&cc,&helper,1,0);
        assert(rc==(failAlloc?-1:failRead?-4:failLoad==1?-5:failLoad==2?-6:i==11?-15:0));
        assert(switchCalls==(i>=11?1:0));
        if(switchCalls) assert(fromCid==SVGA_ID_INVALID && toCid==1);
        assert(svga.idDXContextCurrent==(i>=12 ? 1u:SVGA_ID_INVALID));
        assert(state.cSurfaces<=2 && state.cDXContexts<=2);
        if (!rc) assert(state.cSurfaces==2 && state.cDXContexts==2);
        if (failLoad==1) assert(state.cDXContexts==0);
        // The reset path dereferences every slot within the published counts.
        for(unsigned j=0;j<state.cSurfaces;++j){
            assert(state.papSurfaces && state.papSurfaces[j] && state.papSurfaces[j]->id==SVGA3D_INVALID_ID);
            free(state.papSurfaces[j]);
        }
        for(unsigned j=0;j<state.cDXContexts;++j){
            assert(state.papDXContexts && state.papDXContexts[j] && state.papDXContexts[j]->cid==SVGA3D_INVALID_ID);
            free(state.papDXContexts[j]);
        }
        free(state.papSurfaces);free(state.papDXContexts);state={};
    }
    // A failed switch cannot leave either context marked active. The next
    // submission must bind it again even when returning to the old context.
    auto submit=[&](uint32_t cid) {
        uint32_t offset=4,irq=0;
        auto status=vmsvgaR3CmdBufProcessCommands(&dev,&vga,&cc,cid,nullptr,8,&offset,&irq);
        assert(offset==4 && !irq);
        return status;
    };
    switchCalls=0;
    switchResult=-15;
    assert(submit(1)==SVGA_CB_STATUS_COMPLETED && submit(SVGA3D_INVALID_ID)==SVGA_CB_STATUS_COMPLETED);
    assert(!switchCalls && dispatched==2 && svga.idDXContextCurrent==1);
    assert(submit(2)==SVGA_CB_STATUS_COMMAND_ERROR && dispatched==2 && switchCalls==1);
    assert(fromCid==1 && toCid==2 && svga.idDXContextCurrent==SVGA3D_INVALID_ID);
    switchResult=0;
    assert(submit(1)==SVGA_CB_STATUS_COMPLETED && dispatched==3 && switchCalls==2);
    assert(fromCid==SVGA3D_INVALID_ID && toCid==1 && svga.idDXContextCurrent==1);
    switchResult=VINF_NOT_IMPLEMENTED;
    assert(submit(2)==SVGA_CB_STATUS_COMPLETED && dispatched==4 && switchCalls==3);
    assert(fromCid==1 && toCid==2 && svga.idDXContextCurrent==2);
    transport=-12;assert(save(&dev,&vga,&cc,&helper)==-12);
    transport=0;fifo=-13;assert(save(&dev,&vga,&cc,&helper)==-13 && calls==0);
    fifo=0;backend=-14;assert(save(&dev,&vga,&cc,&helper)==-14 && calls==1);
    legacy=true;assert(save(&dev,&vga,&cc,&helper)==-14 && calls==2);
    vga.svga.f3DEnabled=false;assert(save(&dev,&vga,&cc,&helper)==0 && calls==2);
    for(failWrite=0;failWrite<=4;++failWrite){
        unmaps=0;bytes.clear();
        int rc=saveMapped(&helper,&cc,&helper);
        assert(rc==(failWrite?-7-failWrite:0));
        assert(unmaps==(failWrite==3?0:1));
        if(!rc) assert(bytes==std::vector<uint8_t>({1,2,3,4,5,6,7,8}));
    }
    puts("SVGA partial restore, DX switches, FIFO save failures, padded planes and unmap checks passed");
}
"""
with tempfile.TemporaryDirectory() as work:
    path = Path(work) / "recovery.cpp"
    path.write_text(code, encoding="utf-8")
    exe = path.with_suffix(".exe")
    compiler = (["cl", "/nologo", "/std:c++17", "/EHsc", str(path)] if shutil.which("cl")
                else ["c++", "-std=c++17", str(path), "-o", str(exe)])
    subprocess.run(compiler, cwd=work, check=True)
    subprocess.run([str(exe)], cwd=work, check=True, timeout=15)
