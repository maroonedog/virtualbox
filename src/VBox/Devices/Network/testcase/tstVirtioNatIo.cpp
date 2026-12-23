/* SPDX-License-Identifier: GPL-3.0-only */
/* The Python runner inserts the actual ring, TCP timer and connect routines. */
#include <algorithm>
#include <atomic>
#include <mutex>
#include <thread>
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace {
#define MIN(x,y) ((x) < (y) ? (x) : (y))
#define SCALE_MS 1000000
static uint32_t now;
static uint64_t clockNs(void *) { return uint64_t(now) * SCALE_MS; }
struct Callbacks { decltype(&clockNs) clock_get_ns = clockNs; };
struct Slirp
{
    Callbacks *cb;
    void *opaque;
    uint32_t time_fasttimo, last_slowtimo;
    bool do_slowtimo;
    unsigned tcp_error_logs=0, tcp_eof_logs=0;
    int if_mtu = 1500, if_mru = 1500, if_mtu_v6 = 1500, if_mru_v6 = 1500;
};
struct SocketBuffer { unsigned sb_cc=0; };
struct socket { int s, so_state; Slirp *slirp; int so_ffamily; SocketBuffer so_snd,so_rcv; uint16_t so_lport=0,so_fport=0; };
struct tcpcb { struct socket *t_socket; int t_maxseg, snd_cwnd; };
struct iovec { size_t iov_len; };
struct tcphdr { char data[20]; };
struct tcpiphdr { unsigned ti_flags; };
enum { TCPOPT_EOL=0, TCPOPT_NOP=1, TCPOPT_MAXSEG=2, TCPOLEN_MAXSEG=4, TH_SYN=2 };
#define NTOHS(x) do { uint8_t b[2]; std::memcpy(b,&(x),2); (x)=uint16_t((b[0]<<8)|b[1]); } while(0)
static const char *lastReason;
static int lastError;
static void recordEvent(const char *, const char *reason, unsigned, unsigned, int error){
    lastReason=reason;
    lastError=error;
}
#define ntohs(x) (x)
#define LogRel(x) recordEvent x
struct ip { char data[20]; };
struct ip6 { char data[40]; };
#define VBOX
#define AF_INET 2
#define AF_INET6 10
#define DEBUG_CALL(...)
#define DEBUG_ARG(...)
#define DEBUG_MISC(...)
#define g_assert_not_reached() abort()
#define MAX(x,y) ((x) > (y) ? (x) : (y))
#define TCP_MAXSEG_MAX 32768
#define sbreserve(q,n) ((q)->sb_cc=0)
#define SS_ISFCONNECTING 1
#define SS_NOFDREF 2
#define SS_PERSISTENT_MASK 4
using socklen_t = unsigned;
static int socketError, queryError;
static int query(void *p)
{
    if (queryError) { errno = queryError; return -1; }
    *static_cast<int *>(p) = socketError;
    socketError = 0;
    return 0;
}
#define getsockopt(fd,level,what,p,n) query(p)
#define DECLINLINE(t) static t
#define DECLHIDDEN(t) static t
#define RT_ELEMENTS(a) (sizeof(a) / sizeof((a)[0]))
#define RT_NOREF(a) (void)(a)
#define RT_SUCCESS(x) ((x) >= 0)
#define RT_FAILURE(x) ((x) < 0)
#define RT_LIKELY(x) (x)
#define RT_MIN std::min
#define VINF_SUCCESS 0
#define VERR_INVALID_PARAMETER -1
#define VERR_INVALID_STATE -2
#define VERR_NOT_AVAILABLE -3
#define VERR_BUFFER_OVERFLOW -4
#define VERR_TRY_AGAIN -5
#define AssertReturn(x,err) do { if (!(x)) return err; } while (0)
#define STAM_PROFILE_START(...)
#define STAM_PROFILE_STOP(...)
#define ASMMemoryFence() ((void)0)
#define VIRTQ_SIZE 8
#define VIRTQBUF_MAGIC 42
#define VIRTIO_F_EVENT_IDX 1
#define IS_DRIVER_OK(p) ((p)->ready)
#define FEATURE_ENABLED(f) pThis->merged
struct VIRTQCOMPLETION { uint32_t uHead, cbWritten; };
struct Queue
{
    uint16_t uAvailIdxShadow = 0, uUsedIdxShadow = 0, uQueueSize = VIRTQ_SIZE, actual = 0, uIdx = 0;
    bool uEnable = true, fUsedRingEvent = false;
    uint16_t uMsixVector = 0;
};
struct Core
{
    Queue aVirtqueues[1];
    bool fLegacyDriver = false, ready = true;
    unsigned uDriverFeatures = 0;
    std::atomic<uint8_t> uISR{0};
    uint16_t uIrqMmio = 0, uMsixConfig = 0;
    bool fMsiSupport = false, fGenUpdatePending = false;
    unsigned uConfigGeneration = 0;
};
struct Net { Core Virtio; uint8_t cbPktHdr = 12; bool merged = true; };
struct Header { uint8_t data[10]; uint16_t uNumBuffers; };
struct VIRTQBUF_T { unsigned u32Magic, cRefs, uHeadIdx; size_t cbPhysReturn, cursor; };
using PVIRTQBUF = VIRTQBUF_T *;
using PVIRTIONETPKTHDR = Header *;
using PVIRTQUEUE = Queue *;
using PVIRTIONETVIRTQ = Queue *;
using PVIRTIOCORE = Core *;
using PVIRTIONET = Net *;
using PPDMDEVINS = void *;
using PVIRTIONETCC = void *;
static std::vector<uint8_t> buffers[VIRTQ_SIZE];
static std::vector<VIRTQCOMPLETION> used;
static int failHead = -1;
static std::atomic<unsigned> syncs{0};
#define virtioReadAvailRingIdx(d,c,q) ((q)->actual)
#define virtioReadAvailDescIdx(d,c,q,i) ((i) % VIRTQ_SIZE)
#define virtioReadAvailUsedEvent(...) 0
#define virtioWriteUsedAvailEvent(...) ((void)0)
static VIRTQCOMPLETION slots[VIRTQ_SIZE];
static int failSlot = -1;
static bool failIndex;
static int virtioWriteUsedElem(void *, Core *, Queue *, uint16_t i, uint32_t head, uint32_t len)
{
    if (i == failSlot)
        return VERR_INVALID_STATE;
    slots[i % VIRTQ_SIZE] = {head, len};
    return 0;
}
static int virtioWriteUsedRingIdx(void *, Core *, Queue *q, uint16_t end)
{
    if (failIndex)
        return VERR_INVALID_STATE;
    for (uint16_t i = q->uUsedIdxShadow; i != end; ++i)
        used.push_back(slots[i % VIRTQ_SIZE]);
    return 0;
}
/* The device owns the NIC pin. A second device may keep the combined
 * line high while the OS probes the NIC's read-to-clear register. */
#define VIRTIO_ISR_VIRTQ_INTERRUPT 1
#define VIRTIO_ISR_DEVICE_CONFIG 2
#define VIRTQ_AVAIL_F_NO_INTERRUPT 1
#define VIRTIO_MSI_NO_VECTOR UINT16_MAX
#define PDM_IRQ_LEVEL_HIGH 1
#define PDM_IRQ_LEVEL_LOW 0
#define Assert(x) assert(x)
#define Log6Func(...)
#define LogFunc(...)
#define RT_BOOL(x) (!!(x))
#define ASMAtomicReadU8(p) ((p)->load())
#define ASMAtomicCmpXchgU8(p,v,old) ((p)->compare_exchange_strong(old,v))
#define ASMAtomicXchgU8(p,v) ((p)->exchange(v))
using VBOXSTRICTRC = int;
struct Config {
    uint8_t pbDevSpecificCfg[1]{1}, pbPrevDevSpecificCfg[1]{0};
    uint32_t cbDevSpecificCfg = 1;
    int pfnDevCapRead(void *, uint32_t, void *pv, unsigned) {
        *static_cast<uint8_t *>(pv) = pbDevSpecificCfg[0];
        return VINF_SUCCESS;
    }
};
using PVIRTIOCORECC = Config *;
/* Run the ECAM INTx aggregation code for the actual slot/pin layout.
 * Emulate the PDM bus lock and observe the line at the GIC boundary. */
static std::atomic<bool> sharedLine{false}, blocked{false}, resumePin{false};
static std::mutex pdmLock;
struct PciDevice {
    uint8_t uDevFn;
    struct { struct { int uIrqPinState = 0; } s; } Int{};
};
struct PciBusState { unsigned iBus = 0; };
struct Root {
    PciBusState PciBus;
    struct {
        struct {
            uint32_t auPciIrqLevels[4]{};
            uint32_t auPciIrqNr[4]{3,4,5,6};
        } GenericEcam;
    } u;
};
struct Help {
    void pfnIoApicSetIrq(void *, uint16_t, uint32_t irq, bool level, uint32_t) {
        assert(32 + irq == 35);
        sharedLine = level;
    }
};
struct BusContext { Help *pPciHlp; };
using PDEVPCIROOT = Root *;
using PPDMPCIDEV = PciDevice *;
using PDEVPCIBUS = PciBusState *;
using PDEVPCIBUSCC = BusContext *;
#define PCIBDF_MAKE(b,d) ((b)<<8 | (d))
#define CTX_SUFF(x) x
#define MsiIsEnabled(p) false
#define MsixIsEnabled(p) false
#define MsiNotify(...) assert(false)
#define MsixNotify(...) assert(false)
#define LogFlowFunc(...)
#define Log3Func(...)
#define devpciR3GetByte(p,o) 1
#define ASMAtomicIncU32(p) (++*(p))
#define ASMAtomicDecU32(p) (--*(p))
#define PDM_IRQ_LEVEL_FLIP_FLOP 3
#include "pci.inc"

static Root root;
static PciDevice gpu{0}, net{8 << 3};
static void setPin(PciDevice &dev, int level)
{
    std::lock_guard<std::mutex> guard(pdmLock);
    Help helper;
    BusContext bus{&helper};
    pciGenEcamSetIrqInternal(nullptr, &root, &bus, dev.uDevFn, &dev, 0, level, 0);
    assert(root.u.GenericEcam.auPciIrqLevels[0] ==
           unsigned(gpu.Int.s.uIrqPinState + net.Int.s.uIrqPinState));
    assert(sharedLine == !!(gpu.Int.s.uIrqPinState || net.Int.s.uIrqPinState));
}
static bool mmioLine;
static std::atomic<int> delayLevel{-1};
static uint16_t availFlags;
#define virtioReadAvailRingFlags(d,c,q) availFlags
static void drivePin(int level)
{
    int expected = level;
    if (delayLevel.compare_exchange_strong(expected, -1)) {
        blocked = true;
        while (!resumePin) std::this_thread::yield();
    }
    setPin(net, level);
    if (level) ++syncs;
}
#define PDMDevHlpPCISetIrq(d,v,l) drivePin(l)
#define PDMDevHlpISASetIrq(d,v,l) (mmioLine = (l) != 0)
#define PDMINS_2_DATA(d,t) static_cast<t>(d)
#define virtioCoreVirtqAvailBufCount(d,c,i) virtioCoreVirtqAvailCnt(d,c,&(c)->aVirtqueues[i])
static int virtioCoreR3VirtqAvailBufGet(void *, Core *, uint16_t, uint16_t head, PVIRTQBUF b)
{
    b->uHeadIdx = head;
    b->cbPhysReturn = buffers[head].size();
    b->cursor = 0;
    return 0;
}
static int virtioCoreR3VirtqUsedBufPut(void *, Core *, uint16_t, size_t cb, const void *src, PVIRTQBUF b, size_t enqueue)
{
    assert(!enqueue && b->cursor + cb <= b->cbPhysReturn);
    if ((int)b->uHeadIdx == failHead)
        return VERR_INVALID_STATE;
    memcpy(buffers[b->uHeadIdx].data() + b->cursor, src, cb);
    b->cursor += cb;
    return 0;
}

#include "io.inc"

static void testInterrupts()
{
    Core c;
    Config cfg;
    uint8_t data = 0;
    auto notify = [&]{ virtioCoreNotifyGuestDriver(&c, &c, 0); };
    // Saved ISR and PCI pin are independent, including snapshots from
    // before config reads stopped deasserting the pin. Preserve VGA's vote.
    for (int display : {0, 1})
        for (int pin : {0, 1})
            for (uint8_t status : {0, 1, 2, 3}) {
                setPin(gpu, display);
                setPin(net, pin);
                c.uISR = status;
                virtioCoreR3SyncIsr(&c, &c);
                virtioCoreR3SyncIsr(&c, &c);
                assert(net.Int.s.uIrqPinState == !!status && c.uISR == status);
                assert(readIsr(&c) == status && sharedLine == !!display);
            }
    setPin(gpu, 0);
    c.fMsiSupport = true;
    c.uISR = 1;
    virtioCoreR3SyncIsr(&c, &c);
    assert(!sharedLine && c.uISR == 1);
    c.uIrqMmio = 3;
    virtioCoreR3SyncIsr(&c, &c);
    assert(mmioLine);
    c.uISR = 0;
    virtioCoreR3SyncIsr(&c, &c);
    assert(!mmioLine);
    c.uIrqMmio = 0;
    c.fMsiSupport = false;
    setPin(gpu, 1);
    assert(!readIsr(&c) && sharedLine);
    for (int delayed : {0,1}) {
        blocked = resumePin = false;
        if (!delayed) notify();
        delayLevel = delayed;
        std::thread worker([&] {
            if (delayed) notify();
            else assert(readIsr(&c) == 1);
        });
        while (!blocked) std::this_thread::yield();
        if (delayed) assert(readIsr(&c) == 1);
        else notify();
        resumePin = true;
        worker.join();
        assert(sharedLine);
        setPin(gpu, 0);
        assert(sharedLine == !delayed && c.uISR == !delayed);
        assert(readIsr(&c) == !delayed && !sharedLine);
        setPin(gpu, 1);
    }
    notify();
    assert(!virtioDeviceCfgRead(&c,&c,&cfg,0,&data,1) && data == 1);
    setPin(gpu, 0);
    assert(sharedLine && c.uISR == 1);
    assert(!virtioNudgeGuest(&c,&c,2,0));
    assert(readIsr(&c) == 3 && !sharedLine);
    // Concurrent display completions, RX notifications and guest ISR reads.
    // Each of the three threads has only one writer for its own test state.
    std::atomic<bool> start{false};
    std::thread display([&] {
        while (!start) std::this_thread::yield();
        for (int i=0; i<10000; ++i) { setPin(gpu,1); setPin(gpu,0); }
    });
    std::thread producer([&] {
        while (!start) std::this_thread::yield();
        for (int i=0; i<10000; ++i) notify();
    });
    start = true;
    for (int i=0; i<10000; ++i) assert(readIsr(&c) <= 1);
    display.join();
    producer.join();
    assert(sharedLine == !!c.uISR);
    readIsr(&c);
    assert(!sharedLine);

    availFlags = VIRTQ_AVAIL_F_NO_INTERRUPT;
    notify();
    assert(!sharedLine && !c.uISR);
    availFlags = 0;
    c.uIrqMmio = 3;
    std::thread rx(notify);
    std::thread config([&]{ virtioNudgeGuest(&c, &c, 2, 0); });
    rx.join();
    config.join();
    assert(c.uISR == 3 && mmioLine);
    assert(virtioUpdateIsr(&c,&c,0,2) == 3 && mmioLine && c.uISR == 1);
    assert(virtioUpdateIsr(&c,&c,0,1) == 1 && !mmioLine && !c.uISR);
    puts("PASS: 10000 concurrent VGA/NIC/ISR operations per thread on INTID 35, config, masking and MMIO");
}

static void testPacket()
{
    Net n;
    auto &q = n.Virtio.aVirtqueues[0];
    Header hdr{};
    uint8_t payload[] = {1,2,3,4,5,6,7,8};
    auto deliver = [&] {
        return virtioNetR3CopyRxPktToGuest(&n.Virtio, &n, nullptr, payload, sizeof(payload), &hdr, 12, &q);
    };
    q.uAvailIdxShadow = q.uUsedIdxShadow = UINT16_MAX;
    q.actual = 0;
    buffers[7].resize(14);
    assert(virtioCoreVirtqAvailCnt(nullptr, &n.Virtio, &q) == 1);
    assert(deliver() == VERR_TRY_AGAIN);
    q.actual = 1;
    buffers[0].resize(3);
    assert(deliver() == VERR_TRY_AGAIN);
    q.actual = 2;
    buffers[1].resize(32);
    failHead = 1;
    assert(deliver() == VERR_INVALID_STATE);
    assert(!syncs && used.empty() && q.uAvailIdxShadow == UINT16_MAX && q.uUsedIdxShadow == UINT16_MAX);
    failHead = -1;
    failSlot = 0; /* second used entry after wrap */
    assert(deliver() == VERR_INVALID_STATE);
    failSlot = -1;
    failIndex = true;
    assert(deliver() == VERR_INVALID_STATE);
    assert(!syncs && used.empty() && q.uAvailIdxShadow == UINT16_MAX && q.uUsedIdxShadow == UINT16_MAX);
    failIndex = false;
    assert(!deliver() && syncs == 1 && used.size() == 3);
    assert(q.uAvailIdxShadow == 2 && q.uUsedIdxShadow == 2);
    assert(used[0].uHead == 7 && used[0].cbWritten == 14 && used[1].cbWritten == 3 && used[2].cbWritten == 3);
    assert(buffers[7][10] == 3 && !memcmp(&buffers[7][12], payload, 2));
    assert(!memcmp(buffers[0].data(), payload + 2, 3) && !memcmp(buffers[1].data(), payload + 5, 3));
    assert(sharedLine && readIsr(&n.Virtio) == 1 && !sharedLine);
    n.merged = false;
    q.actual = 3;
    buffers[2].resize(19);
    assert(deliver() == VERR_BUFFER_OVERFLOW && syncs == 1 && q.uAvailIdxShadow == 2);
    buffers[2].resize(20);
    assert(!deliver() && used.size() == 4 && syncs == 2 && buffers[2][10] == 1);
    assert(!memcmp(&buffers[2][12], payload, 8));
    assert(sharedLine && readIsr(&n.Virtio) == 1 && !sharedLine);
    puts("PASS: split RX shortage, write failure, 16-bit wrap, retry, exact fit and single publication");
}
}

void testNatIo()
{
    testPacket();
    testInterrupts();
    Callbacks cb;
    Slirp s{&cb, nullptr, 0, 100, true};
    auto wait = [&](uint32_t t, uint32_t ms = 1000) {
        now = t;
        slirp_update_timeout(&s, &ms);
        return ms;
    };
    assert(wait(100) == 499 && wait(590) == 9 && wait(599) == 0);
    assert(wait(101, 0) == 0 && wait(101, 3) == 3);
    s.time_fasttimo = 598;
    assert(wait(598) == 1 && wait(599) == 0);
    s.last_slowtimo = 598;
    assert(wait(599) == 1 && wait(600) == 0);
    s.time_fasttimo = 0;
    s.last_slowtimo = UINT32_MAX - 2;
    assert(wait(1) == 495);
    struct socket so{1, SS_ISFCONNECTING, &s, AF_INET};
    struct tcpcb tp{&so, 1460, 0};
    assert(tcp_mss(&tp, 1460) == 1460);
    s.if_mtu = 1400;
    assert(tcp_mss(&tp, 1460) == 1360 && tp.t_maxseg == 1360);
    s.if_mru = 1300;
    assert(tcp_mss(&tp, 1460) == 1260 && tcp_mss(&tp, 1200) == 1200);
    so.so_ffamily = AF_INET6;
    assert(tcp_mss(&tp, 1460) == 1440);
    tcpiphdr syn{TH_SYN};
    uint8_t options[]={1,2,4,0x02,0x18,0}; // NOP, MSS=536, EOL
    for(int n=1;n<=4;++n){
        tcp_dooptions(&tp,options,n,&syn);
        assert(tp.t_maxseg==1440); // incomplete header or truncated value
    }
    uint8_t malformed[]={3,1,2,4,0x02,0x18};
    tcp_dooptions(&tp,malformed,sizeof(malformed),&syn);
    assert(tp.t_maxseg==1440);
    tcp_dooptions(&tp,options,sizeof(options),&syn);
    assert(tp.t_maxseg==536);
    iovec spans[2] = {{90 * 1460}, {0}};
    assert(slirp_limit_tcp_read(spans, 1, 90 * 1460, 1460) == 1 && spans[0].iov_len == 22 * 1460);
    spans[0].iov_len = 32768;
    assert(slirp_limit_tcp_read(spans, 1, 32768, 512) == 1 && spans[0].iov_len == 32 * 512);
    spans[0].iov_len = 17;
    spans[1].iov_len = 65536;
    assert(slirp_limit_tcp_read(spans, 2, 65553, 1460) == 2 && spans[1].iov_len == 22 * 1460 - 17);
    spans[1].iov_len = 30;
    assert(slirp_limit_tcp_read(spans, 2, 47, 1460) == 2 && spans[1].iov_len == 30);
    puts("PASS: IPv4/IPv6 MTU, peer MSS and shared TCP reads including wrap (90 -> 22 segments)");
    queryError = EINTR;
    assert(!slirp_connect_complete(&so) && so.so_state == SS_ISFCONNECTING);
    for (int error : {EINPROGRESS, EAGAIN, EALREADY, ENOTCONN})
    {
        queryError = error;
        assert(!slirp_connect_complete(&so) && so.so_state == SS_ISFCONNECTING);
    }
    queryError = 0;
    assert(slirp_connect_complete(&so) && !so.so_state && !s.tcp_error_logs);
    assert(tcp_mss(&tp,0)==1440 && tp.t_maxseg==536); // local SYN-ACK must preserve peer cap
    for (int error : {ECONNREFUSED, ENOTCONN})
    {
        so.so_state = SS_ISFCONNECTING;
        socketError = error;
        assert(slirp_connect_complete(&so) && so.so_state == SS_NOFDREF && !socketError);
        assert(lastError==error && !std::strcmp(lastReason,"connect-completion"));
    }
    so.so_snd.sb_cc=99; so.so_rcv.sb_cc=53; tp.snd_cwnd=4096;
    assert(tcp_mss(&tp,0)==1440 && tp.t_maxseg==536);
    assert(so.so_snd.sb_cc==99 && so.so_rcv.sb_cc==53 && tp.snd_cwnd==4096);
    assert(s.tcp_error_logs==2);
    for(unsigned i=0;i<100;++i) slirp_tcp_event(&so,"host-eof",0,true);
    assert(s.tcp_eof_logs==16 && s.tcp_error_logs==2);
    for(unsigned i=0;i<100;++i) slirp_tcp_event(&so,"host-read",ECONNRESET,false);
    assert(s.tcp_error_logs==64);
    puts("PASS: TCP timer deadlines, rollover, connect retry, completion and refusal");
}
