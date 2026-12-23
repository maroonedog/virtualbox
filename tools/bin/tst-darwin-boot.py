"""Compare the fork's #17 and current macOS framebuffer code on the same Qt raster device."""
from pathlib import Path
import argparse
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src/VBox/Devices/Graphics/testcase'))
from svga_display_baseline import BASE, reference

UI = Path('src/VBox/Frontends/VirtualBox/src/runtime/UIFrameBuffer.cpp')


def paint_code(source, namespace):
    def function(marker):
        i = source.index(marker)
        return source[i:source.index('\n}', i) + 2]

    code = ['namespace ' + namespace + ' {']
    if 'static bool macSmoothDouble(' in source:
        start = source.index("/* Exact 2x smooth scaling.")
        code.append(source[start:source.index("static bool patchSmoothDouble(", start)])
    if 'struct UIMacScaleDamage' in source:
        code.append(function('struct UIMacScaleDamage') + ';')
        for name in ('static void copyOpaqueBand(', 'static bool drawOpaqueBands(', 'static bool patchSmoothDouble('):
            code.append(function(name))
    else:
        code.append('struct UIMacScaleDamage {};')
    code.append(HARNESS)
    if 'static void drawScaledGuestImage(' in source:
        code.append(function('static void drawScaledGuestImage('))
    for marker in ('void UIFrameBufferPrivate::paintDefault(',
                   'Qt::TransformationMode UIFrameBufferPrivate::transformationMode(',
                   'void UIFrameBufferPrivate::eraseImageRect(',
                   'void UIFrameBufferPrivate::drawImageRect(',
                   'int UIFrameBufferPrivate::roundNumberUpToNearest('):
        code.append(function(marker))
    return '\n'.join(code + ['}'])


HEADERS = r"""
#include <QtGui/QGuiApplication>
#include <QtGui/QPaintEvent>
#include <QtGui/QPainter>
#include <QtGui/QPixmap>
#include <QtGui/QImage>
#include <QtGui/QRegion>
#include <algorithm>
#include <atomic>
#include <mutex>
#include <functional>
# if defined(__aarch64__)
#  include <arm_neon.h>
# elif defined(__SSE2__) || defined(_M_X64)
#  include <emmintrin.h>
# endif
#include <cstring>
#include <random>
#include <vector>
#include <cstdint>
#include <chrono>
static uint64_t RTTimeNanoTS() { return std::chrono::steady_clock::now().time_since_epoch().count(); }
#include <cmath>
#include <cstdio>
#include <cstdlib>
#define VBOX_WS_MAC
enum ScalingOptimizationType { Auto, ScalingOptimizationType_Performance };
enum ViewType { UIVisualStateType_Scale, UIVisualStateType_Normal,
                UIVisualStateType_Fullscreen, UIVisualStateType_Seamless };

// The QImage stands in for the window backing store. No pointer overlay.
struct View {
    QImage *dst;
    ViewType type;
    bool unscaled = false;
    int contentsX() const { return 0; }
    int contentsY() const { return 0; }
    ViewType visualStateType() const { return type; }
    QImage *viewport() { return dst; }
    View *uimachine() { return this; }
    bool isHidingHostPointer() const { return false; }
    bool isValidPointerShapePresent() const { return false; }
    bool isValidCursorPositionPresent() const { return false; }
    bool isMouseIntegrated() const { return false; }
    bool isMouseSupportsAbsolute() const { return false; }
    QPixmap cursorShapePixmap() const { return {}; }
};
"""

HARNESS = r"""
struct UIFrameBufferPrivate {
    View *m_pMachineView;
    QImage m_image;
    QSize size;
    ScalingOptimizationType policy;
    QRect m_cursorRectangle;
    QRegion m_syncVisibleRegion;
    std::atomic<uint64_t> m_uImageGeneration{1};
    std::mutex m_notifyMutex;
    UIMacScaleDamage m_scaleDamage;
    uint64_t m_cFractionalPatches = 0, m_cNormalizedPixels = 0;
    uint64_t m_cSmoothDoubles = 0, m_cPatchedScales = 0, m_cOpaqueDoubles = 0, m_cOpaqueCopies = 0;
    QImage m_scaledFrame;
    uint64_t m_uScaledGeneration = 0, m_nsScaling = 0, m_cScales = 0, m_cScaleHits = 0;
    Qt::TransformationMode m_scaledMode = Qt::FastTransformation;
    QSize scaledSize() const { return size; }
    double devicePixelRatio() const { return m_pMachineView->dst->devicePixelRatio(); }
    bool useUnscaledHiDPIOutput() const { return m_pMachineView->unscaled; }
    double scaleFactor() const { return 1.0; }
    ScalingOptimizationType scalingOptimizationType() const { return policy; }
    int smallestDenominator() const { return -1; }
    void lock() {}
    void unlock() {}
    void paintDefault(QPaintEvent *);
    static int roundNumberUpToNearest(int, int, bool);
    static Qt::TransformationMode transformationMode(ScalingOptimizationType, double = 0);
    static void eraseImageRect(QPainter &, const QRect &, double);
    static void drawImageRect(QPainter &, const QImage &, const QRect &, int, int, double);
};
"""

def runtime_function(filename, marker):
    code = (ROOT / UI.parent / filename).read_text(encoding="utf-8")
    start = code.index(marker)
    return code[start:code.index("\n}", start) + 2]


CASES = r"""
namespace notify {
struct Frame {
    QSize src, scaled;
    bool unscaled;
    double dpr;
    double scaleFactor() const {return 1.;}
    QSize scaledSize() const {return scaled;}
    double devicePixelRatio() const {return dpr;}
    bool useUnscaledHiDPIOutput() const {return unscaled;}
    int width() const {return src.width();}
    int height() const {return src.height();}
    ScalingOptimizationType scalingOptimizationType() const {return Auto;}
};
struct UIMachineView {
    Frame fb;
    QRect bounds, event;
    Frame *frameBuffer(){return &fb;}
    int contentsX() const {return 0;}
    int contentsY() const {return 0;}
    ViewType visualStateType() const {return UIVisualStateType_Scale;}
    UIMachineView *viewport(){return this;}
    QRect rect() const {return bounds;}
    void update(QRect r){event=r;}
    void sltHandleNotifyUpdate(int,int,int,int);
};
""" + runtime_function("UIMachineView.cpp", "void UIMachineView::sltHandleNotifyUpdate(") + r"""
struct QTimer {
    static inline std::function<void()> pending;
    static inline int calls=0;
    template<class T> static void singleShot(int ms,Qt::TimerType,T*,std::function<void()> cb) {
        if (ms!=100) std::abort();
        ++calls; pending=cb;
    }
};
struct UIMachineLogic {
    UIMachineView *view;
    bool m_fDockScheduled=false, m_fIsDockIconEnabled=true, m_pDockIconPreview=true;
    int m_cDockRequests=0, draws=0;
    bool isMachineWindowsCreated() const {return true;}
    UIMachineView *dockPreviewView(){return view;}
    bool isRunning() const {return true;}
    UIMachineLogic *uimachine(){return this;}
    void updateDockIcon(){++draws;}
    void requestDockPreview(UIMachineView*);
};
""" + runtime_function("UIMachineLogic.cpp", "void UIMachineLogic::requestDockPreview(") + r"""
}

static constexpr QRgb sentinel = 0xfffb00fd;
template<class Frame>
QImage draw(const QImage &src, QSize size, int dpr, bool partial, ViewType mode,
            ScalingOptimizationType policy)
{
    QImage dst(size * dpr, QImage::Format_ARGB32_Premultiplied);
    dst.setDevicePixelRatio(dpr);
    dst.fill(sentinel);
    View view{&dst, mode};
    Frame fb{&view, src, mode == UIVisualStateType_Scale ? size : QSize(), policy};
    auto paint = [&](QRect rect) {
        QPaintEvent event(rect);
        fb.paintDefault(&event);
    };
    if (partial) {
        const int x = size.width()/2+7, y = size.height()/2-3;
        paint({0,0,x,y});
        paint({x,y,size.width()-x,size.height()-y});
        paint({0,y,x,size.height()-y});
        paint({x,0,size.width()-x,y});
    } else
        paint(QRect(QPoint(), size));
    return dst;
}

/* Time whole paint events on the same Qt raster backend. Timing is
 * diagnostic, not a pass/fail criterion on shared CI machines. */
#ifdef VBOX_PAINT_BENCHMARK
/* Exercise the production notification projection, including a window
 * just one logical pixel wider than the guest and sparse cursor damage. */
static int benchDamage(bool sparse)
{
    QSize size(1280,720), window(sparse?1280:1281,720);
    QImage src(size,QImage::Format_RGB32), a(window*2,QImage::Format_ARGB32_Premultiplied), b(a.size(),a.format());
    std::mt19937 rng(3412);
    for(int y=0;y<size.height();++y) for(int x=0;x<size.width();++x)
        reinterpret_cast<QRgb*>(src.scanLine(y))[x]=rng();
    a.setDevicePixelRatio(2); b.setDevicePixelRatio(2);
    View va{&a,UIVisualStateType_Scale},vb{&b,UIVisualStateType_Scale};
    const auto policy=sparse?ScalingOptimizationType_Performance:Auto;
    before::UIFrameBufferPrivate oldFrame{&va,src,window,policy};
    after::UIFrameBufferPrivate newFrame{&vb,src,window,policy};
    notify::UIMachineView view{{size,window,false,2},QRect(QPoint(),window),{}};
    QPaintEvent full(view.bounds);
    oldFrame.paintDefault(&full); newFrame.paintDefault(&full);
    uint64_t pixels=newFrame.m_cNormalizedPixels;
    std::vector<double> samples[2];
    for(int i=0;i<68;++i) {
        const QRect r((i*23)%1024,(i*13)%528,256,192);
        QRegion region;
        if(sparse)
            region=QRegion(0,0,32,32)+QRect(1248,688,32,32);
        else {
            auto update=[&](auto &f){
                for(int y=r.top();y<=r.bottom();++y)
                    for(int x=r.left();x<=r.right();++x)
                        reinterpret_cast<QRgb*>(f.m_image.scanLine(y))[x]^=0x71c4a7f5U;
                f.m_scaleDamage.add(r.x(),r.y(),r.width(),r.height());
                ++f.m_uImageGeneration;
            };
            update(oldFrame); update(newFrame);
            view.sltHandleNotifyUpdate(r.x(),r.y(),r.width(),r.height());
            region=view.event;
        }
        QPaintEvent ev(region);
        for(int j=0;j<2;++j) {
            int k=(i+j)%2;
            auto start=std::chrono::steady_clock::now();
            if(k) newFrame.paintDefault(&ev); else oldFrame.paintDefault(&ev);
            double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
            if(i>=7)samples[k].push_back(ms);
        }
        if(a!=b || oldFrame.m_scaledFrame!=newFrame.m_scaledFrame) return 27;
    }
    if(sparse && newFrame.m_cNormalizedPixels-pixels!=68*2048) return 28;
    if(!sparse && newFrame.m_cFractionalPatches!=68) return 29;
    for(auto &v:samples)std::sort(v.begin(),v.end());
    std::printf("%s median %.3f -> %.3f ms, p90 %.3f -> %.3f ms\n",sparse?"Fast 2x disjoint":"Smooth 2562x1440 patch",
                samples[0][30],samples[1][30],samples[0][54],samples[1][54]);
    return 0;
}

static int benchmark(int width, int height, bool smooth, bool partial, int dpr)
{
    QImage src(width,height,QImage::Format_RGB32);
    std::mt19937 rng(604);
    for(int y=0;y<height;y++) for(int x=0;x<width;x++)
        reinterpret_cast<QRgb *>(src.scanLine(y))[x]=rng();
    QImage a(src.size()*dpr,QImage::Format_ARGB32_Premultiplied), b(a.size(),a.format());
    a.fill(sentinel); b.fill(sentinel);
    a.setDevicePixelRatio(dpr); b.setDevicePixelRatio(dpr);
    View va{&a,UIVisualStateType_Scale}, vb{&b,UIVisualStateType_Scale};
    const auto policy=smooth?Auto:ScalingOptimizationType_Performance;
    before::UIFrameBufferPrivate oldFrame{&va,src,src.size(),policy};
    after::UIFrameBufferPrivate newFrame{&vb,src,src.size(),policy};
    QPaintEvent full(src.rect());
    oldFrame.paintDefault(&full);
    newFrame.paintDefault(&full);
    std::vector<double> samples[2];
    for(int i=0;i<68;++i) {
        QRect dirty=partial?QRect((i*13)%(width-256),(i*7)%(height-192),256,192):src.rect();
        QPaintEvent ev(dirty.adjusted(-1,-1,1,1).intersected(src.rect()));
        QRgb value=rng();
        for(QImage *im : {&oldFrame.m_image,&newFrame.m_image})
            for(int y=dirty.top(); y<=dirty.bottom(); ++y)
            {
                auto *p=reinterpret_cast<QRgb *>(im->scanLine(y));
                for(int x=dirty.left();x<=dirty.right();++x)
                    p[x]^=value;
            }
        oldFrame.m_scaleDamage.add(dirty.x(),dirty.y(),dirty.width(),dirty.height());
        newFrame.m_scaleDamage.add(dirty.x(),dirty.y(),dirty.width(),dirty.height());
        ++oldFrame.m_uImageGeneration;
        ++newFrame.m_uImageGeneration;
        for(int j=0;j<2;++j) {
            int k=(i+j)%2;
            auto t=std::chrono::steady_clock::now();
            if(k) newFrame.paintDefault(&ev); else oldFrame.paintDefault(&ev);
            double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-t).count();
            if(i>=7) samples[k].push_back(ms);
        }
        if(a!=b) return 9;
    }
    if(smooth && newFrame.m_cSmoothDoubles!=(partial ? 1u : 69u)) return 12;
    if(smooth && (newFrame.m_cPatchedScales!=(partial ? 68u : 0u)
                  || oldFrame.m_cPatchedScales!=newFrame.m_cPatchedScales)) return 10;
    if((smooth || dpr==1 ? newFrame.m_cOpaqueCopies : newFrame.m_cOpaqueDoubles)!=(partial ? 1u : 69u)) return 11;
    for(auto &v:samples)std::sort(v.begin(),v.end());
    std::printf("%dx%d DPR%d %s: median %.3f -> %.3f ms, p90 %.3f -> %.3f ms\n",
                width,height,dpr,smooth ? (partial?"smooth 256x192":"smooth full") : (partial?"fast 256x192":"fast full"),
                samples[0][30],samples[1][30],samples[0][54],samples[1][54]);
    return 0;
}
#endif

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    {
        notify::UIMachineView a{}, b{};
        notify::UIMachineLogic logic{&a};
        for(int i=0;i<60;++i) {
            logic.requestDockPreview(&b);
            logic.requestDockPreview(&a);
            if(i%6==5) notify::QTimer::pending();
        }
        if(logic.m_cDockRequests!=60 || notify::QTimer::calls!=10 || logic.draws!=10) return 22;
        logic.requestDockPreview(&a);
        logic.m_fIsDockIconEnabled=false;
        notify::QTimer::pending();
        if(logic.draws!=10 || logic.m_fDockScheduled) return 23;
        std::puts("Dock: 60 paints -> 10 callbacks (simulated 100 ms ticks), disable OK");
    }
    {
        std::mt19937 rng(8733);
        QSize srcSize(320,180);
        for (QSize target : {QSize(320,180),QSize(321,181),QSize(400,225),QSize(477,281),QSize(639,359),
                             QSize(640,360),QSize(642,360),QSize(896,923),QSize(1439,814)}) {
            for (int mode : {0,1,2}) {
                const bool unscaled=mode==2;
                const int dpr=mode?2:1;
                if (target==srcSize || target.width()%dpr || target.height()%dpr) continue;
                const QSize logical=target/dpr;
                QImage src(srcSize,QImage::Format_RGB32), dst(target,QImage::Format_ARGB32_Premultiplied);
                for(int y=0;y<src.height();++y) for(int x=0;x<src.width();++x)
                    reinterpret_cast<QRgb *>(src.scanLine(y))[x]=rng();
                dst.setDevicePixelRatio(dpr);
                const QSize scaled=unscaled?target:(logical==srcSize?QSize():logical);
                View v{&dst,UIVisualStateType_Scale,unscaled};
                after::UIFrameBufferPrivate fb{&v,src,scaled,Auto};
                notify::UIMachineView view{{srcSize,scaled,unscaled,double(dpr)},QRect(QPoint(),logical),{}};
                QPaintEvent full(view.bounds);
                fb.paintDefault(&full);
                for(int i=0;i<40;i++){
                    QRect r(int(rng()%320),int(rng()%180),1+int(rng()%25),1+int(rng()%24));
                    if(i==0) r=QRect(70,88,1,1);
                    if(i==1) r=QRect(319,179,1,1);
                    if(i==2) r=QRect(0,0,1,1);
                    r &= src.rect();
                    for(int y=r.top();y<=r.bottom();++y) for(int x=r.left();x<=r.right();++x)
                        reinterpret_cast<QRgb *>(fb.m_image.scanLine(y))[x]=rng();
                    fb.m_scaleDamage.add(r.x(),r.y(),r.width(),r.height());
                    ++fb.m_uImageGeneration;
                    view.sltHandleNotifyUpdate(r.x(),r.y(),r.width(),r.height());
                    QPaintEvent patch(view.event);
                    fb.paintDefault(&patch);
                    auto expected=fb.m_image.scaled(target,Qt::IgnoreAspectRatio,Qt::SmoothTransformation);
                    if (fb.m_scaledFrame!=expected || (fb.m_cFractionalPatches+fb.m_cPatchedScales)!=uint64_t(i+1)) {
                        std::printf("bad patch %dx%d dpr%d i=%d count=%llu\n",target.width(),target.height(),dpr,i,
                                    (unsigned long long)fb.m_cFractionalPatches);return 24;
                    }
                    for(int y=0;y<target.height();++y) for(int x=0;x<target.width();++x)
                        if(dst.pixel(x,y)!=(expected.pixel(x,y)|0xff000000u)) {
                            std::printf("stale display %dx%d dpr%d i=%d at %d,%d\n",target.width(),target.height(),dpr,i,x,y);
                            return 25;
                        }
                }
            }
        }
        std::puts("Fractional scaling and notify-to-display comparison passed");
    }
#ifdef VBOX_PAINT_BENCHMARK
    for(bool sparse : {false,true})
        if(int rc=benchDamage(sparse)) return rc;
    for (QSize size : {QSize(1280,720), QSize(1920,1080)})
        if (int rc=benchmark(size.width(),size.height(),false,false,1))
            return rc;
    for (bool smooth : {false,true})
        for (QSize size : {QSize(1280,720), QSize(1920,1080)})
            for (bool partial : {false,true})
                if (int rc=benchmark(size.width(),size.height(),smooth,partial,2))
                    return rc;
#endif
    {
        QImage src(40, 33, QImage::Format_RGB32), dst(71, 54, QImage::Format_ARGB32_Premultiplied);
        src.fill(Qt::red);
        View view{&dst, UIVisualStateType_Scale};
        after::UIFrameBufferPrivate fb{&view, src, dst.size(), Auto};
        QPaintEvent event(dst.rect());
        fb.paintDefault(&event);
        fb.paintDefault(&event);
        if (fb.m_cScales != 1 || fb.m_cScaleHits != 1 || dst.pixelColor(4,4) != QColor(Qt::red))
            return 2;
        fb.m_image.fill(Qt::green);
        ++fb.m_uImageGeneration;
        fb.paintDefault(&event);
        if (fb.m_cScales != 2 || dst.pixelColor(4,4) != QColor(Qt::green))
            return 3;
        fb.policy = ScalingOptimizationType_Performance;
        fb.paintDefault(&event);
        if (fb.m_cScales != 3)
            return 4;
    }
    /* Compare all channels on padded scan lines, including SIMD tails,
       single-pixel edges, buffer reuse, resize and an outstanding snapshot. */
    {
        std::mt19937 rng(4421);
        QImage cache;
        int compared=0;
        for (int w : {1,2,3,4,5,6,7,8,9,15,16,17,31,32,33,641,1280,1920})
            for (int h : {1,2,3,11}) {
                const int pitch=w+7;
                std::vector<QRgb> data(pitch*h);
                QImage src(reinterpret_cast<uchar *>(data.data()),w,h,pitch*4,QImage::Format_RGB32);
                for (int i=0;i<3;++i) {
                    for(auto &pixel:data) pixel=rng();
                    QImage snapshot=i==2 ? cache : QImage();
                    QImage saved=snapshot.copy();
                    const auto *previous=cache.constBits();
                    if(!after::macSmoothDouble(cache,src)) return 13;
                    if(i==1 && previous!=cache.constBits()) return 14;
                    if(i==2 && snapshot!=saved) return 15;
                    auto expected=src.scaled(src.size()*2,Qt::IgnoreAspectRatio,Qt::SmoothTransformation);
                    if(cache.size()!=expected.size() || cache.format()!=expected.format()) return 16;
                    for(int y=0; y<expected.height(); ++y)
                        if(std::memcmp(cache.constScanLine(y),expected.constScanLine(y),size_t(w)*8)) return 17;
                    if (i==2) {
                        const int x=w/2, y=h/2;
                        data[y*pitch+x]^=0xff375a31u;
                        if(!after::macSmoothDouble(cache,src,QRect(x,y,1,1))) return 19;
                        expected=src.scaled(src.size()*2, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
                        for(int row=0;row<expected.height();++row)
                            if(std::memcmp(cache.constScanLine(row),expected.constScanLine(row),size_t(w)*8)) return 20;
                        if(after::macSmoothDouble(cache,src,QRect(x,y,w+1,h+1))) return 21;
                    }
                    ++compared;
                }
            }
        if(after::macSmoothDouble(cache,QImage(12,10,QImage::Format_ARGB32))) return 18;
        std::printf("%d smooth 2x images match Qt byte for byte, including padded rows and SIMD tails\n",compared);
    }
    /* Compare incremental updates with a fresh full rescale, including
       source edges and an odd final band. Verify the fast path also
       preserves a hole in the clip and normalizes the unused X byte. */
    {
        QImage src(641, 359, QImage::Format_RGB32);
        std::mt19937 rng(1337);
        for (int y=0; y<src.height(); ++y)
            for (int x=0; x<src.width(); ++x)
                reinterpret_cast<QRgb *>(src.scanLine(y))[x] = rng();
        QImage dst(src.size()*2, QImage::Format_ARGB32_Premultiplied);
        View view{&dst, UIVisualStateType_Scale};
        after::UIFrameBufferPrivate fb{&view, src, dst.size(), Auto};
        QPaintEvent event(dst.rect());
        fb.paintDefault(&event);
        for (int i=0; i<60; ++i) {
            QRect r(int(rng()%641),int(rng()%359),int(rng()%130)+1,int(rng()%90)+1);
            if (!i) r=QRect(0,0,1,1);
            if (i==1) r=QRect(640,358,1,1);
            r &= src.rect();
            for (int y=r.top(); y<=r.bottom(); ++y)
                for (int x=r.left(); x<=r.right(); ++x)
                    reinterpret_cast<QRgb *>(fb.m_image.scanLine(y))[x] = rng();
            fb.m_scaleDamage.add(r.x(),r.y(),r.width(),r.height());
            ++fb.m_uImageGeneration;
            fb.paintDefault(&event);
            QImage expected=fb.m_image.scaled(dst.size(), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
            if (fb.m_scaledFrame != expected || fb.m_cPatchedScales!=uint64_t(i+1))
                return 5;
        }
        fb.m_scaleDamage.add(0,0,641,359);
        ++fb.m_uImageGeneration;
        fb.paintDefault(&event);
        if (fb.m_cPatchedScales!=60 || fb.m_scaledFrame!=fb.m_image.scaled(dst.size(),Qt::IgnoreAspectRatio,Qt::SmoothTransformation))
            return 6;
        dst.fill(sentinel);
        fb.policy=ScalingOptimizationType_Performance;
        QRegion region=QRegion(QRect(11,3,1261,715))-QRect(88,100,127,33);
        QPaintEvent clipped(region);
        fb.paintDefault(&clipped);
        if (fb.m_cOpaqueDoubles!=1) return 7;
        for(int y=0;y<dst.height();++y) for(int x=0;x<dst.width();++x){
            QRgb const expected=region.contains(QPoint(x,y)) ? fb.m_image.pixel(x/2,y/2)|0xff000000u : sentinel;
            if(dst.pixel(x,y)!=expected) return 8;
        }
        fb.policy=Auto;
        fb.paintDefault(&event);
        const QRegion corners=QRegion(0,0,8,8)+QRect(1274,710,8,8);
        QPaintEvent disjoint(corners);
        auto processed=fb.m_cNormalizedPixels;
        const auto patches=fb.m_cPatchedScales;
        for(QPoint p : {QPoint(0,0),QPoint(640,358)}) {
            fb.m_image.setPixel(p,0xffabcdef);
            fb.m_scaleDamage.add(p.x(),p.y(),1,1);
            ++fb.m_uImageGeneration;
        }
        fb.paintDefault(&disjoint);
        if(fb.m_cPatchedScales!=patches+1 || fb.m_cNormalizedPixels-processed!=128
           || fb.m_scaledFrame!=fb.m_image.scaled(dst.size(),Qt::IgnoreAspectRatio,Qt::SmoothTransformation)) return 30;
        std::puts("60 smooth 2x patches, full invalidation and clipped opaque 2x paint passed");
    }
    int cases = 0, differences = 0, blank = 0, incomplete = 0, alphaLoss = 0;
    struct Scenario { int w,h,ow,oh; ViewType mode; };
    for (Scenario s : {Scenario{640,480,640,480,UIVisualStateType_Normal},
                       {800,600,800,600,UIVisualStateType_Normal},
                       {800,600,1439,814,UIVisualStateType_Scale},
                       {1024,768,1439,814,UIVisualStateType_Scale},
                       {1439,814,1439,814,UIVisualStateType_Scale},
                       {800,600,1280,720,UIVisualStateType_Scale}}) {
        for (bool bgrx : {false,true}) {
            // Nonzero RGB everywhere. The unused high byte of guest XRGB
            // pixels can be zero. Write bytes directly, without QRgb conversion.
            QImage src(s.w,s.h,QImage::Format_RGB32);
            for (int y=0; y<s.h; ++y) {
                auto *row = reinterpret_cast<QRgb *>(src.scanLine(y));
                for (int x=0; x<s.w; ++x)
                    row[x] = (bgrx ? 0u : 0xff000000u) | 0x00400000u
                           | (((y*13+x*3)%223+16)<<8) | ((x*17+y*7)%223+16);
            }
            for (int dpr : {1,2})
                for (bool partial : {false,true})
                    for (auto policy : {Auto, ScalingOptimizationType_Performance}) {
                        const QSize size(s.ow,s.oh);
                        QImage a = draw<before::UIFrameBufferPrivate>(src,size,dpr,partial,s.mode,policy);
                        QImage b = draw<after::UIFrameBufferPrivate>(src,size,dpr,partial,s.mode,policy);
                        ++cases;
                        int changed=0, rgb=0, missing=0, black=0, transparent=0, oldTransparent=0;
                        for (int y=0; y<a.height(); ++y) {
                            auto *p = reinterpret_cast<const QRgb *>(a.constScanLine(y));
                            auto *q = reinterpret_cast<const QRgb *>(b.constScanLine(y));
                            for (int x=0; x<a.width(); ++x) {
                                changed += p[x] != q[x];
                                rgb += (p[x] & 0xffffff) != (q[x] & 0xffffff);
                                missing += q[x] == sentinel;
                                black += !(q[x] & 0xffffff);
                                transparent += qAlpha(q[x]) != 255;
                                oldTransparent += qAlpha(p[x]) != 255;
                                if (p[x] == sentinel) return 2;
                            }
                        }
                        differences += changed != 0;
                        blank += black == a.width()*a.height();
                        incomplete += missing != 0;
                        alphaLoss += transparent != 0;
                        if (changed || missing || black || transparent)
                            std::printf("%dx%d->%dx%d DPR=%d partial=%d fast=%d X=0:%d changed=%d rgb=%d missing=%d black=%d transparent=%d->%d\n",
                                s.w,s.h,s.ow,s.oh,dpr,partial,policy==ScalingOptimizationType_Performance,
                                bgrx,changed,rgb,missing,black,oldTransparent,transparent);
                    }
        }
    }
    std::printf("Mac framebuffer comparison: %d cases, %d different frames, %d black, %d incomplete, %d with transparent pixels\n",
                cases,differences,blank,incomplete,alphaLoss);
    return differences || blank || incomplete || alphaLoss || cases!=96;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qt', type=Path, help='Homebrew qtbase prefix')
    parser.add_argument('--benchmark', action='store_true',
                        help='Compare timings with the local pre-change paint implementation (7eed775).')
    args = parser.parse_args()
    frameworks = args.qt / 'lib'
    baseline = BASE
    if args.benchmark:
        baseline = '7eed775785c7b2c42634c78806f7d33f40a19399'
        old = subprocess.check_output(['git', 'show', f'{baseline}:{UI.as_posix()}'], cwd=ROOT, encoding='utf-8')
    else:
        old = reference(UI)
    code = '\n'.join(('#define VBOX_PAINT_BENCHMARK' if args.benchmark else '',
                      HEADERS, paint_code(old, 'before'),
                      paint_code((ROOT / UI).read_text(encoding='utf-8'), 'after'), CASES))
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'framebuffer.cpp'
        src.write_text(code, encoding='utf-8')
        exe = src.with_suffix('')
        subprocess.run(['xcrun', 'clang++', '-std=c++17', '-O2', '-F', str(frameworks),
                        '-framework', 'QtCore', '-framework', 'QtGui',
                        '-Wl,-rpath,' + str(frameworks), str(src), '-o', str(exe)], check=True)
        print(f'Comparing macOS paintDefault against {baseline}', flush=True)
        subprocess.run([str(exe)], check=True, timeout=120,
                       env=dict(os.environ, QT_QPA_PLATFORM='offscreen',
                                QT_PLUGIN_PATH=str(args.qt / 'share/qt/plugins')))


if __name__ == '__main__':
    main()
