"""Exercise actual SVGA screen transfer code with a recording D3D context."""
from pathlib import Path
import shutil
import subprocess
import tempfile

graphics = Path(__file__).resolve().parents[1]
dx = (graphics / 'DevVGA-SVGA3d-dx-dx11.cpp').read_text(encoding='utf-8')
output = (graphics / 'DevVGA-SVGA3d-dx-dx11-output.cpp').read_text(encoding='utf-8')


def function(src, marker):
    start = src.index(marker)
    return src[start:src.index('\n}', start) + 2] + '\n'


code = r'''
#include <cassert>
#include <cstdint>
#include <algorithm>
#include <random>
#define RT_MIN std::min
#define RT_MAX std::max
#define RT_ELEMENTS(a) (sizeof(a)/sizeof((a)[0]))
#define Assert assert
#define AssertReturnVoid(a) assert(a)
#define AssertFailedReturnVoid() assert(false)
#define LogRel(a)
#define RT_NOREF(...) (void)0
#define DECLCALLBACK(t) t
#define D3D_RELEASE(x) ((void)(x))
#define VINF_SUCCESS 0
using UINT = unsigned;
struct SVGASignedRect { int left, top, right, bottom; };
struct VMSVGAHWSCREEN {
    uint64_t u64ReadbackFence;
    uint32_t idxLastUpdate, cUpdates;
    bool fReadingBack;
    struct { SVGASignedRect rect; uint64_t u64ReadbackFence; } aUpdates[8];
};
struct VMSVGASCREENOBJECT { VMSVGAHWSCREEN *pHwScreen; };
struct DXDEVICE { bool pDevice; };
struct Dev { struct { DXDEVICE *p3dState; } svga; };
using PVGASTATECC = Dev *;
DXDEVICE *dxDeviceGet(DXDEVICE *p) { return p; }
void dxStartScreenReadback(VMSVGASCREENOBJECT *, DXDEVICE *) { assert(false); }
void dxProcessPendingUpdates(Dev *, VMSVGASCREENOBJECT *) { assert(false); }
void RTThreadSleep(int) { assert(false); }
struct ID3D11Resource {};
struct ID3D11ShaderResourceView { void GetResource(ID3D11Resource **) {} };
struct D3D11_BOX { UINT left, top, front, right, bottom, back; };
struct ID3D11DeviceContext1 {
    D3D11_BOX box;
    bool full;
    void CopySubresourceRegion(void *, UINT, UINT x, UINT y, UINT z, ID3D11Resource *, UINT, const D3D11_BOX *b) {
        full = !b;
        assert(!z);
        if (!b) { assert(!x && !y); return; }
        assert(b->left == x && b->top == y && b->front == 0 && b->back == 1);
        box = *b;
    }
};
struct DXOUTPUTTARGET_B8G8R8X8_I { void *pStagingTexture; };
struct VMSVGAOUTPUTTARGET {
    DXOUTPUTTARGET_B8G8R8X8_I *pHwOutputTarget;
    struct { UINT cWidth, cHeight; } desc;
};
'''
code += function(dx, 'static bool dxClipBlitAxis(')
code += function(dx, 'static void dxRequeueScreenUpdates(')
code += function(dx, 'static SVGASignedRect dxReadbackBounds(')
code += function(dx, 'static void dxStoreScreenUpdate(')
code += function(output, 'static DECLCALLBACK(int) dxOutputTargetConvert_B8G8R8X8_I(')
code += r'''
int main() {
    VMSVGAHWSCREEN hw = {};
    VMSVGASCREENOBJECT s = {&hw};
    DXOUTPUTTARGET_B8G8R8X8_I texture = {};
    VMSVGAOUTPUTTARGET dst = {&texture, {1439,814}};
    ID3D11ShaderResourceView src;
    ID3D11DeviceContext1 ctx = {};
    auto copy = [&](SVGASignedRect r, UINT w = 1439) {
        dxOutputTargetConvert_B8G8R8X8_I(&dst, &ctx, &src, w, 814, r);
    };
    copy({0,0,1439,814}); assert(ctx.full);
    copy({-1,0,7,3}); assert(ctx.full);
    copy({0,0,1440,814}); assert(ctx.full);
    copy({0,0,8,0}); assert(ctx.full);
    copy({0,0,7,3},1440); assert(ctx.full);
    hw.idxLastUpdate = 7;
    dxStoreScreenUpdate(nullptr, &s, {3,5,61,70});
    ++hw.u64ReadbackFence;
    hw.fReadingBack = true;
    dxStoreScreenUpdate(nullptr, &s, {5,7,9,10});
    assert(hw.cUpdates == 2 && hw.aUpdates[7].rect.left == 3);
    dxStoreScreenUpdate(nullptr, &s, {4,6,10,11});
    dxStoreScreenUpdate(nullptr, &s, {4,6,10,11});
#ifdef VBOX_WITH_DXMT
    assert(hw.cUpdates == 2 && hw.aUpdates[0].rect.left == 4);
#else
    assert(hw.cUpdates == 4);
#endif
    dxRequeueScreenUpdates(&hw);
    assert(!hw.fReadingBack);
    for (unsigned i=0; i<hw.cUpdates; ++i)
        assert(hw.aUpdates[(hw.idxLastUpdate+i)%8].u64ReadbackFence == hw.u64ReadbackFence);
#ifdef VBOX_WITH_DXMT
    hw = {};
    dxStoreScreenUpdate(nullptr, &s, {0,0,5,3});
    dxStoreScreenUpdate(nullptr, &s, {5,0,8,3});
    dxStoreScreenUpdate(nullptr, &s, {0,3,8,6});
    assert(hw.cUpdates == 1 && hw.aUpdates[0].rect.right == 8 && hw.aUpdates[0].rect.bottom == 6);
    dxStoreScreenUpdate(nullptr, &s, {8,1,9,2}); // Non-rectangular union.
    assert(hw.cUpdates == 2);
    ++hw.u64ReadbackFence;
    hw.fReadingBack = true;
    dxStoreScreenUpdate(nullptr, &s, {0,6,8,7});
    assert(hw.cUpdates == 3 && hw.aUpdates[0].rect.bottom == 6);
#endif
    // Compare the clipped interval with a pixel-by-pixel reference.
    for (int a=-6; a<=8; ++a)
        for (int b=-6; b<=8; ++b)
            for (int start=-2; start<=8; ++start)
                for (int end=-2; end<=8; ++end) {
                    int first=-1, last=-1;
                    for (int i=0; i<7; ++i)
                        if (start<=i && i<end && 0<=a+i && a+i<5 && 0<=b+i && b+i<8) {
                            if (first<0) first=i;
                            last=i+1;
                        }
                    int32_t x0,x1,y0,y1;
                    bool ok=dxClipBlitAxis(a,b,start,end,7,5,8,x0,x1,y0,y1);
                    assert(ok == (first>=0));
                    if (ok) assert(x0==a+first && x1==a+last && y0==b+first && y1==b+last);
                }
    std::mt19937 rng(38);
    for (int t=0; t<10000; ++t) {
        hw = {};
        hw.idxLastUpdate = rng()%8;
        SVGASignedRect expected = {1439,814,0,0};
        for (unsigned i=0; i<=unsigned(t%8); ++i) {
            int x=rng()%1439, y=rng()%814;
            int w=1+rng()%(1439-x), h=1+rng()%(814-y);
            dxStoreScreenUpdate(nullptr,&s,{x,y,x+w,y+h});
            expected.left=std::min(expected.left,x);
            expected.top=std::min(expected.top,y);
            expected.right=std::max(expected.right,x+w);
            expected.bottom=std::max(expected.bottom,y+h);
        }
        const auto r = dxReadbackBounds(&hw);
        assert(r.left==expected.left && r.top==expected.top && r.right==expected.right && r.bottom==expected.bottom);
        copy(r);
#ifdef VBOX_WITH_DXMT
        if (!ctx.full)
            assert(ctx.box.left==UINT(r.left) && ctx.box.top==UINT(r.top)
                   && ctx.box.right==UINT(r.right) && ctx.box.bottom==UINT(r.bottom));
        else
            assert(!r.left && !r.top && r.right==1439 && r.bottom==814);
#else
        assert(ctx.full);
#endif
    }
}
'''
for mode in ('DXMT', 'default'):
    with tempfile.TemporaryDirectory() as work:
        src = Path(work) / 'readback.cpp'
        src.write_text(('#define VBOX_WITH_DXMT\n' if mode == 'DXMT' else '') + code, encoding='utf-8')
        exe = src.with_suffix('.exe')
        cmd = (['cl', '/nologo', '/utf-8', '/std:c++17', '/EHsc', str(src)] if shutil.which('cl')
               else ['c++', '-std=c++17', str(src), '-o', str(exe)])
        subprocess.run(cmd, cwd=work, check=True)
        subprocess.run([str(exe)], cwd=work, check=True)
        print(mode, 'readback bounds, staging offsets and queue ownership passed')
