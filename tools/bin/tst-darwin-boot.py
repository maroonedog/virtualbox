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

    code = ['namespace ' + namespace + ' {', HARNESS]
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
    QImage m_scaledFrame;
    uint64_t m_uScaledGeneration = 0, m_nsScaling = 0, m_cScales = 0, m_cScaleHits = 0;
    Qt::TransformationMode m_scaledMode = Qt::FastTransformation;
    QSize scaledSize() const { return size; }
    double devicePixelRatio() const { return m_pMachineView->dst->devicePixelRatio(); }
    bool useUnscaledHiDPIOutput() const { return false; }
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

CASES = r"""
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

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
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
    std::printf("Mac framebuffer vs #17: %d cases, %d different frames, %d black, %d incomplete, %d with transparent pixels\n",
                cases,differences,blank,incomplete,alphaLoss);
    return differences || blank || incomplete || alphaLoss || cases!=96;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qt', type=Path, help='Homebrew qtbase prefix')
    args = parser.parse_args()
    frameworks = args.qt / 'lib'
    code = '\n'.join((HEADERS, paint_code(reference(UI), 'before'),
                      paint_code((ROOT / UI).read_text(encoding='utf-8'), 'after'), CASES))
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'framebuffer.cpp'
        src.write_text(code, encoding='utf-8')
        exe = src.with_suffix('')
        subprocess.run(['xcrun', 'clang++', '-std=c++17', '-O2', '-F', str(frameworks),
                        '-framework', 'QtCore', '-framework', 'QtGui',
                        '-Wl,-rpath,' + str(frameworks), str(src), '-o', str(exe)], check=True)
        print(f'Comparing macOS paintDefault against {BASE}', flush=True)
        subprocess.run([str(exe)], check=True, timeout=120,
                       env=dict(os.environ, QT_QPA_PLATFORM='offscreen',
                                QT_PLUGIN_PATH=str(args.qt / 'share/qt/plugins')))


if __name__ == '__main__':
    main()
