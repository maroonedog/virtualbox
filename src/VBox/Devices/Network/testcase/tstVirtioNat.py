# SPDX-License-Identifier: GPL-3.0-only
"""Run the production virtio-net and NAT workers against fake PDM I/O."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

here = Path(__file__).resolve().parent
tx = (here.parent / "DevVirtioNet.cpp").read_text(encoding="utf-8")
nat = (here.parent / "DrvNAT.cpp").read_text(encoding="utf-8")


def function(source, signature):
    start = source.index("static " + signature)
    start_body = source.index("\n{", start)
    assert ";" not in source[start:start_body], signature
    return source[start:source.index("\n}", start_body) + 2]


parts = [line for line in (tx + "\n" + nat).splitlines()
         if line.startswith(("#define VIRTIONET_MAX_FRAME_SIZE ", "#define DRVNAT_MAX_RX_",
                             "#define DRVNAT_TX_BATCH_", "#define IPV4_MAX_MTU "))]
parts.extend([
    function(tx, "int virtioNetR3CheckRxBufsAvail("),
    function(tx, "bool virtioNetR3AreRxBufsAvail("),
    function(tx, "DECLCALLBACK(int) virtioNetR3NetworkDown_WaitReceiveAvail("),
    function(nat, "DECLCALLBACK(int) drvNATSendWorker("),
    function(nat, "bool drvNATProcessBatch("),
    function(nat, "void drvNATNotifyNATThread(PDRVNAT pThis, const char *pszWho)\n{"),
    function(nat, "void drvNATDrainWakeup("),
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
    function(nat, "DECLCALLBACK(void) drvNATRecvWorker("),
    function(nat, "ssize_t drvNAT_SendPacketCb("),
])

# A void request silently discards the worker's yield status.
submit = function(nat, "DECLCALLBACK(int) drvNATNetworkUp_SendBuf(")
assert "RTREQFLAGS_IPRT_STATUS | RTREQFLAGS_NO_WAIT" in submit
assert "(PFNRT)drvNATSendWorker" in submit
with tempfile.TemporaryDirectory() as tmp:
    code = (here / "tstVirtioNat.cpp").read_text(encoding="utf-8")
    Path(tmp, "test.cpp").write_text(code.replace('#include "callbacks.inc"', "\n\n".join(parts)), encoding="utf-8")
    if os.name == "nt" and shutil.which("cl"):
        command = ["cl", "/nologo", "/std:c++17", "/EHsc", "/utf-8", "test.cpp"]
    else:
        command = [os.environ.get("CXX", "c++"), "-pthread", "-std=c++17", "test.cpp", "-o", "test"]
    subprocess.run(command, cwd=tmp, check=True, env=dict(os.environ, TMP=".", TEMP="."))
    subprocess.run([str(Path(tmp, "test.exe" if os.name == "nt" else "test"))],
                   cwd=tmp, check=True, timeout=15)
