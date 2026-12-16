# SPDX-License-Identifier: GPL-3.0-only
"""Run with python tstUsbNet.py in a VS developer shell or with c++ on PATH."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

here = Path(__file__).resolve().parent
usb = (here.parent / "UsbNet.cpp").read_text(encoding="utf-8")
vmnet = (here.parent / "DrvVMNet.m").read_text(encoding="utf-8")


def function(source, name):
    start = source.index(name)
    return source[start:source.index("\n}", start) + 2]


# Exercise the actual callback bodies without a running VM or a macOS SDK.
parts = [
    usb[usb.index("typedef struct USBNCMNTH16"):usb.index("\n", usb.index("#define USBNCMNDP16_SIGNATURE_NCM1"))].rstrip(),
    function(usb, "static int usbNetCompleteStall("),
    function(usb, "static int usbNetCompleteOk("),
    function(usb, "static void usbNetTxPop("),
    function(usb, "static void usbNetTxPurge("),
    function(usb, "static bool usbNetTxTry("),
    function(usb, "static void usbNetTxArm("),
    function(usb, "static void usbNetTxSubmit("),
    function(usb, "static DECLCALLBACK(void) usbNetTxTimer("),
    function(usb, "static DECLCALLBACK(void) usbNetNetworkDown_XmitPending("),
    function(usb, "static DECLCALLBACK(void) usbNetVMSuspend("),
    function(usb, "static DECLCALLBACK(int) usbNetNetworkDown_WaitReceiveAvail("),
    function(usb, "static DECLCALLBACK(int) usbNetNetworkDown_Receive("),
    function(usb, "static int usbNetHandleBulkHostToDev(PUSBNET pThis, PUSBNETEP pEp, PVUSBURB pUrb)\n{"),
    function(usb, "static int usbNetHandleIntrDevToHost(PUSBNET pThis, PUSBNETEP pEp, PVUSBURB pUrb)\n{"),
    function(vmnet, "static void drvVMNetReceiveBatch("),
]
with tempfile.TemporaryDirectory() as tmp:
    code = (here / "tstUsbNet.cpp").read_text(encoding="utf-8")
    tx_type = usb[usb.index("typedef struct USBNETTX"):usb.index("} USBNETTX;") + len("} USBNETTX;")]
    code = code.replace('#include "tx-type.inc"', tx_type)
    Path(tmp, "test.cpp").write_text(code.replace('#include "callbacks.inc"', "\n\n".join(parts)), encoding="utf-8")
    if os.name == "nt" and shutil.which("cl"):
        command = ["cl", "/nologo", "/std:c++17", "/EHsc", "test.cpp"]
    else:
        command = [os.environ.get("CXX", "c++"), "-pthread", "-std=c++17", "test.cpp", "-o", "test"]
    subprocess.run(command, cwd=tmp, check=True, env=dict(os.environ, TMP=".", TEMP="."))
    subprocess.run([str(Path(tmp, "test.exe" if os.name == "nt" else "test"))], cwd=tmp, check=True, timeout=10)
