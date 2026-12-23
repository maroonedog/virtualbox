# ARM64 development build outputs

The ARM64 workflow builds the macOS host and Windows guest drivers from the
same push to `build/arm64-7.2.22` by default. A commit subject starting with
`CI(mac) ` or `CI(win) ` limits the run to that platform. Match both artifacts
to the run's commit when testing a paired build.
A `components-only` artifact is for diagnosis after a failed build.

* macOS: extract the Actions artifact first. The inner ZIP produced by
  `ci-package-darwin.py` preserves the app bundle. Check its SHA-256 against
  the end of the macOS compile log. The workflow verifies the ad-hoc
  signature before packaging. The bundle is not notarized.
* The Windows artifact contains the ARM64 installer helper `VBoxDrvInst.exe`
  with a revision and hash list in `build-files.json` and two folders. `Guest` holds `VBoxGuest.sys`, `VBoxGuest.inf`, `VBoxTray.exe`
  and `VBoxControl.exe`. `Wddm` holds the graphics INF, miniport and ten
  ARM64 and x86 DLLs. Keep both folders and the helper together. The Windows
  job checks the inventory, PE machine types, matching driver versions and
  hardware IDs and prints file hashes. The artifact is unsigned.

## Windows ARM64 test CD

### Checks without building or installing

Run these from the repository root on Windows with Python 3 and PowerShell 7.

```powershell
python -B tools/bin/ga-arm64/test_package.py
python -B tools/bin/ga-arm64/test_install.py
```

These tests use temporary fixtures for the signing tools, certificate,
driver installer, registry, services and PnP devices. They do not change
trust, install drivers or build an ISO.

### Preparing media outside CI

Use a separate Windows staging machine with the matching source checkout,
Python with pycdlib 1.14.0, WDK [Inf2Cat](https://learn.microsoft.com/en-us/windows-hardware/drivers/devtest/inf2cat)
and SDK [SignTool](https://learn.microsoft.com/en-us/windows-hardware/drivers/devtest/signtool).
The signing step
uses an existing, valid test code-signing certificate with its private key
in `CurrentUser\My`. Use a dedicated test certificate. Keep the private key
off the CD and out of the repository. Confirm the certificate thumbprint
independently and compare the SHA-256 of `build-files.json` with the CI log. Staging
checks all input files against this record before signing.

In a fresh staging directory, place the extracted Windows artifact in
`build-results`. Put the unmodified Oracle 7.2.22 Guest Additions ISO at
`../oracle.iso` and the Japanese release guide in `guide.md`. Include
`TEST_THUMBPRINT` in the certificate instructions and `TEST_INSTALL_STEPS`
where the update instructions should appear. Set `$tools` to the absolute
path of `tools/bin/ga-arm64` and `$thumbprint` to the test certificate's
40 hexadecimal digits. In PowerShell 7, run the staging script first.
Only run assembly if staging succeeded.

```powershell
& "$tools\stage.ps1" -Source .\build-results -Thumbprint $thumbprint
python -B "$tools\assemble.py"
```

The first step copies the package into a new `TestCD` directory, signs
the helper and binaries, builds separate catalogs for Guest and Wddm,
and signs both catalogs. It records hashes in `signed-files.json` outside
the CD to detect accidental changes. A failed signing run requires a fresh
directory. Assembly checks the pinned Oracle ISO and staged files, refreshes
the scripts and Japanese instructions, then reads every file back before
publishing `VBoxGuestAdditions_7.2.22_DXMT.iso` and `導入手順.txt`.

### In the Windows 11 ARM64 test clone

Take a snapshot. Install the bundled, unchanged Oracle base installer if
the full 7.2.22 Guest Additions are missing, then restart. This provides
the other Guest Additions services. Follow the guide to check test mode
and register the matching CD certificate in the test VM. Run
`02-Install.cmd` as administrator. It updates the Guest device first and
then the display device. The helper's exit code 5 for either driver
requires a restart. Other failures stop the update, including a WDDM
failure after a pending Guest update. A failed run can leave a partial
update. Preserve the messages and restore the snapshot if necessary.

After confirmation, the installer creates a [volatile key](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regcreatekeyexw) at
`HKLM\SOFTWARE\maroonedog.VBoxGuestTestPending` in the guest. It prevents
a repeat installation or a standalone PASS until Windows restarts.
After success or PENDING, restart Windows and double-click `03-Verify.cmd`.
PASS requires both active PnP INFs, running kernel services, expected
binary paths and matching SHA-256 hashes of all 14 installed binaries.
It does not measure rendering performance or network connectivity.

## DXMT pipeline archives

Build `4f3c05f` can crash in Metal while saving a pipeline archive. For
that build, shut down the VM, then start it from Terminal with the following
temporary override. Replace the app path and VM name as needed.

```sh
VBOX_DXMT_DISABLE_PIPELINE_CACHE=1 "/Applications/VirtualBox_edit.app/Contents/Resources/VirtualBoxVM.app/Contents/MacOS/VirtualBoxVM" --startvm "VM name"
```

With the fix, existing Metal pipeline archives are read-only by default.
Misses compile normally. The independent shader library cache is unchanged.
Only for investigating the Metal crash in a disposable VM,
`VBOX_DXMT_EXPERIMENTAL_PIPELINE_WRITES=1` opts into writing archives and
can cause the VM process to crash. The disable switch takes precedence.

For DXMT cache checks, use the same VM, GPU, binaries and workload across
two launches. Compare cold and warm runs separately. Mesh archive hits are
only expected for workloads that exercise the geometry or tessellation paths
on macOS 15 or later with a matching SDK. For a control run, set
`VBOX_DXMT_DISABLE_PIPELINE_CACHE=1` in the VM process environment.
