/* SPDX-License-Identifier: GPL-3.0-only */
/* tstVirtioNat.py inserts the real callbacks. No VM or networking required. */
#include <algorithm>
#include <climits>
#include <cstddef>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <functional>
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
#define Log8Func(...)
#define Log8(...) do {} while (0)
#define Log2(...)
#define Log3(...)
#define Log4(...)
#define Log4Func(...)
#define LogFlowFunc(...)
#define LogFlowFuncEnter()
#define LogRelMax(...)
#define VERR_INVALID_STATE -13
#define VINF_TRY_AGAIN 52
#define RXQIDX(i) (i)
#define ASMMemoryFence() std::atomic_thread_fence(std::memory_order_seq_cst)
using RTMSINTERVAL = uint32_t;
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
static std::atomic<unsigned> *pauseOnDec;
static std::atomic<int> phase{0};
static unsigned testDecrement(std::atomic<unsigned> *a)
{
    unsigned left = --*a;
    if (a == pauseOnDec)
    {
        phase = 1;
        while (phase.load() != 2)
            std::this_thread::yield();
    }
    return left;
}
#define ASMAtomicDecU32(a) testDecrement(a)
#define ASMAtomicWriteBool(a,b) *(a) = b
#define ASMAtomicReadBool(a) (*(a))
#include <utility>
static bool ASMAtomicXchgBool(bool *v, bool b) { return std::exchange(*v, b); }
static bool ASMAtomicXchgBool(std::atomic<bool> *v, bool b) { return v->exchange(b); }
static bool ASMAtomicCmpXchgU32(std::atomic<unsigned> *a, unsigned v, unsigned c)
{
    return a->compare_exchange_strong(c, v);
}

struct SG
{
    size_t cbUsed;
    struct { void *pvSeg; size_t cbSeg; } aSegs[1];
    unsigned fFlags, cSegs;
    size_t cbAvailable;
    void *pvAllocator, *pvUser;
};
using PDMSCATTERGATHER = SG;
using PPPDMSCATTERGATHER = SG **;
#define PDMSCATTERGATHER_FLAGS_MAGIC 16
#define PDMSCATTERGATHER_FLAGS_MAGIC_MASK 16
#define PDMSCATTERGATHER_FLAGS_OWNER_1 1
#define RTCritSectIsOwner(p) (*(p))
#define RT_ALIGN_Z(x,y) (((x) + (y) - 1) & ~size_t((y) - 1))
#define ASMAtomicAddU32(p,n) (p)->fetch_add(n)
#define ASMAtomicSubU32(p,n) (p)->fetch_sub(n)
#define ASMAtomicIncU32(p) ++*(p)
#define SLIRP_POLL_IN 1
#define SLIRP_POLL_PRI 2
#define SLIRP_POLL_OUT 4
#define SLIRP_POLL_ERR 8
using PPDMSCATTERGATHER = SG *;
#define SLIRP_POLL_DEFERRED 32
#define SLIRP_POLL_RX_PAUSED 64
#define DECLINLINE(t) static t
#define RTNETUDP_MIN_LEN 8
#define PDMNETWORKGSOTYPE_IPV4_UDP 3
struct PDMNETWORKGSO
{
    unsigned cbHdrsTotal = 0, cbMaxSeg = 0, cbHdrsSeg = cbHdrsTotal, u8Type = 0;
};
using PCPDMNETWORKGSO = const PDMNETWORKGSO *;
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
using RTTHREAD = int;
#define RT_OS_DARWIN 1
#define NIL_RTTHREAD 0
#define RTThreadSelf() 1
static unsigned pokes;
static void RTThreadPoke(RTTHREAD h) { assert(h == 2); ++pokes; }
struct ThreadStub { int enmState = PDMTHREADSTATE_RUNNING; void *pvUser; RTTHREAD Thread = 2; };
using Thread = ThreadStub;
using PPDMTHREAD = Thread *;
struct Dev
{
    Core Virtio{};
    int cVirtqPairs = 1, hEventRxDescAvail = 2;
    bool fLeafWantsEmptyRxBufs = false;
    Queue aVirtqs[1]{};
    Worker aWorkers[1]{};
    bool fVirtioReady = true, fCableConnected = true;
    std::atomic<unsigned> uIsTransmitting{0};
    unsigned cbPktHdr = 12, StatTransmitPackets = 0, StatTransmitBytes = 0;
    unsigned StatTransmitGSO = 0, StatTransmitCSum = 0, StatTransmitFailed = 0, StatTransmitRetries = 0;
    unsigned StatTransmitByThread = 0, StatTransmitByNetwork = 0;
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
struct CC { Drv *pDrv; Dev *pDevIns = nullptr; } cc = {&drv};
using PPDMINETWORKDOWN = CC *;
using VIRTIONETCC = CC;
#define RT_FROM_MEMBER(p,t,m) static_cast<t *>(p)
#define virtioNetIsOperational(p,d) ((p)->fVirtioReady)
#define virtioCoreIsVirtqEnabled(p,i) true
static bool refillOnArm;
static unsigned notifyWrites;
static std::atomic<unsigned> clockReads{0};
static uint64_t nowMs;
static uint64_t RTTimeMilliTS() { ++clockReads; return nowMs; }
static void setNotify(bool value)
{
    ++notifyWrites;
    notify = value;
    if (value && std::exchange(refillOnArm, false))
        pending = 1;
}
using PVIRTIONETCC = CC *;
#define PDMDEVINS_2_DATA(p,t) p
#define PDMDEVINS_2_DATA_CC(p,t) (&cc)
static bool enqueueAfterEmptyCheck;
static bool queueEmpty()
{
    bool const empty = !pending;
    if (empty && std::exchange(enqueueAfterEmptyCheck, false))
        pending = 1; /* Guest posted without a kick before fSleeping was set. */
    return empty;
}
#define IS_VIRTQ_EMPTY(...) queueEmpty()
#define virtioCoreVirtqAvailBufCount(...) pending
#define virtioNetR3SetWriteLed(p,v) led = v
#define virtioCoreVirtqEnableNotify(p,q,v) setNotify(v)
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
static bool rxRetry;
static void RTThreadSleep(unsigned ms)
{
    if (rxRetry) { assert(ms == 1); return; }
    assert(!locked && !led && pending && delays.size() < 20);
    delays.push_back(ms);
}
enum RxMode { TIMEOUT, LOST_KICK, SPURIOUS, SUSPEND, FAILED };
static RxMode rxMode;
static std::vector<unsigned> waits;
static int PDMDevHlpSUPSemEventWaitNoResume(Dev *d, int event, unsigned ms)
{
    if (event != d->hEventRxDescAvail && ms != RT_INDEFINITE_WAIT)
    {
        RTThreadSleep(ms);
        return VERR_TIMEOUT;
    }
    assert(!pending);
    if (event == d->hEventRxDescAvail)
    {
        assert(d->fLeafWantsEmptyRxBufs && notify && ms && ms <= 16 && waits.size() < 10);
        waits.push_back(ms);
        if (rxMode == SUSPEND)
        {
            d->fVirtioReady = false;
            return VERR_INTERRUPTED;
        }
        if (rxMode == FAILED)
            return VERR_INVALID_STATE;
        if (rxMode == SPURIOUS && ms > 2)
        {
            nowMs += 2;
            return waits.size() % 2 ? VINF_SUCCESS : VERR_INTERRUPTED;
        }
        if (rxMode == LOST_KICK)
            pending = 1;
        nowMs += ms;
        return VERR_TIMEOUT;
    }
    worker.enmState = 2;
    return 0;
}

static std::atomic<int> live{0}, wakes{0};
static bool failDup, failQueue, synchronous;
static void *RTMemAlloc(size_t cb) { ++live; return malloc(cb); }
static void *RTMemAllocZ(size_t cb) { ++live; return calloc(1, cb); }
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
    unsigned resumed = 0, noSpace = 0;
    void pfnXmitPending(Down *) { ++resumed; }
    int waitRc = 0;
    unsigned received = 0;
    bool *stopOnWait = nullptr;
    int timeouts = 0;
    unsigned waitCalls = 0;
    std::function<int(unsigned)> waitForBuffer;
    std::vector<unsigned> flowOrder;
    int pfnWaitReceiveAvail(Down *, unsigned ms)
    {
        ++waitCalls;
        assert(ms <= 32);
        if (waitForBuffer)
            return waitForBuffer(ms);
        if (!ms && timeouts)
            return VERR_NET_NO_BUFFER_SPACE;
        if (stopOnWait)
            *stopOnWait = true;
        if (timeouts)
        {
            nowMs += ms;
            --timeouts;
            return VERR_TIMEOUT;
        }
        return waitRc;
    }
    int pfnReceive(Down *, void *pv, size_t)
    {
        if (noSpace) { --noSpace; return VERR_TRY_AGAIN; }
        if (waitForBuffer)
            flowOrder.push_back(*static_cast<uint8_t *>(pv));
        ++received;
        return 0;
    }
} down;
struct pollfd { int revents, events, fd; };
using slirp_os_socket = int;
#define drvNAT_PollEventSlirpToHost(i) (i)
#define RTMemRealloc(p,cb) nullptr
#define drvNAT_PollEventHostToSlirp(i) (i)
#define SLIRP_POLL_HUP 16
#define TXQIDX(i) (i)
#define NIL_SUPSEMEVENT (-1)
static unsigned txSignals;
#define PDMDevHlpSUPSemEventSignal(d,e) (++txSignals, 0)
struct NAT : Drv
{
    bool fRxPollPaused = false;
    std::atomic<bool> fRxThrottled{false};
    bool fTxNotifyOnEnd = false;
    std::atomic<bool> fTxBlocked{false};
    std::atomic<unsigned> cTxPending{0}, cbTxPending{0};
    bool XmitLock = false;
    Thread *pSlirpThread;
    std::atomic<bool> fWakeupPending{false}, fWakeupMissed{false};
    unsigned cTxBatch = 0, cSockets = 0;
    size_t cbTxBatch = 0;
    uint64_t nsTxBatchStart = 0;
    SG *pTxContinuation = nullptr;
    unsigned iTxNextSeg = 0, StatTxGsoYields = 0, StatTxTimeYields = 0, StatTxPressure = 0;
    std::atomic<unsigned> cbRxPending{0}, StatRxByteLimit{0}, StatRxPauses{0};
    std::atomic<bool> fRxWakePending{false};
    int hSlirpReqQueue = 1, hRecvReqQueue = 2;
    int enmLinkState = 0, enmLinkStateWant = 0;
    unsigned StatConsumerFalse = 0;
    unsigned StatRxWaitStalls = 0;
    struct pollfd storage[40]{}, *aPolls = storage;
    unsigned uPollCap = 40;
    bool fRxStopping = false;
    std::atomic<unsigned> StatNATRecvWakeups{0};
    Down *pIAboveNet = &down;
    std::atomic<unsigned> cPkts{0}, StatQueuePktSent{0}, StatQueuePktDropped{0};
};
using DRVNAT = NAT;
using PDRVNAT = NAT *;
static int RTCritSectTryEnter(bool *held) { return std::exchange(*held, true) ? VERR_INVALID_STATE : VINF_SUCCESS; }
static void RTCritSectLeave(bool *held) { assert(std::exchange(*held, false)); }
/* Fake the POSIX pipe even when the standalone tests are run on Windows. */
static std::atomic<unsigned> pipeBytes{0}, writes{0};
static int writeError, readError, failWrites;
static NAT *duringFailure;
static void drvNATNotifyNATThread(NAT *, const char *);
static int pipeWrite(size_t *cb)
{
    ++writes;
    if (writeError || failWrites)
    {
        if (duringFailure)
            drvNATNotifyNATThread(std::exchange(duringFailure, nullptr), "coalesced on error");
        if (failWrites) { --failWrites; return VERR_INVALID_STATE; }
        return std::exchange(writeError, 0);
    }
    ++pipeBytes;
    *cb = 1;
    return 0;
}
static NAT *duringDrain;
static int pipeRead(size_t *cb);
#define RTPipeWrite(h,b,n,p) pipeWrite(p)
#define RTPipeRead(h,b,n,p) pipeRead(p)
using RTHCINTPTR = intptr_t;
#define RTPipeToNative(h) 4
#define DRVNAT_DEFAULT_TIMEOUT 1000
#define POLLIN 1
#define POLLRDNORM 2
#define POLLPRI 4
#define POLLRDBAND 8
#define drvNATNotifyLinkChangedWorker(...) abort()
#define slirp_pollfds_fill_socket(...) ((void)0)
#define slirp_pollfds_poll(...) (++socketChecks)
#define drvNATTimersAdjustTimeoutDown(p,ms) (ms)
#define drvNATTimersRunExpired(p) (++timerChecks)
static unsigned socketChecks, timerChecks, sendCount, stopAt;
static std::vector<unsigned> pollMs;
static std::vector<SG *> requests;
static std::vector<unsigned> wire;
static uint64_t fakeNs, nsPerSegment;
static uint64_t RTTimeNanoTS() { return fakeNs; }
#define PDMNETWORKLINKSTATE_UP 0
#define AssertBreak(x) if (!(x)) { assert(false); break; }
static bool PDMNetGsoIsValid(PCPDMNETWORKGSO g, size_t, size_t cb)
{
    return g && g->cbMaxSeg && cb > g->cbHdrsTotal;
}
static uint8_t pdmNetSegHdrLen(PCPDMNETWORKGSO, uint32_t);
static uint32_t pdmNetSegPayloadLen(PCPDMNETWORKGSO, uint32_t, uint32_t, uint32_t);
static uint32_t PDMNetGsoCarveSegment(PCPDMNETWORKGSO g, const uint8_t *frame, size_t cb,
                                      uint32_t i, uint32_t count, uint8_t *out, uint32_t *hdr, uint32_t *data)
{
    assert(i < count);
    *hdr = pdmNetSegHdrLen(g, i);
    memcpy(out, frame, *hdr);
    out[1] = uint8_t(i);
    uint32_t off = *hdr + i * g->cbMaxSeg;
    *data = pdmNetSegPayloadLen(g, i, count, uint32_t(cb));
    return off;
}
static std::vector<int> wireSizes;
static void putWire(const uint8_t *data, int cb)
{
    assert(cb > 1);
    wireSizes.push_back(cb);
    wire.push_back(unsigned(data[0]) * 256 + data[1]);
    fakeNs += nsPerSegment;
}
#define slirp_input(s,p,cb) putWire(p,cb)
static void appendFrame(NAT *n, size_t cb)
{
    auto *r = static_cast<SG *>(RTMemAllocZ(sizeof(SG)));
    r->cbUsed = r->cbAvailable = cb;
    r->fFlags = PDMSCATTERGATHER_FLAGS_MAGIC;
    auto *payload = static_cast<uint8_t *>(RTMemAllocZ(cb));
    payload[0] = uint8_t(requests.size());
    r->aSegs[0].pvSeg = r->pvAllocator = payload;
    ++n->cTxPending;
    n->cbTxPending += unsigned(cb);
    requests.push_back(r);
}
static int fakePoll(NAT *n, Thread *t, unsigned ms)
{
    assert(pollMs.size() < 20 && n->cSockets == 1);
    if (pollMs.empty() && failWrites)
    {
        duringFailure = n;
        drvNATNotifyNATThread(n, "repeated write failure");
        assert(!n->fWakeupPending && n->fWakeupMissed && !duringFailure && !pipeBytes && pokes == 1);
    }
    pollMs.push_back(ms);
    if (pollMs.size() == stopAt)
        t->enmState = 2;
    n->aPolls[0].revents = pipeBytes ? POLLIN : 0;
    return pipeBytes ? 1 : 0;
}
#define poll(fds,count,ms) fakePoll(pThis, pThread, ms)
static int processQueue(NAT *n, int q);
static bool injectRx;
static unsigned signalsAtDrain;
using PPDMDRVINS = NAT *;
#define PDMINS_2_DATA(p,t) p
static std::atomic<bool> failSignal{false};
#define RTSemEventSignal(...) (++wakes, failSignal.exchange(false) ? VERR_INTERRUPTED : 0)
#define RTReqQueueProcess(q,t) processQueue(pThis,q)
#define RTSemEventWait(...) pThread->enmState = 2
#define RTReqQueueCallEx(q,r,t,f,fn,n,ctx,buf,cb) enqueue(ctx,buf,cb)
static int enqueue(NAT *, void *, size_t);
#include "callbacks.inc"
#undef poll

static int pipeRead(size_t *cb)
{
    if (readError)
        return std::exchange(readError, 0);
    assert(pipeBytes == 1);
    --pipeBytes;
    *cb = 1;
    if (duringDrain)
    {
        appendFrame(duringDrain, requests.front()->cbUsed);
        drvNATNotifyNATThread(duringDrain, "concurrent producer");
        duringDrain = nullptr;
    }
    return 0;
}

static int processQueue(NAT *n, int q)
{
    if (q == n->hRecvReqQueue)
    {
        assert(!n->fRxStopping && !n->fRxWakePending);
        if (injectRx)
        {
            injectRx = false;
            signalsAtDrain = wakes;
            /* A producer publishes after rearm but before the next wait. */
            std::thread arrival([&] {
                assert(drvNAT_SendPacketCb(frame, sizeof(frame), n) == sizeof(frame));
            });
            arrival.join();
            assert(n->fRxWakePending && wakes == signalsAtDrain + 1);
        }
        return VERR_TIMEOUT;
    }
    while (sendCount < requests.size())
    {
        int rc = drvNATSendWorker(n, requests[sendCount++]);
        if (rc != VINF_SUCCESS)
            return rc;
    }
    return VERR_TIMEOUT;
}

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
    assert(!d.aWorkers[0].fSleeping);
    pending = nextRc = 0;
    int const before = sent;
    worker.enmState = PDMTHREADSTATE_RUNNING;
    enqueueAfterEmptyCheck = true;
    assert(virtioNetR3WorkerThread(&d, &worker) == 0);
    assert(!enqueueAfterEmptyCheck && !pending && sent == before + 1 && !d.aWorkers[0].fSleeping);
    puts("PASS: TX lock cleanup, split copies, consumed failures, retry timing and refill before sleep");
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
    assert(wakes == 1 && n.StatQueuePktSent == DRVNAT_MAX_RX_PACKETS + 1 && n.StatNATRecvWakeups == 1);
    assert(n.cbRxPending == DRVNAT_MAX_RX_PACKETS * sizeof(frame));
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
    assert(!live && !n.cPkts && !n.cbRxPending && down.received == 1);
    queue.clear();
    assert(offer() == 0 && !live && !n.cPkts);
    assert(drvNATRecv(&n, &receiver) == 0 && n.fRxStopping && !n.fRxWakePending);
    puts("PASS: NAT stop, allocation/enqueue failures, early completion, concurrent limit and drain");
}

static void testRxWait()
{
    Dev d;
    cc.pDevIns = &d;
    auto wait = [&](unsigned ms, RxMode mode) {
        rxMode = mode;
        nowMs = 0;
        waits.clear();
        int rc = virtioNetR3NetworkDown_WaitReceiveAvail(&cc, ms);
        assert(!d.fLeafWantsEmptyRxBufs);
        return rc;
    };
    pending = 1;
    notifyWrites = clockReads = 0;
    assert(wait(1, TIMEOUT) == VINF_SUCCESS && !notify && !clockReads && waits.empty());
    assert(virtioNetR3CheckRxBufsAvail(&d, &d, d.aVirtqs, false) == 0 && notifyWrites == 1);
    pending = 0;
    assert(wait(0, TIMEOUT) == VERR_NET_NO_BUFFER_SPACE && notify && waits.empty());
    refillOnArm = true;
    assert(wait(5, TIMEOUT) == 0 && waits.empty() && !notify);
    pending = 0;
    assert(wait(7, SPURIOUS) == VERR_TIMEOUT && nowMs == 7);
    assert((waits == std::vector<unsigned>{7,5,3,1}));
    assert(wait(35, TIMEOUT) == VERR_TIMEOUT && nowMs == 35);
    assert((waits == std::vector<unsigned>{16,16,3}));
    assert(wait(RT_INDEFINITE_WAIT, LOST_KICK) == 0 && nowMs == 16 && !notify);
    pending = 0;
    assert(wait(4, FAILED) == VERR_INVALID_STATE);
    assert(wait(RT_INDEFINITE_WAIT, SUSPEND) == VERR_INTERRUPTED);
    cc.pDevIns = nullptr;
    puts("PASS: RX fast path, refill during arm, deadlines, spurious signals, missed kick and suspend");
}

static void testNatPoll()
{
    NAT n;
    Thread t;
    n.pSlirpThread = &t;
    assert(drvNATNetworkUp_BeginXmit(&n, true) == 0);
    assert(drvNATNetworkUp_BeginXmit(&n, false) == VERR_TRY_AGAIN && !writes);
    drvNATNetworkUp_EndXmit(&n);
    assert(drvNATNetworkUp_BeginXmit(&n, false) == 0);
    drvNATNetworkUp_EndXmit(&n);
    std::vector<std::thread> producers;
    for (int i = 0; i < 4; ++i)
        producers.emplace_back([&]() {
            for (int j = 0; j < 256; ++j)
                drvNATNotifyNATThread(&n, "burst");
        });
    for (auto &p : producers)
        p.join();
    assert(pipeBytes == 1 && writes == 1);
    readError = VERR_INTERRUPTED;
    drvNATDrainWakeup(&n);
    assert(!n.fWakeupPending && !pipeBytes && writes == 1);
    duringFailure = &n;
    writeError = VERR_INVALID_STATE;
    drvNATNotifyNATThread(&n, "failed write");
    assert(n.fWakeupPending && pipeBytes == 1 && !duringFailure);
    drvNATDrainWakeup(&n);
    writeError = VERR_INTERRUPTED;
    drvNATNotifyNATThread(&n, "retry");
    assert(n.fWakeupPending && pipeBytes == 1);
    auto run = [&](unsigned count, unsigned size, unsigned passes) {
        requests.clear();
        wire.clear();
        for (unsigned i = 0; i < count - (duringDrain ? 1 : 0); ++i)
            appendFrame(&n, size);
        sendCount = timerChecks = socketChecks = 0;
        stopAt = passes;
        pollMs.clear();
        t.enmState = PDMTHREADSTATE_RUNNING;
        n.cSockets = 12;
        assert(drvNATAsyncIoThread(&n, &t) == 0);
        assert(sendCount == count && timerChecks == passes && socketChecks == passes);
        assert(!live && !n.cTxPending && !n.cbTxPending && wire.size() == count);
        for (unsigned i = 0; i < count; ++i)
            assert(wire[i] == i * 256);
        assert(!n.fWakeupPending && !pipeBytes);
    };
    duringDrain = &n; /* The last request arrives between pipe read and rearm. */
    run(129, 100, 4);
    assert(!duringDrain && writes == 5);
    assert((pollMs == std::vector<unsigned>{0,0,0,1000}));
    nsPerSegment = 125000;
    run(17, 100, 4);
    assert(n.StatTxTimeYields == 2 && (pollMs == std::vector<unsigned>{0,0,0,1000}));
    nsPerSegment = 0;
    failWrites = 2;
    run(1, 100, 3);
    assert(!n.fWakeupMissed && (pollMs == std::vector<unsigned>{0,0,1000}));
    run(200, 100, 1); /* suspend during the first burst, drain remainder */
    printf("PASS: 1024 concurrent notifications -> 1 write, TX fairness, GSO budget and stop drain\n");
}

static void testNatWait()
{
    NAT n;
    Thread producer;
    n.pSlirpThread = &producer;
    synchronous = true;
    unsigned before = down.received;
    down.timeouts = 2;
    assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(!n.cPkts && !live && down.received == before + 1);
    down.stopOnWait = &n.fRxStopping;
    down.timeouts = 1;
    assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(!n.cPkts && !live && down.received == before + 1 && n.StatConsumerFalse == 1);
    n.fRxStopping = false;
    assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(!n.cPkts && !live && down.received == before + 1 && n.StatConsumerFalse == 2);
    down.stopOnWait = nullptr;
    puts("PASS: NAT preserves a waiting frame and checks stop before delivery");
}

static void testRxRecovery()
{
    // Run the real enqueue and consumer with a deterministic clock. New
    // flows arrive while the head is waiting. Each frame carries a flow ID.
    auto run = [](unsigned spacing, unsigned first, unsigned interval, unsigned lateStart, bool fragmented) {
        NAT n;
        Thread producer;
        n.pSlirpThread = &producer;
        synchronous = false;
        uint64_t const start = UINT32_MAX - 32U;
        nowMs = start;
        unsigned posted = 0;
        auto advance = [&](uint64_t end) {
            while (posted < 4 && start + posted * spacing <= end) {
                nowMs = start + posted * spacing;
                uint8_t data[sizeof(frame)] = {};
                data[0] = static_cast<uint8_t>(++posted);
                assert(drvNAT_SendPacketCb(data, sizeof(data), &n) == sizeof(data));
            }
            nowMs = end;
        };
        advance(start + lateStart);
        unsigned const before = down.received;
        down.flowOrder.clear();
        down.waitCalls = 0;
        down.waitForBuffer = [&](unsigned ms) {
            assert(ms && down.waitCalls < 256);
            assert(n.cPkts == posted - down.flowOrder.size());
            assert(n.cbRxPending == n.cPkts * sizeof(frame));
            uint64_t const ready = start + first + interval * down.flowOrder.size();
            uint64_t const end = nowMs + ms;
            if (nowMs < ready)
                advance(std::min(end, ready));
            return nowMs >= ready ? VINF_SUCCESS : VERR_TIMEOUT;
        };
        rxRetry = fragmented;
        down.noSpace = fragmented ? 2 : 0;
        for (unsigned i = 0; i < 4; ++i) {
            assert(queue.size() > i);
            drvNATRecvWorker(&n, queue[i], sizeof(frame));
        }
        assert((down.flowOrder == std::vector<unsigned>{1, 2, 3, 4}));
        assert(down.received == before + 4 && !n.StatQueuePktDropped && !n.StatConsumerFalse);
        assert(n.StatRxWaitStalls == (first >= lateStart + 256 ? 1u : 0u));
        assert(nowMs == start + std::max(lateStart, first + 3 * interval));
        assert(!n.cPkts && !n.cbRxPending && !live && !down.noSpace);
        down.waitForBuffer = {};
        rxRetry = false;
        queue.clear();
    };
    run(0, 100, 100, 0, false);  // steady progress, last two older than 256 ms
    run(30, 250, 0, 0, false);
    run(30, 300, 0, 0, false);   // first two previously dropped
    run(30, 300, 0, 300, true);  // delayed worker, retry mergeable buffers
    run(30, 4400, 0, 0, false);  // prolonged starvation, count only once

    NAT n;
    Thread producer, receiver;
    n.pSlirpThread = &producer;
    synchronous = true;
    unsigned const before = down.received;
    down.waitCalls = 0;
    down.waitForBuffer = [&](unsigned ms) {
        assert(ms == 32 && down.waitCalls <= 10);
        if (down.waitCalls == 10)
            assert(!drvNATRecvWakeup(&n, &receiver));
        return VERR_TIMEOUT;
    };
    assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(n.fRxStopping && down.waitCalls == 10 && down.received == before);
    assert(n.StatRxWaitStalls == 1 && !n.StatQueuePktDropped && !n.cPkts && !n.cbRxPending && !live);
    down.waitForBuffer = {};
    synchronous = false;
    puts("PASS: four RX flows, gradual refill, stalls, delayed retries, clock rollover and stop");
}

static void testStalledRxPressure()
{
    NAT n;
    Thread producer;
    n.pSlirpThread = &producer;
    synchronous = false;
    auto post = [&] { assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame)); };
    post();
    std::atomic<bool> blocked{false}, resume{false};
    unsigned const before = down.received;
    down.waitCalls = 0;
    down.waitForBuffer = [&](unsigned ms) {
        assert(ms == DRVNAT_RX_WAIT_SLICE_MS);
        if (down.waitCalls <= DRVNAT_RX_STALL_SLICES)
            return VERR_TIMEOUT;
        blocked = true;
        while (!resume.load())
            std::this_thread::yield();
        return VINF_SUCCESS;
    };
    // Copy the pointer before concurrent appends can reallocate the vector.
    std::thread consumer([&, head=queue.front()] { drvNATRecvWorker(&n, head, sizeof(frame)); });
    while (!blocked.load())
        std::this_thread::yield();
    assert(n.StatRxWaitStalls == 1 && n.cPkts == 1 && n.cbRxPending == sizeof(frame));
    for (unsigned i = 1; i < DRVNAT_RX_PAUSE; ++i)
        post();
    int const mask = SLIRP_POLL_IN | SLIRP_POLL_OUT;
    assert(drvNATFilterReads(&n, mask) == SLIRP_POLL_OUT);
    resume = true;
    consumer.join();
    down.waitForBuffer = {};
    for (size_t i = 1; i < queue.size(); ++i) {
        assert(drvNATFilterReads(&n, mask) == (n.cPkts > DRVNAT_RX_RESUME ? SLIRP_POLL_OUT : mask));
        drvNATRecvWorker(&n, queue[i], sizeof(frame));
    }
    queue.clear();
    assert(down.received == before + DRVNAT_RX_PAUSE && !n.StatQueuePktDropped);
    assert(!n.cPkts && !n.cbRxPending && !live && pipeBytes == 1);
    drvNATDrainWakeup(&n);
    puts("PASS: stalled RX retains credits, throttles reads and resumes without losing accepted frames");
}

static void testPressure()
{
    NAT n;
    Thread t;
    n.pSlirpThread = &t;
    synchronous = false;
    int const mask = SLIRP_POLL_IN | SLIRP_POLL_PRI | SLIRP_POLL_OUT | SLIRP_POLL_ERR;
    assert(drvNATFilterReads(&n, mask) == mask);
    for (unsigned i = 0; i < DRVNAT_RX_PAUSE; ++i)
        assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(drvNATFilterReads(&n, mask) == (SLIRP_POLL_OUT | SLIRP_POLL_ERR));
    n.aPolls[1] = {SLIRP_POLL_ERR | SLIRP_POLL_HUP, SLIRP_POLL_IN | SLIRP_POLL_ERR};
    assert(drvNAT_GetREventsCb(1, &n) == SLIRP_POLL_DEFERRED);
    n.aPolls[1].events = SLIRP_POLL_OUT;
    assert(drvNAT_GetREventsCb(1, &n) == (SLIRP_POLL_ERR | SLIRP_POLL_HUP | SLIRP_POLL_DEFERRED));
    while (n.cPkts > DRVNAT_RX_RESUME)
    {
        assert(!drvNATFilterReads(&n, SLIRP_POLL_IN));
        drvNATRecvWorker(&n, queue.back(), sizeof(frame));
        queue.pop_back();
    }
    assert(pipeBytes == 1 && drvNATFilterReads(&n, mask) == mask);
    drvNATDrainWakeup(&n);
    for (auto *p : queue)
        drvNATRecvWorker(&n, p, sizeof(frame));
    queue.clear();
    assert(!n.cPkts && !n.StatQueuePktDropped && !live);

    synchronous = rxRetry = true;
    down.noSpace = 2;
    unsigned before = down.received;
    assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(!live && down.received == before + 1);
    down.noSpace = 8;
    assert(drvNAT_SendPacketCb(frame, sizeof(frame), &n) == sizeof(frame));
    assert(n.StatQueuePktDropped == 1 && !live && down.received == before + 1);
    synchronous = rxRetry = false;

    PDMNETWORKGSO gsoInfo{40, 1400};
    for (bool large : {false, true})
    {
        std::vector<SG *> held;
        unsigned const limit = large ? DRVNAT_TX_BYTES / 65536 : DRVNAT_TX_PACKETS;
        assert(!drvNATNetworkUp_BeginXmit(&n, true));
        for (unsigned i = 0; i < limit; ++i)
        {
            SG *p;
            assert(!drvNATNetworkUp_AllocBuf(&n, large ? 65535 : 64, large ? &gsoInfo : nullptr, &p));
            held.push_back(p);
        }
        SG *p = nullptr;
        assert(drvNATNetworkUp_AllocBuf(&n, 64, nullptr, &p) == VERR_TRY_AGAIN && !p);
        assert(n.fTxNotifyOnEnd && !n.fTxBlocked && !pipeBytes);
        if (!large)
            for (auto *sgBuf : held)
                sgBuf->aSegs[0].cbSeg = 64; /* E1000 shortens the segment. */
        drvNATNetworkUp_EndXmit(&n);
        assert(!n.XmitLock && !n.fTxNotifyOnEnd && n.fTxBlocked);
        drvNATDrainWakeup(&n);
        before = down.resumed;
        while (held.size() > limit / 2)
        {
            assert(!drvNATProcessBatch(&n) && down.resumed == before);
            drvNATFreeSgBuf(&n, held.back());
            held.pop_back();
        }
        assert(!drvNATProcessBatch(&n) && down.resumed == before + 1);
        assert(!drvNATProcessBatch(&n) && down.resumed == before + 1);
        assert(!drvNATNetworkUp_BeginXmit(&n, true));
        assert(!drvNATNetworkUp_AllocBuf(&n, 64, nullptr, &p));
        drvNATNetworkUp_EndXmit(&n);
        drvNATFreeSgBuf(&n, p);
        for (auto *sgBuf : held)
            drvNATFreeSgBuf(&n, sgBuf);
        assert(!n.cTxPending && !n.cbTxPending && !live);
    }
    Dev dev;
    cc.pDevIns = &dev;
    virtioNetR3NetworkDown_XmitPending(&cc);
    assert(txSignals == 1 && dev.StatTransmitByNetwork == 1);
    cc.pDevIns = nullptr;
    puts("PASS: RX pause/resume, bounded retry, TX packet/byte limits and single resume");
}

static void testGsoFairness()
{
    NAT n;
    Thread t;
    n.pSlirpThread = &t;
    PDMNETWORKGSO g{54, 1460};
    auto prepare = [&](unsigned frames, unsigned mss) {
        g.cbMaxSeg = mss;
        t.enmState = PDMTHREADSTATE_RUNNING;
        requests.clear();
        wire.clear();
        sendCount = 0;
        assert(!drvNATNetworkUp_BeginXmit(&n, true));
        for (unsigned i = 0; i < frames; ++i)
        {
            SG *p = nullptr;
            assert(!drvNATNetworkUp_AllocBuf(&n, 65535, &g, &p));
            p->cbUsed = 65535;
            memset(p->aSegs[0].pvSeg, int(i), p->cbUsed);
            requests.push_back(p);
        }
        drvNATNetworkUp_EndXmit(&n);
        appendFrame(&n, 64);
    };
    auto verify = [&](unsigned frames, unsigned segs) {
        assert(!n.cTxPending && !n.cbTxPending && !live && !n.iTxNextSeg && !n.pTxContinuation);
        assert(sendCount == frames + 1 && wire.size() == frames * segs + 1);
        for (unsigned i = 0; i < frames * segs; ++i)
            assert(wire[i] == (i / segs) * 256 + i % segs);
        assert(wire.back() == frames * 256);
    };
    /* The small frame must reach the wire with at most one intervening
     * socket scan (previously two), still after all 135 TCP segments. */
    prepare(3, 1460);
    assert(drvNATProcessBatch(&n) && wire.size() == 96 && n.iTxNextSeg == 6);
    assert(n.cTxPending == 2 && n.cbTxPending == 65536 + 64);
    assert(!drvNATProcessBatch(&n) && n.StatTxGsoYields == 1);
    verify(3, 45);
    prepare(2, 1460);
    assert(drvNATProcessBatch(&n) && wire.size() == 91);
    verify(2, 45);
    assert(!drvNATProcessBatch(&n));

    prepare(1, 1460);
    nsPerSegment = 350000;
    assert(drvNATProcessBatch(&n) && wire.size() == 3 && n.iTxNextSeg == 3);
    nsPerSegment = 0;
    assert(!drvNATProcessBatch(&n));
    verify(1, 45);
    prepare(1, 512);
    nsPerSegment = 125000;
    assert(drvNATProcessBatch(&n) && wire.size() == 8 && n.StatTxTimeYields == 2);
    nsPerSegment = 0;
    pollMs.clear();
    stopAt = 1;
    assert(!drvNATAsyncIoThread(&n, &t)); /* suspend during continuation */
    verify(1, 128);

    prepare(3, 8192);
    assert(drvNATProcessBatch(&n) && wire.size() == 16 && n.cbTxBatch >= DRVNAT_TX_BATCH_BYTES);
    assert(!drvNATProcessBatch(&n));
    verify(3, 8);
    PDMNETWORKGSO udp{42, 8, 34, PDMNETWORKGSOTYPE_IPV4_UDP};
    SG *p = nullptr;
    assert(!drvNATNetworkUp_BeginXmit(&n, true));
    assert(!drvNATNetworkUp_AllocBuf(&n, 58, &udp, &p));
    drvNATNetworkUp_EndXmit(&n);
    p->cbUsed = 58;
    memset(p->aSegs[0].pvSeg, 0, 58);
    wire.clear();
    wireSizes.clear();
    requests = {p};
    sendCount = 0;
    nsPerSegment = DRVNAT_TX_BATCH_NS;
    assert(drvNATProcessBatch(&n) && n.iTxNextSeg == 1);
    nsPerSegment = 0;
    assert(!drvNATProcessBatch(&n));
    assert((wireSizes == std::vector<int>{42, 42, 42}));
    assert((wire == std::vector<unsigned>{0, 1, 2}) && !live && !n.cTxPending && !n.cbTxPending);
    puts("PASS: GSO 96/40, small TX latency, FIFO, deadline, suspend and header-only UFO");
}

static void testRxBytes()
{
    NAT n;
    Thread producer;
    n.pSlirpThread = &producer;
    synchronous = false;
    std::vector<uint8_t> buf(DRVNAT_MAX_RX_FRAME);
    auto post = [&](unsigned size) { return drvNAT_SendPacketCb(buf.data(), size, &n); };
    auto pop = [&](unsigned size) {
        drvNATRecvWorker(&n, queue.back(), size);
        queue.pop_back();
    };
    unsigned const signalsBefore = wakes;
    failSignal = true;
    for (unsigned i = 0; i < 12; ++i)
        assert(post(65536) == 65536);
    assert(wakes == signalsBefore + 2 && !failSignal);
    assert(n.cPkts == 12 && n.cbRxPending == DRVNAT_MAX_RX_BYTES && n.StatNATRecvWakeups == 1);
    assert(!post(64) && n.StatRxByteLimit == 1 && n.cPkts == 12 && n.cbRxPending == DRVNAT_MAX_RX_BYTES);
    assert(!drvNATFilterReads(&n, SLIRP_POLL_IN));
    while (queue.size() > 6)
    {
        assert(!pipeBytes);
        pop(65536);
    }
    assert(pipeBytes == 1 && drvNATFilterReads(&n, SLIRP_POLL_IN));
    drvNATDrainWakeup(&n);
    while (!queue.empty())
        pop(65536);
    for (unsigned i = 0; i < 383; ++i)
        assert(post(1514) == 1514);
    assert(drvNATFilterReads(&n, SLIRP_POLL_IN));
    assert(post(1514) == 1514 && !drvNATFilterReads(&n, SLIRP_POLL_IN));
    assert(n.StatRxPauses == 2);
    while (queue.size() > 256)
        pop(1514);
    assert(n.cbRxPending == 256 * 1514 && pipeBytes == 1 && drvNATFilterReads(&n, SLIRP_POLL_IN));
    drvNATDrainWakeup(&n);
    while (!queue.empty())
        pop(1514);
    assert(!live && !n.cPkts && !n.cbRxPending && n.StatQueuePktDropped == 1);
    for (unsigned i = 0; i < 3; ++i)
        assert(post(65536) == 65536);
    assert(drvNATFilterReads(&n, SLIRP_POLL_IN));
    while (!queue.empty())
        pop(65536);
    assert(!pipeBytes && !live && !n.cbRxPending);
    failQueue = true;
    assert(!post(65536) && !n.cPkts && !n.cbRxPending && !live);
    failQueue = false;
    std::vector<std::thread> writers;
    for (unsigned i = 0; i < 4; ++i)
        writers.emplace_back([&] {
            for (unsigned j = 0; j < 8; ++j)
                post(65536);
        });
    for (auto &thread : writers)
        thread.join();
    assert(queue.size() == 12 && n.cPkts == 12 && n.cbRxPending == DRVNAT_MAX_RX_BYTES);
    assert(n.StatRxByteLimit == 21 && n.fRxWakePending);
    while (!queue.empty())
        pop(65536);
    assert(pipeBytes == 1);
    drvNATDrainWakeup(&n);
    Thread receiver;
    injectRx = true;
    assert(!drvNATRecv(&n, &receiver) && !injectRx && queue.size() == 1);
    pop(sizeof(frame));
    assert(!live && !n.cPkts && !n.cbRxPending && !pipeBytes);
    puts("PASS: concurrent RX byte cap, rearm, unaligned resume (1514 B: pause 384, resume 256)");
}

/* Exercise libslirp's real fill and dispatch with the production NAT poll
 * callbacks. Only host socket I/O and the clock are synthetic here. */
#undef slirp_pollfds_fill_socket
#undef slirp_pollfds_poll
namespace mixed {
#define VBOX
#define MIN(a,b) ((a) < (b) ? (a) : (b))
#define SCALE_MS 1000000
#define TF_DELACK 1
#define SS_NOFDREF 1
#define SS_ISFCONNECTING 2
#define SS_FACCEPTCONN 4
#define SS_ISFCONNECTED 8
#define CONN_CANFSEND(so) ((so)->so_state == SS_ISFCONNECTED)
#define CONN_CANFRCV(so) CONN_CANFSEND(so)
#define have_valid_socket(fd) ((fd) >= 0)
#define not_valid_socket(fd) ((fd) < 0)
#define IPPROTO_IPV6 41
#define IPPROTO_ICMPV6 58
#define tcp_fasttimo(...) abort()
#define ip_slowtimo(...) abort()
#define tcp_slowtimo(...) abort()
#define udp_detach(...) abort()
#define icmp_detach(...) abort()
#define tcp_connect(...) abort()
#define slirp_connect_complete(...) false
#define tcp_input(...) abort()
#define tcp_output(...) ((void)0)
#define if_start(...) ((void)0)
#define icmp6_receive(...) abort()
#define icmp_receive(...) abort()
#define sorecvoob(so) (abort(), -1)
using SlirpAddPollSocketCb = decltype(&drvNAT_AddPollCb);
using SlirpGetREventsCb = decltype(&drvNAT_GetREventsCb);
static uint32_t curtime, clockMs;
struct Callbacks { uint64_t clock_get_ns(void *) { return uint64_t(clockMs) * SCALE_MS; } };
struct socket
{
    socket *so_next = this;
    int s = -1, pollfds_idx = -1, so_type = 0, so_state = SS_ISFCONNECTED;
    unsigned so_queued = 0, so_expire = 0, poll_hup_since = 0;
    bool poll_hup_wait = false, poll_hup_paused = false;
    struct Buffer { unsigned sb_cc = 0, sb_datalen = 128; } so_snd, so_rcv;
    struct Tcp { int t_flags = 0; } tcp, *so_tcpcb = &tcp;
};
struct Slirp
{
    Callbacks callbacks, *cb = &callbacks;
    void *opaque = nullptr;
    uint32_t time_fasttimo = 0, last_slowtimo = 0;
    bool do_slowtimo = false;
    socket tcb, udb, icmp, *poll_resume = nullptr;
    unsigned poll_resume_group = 0;
    struct Ipq { struct Link { Link *next = this; } ip_link; } ipq;
};
struct iovec { size_t iov_len; };
static NAT *active;
static std::vector<int> reads;
static unsigned writesDone;
static int sowrite(socket *) { ++writesDone; return 1; }
static int soread(socket *);
#define sorecvfrom(so) soread(so)
#include "poll.inc"
static int soread(socket *so)
{
    reads.push_back(so->s);
    iovec buf{128 * 1024};
    assert(slirp_limit_tcp_read(&buf, 1, buf.iov_len, 1460) == 1);
    unsigned packets = so->s < 6 ? unsigned(buf.iov_len / 1460) : 1;
    active->cPkts += packets;
    active->cbRxPending += packets * 1514;
    return 1;
}

static void run(bool udpFirst)
{
    NAT n;
    Thread thread;
    n.pSlirpThread = &thread;
    active = &n;
    Slirp sl;
    socket flows[8];
    for (int i = 0; i < 8; ++i)
        flows[i].s = i;
    int const tcpCount = udpFirst ? 6 : 7;
    sl.tcb.so_next = flows;
    for (int i = 0; i < tcpCount; ++i)
        flows[i].so_next = i + 1 < tcpCount ? &flows[i + 1] : &sl.tcb;
    sl.udb.so_next = &flows[tcpCount];
    if (udpFirst)
        flows[6].so_next = &flows[7];
    flows[7].so_next = &sl.udb;
    auto fill = [&]() {
        uint32_t ms = 1000;
        drvNATBeginPoll(&n);
        slirp_pollfds_fill_socket(&sl, &ms, drvNAT_AddPollCb, &n);
        return ms;
    };
    auto dispatch = [&]() {
        reads.clear();
        for (unsigned i = 1; i < n.cSockets; ++i)
            n.aPolls[i].revents = SLIRP_POLL_IN;
        slirp_pollfds_poll(&sl, 0, drvNAT_GetREventsCb, &n);
    };
    clockMs = 10;
    n.cPkts = 256;
    n.cbRxPending = 256 * 1514;
    fill();
    dispatch();
    assert((reads == std::vector<int>{0,1,2,3,4,5}));
    assert(n.cPkts == 388 && n.fRxThrottled && sl.poll_resume == &flows[6]);
    fill();
    assert(n.cSockets == 1);
    dispatch();
    assert(reads.empty() && sl.poll_resume == &flows[6]);
    /* A write-only HUP during a pause must not steal the pending turn
     * from the unregistered read-only socket. */
    flows[0].so_rcv.sb_cc = 1;
    fill();
    assert(n.cSockets == 2 && flows[0].pollfds_idx == 1);
    n.aPolls[1].revents = SLIRP_POLL_HUP;
    slirp_pollfds_poll(&sl, 0, drvNAT_GetREventsCb, &n);
    assert(reads.empty() && flows[0].poll_hup_wait && sl.poll_resume == &flows[6]);
    clockMs += 8;
    std::thread consumer([&] {
        while (n.cPkts > 256)
            drvNATReleaseRx(&n, 1514);
    });
    consumer.join();
    assert(pipeBytes == 1);
    drvNATDrainWakeup(&n);
    fill();
    dispatch();
    /* Both small replies must be first on the first eligible poll even
     * when all six bulk flows became ready again. No duplicate on wrap. */
    assert((reads == std::vector<int>{6,7,0,1,2,3,4,5}));
    assert(!sl.poll_resume);
    if (pipeBytes)
        drvNATDrainWakeup(&n);

    /* With an outstanding write, HUP can arrive on a full socket even
     * though no read was requested. A guest ACK cancels the retry. */
    n.cPkts = n.cbRxPending = 0;
    n.fRxThrottled = false;
    flows[0].so_snd.sb_cc = 128;
    flows[0].so_rcv.sb_cc = 1;
    fill();
    int idx = flows[0].pollfds_idx;
    assert(idx > 0 && !(n.aPolls[idx].events & SLIRP_POLL_IN));
    n.aPolls[idx].revents = SLIRP_POLL_HUP;
    reads.clear();
    slirp_pollfds_poll(&sl, 0, drvNAT_GetREventsCb, &n);
    assert(reads.empty() && flows[0].poll_hup_wait);
    assert(fill() == 8 && flows[0].pollfds_idx == -1);
    clockMs += 7;
    assert(fill() == 1 && flows[0].pollfds_idx == -1);
    if (udpFirst)
        flows[0].so_snd.sb_cc = 0;
    else
        ++clockMs;
    fill();
    idx = flows[0].pollfds_idx;
    assert(idx > 0 && !flows[0].poll_hup_wait);
    n.aPolls[idx].revents = SLIRP_POLL_OUT | (udpFirst ? SLIRP_POLL_HUP : 0);
    unsigned before = writesDone;
    slirp_pollfds_poll(&sl, 0, drvNAT_GetREventsCb, &n);
    assert(writesDone == before + 1 && reads.size() == unsigned(udpFirst));

    /* A duplex socket can report HUP while the global queue is paused.
     * Reads must stop even with room in the local socket. Writes progress. */
    flows[0].so_snd.sb_cc = 0;
    n.cPkts = DRVNAT_RX_PAUSE;
    reads.clear();
    for (int pass = 0; pass < 2; ++pass)
    {
        fill();
        idx = flows[0].pollfds_idx;
        assert(idx > 0 && (n.aPolls[idx].events & SLIRP_POLL_OUT));
        assert(!(n.aPolls[idx].events & (SLIRP_POLL_IN | SLIRP_POLL_PRI)));
        n.aPolls[idx].revents = SLIRP_POLL_HUP | (pass ? SLIRP_POLL_OUT : 0);
        slirp_pollfds_poll(&sl, 0, drvNAT_GetREventsCb, &n);
        assert(reads.empty() && writesDone == before + 1 + pass);
        assert(fill() == 8 && flows[0].pollfds_idx == -1);
        clockMs += 8;
    }
    n.cPkts = 0;
    fill();
    idx = flows[0].pollfds_idx;
    assert(idx > 0);
    n.aPolls[idx].revents = SLIRP_POLL_HUP;
    slirp_pollfds_poll(&sl, 0, drvNAT_GetREventsCb, &n);
    assert(reads.size() == 1 && !sl.poll_resume);
}
} /* namespace mixed */

static void testMixedPoll()
{
    for (bool bytes : {false, true})
    {
        NAT n;
        Thread thread;
        n.pSlirpThread = &thread;
        n.cSockets = 1;
        n.cPkts = bytes ? 7 : 257;
        unsigned size = bytes ? 60000 : 64;
        n.cbRxPending = n.cPkts * size;
        n.fRxThrottled = true;
        drvNATBeginPoll(&n);
        assert(drvNAT_AddPollCb(10, SLIRP_POLL_IN, &n) == -1);
        /* Force NATRX to stop exactly between decrement and notification.
         * No later socket may jump ahead of the one already skipped. */
        phase = 0;
        pauseOnDec = &n.cPkts;
        std::thread consumer([&] { drvNATReleaseRx(&n, size); });
        while (phase.load() != 1)
            std::this_thread::yield();
        assert(drvNAT_AddPollCb(11, SLIRP_POLL_IN, &n) == -1);
        assert(drvNAT_AddPollCb(12, SLIRP_POLL_IN | SLIRP_POLL_OUT, &n) == 1);
        assert(n.aPolls[1].events == SLIRP_POLL_OUT);
        assert(drvNATFilterReads(&n, SLIRP_POLL_IN) && !n.fRxThrottled);
        phase = 2;
        consumer.join();
        pauseOnDec = nullptr;
        assert(pipeBytes == 1);
        drvNATDrainWakeup(&n);
        drvNATBeginPoll(&n);
        assert(drvNAT_AddPollCb(10, SLIRP_POLL_IN, &n) == 1);
    }
    mixed::run(false);
    mixed::run(true);
    puts("PASS: concurrent rearm, TCP/UDP latency <= 1 eligible poll, bounded HUP retry");
}

namespace legacy {
enum VMSTATE { VMSTATE_RUNNING, VMSTATE_RUNNING_LS, STOPPED };
enum Action { EXPIRE, REFILL, STOP, FAIL, SPURIOUS_WAIT };
struct Card {
    bool fMaybeOutOfSpace = false, ready = false;
    int hEventMoreRxDescAvail = 1, hEventOutOfRxSpace = 2, CritSect = 0;
    VMSTATE state = VMSTATE_RUNNING;
    Action action = EXPIRE;
    std::vector<unsigned> delays;
};
struct Adapter { Card *pShared, *pDevInsR3, *pDevIns; };
using PPDMINETWORKDOWN = Adapter *;
using PPDMDEVINS = Card *;
using E1KSTATECC = Adapter;
using PCNETSTATECC = Adapter;
using PE1KSTATECC = Adapter *;
using PPCNETSTATECC = Adapter *;
using PE1KSTATE = Card *;
using PPCNETSTATE = Card *;
#define E1kLogRel(...)
#define E1kLog(...)
#define LogFlow(...)
#define PDMDevHlpCritSectEnter(...) 0
#define PDM_CRITSECT_RELEASE_ASSERT_RC_DEV(d,c,r) assert((r) == 0)
#define PDMDevHlpCritSectLeave(...)
#define pcnetPollTimerStart(...)
static VMSTATE PDMDevHlpVMState(Card *d) { return d->state; }
static int e1kR3CanReceive(Card *, Card *d) { return d->ready ? 0 : VERR_NET_NO_BUFFER_SPACE; }
static int pcnetR3CanReceive(Card *d, Card *s) { return e1kR3CanReceive(d, s); }
static int PDMDevHlpSUPSemEventWaitNoResume(Card *d, int, unsigned ms)
{
    assert(d->fMaybeOutOfSpace && ms && d->delays.size() < 4);
    d->delays.push_back(ms);
    if (d->action == FAIL)
        return VERR_INVALID_STATE;
    if (d->action == STOP)
        d->state = STOPPED;
    if (d->action == SPURIOUS_WAIT && d->delays.size() < 3) {
        nowMs += 7;
        return d->delays.size() == 1 ? VINF_SUCCESS : VERR_INTERRUPTED;
    }
    if (d->action == REFILL)
        d->ready = true;
    nowMs += ms == RT_INDEFINITE_WAIT ? 1 : ms;
    return VERR_TIMEOUT;
}
#include "legacy-waits.inc"
static void check()
{
    for (auto wait : {e1kR3NetworkDown_WaitReceiveAvail, pcnetR3NetworkDown_WaitReceiveAvail}) {
        Card card;
        Adapter adapter{&card, &card, &card};
        auto run = [&](unsigned ms, Action action) {
            card = Card{};
            card.action = action;
            int rc = wait(&adapter, ms);
            assert(!card.fMaybeOutOfSpace);
            return rc;
        };
        assert(run(0, EXPIRE) == VERR_NET_NO_BUFFER_SPACE && card.delays.empty());
        uint64_t const start = UINT32_MAX - 20U;
        nowMs = start;
        assert(run(32, SPURIOUS_WAIT) == VERR_TIMEOUT && nowMs == start + 32);
        assert((card.delays == std::vector<unsigned>{32, 25, 18}));
        assert(run(32, EXPIRE) == VERR_TIMEOUT && card.delays.size() == 1);
        assert(run(32, REFILL) == VINF_SUCCESS);
        assert(run(RT_INDEFINITE_WAIT, REFILL) == VINF_SUCCESS);
        assert(run(32, FAIL) == VERR_INVALID_STATE);
        assert(run(32, STOP) == VERR_INTERRUPTED);
    }
    puts("PASS: E1000 and PCnet finite waits, interrupted waits, refill at deadline and shutdown");
}
}

void testNatIo();

int main()
{
    testTx();
    testRx();
    testRxWait();
    legacy::check();
    testNatPoll();
    testNatWait();
    testPressure();
    testRxRecovery();
    testStalledRxPressure();
    testGsoFairness();
    testRxBytes();
    testNatIo();
    testMixedPoll();
}
