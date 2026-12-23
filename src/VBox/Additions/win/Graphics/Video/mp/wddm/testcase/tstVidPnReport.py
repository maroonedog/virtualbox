# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the WDDM VidPn DDIs with injected SVGA submission failures, without a VM."""
from pathlib import Path
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]


def extract(file, signature):
    text = (root / file).read_text(encoding='utf-8')
    start = text.index(signature)
    return text[start:text.index('\n}', start) + 2] + '\n'


code = r"""
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#define VBOX_WITH_VMSVGA
#define VBOX_VIDEO_MAX_SCREENS 2
#define AssertReturn(x, rc) do { if (!(x)) return rc; } while (0)
#define VBOXVIDEO_HWTYPE_VMSVGA 1
#define VBOXWDDM_HGSYNC_F_SYNCED_ALL 15
#define VBOXWDDM_HGSYNC_F_SYNCED_LOCATION 2
#define VBOXVIDEOOFFSET_VOID UINT32_MAX
#define D3DDDI_ID_UNINITIALIZED UINT32_MAX
#define D3DDDI_ID_ALL UINT32_MAX
#define DXGK_VIDPN_INTERFACE_VERSION_V1 1
#define STATUS_SUCCESS 0
#define STATUS_INVALID_PARAMETER -1
#define STATUS_NO_MEMORY -2
#define STATUS_INSUFFICIENT_RESOURCES -3
#define NT_SUCCESS(x) ((x)>=0)
#define TRUE true
#define FALSE false
#define RT_BOOL(x) !!(x)
#define DECLINLINE(t) inline t
#define RT_NOREF(x) ((void)(x))
#define Assert(x) assert(x)
#define AssertFailed() assert(false)
#define STOP_FATAL() abort()
#define LOG(x)
#define LOGF(x)
#define WARN(x)
#define LogRel2(x)
#define GALOGREL(n,x) ++restoreErrors
#define PAGED_CODE()
#define APIENTRY
#define CONST const
#define vboxVDbgBreakFv()
#define VBoxCommonFromDeviceExt(d) (d)
#define RTMemFree free
#define RTMemAlloc malloc
#define VBoxDumpSourceTargetArrays(...)
#define KeAcquireSpinLock(a,b) ((void)(b))
#define KeReleaseSpinLock(a,b) ((void)(b))
using UINT=unsigned; using NTSTATUS=int; using HANDLE=void*; using VOID=void;
using BOOLEAN=bool; using VBOXVIDEOOFFSET=unsigned; using KIRQL=int;
using D3DDDI_VIDEO_PRESENT_SOURCE_ID=UINT;
struct POINT { int x,y; };
struct VBOXWDDM_ADDR { UINT SegmentId, offVram; };
using PVBOXWDDM_ADDR=VBOXWDDM_ADDR*;
struct Data { struct {UINT VidPnSourceId,width,height;} SurfDesc; VBOXWDDM_ADDR Addr; UINT hostID; };
struct Allocation { Data AllocData; bool bVisible,bAssigned; int CurVidPnSourceId; };
using PVBOXWDDM_ALLOCATION=Allocation*;
struct VBOXWDDM_SOURCE {
    Allocation *pPrimaryAllocation; Data AllocData;
    uint8_t u8SyncState; bool bVisible,bBlankedByPowerOff; POINT VScreenPos;
    UINT cTargets,aTargetMap;
};
using PVBOXWDDM_SOURCE=VBOXWDDM_SOURCE*;
struct VBOXWDDM_TARGET { UINT u32Id,VidPnSourceId; bool fBlankedByPowerOff; uint8_t u8SyncState; };
using PVBOXWDDM_TARGET=VBOXWDDM_TARGET*;
struct VBOXWDDM_TARGET_ITER { PVBOXWDDM_SOURCE pSource; PVBOXWDDM_TARGET paTargets; UINT cTargets,i,c; };
int ASMBitNextSet(UINT mask,UINT count,int i) {
    for (++i; i<int(count); ++i) if(mask&(1u<<i)) return i;
    return -1;
}
int ASMBitFirstSet(UINT mask,UINT count) {return ASMBitNextSet(mask,count,-1);}
struct DXGK_VIDPN_INTERFACE {};
struct Callback {
    int DxgkCbQueryVidPnInterface(int,int,const DXGK_VIDPN_INTERFACE**) {return 0;}
};
struct Device {
    int cDisplays,enmHwType,pGa;
    VBOXWDDM_SOURCE aSources[2]; VBOXWDDM_TARGET aTargets[2];
    struct {struct {Callback DxgkInterface; int hCommittedVidPn;} primary;} u;
};
using PVBOXMP_DEVEXT=Device*;
struct Physical { UINT QuadPart; };
struct DXGKARG_SETVIDPNSOURCEADDRESS {
    UINT VidPnSourceId,PrimarySegment; Physical PrimaryAddress; Allocation *hAllocation; struct {UINT Value;} Flags;
};
struct DXGKARG_SETVIDPNSOURCEVISIBILITY { UINT VidPnSourceId; bool Visible; };
struct DXGKARG_COMMITVIDPN { UINT AffectedVidPnSourceId; int hFunctionalVidPn; Allocation *hPrimaryAllocation; int Flags; };
int vboxWddmVramAddrToOffset(Device*,Physical p) {return p.QuadPart-1024;}
bool g_VBoxDisplayOnly,failRestore;
int attempts, failAt, restoreErrors, posError;
POINT pos;
int vboxWddmDisplaySettingsQueryPos(Device*,UINT,POINT *p) { if(!posError) *p=pos; return posError; }
struct Screen {UINT off,width; int x; bool blank;};
Screen screen[2];
int GaScreenDefine(int,UINT off,UINT id,int x,int,UINT width,UINT,bool blank) {
    assert(id<2);
    if(++attempts==failAt || (failRestore && attempts>failAt)) return STATUS_INSUFFICIENT_RESOURCES;
    screen[id]={off,width,x,blank}; return 0;
}
int GaScreenDestroy(int,UINT id) {
    if(++attempts==failAt) return STATUS_INSUFFICIENT_RESOURCES;
    screen[id]={}; return 0;
}
"""
for signature in ['DECLINLINE(BOOLEAN) vboxWddmAddrSetVram(', 'DECLINLINE(bool) vboxWddmAddrVramEqual(',
                  'DECLINLINE(VOID) vboxWddmAssignPrimary(']:
    code += extract('VBoxMPWddm.h', signature)
for signature in ['void VBoxVidPnStTIterInit(', 'PVBOXWDDM_TARGET VBoxVidPnStTIterNext(',
                  'void VBoxVidPnSourceCopy(', 'void VBoxVidPnTargetCopy(',
                  'void VBoxVidPnSourcesCopy(', 'void VBoxVidPnTargetsCopy(']:
    code += extract('VBoxMPVidPn.cpp', signature)
ga = (root / 'gallium/VBoxMPGaWddm.cpp').read_text(encoding='utf-8')
code += ga[ga.index('enum GAVIDPNACTION'):ga.index('static void gaVidPnRestoreScreens(')]
for signature in ['DECLINLINE(VBOXVIDEOOFFSET) vboxWddmAddrVRAMOffset(', 'static void gaVidPnRestoreScreens(',
                  'static NTSTATUS gaVidPnReportSource(',
                  'NTSTATUS GaVidPnSourceReport(', 'static NTSTATUS gaVidPnReportScreens(',
                  'NTSTATUS GaVidPnReportAll(', 'NTSTATUS GaVidPnSourceCheckPos(']:
    code += extract('gallium/VBoxMPGaWddm.cpp', signature)
code += r"""
template<class T> void init(T *p,int n,int mask) {
    for(int i=0;i<n;++i) {p[i]={};p[i].u8SyncState=uint8_t(mask);}
}
#define VBoxVidPnSourcesInit init
#define VBoxVidPnTargetsInit init
int VBoxVidPnCommitSourceModeForSrcId(Device*,int,const DXGK_VIDPN_INTERFACE*,Allocation *a,
                                     UINT id,VBOXWDDM_SOURCE *s,VBOXWDDM_TARGET *t,int flags) {
    if (!g_VBoxDisplayOnly) vboxWddmAssignPrimary(&s[id],a,id);
    s[id].AllocData.SurfDesc.width=1439;
    s[id].bBlankedByPowerOff=!!(flags&1);
    if(flags&2) { t[1].VidPnSourceId=D3DDDI_ID_UNINITIALIZED; s[0].aTargetMap=1; s[0].cTargets=1; }
    return 0;
}
int VBoxVidPnCommitAll(Device *d,int h,const DXGK_VIDPN_INTERFACE *v,Allocation *a,
                       VBOXWDDM_SOURCE *s,VBOXWDDM_TARGET *t,int flags) {
    return VBoxVidPnCommitSourceModeForSrcId(d,h,v,a,0,s,t,flags);
}
"""
for name in ['SetVidPnSourceAddress', 'SetVidPnSourceVisibility', 'CommitVidPn']:
    code += extract('VBoxMPWddm.cpp', 'NTSTATUS\nAPIENTRY\nDxgkDdi'+name+'(')
mp = (root / 'VBoxMPWddm.cpp').read_text(encoding='utf-8')
start = mp.index('case VBOXESC_GUEST_DISPLAYCHANGED:')
code += 'int changed(Device *pDevExt) { int Status=-1; enum { VBOXESC_GUEST_DISPLAYCHANGED=1 }; switch(1) {\n'
code += mp[start:mp.index('            default:', start)] + '} return Status; }\n'
code += r"""
int main() {
    Device d{};
    d.cDisplays=1; d.enmHwType=VBOXVIDEO_HWTYPE_VMSVGA;
    auto &s=d.aSources[0];
    s.cTargets=s.aTargetMap=1; s.AllocData.SurfDesc.width=1024;
    s.AllocData.Addr={1,128};
    Allocation old{}, next{};
    old.AllocData=s.AllocData; next.AllocData.Addr={1,256};
    vboxWddmAssignPrimary(&s,&old,0);
    pos={100,20};
    DXGKARG_SETVIDPNSOURCEADDRESS addr{0,1,{512},&next};
    failAt=1;
    assert(DxgkDdiSetVidPnSourceAddress(&d,&addr)==-3);
    assert(old.bAssigned && !next.bAssigned && next.AllocData.Addr.offVram==256);
    assert(s.AllocData.Addr.offVram==128 && !s.VScreenPos.x);
    assert(!DxgkDdiSetVidPnSourceAddress(&d,&addr));
    assert(attempts==2 && screen[0].off==512 && next.bAssigned && !old.bAssigned);
    DXGKARG_SETVIDPNSOURCEVISIBILITY vis{0,true};
    pos.x=120; failAt=3;
    assert(DxgkDdiSetVidPnSourceVisibility(&d,&vis)==-3);
    assert(s.VScreenPos.x==100 && !s.bVisible && !next.bVisible);
    assert(!DxgkDdiSetVidPnSourceVisibility(&d,&vis));
    assert(s.bVisible && next.bVisible && screen[0].x==120);
    assert(!changed(&d) && attempts==4);
    pos.x=150; failAt=5;
    assert(changed(&d)==-3 && s.VScreenPos.x==120);
    assert(!changed(&d) && attempts==6 && screen[0].x==150);
    DXGKARG_COMMITVIDPN commit{0,7,&old,0};
    failAt=7;
    assert(DxgkDdiCommitVidPn(&d,&commit)==-3);
    assert(!d.u.primary.hCommittedVidPn && !old.bAssigned && next.bAssigned && next.bVisible);
    assert(s.pPrimaryAllocation==&next && s.AllocData.SurfDesc.width==1024);
    assert(!DxgkDdiCommitVidPn(&d,&commit) && d.u.primary.hCommittedVidPn==7 && screen[0].width==1439);
    assert(s.pPrimaryAllocation==&old && old.bAssigned && !next.bAssigned && screen[0].off==128);
    d.cDisplays=2; d.aTargets[1].u32Id=1; s.cTargets=2; s.aTargetMap=3;
    pos.x=160; failAt=attempts+2;
    assert(changed(&d)==-3 && s.VScreenPos.x==150 && screen[0].x==150);
    assert(!changed(&d) && screen[0].x==160 && screen[1].x==160);
    commit={D3DDDI_ID_ALL,8,&old,3};
    failAt=attempts+2;
    assert(DxgkDdiCommitVidPn(&d,&commit)==-3 && d.u.primary.hCommittedVidPn==7);
    assert(!screen[0].blank && s.cTargets==2 && d.aTargets[1].VidPnSourceId==0);
    assert(!DxgkDdiCommitVidPn(&d,&commit) && d.u.primary.hCommittedVidPn==8);
    assert(screen[0].blank && s.cTargets==1 && !screen[1].width);
    // Startup with no registry position, no primary yet, then a display-only topology.
    d.cDisplays=1; posError=-1; g_VBoxDisplayOnly=true;
    vboxWddmAssignPrimary(&s,nullptr,0); s.AllocData.Addr={0,VBOXVIDEOOFFSET_VOID};
    int before=attempts;
    commit={D3DDDI_ID_ALL,9,nullptr,0};
    assert(!DxgkDdiCommitVidPn(&d,&commit) && attempts==before);
    assert(!changed(&d) && attempts==before);
    // On the first address change no previous VRAM address exists to re-define.
    // Only target 0 was submitted. Target 1 must retain its original contents.
    d.cDisplays=2; s.cTargets=2; s.aTargetMap=3; d.aTargets[1].VidPnSourceId=0;
    screen[0]={}; screen[1]={999,800,20,false};
    addr={0,1,{2048},nullptr}; before=attempts; failAt=attempts+2;
    assert(DxgkDdiSetVidPnSourceAddress(&d,&addr)==-3 && attempts==before+3);
    assert(!screen[0].width && screen[1].off==999 && s.AllocData.Addr.offVram==VBOXVIDEOOFFSET_VOID);
    assert(!DxgkDdiSetVidPnSourceAddress(&d,&addr));
    assert(screen[0].off==1024 && screen[1].off==1024 && s.AllocData.Addr.offVram==1024);
    // Same rollback through the normal full-driver topology commit.
    g_VBoxDisplayOnly=false; s.AllocData.Addr={0,VBOXVIDEOOFFSET_VOID};
    screen[0]={}; screen[1]={999,800,20,false};
    commit={D3DDDI_ID_ALL,12,&old,0}; before=attempts; failAt=attempts+2;
    assert(DxgkDdiCommitVidPn(&d,&commit)==-3 && attempts==before+3);
    assert(!screen[0].width && screen[1].off==999 && d.u.primary.hCommittedVidPn==9);
    assert(!s.pPrimaryAllocation && !old.bAssigned);
    assert(!DxgkDdiCommitVidPn(&d,&commit) && screen[0].off==128 && screen[1].off==128);
    vboxWddmAssignPrimary(&s,nullptr,0);
    d.cDisplays=1; s.cTargets=s.aTargetMap=1; d.aTargets[1].VidPnSourceId=D3DDDI_ID_UNINITIALIZED;
    g_VBoxDisplayOnly=true; commit.hPrimaryAllocation=nullptr;
    s.AllocData.Addr={1,0}; failAt=attempts+1;
    commit.hFunctionalVidPn=10;
    assert(DxgkDdiCommitVidPn(&d,&commit)==-3 && d.u.primary.hCommittedVidPn==12);
    assert(!DxgkDdiCommitVidPn(&d,&commit) && d.u.primary.hCommittedVidPn==10);
    assert(screen[0].off==0 && !screen[0].blank && screen[0].x==160 && !restoreErrors);
    // Even if rollback also fails, stop after one attempt and keep the old topology.
    d.cDisplays=2; failAt=attempts+2; commit.hFunctionalVidPn=11; commit.Flags=1;
    failRestore=true; before=attempts;
    assert(DxgkDdiCommitVidPn(&d,&commit)==-3 && attempts==before+3 && restoreErrors==1);
    assert(d.u.primary.hCommittedVidPn==10 && !s.bBlankedByPowerOff);
    failRestore=false;
    assert(!DxgkDdiCommitVidPn(&d,&commit) && d.u.primary.hCommittedVidPn==11 && screen[0].blank);
}
"""

with tempfile.TemporaryDirectory() as tmp:
    source = Path(tmp) / 'vidpn.cpp'
    source.write_text(code, encoding='utf-8')
    exe = source.with_suffix('.exe')
    if shutil.which('cl'):
        cmd = ['cl', '/nologo', '/utf-8', '/std:c++17', '/EHsc', str(source)]
    else:
        cmd = ['c++', '-std=c++17', str(source), '-o', str(exe)]
    subprocess.run(cmd, cwd=tmp, check=True)
    subprocess.run([str(exe)], cwd=tmp, check=True)
print('WDDM VidPn screen reporting and retry passed')
