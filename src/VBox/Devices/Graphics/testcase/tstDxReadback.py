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
#include <cstring>
#include <cstddef>
#include <cstdlib>
#define RTMemAlloc std::malloc
#define DECLINLINE(t) inline t
#define RT_ZERO(a) (a) = {}
#define AssertReturn(a, rc) do { if (!(a)) return rc; } while (0)
#define SUCCEEDED(hr) ((hr) >= 0)
#define VERR_NOT_SUPPORTED (-1)
#define VINF_TRY_AGAIN 1
#define VINF_CALLBACK_RETURN 88
#define D3D11_MAP_READ 1
#define D3D11_MAP_WRITE_DISCARD 4
#define S_OK 0
#define D3D11_MAP_FLAG_DO_NOT_WAIT 0x100000
#define DXGI_ERROR_WAS_STILL_DRAWING (-2)
using HRESULT = int;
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
'''
code += function(dx, 'struct DXVramClips') + ';\n'
code += function(dx, 'struct HwScreenUpdateVSConstants') + ';\n'
code += r'''
struct VMSVGAHWSCREEN {
    HwScreenUpdateVSConstants lastVSConstants;
    bool fVSConstantsValid;
    void *pVSConstantBuffer;
    uint64_t u64ReadbackFence;
    uint32_t idxLastUpdate, cUpdates;
    bool fReadingBack;
    struct Entry { SVGASignedRect rect; uint64_t u64ReadbackFence; };
#ifdef VBOX_WITH_DXMT
    DXVramClips vramClips;
    Entry aUpdates[32];
    bool fOverflow;
    SVGASignedRect overflowRect;
    uint32_t cHwScreenWidth, cHwScreenHeight;
#else
    Entry aUpdates[8];
#endif
};
#define VMSVGA_VRAM_OFFSET_SCREEN_TARGET UINT32_MAX
struct VMSVGASCREENOBJECT { VMSVGAHWSCREEN *pHwScreen; uint32_t offVRAM=UINT32_MAX; };
struct ID3D11DeviceContext1;
struct DXDEVICE { bool pDevice; ID3D11DeviceContext1 *pImmediateContext; };
struct Dev { struct { DXDEVICE *p3dState; } svga; };
using PVGASTATECC = Dev *;
DXDEVICE *dxDeviceGet(DXDEVICE *p) { return p; }
void dxStartScreenReadback(VMSVGASCREENOBJECT *, DXDEVICE *) { assert(false); }
void dxProcessPendingUpdates(Dev *, VMSVGASCREENOBJECT *) { assert(false); }
void RTThreadSleep(int) { assert(false); }
struct ID3D11Resource {};
struct ID3D11ShaderResourceView { void GetResource(ID3D11Resource **) {} };
struct D3D11_BOX { UINT left, top, front, right, bottom, back; };
struct D3D11_MAPPED_SUBRESOURCE { void *pData; UINT RowPitch; };
void vmsvgaR3ClipRect(const SVGASignedRect *bounds, SVGASignedRect *r) {
    r->left = std::max(bounds->left, r->left);
    r->right = std::min(bounds->right, r->right);
    r->top = std::max(bounds->top, r->top);
    r->bottom = std::min(bounds->bottom, r->bottom);
}
struct ID3D11DeviceContext1 {
    UINT maps, unmaps, pitch, draws;
    void Draw(UINT count, UINT offset) { assert(count == 4 && !offset); ++draws; }
    bool busy;
    HRESULT Map(void *data, UINT, UINT usage, UINT flags, D3D11_MAPPED_SUBRESOURCE *out) {
        ++maps;
        if (usage == D3D11_MAP_WRITE_DISCARD) {
            if (busy) return -1;
            *out = {data, 0};
            return S_OK;
        }
#ifdef VBOX_WITH_DXMT
        assert(flags == D3D11_MAP_FLAG_DO_NOT_WAIT);
        if (busy) return DXGI_ERROR_WAS_STILL_DRAWING;
#else
        assert(!flags);
#endif
        *out = {data, pitch};
        return 0;
    }
    void Unmap(void *, UINT) { ++unmaps; }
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
    struct { UINT cWidth, cHeight; void *pvOutputBuffer; } desc;
};
'''
code += function(dx, 'static HRESULT dxUpdateScreenRect(')
code += function(dx, 'static bool dxClipBlitAxis(')
code += '#ifdef VBOX_WITH_DXMT\n'
code += function(dx, 'static void dxExpandScreenRect(')
code += function(dx, 'static void dxDrainScreenOverflow(')
code += '#endif\n'
code += function(dx, 'static void dxRequeueScreenUpdates(')
code += function(dx, 'static SVGASignedRect dxReadbackBounds(')
code += function(dx, 'DECLINLINE(int) dxFenceCmp64(')
code += function(dx, 'static uint32_t dxCollectCompletedRects(')
code += '#ifdef VBOX_WITH_DXMT\n'
code += function(dx, 'static uint64_t dxRectArea(')
code += function(dx, 'static bool dxUseSparseReadback(')
code += '#endif\n'
code += function(dx, 'static void dxStoreScreenUpdate(')
code += function(output, 'static DECLCALLBACK(int) dxOutputTargetReadback_B8G8R8X8_I(')
code += function(output, 'static DECLCALLBACK(int) dxOutputTargetConvert_B8G8R8X8_I(')
code += r'''
#ifdef VBOX_WITH_DXMT
namespace mipProbe {
#define FAILED(hr) ((hr)<0)
enum {D3D11_USAGE_STAGING=3, D3D11_CPU_ACCESS_READ=1, D3D11_CPU_ACCESS_WRITE=2};
struct D3D11_TEXTURE2D_DESC {
    UINT ArraySize=1,MipLevels=8,Usage=0,BindFlags=3,CPUAccessFlags=0,MiscFlags=4;
    struct {unsigned Count=1;} SampleDesc;
};
struct ID3D11Texture2D {
    D3D11_TEXTURE2D_DESC desc;
    unsigned data[8]={};
    void GetDesc(D3D11_TEXTURE2D_DESC *p){*p=desc;}
};
struct Resource {union {ID3D11Texture2D *pTexture2D,*pResource;};};
struct Backend {Resource u,staging;};
struct Surface {UINT cLevels;Backend *pBackendSurface;bool color;};
using PVMSVGA3DSURFACE=Surface*;
using PVMSVGA3DBACKENDSURFACE=Backend*;
bool dxCanUploadColor2D(Surface *p){return p->color;}
struct Device {
    bool fail=false;
    ID3D11Texture2D storage{};
    int CreateTexture2D(D3D11_TEXTURE2D_DESC *p,void*,ID3D11Texture2D **out){
        assert(p->Usage==3 && !p->BindFlags && !p->MiscFlags && p->CPUAccessFlags==3);
        if(fail) return -1;
        storage.desc=*p;
        *out=&storage;
        return 0;
    }
};
struct Context {
    unsigned copies=0;
    void CopySubresourceRegion(ID3D11Texture2D *d,UINT i,int x,int y,int z,ID3D11Texture2D *s,UINT j,void *box){
        assert(i==j && i<d->desc.MipLevels && !x && !y && !z && !box);
        d->data[i]=s->data[i];
        ++copies;
    }
};
struct DXDEVICE { Device *pDevice; Context *pImmediateContext; unsigned cReadChains; };
''' + function(dx, 'static bool dxStageReadChain(') + r'''
void check(){
    Device dev;
    Context ctx;
    DXDEVICE dx{&dev,&ctx,0};
    ID3D11Texture2D src{};
    Backend backend{{&src},{nullptr}};
    Surface surface{8,&backend,true};
    dev.fail=true;
    assert(!dxStageReadChain(&dx,&surface,0) && !backend.staging.pResource);
    dev.fail=false;
    assert(!dxStageReadChain(&dx,&surface,1));
    src.desc.ArraySize=2;
    assert(!dxStageReadChain(&dx,&surface,0));
    src.desc.ArraySize=1;
    surface.color=false;
    assert(!dxStageReadChain(&dx,&surface,0));
    surface.color=true;
    dev.storage.desc.MipLevels=1;
    backend.staging.pTexture2D=&dev.storage;
    assert(!dxStageReadChain(&dx,&surface,0));
    backend.staging.pTexture2D=nullptr;
    for(unsigned generation=1;generation<=2;++generation){
        for(unsigned level=0;level<8;++level)src.data[level]=generation*100+level;
        for(unsigned level=0;level<8;++level){
            assert(dxStageReadChain(&dx,&surface,level));
            assert(dx.cReadChains==generation && ctx.copies==8*generation);
            assert(dev.storage.data[level]==generation*100+level);
        }
    }
    assert(!dxStageReadChain(&dx,&surface,8));
}
}
#endif
int main() {
#ifdef VBOX_WITH_DXMT
    mipProbe::check();
#endif
    VMSVGAHWSCREEN hw = {};
    VMSVGASCREENOBJECT s = {&hw};
    DXOUTPUTTARGET_B8G8R8X8_I texture = {};
    VMSVGAOUTPUTTARGET dst = {&texture, {1439,814}};
    ID3D11ShaderResourceView src;
    ID3D11DeviceContext1 ctx = {};
    DXDEVICE gpu = {true, &ctx};
    HwScreenUpdateVSConstants storage = {};
    hw.pVSConstantBuffer = &storage;
    SVGASignedRect full = {0,0,1439,814};
    for (unsigned i=0;i<60;++i)
        assert(dxUpdateScreenRect(&gpu,&hw,full,1439,814,full,1439,814) == S_OK);
    assert(ctx.maps == 1 && ctx.unmaps == 1 && ctx.draws == 60);
    ctx.busy = true;
    assert(dxUpdateScreenRect(&gpu,&hw,full,1439,814,full,1440,814) < 0);
    assert(!hw.fVSConstantsValid && ctx.draws == 60);
    ctx.busy = false;
    assert(dxUpdateScreenRect(&gpu,&hw,full,1439,814,full,1440,814) == S_OK);
    assert(ctx.maps == 3 && ctx.unmaps == 2 && ctx.draws == 61 && storage.srcTexcoordScaleX < 1.0f);
    auto copy = [&](SVGASignedRect r, UINT w = 1439) {
        dxOutputTargetConvert_B8G8R8X8_I(&dst, &ctx, &src, w, 814, r);
    };
    copy({0,0,1439,814}); assert(ctx.full);
    copy({-1,0,7,3}); assert(ctx.full);
    copy({0,0,1440,814}); assert(ctx.full);
    copy({0,0,8,0}); assert(ctx.full);
    copy({0,0,7,3},1440); assert(ctx.full);
    const unsigned capacity = RT_ELEMENTS(hw.aUpdates);
    hw.idxLastUpdate = capacity - 1;
    hw.u64ReadbackFence = 1;
    dxStoreScreenUpdate(nullptr, &s, {3,5,61,70});
    ++hw.u64ReadbackFence;
    hw.fReadingBack = true;
    dxStoreScreenUpdate(nullptr, &s, {5,7,9,10});
    assert(hw.cUpdates == 2 && hw.aUpdates[capacity - 1].rect.left == 3);
    dxStoreScreenUpdate(nullptr, &s, {4,6,10,11});
    dxStoreScreenUpdate(nullptr, &s, {4,6,10,11});
#ifdef VBOX_WITH_DXMT
    assert(hw.cUpdates == 2 && hw.aUpdates[0].rect.left == 4);
#else
    assert(hw.cUpdates == 4);
#endif
    SVGASignedRect ready[capacity];
    assert(dxCollectCompletedRects(&hw, ready) == 1 && ready[0].left == 3);
    dxRequeueScreenUpdates(&hw);
    assert(dxCollectCompletedRects(&hw, ready) == 0);
    assert(!hw.fReadingBack);
    for (unsigned i=0; i<hw.cUpdates; ++i)
        assert(hw.aUpdates[(hw.idxLastUpdate+i)%capacity].u64ReadbackFence == hw.u64ReadbackFence);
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
    // One map for two disjoint regions. Test row padding, clipping and retry.
    for (UINT stride : {8u, 12u}) {
        uint32_t gpu[48], cpu[32];
        for (unsigned i=0; i<48; ++i) gpu[i]=100+i;
        for (auto &v : cpu) v=0;
        DXOUTPUTTARGET_B8G8R8X8_I staging = {gpu};
        VMSVGAOUTPUTTARGET target = {&staging, {8,4,cpu}};
        SVGASignedRect regions[] = {{-2,1,8,3}, {6,3,12,5}};
        ID3D11DeviceContext1 device = {};
        device.pitch = stride * 4;
#ifdef VBOX_WITH_DXMT
        device.busy = true;
        assert(dxOutputTargetReadback_B8G8R8X8_I(&target,&device,regions,2,nullptr) == VINF_TRY_AGAIN);
        assert(device.maps == 1 && !device.unmaps);
        for (auto v : cpu) assert(!v);
        device.busy = false;
        device.maps = 0;
#endif
        assert(dxOutputTargetReadback_B8G8R8X8_I(&target,&device,regions,2,nullptr) == VINF_SUCCESS);
        assert(device.maps == 1 && device.unmaps == 1);
        for (unsigned y=0; y<4; ++y)
            for (unsigned x=0; x<8; ++x)
                assert(cpu[8*y+x] == ((y==1 || y==2 || (y==3 && x>=6)) ? gpu[stride*y+x] : 0));
    }
#ifdef VBOX_WITH_DXMT
    // VRAM already contains CPU writes. Even a merged GPU copy must
    // retain all the intervening pixels, including on a wrapped ring.
    hw={};s.offVRAM=0;hw.cHwScreenWidth=401;hw.cHwScreenHeight=2;
    hw.idxLastUpdate=capacity-1;hw.u64ReadbackFence=1;
    auto &clips=hw.vramClips;
    assert(clips.init(401,2));
    // A long run of adjacent strips must stay a single CPU copy.
    for(int i=0;i<300;i++) clips.add({i,0,i+1,1});
    assert(!clips.pending().fMasked && clips.pending().cRects==1 && clips.pending().aRects[0].right==300);
    clips.add({0,1,100,2}); // L: never expose the missing lower right.
    assert(clips.pending().cRects==2);
    clips.add({100,1,300,2});
    assert(clips.pending().cRects==1 && clips.pending().aRects[0].bottom==2);
    clips.pending().clear();
    for(int i=0;i<200;++i) dxStoreScreenUpdate(nullptr,&s,{2*i,0,2*i+1,1});
    clips.submit();
    assert(hw.cUpdates<200 && clips.submitted().fMasked);
    const auto &maskBounds=clips.submitted().maskBounds;
    assert(!maskBounds.left && !maskBounds.top && maskBounds.right==399 && maskBounds.bottom==1);
    ++hw.u64ReadbackFence;
    // More than 2048 overlapping draws must remain in the newer GPU batch.
    for(int i=0;i<4097;++i) dxStoreScreenUpdate(nullptr,&s,{i%200*2,0,i%200*2+1,1});
    dxStoreScreenUpdate(nullptr,&s,{1,1,401,2});
    assert(clips.pending().fMasked);
    uint32_t gpuPixels[808]={},visible[802];
    for(auto &v:visible) v=0x11223344;
    DXOUTPUTTARGET_B8G8R8X8_I staging={gpuPixels};
    VMSVGAOUTPUTTARGET target={&staging,{401,2,visible}};
    ID3D11DeviceContext1 device={};device.pitch=404*4;
    SVGASignedRect area{0,0,401,2};
    auto publish=[&](){
        assert(dxOutputTargetReadback_B8G8R8X8_I(&target,&device,&clips.submitted().maskBounds,1,clips.submitted().pbMask)==VINF_SUCCESS);
        clips.submitted().clear();
    };
    publish();
    for(unsigned i=0;i<802;++i) assert(visible[i]==((i<400 && i%2==0) ? 0u : 0x11223344u));
    clips.submit();
    for(auto &v:gpuPixels) v=77;
    publish();
    for(unsigned i=0;i<802;++i) assert(visible[i]==((i>=402 || (i<400 && i%2==0)) ? 77u : 0x11223344u));
    for(int i=0;i<3000;i++) clips.add(area);
    assert(clips.pending().cRects==1 && !clips.pending().fMasked);
    clips.pending().clear();
    // A failed transfer combines two disjoint masked generations, without
    // resurrecting bits left by a previous generation.
    for(int i=0;i<40;++i) clips.add({i*3,0,i*3+1,1});
    clips.submit();
    for(int i=0;i<40;++i) clips.add({i*3,1,i*3+1,2});
    clips.requeue();clips.submit();
    for(auto &v:visible) v=0;
    publish();
    for(unsigned i=0;i<802;++i) assert(visible[i]==((i%401<120 && i%401%3==0) ? 77u : 0u));
    std::free(clips.aBatches[0].pbMask);
    s.offVRAM=UINT32_MAX;
    hw = {};
    hw.u64ReadbackFence = UINT64_MAX;
    hw.cHwScreenWidth = 1920;
    hw.cHwScreenHeight = 1080;
    hw.idxLastUpdate = capacity - 2;
    dxStoreScreenUpdate(nullptr,&s,{0,0,8,8});
    dxStoreScreenUpdate(nullptr,&s,{1900,1060,1920,1080});
    assert(dxUseSparseReadback(&hw,dxReadbackBounds(&hw)));
    dxStoreScreenUpdate(nullptr,&s,{0,0,1920,1080});
    assert(hw.cUpdates == 1 && !dxUseSparseReadback(&hw,dxReadbackBounds(&hw)));
    hw.u64ReadbackFence = 1; // Wrap and skip zero.
    hw.fReadingBack = true;
    for (int x=0; x<1000; x+=5)
        dxStoreScreenUpdate(nullptr,&s,{x,10,x+2,12});
    assert(hw.cUpdates <= 1 + capacity/2);
    assert(dxCollectCompletedRects(&hw,ready)==1 && ready[0].right==1920);
    for (int x=0; x<1000; x+=5) {
        bool found=false;
        for (unsigned i=1; i<hw.cUpdates; ++i) {
            auto &r=hw.aUpdates[(hw.idxLastUpdate+i)%capacity].rect;
            if (r.left<=x && r.right>=x+2 && r.top<=10 && r.bottom>=12) found=true;
        }
        assert(found);
    }
    dxStoreScreenUpdate(nullptr,&s,{0,0,1920,1080});
    assert(hw.cUpdates==2 && dxCollectCompletedRects(&hw,ready)==1);

    // Before any full draw, fill two disjoint generations and fail the transfer.
    hw = {};
    hw.idxLastUpdate = capacity - 3;
    hw.u64ReadbackFence = 1;
    hw.cHwScreenWidth = 1920;
    hw.cHwScreenHeight = 1080;
    for (int y : {1, 5}) {
        for (int x=0; x<1000; x+=5)
            dxStoreScreenUpdate(nullptr,&s,{x,y,x+2,y+2});
        ++hw.u64ReadbackFence;
        hw.fReadingBack=true;
    }
    assert(hw.cUpdates==capacity);
    dxRequeueScreenUpdates(&hw);
    ++hw.u64ReadbackFence;
    hw.fReadingBack=true;
    assert(dxCollectCompletedRects(&hw,ready)==capacity);
    for (int y : {1, 5})
        for (int x=0; x<1000; x+=5) {
            bool found=false;
            for (auto &r : ready)
                if (r.left<=x && r.right>=x+2 && r.top<=y && r.bottom>=y+2) found=true;
            assert(found);
        }
    // All entries submitted, no sleep, no polling and no lost update.
    auto submitted = hw;
    for (int x=0; x<1000; x+=5)
        dxStoreScreenUpdate(nullptr,&s,{x,20,x+2,22});
    assert(hw.fOverflow && hw.cUpdates==capacity);
    assert(!memcmp(hw.aUpdates,submitted.aUpdates,sizeof(hw.aUpdates)));
    auto retry=hw;
    dxRequeueScreenUpdates(&retry);
    assert(!retry.fOverflow && dxCollectCompletedRects(&retry,ready)==0);
    auto &merged=retry.aUpdates[retry.idxLastUpdate].rect;
    assert(merged.left==0 && merged.right>=997 && merged.bottom==22);
    hw.cUpdates=0;
    dxDrainScreenOverflow(&hw);
    assert(!hw.fOverflow && hw.cUpdates==1);
    auto &extra=hw.aUpdates[hw.idxLastUpdate];
    assert(extra.u64ReadbackFence==hw.u64ReadbackFence && extra.rect.left==0 && extra.rect.right==997);
    assert(extra.rect.top==20 && extra.rect.bottom==22);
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
        hw.idxLastUpdate = rng()%capacity;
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
