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
