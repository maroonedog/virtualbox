# SPDX-License-Identifier: GPL-3.0-only
"""Run the production virtio-net and NAT workers against fake PDM I/O."""
import os
import sys
from pathlib import Path
import shutil
import subprocess
import tempfile

here = Path(__file__).resolve().parent
tx = (here.parent / "DevVirtioNet.cpp").read_text(encoding="utf-8")
nat = (here.parent / "DrvNAT.cpp").read_text(encoding="utf-8")


def function(source, signature, prefix="static "):
    start = source.index(prefix + signature)
    start_body = source.index("\n{", start)
    assert ";" not in source[start:start_body], signature
    return source[start:source.index("\n}", start_body) + 2]


parts = [line for line in (tx + "\n" + nat).splitlines()
         if line.startswith(("#define VIRTIONET_MAX_FRAME_SIZE ", "#define DRVNAT_MAX_RX_",
                             "#define DRVNAT_TX_", "#define DRVNAT_RX_", "#define DRVNAT_MAXFRAMESIZE ", "#define IPV4_MAX_MTU "))]
gso = (here.parents[4] / "include/VBox/vmm/pdmnetinline.h").read_text(encoding="utf-8")
parts.extend([
    function(gso, "DECLINLINE(uint8_t) pdmNetSegHdrLen(", ""),
    function(gso, "DECLINLINE(uint32_t) pdmNetSegPayloadLen(", ""),
    function(gso, "DECLINLINE(uint32_t) PDMNetGsoCalcSegmentCount(", ""),
    function(tx, "int virtioNetR3CheckRxBufsAvail("),
    function(tx, "bool virtioNetR3AreRxBufsAvail("),
    function(tx, "DECLCALLBACK(int) virtioNetR3NetworkDown_WaitReceiveAvail("),
    function(nat, "void drvNATFreeSgBuf("),
    function(nat, "bool drvNATTxBudgetUsed("),
    function(nat, "DECLCALLBACK(int) drvNATSendWorker("),
    function(nat, "bool drvNATProcessBatch("),
    function(nat, "void drvNATNotifyNATThread(PDRVNAT pThis, const char *pszWho)\n{"),
    function(nat, "void drvNATDrainWakeup("),
    function(nat, "int drvNATFilterReads("),
    function(nat, "void drvNATBeginPoll(PDRVNAT pThis)\n{"),
    function(nat, "DECLCALLBACK(int) drvNAT_AddPollCb(slirp_os_socket hFd, int iEvents, void *opaque)\n{"),
    function(nat, "DECLCALLBACK(int) drvNAT_GetREventsCb(int idx, void *opaque)\n{"),
    function(tx, "DECLCALLBACK(void) virtioNetR3NetworkDown_XmitPending("),
    function(nat, "DECLCALLBACK(int) drvNATNetworkUp_AllocBuf("),
    function(nat, "DECLCALLBACK(int) drvNATNetworkUp_BeginXmit("),
    function(nat, "DECLCALLBACK(void) drvNATNetworkUp_EndXmit("),
    function(nat, "DECLCALLBACK(int) drvNATAsyncIoThread("),
    function(tx, "int virtioNetR3ReadVirtioTxPktHdr("),
    function(tx, "int virtioNetR3TransmitOne("),
    function(tx, "int virtioNetR3TransmitPkts("),
    function(tx, "DECLCALLBACK(int) virtioNetR3WorkerThread(PPDMDEVINS pDevIns, PPDMTHREAD pThread)\n{"),
    function(nat, "DECLCALLBACK(int) drvNATRecv("),
    function(nat, "int drvNATRecvSignal("),
    function(nat, "DECLCALLBACK(int) drvNATRecvWakeup("),
    function(nat, "void drvNATReleaseRx("),
    function(nat, "DECLCALLBACK(void) drvNATRecvWorker("),
    function(nat, "ssize_t drvNAT_SendPacketCb("),
])

legacy = [function((here.parent / source).read_text(encoding="utf-8"),
                   "DECLCALLBACK(int) " + prefix + "R3NetworkDown_WaitReceiveAvail(")
          for source, prefix in (("DevE1000.cpp", "e1k"), ("DevPCNet.cpp", "pcnet"))]
core = (here.parents[1] / "VirtIO/VirtioCore.cpp").read_text(encoding="utf-8")
slirp = (here.parents[3] / "libs/libslirp-4.9.5/src/slirp.c").read_text(encoding="utf-8")
tcp = (here.parents[3] / "libs/libslirp-4.9.5/src/tcp_input.c").read_text(encoding="utf-8")
sock = (here.parents[3] / "libs/libslirp-4.9.5/src/socket.c").read_text(encoding="utf-8")
listen = tcp[tcp.index("case TCPS_LISTEN:"):tcp.index("cont_conn:")]
assert listen.count("tcp_dooptions(") == 1 and listen.index("tcp_dooptions(") < listen.index("tcp_fconnect(")
active = tcp[tcp.index("case TCPS_SYN_SENT:"):tcp.index("trimthenstep6:")]
assert active.count("tcp_dooptions(") == 1 and active.index("TH_RST") < active.index("tcp_dooptions(")
assert tcp.count("tcp_dooptions(tp,") == 2
refused = listen[listen.index("if (connect_error == ECONNREFUSED)"):listen.index("tcp_close(tp);")]
assert "tcp_respond(" in refused and "m_free(" not in refused.split("} else {", 1)[0]
assert refused.count("m_free(m)") == 1 and refused.split("m_free(m);", 1)[1].strip() == "}"
ra = (here.parents[3] / "libs/libslirp-4.9.5/src/ip6_icmp.c").read_text(encoding="utf-8")
rdnss = ra[ra.index("if (cNameservers == 0"):ra.index("if (cNameservers > 0)")]
assert "if (!cNameserversMaxByPkt)" in rdnss and "else" not in rdnss and "MIN(cNameserversMaxByOpt, cNameserversMaxByPkt)" in rdnss
io = [line for line in slirp.splitlines() if line.startswith(("#define TIMEOUT_FAST ", "#define TIMEOUT_SLOW "))]
bus = (here.parents[1] / "Bus/DevPciGenericEcam.cpp").read_text(encoding="utf-8")
pci = [
    function(bus, "DECLINLINE(uint8_t) pciGenEcamGetPirq(", ""),
    function(bus, "DECLINLINE(bool) pciGenEcamGetIrqLvl(", ""),
    function(bus, "void pciGenEcamSetIrqInternal("),
]
load_done = function(tx, "DECLCALLBACK(int) virtioNetR3ModernLoadDone(")
assert load_done.index("pfnSSMHandleGetStatus(") < load_done.index("virtioCoreR3SyncIsr(") < load_done.index("virtioNetR3TempLinkDown(")
# Exercise the actual PCI ISR and device configuration read, including
# interleavings between status publication and the PDM pin update.
isr = core.split("else if (MATCHES_VIRTIO_CAP_STRUCT(off, cb, uOffset, pVirtio->LocIsrCap))", 1)[1]
isr = isr[isr.index("{")+1:isr.index("rcStrict = VINF_SUCCESS;")]
io.extend([
    function(core, "void virtioDriveIsr("),
    function(core, "DECLHIDDEN(void) virtioCoreR3SyncIsr(", ""),
    function(core, "uint8_t virtioUpdateIsr("),
    function(core, "int virtioNudgeGuest(PPDMDEVINS pDevIns, PVIRTIOCORE pVirtio, uint8_t uCause, uint16_t uMsixVector)"),
    function(core, "void virtioCoreNotifyGuestDriver(PPDMDEVINS pDevIns, PVIRTIOCORE pVirtio, uint16_t uVirtq)\n{"),
    "#define IN_RING3\n" + function(core,"DECLINLINE(VBOXSTRICTRC) virtioDeviceCfgRead(", "") + "\n#undef IN_RING3",
    "static uint8_t readIsr(Core *pVirtio) { void *pDevIns = pVirtio; uint8_t value; void *pv = &value;\n"
    + isr + "\nreturn value;\n}",
])
io.extend([
    function(slirp, "uint32_t slirp_timer_remaining("),
    function(slirp, "void slirp_update_timeout("),
    function(slirp, "void slirp_tcp_event(", ""),
    function(slirp, "bool slirp_connect_complete("),
    function(tcp, "int tcp_mss(", ""),
    function(tcp[tcp.index("dropwithreset:"):], "void tcp_dooptions("),
    function(sock, "int slirp_limit_tcp_read("),
    function(core, "DECLINLINE(uint16_t) virtioCoreVirtqAvailCnt(", ""),
    function(core, "DECLHIDDEN(int) virtioCoreR3VirtqPeekAt(", ""),
    function(core, "DECLHIDDEN(int) virtioCoreR3VirtqCommitPacket(", ""),
    function(tx, "int virtioNetR3RxPktMultibufXfer("),
    function(tx, "int virtioNetR3CopyRxPktToGuest("),
])
poll = [line for line in io if line.startswith(("#define TIMEOUT_", "static uint32_t slirp_timer_remaining(",
                                             "static void slirp_update_timeout("))]
poll.extend([
    function(sock, "int slirp_limit_tcp_read("),
    function(slirp, "void slirp_pollfds_fill_socket(", ""),
    function(slirp, "void slirp_pollfds_poll(", ""),
])
# A void request silently discards the worker's yield status.
submit = function(nat, "DECLCALLBACK(int) drvNATNetworkUp_SendBuf(")
assert "RTREQFLAGS_IPRT_STATUS | RTREQFLAGS_NO_WAIT" in submit
assert "(PFNRT)drvNATSendWorker" in submit
with tempfile.TemporaryDirectory() as tmp:
    code = (here / "tstVirtioNat.cpp").read_text(encoding="utf-8")
    code = code.replace('#include "legacy-waits.inc"', "\n\n".join(legacy))
    code = code.replace('#include "poll.inc"', "\n\n".join(poll))
    Path(tmp, "test.cpp").write_text(code.replace('#include "callbacks.inc"', "\n\n".join(parts)), encoding="utf-8")
    code = (here / "tstVirtioNatIo.cpp").read_text(encoding="utf-8")
    code = code.replace('#include "pci.inc"', "\n\n".join(pci))
    Path(tmp, "io.cpp").write_text(code.replace('#include "io.inc"', "\n\n".join(io)), encoding="utf-8")
    if sys.argv[1:] == ["--check-only"]:
        for name in ("test.cpp", "io.cpp"):
            source = Path(tmp, name).read_text(encoding="utf-8")
            assert '.inc"' not in source and source.count("{") == source.count("}"), name
        print("PASS: source extraction only (no compiler or test execution)")
        sys.exit(0)
    if os.name == "nt" and shutil.which("cl"):
        command = ["cl", "/nologo", "/std:c++17", "/EHsc", "/utf-8", "test.cpp", "io.cpp", "/Fe:test.exe"]
    else:
        command = [os.environ.get("CXX", "c++"), "-pthread", "-std=c++17", "test.cpp", "io.cpp", "-o", "test"]
    subprocess.run(command, cwd=tmp, check=True, env=dict(os.environ, TMP=".", TEMP="."))
    subprocess.run([str(Path(tmp, "test.exe" if os.name == "nt" else "test"))],
                   cwd=tmp, check=True, timeout=15)
