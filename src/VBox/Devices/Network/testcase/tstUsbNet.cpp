// SPDX-License-Identifier: GPL-3.0-only
// Minimal PDM, clock and vmnet fakes for tstUsbNet.py.
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <cstdio>
#include <initializer_list>
#include <cstddef>
#include <thread>
#include <mutex>
#include <condition_variable>

#define RT_UOFFSETOF offsetof
#define RT_ELEMENTS(a) (sizeof(a) / sizeof((a)[0]))
#define RT_NOREF(...) ((void)0)
#define PDMINS_2_DATA(p,t) (p)
using TMTIMERHANDLE = unsigned;
using PPDMUSBINS = struct Device *;
using PPDMINETWORKUP = struct Backend *;
constexpr int VERR_TRY_AGAIN = -4, VERR_NO_MEMORY = -5;
static void *RTMemDup(const void *p, size_t n) { return memcpy(malloc(n), p, n); }
static unsigned armed;
static int PDMUsbHlpTimerSetMillies(Device *, unsigned, unsigned ms) { armed = ms; return 0; }
#include "tx-type.inc"
struct USBCDCNOTIFICICATION { int bmRequestType, bNotificationCode, wValue, wIndex, wLength; };
struct USBCDCNOTIFICICATIONSPEEDCHG { USBCDCNOTIFICICATION Hdr; unsigned DLBitRate, ULBitRate; };
constexpr int USB_CDC_NOTIFICATION_CODE_CONNECTION_SPEED_CHANGE = 0, USB_CDC_NOTIFICATION_CODE_NETWORK_CONNECTION = 1;
#define usbNetCompleteNotificationOk(...) ((void)0)
#define usbNetQueueAddTail(...) ((void)0)

#define DECLCALLBACK(t) t
#define RT_FROM_MEMBER(p,t,m) (p)
#define RT_SUCCESS(rc) ((rc) >= 0)
#define RT_FAILURE(rc) ((rc) < 0)
#define RT_UNLIKELY(x) (x)
#define RT_MIN(a,b) ((a) < (b) ? (a) : (b))
#define RT_MAX(a,b) ((a) > (b) ? (a) : (b))
#define AssertCompileSize(t,s) static_assert(sizeof(t) == s)
#define STAM_REL_COUNTER_INC(p) (++*(p))
#define STAM_REL_COUNTER_ADD(p,n) (*(p) += (n))
#define LogFlowFunc(x)
#define Log(x)
#define LogFunc(x)
#define Log2Func(x)
#define usbNetPacketDump(...)
#define RTMemAlloc malloc
#define RTMemFree free
using RTMSINTERVAL = uint32_t;
constexpr int VINF_SUCCESS = 0, VERR_TIMEOUT = -1, VERR_INTERRUPTED = -2, VERR_NET_NO_BUFFER_SPACE = -3;
constexpr unsigned RT_INDEFINITE_WAIT = UINT32_MAX, RT_NS_1MS = 1000000;
constexpr int VUSBSTATUS_DATA_OVERRUN = 1, VMNETSTATE_RUNNING = 1, VMNET_SUCCESS = 0;
static uint64_t now;
static uint64_t RTTimeNanoTS() { return now; }
static void RTThreadSleep(unsigned ms) { now += ms * RT_NS_1MS; }
static uint64_t RTTimeMilliTS() { return now / RT_NS_1MS; }
static void RTCritSectEnter(std::mutex *p) { p->lock(); }
static void RTCritSectLeave(std::mutex *p) { p->unlock(); }
static int RTCritSectTryEnter(std::mutex *p) { return p->try_lock() ? 0 : -1; }

struct Urb { uint32_t cbData; uint8_t pbData[128]; int enmStatus; };
using PVUSBURB = Urb *;
struct Ep { bool fHalted; };
using PUSBNETEP = Ep *;
struct Sg { struct { uint8_t pvSeg[128]; } aSegs[1]; unsigned cbUsed; };
using PPDMSCATTERGATHER = Sg *;
struct Backend
{
    int fail, begins, ends, sends;
    Sg buf;
    uint8_t delivered[128];
    int accepted;
    int pfnBeginXmit(Backend *, bool) { ++begins; return fail == 4 ? VERR_TRY_AGAIN : fail == 1 ? -1 : 0; }
    void pfnEndXmit(Backend *) { ++ends; }
    int pfnAllocBuf(Backend *, size_t, void *, Sg **out)
    {
        if (fail == 5 || (fail == 7 && accepted == 1))
            return VERR_TRY_AGAIN;
        *out = &buf;
        return fail == 2 ? -1 : 0;
    }
    int pfnSendBuf(Backend *, Sg *, bool)
    {
        ++sends;
        if (fail == 6) return VERR_NET_NO_BUFFER_SPACE;
        if (fail == 3) return -1;
        delivered[accepted++] = buf.aSegs[0].pvSeg[0];
        return fail == 8 ? VERR_TRY_AGAIN : 0;
    }
};
struct Device
{
    struct { Backend *pINetwork; } Lun0;
    Ep aEps[4];
    Urb *ToHostQueue;
    std::mutex CritSect;
    int hEvtToHostQueue;
    Device *pUsbIns;
    unsigned iTx, cTx, hTimerTx;
    USBNETTX aTx[32];
    bool fTxNotified, fInitialSpeedChangeSent, fInitialLinkStatusSent, fLinkUp;
    bool fSuspended, fHaveToHostQueueWaiter;
    uint16_t idSequence;
    uint64_t StatTxDropped, StatRxDropped, StatRxWaitNs, StatReceiveBytes, StatTransmitBytes;
    int busy, received;
    int pfnWaitReceiveAvail(Device *, unsigned ms) { assert(!ms); return busy-- > 0 ? VERR_NET_NO_BUFFER_SPACE : 0; }
    int pfnReceive(Device *, void *, size_t) { ++received; return 0; }
};
using PUSBNET = Device *;
using PPDMINETWORKDOWN = Device *;
static bool usbNetQueueIsEmpty(Urb **q) { return !*q; }
static Urb *usbNetQueueRemoveHead(Urb **q) { Urb *u = *q; *q = nullptr; return u; }
constexpr int VUSBSTATUS_STALL = 2, VUSBSTATUS_OK = 3;
static void usbNetLinkDone(Device *, Urb *) {}
static int waits;
static std::mutex eventLock;
static std::condition_variable event;
static bool sleeping, signalled;
static void RTSemEventSignal(int)
{
    std::lock_guard<std::mutex> guard(eventLock);
    signalled = true;
    event.notify_all();
}
static int RTSemEventWait(int handle, unsigned ms)
{
    if (handle)
    {
        std::unique_lock<std::mutex> guard(eventLock);
        sleeping = true;
        event.notify_all();
        event.wait(guard, [] { return signalled; });
        signalled = false;
        return 0;
    }
    assert(++waits <= 2);
    if (ms == RT_INDEFINITE_WAIT)
        return VERR_INTERRUPTED;
    assert(ms == (waits == 1 ? 5U : 3U));
    RTThreadSleep(ms == 5 ? 2 : ms);
    return waits == 1 ? 0 : VERR_TIMEOUT;
}
struct Driver { Device *pIAboveNet; int Interface, enmState; uint64_t StatRxDropped, StatRxWaitNs; };
using PDRVVMNET = Driver *;
using vmnet_return_t = int;
struct iovec { void *iov_base; size_t iov_len; };
struct vmpktdesc { iovec *vm_pkt_iov; unsigned vm_pkt_iovcnt, vm_flags; size_t vm_pkt_size; };
static int available;
static int vmnet_read(int, vmpktdesc *, int *count)
{
    assert(*count == 1);
    if (!available) *count = 0;
    else --available;
    return VMNET_SUCCESS;
}

#include "callbacks.inc"

static void testNetwork()
{
    now = armed = waits = 0;
    sleeping = signalled = false;
    Backend backend{};
    Device d{};
    d.Lun0.pINetwork = &backend;
    Urb u{};
    u.cbData = sizeof(u.pbData);
    const uint8_t frame[60] = {};
    d.ToHostQueue = &u;
    d.aEps[2].fHalted = true;
    usbNetNetworkDown_Receive(&d, frame, sizeof(frame));
    assert(d.StatReceiveBytes == 60 && !d.StatRxDropped);
    d.aEps[2].fHalted = false;
    for (int fail : {1, 2, 3, 0})
    {
        backend.fail = fail;
        assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u));
        assert(u.enmStatus == VUSBSTATUS_OK && !d.aEps[2].fHalted && !d.aEps[1].fHalted);
    }
    assert(backend.begins == 4 && backend.ends == 3 && backend.sends == 2);
    assert(d.StatTxDropped == 3 && d.StatTransmitBytes == 60);
    auto ndp = reinterpret_cast<PUSBNCMNDP16>(u.pbData + sizeof(USBNCMNTH16));
    ndp->DataGram0.wDatagramLength = 100;
    u.enmStatus = 0;
    assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u) && u.enmStatus == VUSBSTATUS_STALL);
    assert(backend.ends == 3 && d.aEps[2].fHalted && !d.aEps[1].fHalted && !d.aEps[3].fHalted);
    d.aEps[2].fHalted = false;
    d.aEps[3].fHalted = true;
    u.enmStatus = 0;
    assert(!usbNetHandleIntrDevToHost(&d, &d.aEps[3], &u) && u.enmStatus == VUSBSTATUS_STALL);
    assert(!d.aEps[1].fHalted && !d.aEps[2].fHalted);

    // Two tables, then a repeated table and a truncated block. Reject
    // the entire invalid transfer before delivering its first frame.
    auto nth = reinterpret_cast<PUSBNCMNTH16>(u.pbData);
    ndp->DataGram0 = {48, 16};
    ndp->wNextNdpIndex = 28;
    auto second = reinterpret_cast<PUSBNCMNDP16>(u.pbData + 28);
    *second = *ndp;
    second->DataGram0 = {64, 16};
    second->wNextNdpIndex = 0;
    u.pbData[48] = 7;
    u.pbData[64] = 9;
    assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u));
    assert(backend.accepted == 3 && backend.delivered[1] == 7 && backend.delivered[2] == 9);
    second->wNextNdpIndex = 12;
    u.enmStatus = 0;
    assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u) && u.enmStatus == VUSBSTATUS_STALL);
    d.aEps[2].fHalted = false;
    second->wNextNdpIndex = 0;
    nth->wBlockLength = 72;
    u.enmStatus = 0;
    assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u) && u.enmStatus == VUSBSTATUS_STALL && backend.accepted == 3);
    nth->wBlockLength = 88;
    d.aEps[2].fHalted = false;

    for (int fail : {4, 5, 6})
    {
        int before = backend.accepted;
        backend.fail = fail;
        assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u));
        assert(d.cTx == 2 && armed == 2);
        u.pbData[48] = 0;
        usbNetNetworkDown_XmitPending(&d);
        assert(armed == 1);
        backend.fail = 0;
        std::thread notify([&] { usbNetNetworkDown_XmitPending(&d); });
        std::thread retry([&] { usbNetTxTimer(&d, 0, &d); });
        notify.join();
        retry.join();
        assert(!d.cTx && backend.accepted == before + 2);
        assert(backend.delivered[before] == 7 && backend.delivered[before + 1] == 9);
        u.pbData[48] = 7;
    }
    // A partial transmit must not queue the first datagram again.
    backend.accepted = 0;
    backend.fail = 7;
    assert(!usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u));
    assert(backend.accepted == 1 && d.cTx == 1 && armed == 2);
    d.CritSect.lock();
    std::thread blocked([&] { usbNetNetworkDown_XmitPending(&d); });
    blocked.join();
    d.CritSect.unlock();
    assert(armed == 2); // Busy device: timer fallback remains armed.
    backend.fail = 0;
    usbNetTxTimer(&d, 0, &d);
    assert(!d.cTx && backend.accepted == 2 && backend.delivered[1] == 9);
    backend.fail = 8;
    usbNetTxSubmit(&d, frame, 60);
    assert(!d.cTx && backend.accepted == 3 && d.StatTxDropped == 4);

    backend.fail = 4;
    for (int i = 0; i < 33; ++i)
        usbNetTxSubmit(&d, frame, 60);
    assert(d.cTx == 32 && d.StatTxDropped == 5);
    RTThreadSleep(50);
    usbNetTxTimer(&d, 0, &d);
    assert(!d.cTx && d.StatTxDropped == 37);

    assert(usbNetNetworkDown_WaitReceiveAvail(&d, 0) == VERR_NET_NO_BUFFER_SPACE && !waits);
    assert(usbNetNetworkDown_WaitReceiveAvail(&d, 5) == VERR_TIMEOUT && waits == 2);
    assert(!d.fHaveToHostQueueWaiter && d.StatRxWaitNs == 5 * RT_NS_1MS);
    waits = 0;
    assert(usbNetNetworkDown_WaitReceiveAvail(&d, RT_INDEFINITE_WAIT) == VERR_INTERRUPTED);
    usbNetTxSubmit(&d, frame, 60);
    d.hEvtToHostQueue = 1;
    std::thread receiver([&] {
        assert(usbNetNetworkDown_WaitReceiveAvail(&d, RT_INDEFINITE_WAIT) == VERR_INTERRUPTED);
    });
    {
        std::unique_lock<std::mutex> guard(eventLock);
        event.wait(guard, [] { return sleeping; });
    }
    usbNetVMSuspend(&d);
    receiver.join();
    assert(!d.fHaveToHostQueueWaiter && !d.cTx && d.StatTxDropped == 38);
    assert(usbNetNetworkDown_WaitReceiveAvail(&d, 0) == VERR_INTERRUPTED);

    d.fSuspended = false;
    Driver drv{&d, 0, VMNETSTATE_RUNNING};
    available = 36;
    drvVMNetReceiveBatch(&drv, 1518, 100);
    assert(d.received == 32 && available == 4);
    d.busy = 3;
    drvVMNetReceiveBatch(&drv, 1518, 1);
    assert(d.received == 33 && drv.StatRxWaitNs == 7 * RT_NS_1MS);
    d.busy = 6;
    drvVMNetReceiveBatch(&drv, 1518, 3);
    assert(d.received == 33 && drv.StatRxDropped == 1);
    assert(drv.StatRxWaitNs == 22 * RT_NS_1MS);
    d.busy = 0;
    drvVMNetReceiveBatch(&drv, 1518, 5);
    assert(d.received == 35 && !available);
    drv.enmState = 0;
    available = 1;
    drvVMNetReceiveBatch(&drv, 1518, 0);
    assert(d.received == 35 && drv.StatRxDropped == 2);
}

int main()
{
    for (int i = 0; i < 100; ++i)
        testNetwork();
    puts("100 passes: USB NCM TX/RX, NDP chains, concurrent retry/suspend and vmnet bursts");
}
