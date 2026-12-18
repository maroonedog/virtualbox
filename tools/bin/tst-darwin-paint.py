"""Compile the actual macOS Qt scaling helper. Needs only QtCore and QtGui."""
from pathlib import Path
import subprocess
import sys
import tempfile

qt = Path(sys.argv[1]) / 'lib'
text = Path('src/VBox/Frontends/VirtualBox/src/runtime/UIFrameBuffer.cpp').read_text(encoding='utf-8')
start = text.index('static void drawScaledGuestImage(')
code = r'''
#include <QtGui/QPainter>
#include <QtGui/QImage>
#include <QtGui/QRegion>
#include <initializer_list>
#include <cstdio>
'''
code += text[start:text.index('\n}', start) + 2]
code += r'''
int main()
{
    QImage src(1280,720,QImage::Format_RGB32);
    for (int y = 0; y < src.height(); ++y)
        for (int x = 0; x < src.width(); ++x)
            src.setPixel(x,y,qRgb((x*19+y)%256,(x+y*11)%256,(x^y)%256));

    for (QSize size : {QSize(1439,814), QSize(1023,577), QSize(1920,1080), QSize(641,359), QSize(1280,720)})
        for (int dpr : {1,2})
            for (bool smooth : {false,true})
                for (QPoint shift : {QPoint(),QPoint(13,7)})
                {
                    QImage full(size*dpr,QImage::Format_RGB32);
                    QImage parts(full.size(),full.format());
                    for (QImage *out : {&full,&parts})
                    {
                        out->fill(Qt::magenta);
                        out->setDevicePixelRatio(dpr);
                        QPainter painter(out);
                        const int step = out == &full ? 4096 : 137;
                        for (int y=0; y<size.height(); y+=step)
                            for (int x=0; x<size.width(); x+=step)
                            {
                                QRect dirty = QRect(x,y,step,step).intersected(QRect(QPoint(),size));
                                painter.save();
                                painter.setClipRegion(QRegion(dirty), Qt::IntersectClip);
                                painter.scale(1.0/dpr,1.0/dpr);
                                painter.setCompositionMode(QPainter::CompositionMode_Source);
                                drawScaledGuestImage(painter,src,full.size(),
                                                     QRect(dirty.topLeft()*dpr,dirty.size()*dpr),shift,smooth);
                                painter.restore();
                            }
                    }
                    if (full != parts || full.pixel(0,0)==qRgb(255,0,255))
                    {
                        std::fprintf(stderr,"Mismatch at %dx%d DPR %d smooth %d shift %d\n",
                                     size.width(),size.height(),dpr,int(smooth),shift.x());
                        return 1;
                    }
                }
    std::puts("40 scaled Qt paint comparisons passed");
}
'''
with tempfile.TemporaryDirectory() as work:
    src = Path(work) / 'paint.cpp'
    exe = src.with_suffix('')
    src.write_text(code, encoding='utf-8')
    subprocess.run(['xcrun', 'clang++', '-std=c++17', '-F', str(qt), '-framework', 'QtGui',
                    '-framework', 'QtCore', '-Wl,-rpath,' + str(qt), str(src), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
