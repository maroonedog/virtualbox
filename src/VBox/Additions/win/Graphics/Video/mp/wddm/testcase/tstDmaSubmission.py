"""Compile the WDDM submission, reservation and wait paths against fault-injecting stubs."""
from pathlib import Path
import shutil
import subprocess
import tempfile

source = Path(__file__).resolve().parents[1] / 'gallium'


def function(name, signature):
    text = (source / name).read_text(encoding='utf-8')
    start = text.index(signature)
    return text[start:text.index('\n}', start) + 2] + '\n'


wddm = (source / 'VBoxMPGaWddm.cpp').read_text(encoding='utf-8')
code = r'''
#include <cassert>
#include <initializer_list>
#include <cstdint>
#include <cstring>
#define APIENTRY
#define GALOG(a)
#define WARN(a)
#define RT_NOREF(a) (void)(a)
#define Assert assert
#define AssertReturnStmt(a,b,c) do { if (!(a)) { b; return c; } } while (0)
#define NT_SUCCESS(s) ((s) >= 0)
#define ASMAtomicWriteU32(p,v) (*(p) = (v))
#define RT_BOOL(x) (!!(x))
using NTSTATUS = int;
using BOOLEAN = bool;
using PVOID = void *;
using HANDLE = void *;
using KIRQL = int;
enum { FALSE, TRUE, SVGA_CAP_CMD_BUFFERS_2, SVGA3D_INVALID_ID, DXGK_INTERRUPT_DMA_FAULTED,
       UserRequest, KernelMode, NotificationEvent, VMSVGACB_MINIPORT };
enum { GAFENCE_F_WAITED = 1, GAFENCE_F_DELETED = 2 };
enum { STATUS_SUCCESS = 0, STATUS_TIMEOUT, STATUS_ALERTED, STATUS_INVALID_PARAMETER = -4,
       STATUS_INSUFFICIENT_RESOURCES, STATUS_NOT_SUPPORTED, STATUS_UNSUCCESSFUL, STATUS_IO_TIMEOUT = -5 };
enum { GAFENCE_STATE_IDLE, GAFENCE_STATE_SUBMITTED, GAFENCE_STATE_SIGNALED, GAFENCE_STATE_FAILED };
struct PHYSICAL_ADDRESS { int64_t QuadPart; };
using LARGE_INTEGER = PHYSICAL_ADDRESS;
struct SVGAFifoCmdFence { uint32_t fence; };
struct GAFENCEOBJECT {
    unsigned u32FenceState, fu32FenceFlags, u32SubmissionFenceId, u64SubmittedTS;
    int event;
    unsigned u32FenceHandle;
    void *pDevice;
} fo;
struct GAHWRENDERDATA { unsigned u32SubmissionFenceId, u32Reserved, node; } hw;
struct GARENDERDATA {
    unsigned cbData;
    GAFENCEOBJECT *pFenceObject;
    void *pvDmaBuffer;
    GAHWRENDERDATA *pHwRenderData;
};
struct CB {
    struct { struct { void *pvR0; } page; } commands;
    unsigned cbCommand, cbBuffer, idDXContext, cbReservedCmdHeader, cbReservedCmd, u32ReservedCmd;
} dma, fence;
using PVMSVGACB = CB *;
struct State { int CBCurrentMutex; CB *pCBCurrent; } state;
using PVMSVGACBSTATE = State *;
struct Fifo { int FifoMutex; unsigned cbReserved, u32FifoCaps; void *pvBuffer; };
using PVMSVGAFIFO = Fifo *;
struct Svga { State *pCBState; unsigned u32Caps; Fifo fifo; } svga;
using PVBOXWDDM_EXT_VMSVGA = Svga *;
struct VBOXWDDM_EXT_GA {
    struct { Svga *pSvga; } hw;
    unsigned u32LastSubmittedFenceId, listHwRenderData;
} ga;
using PVBOXWDDM_EXT_GA = VBOXWDDM_EXT_GA *;
struct Context { bool fDXContext; unsigned u32Cid; };
using PVMSVGACONTEXT = Context *;
struct WContext { Context *pSvgaContext; };
using PVBOXWDDM_CONTEXT = WContext *;
struct DXGKARG_SUBMITCOMMAND {
    void *hContext, *pDmaBufferPrivateData;
    unsigned SubmissionFenceId, DmaBufferPrivateDataSubmissionStartOffset, DmaBufferPrivateDataSubmissionEndOffset;
    unsigned DmaBufferSubmissionStartOffset, DmaBufferSubmissionEndOffset;
    PHYSICAL_ADDRESS DmaBufferPhysicalAddress;
} arg;
struct {
    unsigned sleeps, faults, faultId, dpc, released, freed, discarded, headerId, submits, mini, committed, waitRefs;
    bool failDma, failMini, synced, locked;
    int waitStatus; bool closeWhileWaiting;
    unsigned char fifo[24];
} t;
struct DXGKRNL_INTERFACE {
    void *DeviceHandle;
    int DxgkCbSynchronizeExecution(void *, BOOLEAN (*cb)(PVOID), PVOID ctx, int, BOOLEAN *result) {
        t.synced = true; *result = cb(ctx); t.synced = false;
        return STATUS_SUCCESS;
    }
    void DxgkCbQueueDpc(void *) { assert(t.synced); ++t.dpc; }
};
struct Dev {
    VBOXWDDM_EXT_GA *pGa;
    struct { struct { DXGKRNL_INTERFACE DxgkInterface; } primary; } u;
} dev;
using PVBOXMP_DEVEXT = Dev *;
void dxgkNotifyDma(DXGKRNL_INTERFACE *, int type, unsigned, unsigned id, unsigned) {
    assert(t.synced && type == DXGK_INTERRUPT_DMA_FAULTED);
    ++t.faults; t.faultId = id;
}
void gaFenceObjectsLock(PVBOXWDDM_EXT_GA) { assert(!t.locked); t.locked = true; }
void gaFenceObjectsUnlock(PVBOXWDDM_EXT_GA) { assert(t.locked); t.locked = false; }
void GaFenceUnrefLocked(PVBOXWDDM_EXT_GA, GAFENCEOBJECT *) {
    assert(t.locked);
    if (t.waitRefs) --t.waitRefs; else ++t.released;
}
void gaFenceRef(GAFENCEOBJECT *) { ++t.waitRefs; }
#define RTListForEach(list,it,type,node) for ((it) = &fo; (it); (it) = nullptr)
static void gaFenceCloseLocked(PVBOXWDDM_EXT_GA, GAFENCEOBJECT *);
void KeSetEvent(int *p, int, int) { ++*p; }
void KeInitializeEvent(int *p, int, int) { *p = 0; }
int KeWaitForSingleObject(int *, int, int, int, LARGE_INTEGER *) {
    assert(!t.locked);
    if (t.closeWhileWaiting) {
        gaFenceObjectsLock(&ga);
        gaFenceCloseLocked(&ga, &fo);
        gaFenceObjectsUnlock(&ga);
    }
    return t.waitStatus;
}
void SvgaRenderComplete(Svga *, GAHWRENDERDATA *) { assert(!t.locked); ++t.freed; }
void SvgaHostObjectsLock(Svga *, int *) {}
void SvgaHostObjectsUnlock(Svga *, int) {}
void RTListAppend(unsigned *p, unsigned *) { ++*p; }
unsigned RTTimeNanoTS() { return 1; }
int SvgaCmdBufAllocUMD(Svga *, PHYSICAL_ADDRESS pa, unsigned size, unsigned, unsigned id, CB **out) {
    if (t.failDma) return STATUS_INSUFFICIENT_RESOURCES;
    assert(!size || pa.QuadPart == 104);
    t.headerId = id; *out = &dma; return STATUS_SUCCESS;
}
int SvgaCmdBufAllocMiniport(Svga *, unsigned bytes, unsigned, CB **out) {
    ++t.mini; assert(bytes == 8);
    if (t.failMini) return STATUS_INSUFFICIENT_RESOURCES;
    fence.commands.page.pvR0 = t.fifo; *out = &fence; return STATUS_SUCCESS;
}
void SvgaCmdBufDiscard(Svga *, CB *p) { assert(p == &dma); ++t.discarded; }
void SvgaCmdBufSubmit(Svga *, CB *p) {
    assert(p != state.pCBCurrent);
    t.submits = 10 * t.submits + (p == &dma ? 1 : 2);
}
void SvgaCmdFence(void *p, unsigned id) { memcpy((char *)p + 4, &id, 4); }
void *stubFifoReserve(Svga *, unsigned size) { assert(size <= sizeof(t.fifo)); return t.failMini ? nullptr : t.fifo; }
void SvgaFifoCommit(Svga *, unsigned size) { t.committed = size; }
void ExAcquireFastMutex(int *p) { assert(!*p); ++*p; }
void ExReleaseFastMutex(int *p) { assert(*p); --*p; }
enum { SVGA_FIFO_MIN, SVGA_FIFO_MAX, SVGA_FIFO_NEXT_CMD, SVGA_FIFO_STOP, SVGA_FIFO_RESERVED, SVGA_FIFO_CAP_RESERVE };
unsigned offsets[] = {4, 32, 28, 4};
unsigned SVGAFifoRead(Svga *, int i) { return offsets[i]; }
void SVGAFifoWrite(Svga *, int, unsigned) {}
void *SVGAFifoPtrFromOffset(Svga *, unsigned) { return t.fifo; }
void *RTMemAlloc(unsigned) { return t.fifo; }
void RTThreadSleep(int) { ++t.sleeps; assert(t.sleeps <= 100); }
int svgaCBAlloc(State *, int, unsigned, unsigned, CB **) { return STATUS_INSUFFICIENT_RESOURCES; }
'''
code += function('VBoxMPGaWddm.cpp', 'static int gaFenceCmp(')
code += function('SvgaFifo.cpp', 'void *SvgaFifoReserve(')
code += function('VBoxMPGaFence.cpp', 'static void gaFenceCloseLocked(')
code += function('VBoxMPGaFence.cpp', 'GAFENCEOBJECT *GaFenceLookup(')
code += wddm[wddm.index('typedef struct GADMAFAULTCTX'):wddm.index('BOOLEAN GaDxgkDdiInterruptRoutine(')].replace(
    'SvgaFifoReserve(', 'stubFifoReserve(')
code += function('SvgaFifo.cpp', 'static void *svgaCBReserve(')
code += function('VBoxMPGaFence.cpp', 'NTSTATUS GaFenceWait(')
code += r'''
unsigned data[] = {11, 22, 33};
GARENDERDATA record = {8, &fo, data, &hw};
void reset(unsigned caps = SVGA_CAP_CMD_BUFFERS_2) {
    t = {}; fo = {}; hw = {}; arg = {}; state = {}; dma = {};
    svga = {&state, caps}; ga = {{&svga}, 17, 0}; dev.pGa = &ga;
    arg.SubmissionFenceId = 18;
    arg.pDmaBufferPrivateData = &record;
    arg.DmaBufferPrivateDataSubmissionEndOffset = sizeof(record);
    arg.DmaBufferPhysicalAddress.QuadPart = 100;
    arg.DmaBufferSubmissionStartOffset = 4;
    arg.DmaBufferSubmissionEndOffset = 12;
    fo.fu32FenceFlags = GAFENCE_F_WAITED; fo.u32FenceHandle = 1;
}
void submit(bool fail = false) {
    assert(GaDxgkDdiSubmitCommand(&dev, &arg) == STATUS_SUCCESS);
    assert(!t.locked && !t.synced);
    if (fail) {
        assert(!t.submits && !t.committed && ga.u32LastSubmittedFenceId == 17);
        assert(t.faults == 1 && t.dpc == 1 && t.faultId == 18);
        assert(t.released == 1 && t.freed == 1 && !ga.listHwRenderData);
        assert(fo.event == 1 && fo.u32FenceState == GAFENCE_STATE_FAILED);
        assert(!NT_SUCCESS(GaFenceWait(&ga, 1, 100)) && !t.waitRefs);
    } else {
        assert(!t.faults && !t.released && !t.freed && ga.u32LastSubmittedFenceId == arg.SubmissionFenceId);
        if (arg.pDmaBufferPrivateData)
            assert(ga.listHwRenderData == 1 && fo.u32FenceState == GAFENCE_STATE_SUBMITTED);
    }
}
int main() {
    reset(); t.failDma = true; submit(true); assert(!t.mini);
    reset(0); t.failMini = true; submit(true); assert(t.discarded == 1);
    reset(); submit(); assert(t.submits == 1 && t.headerId == 18 && !t.mini);
    reset(0); submit(); assert(t.submits == 12 && !t.headerId && fence.cbCommand == 8);
    reset(); arg.SubmissionFenceId = 0; submit(); assert(t.submits == 12);
    reset(); arg = {}; arg.SubmissionFenceId = 18; submit(); assert(t.submits == 1 && t.headerId == 18);
    reset(0); arg = {}; arg.SubmissionFenceId = 18; submit(); assert(t.submits == 2);
    reset(); arg.DmaBufferSubmissionEndOffset = 2; submit(true);
    reset(); svga.pCBState = nullptr;
#ifdef RT_ARCH_AMD64
    submit(); assert(t.committed == 16 && !memcmp(t.fifo, data + 1, 8));
    reset(); svga.pCBState = nullptr; t.failMini = true; submit(true);
#else
    submit(true);
#endif
    reset(); state.pCBCurrent = &dma;
    assert(!svgaCBReserve(&svga, 1, 4, 4, 0));
    assert(!svgaCBReserve(&svga, 1, 4, 4, 0));
    assert(t.submits == 1 && !state.pCBCurrent && !state.CBCurrentMutex);
    assert(gaFenceCmp(0, UINT32_MAX) > 0 && gaFenceCmp(UINT32_MAX, 0) < 0 && !gaFenceCmp(4, 4));
    reset(); t.waitStatus = STATUS_TIMEOUT; assert(GaFenceWait(&ga, 1, 1) == STATUS_IO_TIMEOUT);
    t.waitStatus = STATUS_ALERTED; assert(!NT_SUCCESS(GaFenceWait(&ga, 1, 1)));
    t.waitStatus = STATUS_SUCCESS; assert(!NT_SUCCESS(GaFenceWait(&ga, 1, 1)));
    fo.u32FenceState = GAFENCE_STATE_SIGNALED; assert(NT_SUCCESS(GaFenceWait(&ga, 1, 1)));
    assert(!t.waitRefs && !t.locked);
    reset(); t.closeWhileWaiting = true;
    assert(!NT_SUCCESS(GaFenceWait(&ga, 1, 1)) && fo.event == 1);
    assert(GaFenceWait(&ga, 1, 1) == STATUS_INVALID_PARAMETER);
    assert(t.released == 1 && !t.waitRefs && !t.locked);
    for (unsigned next : {28u, 4u}) {
        reset(); svga.pCBState = nullptr;
        offsets[2] = next; offsets[3] = next == 28 ? 4 : 8;
        assert(!SvgaFifoReserve(&svga, 8) && t.sleeps == 100);
        assert(!svga.fifo.FifoMutex && !svga.fifo.cbReserved);
        offsets[3] = next;
        assert(SvgaFifoReserve(&svga, 8));
    }
}
'''

for arch in ('RT_ARCH_ARM64', 'RT_ARCH_AMD64'):
    with tempfile.TemporaryDirectory() as work:
        cpp = Path(work) / 'dma.cpp'
        cpp.write_text('#define ' + arch + '\n' + code, encoding='utf-8')
        exe = cpp.with_suffix('.exe')
        cmd = (['cl', '/nologo', '/utf-8', '/std:c++17', '/EHsc', str(cpp)] if shutil.which('cl')
               else ['c++', '-std=c++17', str(cpp), '-o', str(exe)])
        subprocess.run(cmd, cwd=work, check=True)
        subprocess.run([str(exe)], cwd=work, check=True)
        print('DMA submission, buffer ownership, fence wait and wrap passed:', arch)
