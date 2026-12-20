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
* Windows: `ci-windows-arm64.ps1` collects the ARM64 WDDM package, including
  the user-mode drivers. Verify its files against the hashes printed by the
  Windows job before test signing. Catalog generation, test signing and
  assembling a Guest Additions ISO are separate from this workflow.

## Windows ARM64 test CD

Run `python -B tools/bin/ga-arm64/test_install.py` from the source tree on
Windows. The tests use cmd and Windows PowerShell with simulated device,
certificate and PnPUtil results and temporary driver files. They never call
PnPUtil. The native `tstVBoxWinDrvInstInf` test uses the existing Windows
test target and simulated update and service responses.

Use `tools/bin/ga-arm64/assemble.py` from the separate media staging
directory with pycdlib 1.14.0, the official 7.2.22 ISO at `../oracle.iso`,
`guide.md` containing the TEST_THUMBPRINT placeholder, `TestCD/TestOnly.cer`
and the test-signed package in `TestCD/Wddm`. This refreshes the two CMD
files and DisplayModes.ps1 from the checkout. Do not reuse old CMD copies.
The official installer in this ISO is unmodified. The native --require-wddm
option is used only by a Guest Additions installer built from the fork.
The driver-only workflow does not rebuild Oracle's installer.

On an isolated test VM use the matching certificate and snapshot described
in the guide. Run `02-Install.cmd` as administrator. A nonzero PnPUtil result
other than 3010 stops installation. 3010 means pending, not verified.
On 0 the installer checks the selected driver immediately. After a successful
update or a pending reboot, restart Windows and double-click `03-Verify.cmd`.
Only the standalone verification prints PASS. If it reports NOT VERIFIED,
preserve the error and the Service, INF and VBoxWddm lines. Do not infer that
a successful copy means the device is using the new driver.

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
