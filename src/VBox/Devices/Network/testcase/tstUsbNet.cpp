// SPDX-License-Identifier: GPL-3.0-only
// Minimal synchronous PDM, clock and vmnet fakes for tstUsbNet.py.
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <cstdio>
#include <initializer_list>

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
static void RTCritSectEnter(int *p) { assert(++*p == 1); }
static void RTCritSectLeave(int *p) { assert(--*p == 0); }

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
    int pfnBeginXmit(Backend *, bool) { ++begins; return fail == 1 ? -1 : 0; }
    void pfnEndXmit(Backend *) { ++ends; }
    int pfnAllocBuf(Backend *, size_t, void *, Sg **out) { *out = &buf; return fail == 2 ? -1 : 0; }
    int pfnSendBuf(Backend *, Sg *, bool) { ++sends; return fail == 3 ? -1 : 0; }
};
struct Device
{
    struct { Backend *pINetwork; } Lun0;
    Ep aEps[4];
    Urb *ToHostQueue;
    int CritSect, hEvtToHostQueue;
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
static int usbNetCompleteStall(Device *, Ep *ep, Urb *, const char *) { assert(ep); ep->fHalted = true; return -1; }
static int usbNetCompleteOk(Device *, Urb *, size_t) { return 0; }
static void usbNetLinkDone(Device *, Urb *) {}
static int waits;
static int RTSemEventWait(int, unsigned ms)
{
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

int main()
{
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
        assert(!d.aEps[2].fHalted && !d.aEps[1].fHalted);
    }
    assert(backend.begins == 4 && backend.ends == 3 && backend.sends == 2);
    assert(d.StatTxDropped == 3 && d.StatTransmitBytes == 60);
    auto ndp = reinterpret_cast<PUSBNCMNDP16>(u.pbData + sizeof(USBNCMNTH16));
    ndp->DataGram0.wDatagramLength = 100;
    assert(usbNetHandleBulkHostToDev(&d, &d.aEps[2], &u) < 0);
    assert(backend.ends == 4 && d.aEps[2].fHalted && !d.aEps[1].fHalted);

    assert(usbNetNetworkDown_WaitReceiveAvail(&d, 0) == VERR_NET_NO_BUFFER_SPACE && !waits);
    assert(usbNetNetworkDown_WaitReceiveAvail(&d, 5) == VERR_TIMEOUT && waits == 2);
    assert(!d.fHaveToHostQueueWaiter && !d.CritSect && d.StatRxWaitNs == 5 * RT_NS_1MS);
    waits = 0;
    assert(usbNetNetworkDown_WaitReceiveAvail(&d, RT_INDEFINITE_WAIT) == VERR_INTERRUPTED);
    d.fSuspended = true;
    assert(usbNetNetworkDown_WaitReceiveAvail(&d, 0) == VERR_INTERRUPTED);

    d.fSuspended = false;
    Driver drv{&d, 0, VMNETSTATE_RUNNING};
    available = 36;
    drvVMNetReceiveBatch(&drv, 1518, 100);
    assert(d.received == 32 && available == 4);
    d.busy = 1;
    drvVMNetReceiveBatch(&drv, 1518, 4);
    assert(d.received == 33 && drv.StatRxWaitNs == RT_NS_1MS);
    d.busy = 2;
    drvVMNetReceiveBatch(&drv, 1518, 3);
    assert(d.received == 33 && drv.StatRxDropped == 1);
    drvVMNetReceiveBatch(&drv, 1518, 5);
    assert(d.received == 35 && !available);
    drv.enmState = 0;
    available = 1;
    drvVMNetReceiveBatch(&drv, 1518, 0);
    assert(d.received == 35 && drv.StatRxDropped == 2);
    puts("USB NCM TX/RX, wait deadlines and vmnet burst checks passed");
}
