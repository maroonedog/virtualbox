#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Stage a relocatable, ad-hoc signed Apple silicon development build."""
from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time


def run(*args, **kw):
    return subprocess.run(args, check=True, **kw)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def binaries(app):
    for path in app.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
                yield path


def load_commands(path):
    # Do not treat a dylib's own install name as a dependency.
    kind = None
    for line in output("otool", "-arch", "arm64", "-l", path).splitlines():
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2:
            continue
        if fields[0] == "cmd":
            kind = fields[1]
        elif fields[0] in ("name", "path") and kind in (
            "LC_ID_DYLIB", "LC_RPATH", "LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB",
            "LC_REEXPORT_DYLIB", "LC_LOAD_UPWARD_DYLIB", "LC_LAZY_LOAD_DYLIB"
        ):
            yield kind, fields[1].rsplit(" (offset ", 1)[0]


def bundle(app):
    contents = app / "Contents"
    frameworks = contents / "Frameworks"
    qtbase = Path(output("brew", "--prefix", "qtbase")) / "lib"
    for path in list(app.rglob("*.dSYM")):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    for sub in ("testcase", "tools"):
        path = contents / "MacOS" / sub
        if path.is_dir():
            shutil.rmtree(path)
    # Only code belongs under MacOS. Keep VirtualBox's runtime paths via
    # in-bundle symlinks to resources sealed by the outer signature.
    mac = contents / "MacOS"
    for item in (mac / "nls", mac / "UnattendedTemplates", mac / ".autoreg",
                 *mac.glob("*.fd"), *mac.glob("components/*.xpt")):
        if item.exists():
            dest = contents / "Resources/VBoxData" / item.relative_to(mac)
            dest.parent.mkdir(parents=True, exist_ok=True)
            item.rename(dest)
            item.symlink_to(os.path.relpath(dest, item.parent))
    # Qt's default plugin directory is Contents/PlugIns (case sensitive).
    plugins = contents / "plugins"
    if plugins.exists():
        plugins.rename(contents / "PlugIns")
    # Give the helper a private main executable so signing it does not
    # mutate the parent's MacOS directory through the build-time symlink.
    helper = contents / "Resources/vmstarter.app/Contents/MacOS"
    if helper.is_symlink():
        helper.unlink()
        helper.mkdir()
        shutil.copy2(contents / "MacOS/vmstarter", helper / "vmstarter")

    # A nested app cannot seal a symlink pointing outside its own bundle.
    for link in contents.glob("Resources/*.app/Contents/XPCServices"):
        if link.is_symlink():
            link.unlink()
            shutil.copytree(contents / "XPCServices", link, symlinks=True)
            for exe in link.glob("*.xpc/Contents/MacOS/VBoxIntNetSwitch"):
                run("install_name_tool", "-rpath", "@executable_path/../../../../MacOS",
                    "@executable_path/" + os.path.relpath(mac, exe.parent), exe)

    queue = list(binaries(app))
    origins = {}
    while queue:
        path = queue.pop()
        args = []
        for kind, old in load_commands(path):
            if old.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if kind == "LC_RPATH":
                if old.startswith("/") or old == "@loader_path/../../../../lib":
                    args.extend(["-delete_rpath", old])
                continue
            if kind == "LC_ID_DYLIB":
                if old.startswith("/"):
                    args.extend(["-id", "@rpath/" + (str(path.relative_to(frameworks))
                                                  if frameworks in path.parents else path.name)])
                continue
            if old.startswith(("@loader_path/", "@executable_path/")):
                continue
            if old.startswith("@rpath/") and (contents / "MacOS" / Path(old).name).is_file():
                continue
            if old.startswith("@rpath/"):
                rel = old[len("@rpath/"):]
                candidates = (origins.get(path, path).parent / rel, qtbase / rel,
                              Path("/opt/homebrew/lib") / rel, frameworks / rel)
                source = next((p for p in candidates if p.is_file()), None)
                if not source:
                    raise RuntimeError(f"Cannot resolve {old} for {path}")
            elif old.startswith("/opt/homebrew/"):
                source = Path(old)
            else:
                raise RuntimeError(f"Unknown dependency of {path}: {old}")

            if ".framework/" in old:
                stem = next(part for part in source.parts if part.endswith(".framework"))
                dest = frameworks / stem
                target = dest / "Versions/A" / source.name
                if not target.exists():
                    # Only runtime resources and code, no headers or build files.
                    target.parent.mkdir(parents=True)
                    shutil.copy2(source, target)
                    shutil.copytree(source.parent / "Resources", target.parent / "Resources", symlinks=True)
                    (dest / "Versions/Current").symlink_to("A")
                    (dest / "Resources").symlink_to("Versions/Current/Resources")
                    (dest / source.name).symlink_to("Versions/Current/" + source.name)
                    queue.append(target)
            else:
                target = frameworks / source.name
                if source != target and origins.setdefault(target, source.resolve()) != source.resolve():
                    raise RuntimeError(f"Conflicting dependencies: {target}")
                if not target.exists():
                    shutil.copy2(source, target)
                    queue.append(target)
            new = "@loader_path/" + os.path.relpath(target, path.parent)
            args.extend(["-change", old, new])
        if args:
            path.chmod(path.stat().st_mode | 0o200)
            run("install_name_tool", *args, path)

    print("Bundled frameworks and libraries:", sorted(p.name for p in frameworks.iterdir()), flush=True)


def sign(app, work):
    entitlements = work / "hypervisor.plist"
    entitlements.write_bytes(plistlib.dumps({"com.apple.security.hypervisor": True}))
    # codesign treats the main executable as the whole bundle. Sign it
    # only after every subordinate code object has its final signature.
    bundles = [app] + [p for p in app.rglob("*") if p.suffix in (".app", ".framework", ".xpc")
                       and p.is_dir() and not p.is_symlink()]
    mains = set()
    for root in bundles:
        if root.suffix == ".framework":
            mains.add(root / "Versions/A" / root.stem)
        else:
            info = plistlib.loads((root / "Contents/Info.plist").read_bytes())
            mains.add(root / "Contents/MacOS" / info["CFBundleExecutable"])
    targets = bundles + [p for p in binaries(app) if p not in mains]
    for path in sorted(targets, key=lambda p: len(p.parts), reverse=True):
        flags = []
        if path.stem in ("VirtualBoxVM", "VBoxHeadless"):
            flags = ["--entitlements", entitlements]
        run("codesign", "--force", "--sign", "-", "--timestamp=none", *flags, path)


def verify(app):
    run("codesign", "--verify", "--deep", "--strict", "--verbose=2", app)
    count = 0
    for path in binaries(app):
        run("lipo", path, "-verify_arch", "arm64")
        run("codesign", "--verify", "--strict", path)
        for kind, dep in load_commands(path):
            if dep.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if dep.startswith("/"):
                raise RuntimeError(f"External path in {path}: {dep}")
            if kind in ("LC_ID_DYLIB", "LC_RPATH"):
                continue
            if dep.startswith("@loader_path/"):
                target = (path.parent / dep[len("@loader_path/"):]).resolve()
            elif dep.startswith("@rpath/"):
                target = (app / "Contents/MacOS" / dep[len("@rpath/"):]).resolve()
            else:
                raise RuntimeError(f"Unresolved dependency in {path}: {dep}")
            if app not in target.parents or not target.is_file():
                raise RuntimeError(f"Missing dependency in {path}: {dep}")
        count += 1
    print(f"Verified {count} ARM64 signatures and dependency paths", flush=True)
    env = {"HOME": str(app.parent), "VBOX_USER_HOME": str(app.parent / "config"),
           "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"}
    for binary, option in (("MacOS/VBoxManage", "--version"), ("MacOS/VirtualBox", "--help"),
                           ("Resources/VirtualBoxVM.app/Contents/MacOS/VirtualBoxVM", "--help")):
        run(app / "Contents" / binary, option, env=env, cwd=app.parent, timeout=45)

    # Run against the extracted, signed binary in an isolated process.
    probe = app.parent / "dxmt-startup"
    test = Path(__file__).resolve().parents[2] / "src/VBox/Devices/Graphics/testcase/tstDxmtDevice.m"
    run("xcrun", "--sdk", "macosx", "clang", "-framework", "Foundation", "-framework", "Metal",
        test, "-o", probe)
    result = subprocess.run([probe, app / "Contents/MacOS/VBoxDxMt.dylib"], env=env,
                            cwd=app.parent, timeout=60)
    if result.returncode == 77:
        print("::warning::No Metal device on this runner. DXMT device creation is UNVERIFIED.")
    else:
        result.check_returncode()

    # Exercise the actual GUI entry point, including the Cocoa plugin.
    log = app.parent / "gui.log"
    with log.open("wb") as stream:
        proc = subprocess.Popen([app / "Contents/MacOS/VirtualBox"], cwd=app.parent,
                                env=dict(env, DYLD_PRINT_LIBRARIES="1"), stdout=stream, stderr=stream)
        try:
            time.sleep(12)
            trace = log.read_text(errors="replace")
            if proc.poll() is not None or "libqcocoa.dylib" not in trace or "/opt/homebrew/" in trace:
                print(trace[-5000:])
                raise RuntimeError(f"GUI launch check failed, status={proc.poll()}")
            print("GUI process alive after 12s, Cocoa loaded without Homebrew")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def main():
    source = Path(sys.argv[1]).resolve()
    dest = Path(sys.argv[2]).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        app = work / "VirtualBox.app"
        run("ditto", source, app)
        bundle(app)
        sign(app, work)
        archive = work / dest.name
        run("ditto", "-c", "-k", "--keepParent", app, archive)
        check = work / "Archive test"
        run("ditto", "-x", "-k", archive, check)
        verify(check / app.name)
        dest.parent.mkdir(exist_ok=True)
        shutil.move(archive, dest)


if __name__ == "__main__":
    main()
