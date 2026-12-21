#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Compile the host and its Metal backend in a fresh VirtualBox 7.2.22 checkout.
set -eo pipefail
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] || { echo 'Requires Apple silicon macOS and Xcode.' >&2; exit 1; }
[[ -f Config.kmk && -x kBuild/kBuild/bin/darwin.arm64/kmk && ! -e AutoConfig.kmk && ! -e LocalConfig.kmk ]] ||
    { echo 'Start in a clean checkout including the kBuild submodule.' >&2; exit 1; }
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1
if [[ -d /Applications/Xcode_16.4.app ]]; then
    export DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer
fi
xcodebuild -version
xcrun --sdk macosx --find metal
xcrun --sdk macosx --find metallib
sdk=$(xcrun --sdk macosx --show-sdk-path)
bin=$(dirname "$(xcrun --find clang)")
python3 src/VBox/Devices/Graphics/testcase/tstDxReadback.py
python3 src/VBox/Devices/Graphics/testcase/tstArmDisplayLatency.py
# Actions provides a shallow, pinned second checkout. A local developer
# with a source tarball can still run all single-version checks.
comparison=()
if [[ -n "$VBOX_DISPLAY_REFERENCE" ]]; then
    comparison=(--compare-baseline)
fi
python3 src/VBox/Devices/Graphics/testcase/tstDxmtStartup.py "${comparison[@]}"
python3 src/VBox/Devices/Graphics/testcase/tstSvgaModeChange.py "${comparison[@]}"
python3 src/VBox/Devices/Graphics/testcase/tstDxmtSubmission.py
python3 src/VBox/Devices/Graphics/testcase/tstDxmtRecovery.py
python3 src/VBox/Devices/Graphics/testcase/tstDxmtTaskFailures.py
python3 src/VBox/Devices/Graphics/testcase/tstDxmtParallel.py
python3 src/VBox/Devices/Graphics/testcase/tstDxmtPipelineArchive.py --native
python3 src/VBox/Devices/Graphics/testcase/tstDxmtCompile.py --native
python3 src/VBox/Devices/Graphics/testcase/tstDxmtDiskCache.py
python3 src/VBox/Devices/Graphics/testcase/tstDxmtDraw.py
python3 src/VBox/Devices/Graphics/testcase/tstDxmtTransfers.py
brew install nasm pkgconf llvm@15 zstd qtbase qttools qtsvg qt5compat qtscxml docbook
export XML_CATALOG_FILES="$(brew --prefix)/etc/xml/catalog"
llvm=$(brew --prefix llvm@15)
zstd=$(brew --prefix zstd)/lib/libzstd.a
[[ -f $zstd ]]
[[ $("$llvm/bin/llvm-config" --version) == 15.* ]]
qt=$(brew --prefix)
if [[ ! -e "$qt/lib/QtCore.framework/QtCore" ]]; then qt=$(brew --prefix qtbase); fi
python3 tools/bin/tst-darwin-paint.py "$qt"
if [[ -n "$VBOX_DISPLAY_REFERENCE" ]]; then
    python3 tools/bin/tst-darwin-boot.py "$(brew --prefix qtbase)"
fi
tools=$(dirname "$(find -L "$(brew --prefix qtbase)" -type f -name moc -print -quit)")
lrelease=$(find -L "$(brew --prefix qttools)" -type f -name lrelease -print -quit)
[[ -x $tools/moc && -x $tools/rcc && -x $tools/uic && -x $lrelease ]]
export PATH="$PWD/kBuild/kBuild/bin/darwin.arm64:$PATH"
bash ./configure --build-libjpeg --build-liblzma --build-libtpms --with-kbuild="$PWD/kBuild/kBuild" --with-qt-dir="$qt" \
    --disable-python --disable-java --disable-docs --disable-dxvk
source ./env.sh
opts=(KBUILD_TYPE=release VBOX_WITHOUT_ADDITIONS=1 VBOX_WITH_TESTCASES= VBOX_WITH_VALIDATIONKIT=
      VBOX_WITHOUT_DOCS=1 VBOX_WITHOUT_ADDITIONS_ISO=1 VBOX_SVN_REV=175245
      VBOX_DEF_MACOSX_VERSION_MIN=15.0 PATH_SDK_MACOSX110="$sdk" PATH_SDK_MACOSX145="$sdk" PATH_SDK_MACOSX150="$sdk"
      PATH_TOOL_VBoxXClangMacho="$bin" TOOL_VBoxXClangMacho_AR="$bin/ar"
      TOOL_VBoxXClangMacho_STRIP="$bin/strip" PATH_TOOL_QT6_BIN="$tools" PATH_TOOL_QT6_LIBEXEC="$tools"
      TOOL_QT6_LRC="$lrelease"
      VBOX_LLVM_PATH="$llvm" "VBoxDxMt_LIBS.darwin=$zstd $sdk/usr/lib/libz.tbd $sdk/usr/lib/libncurses.tbd" VBOX_GCC_WERR=)
if [[ -d "$qt/share/qt/plugins" ]]; then
    opts+=(PATH_SDK_QT6="$qt/share/qt" PATH_SDK_QT6_LIB="$qt/lib" PATH_SDK_QT6_INC="$qt/lib")
fi
kmk -j3 "${opts[@]}" VBoxDxMt
app=out/darwin.arm64/release/dist/VirtualBox.app
lipo "$app/Contents/MacOS/VBoxDxMt.dylib" -verify_arch arm64
mkdir -p verified-components
cp "$app/Contents/MacOS/VBoxDxMt.dylib" verified-components/
otool -L verified-components/VBoxDxMt.dylib
shasum -a 256 verified-components/VBoxDxMt.dylib
# Keep the full log off the console. A diagnostic containing non-UTF-8 bytes
# must not terminate the compiler or change its status.
if kmk -j4 -k "${opts[@]}" >host-build.log 2>&1; then
    tail -n 12 host-build.log
else
    status=$?
    LC_ALL=C grep -a -E -C 2 'error[: ]|kmk:|No such file|not found|Undefined symbols|^ld:|^clang' host-build.log || true
    tail -n 30 host-build.log
    exit "$status"
fi
for file in VirtualBox VBoxManage VBoxDxMt.dylib; do
    lipo "$app/Contents/MacOS/$file" -verify_arch arm64
done
python3 tools/bin/ci-package-darwin.py "$app" build-results/VirtualBox-7.2.22-darwin-arm64.zip
shasum -a 256 build-results/*.zip
