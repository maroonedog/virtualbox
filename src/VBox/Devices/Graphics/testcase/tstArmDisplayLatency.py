"""Run production ARM/Darwin and WDDM helpers with deterministic platform doubles.
Run from an MSVC developer shell or with c++ on PATH. No VM or GUI required.
The sparse interrupt timing is a local CPU microbenchmark, not guest FPS.
"""
from pathlib import Path
import re
import shutil
import sys
import subprocess
import tempfile

root = Path(__file__).resolve().parents[4]


def read(path):
    return (root / "VBox" / path).read_text(encoding="utf-8")


def function(text, marker):
    start = text.index(marker)
    return text[start:text.index("\n}", start) + 2] + "\n"


em = read("VMM/VMMAll/EMAll.cpp")
em_header = (root.parent / "include/VBox/vmm/em.h").read_text(encoding="utf-8")
em_flags = "\n".join(line for line in em_header.splitlines() if line.startswith(("#define EMEXIT_F_", "#define EMEXIT_MAKE_FT")))
emt = read("VMM/VMMR3/VMR3Emt.cpp")
tm = read("VMM/VMMAll/TMAll.cpp")
assert function(tm, "DECL_FORCE_INLINE(uint64_t) tmTimerPollInternal(").count("tmTimerPollSetPending(pVCpu, pVCpuDst)") == 3
dev = read("Devices/VMMDev/VMMDev.cpp")
config_start = dev.index('    rc = pHlp->pfnCFGMQueryU64Def(pCfg, "HeartbeatInterval"')
config_end = dev.index('pThis->cNsHeartbeatTimeout, pThis->cNsHeartbeatInterval);', config_start)
hb_config = dev[config_start:dev.index("\n", config_end)]
reset = function(dev,"static DECLCALLBACK(void) vmmdevReset(")
hb_reset = reset[reset.index("    if (pThis->fHeartbeatActive)"):].split("\n    }",1)[0] + "\n    }"
guest = read("Additions/common/VBoxGuest/VBoxGuest.cpp")
assert "PDMDevHlpTimerSetCritSect(pDevIns, pThis->hFlatlinedTimer, &pThis->CritSect)" in dev
nem = read("VMM/VMMR3/target-armv8/NEMR3Native-darwin-armv8.cpp")
assert "EMHistoryAddExit(pVCpu, EMEXIT_F_HISTORY_ONLY" in nem
gic = read("VMM/VMMAll/target-armv8/GICAll-armv8.cpp")
mp = read("Additions/win/Graphics/Video/mp/wddm/VBoxMPMisc.cpp")
dx = read("Devices/Graphics/DevVGA-SVGA3d-dx-dx11.cpp")
qt = read("Frontends/VirtualBox/src/runtime/UIFrameBuffer.cpp")

# Decode the real ISS fields and register identifiers, with independently
# encoded trap inputs below. Use the production X0..X30 table order.
arm = (root.parent / "include/iprt/armv8.h").read_text(encoding="utf-8")
arm = arm.replace("\\\n", " ")
fields = "\n".join(line for line in arm.splitlines() if line.startswith((
    "#define ARMV8_EC_ISS_AARCH64_TRAPPED_SYS_INSN_",
    "#define ARMV8_AARCH64_SYSREG_ID_CREATE(",
    "#define ARMV8_AARCH64_SYSREG_ICC_PMR_EL1 ",
    "#define ARMV8_AARCH64_SYSREG_ICC_IAR1_EL1 ",
    "#define ARMV8_AARCH64_SYSREG_ICC_EOIR1_EL1 ")))
table = nem.split("} s_aCpumRegs[] =", 1)[1].split("};", 1)[0]
assert [int(i) for i in re.findall(r"^\s*CPUM_GREG_EMIT_\w+\((\d+)\)", table, re.M)] == list(range(29))
assert table.index("HV_REG_FP,") < table.index("HV_REG_LR,") < table.index("HV_REG_PC,")
gic_header = (root.parent / "include/VBox/gic.h").read_text(encoding="utf-8")
routes = "\n".join(line for line in gic_header.splitlines() if line.startswith("#define GIC_DIST_REG_IROUTER"))
code = r"""
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <random>
#include <thread>
#include <vector>
#ifdef _MSC_VER
# include <intrin.h>
#endif
#define RT_ELEMENTS(a) (sizeof(a)/sizeof((a)[0]))
#define RT_NOREF(...) ((void)0)
#define Assert assert
namespace icc {
constexpr uint64_t CPUMCTX_EXTRN_GPRS_MASK = 0x7f00;
constexpr uint64_t CPUMCTX_EXTRN_X4_X28 = 0x4000;
constexpr uint64_t CPUMCTX_EXTRN_SP=32, CPUMCTX_EXTRN_SPSR=8, CPUMCTX_EXTRN_ELR=16;
constexpr uint64_t NEM_DARWIN_CPUMCTX_EXTRN_MASK_FOR_IEM = 0x17f3c;
constexpr unsigned ARMV8_A64_REG_XZR=31;
struct Reg { uint64_t fCpumExtrn; unsigned enmHvReg; } s_aCpumRegs[34];
#define AssertCompile(x) static_assert(x)
struct Cpu {
    struct { struct { uint64_t fExtrn=0; } GstCtx; } cpum;
    struct { struct { unsigned hVCpu=0; } s; } nem;
};
using PVMCPU=Cpu*;
constexpr int VINF_SUCCESS=0;
uint64_t values[31],local[31];
unsigned writes=0;
int error=0;
int nemR3DarwinHvSts2Rc(int rc){return rc;}
int hv_vcpu_set_reg(unsigned,unsigned reg,uint64_t val){
    ++writes;
    if(!error) values[reg]=val;
    return error;
}
void nemR3DarwinSetGReg(Cpu *c,unsigned i,bool wide,bool sign,uint64_t val){
    assert(wide && !sign && !(c->cpum.GstCtx.fExtrn&s_aCpumRegs[i].fCpumExtrn));
    local[i]=val;
}
#define RT_BOOL(x) (!!(x))
#define RT_BIT_32(x) (1U<<(x))
struct hv_vcpu_exit_t { int reason; struct { uint32_t syndrome; } exception; };
enum { HV_EXIT_REASON_EXCEPTION=1, HV_EXIT_REASON_VTIMER_ACTIVATED=2,
       ARMV8_ESR_EL2_EC_AARCH64_TRAPPED_SYS_INSN=0x18 };
#define ARMV8_ESR_EL2_EC_GET(x) ((x)>>26)
#define ARMV8_ESR_EL2_IL_IS_32BIT(x) ((x)&(1u<<25))
#define ARMV8_ESR_EL2_ISS_GET(x) ((x)&0x1ffffff)
#define LOG_ENABLED
bool tracing=false;
bool LogIs3Enabled(){return tracing;}
""" + fields + "\n" + function(nem, "static uint64_t nemDarwinIccImportMask(") + \
    function(nem, "static uint64_t nemDarwinExitImportMask(") + \
    function(nem, "static uint32_t nemDarwinFirstReg(") + function(nem, "static int nemDarwinStoreMrsResult(") + r"""
#undef LOG_ENABLED
#undef AssertCompile
void check() {
    for(unsigned i=0;i<31;i++)
        s_aCpumRegs[i].fCpumExtrn = i<4 ? 256u<<i : i==29 ? 8192 : i==30 ? 4096 : 16384;
    for(int reason=0;reason<=2;reason++) for(int mode=0;mode<4;mode++) {
        tracing=mode&2;
        hv_vcpu_exit_t event{reason,{0x6230100cu}};
        unsigned skipped=99;
        auto mask=nemDarwinExitImportMask(&event,mode&1,&skipped);
        bool partial=mode==1 && reason!=0;
        assert(mask==(partial ? (reason==1 ? 0x10004 : 0x1003c) : 0x17f3c));
        assert(skipped==(partial && reason==1 ? 30 : 0));
    }
    for(unsigned id=0;id<=4;id++) for(unsigned read=0;read<2;read++) for(unsigned rt=0;rt<=31;rt++) {
        unsigned skipped = 100;
        constexpr unsigned traps[] = {0, 0x30100c, 0x303018, 0x323018, 0x301018};
        uint64_t mask = nemDarwinIccImportMask(traps[id] | (rt<<5) | read,&skipped);
        const bool fast = id==1 || id==(read?2:3);
        assert((mask & ~CPUMCTX_EXTRN_GPRS_MASK)==(fast?0x10004:0x1003c));
        assert(nemDarwinFirstReg(mask)==((mask&0x7f00)?0:31));
        unsigned calls = 0;
        for(unsigned i=0;i<31;i++) {
            bool imported = (s_aCpumRegs[i].fCpumExtrn & mask)!=0;
            calls += imported;
            if (!fast || (read && id==2 && i==rt)) assert(imported);
            if (fast && (!read || rt==31 || id==1)) assert(!imported);
        }
        if(fast && !read && rt!=31) ++calls;
        assert(skipped+calls==31);
    }
    Cpu cpu;
    for(unsigned i=0;i<31;i++)s_aCpumRegs[i].enmHvReg=i;
    for(unsigned r=0;r<32;++r){
        cpu.cpum.GstCtx.fExtrn=0x7f00;
        for(unsigned i=0;i<31;++i) values[i]=local[i]=i;
        assert(!nemDarwinStoreMrsResult(&cpu,ARMV8_AARCH64_SYSREG_ICC_PMR_EL1,r,999));
        assert(cpu.cpum.GstCtx.fExtrn==0x7f00);
        for(unsigned i=0;i<31;++i) assert(values[i]==(i==r?999:i) && local[i]==i);
        cpu.cpum.GstCtx.fExtrn=0;
        assert(!nemDarwinStoreMrsResult(&cpu,ARMV8_AARCH64_SYSREG_ICC_IAR1_EL1,r,123));
        if(r<31)assert(local[r]==123);
        assert(!nemDarwinStoreMrsResult(&cpu,ARMV8_AARCH64_SYSREG_ICC_PMR_EL1,r,124));
        if(r<31)assert(local[r]==124);
    }
    assert(writes==31);
    cpu.cpum.GstCtx.fExtrn=0x7f00;
    error=-11;
    assert(nemDarwinStoreMrsResult(&cpu,ARMV8_AARCH64_SYSREG_ICC_PMR_EL1,8,42)==-11);
    assert(values[8]==8 && cpu.cpum.GstCtx.fExtrn==0x7f00);
    error=0;
    writes=0;
    unsigned reads=0;
    for(unsigned i=0;i<1000;++i){
        unsigned skipped=0;
        unsigned rt=4+i%25;
        uint64_t mask=nemDarwinIccImportMask(0x30100du|(rt<<5),&skipped);
        assert(nemDarwinFirstReg(mask)==31 && (mask&0x38)==0);
        reads+=31-skipped;
        assert(!nemDarwinStoreMrsResult(&cpu,ARMV8_AARCH64_SYSREG_ICC_PMR_EL1,rt,i));
    }
    assert(!reads && writes==1000);
    std::printf("1000 synthetic PMR reads into X4..X28: GPR gets=%u sets=%u (previously 25000 each)\n",reads,writes);
}
}
namespace history {
#define VMM_INT_DECL(t) t
#define VMCPU_ASSERT_EMT(c) ((void)0)
#define AssertCompile(x) static_assert(x)
struct Entry {
    uint64_t uFlatPC,uTimestamp;
    uint16_t uFlagsAndType,idxSlot;
    uint32_t uInfo;
};
struct Cpu {
    struct { struct {
        Entry aExitHistory[256]{};
        uint64_t iNextExit=0;
        bool fExitOptimizationEnabled=true;
    } s; } em;
};
using PEMEXITENTRY=Entry*;
using PVMCPUCC=Cpu*;
using PCEMEXITREC=const Entry*;
unsigned probes=0;
PCEMEXITREC emHistoryAddOrUpdateRecord(Cpu*,uint16_t,uint64_t,Entry *e,uint64_t){
    ++probes;e->idxSlot=9;return e;
}
""" + em_flags + "\n" + function(em,"VMM_INT_DECL(PCEMEXITREC) EMHistoryAddExit(") + r"""
void check(){
    Cpu ref{},fast{};
    for(unsigned i=0;i<5220;i++){
        auto ft=EMEXIT_MAKE_FT_EX(EMEXIT_F_KIND_EM,i%2?5:6,UINT32_MAX-i);
        auto p=EMHistoryAddExit(&ref,ft,4*i,i);
        assert(p && p->idxSlot==9);
        assert(!EMHistoryAddExit(&fast,ft|EMEXIT_F_HISTORY_ONLY,4*i,i));
        auto &entry=fast.em.s.aExitHistory[i%256];
        assert(entry.idxSlot==UINT16_MAX && entry.uFlagsAndType==p->uFlagsAndType);
        assert(entry.uFlatPC==p->uFlatPC && entry.uTimestamp==p->uTimestamp && entry.uInfo==p->uInfo);
        assert(probes==i+1 && fast.em.s.iNextExit==ref.em.s.iNextExit);
    }
    assert(EMHistoryAddExit(&fast,5,42,7) && probes==5221);
    fast.em.s.fExitOptimizationEnabled=false;
    assert(!EMHistoryAddExit(&fast,5,42,8) && probes==5221);
    std::puts("Synthetic 5220 sysreg exits: optimization table calls 5220 -> 0, history preserved across wrap");
}
}
#undef AssertCompile
namespace timerOwner {
#define IN_RING3
#define RT_OS_DARWIN
#define VBOX_VMM_TARGET_ARMV8
#define DECLINLINE(t) static inline t
#define VMCPU_FF_SET(c,b) ((c)->fLocalForcedActions.fetch_or(b))
enum { VMCPU_FF_TIMER_BIT=2, VMCPU_FF_TIMER=4, VMNOTIFYFF_FLAGS_DONE_REM=1, VMNOTIFYFF_FLAGS_POKE=2 };
struct Cpu {
    std::atomic<uint64_t> fLocalForcedActions{0};
    std::atomic<unsigned> pokes{0};
    Cpu *pUVCpu=this;
};
using PVMCPUCC=Cpu*;
bool ASMAtomicBitTestAndSet(std::atomic<uint64_t> *word,unsigned bit){
    uint64_t mask=UINT64_C(1)<<bit; return !!(word->fetch_or(mask)&mask);
}
void VMR3NotifyCpuFFU(Cpu *cpu,unsigned flags){
    assert((flags&VMNOTIFYFF_FLAGS_POKE) && (cpu->fLocalForcedActions.load()&VMCPU_FF_TIMER));
    ++cpu->pokes;
}
""" + function(tm,"DECLINLINE(void) tmTimerPollSetPending(") + r"""
void check(){
    Cpu cpus[4];
    std::thread workers[3];
    for(unsigned i=1;i<4;++i) workers[i-1]=std::thread([&,i]{
        for(unsigned j=0;j<1000;++j) tmTimerPollSetPending(&cpus[i], &cpus[0]);
        assert(!cpus[i].pokes && !cpus[i].fLocalForcedActions);
    });
    for(auto &worker:workers) worker.join();
    assert(cpus[0].pokes==1);
    cpus[0].fLocalForcedActions=0;
    tmTimerPollSetPending(&cpus[2],&cpus[0]);
    assert(cpus[0].pokes==2);
    cpus[0].fLocalForcedActions=0;
    tmTimerPollSetPending(&cpus[0],&cpus[0]);
    assert(cpus[0].pokes==2 && cpus[0].fLocalForcedActions==VMCPU_FF_TIMER);
}
}
#undef VMCPU_FF_SET
#undef IN_RING3
#undef RT_OS_DARWIN
#undef VBOX_VMM_TARGET_ARMV8
#undef DECLINLINE
namespace heartbeat {
#define DECLCALLBACK(t) t
#define LogRelMax(n,x) ((void)0)
#define LogRel(x) ((void)0)
#define RT_SUCCESS(rc) ((rc)>=0)
#define RT_FAILURE(rc) ((rc)<0)
#define AssertMsgReturn(e,m,r) do{if(!(e))return r;}while(0)
#define AssertReturnVoid(e) assert(e)
#define NOREF(e) ((void)(e))
enum { VINF_SUCCESS=0, VERR_INVALID_PARAMETER=-1, VERR_TRY_AGAIN=-2, VERR_INTERRUPTED=-3, RT_NS_100MS=100000000 };
struct Dev {
    bool fHeartbeatActive=false, fFlatlined=false;
    int hFlatlinedTimer=1;
    uint64_t cNsHeartbeatInterval=2000000000, cNsHeartbeatTimeout=4000000000ULL;
    uint64_t nsLastHeartbeatTS=0,nsLastHeartbeatCallback=0;
};
using PVMMDEV=Dev*;
using PVBOXGUESTDEVEXT=Dev*;
using PPDMDEVINS=Dev*;
using TMTIMERHANDLE=int;
using PRTTIMER=int;
struct VMMDevRequestHeader { unsigned size; };
struct VMMDevReqHeartbeat { VMMDevRequestHeader header; bool fEnabled; uint64_t cNsInterval; };
uint64_t now=1, due=0;
int status=0, sends=0;
uint64_t PDMDevHlpTimerGetNano(Dev*,int){return now;}
int PDMDevHlpTimerSetNano(Dev*,int,uint64_t delay){if(!status)due=now+delay;return status;}
int PDMDevHlpTimerStop(Dev*,int){if(!status)due=0;return status;}
void ASMAtomicWriteU64(uint64_t *p,uint64_t x){*p=x;}
void ASMAtomicWriteBool(bool *p,bool x){*p=x;}
uint64_t RTTimeNanoTS(){return now;}
int vgdrvHeartbeatSend(Dev*){return ++sends==1 ? status : 0;}
struct Settings {
    uint64_t interval,timeout;
    int pfnCFGMQueryU64Def(void*,const char *key,uint64_t *out,uint64_t fallback){
        *out=std::strcmp(key,"HeartbeatInterval")==0 ? interval : timeout ? timeout : fallback;
        return 0;
    }
};
#define PDMDEV_SET_ERROR(dev,rc,...) (rc)
#define PDMDevHlpVMSetError(dev,rc,...) (rc)
int configure(Dev *pThis,Settings settings){
    auto *pHlp=&settings;
    void *pCfg=nullptr;
    int rc;
    constexpr uint64_t RT_NS_10MS=10000000, VMMDEV_HEARTBEAT_DEFAULT_INTERVAL=2000000000;
""" + hb_config + r"""
    return 0;
}
#undef PDMDEV_SET_ERROR
#undef PDMDevHlpVMSetError
void reset(Dev *pThis){
    Dev *pDevIns=pThis;
""" + hb_reset + r"""
}
""" + function(dev,"static int vmmDevReqHandler_GuestHeartbeat(") + \
      function(dev,"static DECLCALLBACK(void) vmmDevHeartbeatFlatlinedTimer(") + \
      function(dev,"static int vmmDevReqHandler_HeartbeatConfigure(") + \
      function(guest,"static DECLCALLBACK(void) vgdrvHeartbeatTimerHandler(") + r"""
void check(){
    Dev d;
    assert(configure(&d,{49999999,0})<0);
    assert(configure(&d,{50000000,99999999})<0);
    assert(configure(&d,{50000000,100000000})==0);
    assert(configure(&d,{2000000000,2010000000})<0);
    assert(configure(&d,{2000000000,UINT64_MAX})<0);
    assert(configure(&d,{UINT64_MAX,0})<0 && configure(&d,{UINT64_MAX/2,0})<0);
    assert(!configure(&d,{2000000000,0}) && d.cNsHeartbeatTimeout==4000000000ULL);
    VMMDevReqHeartbeat req{{sizeof(req)},true,0};
    auto config=[&](){return vmmDevReqHandler_HeartbeatConfigure(&d,&d,&req.header);};
    auto fire=[&](){vmmDevHeartbeatFlatlinedTimer(&d,1,&d);};
    status=-1; assert(config()<0 && !d.fHeartbeatActive);
    status=0; assert(config()==0 && d.fHeartbeatActive && due==4000000001ULL);
    now+=2500000000ULL; assert(!vmmDevReqHandler_GuestHeartbeat(&d,&d));
    now+=2100000000ULL; fire(); // old dispatch after a fresh beat
    assert(!d.fFlatlined && due==6500000001ULL);
    now=due-1; fire(); assert(!d.fFlatlined);
    ++now; fire(); assert(d.fFlatlined);
    now+=420000000; assert(!vmmDevReqHandler_GuestHeartbeat(&d,&d) && !d.fFlatlined);
    now=7; fire(); assert(!d.fFlatlined); // no unsigned underflow
    req.fEnabled=false; status=-1; assert(config()<0 && d.fHeartbeatActive);
    status=0; assert(!config() && !d.fHeartbeatActive && !due);
    now+=6000000000ULL; fire(); assert(!d.fFlatlined);
    req.fEnabled=true; assert(!config() && due);
    reset(&d); assert(!d.fHeartbeatActive && !due);
    assert(!config() && due); // reset must not leave a false "already active" state
    for(int error:{0,-1,-2,-3}){
        sends=0; status=error; vgdrvHeartbeatTimerHandler(1,&d,1);
        assert(sends==(error<=-2?2:1) && d.nsLastHeartbeatCallback==now);
    }
}
}
#undef LogRel
#undef NOREF
#undef AssertMsgReturn
#undef AssertReturnVoid
#undef RT_SUCCESS
namespace halt {
#define VBOX_VMM_TARGET_ARMV8
#define STAM_REL_COUNTER_INC(x) ((void)0)
#define LogFlowFunc(x)
#define VMCPU_FF_IS_SET(c,m) ((c)->flags & (m))
#define VM_FF_IS_SET(c,m) ((c)->flags & (m))
#define VMCPU_FF_IS_ANY_SET(c,m) VMCPU_FF_IS_SET(c,m)
#define VM_FF_IS_ANY_SET(c,m) VM_FF_IS_SET(c,m)
#define VMCPU_FF_SET(c,m) ((c)->flags|=(m))
#define RT_MIN(a,b) ((a)<(b)?(a):(b))
#define RT_MAX(a,b) ((a)>(b)?(a):(b))
#define RT_FAILURE(rc) ((rc)<0)
#define STAM_REL_PROFILE_ADD_PERIOD(a,b) ((void)(b))
enum { VINF_SUCCESS=0, VERR_TIMEOUT=-1, VERR_INTERRUPTED=-2,
       VMCPU_FF_TIMER=1, VM_FF_PGM_NO_MEMORY=2, VMCPU_FF_VTIMER_ACTIVATED=4,
       VM_FF_EXTERNAL_HALTED_MASK=8, RTSEMWAIT_FLAGS_RELATIVE=1, RTSEMWAIT_FLAGS_NANOSECS=2,
       RTSEMWAIT_FLAGS_NORESUME=4, VMCPU_FF_REQUEST=32, VMCPU_FF_DBGF=64, VM_FF_REQUEST=128,
    VM_FF_EMT_RENDEZVOUS=256, VM_FF_CHECK_VM_STATE=512, VMCPU_FF_INTERRUPT_IRQ=1024, VMCPU_FF_INTERRUPT_FIQ=2048,
    ARMV8_CNTV_CTL_EL0_AARCH64_ENABLE=1, ARMV8_CNTV_CTL_EL0_AARCH64_IMASK=2, RT_NS_1SEC=1000000000, VINF_EM_HALT=4 };
using VBOXSTRICTRC=int;
struct Node {
    Node *pUVM=this,*pVM=this,*pVCpu=this;
    unsigned flags=0;
    uint64_t timer=UINT64_MAX;
    uint64_t nsVTimerSample=0;
    unsigned idCpu=0;
    bool fTimerHandoffPending=false;
    struct { struct { uint8_t cTimerHandoffs=0; uint64_t u64VTimerOff=0,u64CntFrqHz=RT_NS_1SEC; } s; } nem;
    struct { struct { struct { uint64_t u64=0; } Pc; unsigned CntvCtlEl0=1; uint64_t CntvCValEl0=0; } GstCtx; } cpum;
    struct { struct {
        bool fWait=false;
        unsigned EventSemWait=0;
        struct { struct {
            uint64_t u64StartSpinTS=0,u64LastBlockTS=0,cNSBlockedTooLongAvg=0,cNSBlocked=0,cNSBlockedTooLong=0,cBlocks=0;
            uint64_t u32StopSpinningCfg=20,u32StartSpinningCfg=30,u32MinBlockIntervalCfg=1000000,
                     u32LagBlockIntervalDivisorCfg=4,u32MaxBlockIntervalCfg=75000000,cSemWaitNsMin=1000000;
        } Method12; } Halt;
    } s; } vm;
};
using PUVM=Node*;
using PUVMCPU=Node*;
using PVM=Node*;
using PVMCPU=Node*;
uint64_t now,queueCost,pollCost,yieldCost,waited;
unsigned loops,stopAt,polls;
bool postTimer;
uint64_t RTTimeNanoTS(){return now;}
uint64_t mach_absolute_time(){return now;}
uint64_t ASMMultU64ByU32DivByU32(uint64_t a,unsigned b,unsigned c){return a*b/c;}
unsigned TMVirtualSyncGetCatchUpPct(Node*){return 0;}
unsigned TMVirtualSyncGetLag(Node*){return 0;}
uint64_t TMCpuGetVTimerActivationNano(Node *c){return c->timer;}
void TMCpuSetVTimerNextActivation(Node *c,uint64_t budget){c->timer=budget;}
void ASMAtomicWriteBool(bool *v,bool b){*v=b;}
void ASMAtomicUoWriteBool(bool *v,bool b){*v=b;}
void TMR3TimerQueuesDo(Node *v){
    assert(v->vm.s.fWait && loops<1000);
    now+=queueCost;
    if(++loops==stopAt) v->flags|=8;
}
void TMTimerPollGIP(Node*,Node*,uint64_t *ns){now+=pollCost;*ns=1000000000;}
void TMTimerPollVoid(Node*,Node *c){++polls;if(postTimer)c->flags|=1;}
void VMMR3YieldStop(Node*){now+=yieldCost;}
int RTSemEventWaitEx(unsigned,unsigned,uint64_t ns){waited+=ns;now+=ns;return VERR_TIMEOUT;}
int vmR3FatalWaitError(Node*,const char*,int rc){return rc;}
""" + function(emt,"static uint64_t vmR3HaltTimerLeft(") + function(emt,"static DECLCALLBACK(int) vmR3HaltMethod1Halt(") + \
    "#define RT_OS_DARWIN\n#define VMCPU_FF_CLEAR(c,m) ((c)->flags&=~(m))\n" + \
    function(read("VMM/VMMR3/TMR3.cpp"),"static void tmR3ConsumeTimerFlag(") + "#undef RT_OS_DARWIN\n#undef VMCPU_FF_CLEAR\n" + \
    function(nem,"static bool nemDarwinTimerBeforeEntry(") + function(nem,"static bool nemDarwinRecheckActions(") + \
      function(nem,"static VBOXSTRICTRC nemR3DarwinHandleExitExceptionTrappedWfx(") + r"""
void check(){
    Node cpu;
    assert(!nemDarwinTimerBeforeEntry(&cpu,&cpu) && polls==1);
    postTimer=true;
    for(unsigned i=0;i<1000;++i)
        assert(nemDarwinTimerBeforeEntry(&cpu,&cpu)==!(i%2));
    assert(polls==2);
    cpu.flags=3;
    assert(!nemDarwinTimerBeforeEntry(&cpu,&cpu));
    assert(vmR3HaltTimerLeft(100,UINT64_MAX-10,9)==80);
    Node c;
    for(unsigned i=0;i<256;++i) assert(!nemDarwinRecheckActions(&c,&c,i));
    assert(polls==2 && nemDarwinRecheckActions(&c,&c,256) && polls==3);
    c.flags=VM_FF_EMT_RENDEZVOUS;
    assert(nemDarwinRecheckActions(&c,&c,512) && polls==3);
    // The 256th exit handed off A. Without a pending interrupt a
    // distinct B is allowed, but a third expiry must not delay entry.
    c.flags=VMCPU_FF_TIMER;
    tmR3ConsumeTimerFlag(&c);
    assert(nemDarwinTimerBeforeEntry(&c,&c));
    tmR3ConsumeTimerFlag(&c);
    assert(!nemDarwinTimerBeforeEntry(&c,&c));
    assert(nemDarwinRecheckActions(&c,&c,1));
    tmR3ConsumeTimerFlag(&c);
    c.flags=0; postTimer=false;
    assert(!nemDarwinTimerBeforeEntry(&c,&c));
    for (unsigned irq : {VMCPU_FF_INTERRUPT_IRQ, VMCPU_FF_INTERRUPT_FIQ}) {
        Node busy;
        busy.flags=irq|VMCPU_FF_TIMER;
        for (unsigned round=0; round<1000; ++round) {
            // Continuous timer reposts must neither starve IRQ injection
            // nor permanently bypass timer service while the line is high.
            assert(round ? nemDarwinRecheckActions(&busy,&busy,1) : nemDarwinTimerBeforeEntry(&busy,&busy));
            tmR3ConsumeTimerFlag(&busy);
            busy.flags|=VMCPU_FF_TIMER;
            assert(!nemDarwinTimerBeforeEntry(&busy,&busy));
            assert((busy.flags & (irq|VMCPU_FF_TIMER)) == (irq|VMCPU_FF_TIMER));
        }
    }
    now=100;
    c.cpum.GstCtx.CntvCValEl0=now+2000000000;
    for(unsigned iss=1;iss<=3;iss++)
        assert(!nemR3DarwinHandleExitExceptionTrappedWfx(&c,&c,iss,true) && c.timer==UINT64_MAX);
    c.flags=VMCPU_FF_INTERRUPT_IRQ;
    assert(!nemR3DarwinHandleExitExceptionTrappedWfx(&c,&c,0,false) && c.cpum.GstCtx.Pc.u64==14);
    c.flags=0;
    assert(nemR3DarwinHandleExitExceptionTrappedWfx(&c,&c,0,true)==VINF_EM_HALT && c.timer==2000000000);
    now+=4420000000ULL; // descheduled between WFI exit and EMT halt
    assert(!vmR3HaltMethod1Halt(&c,16,now) && !waited && !c.timer && (c.flags&VMCPU_FF_VTIMER_ACTIVATED));
    c.flags=0; c.cpum.GstCtx.CntvCValEl0=now+800000;
    assert(nemR3DarwinHandleExitExceptionTrappedWfx(&c,&c,0,true)==VINF_EM_HALT);
    now+=500000;
    assert(!vmR3HaltMethod1Halt(&c,16,now) && waited==300000 && !c.timer);
    auto run=[](uint64_t initial,unsigned stop,uint64_t budget,uint64_t avg=0){
        Node c;
        now=100;loops=0;waited=0;stopAt=stop;
        c.timer=initial;
        c.vm.s.Halt.Method12.cNSBlockedTooLongAvg=avg;
        assert(vmR3HaltMethod1Halt(&c,16,now)==0);
        assert(!c.vm.s.fWait && c.timer==budget && !!(c.flags&4)==!budget);
    };
    queueCost=1000;pollCost=3000;yieldCost=2000;
    run(50000,1,49000);  // unrelated wakeup
    run(UINT64_MAX,1,UINT64_MAX);
    run(0,0,0);
    run(49000,0,0);
    assert(loops==13 && waited==0 && now==49100);
    run(50000,5,33000); // four polls and five queue runs precede the wakeup
    run(250000,0,0);
    assert(waited==244000 && loops==1);
    run(250000,0,0,300000);
    assert(waited==244000); // minimum semaphore resolution exceeds deadline
    pollCost=300000;
    run(250000,0,0);
    assert(!waited && loops==1);
    std::puts("EMT timer: early wake, spin, oversleep clamp, disabled timer and 1000 pending handoffs passed");
}
}
#undef VBOX_VMM_TARGET_ARMV8
#undef STAM_REL_COUNTER_INC
#undef LogFlowFunc
#undef LogRelMax
#undef RT_MIN
#undef RT_MAX
#undef RT_FAILURE
namespace irq {
unsigned ASMBitFirstSetU64(uint64_t bits) {
    assert(bits);
#ifdef _MSC_VER
    unsigned long idx;
    _BitScanForward64(&idx,bits);
    return idx+1;
#else
    return __builtin_ctzll(bits)+1;
#endif
}
unsigned ASMBitFirstSetU32(uint32_t bits) {return ASMBitFirstSetU64(bits);}
struct State {
    unsigned idCpu=1;
    uint8_t abIntrPriority[128];
    unsigned au32IntrRouting[128];
    struct { uint32_t au32[4]{}; } IntrRoutingMode;
};
#define DECL_FORCE_INLINE(t) inline t
#define AssertCompile(x) static_assert(x)
""" + function(gic,"DECL_FORCE_INLINE(bool) gicBitmapGetBit(") + """
#undef AssertCompile
#undef DECL_FORCE_INLINE
"""


# Only the benchmark models a single eligible destination. The routing
# tests below use production priority checks and a four-CPU topology.
code += "bool gicDistIrmTargetsCpu(State *, State *, uint16_t) { return true; }\n"


def selection(width):
    anchor = "static uint16_t gic" + ("ReDist" if width == 32 else "Dist") + "GetHighestPriorityPendingIntr("
    text = function(gic, anchor)
    begin = text.index("while (bmIntr)")
    end = text.index("\n" + (" " * (12 if width == 32 else 8)) + "}", begin)
    return text[begin:end] + "\n}"


for width in (32, 64):
    code += r"""
int chooseWIDTH(State *pVCpu, uintWIDTH_t bmIntr, unsigned i) {
    auto *pGicDev=pVCpu;
    auto *pGicCpu=pVCpu;
    unsigned idxIntr=255, idxHighest=255, bPriority=255;
""".replace("WIDTH", str(width)) + selection(width) + """
    return WIDTH == 32 ? idxHighest : idxIntr;
}
""".replace("WIDTH", str(width))

code += r"""
int reference(State *s,uint64_t bits,int offset,bool route) {
    int best=255,priority=255;
    for(int n=offset;bits;bits>>=1,n++)
        if((bits&1) && s->abIntrPriority[n]<priority && (!route || s->au32IntrRouting[n]==s->idCpu
            || (s->IntrRoutingMode.au32[n/32] & (1u<<(n%32))))) {
            best=n;
            priority=s->abIntrPriority[n];
        }
    return best;
}
void check() {
    std::mt19937_64 rand(991);
    State s{};
    std::vector<uint64_t> masks;
    for(int j=0;j<8192;j++){
        for(auto &word:s.IntrRoutingMode.au32) word=j%2 ? uint32_t(rand()) : 0;
        for(int i=0;i<128;i++){
            s.abIntrPriority[i]=uint8_t(rand()%8);
            s.au32IntrRouting[i]=rand()&1;
        }
        uint64_t mask = j==0 ? 0 : j==1 ? UINT64_MAX : j<66 ? (UINT64_C(1)<<(j-2)) : rand();
        for(unsigned i=0;i<2;i++){
            assert(choose32(&s,uint32_t(mask),i)==reference(&s,uint32_t(mask),i*32,false));
            assert(choose64(&s,mask,i)==reference(&s,mask,i*64,true));
        }
        masks.push_back((UINT64_C(1)<<(rand()%64)) | (UINT64_C(1)<<(rand()%64)));
    }
    s.IntrRoutingMode = {};
    unsigned sums[2]{};
    for(int mode=0;mode<2;mode++){
        std::array<double,9> samples{};
        for(auto &sample:samples){
            const auto start=std::chrono::steady_clock::now();
            unsigned sum=0;
            for(unsigned rep=0;rep<16;rep++)
                for(uint64_t b:masks)
                    sum += mode ? choose64(&s,b,0) : reference(&s,b,0,true);
            sample=std::chrono::duration<double,std::nano>(std::chrono::steady_clock::now()-start).count()/(16*masks.size());
            sums[mode]+=sum;
        }
        std::sort(samples.begin(), samples.end());
        std::printf("Sparse IRQ %s median %.2f ns/selection checksum=%u\n",mode?"set bits":"linear",samples[4],sums[mode]);
    }
    assert(sums[0]==sums[1]);
}
}
namespace pmr {
#define LogFlowFunc(x)
#define VMCPU_TO_GICCPU(cpu) (cpu)
#define VMCPU_TO_DEVINS(cpu) (&dist)
#define PDMDEVINS_2_DATA(dev,Type) (dev)
enum { GIC_INTR_GROUP_0=1, GIC_INTR_GROUP_1NS=2, GIC_INTR_GROUP_1S=4,
       GIC_INTID_RANGE_SPECIAL_NO_INTERRUPT=1023, VINF_SUCCESS=0 };
using VBOXSTRICTRC=int;
struct Cpu {
    uint32_t fIntrGroupMask=3;
    uint8_t bIntrPriorityMask=0, abRunningPriorities[1]={255}, idxRunningPriority=0;
    bool irq=true,fiq=true;
};
using PVMCPUCC=Cpu*;
Cpu dist;
using PCGICCPU=const Cpu*;
using PCGICDEV=const Cpu*;
using PPDMDEVINS=Cpu*;
struct GICINTR { uint32_t uIntId=1023, fIntrGroupMask=0; uint8_t bPriority=255; uint16_t idxIntr=UINT16_MAX; };
using PGICINTR=GICINTR*;
using PCVMCPUCC=Cpu*;
using PGICDEV=Cpu*;
enum { GIC_IDLE_PRIORITY=255 };
#define RT_BZERO(p,n) std::memset(p,0,n)
unsigned scans=0;
bool local0=false, local1=true, shared=false;
void gicReDistGetHighestPriorityPendingIntr(Cpu*,uint32_t group,GICINTR *out) {
    ++scans;
    *out=(group==1?local0:local1)?GICINTR{27,group,3,27}:GICINTR{};
}
void gicDistGetHighestPriorityPendingIntr(const Cpu*,Cpu*,uint32_t group,GICINTR *out) {
    ++scans;
    *out=shared?GICINTR{35,group,2,35}:GICINTR{};
}
bool gicReDistIsSufficientPriority(PCGICCPU c,uint8_t p,bool g0){return p<c->bIntrPriorityMask && (!g0 || p<3);}
void gicUpdateInterruptFF(Cpu* c,bool irq,bool fiq){c->irq=irq;c->fiq=fiq;}
""" + function(gic,"static uint32_t gicSetGroupEnable(") + function(gic,"static VBOXSTRICTRC gicReDistUpdateIrqState(") + \
      function(gic,"static uint16_t gicGetHighestPriorityPendingIntr(") + r"""
void check(){
    Cpu cpu;
    for(unsigned mask=0; mask<4; ++mask)
        for(unsigned bit:{1u,2u}){
            assert(gicSetGroupEnable(mask,bit,true)==(mask|bit));
            assert(gicSetGroupEnable(mask,bit,false)==(mask&~bit));
        }
    gicReDistUpdateIrqState(&cpu);
    assert(!cpu.irq && !cpu.fiq && scans==0);
    cpu.bIntrPriorityMask=7; local0=true;
    gicReDistUpdateIrqState(&cpu);
    assert(cpu.irq && !cpu.fiq && scans==3); // group 0 cannot preempt, group 1 can
    shared=true;
    gicReDistUpdateIrqState(&cpu);
    assert(cpu.irq && cpu.fiq);
    assert(gicGetHighestPriorityPendingIntr(&cpu,2,nullptr)==35);
    cpu.fIntrGroupMask=gicSetGroupEnable(cpu.fIntrGroupMask,1,false);
    shared=false;
    gicReDistUpdateIrqState(&cpu);
    assert(cpu.irq && !cpu.fiq && gicGetHighestPriorityPendingIntr(&cpu,2,nullptr)==27);
    assert(gicGetHighestPriorityPendingIntr(&cpu,1,nullptr)==1023);
    dist.fIntrGroupMask=1; // PPI still pending, distributor suppresses group 1
    gicReDistUpdateIrqState(&cpu);
    assert(!cpu.irq && gicGetHighestPriorityPendingIntr(&cpu,2,nullptr)==1023);
    dist.fIntrGroupMask=3;
    gicReDistUpdateIrqState(&cpu);
    assert(cpu.irq && gicGetHighestPriorityPendingIntr(&cpu,2,nullptr)==27);
    cpu.bIntrPriorityMask=0; scans=0;
    gicReDistUpdateIrqState(&cpu);
    assert(!cpu.irq && !cpu.fiq && scans==0);
}
}
#undef RT_BZERO
namespace hv {
using hv_return_t=int;
using hv_vcpu_t=unsigned;
using VBOXSTRICTRC=int;
enum { VINF_SUCCESS=0, HV_SUCCESS=0, HV_INTERRUPT_TYPE_IRQ=0, HV_INTERRUPT_TYPE_FIQ=1,
       HV_SYS_REG_CNTV_CTL_EL0=2, HV_SYS_REG_CNTV_CVAL_EL0=3,
       ARMV8_CNTV_CTL_EL0_AARCH64_ENABLE=1, ARMV8_CNTV_CTL_EL0_AARCH64_IMASK=2, ARMV8_CNTV_CTL_EL0_AARCH64_ISTATUS=4 };
struct Vm {
    struct { struct {
        unsigned hVCpu=0, u32GicPpiVTimer=5, u64VTimerOff=17;
        bool fVTimerActivated=true, fVTimerOffUpdate=true;
    } s; } nem;
    struct { struct { unsigned CntvCtlEl0=1, CntvCValEl0=44; } GstCtx; } cpum;
};
using PVM=Vm*;
using PVMCPU=Vm*;
bool lines[2];
unsigned calls, failAt, ctl;
int status(){return ++calls==failAt ? -7 : 0;}
int nemR3DarwinHvSts2Rc(int rc){return rc;}
int hv_vcpu_set_pending_interrupt(unsigned,int i,bool on){
    int rc=status();
    if (!rc) lines[i]=on;
    return rc;
}
int hv_vcpu_get_sys_reg(unsigned,int reg,uint64_t *v){assert(reg==2);*v=ctl;return status();}
int hv_vcpu_set_vtimer_mask(unsigned,bool mask){assert(!mask);return status();}
int PDMGicSetPpi(Vm*,unsigned ppi,bool on){assert(ppi==5 && !on);return status();}
int hv_vcpu_set_vtimer_offset(unsigned,unsigned v){assert(v==17);return status();}
int hv_vcpu_set_sys_reg(unsigned,int reg,unsigned v){assert((reg==2 && v==1)||(reg==3 && v==44));return status();}
""" + function(nem, "struct NEMDARWINIRQSTATE\n") + ";\n" + function(nem, "static int nemDarwinSyncInterrupts(") + \
    function(nem, "static VBOXSTRICTRC nemDarwinRearmVTimer(") + function(nem, "static int nemDarwinRestoreVTimer(") + r"""
void check(){
    for(unsigned mode=0;mode<2;++mode) for(unsigned seq=0;seq<4096;++seq){
        NEMDARWINIRQSTATE state{};
        calls=0;
        lines[0]=lines[1]=true;
        for(unsigned i=0;i<6;++i){
            bool irq=seq & (1u<<(2*i)),fiq=seq & (2u<<(2*i));
            unsigned before=calls;
            assert(!nemDarwinSyncInterrupts(0,irq,fiq,mode?&state:nullptr));
            assert(lines[0]==irq && lines[1]==fiq);
            if(!mode || !i || irq || fiq) assert(calls==before+2);
            if(i%2) lines[0]=lines[1]=false; // consumed during guest execution
        }
        assert(calls+state.cSkipped==12);
    }
    NEMDARWINIRQSTATE state{};
    calls=0;
    for(unsigned i=0;i<10000;++i) assert(!nemDarwinSyncInterrupts(0,false,false,&state));
    assert(calls==2 && state.cSkipped==19998);
    std::printf("IRQ/FIQ clears for 10000 consecutive idle entries: 20000 -> %u\n",calls);
    for(unsigned i=1;i<=2;++i){
        calls=0;failAt=i;
        assert(nemDarwinSyncInterrupts(0,true,true,&state)==-7 && !state.fBothClear);
        assert(!nemDarwinSyncInterrupts(0,false,false,&state) && calls==i+2);
    }
    failAt=0;
    for(ctl=0;ctl<8;++ctl){
        Vm v{};
        calls=0;
        assert(!nemDarwinRearmVTimer(&v,&v));
        assert(v.nem.s.fVTimerActivated==(ctl==5) && calls==(ctl==5?1u:3u));
    }
    ctl=0;
    for(auto fn : {nemDarwinRestoreVTimer,nemDarwinRearmVTimer}) for(unsigned i=1;i<=3;++i){
        Vm v{};
        calls=0;failAt=i;
        assert(fn(&v,&v)==-7 && calls==i && v.nem.s.fVTimerActivated && v.nem.s.fVTimerOffUpdate);
        assert(!fn(&v,&v) && calls==i+3);
        assert(fn==nemDarwinRestoreVTimer?!v.nem.s.fVTimerOffUpdate:!v.nem.s.fVTimerActivated);
    }
}
}
namespace routing {
#define DECL_FORCE_INLINE(t) inline t
#define DECLHIDDEN(t) t
#define AssertCompile(x) static_assert(x)
#define AssertReturn(x,r) do{if(!(x)) return r;}while(0)
#define AssertReleaseMsgFailed(x) assert(false)
#define GIC_IS_INTR_EXT_SPI(id) ((id)>=4096 && (id)<=5119)
#define GIC_IS_INTR_SPI(id) ((id)>=32 && (id)<=1019)
#define GIC_IS_INTR_SGI_OR_PPI(id) ((id)<32)
#define GIC_IS_INTR_SPECIAL(id) ((id)>=1020 && (id)<1024)
#define GIC_IS_REG_IN_RANGE(off,base,len) ((uint32_t)(off)-(base)<(uint32_t)(len))
#define CTX_SUFF(x) x
#define RT_BIT_64(i) (UINT64_C(1)<<(i))
#define VMCC_FOR_EACH_VMCPU(vm) for(auto *pVCpu : (vm)->apCpus) {
#define VMCC_FOR_EACH_VMCPU_END(vm) }
#define VMCPUSET_IS_PRESENT(set,id) (*(set)&(1u<<(id)))
enum { VINF_SUCCESS=0, VERR_BUFFER_OVERFLOW=-1, GIC_IDLE_PRIORITY=255,
       GIC_INTID_RANGE_SPI_START=32, GIC_INTID_RANGE_EXT_SPI_START=4096,
       GIC_INTID_RANGE_SPECIAL_NO_INTERRUPT=1023, GIC_INTR_GROUP_0=1, GIC_INTR_GROUP_1NS=2, GIC_INTR_GROUP_1S=4 };
using irq::ASMBitFirstSetU64;
using VBOXSTRICTRC=int;
using VMCPUID=unsigned;
using PCVMCPUSET=const unsigned*;
union Bitmap { uint64_t au64[32]; uint32_t au32[64]; };
struct GICDEV {
    bool fAffRouting=true;
    uint32_t fIntrGroupMask=7;
    Bitmap IntrPending{},IntrConfig{},IntrLevel{},IntrActive{},IntrEnabled{},IntrRoutingMode{},IntrGroup{};
    uint32_t au32IntrRouting[2048]{};
    uint8_t abIntrPriority[2048]{};
};
using PCGICDEV=const GICDEV*;
using PGICDEV=GICDEV*;
struct GICINTR { unsigned uIntId,idxIntr,fIntrGroupMask,bPriority; };
using PGICINTR=GICINTR*;
struct Vm;
struct Cpu {
    Vm *pVM;
    unsigned idCpu;
    uint32_t bmIntrPending[1]{}, fIntrGroupMask=7;
    uint8_t bIntrPriorityMask=255, abRunningPriorities[1]{255}, idxRunningPriority=0;
    uint8_t bBinaryPtGroup0=0, bBinaryPtGroup1=1;
    uint32_t uIccCtlr=0;
    bool irq=false;
};
using PCGICCPU=const Cpu*;
#define ARMV8_ICC_CTLR_EL1_AARCH64_CBPR 1
#define DECLINLINE(t) static inline t
using PVMCPUCC=Cpu*;
using PCVMCPUCC=const Cpu*;
using PGICCPU=Cpu*;
struct Vm { const unsigned cCpus=4; Cpu *apCpus[4]; GICDEV dev; };
using PCVMCC=const Vm*;
unsigned visits=0;
""" + routes + "\n" + "".join(function(gic, anchor) for anchor in (
    "DECL_FORCE_INLINE(bool) gicBitmapGetBit(", "DECL_FORCE_INLINE(bool) gicBitmapPutBit(",
    "static uint16_t gicDistGetIndexFromIntId(", "DECLHIDDEN(uint16_t) gicDistGetIntIdFromIndex(",
    "DECL_FORCE_INLINE(uint64_t) gicDistGetPendingIntrAt64(",
    "DECLINLINE(bool) gicReDistIsSufficientPriority(",
    "static bool gicDistIrmTargetsCpu(",
    "static uint16_t gicDistGetHighestPriorityPendingIntr(")) + r"""
#undef DECLINLINE
#undef ARMV8_ICC_CTLR_EL1_AARCH64_CBPR
int gicReDistUpdateIrqState(Cpu *c){
    ++visits;
    c->irq=c->bmIntrPending[0] || gicDistGetHighestPriorityPendingIntr(&c->pVM->dev,c,7,nullptr)!=1023;
    return 0;
}
""" + "".join(function(gic, "static VBOXSTRICTRC "+name+"(") for name in (
    "gicDistUpdateIrqState","gicUpdateCpuEligibility","gicDistUpdateSpiState","gicSetSgi",
    "gicDistReadIntrRoutingReg","gicDistWriteIntrRoutingReg")) + \
    function(gic, "static uint16_t gicDistRoutingIndex(") + r"""
void check(){
    Vm v{};
    auto *d=&v.dev;
    Cpu cpus[4]{};
    for(unsigned i=0;i<4;++i) v.apCpus[i]=&cpus[i],cpus[i].idCpu=i,cpus[i].pVM=&v;
    for(unsigned off=0;off<=65532;off+=4){
        unsigned idx=off>=0x6100 && off<0x7fe0 ? (off-0x6000)/8 :
                     off>=0x8000 && off<0xa000 ? 1024+(off-0x8000)/8 : UINT16_MAX;
        assert(gicDistRoutingIndex(off)==idx);
        if(idx==UINT16_MAX) continue;
        bool high=off&4;
        unsigned x=high?0x80u:idx;
        assert(!gicDistWriteIntrRoutingReg(&v,d,idx,high,x));
    }
    for(unsigned i=32;i<2048;++i) if(i<1020 || i>=1024){
        uint32_t lo,hi;
        assert(!gicDistReadIntrRoutingReg(d,i,false,&lo) && lo==i);
        assert(!gicDistReadIntrRoutingReg(d,i,true,&hi) && hi==0x80);
        assert(!gicDistWriteIntrRoutingReg(&v,d,i,true,0));
    }
    assert(visits==0);
    auto flags=[&](){unsigned x=0;for(auto &c:cpus) if(c.irq) x|=1u<<c.idCpu;return x;};
    for(unsigned i : {32,33,1019,1024,2047}){
        gicDistWriteIntrRoutingReg(&v,d,i,false,2);
        gicBitmapPutBit(d->IntrEnabled.au32,i,true);
        gicBitmapPutBit(d->IntrLevel.au32,i,true);
        visits=0;
        assert(!gicDistUpdateSpiState(&v,d,i,nullptr) && visits==1 && flags()==4);
        assert(!gicDistWriteIntrRoutingReg(&v,d,i,false,1) && flags()==2);
        gicBitmapPutBit(d->IntrActive.au32,i,true);
        visits=0;
        assert(!gicDistUpdateSpiState(&v,d,i,&cpus[1]) && visits==1 && !flags());
        gicDistWriteIntrRoutingReg(&v,d,i,false,3);
        gicBitmapPutBit(d->IntrActive.au32,i,false);
        visits=0;
        assert(!gicDistUpdateSpiState(&v,d,i,&cpus[1]) && visits==4 && flags()==8);
        for(uint32_t x : {0x80000003u,0xffu}){
            gicDistWriteIntrRoutingReg(&v,d,i,false,x);
            uint32_t lo;
            assert(!gicDistReadIntrRoutingReg(d,i,false,&lo) && lo==x);
            visits=0;
            assert(!gicDistUpdateSpiState(&v,d,i,nullptr) && visits==4);
        }
        gicBitmapPutBit(d->IntrEnabled.au32,i,false);
    }
    // INTID 35 is shared by VGA and virtio-net. IRM ignores affinity,
    // including an Aff0 outside the four-CPU topology.
    *d=GICDEV{};
    gicBitmapPutBit(d->IntrEnabled.au32,35,true);
    gicBitmapPutBit(d->IntrLevel.au32,35,true);
    d->abIntrPriority[35]=32;
    gicBitmapPutBit(d->IntrGroup.au32,35,true);
    for(unsigned raw : {0x800000ffu,0x80000001u}) {
        assert(!gicDistWriteIntrRoutingReg(&v,d,35,false,raw));
        assert(flags()==8);  // only CPU 3, independent of Aff0
        for (unsigned eligible=0; eligible<16; ++eligible) {
            for(auto &c:cpus)
                c.bIntrPriorityMask=(eligible & (1u<<c.idCpu)) ? 255 : 32;
            assert(!gicUpdateCpuEligibility(&cpus[0],d));
            unsigned const expected=(eligible & 8) ? 8u : (eligible & (0u - eligible));
            assert(flags()==expected);
        }
        // Moving a pending line must clear the former owner's force flag.
        cpus[3].fIntrGroupMask=1;
        assert(!gicUpdateCpuEligibility(&cpus[3],d) && flags()==1);
        cpus[0].abRunningPriorities[0]=33; // same preemption group as priority 32
        assert(!gicUpdateCpuEligibility(&cpus[0],d) && flags()==2);
        cpus[0].abRunningPriorities[0]=255;
        assert(!gicUpdateCpuEligibility(&cpus[0],d) && flags()==1);
        cpus[3].fIntrGroupMask=7;
        assert(!gicUpdateCpuEligibility(&cpus[3],d) && flags()==8);
        gicBitmapPutBit(d->IntrActive.au32,35,true);
        assert(!gicDistUpdateSpiState(&v,d,35,&cpus[3]) && !flags());
        // Still high on EOI because the other device has work.
        gicBitmapPutBit(d->IntrActive.au32,35,false);
        assert(!gicDistUpdateSpiState(&v,d,35,&cpus[3]) && flags()==8);
        // A fixed-route ACK can also mask the selected CPU.
        assert(!gicDistWriteIntrRoutingReg(&v,d,36,false,3));
        cpus[3].abRunningPriorities[0]=16;
        assert(!gicDistUpdateSpiState(&v,d,36,&cpus[3]) && flags()==1);
        cpus[3].abRunningPriorities[0]=255;
        assert(!gicDistUpdateSpiState(&v,d,36,&cpus[3]) && flags()==8);
    }
    assert(!gicDistWriteIntrRoutingReg(&v,d,35,false,2) && flags()==4);
    visits=0;
    assert(!gicUpdateCpuEligibility(&cpus[2],d) && visits==1 && flags()==4);
    gicBitmapPutBit(d->IntrLevel.au32,35,false);
    assert(!gicDistUpdateSpiState(&v,d,35,nullptr) && !flags());
    std::mt19937 rng(9);
    for(unsigned k=0;k<20000;++k){
        unsigned i=32+rng()%128;
        if(k<128) i=32+k;
        if(k<128 || (rng()%5)==0) gicDistWriteIntrRoutingReg(&v,d,i,false,rng()%4);
        gicBitmapPutBit(d->IntrEnabled.au32,i,true);
        gicBitmapPutBit(d->IntrLevel.au32,i,rng()%16==0);
        visits=0;
        gicDistUpdateSpiState(&v,d,i,nullptr);
        unsigned targeted=flags();
        assert(visits==1);
        gicDistUpdateIrqState(&v);
        assert(targeted==flags());
    }
    *d=GICDEV{};
    for(unsigned mask=0;mask<16;mask++){
        for(auto &c:cpus) c.bmIntrPending[0]=0,c.irq=false;
        visits=0;
        assert(!gicSetSgi(cpus,&mask,7) && flags()==mask);
        assert(visits==unsigned(!!(mask&1)+!!(mask&2)+!!(mask&4)+!!(mask&8)));
    }
    std::puts("4 vCPUs: 20000 SPI changes matched full scan, 4 -> 1 visits; all SGI destination masks passed");
}
}
#undef AssertReturn
namespace display {
using UINT=unsigned;
enum DXGI_FORMAT { DXGI_FORMAT_B8G8R8A8_UNORM,DXGI_FORMAT_R8G8B8A8_UNORM,DXGI_FORMAT_B8G8R8A8_TYPELESS,
                   DXGI_FORMAT_R8G8B8A8_TYPELESS,SRGB };
enum { D3D11_USAGE_DEFAULT=0,D3D11_BIND_SHADER_RESOURCE=1,D3D11_BIND_UNORDERED_ACCESS=2 };
struct D3D11_TEXTURE2D_DESC{
    UINT Width,Height,ArraySize,MipLevels;
    struct { UINT Count; } SampleDesc;
    unsigned Usage,BindFlags;
    DXGI_FORMAT Format;
};
""" + function(dx, "static bool dxScreenSourceCompatible(") + r"""
void check(){
    D3D11_TEXTURE2D_DESC desc{800,600,1,1,{1},0,1,DXGI_FORMAT_B8G8R8A8_TYPELESS};
    auto valid=[&](){return dxScreenSourceCompatible(desc,800,600,DXGI_FORMAT_B8G8R8A8_UNORM);};
    assert(valid());
    assert(!dxScreenSourceCompatible(desc,800,600,SRGB));
    assert(!dxScreenSourceCompatible(desc,800,600,DXGI_FORMAT_R8G8B8A8_UNORM));
    for(auto field:{&desc.Width,&desc.Height,&desc.ArraySize,&desc.MipLevels,&desc.SampleDesc.Count,&desc.Usage}){
        ++*field; assert(!valid()); --*field;
    }
    desc.BindFlags=3; assert(!valid());
    desc.BindFlags=0; assert(!valid());
}
}
namespace vsync {
using NTSTATUS=int;
using UINT=unsigned;
using BOOLEAN=bool;
using VOID=void;
using KIRQL=int;
using PVOID=void*;
using LONGLONG=int64_t;
#define VBOX_WDDM_HIGH_RES_VSYNC
#ifndef __in
# define __in
#endif
#ifndef __in_opt
# define __in_opt
#endif
#ifndef TRUE
# define TRUE true
#endif
#ifndef FALSE
# define FALSE false
#endif
#define NT_SUCCESS(v) ((v)==0)
#define WARN(x)
#define AssertReturn(expr,value) do { if(!(expr))return (value); } while(0)
#define ASMAtomicReadU64(x) (*(x))
#define ASMAtomicWriteU64(x,y) (*(x)=(y))
#define ASMAtomicWriteU32(x,y) (*(x)=(y))
#define VBoxCommonFromDeviceExt(x) (x)
enum { STATUS_SUCCESS=0,STATUS_INVALID_PARAMETER=-1,VBOXWDDM_DEFAULT_REFRESH_RATE=60 };
struct LARGE_INTEGER { LONGLONG QuadPart; };
struct _KDPC {};
struct VBOXWDDM_TARGET { bool fConnected=true; struct {unsigned cx=1600,cy=900;} Size; };
struct DXGKARG_GETSCANLINE { unsigned VidPnTargetId=0,ScanLine=0; bool InVerticalBlank=false; };
unsigned g_RefreshRate=60;
int64_t now=0, due=0;
unsigned events=0;
std::atomic<bool> pause{false}, entered{false};
LARGE_INTEGER KeQueryPerformanceCounter(LARGE_INTEGER *freq) { if(freq)freq->QuadPart=10000000; return {now}; }
int KeQueryTimeIncrement(){return 156250;}
void KeAcquireSpinLockAtDpcLevel(std::mutex *s){s->lock();}
void KeReleaseSpinLockFromDpcLevel(std::mutex *s){s->unlock();}
void KeAcquireSpinLock(std::mutex *s,KIRQL *level){*level=0;s->lock();}
void KeReleaseSpinLock(std::mutex *s,KIRQL){s->unlock();}
void ExSetTimer(void*,LONGLONG d,int,void*){assert(d<0);due=now-d;}
void ExCancelTimer(void*,void*){due=0;}
void KeSetTimer(void*,LARGE_INTEGER d,void*){due=now-d.QuadPart;}
void KeCancelTimer(void*){due=0;}
#define ASMAtomicReadU32(x) ((x)->load())
#define ASMAtomicIncU32(x) (++*(x))
enum { DXGK_INTERRUPT_DISPLAYONLY_VSYNC,DXGK_INTERRUPT_CRTC_VSYNC };
struct DXGKARGCB_NOTIFY_INTERRUPT_DATA { int InterruptType; struct { UINT VidPnTargetId; } CrtcVsync; };
bool g_VBoxDisplayOnly=false;
using PVBOXWDDM_TARGET=VBOXWDDM_TARGET*;
struct Adapter {
    std::mutex VSyncLock;
    std::atomic<uint32_t> uVSyncEpoch{0};
    uint32_t uVSyncIssuedEpoch=0;
    int cDisplays=1;
    VBOXWDDM_TARGET aTargets[1];
    unsigned fVSyncInVBlank=0;
    uint64_t iVSyncDelivered=0,cVSyncMissed=0,cVSyncAttempts=0;
    bool fVSyncStopping=false,bVSyncTimerEnabled=false;
    LARGE_INTEGER VSyncTime{};
    void *pVSyncHighRes=nullptr;
    _KDPC VSyncDpc;
    int VSyncTimer=0;
    struct {struct {struct {
        int DeviceHandle;
        void DxgkCbNotifyInterrupt(int,DXGKARGCB_NOTIFY_INTERRUPT_DATA*){ ++events; }
        void DxgkCbQueueDpc(int){}
        int DxgkCbSynchronizeExecution(int,bool(*irq)(void*),Adapter* dev,int,bool*){
            entered=true;
            while(pause) std::this_thread::yield();
            irq(dev);
            return 0;
        }
    } DxgkInterface{};} primary;} u;
};
using PVBOXMP_DEVEXT=Adapter*;
using PEX_TIMER=void*;
enum { EX_TIMER_HIGH_RESOLUTION=4,PASSIVE_LEVEL=0 };
bool failAlloc=false;
int allocated=0,flushed=0;
void *ExAllocateTimer(void(*)(void*,void*),void *ctx,int flags){
    assert(flags==EX_TIMER_HIGH_RESOLUTION);
    if(failAlloc)return nullptr;
    ++allocated;
    return ctx;
}
void ExDeleteTimer(void *t,bool cancel,bool wait,void*){
    assert(t && cancel && wait);--allocated;
}
void KeInitializeSpinLock(void*){}
void KeInitializeTimer(void*){}
void KeInitializeDpc(void*,void(*)(_KDPC*,void*,void*,void*),void*){}
int KeGetCurrentIrql(){return 0;}
void KeRemoveQueueDpc(void*){}
void KeFlushQueuedDpcs(){++flushed;}
#define LOGREL(x)
""" + mp[mp.index("struct VBOXVSYNCPHASE"):mp.index("static VOID vboxWddmSlVSyncDpc(")] + function(mp,"static VOID vboxWddmSlVSyncDpc(") + function(
    mp,"static VOID vboxVSyncHighRes(") + function(mp,"NTSTATUS VBoxWddmSlInit(") + function(
    mp,"NTSTATUS VBoxWddmSlTerm(") + r"""
void check(){
    Adapter dev{};
    assert(!VBoxWddmSlInit(&dev) && allocated==1);
    auto enable=[&](bool on){VBoxWddmSlEnableVSyncNotification(&dev,on);};
    auto fire=[&](){vboxWddmSlVSyncDpc(&dev.VSyncDpc,&dev,nullptr,nullptr);};
    for(unsigned hz:{24,59,60,75,120,144,240}){
        g_RefreshRate=hz;
        auto base=now;
        auto first=events;
        enable(true);
        for(unsigned i=1;i<=hz*10;i++) {
            auto target=base+(UINT64_C(10000000)*i+hz-1)/hz;
            assert(due==(int64_t)target);
            now=due;
            fire();
            DXGKARG_GETSCANLINE pos;
            assert(!VBoxWddmSlGetScanLine(&dev,&pos) && pos.InVerticalBlank);
            now+=5000000/hz;
            assert(!VBoxWddmSlGetScanLine(&dev,&pos) && !pos.InVerticalBlank && pos.ScanLine<900);
            assert(events-first==i);
        }
        assert(!dev.cVSyncMissed);
        enable(false);
        fire();
        assert(!due && events-first==hz*10);
    }
    g_RefreshRate=60;
    enable(true);
    now+=1000000;
    fire();
    assert(dev.cVSyncMissed==5 && due>now);
    auto prev=events;
    fire();
    assert(events==prev);
    DXGKARG_GETSCANLINE bad{1};
    assert(VBoxWddmSlGetScanLine(&dev,&bad)==STATUS_INVALID_PARAMETER);
    now=due;
    pause=true; entered=false;
    std::thread dpc(fire);
    while(!entered) std::this_thread::yield();
    enable(false);
    pause=false;
    dpc.join();
    assert(!due && !dev.fVSyncInVBlank && events==prev);
    // Disable and re-enable while dxgkrnl still holds the old callback.
    enable(true);
    now=due;
    pause=true; entered=false;
    std::thread old(fire);
    while(!entered) std::this_thread::yield();
    enable(false);
    enable(true);
    pause=false;
    old.join();
    assert(events==prev && due>now && !dev.fVSyncInVBlank);
    now=due;
    fire();
    assert(events==prev+1);
    enable(false);
    assert(!VBoxWddmSlTerm(&dev) && allocated==0 && !flushed);
    enable(true);fire();
    assert(!due && !dev.bVSyncTimerEnabled);
    failAlloc=true;
    assert(!VBoxWddmSlInit(&dev) && allocated==0);
    enable(true);
    now=due-1;
    fire();
    assert(due-now>=KeQueryTimeIncrement());
    enable(false);
    assert(!VBoxWddmSlTerm(&dev) && flushed==1);
    auto longRun=vboxVSyncPhase(UINT64_C(24000000)*86400*365+120000,24000000,60);
    assert(longRun.iFrame==UINT64_C(60)*86400*365 && longRun.uPhase==7200000);
    std::puts("VSync: 7 rates x 10 simulated seconds, phase error < 100 ns; late, duplicate and disable race OK");
}
}
namespace gui {
#define VBOX_WS_MAC
#define LogRel3(x)
#define STDMETHODIMP int
#define emit
using ULONG=unsigned;
enum { S_OK=0,E_FAIL=-1 };
uint64_t RTTimeNanoTS(){return std::chrono::steady_clock::now().time_since_epoch().count();}
""" + function(qt,"struct UIMacScaleDamage\n") + r""";
struct UIFrameBufferPrivate {
    UIMacScaleDamage m_scaleDamage;
    std::atomic<uint64_t> m_nsFirstNotify{0};
    std::mutex m_notifyMutex,paint;
    std::atomic<uint64_t> m_uImageGeneration{1};
    bool m_fUnused=false;
    uint64_t m_nsNotifyWait=0,m_cNotify=0;
    unsigned queued=0;
    void lock(){paint.lock();}
    void unlock(){paint.unlock();}
    void sigNotifyUpdate(ULONG,ULONG,ULONG,ULONG){++queued;}
    int NotifyUpdate(ULONG,ULONG,ULONG,ULONG);
    void setMarkAsUnused(bool);
};
""" + function(qt,"STDMETHODIMP UIFrameBufferPrivate::NotifyUpdate(") + function(qt,"void UIFrameBufferPrivate::setMarkAsUnused(") + r"""
void check(){
    UIFrameBufferPrivate ui;
    ui.paint.lock();
    std::vector<std::thread> workers;
    for(int i=0;i<4;i++)
        workers.emplace_back([&](){for(int j=0;j<2000;j++)assert(ui.NotifyUpdate(0,0,1,1)==0);});
    for(auto &t:workers)t.join();
    ui.paint.unlock();
    assert(ui.queued==8000 && ui.m_uImageGeneration==8001);
    assert(!ui.m_scaleDamage.full && ui.m_scaleDamage.right==1);
    assert(ui.m_scaleDamage.merged && ui.m_scaleDamage.count==8 && ui.m_nsFirstNotify.load()!=0);
    ui.m_scaleDamage.add(40,30,10,5);
    assert(ui.m_scaleDamage.left==0 && ui.m_scaleDamage.top==0 && ui.m_scaleDamage.right==50 && ui.m_scaleDamage.bottom==35);
    ui.setMarkAsUnused(true);
    assert(!ui.m_nsFirstNotify.load());
    assert(ui.m_scaleDamage.full);
    ui.m_scaleDamage={};
    ui.m_scaleDamage.add(UINT32_MAX,10,42,21);
    assert(ui.m_scaleDamage.full);
    assert(ui.NotifyUpdate(0,0,1,1)==E_FAIL && ui.queued==8000);
    ui.setMarkAsUnused(false);
    assert(!ui.NotifyUpdate(0,0,1,1) && ui.queued==8001);
}
}
int main(){
    icc::check();history::check();timerOwner::check();heartbeat::check();halt::check();irq::check();pmr::check();hv::check();routing::check();display::check();vsync::check();gui::check();
    std::puts("ICC, IRQ, direct source guard, VSync and concurrent GUI notifications passed");
}
"""
driver = read("Additions/win/Graphics/Video/mp/wddm/VBoxMPWddm.cpp")
assert "VBoxWddmSlTerm(pDevExt)" in driver.split("Status = GaAdapterStart(pDevExt);", 1)[1].split("#endif", 1)[0]
assert "DXGI_FORMAT const fmt = vmsvgaDXSurfaceFormat2Dxgi(pSurface->format);" in dx
assert "dxScreenSourceCompatible(desc, texWidth, texHeight, fmt)" in dx
assert "view.Format = fmt;" in dx
if sys.argv[1:] == ["--check-only"]:
    assert "if (nemDarwinRecheckActions(pVM, pVCpu, iLoop))" in nem
    assert code.count("{") == code.count("}")
    print("PASS: ARM, heartbeat and display source extraction only (no compiler or test execution)")
    sys.exit(0)
with tempfile.TemporaryDirectory() as work:
    path = Path(work) / "latency.cpp"
    path.write_text(code, encoding="utf-8")
    exe = path.with_suffix(".exe")
    if shutil.which("cl"):
        command = ["cl", "/nologo", "/O2", "/std:c++17", "/EHsc", "/UNDEBUG", str(path)]
    else:
        command = ["c++", "-O2", "-std=c++17", "-pthread", "-UNDEBUG", str(path), "-o", str(exe)]
    subprocess.run(command, cwd=work, check=True, timeout=100)
    subprocess.run([str(exe)], cwd=work, check=True, timeout=25)
