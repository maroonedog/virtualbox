# SPDX-License-Identifier: GPL-3.0-only
"""Exercise VBoxMPSa.cpp without a WDK. Run with Python 3 and a C++17 compiler."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]

# Use the actual implementation and header. Only the platform glue is replaced.
shim = """
#include <cassert>
#include <cstdlib>
#include <cstdint>
#define VINF_SUCCESS 0
#define VINF_ALREADY_INITIALIZED 1
#define VERR_NO_MEMORY (-1)
#define DECLINLINE(t) inline t
#define DECLEXPORT(t) t
#define Assert assert
#define WARN(a) ((void)0)
#define RTMemAlloc std::malloc
#define RTMemRealloc std::realloc
#define RTMemFree std::free
"""
test = r"""
#include "VBoxMPSa.h"
#include <cstdio>

static void fill(CR_SORTARRAY &a, unsigned bits)
{
    CrSaClear(&a);
    for (unsigned i = 0; i < 6; ++i)
        if ((bits >> i) & 1)
            assert(CrSaAdd(&a, (uint64_t(i + 1) << 32) | 1024) == VINF_SUCCESS);
}

static bool matches(const CR_SORTARRAY &a, unsigned bits)
{
    unsigned n = 0;
    for (unsigned i = 0; i < 6; ++i)
        if ((bits >> i) & 1)
        {
            if (n == a.cSize || a.pElements[n++] != ((uint64_t(i + 1) << 32) | 1024))
                return false;
        }
    return n == a.cSize;
}

int main()
{
    CR_SORTARRAY a{}, b{}, result{};
    // Keep the unused storage deterministic when checking older implementations.
    assert(CrSaInit(&a, 6) == VINF_SUCCESS);
    for (unsigned k = 0; k < 6; ++k)
        a.pElements[k] = 0;
    unsigned badIntersection = 0, badUnion = 0;
    for (unsigned i = 0; i < 64; ++i)
        for (unsigned j = 0; j < 64; ++j)
        {
            fill(a, i);
            fill(b, j);
            assert(CrSaUnited(&a, &b, &result) == VINF_SUCCESS);
            badUnion += !matches(result, i | j);
            CrSaIntersect(&a, &b);
            badIntersection += !matches(a, i & j);
            assert(matches(b, j));
            CrSaIntersect(&b, &b);
            assert(matches(b, j));
        }
    CrSaCleanup(&result);
    CrSaCleanup(&a);
    CrSaCleanup(&b);
    std::printf("4096 pairs: %u incorrect intersections, %u incorrect unions\n", badIntersection, badUnion);
    return badIntersection || badUnion;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    for header in ("common/VBoxMPUtils.h", "iprt/types.h", "iprt/assert.h", "iprt/err.h", "iprt/mem.h"):
        path = folder / header
        path.parent.mkdir(exist_ok=True)
        path.touch()
    (folder / "shim.h").write_text(shim)
    (folder / "test.cpp").write_text(test)
    exe = folder / "test"
    subprocess.run([os.environ.get("CXX", "g++"), "-std=c++17", "-include", str(folder / "shim.h"),
                    "-I", str(folder), "-I", str(root), str(root / "VBoxMPSa.cpp"),
                    str(folder / "test.cpp"), "-o", str(exe)], check=True)
    raise SystemExit(subprocess.run([str(exe)]).returncode)
