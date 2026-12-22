/* SPDX-License-Identifier: GPL-3.0-only */
/* tstVirtioNat.py inserts the real callbacks. No VM or networking required. */
#include <algorithm>
#include <cstddef>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <mutex>
#include <thread>
#include <vector>

#ifdef _WIN32
using ssize_t = intptr_t;
#else
# include <sys/types.h>
#endif
#define DECLCALLBACK(t) t
#define RT_SUCCESS(v) ((v) >= 0)
#define RT_FAILURE(v) ((v) < 0)
#define RT_UNLIKELY(x) (x)
#define RT_MIN std::min
#define RT_UOFFSETOF(t,m) offsetof(t,m)
#define RT_LIKELY(x) (x)
#define RT_NOREF(x) (void)(x)
#define AssertMsgReturn(x, m, r) do { if (!(x)) return r; } while (0)
#define VERR_NOT_SUPPORTED -12
#define VIRTIONET_HDR_GSO_TCPV4 1
#define VIRTIONET_HDR_GSO_TCPV6 4
#define VIRTIONET_HDR_GSO_UDP 3
#define VIRTIONET_HDR_GSO_ECN 128
using RTGCPHYS = uint64_t;
struct RTNETTCP { uint8_t ab[20]; };
#define RT_INDEFINITE_WAIT UINT32_MAX
#define Log(...)
#define LogFunc(...)
#define Log10(...)
#define Log10Func(...)
#define Assert(x) assert(x)
#define AssertRC(x) assert(RT_SUCCESS(x))
#define AssertLogRelMsgReturn(x, m, r) assert(x)
#define STAM_REL_COUNTER_INC(x) ++*(x)
#define STAM_COUNTER_INC(x) ++*(x)
#define STAM_REL_COUNTER_ADD(x,y) *(x) += (y)
#define STAM_PROFILE_START(...)
#define STAM_PROFILE_STOP(...)
#define VINF_SUCCESS 0
#define VERR_IGNORED -1
#define VERR_TRY_AGAIN -2
#define VERR_MISSING -3
#define VERR_NOT_AVAILABLE -4
#define VERR_INVALID_PARAMETER -5
#define VERR_BUFFER_OVERFLOW -6
#define VERR_NET_DOWN -7
#define VERR_NO_MEMORY -8
#define VERR_NET_NO_BUFFER_SPACE -9
#define VERR_INTERRUPTED -10
#define VERR_TIMEOUT -11
#define VIRTIO_F_EVENT_IDX 1
#define VIRTQBUF_MAGIC 42
#define VIRTIONET_HDR_F_NEEDS_CSUM 1
#define PDMTHREADSTATE_INITIALIZING 0
#define PDMTHREADSTATE_RUNNING 1
#define ASMAtomicWriteU32(a,b) (a)->store(b)
#define ASMAtomicReadU32(a) (a)->load()
#define ASMAtomicDecU32(a) --*(a)
#define ASMAtomicWriteBool(a,b) *(a) = b
#define ASMAtomicReadBool(a) (*(a))
#define ASMAtomicXchgBool(a,b) std::exchange(*(a),b)
#include <utility>
static bool ASMAtomicCmpXchgU32(std::atomic<unsigned> *a, unsigned v, unsigned c)
{
    return a->compare_exchange_strong(c, v);
}

struct SG { size_t cbUsed; struct { void *pvSeg; } aSegs[1]; };
using PPDMSCATTERGATHER = SG *;
struct PDMNETWORKGSO {};
using PPDMNETWORKGSO = PDMNETWORKGSO *;
struct VIRTIONETPKTHDR
{
    uint8_t uFlags, uGsoType;
    uint16_t uHdrLen, uGsoSize, uChksumStart, uChksumOffset, uNumBuffers;
};
using PVIRTIONETPKTHDR = VIRTIONETPKTHDR *;
struct RTNETETHERHDR { uint8_t ab[14]; };
struct Segment { uint64_t GCPhys; size_t cbSeg; };
using PVIRTIOSGSEG = Segment *;
static Segment segs[] = {{0, 12}, {12, 0}, {12, 45}, {57, 19}};
struct Buf { Segment *paSegs; unsigned cSegs; };
using PVIRTIOSGBUF = Buf *;
struct VIRTQBUF_T { unsigned u32Magic, cRefs; Buf *pSgPhysSend; };
using PVIRTQBUF = VIRTQBUF_T *;
struct Core { void *pDevInsR3; unsigned uDriverFeatures; };
using PVIRTIOCORE = Core *;
struct Worker { unsigned uIdx; bool fSleeping, fNotified; int hEvtProcess; };
using PVIRTIONETWORKER = Worker *;
struct Queue { int uIdx; bool fCtlVirtq; };
using PVIRTIONETVIRTQ = Queue *;
struct Thread { int enmState = PDMTHREADSTATE_RUNNING; void *pvUser; };
using PPDMTHREAD = Thread *;
struct Dev
{
    Core Virtio{};
    Queue aVirtqs[1]{};
    Worker aWorkers[1]{};
    bool fVirtioReady = true, fCableConnected = true;
    std::atomic<unsigned> uIsTransmitting{0};
    unsigned cbPktHdr = 12, StatTransmitPackets = 0, StatTransmitBytes = 0;
    unsigned StatTransmitGSO = 0, StatTransmitCSum = 0, StatTransmitFailed = 0, StatTransmitRetries = 0;
    unsigned StatTransmitByThread = 0;
};
using PVIRTIONET = Dev *;
using PPDMDEVINS = Dev *;

static uint8_t frame[76], output[64];
static int nextRc, putRc, syncRc, nextCalls, putCalls, syncCalls, allocRc;
static size_t requested;
static SG sg = {0, {{output}}};
static Buf buf = {segs, 4};
static int pending, used, starts, ends, sent, freed, allocs, failAlloc, failHeader, failPayload, sendRc, beginRc, prepRc;
static bool locked, outstanding, led, notify, gso;
static std::vector<unsigned> delays;
static Thread worker;
struct Drv
{
    int pfnBeginXmit(Drv *, bool)
    {
        assert(!locked);
        if (beginRc)
            return beginRc;
        starts++;
        locked = true;
        return 0;
    }
    void pfnEndXmit(Drv *) { assert(locked && !outstanding); locked = false; ends++; }
    int pfnAllocBuf(Drv *, size_t cb, PDMNETWORKGSO *, SG **out)
    {
        assert(locked && !outstanding);
        requested = cb;
        if (allocRc)
            return std::exchange(allocRc, 0);
        assert(cb == sizeof(output));
        ++allocs;
        if (failAlloc)
        {
            --failAlloc;
            return VERR_TRY_AGAIN;
        }
        *out = &sg;
        outstanding = true;
        return 0;
    }
    void pfnFreeBuf(Drv *, SG *) { assert(outstanding); outstanding = false; ++freed; }
    int pfnSendBuf(Drv *, SG *p, bool)
    {
        assert(outstanding && p->cbUsed == sizeof(output) && !memcmp(output, frame + 12, sizeof(output)));
        outstanding = false;
        ++sent;
        return sendRc;
    }
} drv;
using PPDMINETWORKUP = Drv *;
struct CC { Drv *pDrv; } cc = {&drv};
using PVIRTIONETCC = CC *;
#define PDMDEVINS_2_DATA(p,t) p
#define PDMDEVINS_2_DATA_CC(p,t) (&cc)
#define IS_VIRTQ_EMPTY(...) (!pending)
#define virtioCoreVirtqAvailBufCount(...) pending
#define virtioNetR3SetWriteLed(p,v) led = v
#define virtioCoreVirtqEnableNotify(p,q,v) notify = v
#define virtioCoreR3VirtqAvailBufNext(...) (++nextCalls, nextRc ? nextRc : (--pending, 0))
#define virtioCoreR3VirtqUsedBufPut(...) (++putCalls, putRc ? putRc : (++used, 0))
#define virtioCoreVirtqUsedRingSync(...) (++syncCalls, syncRc)
#define virtioCoreR3VirtqAvailBufGet(...) VERR_NOT_AVAILABLE
#define virtioNetR3Ctrl(...) abort()
#define virtioNetR3SetupGsoCtx(p,h) (gso ? (p) : nullptr)
#define virtioNetR3PrepareTxFrame(...) prepRc
#define virtioNetR3PacketDump(...)
static int virtioCoreGCPhysRead(Core *, Dev *, uint64_t off, void *dest, size_t cb)
{
    if (!off)
    {
        assert(cb == 10 || cb == 12);
        VIRTIONETPKTHDR h{};
        h.uFlags = VIRTIONET_HDR_F_NEEDS_CSUM;
        memcpy(dest, &h, cb);
        return std::exchange(failHeader, 0);
    }
    assert(cb && off + cb <= sizeof(frame));
    memcpy(dest, frame + off, cb);
    return failPayload;
}
static int virtioCoreR3VirtqAvailBufPeek(void *, Core *, int, VIRTQBUF_T *b)
{
    b->pSgPhysSend = &buf;
    return pending ? 0 : VERR_NOT_AVAILABLE;
}
static void RTThreadSleep(unsigned ms)
{
    assert(!locked && !led && pending && delays.size() < 20);
    delays.push_back(ms);
}
static int PDMDevHlpSUPSemEventWaitNoResume(Dev *, int, unsigned)
{
    assert(!pending);
    worker.enmState = 2;
    return 0;
}

static std::atomic<int> live{0}, wakes{0};
static bool failDup, failQueue, synchronous;
static void *RTMemDup(const void *pv, size_t cb)
{
    if (failDup)
        return nullptr;
    ++live;
    return memcpy(malloc(cb), pv, cb);
}
static void RTMemFree(void *p) { assert(p); --live; free(p); }
struct Down
{
    int waitRc = 0;
    unsigned received = 0;
    int pfnWaitReceiveAvail(Down *, unsigned) { return waitRc; }
    int pfnReceive(Down *, void *, size_t) { ++received; return 0; }
} down;
struct NAT
{
    Thread *pSlirpThread;
    bool fRxStopping = false;
    std::atomic<unsigned> StatNATRecvWakeups{0};
    Down *pIAboveNet = &down;
    std::atomic<unsigned> cPkts{0}, StatQueuePktSent{0}, StatQueuePktDropped{0};
};
using PDRVNAT = NAT *;
#define RTCritSectEnter(...) 0
#define RTCritSectLeave(...) 0
using PPDMDRVINS = NAT *;
#define PDMINS_2_DATA(p,t) p
#define RTSemEventSignal(...) (++wakes, 0)
#define RTReqQueueProcess(...) assert(!pThis->fRxStopping)
#define RTSemEventWait(...) pThread->enmState = 2
#define RTReqQueueCallEx(q,r,t,f,fn,n,ctx,buf,cb) enqueue(ctx,buf,cb)
static int enqueue(NAT *, void *, size_t);
#include "callbacks.inc"

static std::mutex queueLock;
static std::vector<void *> queue;
static int enqueue(NAT *n, void *p, size_t cb)
{
    if (failQueue)
        return VERR_NO_MEMORY;
    if (synchronous)
        drvNATRecvWorker(n, p, cb);
    else
    {
        std::lock_guard<std::mutex> guard(queueLock);
        queue.push_back(p);
    }
    return 0;
}

static void testTx()
{
    Dev d;
    for (unsigned i = 0; i < sizeof(frame); i++)
        frame[i] = (uint8_t)i;
    auto tx = [&]() {
        int rc = virtioNetR3TransmitPkts(&d, &d, &cc, d.aVirtqs, false);
        assert(!d.uIsTransmitting && !locked && !outstanding && !led && notify && starts == ends);
        return rc;
    };
    pending = 2;
    failHeader = VERR_INVALID_PARAMETER;
    assert(tx() == VERR_INVALID_PARAMETER);
    assert(used == 2 && !pending && sent == 1 && d.StatTransmitBytes == 64 && d.StatTransmitCSum == 1);
    segs[0].cbSeg = 8;
    pending = 1;
    assert(RT_FAILURE(tx()) && !pending);
    segs[0].cbSeg = 12;
    pending = 1;
    failPayload = VERR_INVALID_PARAMETER;
    assert(RT_FAILURE(tx()) && !pending && freed == 1);
    failPayload = 0;
    pending = 1;
    prepRc = VERR_INVALID_PARAMETER;
    assert(RT_FAILURE(tx()) && !pending && freed == 2);
    prepRc = 0;
    gso = true;
    sendRc = VERR_TRY_AGAIN;
    pending = 1;
    assert(RT_FAILURE(tx()) && !pending && sent == 2 && used == 6 && freed == 2);
    assert(d.StatTransmitFailed == 5 && !d.StatTransmitGSO && d.StatTransmitBytes == 64 && d.StatTransmitPackets == 1);
    sendRc = 0;
    pending = 1;
    beginRc = VERR_TRY_AGAIN;
    assert(tx() == beginRc && pending);
    beginRc = 0;
    failAlloc = 8;
    worker.pvUser = d.aWorkers;
    assert(virtioNetR3WorkerThread(&d, &worker) == 0);
    assert((delays == std::vector<unsigned>{1, 2, 4, 8, 16, 16, 16, 16}));
    assert(d.StatTransmitRetries == 8 && !pending && sent == 3 && used == 7 && d.StatTransmitGSO == 1);
    assert(starts == ends && !d.uIsTransmitting && !outstanding && !locked && notify);
    /* A permanent allocation error cannot hold the next packet hostage. */
    pending = 2;
    allocRc = VERR_NO_MEMORY;
    assert(tx() == VERR_NO_MEMORY && sent == 4 && !pending && used == 9);
    for (unsigned header : {10U, 12U})
    {
        d.cbPktHdr = header;
        segs[0].cbSeg = header;
        segs[3].cbSeg = (VIRTIONET_MAX_FRAME_SIZE) - segs[2].cbSeg;
        pending = 1;
        allocRc = VERR_NO_MEMORY;
        assert(tx() == VERR_NO_MEMORY && requested == (VIRTIONET_MAX_FRAME_SIZE) && !pending);
        requested = 0;
        ++segs[3].cbSeg;
        pending = 1;
        assert(tx() == VERR_BUFFER_OVERFLOW && !requested && !pending);
    }
    segs[3].cbSeg = 19;
    for (int step = 0; step < 3; ++step)
    {
        nextCalls = putCalls = syncCalls = 0;
        nextRc = step == 0 ? VERR_INVALID_PARAMETER : 0;
        putRc = step == 1 ? VERR_INVALID_PARAMETER : 0;
        syncRc = step == 2 ? VERR_INVALID_PARAMETER : 0;
        pending = 1;
        assert(tx() == VERR_INVALID_PARAMETER);
        assert(nextCalls == 1 && putCalls == (step >= 1) && syncCalls == (step == 2));
    }
    nextRc = VERR_NOT_AVAILABLE;
    putRc = syncRc = 0;
    putCalls = syncCalls = 0;
    pending = 1;
    assert(tx() == VERR_NOT_AVAILABLE && !putCalls && !syncCalls);
    puts("PASS: TX lock cleanup, split copies, consumed failures, retry timing and recovery");
}

static void testRx()
{
    NAT n;
    Thread producer;
    n.pSlirpThread = &producer;
    auto offer = [&]() { return drvNAT_SendPacketCb(frame, sizeof(frame), &n); };
    producer.enmState = 2;
    assert(offer() == 0 && !live);
    producer.enmState = PDMTHREADSTATE_RUNNING;
    failDup = true;
    assert(offer() == 0 && !n.cPkts);
    failDup = false;
    failQueue = true;
    assert(offer() == 0 && !live && !n.cPkts && !wakes && !n.StatQueuePktSent);
    failQueue = false;
    synchronous = true;
    assert(offer() == sizeof(frame) && !n.cPkts && !live && down.received == 1);
    synchronous = false;
    std::vector<std::thread> threads;
    for (int i = 0; i < 4; ++i)
        threads.emplace_back([&]() {
            for (int j = 0; j < DRVNAT_MAX_RX_PACKETS; ++j)
                offer();
        });
    for (auto &t : threads)
        t.join();
    assert(queue.size() == DRVNAT_MAX_RX_PACKETS && live == DRVNAT_MAX_RX_PACKETS && n.cPkts == queue.size());
    assert(wakes == DRVNAT_MAX_RX_PACKETS + 1 && n.StatQueuePktSent == wakes && n.StatNATRecvWakeups == wakes);
    assert(n.StatQueuePktDropped == 3 + 3 * DRVNAT_MAX_RX_PACKETS);
    down.waitRc = VERR_INTERRUPTED;
    drvNATRecvWorker(&n, queue.back(), sizeof(frame));
    queue.pop_back();
    assert(offer() == sizeof(frame) && n.cPkts == DRVNAT_MAX_RX_PACKETS);
    down.waitRc = 0;
    Thread receiver;
    assert(drvNATRecvWakeup(&n, &receiver) == 0 && n.fRxStopping);
    assert(offer() == 0 && n.cPkts == DRVNAT_MAX_RX_PACKETS);
    for (auto *p : queue)
        drvNATRecvWorker(&n, p, sizeof(frame));
    assert(!live && !n.cPkts && down.received == 1);
    queue.clear();
    assert(offer() == 0 && !live && !n.cPkts);
    assert(drvNATRecv(&n, &receiver) == 0 && n.fRxStopping);
    puts("PASS: NAT stop, allocation/enqueue failures, early completion, concurrent limit and drain");
}

int main()
{
    testTx();
    testRx();
}
