"""Execute SVGA FIFO mode changes and VBVA updates with a mock display connector."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent.parent


def function(src, signature):
    # FIFO save/load also have forward declarations.
    start = src.rindex("\n" + signature + "(") + 1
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
struct PDMDISPLAYOUTPUTTARGETDESC { void *pvOutputBuffer; unsigned cbOutputBuffer; };
struct VMSVGAOUTPUTTARGET {
    PDMDISPLAYOUTPUTTARGETDESC desc;
    volatile uint64_t u64UpdateSequenceNumber;
    void *pHwOutputTarget=nullptr;
};
struct VMSVGASCREENOBJECT {
    unsigned idScreen,fuScreen,cWidth,cHeight,cBpp,cbPitch,cDpi,offVRAM;
    int xOrigin,yOrigin;
    bool fModified, fDefined;
    VMSVGAOUTPUTTARGET *pScreenOutputTarget;
};
struct Backend { bool pfnChangeMode; void (*pfnFlush)(void*); };
struct State { VMSVGASCREENOBJECT aScreens[2]; Backend *pFuncs3D; };
using PVMSVGAR3STATE = State *;
struct VGA {
    struct {
        unsigned uScreenOffset,uWidth,uHeight,uBpp,uHostBpp,cbScanline,u32MaxWidth,u32MaxHeight,u32ActionFlags;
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
            Connector *pDrv; void *pbVRam; VGA *pDevIns; };
#define PDMDEVINS_2_DATA(ins,T) (ins)
int vmsvga3dCreateOutputTarget(VGA*,R3*,VMSVGAOUTPUTTARGET*) { assert(false);return -1; }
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

BITMAP = r"""
#define AssertRCReturn AssertLogRelRCReturn
#define AssertReturn ASSERT_GUEST_RETURN
#define AssertLogRelMsgReturn ASSERT_GUEST_LOGREL_MSG_RETURN
#define ASSERT_GUEST_CONTINUE(x) if (!(x)) continue
#define ASSERT_GUEST_BREAK(x) if (!(x)) break
#define RT_SUCCESS(rc) ((rc)>=0)
#define RT_MIN(a,b) ((a)<(b)?(a):(b))
#define RTListInit(...)
#define LogRel(...)
enum { VGA_SAVEDSTATE_VERSION_VMSVGA_SCREENS=1, VGA_SAVEDSTATE_VERSION_VMSVGA_DX=2,
       VERR_SSM_DATA_UNIT_FORMAT_CHANGED=-3, _64K=65536 };
int g_aVMSVGASCREENOBJECTFields;
uint8_t pixels[128];
VMSVGAOUTPUTTARGET target{{pixels,sizeof(pixels)},0};
bool failAllocation;
int vmsvgaR3CreateScreenOutputTarget(VGA*,R3*,VMSVGASCREENOBJECT*,VMSVGAOUTPUTTARGET **out) {
    if(failAllocation) return -1;
    memset(pixels,0,sizeof(pixels));
    target.u64UpdateSequenceNumber=0;
    *out=&target;
    return 0;
}
// Only one screen is defined in these FIFO save/load cases.
struct Stream {
    VMSVGASCREENOBJECT saved;
    uint32_t fields[2], put, get;
    uint8_t bitmap[128];
    bool failRead;
};
using PSSMHANDLE=Stream*;
struct Helper {
    int pfnSSMPutU32(Stream *s,uint32_t v){assert(s->put<2);s->fields[s->put++]=v;return 0;}
    int pfnSSMGetU32(Stream *s,uint32_t *v){assert(s->get<s->put);*v=s->fields[s->get++];return 0;}
    int pfnSSMPutStructEx(Stream *s,VMSVGASCREENOBJECT *obj,...) {
        s->saved=*obj; s->saved.pScreenOutputTarget=nullptr; return 0;
    }
    int pfnSSMGetStructEx(Stream *s,VMSVGASCREENOBJECT *obj,...){*obj=s->saved;return 0;}
    int pfnSSMPutMem(Stream *s,void *src,unsigned n) {
        assert(n && n==sizeof(s->bitmap)); memcpy(s->bitmap,src,n); return 0;
    }
    int pfnSSMGetMem(Stream *s,void *dst,unsigned n) {
        assert(n && n==sizeof(s->bitmap));
        if(s->failRead) return -4;
        memcpy(dst,s->bitmap,n); return 0;
    }
};
using PCPDMDEVHLPR3=Helper*;
struct SVGA3dBox {unsigned x,y,z,w,h,d;};
struct SVGA3dSize {unsigned width,height,depth;};
struct SVGA3dSurfaceImageId {unsigned sid;};
struct VMSVGA3D_MAPPED_SURFACE {SVGA3dBox box;void *pvData;unsigned cbRowPitch;};
struct Surface {unsigned cxBlock=1,cyBlock=1,cbBlock=4,format=0;} surface;
using PVMSVGA3DSURFACE=Surface*;
enum { VMSVGA3D_SURFACE_MAP_READ=1,VMSVGA3D_MAP_F_NONE=0,SVGA3D_R8G8B8A8_UNORM=2,
       SVGA3D_R8G8B8A8_UNORM_SRGB=3 };
int vmsvga3dSurfaceFromSid(void*,unsigned,Surface **out){*out=&surface;return 0;}
uint8_t srcPixels[128];
int mapResult;
int vmsvga3dSurfaceMap(R3*,const SVGA3dSurfaceImageId*,SVGA3dBox *box,int,int,VMSVGA3D_MAPPED_SURFACE *out){
    *out={*box,srcPixels,32};return mapResult;
}
void vmsvga3dSurfaceUnmap(...){}
"""


CASES = r"""
int main() {
    VGA v{};
    State state{};
    Worker thread{1};
    Connector out;
    uint8_t vram[512]{};
    R3 cc{{&state,&state,&thread},&out,vram,&v};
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
    s.pScreenOutputTarget=&target;
    s.fModified=true; change("LR");
    Helper helpers;
    Stream stream{};
    auto save=[&](unsigned bytes) {
        stream={};
        assert(vmsvgaR3SaveExecFifo(&helpers,&v,&cc,&stream)==0);
        assert(stream.put==2 && stream.fields[0]==1 && stream.fields[1]==bytes);
    };
    auto restore=[&](bool fail=false) {
        stream.get=0;stream.failRead=fail;
        return vmsvgaR3LoadExecFifo(&helpers,&v,&cc,&stream,VGA_SAVEDSTATE_VERSION_VMSVGA_DX,0);
    };
    save(0);assert(restore()==0 && !target.u64UpdateSequenceNumber);change("LR");
    // Preserve the accelerated save format even with a zero sequence.
    mode.f3DEnabled=true;save(128);mode.f3DEnabled=false;
    auto draw=[&](SVGASignedRect *clip=nullptr){
        out.calls.clear();
        SVGASignedRect full{0,0,8,4};
        return vmsvga3dScreenUpdate(&v,&cc,&s,full,{1},full,clip?1:0,clip);
    };
    // A failed DEFINE has neither a buffer nor an asynchronous GPU retry.
    s.pScreenOutputTarget=nullptr;
    failAllocation=true;
    assert(draw()<0 && out.calls.empty() && !s.pScreenOutputTarget);
    failAllocation=false;
    assert(draw()==0 && out.calls=="RBPE" && s.pScreenOutputTarget==&target);
    assert(target.u64UpdateSequenceNumber==1);
    target.u64UpdateSequenceNumber=0;
    mapResult=-1;assert(draw()<0 && out.calls.empty());mapResult=0;
    SVGASignedRect empty{8,0,9,1};
    assert(draw(&empty)==0 && out.calls.empty() && !target.u64UpdateSequenceNumber);
    save(0);
    // A deliberately black image still has content. Save by sequence, not pixel value.
    assert(draw()==0 && out.calls=="BPE" && target.u64UpdateSequenceNumber==1);
    save(128);
    assert(restore(true)<0 && !target.u64UpdateSequenceNumber);
    assert(restore()==0 && target.u64UpdateSequenceNumber==1);change("LRBPE");
    target.u64UpdateSequenceNumber=UINT64_MAX;
    srcPixels[4]=0x11;srcPixels[6]=0x77;
    surface.format=SVGA3D_R8G8B8A8_UNORM;
    SVGASignedRect partial{1,0,2,1};
    assert(draw(&partial)==0 && target.u64UpdateSequenceNumber==1);
    assert(pixels[4]==0x77 && pixels[6]==0x11);
    save(128);assert(restore()==0 && pixels[4]==0x77 && pixels[6]==0x11);
    change("LRBPE");
    assert(!out.vram && out.screen==0 && out.update.w==8 && out.update.h==4);
    target.desc.cbOutputBuffer=127; s.fModified=true; change("LR");
    mode.fEnabled=false; s.offVRAM=0; s.fModified=true; change("LR");
    puts("SVGA mode changes, first frame and restored 2D targets passed");
}
"""


# Replay the mode sequence seen on Windows ARM64. Keep the real FIFO
# dispatch, clipping, mode switch, connector notifications and surface copy.
REPLAY = r"""
int main() {
    VGA v{};
    State state{};
    Worker thread{1};
    Connector out;
    static uint8_t vram[1440*814*4];
    R3 cc{{&state,&state,&thread},&out,vram,&v};
    auto &s=state.aScreens[0];
    auto &mode=v.svga;
    v.cMonitors=1; v.vram_size=sizeof(vram);
    mode.uBpp=mode.uHostBpp=32;
    mode.u32MaxWidth=mode.u32MaxHeight=4096;
    mode.f3DEnabled=mode.fEnabled=mode.fGFBRegisters=true;
    Backend backend{true};
    state.pFuncs3D=&backend;
    const unsigned modes[][2]={{640,480},{800,600},{1024,768},{1439,814},{800,600}};
    for (auto &size : modes) {
        out.calls.clear();
        mode.uWidth=size[0]; mode.uHeight=size[1]; mode.cbScanline=size[0]*4;
        mode.u32ActionFlags=1;
        vmsvgaR3FifoPendingActions(nullptr,&v,&cc);
        assert(out.calls=="LR3" && out.vram==vram);
        assert(s.cWidth==size[0] && s.cHeight==size[1] && s.cbPitch==size[0]*4);
        printf("resize %u %u %u %u %u %s\n",out.screen,s.cWidth,s.cHeight,s.cbPitch,s.cBpp,out.calls.c_str());
        SVGAFifoCmdUpdate commands[]={{0,0,size[0],size[1]}, {size[0]-5,size[1]-7,15,17},
                                      {size[0],size[1],1,1}, {9,11,29,31}};
        for (auto &cmd : commands) {
            out.calls.clear();
            out.update={};
            vmsvgaR3CmdUpdate(&v,&cc,&cmd);
            const auto &r=out.update;
            assert(cmd.x==size[0] ? out.calls.empty() : out.calls=="BPE");
            printf("update %s %d %d %d %d\n",out.calls.c_str(),r.x,r.y,r.w,r.h);
        }
    }

    // Include untouched pixels and row padding in the comparison.
    s.cWidth=8; s.cHeight=4; s.cbPitch=40; s.offVRAM=0;
    SVGASignedRect full{0,0,8,4}, clips[]={{0,1,2,3},{5,0,8,4}};
    for (unsigned i=0;i<sizeof(srcPixels);++i) srcPixels[i]=(uint8_t)(11+13*i);
    for (unsigned format=0;format<=2;format+=2) {
        surface.format=format;
        for (int count : {0,2}) {
            memset(vram,0xa5,160);
            out.calls.clear();
            int rc=vmsvga3dScreenUpdate(&v,&cc,&s,full,{1},full,count,count ? clips : nullptr);
            assert(rc==VINF_SUCCESS && out.calls=="BPE");
            printf("copy %u %d %s ",format,count,out.calls.c_str());
            for (int i=0;i<160;++i) printf("%02x",unsigned(vram[i]));
            puts("");
        }
    }
}
"""


def replay(old):
    from svga_display_baseline import reference

    def read(name):
        p = ROOT / name
        return reference(p.relative_to(ROOT.parents[3])) if old else p.read_text(encoding='utf-8')

    svga = read("DevVGA-SVGA.cpp")
    cmd = read("DevVGA-SVGA-cmd.cpp")
    display = read("DevVGA-SVGA3d.cpp")
    code = "\n".join((STUBS, BITMAP,
        function(cmd, "void vmsvgaR3ClipBox"),
        function(cmd, "void vmsvgaR3ClipRect"),
        function(cmd, "VMSVGASCREENOBJECT *vmsvgaR3GetScreenObject"),
        function(svga, "int vmsvgaR3UpdateScreen"),
        function(cmd, "void vmsvgaR3CmdUpdate"),
        "" if old else function(svga, "static void vmsvgaR3Refresh2DMode"),
        function(svga, "static void vmsvgaR3VBVAResize"),
        "" if old else function(svga, "void vmsvgaR3RecoverScreenOutputTarget"),
        function(svga, "int vmsvgaR3ChangeMode"),
        function(svga, "static void vmsvgaR3FifoPendingActions"),
        function(display, "static int vmsvga3dScreenUpdate"), REPLAY))
    return execute(code, ["-DVBOX_WITH_VMSVGA3D"])


def main():
    svga = (ROOT / "DevVGA-SVGA.cpp").read_text(encoding="utf-8")
    cmd = (ROOT / "DevVGA-SVGA-cmd.cpp").read_text(encoding="utf-8")
    display = (ROOT / "DevVGA-SVGA3d.cpp").read_text(encoding="utf-8")
    code = "\n".join((STUBS, BITMAP,
        function(cmd, "void vmsvgaR3ClipBox"),
        function(cmd, "void vmsvgaR3ClipRect"),
        function(cmd, "VMSVGASCREENOBJECT *vmsvgaR3GetScreenObject"),
        function(svga, "int vmsvgaR3UpdateScreen"),
        function(cmd, "void vmsvgaR3CmdUpdate"),
        function(svga, "static void vmsvgaR3Refresh2DMode"),
        function(svga, "static void vmsvgaR3VBVAResize"),
        function(svga, "void vmsvgaR3RecoverScreenOutputTarget"),
        function(svga, "int vmsvgaR3ChangeMode"),
        function(svga, "static void vmsvgaR3FifoPendingActions"),
        function(display, "static int vmsvga3dScreenUpdate"),
        function(svga, "static int vmsvgaR3SaveExecFifo"),
        function(svga, "static int vmsvgaR3LoadExecFifo"), CASES))
    for flags in ([], ["-DVBOX_WITH_VMSVGA3D"]):
        print(execute(code, flags).decode().strip())
    if "--compare-baseline" in sys.argv:
        before, after = replay(True), replay(False)
        if before != after:
            raise AssertionError(f"FIFO traces or pixel bytes differ from #17:\n{before!r}\n{after!r}")
        print("SVGA vs #17: 5 mode changes, 20 update events and 4 software copies including padding match")


def execute(code, flags):
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "probe.cpp").write_text(code, encoding="utf-8")
        if shutil.which("cl.exe"):
            command = ["cl.exe", "/nologo", "/EHsc", "/std:c++17", "/UNDEBUG", *flags, "probe.cpp"]
        else:
            command = [shutil.which("clang++") or "c++", "-std=c++17", "-UNDEBUG",
                       *flags, "probe.cpp", "-o", "probe.exe"]
        subprocess.run(command, cwd=work, check=True, timeout=90)
        return subprocess.check_output([str(work / "probe.exe")], cwd=work, timeout=15)


if __name__ == "__main__":
    main()
