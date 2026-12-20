"""Execute SVGA FIFO mode changes and VBVA updates with a mock display connector."""
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parent.parent


def function(src, signature):
    start = src.index("\n" + signature + "(") + 1
    return src[start:src.index("\n}", start) + 2]


STUBS = r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#define Assert assert
#define AssertRC(rc) ((void)(rc))
#define AssertLogRelRCReturn(rc,ret) if ((rc)<0) return (ret)
#define ASSERT_GUEST_RETURN(cond,rc) if (!(cond)) return (rc)
#define ASSERT_GUEST_LOGREL_MSG_RETURN(cond,msg,rc) ASSERT_GUEST_RETURN(cond,rc)
#define ASSERT_GUEST_RETURN_VOID(cond) if (!(cond)) return
#define RT_LIKELY(x) (x)
#define RT_ELEMENTS(a) (sizeof(a)/sizeof((a)[0]))
#define RT_ALIGN(x,n) (((x)+(n)-1)&~((n)-1))
#define RT_ZERO(x) ((x)={})
#define RT_NOREF(x) ((void)(x))
#define RT_UNTRUSTED_VALIDATED_FENCE()
#define STAM_REL_COUNTER_INC(...)
#define Log(...)
#define RTThreadSelf() 1
using int32 = int32_t;
using PPDMDEVINS = void *;
constexpr uint32_t VMSVGA_VAL_UNINITIALIZED=UINT32_MAX, VMSVGA_VRAM_OFFSET_SCREEN_TARGET=UINT32_MAX;
enum { VINF_SUCCESS=0, VERR_INVALID_PARAMETER=-1, VERR_INVALID_STATE=-2,
       VMSVGA_ACTION_CHANGEMODE_BIT=0, VMSVGA_ACTION_OUTPUTTARGETS_BIT=1,
       SVGA_SCREEN_MUST_BE_SET=1, SVGA_SCREEN_IS_PRIMARY=2, SVGA_SCREEN_DEACTIVATE=4,
       SVGA_SCREEN_BLANKING=8, VBVA_SCREEN_F_ACTIVE=1, VBVA_SCREEN_F_DISABLED=2, VBVA_SCREEN_F_BLANK2=4 };
struct SVGASignedRect { int left, top, right, bottom; };
struct SVGAFifoCmdUpdate { unsigned x, y, width, height; };
struct VBVACMDHDR { int16_t x,y; uint16_t w,h; };
struct VBVAINFOVIEW { unsigned u32ViewIndex, u32ViewSize, u32MaxScreenSize; };
struct VBVAINFOSCREEN {
    int i32OriginX,i32OriginY;
    unsigned u32ViewIndex,u32StartOffset,u32LineSize,u32Width,u32Height,u16BitsPerPixel,u16Flags;
};
struct VMSVGAOUTPUTTARGET {
    struct { void *pvOutputBuffer; unsigned cbOutputBuffer; } desc;
    volatile uint64_t u64UpdateSequenceNumber;
};
struct VMSVGASCREENOBJECT {
    unsigned idScreen,fuScreen,cWidth,cHeight,cBpp,cbPitch,cDpi,offVRAM;
    int xOrigin,yOrigin;
    bool fModified, fDefined;
    VMSVGAOUTPUTTARGET *pScreenOutputTarget;
};
struct Backend { bool pfnChangeMode; };
struct State { VMSVGASCREENOBJECT aScreens[2]; Backend *pFuncs3D; };
using PVMSVGAR3STATE = State *;
struct VGA {
    struct {
        unsigned uWidth,uHeight,uBpp,uHostBpp,cbScanline,u32MaxWidth,u32MaxHeight,u32ActionFlags;
        bool fEnabled,f3DEnabled,fVMSVGA2dGBO,fGFBRegisters;
        struct { unsigned cx,cy,xRight,yHighWC,yLowWC; } viewport;
    } svga;
    unsigned vram_size,cMonitors,last_bpp,last_width,last_height,last_scr_width,last_scr_height;
};
using PVGASTATE = VGA *;
struct Connector {
    std::string calls;
    int result=0;
    VBVACMDHDR update{};
    unsigned screen=0;
    void *vram=nullptr;
    void pfnLFBModeChange(Connector*,bool) { calls+='L'; }
    int pfnVBVAResize(Connector*,VBVAINFOVIEW*,VBVAINFOSCREEN *s,void *v,bool) {
        calls+='R'; vram=v; screen=s->u32ViewIndex; return result;
    }
    void pfnVBVAUpdateBegin(Connector*,unsigned id) { assert(id==screen); calls+='B'; }
    void pfnVBVAUpdateProcess(Connector*,unsigned id,VBVACMDHDR *cmd,size_t size) {
        assert(id==screen && size==sizeof(update)); update=*cmd; calls+='P';
    }
    void pfnVBVAUpdateEnd(Connector*,unsigned id,int x,int y,int w,int h) {
        assert(id==screen && x==update.x && y==update.y && w==update.w && h==update.h);
        calls+='E';
    }
};
struct Worker { int Thread; };
struct R3 { struct { State *pSvgaR3State; void *p3dState; Worker *pFIFOIOThread; } svga;
            Connector *pDrv; void *pbVRam; };
using PVGASTATECC = R3 *;
bool ASMAtomicBitTestAndClear(unsigned *v,unsigned n) {
    bool set=(*v & (1u<<n))!=0; *v &= ~(1u<<n); return set;
}
uint64_t ASMAtomicReadU64(volatile uint64_t *p) { return *p; }
void ASMAtomicWriteU64(volatile uint64_t *p,uint64_t n) { *p=n; }
void vmsvga3dChangeMode(R3 *cc) { cc->pDrv->calls+='3'; }
void vmsvga3dDestroyScreen(R3*,VMSVGASCREENOBJECT*) { assert(false); }
void vmsvgaR3OutputTargets(VGA*,R3 *cc) { cc->pDrv->calls+='O'; }
"""

CASES = r"""
int main() {
    VGA v{};
    State state{};
    Worker thread{1};
    Connector out;
    uint8_t vram[512]{};
    R3 cc{{&state,&state,&thread},&out,vram};
    auto &s=state.aScreens[0];
    auto &mode=v.svga;
    v.cMonitors=2; v.vram_size=sizeof(vram);
    mode.uWidth=8; mode.uHeight=4; mode.uBpp=mode.uHostBpp=32;
    mode.u32MaxWidth=mode.u32MaxHeight=1024;
    mode.fEnabled=mode.fGFBRegisters=true;
    auto change=[&](const char *expected, unsigned flags=1) {
        out.calls.clear();
        mode.u32ActionFlags=flags;
        vmsvgaR3FifoPendingActions(nullptr,&v,&cc);
        assert(out.calls==expected && !mode.u32ActionFlags);
    };
    // A guest UPDATE before DEFINE is ignored. No second guest UPDATE is needed.
    SVGAFifoCmdUpdate cmd{0,0,8,4};
    vmsvgaR3CmdUpdate(&v,&cc,&cmd);
    assert(out.calls.empty());
    change("LRBPEO",3);
    assert(out.vram==vram && out.update.w==8 && out.update.h==4);
    change("",0);
    mode.fVMSVGA2dGBO=true;
    change("LRBPE");
    // Incomplete registers, no pitch or insufficient VRAM cannot trigger a replay.
    mode.uHeight=VMSVGA_VAL_UNINITIALIZED;
    change("L");
    mode.uHeight=4; mode.uBpp=0;
    change("L");
    mode.uBpp=32; mode.cbScanline=256;
    change("L");
    mode.cbScanline=0;
    out.result=-1;
    change("LR");
    out.result=0;

#ifdef VBOX_WITH_VMSVGA3D
    // Original accelerated path: resize and notify the backend, never force a CPU update.
    Backend backend{true};
    state.pFuncs3D=&backend; mode.f3DEnabled=true;
    change("LR3O",3);
    backend.pfnChangeMode=false; change("LR");
    state.pFuncs3D=nullptr; change("LR");
    mode.f3DEnabled=false;
#endif
    mode.fGFBRegisters=false;
    auto &secondary=state.aScreens[1];
    secondary=s; secondary.idScreen=1; secondary.xOrigin=-8; secondary.yOrigin=2;
    secondary.offVRAM=128; secondary.fModified=true;
    out.calls.clear();
    assert(vmsvgaR3ChangeMode(&v,&cc)==VINF_SUCCESS && out.calls=="LRBPE");
    assert(out.screen==1 && out.update.x==-8 && out.update.y==2);
    change("L");
    secondary.fModified=true;
    out.calls.clear();
    vmsvgaR3VBVAResize(&v,&cc,false);
    assert(out.calls=="R");
    for (unsigned flags : {SVGA_SCREEN_BLANKING,SVGA_SCREEN_DEACTIVATE}) {
        secondary.fuScreen=flags; secondary.fModified=true;
        change("LR");
    }
    secondary.fuScreen=0; secondary.offVRAM=500; secondary.fModified=true;
    change("LR");
    secondary.fDefined=false; secondary.fModified=true;
    change("LR");

    // Do not advertise a just-allocated GBO's blank pixels before BIND.
    s.offVRAM=VMSVGA_VRAM_OFFSET_SCREEN_TARGET;
    s.fModified=true; change("LR");
    VMSVGAOUTPUTTARGET target{{vram,128},0};
    s.pScreenOutputTarget=&target;
    s.fModified=true; change("LR");
    assert(restore(&v,&s,-1)<0 && !target.u64UpdateSequenceNumber);
    assert(restore(&v,&s,0)==0 && target.u64UpdateSequenceNumber);
    s.fModified=true; change("LRBPE");
    assert(!out.vram && out.screen==0 && out.update.w==8 && out.update.h==4);
    target.desc.cbOutputBuffer=127; s.fModified=true; change("LR");
    mode.fEnabled=false; s.offVRAM=0; s.fModified=true; change("LR");
    puts("SVGA mode changes, first frame and restored 2D targets passed");
}
"""


def main():
    svga = (ROOT / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")
    cmd = (ROOT / "DevVGA-SVGA-cmd.cpp").read_text(encoding="utf-8")
    start = svga.index("rc = pHlp->pfnSSMGetMem(pSSM, pScreen->pScreenOutputTarget->desc.pvOutputBuffer")
    restore = svga[svga.index("AssertLogRelRCReturn", start):svga.index("\n                    }", start)]
    code = "\n".join((STUBS,
        function(cmd, "void vmsvgaR3ClipRect"),
        function(cmd, "VMSVGASCREENOBJECT *vmsvgaR3GetScreenObject"),
        function(svga, "int vmsvgaR3UpdateScreen"),
        function(cmd, "void vmsvgaR3CmdUpdate"),
        function(svga, "static void vmsvgaR3Refresh2DMode"),
        function(svga, "static void vmsvgaR3VBVAResize"),
        function(svga, "int vmsvgaR3ChangeMode"),
        function(svga, "static void vmsvgaR3FifoPendingActions"),
        "int restore(VGA *pThis, VMSVGASCREENOBJECT *pScreen, int rc) {",
        restore, "return rc;}", CASES))
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "probe.cpp").write_text(code, encoding="utf-8")
        for flags in ([], ["-DVBOX_WITH_VMSVGA3D"]):
            if shutil.which("cl.exe"):
                command = ["cl.exe", "/nologo", "/EHsc", "/std:c++17", "/UNDEBUG", *flags, "probe.cpp"]
            else:
                command = [shutil.which("clang++") or "c++", "-std=c++17", "-UNDEBUG",
                           *flags, "probe.cpp", "-o", "probe.exe"]
            subprocess.run(command, cwd=work, check=True, timeout=90)
            subprocess.run([str(work / "probe.exe")], cwd=work, check=True, timeout=15)


if __name__ == "__main__":
    main()
