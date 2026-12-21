/* $Id: UIFrameBuffer.cpp 111747 2025-11-14 16:43:28Z klaus.espenlaub@oracle.com $ */
/** @file
 * VBox Qt GUI - UIFrameBuffer class implementation.
 */

/*
 * Copyright (C) 2010-2025 Oracle and/or its affiliates.
 *
 * This file is part of VirtualBox base platform packages, as
 * available from https://www.virtualbox.org.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation, in version 3 of the
 * License.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <https://www.gnu.org/licenses>.
 *
 * SPDX-License-Identifier: GPL-3.0-only
 */

/* Qt includes: */
#include <QImage>
#include <QRegion>
#include <QPainter>
#include <QPaintEvent>
#include <QTransform>

/* GUI includes: */
#include "UIActionPoolRuntime.h"
#include "UICommon.h"
#include "UIExtraDataManager.h"
#include "UIFrameBuffer.h"
#include "UILoggingDefs.h"
#include "UIMachine.h"
#include "UIMachineLogic.h"
#include "UIMachineView.h"
#include "UIMachineWindow.h"
#include "UINotificationCenter.h"
#include "UISession.h"

/* COM includes: */
#include "CDisplay.h"
#include "CFramebuffer.h"
#include "CDisplaySourceBitmap.h"

/* VirtualBox interface declarations: */
#include <VBox/com/VirtualBox.h>

/* Other VBox includes: */
#include <iprt/critsect.h>
#include <VBoxVideo3D.h>

/* Other includes: */
#include <math.h>
#ifdef VBOX_WS_MAC
# include <atomic>
# include <mutex>
# include <iprt/time.h>
# if defined(__aarch64__)
#  include <arm_neon.h>
# elif defined(__SSE2__) || defined(_M_X64)
#  include <emmintrin.h>
# endif
#endif
#ifdef VBOX_WS_NIX
# include <X11/Xlib.h>
# include "VBoxUtils-nix.h"
# undef Bool // Qt5 vs Xlib gift..
#endif /* VBOX_WS_NIX */


#ifdef VBOX_WS_MAC
/* Coalesce source coordinates, independently of Qt's window repaint region.
 * Only touch this accumulator under m_notifyMutex. */
struct UIMacScaleDamage
{
    int left = 0, top = 0, right = 0, bottom = 0;
    bool full = false;
    /* Keep disjoint notifications bounded and allocation-free under the lock. */
    struct Part { int x, y, w, h; };
    Part parts[8] = {};
    unsigned count = 0;
    bool merged = false;

    void add(uint64_t x, uint64_t y, uint64_t w, uint64_t h)
    {
        if (full)
            return;
        if (!w || !h || x >= INT32_MAX || y >= INT32_MAX || w > INT32_MAX - x || h > INT32_MAX - y)
        {
            full = true;
            return;
        }
        if (!merged)
        {
            if (count < sizeof(parts) / sizeof(parts[0]))
                parts[count++] = { int(x), int(y), int(w), int(h) };
            else
                merged = true;
        }
        if (!right || int(x) < left)
            left = int(x);
        if (!bottom || int(y) < top)
            top = int(y);
        if (int(x + w) > right)
            right = int(x + w);
        if (int(y + h) > bottom)
            bottom = int(y + h);
    }
};
#endif


/** IFramebuffer implementation used to maintain VM display video memory. */
class ATL_NO_VTABLE UIFrameBufferPrivate : public QObject,
                                           public ATL::CComObjectRootEx<ATL::CComMultiThreadModel>,
                                           VBOX_SCRIPTABLE_IMPL(IFramebuffer)
{
    Q_OBJECT;

signals:

    /** Notifies listener about guest-screen resolution changes. */
    void sigNotifyChange(int iWidth, int iHeight);
    /** Notifies listener about guest-screen updates. */
    void sigNotifyUpdate(int iX, int iY, int iWidth, int iHeight);
    /** Notifies listener about guest-screen visible-region changes. */
    void sigSetVisibleRegion(QRegion region);

public:

    /** Constructs frame-buffer. */
    UIFrameBufferPrivate();
    /** Destructs frame-buffer. */
    virtual ~UIFrameBufferPrivate() RT_OVERRIDE;

    /** Frame-buffer initialization.
      * @param pMachineView defines machine-view this frame-buffer is bounded to. */
    virtual HRESULT init(UIMachineView *pMachineView);

    /** Assigns machine-view frame-buffer will be bounded to.
      * @param pMachineView defines machine-view this frame-buffer is bounded to. */
    virtual void setView(UIMachineView *pMachineView);

    /** Returns the copy of the IDisplay wrapper. */
    CDisplay display() const { return m_comDisplay; }
    /** Attach frame-buffer to IDisplay. */
    void attach();
    /** Detach frame-buffer from IDisplay. */
    void detach();

    /** Returns frame-buffer data address. */
    uchar *address() { return m_image.bits(); }
    /** Returns frame-buffer width. */
    int width() const { return m_iWidth; }
    /** Returns frame-buffer height. */
    int height() const { return m_iHeight; }
    /** Returns frame-buffer bits-per-pixel value. */
    int bitsPerPixel() const { return m_image.depth(); }
    /** Returns frame-buffer bytes-per-line value. */
    qsizetype bytesPerLine() const { return m_image.bytesPerLine(); }
    /** Returns default frame-buffer pixel-format. */
    ulong pixelFormat() const { return KBitmapFormat_BGR; }

    /** Defines whether frame-buffer is <b>unused</b>.
      * @note Refer to m_fUnused for more information.
      * @note Calls to this and any other EMT callback are synchronized (from GUI side). */
    void setMarkAsUnused(bool fUnused);

    /** Returns the frame-buffer's scaled-size. */
    QSize scaledSize() const { return m_scaledSize; }
    /** Defines host-to-guest scale ratio as @a size. */
    void setScaledSize(const QSize &size = QSize()) { m_scaledSize = size; }
    /** Returns x-origin of the host (scaled) content corresponding to x-origin of guest (actual) content. */
    inline int convertGuestXTo(int x) const { return m_scaledSize.isValid() ? qRound((double)m_scaledSize.width() / m_iWidth * x) : x; }
    /** Returns y-origin of the host (scaled) content corresponding to y-origin of guest (actual) content. */
    inline int convertGuestYTo(int y) const { return m_scaledSize.isValid() ? qRound((double)m_scaledSize.height() / m_iHeight * y) : y; }
    /** Returns x-origin of the guest (actual) content corresponding to x-origin of host (scaled) content. */
    inline int convertHostXTo(int x) const  { return m_scaledSize.isValid() ? qRound((double)m_iWidth / m_scaledSize.width() * x) : x; }
    /** Returns y-origin of the guest (actual) content corresponding to y-origin of host (scaled) content. */
    inline int convertHostYTo(int y) const  { return m_scaledSize.isValid() ? qRound((double)m_iHeight / m_scaledSize.height() * y) : y; }

    /** Returns the scale-factor used by the frame-buffer. */
    double scaleFactor() const { return m_dScaleFactor; }
    /** Define the scale-factor used by the frame-buffer. */
    void setScaleFactor(double dScaleFactor) { m_dScaleFactor = dScaleFactor; }

    /** Returns device-pixel-ratio set for HiDPI frame-buffer. */
    double devicePixelRatio() const { return m_dDevicePixelRatio; }
    /** Defines device-pixel-ratio set for HiDPI frame-buffer. */
    void setDevicePixelRatio(double dDevicePixelRatio);

    /** Returns smallest device-pixel-ratio denominator. */
    int smallestDenominator() const { return m_iSmallestDenominator; }

    /** Returns whether frame-buffer should use unscaled HiDPI output. */
    bool useUnscaledHiDPIOutput() const { return m_fUseUnscaledHiDPIOutput; }
    /** Defines whether frame-buffer should use unscaled HiDPI output. */
    void setUseUnscaledHiDPIOutput(bool fUseUnscaledHiDPIOutput) { m_fUseUnscaledHiDPIOutput = fUseUnscaledHiDPIOutput; }

    /** Returns frame-buffer scaling optimization type. */
    ScalingOptimizationType scalingOptimizationType() const { return m_enmScalingOptimizationType; }
    /** Defines frame-buffer scaling optimization type: */
    void setScalingOptimizationType(ScalingOptimizationType type) { m_enmScalingOptimizationType = type; }

    DECLARE_NOT_AGGREGATABLE(UIFrameBufferPrivate)

    DECLARE_PROTECT_FINAL_CONSTRUCT()

    BEGIN_COM_MAP(UIFrameBufferPrivate)
        COM_INTERFACE_ENTRY(IFramebuffer)
        COM_INTERFACE_ENTRY2(IDispatch,IFramebuffer)
        COM_INTERFACE_ENTRY_AGGREGATE(IID_IMarshal, m_pUnkMarshaler.m_p)
    END_COM_MAP()

    HRESULT FinalConstruct();
    void FinalRelease();

    STDMETHOD(COMGETTER(Width))(ULONG *puWidth) RT_OVERRIDE;
    STDMETHOD(COMGETTER(Height))(ULONG *puHeight) RT_OVERRIDE;
    STDMETHOD(COMGETTER(BitsPerPixel))(ULONG *puBitsPerPixel) RT_OVERRIDE;
    STDMETHOD(COMGETTER(BytesPerLine))(ULONG *puBytesPerLine) RT_OVERRIDE;
    STDMETHOD(COMGETTER(PixelFormat))(BitmapFormat_T *puPixelFormat) RT_OVERRIDE;
    STDMETHOD(COMGETTER(HeightReduction))(ULONG *puHeightReduction) RT_OVERRIDE;
    STDMETHOD(COMGETTER(Overlay))(IFramebufferOverlay **ppOverlay) RT_OVERRIDE;
    STDMETHOD(COMGETTER(WinId))(LONG64 *pWinId) RT_OVERRIDE;
    STDMETHOD(COMGETTER(Capabilities))(ComSafeArrayOut(FramebufferCapabilities_T, aCapabilities)) RT_OVERRIDE;

    /** EMT callback: Notifies frame-buffer about guest-screen size change.
      * @param        uScreenId Guest screen number.
      * @param        uX        Horizontal origin of the update rectangle, in pixels.
      * @param        uY        Vertical origin of the update rectangle, in pixels.
      * @param        uWidth    Width of the guest display, in pixels.
      * @param        uHeight   Height of the guest display, in pixels.
      * @note         Any EMT callback is subsequent. No any other EMT callback can be called until this one processed.
      * @note         Calls to this and #setMarkAsUnused method are synchronized (from GUI side). */
    STDMETHOD(NotifyChange)(ULONG uScreenId, ULONG uX, ULONG uY, ULONG uWidth, ULONG uHeight) RT_OVERRIDE;

    /** EMT callback: Notifies frame-buffer about guest-screen update.
      * @param        uX      Horizontal origin of the update rectangle, in pixels.
      * @param        uY      Vertical origin of the update rectangle, in pixels.
      * @param        uWidth  Width of the update rectangle, in pixels.
      * @param        uHeight Height of the update rectangle, in pixels.
      * @note         Any EMT callback is subsequent. No any other EMT callback can be called until this one processed.
      * @note         Calls to this and #setMarkAsUnused method are synchronized (from GUI side). */
    STDMETHOD(NotifyUpdate)(ULONG uX, ULONG uY, ULONG uWidth, ULONG uHeight) RT_OVERRIDE;

    /** EMT callback: Notifies frame-buffer about guest-screen update.
      * @param        uX      Horizontal origin of the update rectangle, in pixels.
      * @param        uY      Vertical origin of the update rectangle, in pixels.
      * @param        uWidth  Width of the update rectangle, in pixels.
      * @param        uHeight Height of the update rectangle, in pixels.
      * @param        image   Brings image container which can be used to copy data from.
      * @note         Any EMT callback is subsequent. No any other EMT callback can be called until this one processed.
      * @note         Calls to this and #setMarkAsUnused method are synchronized (from GUI side). */
    STDMETHOD(NotifyUpdateImage)(ULONG uX, ULONG uY, ULONG uWidth, ULONG uHeight, ComSafeArrayIn(BYTE, image)) RT_OVERRIDE;

    /** EMT callback: Returns whether the frame-buffer implementation is willing to support a given video-mode.
      * @param        uWidth      Width of the guest display, in pixels.
      * @param        uHeight     Height of the guest display, in pixels.
      * @param        uBPP        Color depth, bits per pixel.
      * @param        pfSupported Is frame-buffer able/willing to render the video mode or not.
      * @note         Any EMT callback is subsequent. No any other EMT callback can be called until this one processed.
      * @note         Calls to this and #setMarkAsUnused method are synchronized (from GUI side). */
    STDMETHOD(VideoModeSupported)(ULONG uWidth, ULONG uHeight, ULONG uBPP, BOOL *pbSupported) RT_OVERRIDE;

    /** EMT callback which is not used in current implementation. */
    STDMETHOD(GetVisibleRegion)(BYTE *pRectangles, ULONG uCount, ULONG *puCountCopied) RT_OVERRIDE;
    /** EMT callback: Suggests new visible-region to this frame-buffer.
      * @param        pRectangles Pointer to the RTRECT array.
      * @param        uCount      Number of RTRECT elements in the rectangles array.
      * @note         Any EMT callback is subsequent. No any other EMT callback can be called until this one processed.
      * @note         Calls to this and #setMarkAsUnused method are synchronized (from GUI side). */
    STDMETHOD(SetVisibleRegion)(BYTE *pRectangles, ULONG uCount) RT_OVERRIDE;

    /** EMT callback which is not used in current implementation. */
    STDMETHOD(ProcessVHWACommand)(BYTE *pCommand, LONG enmCmd, BOOL fGuestCmd) RT_OVERRIDE;

    /** EMT callback: Notifies frame-buffer about 3D backend event.
      * @param        uType Event type. VBOX3D_NOTIFY_TYPE_*.
      * @param        aData Event-specific data, depends on the supplied event type.
      * @note         Any EMT callback is subsequent. No any other EMT callback can be called until this one processed.
      * @note         Calls to this and #setMarkAsUnused method are synchronized (from GUI side). */
    STDMETHOD(Notify3DEvent)(ULONG uType, ComSafeArrayIn(BYTE, data)) RT_OVERRIDE;

    /** Locks frame-buffer access. */
    void lock() const { RTCritSectEnter(&m_critSect); }
    /** Unlocks frame-buffer access. */
    void unlock() const { RTCritSectLeave(&m_critSect); }

    /** Handles frame-buffer notify-change-event. */
    virtual void handleNotifyChange(int iWidth, int iHeight);
    /** Handles frame-buffer paint-event. */
    virtual void handlePaintEvent(QPaintEvent *pEvent);
    /** Handles frame-buffer set-visible-region-event. */
    virtual void handleSetVisibleRegion(const QRegion &region);

    /** Performs frame-buffer resizing. */
    virtual void performResize(int iWidth, int iHeight);
    /** Performs frame-buffer rescaling. */
    virtual void performRescale();

    /** Handles viewport resize-event. */
    virtual void viewportResized(QResizeEvent*)
    {
    }

protected slots:

    /** Handles guest requests to change mouse pointer shape or position. */
    void sltMousePointerShapeOrPositionChange();

protected:

    /** Prepare connections routine. */
    void prepareConnections();
    /** Cleanup connections routine. */
    void cleanupConnections();

    /** Updates coordinate-system: */
    void updateCoordinateSystem();

    /** Default paint routine. */
    void paintDefault(QPaintEvent *pEvent);

    /** Returns the transformation mode corresponding to the passed @a dScaleFactor and ScalingOptimizationType. */
    static Qt::TransformationMode transformationMode(ScalingOptimizationType type, double dScaleFactor = 0);

    /** Erases corresponding @a rect with @a painter. */
    static void eraseImageRect(QPainter &painter, const QRect &rect,
                               double dDevicePixelRatio);
    /** Draws corresponding @a rect of passed @a image with @a painter. */
    static void drawImageRect(QPainter &painter, const QImage &image, const QRect &rect,
                              int iContentsShiftX, int iContentsShiftY,
                              double dDevicePixelRatio);

    /** Finds greatest common divisor for @a a and @a b. */
    static int greatestCommonDivisor(int a, int b);
    /** Rounds passed iNumber up to @a iNearest @a fUp. */
    static int roundNumberUpToNearest(int iNumber, int iNearest, bool fUp);

    /** Holds the screen-id. */
    ulong m_uScreenId;

    /** Holds the QImage buffer. */
    QImage m_image;
#ifdef VBOX_WS_MAC
    /* Notification-only calls do not access the image. Keep their queue
     * order with resize/detach without waiting for Qt to paint a frame. */
    std::mutex m_notifyMutex;
    UIMacScaleDamage m_scaleDamage;
    uint64_t m_cNormalizedPixels = 0;
    uint64_t m_cFractionalPatches = 0;
    uint64_t m_nsPaintLock = 0;
    uint64_t m_nsNotifyToPaint = 0;
    uint64_t m_cNotifiedPaints = 0;
    std::atomic<uint64_t> m_nsFirstNotify{0};
    uint64_t m_cSmoothDoubles = 0;
    uint64_t m_cPatchedScales = 0;
    uint64_t m_cOpaqueDoubles = 0;
    uint64_t m_cOpaqueCopies = 0;
    uint64_t m_cPaints = 0;
    uint64_t m_nsPaints = 0;
    uint64_t m_nsSlowestPaint = 0;
    std::atomic<uint64_t> m_uImageGeneration{1};
    QImage m_scaledFrame;
    uint64_t m_uScaledGeneration = 0;
    Qt::TransformationMode m_scaledMode = Qt::FastTransformation;
    uint64_t m_cScales = 0;
    uint64_t m_cScaleHits = 0;
    uint64_t m_nsScaling = 0;
    uint64_t m_cNotify = 0;
    uint64_t m_nsNotifyWait = 0;
#endif
    /** Holds frame-buffer width. */
    int m_iWidth;
    /** Holds frame-buffer height. */
    int m_iHeight;

    /** Holds the copy of the IDisplay wrapper. */
    CDisplay m_comDisplay;
    /** Source bitmap from IDisplay. */
    CDisplaySourceBitmap m_sourceBitmap;
    /** Source bitmap from IDisplay (acquired but not yet applied). */
    CDisplaySourceBitmap m_pendingSourceBitmap;
    /** Holds whether there is a pending source bitmap which must be applied. */
    bool m_fPendingSourceBitmap;

    /** Holds machine-view this frame-buffer is bounded to. */
    UIMachineView *m_pMachineView;
    /** Holds window ID this frame-buffer referring to. */
    int64_t m_iWinId;

    /** Reflects whether screen-updates are allowed. */
    bool m_fUpdatesAllowed;

    /** Defines whether frame-buffer is <b>unused</b>.
      * <b>Unused</b> status determines whether frame-buffer should ignore EMT events or not. */
    bool m_fUnused;

    /** RTCRITSECT object to protect frame-buffer access. */
    mutable RTCRITSECT m_critSect;

    /** @name Scale-factor related variables.
     * @{ */
    /** Holds the scale-factor used by the scaled-size. */
    double m_dScaleFactor;
    /** Holds the scaling optimization type used by the scaling mechanism. */
    ScalingOptimizationType m_enmScalingOptimizationType;
    /** Holds the coordinate-system for the scale-factor above. */
    QTransform m_transform;
    /** Holds the frame-buffer's scaled-size. */
    QSize m_scaledSize;
    /** @} */

    /** @name Seamless mode related variables.
     * @{ */
    /* To avoid a seamless flicker which caused by the latency between
     * the initial visible-region arriving from EMT thread
     * and actual visible-region appliance on GUI thread
     * it was decided to use two visible-region instances: */
    /** Sync visible-region which being updated synchronously by locking EMT thread.
      * Used for immediate manual clipping of the painting operations. */
    QRegion m_syncVisibleRegion;
    /** Async visible-region which being updated asynchronously by posting async-event from EMT to GUI thread,
      * Used to update viewport parts for visible-region changes,
      * because NotifyUpdate doesn't take into account these changes. */
    QRegion m_asyncVisibleRegion;
    /** When the frame-buffer is being resized, visible region is saved here.
      * The saved region is applied when updates are enabled again. */
    QRegion m_pendingSyncVisibleRegion;
    /** @} */

    /** @name HiDPI screens related variables.
     * @{ */
    /** Holds device-pixel-ratio set for HiDPI frame-buffer. */
    double  m_dDevicePixelRatio;
    /** Holds the smallest device-pixel-ratio denominator. */
    int     m_iSmallestDenominator;
    /** Holds whether frame-buffer should use unscaled HiDPI output. */
    bool    m_fUseUnscaledHiDPIOutput;
    /** @} */

private:

#ifdef VBOX_WS_WIN
     ComPtr<IUnknown> m_pUnkMarshaler;
#endif
     /** Identifier returned by AttachFramebuffer. Used in DetachFramebuffer. */
     QUuid m_uFramebufferId;

     /** Holds the last cursor rectangle. */
     QRect  m_cursorRectangle;
};


#ifdef VBOX_WITH_XPCOM
NS_DECL_CLASSINFO(UIFrameBufferPrivate)
NS_IMPL_THREADSAFE_ISUPPORTS1_CI(UIFrameBufferPrivate, IFramebuffer)
#endif /* VBOX_WITH_XPCOM */


UIFrameBufferPrivate::UIFrameBufferPrivate()
    : m_uScreenId(0)
    , m_iWidth(0), m_iHeight(0)
    , m_fPendingSourceBitmap(false)
    , m_pMachineView(NULL)
    , m_iWinId(0)
    , m_fUpdatesAllowed(false)
    , m_fUnused(false)
    , m_dScaleFactor(1.0)
    , m_enmScalingOptimizationType(ScalingOptimizationType_None)
    , m_dDevicePixelRatio(1.0)
    , m_iSmallestDenominator(-1)
    , m_fUseUnscaledHiDPIOutput(false)
{
    LogRel2(("GUI: UIFrameBufferPrivate::UIFrameBufferPrivate %p\n", this));

    /* Update coordinate-system: */
    updateCoordinateSystem();
}

UIFrameBufferPrivate::~UIFrameBufferPrivate()
{
    LogRel2(("GUI: UIFrameBufferPrivate::~UIFrameBufferPrivate %p\n", this));

    /* Disconnect handlers: */
    if (m_pMachineView)
        cleanupConnections();

#ifdef VBOX_WS_MAC
    LogRel(("GUI: display normalizedPixels=%RU64 fractionalPatches=%RU64 paintLockNs=%RU64 notifiedPaints=%RU64 notifyToPaintNs=%RU64\n",
            m_cNormalizedPixels, m_cFractionalPatches, m_nsPaintLock, m_cNotifiedPaints, m_nsNotifyToPaint));
    LogRel(("GUI: display paints=%RU64 totalPaintNs=%RU64 maxPaintNs=%RU64 fullSmooth2x=%RU64 partialSmooth2x=%RU64 opaqueFast2x=%RU64 opaqueCopies=%RU64\n",
            m_cPaints, m_nsPaints, m_nsSlowestPaint, m_cSmoothDoubles, m_cPatchedScales, m_cOpaqueDoubles, m_cOpaqueCopies));
    LogRel(("GUI: display scales=%RU64 reused=%RU64 scaleNs=%RU64 notifications=%RU64 notifyWaitNs=%RU64\n",
            m_cScales, m_cScaleHits, m_nsScaling, m_cNotify, m_nsNotifyWait));
#endif
    /* Deinitialize critical-section: */
    RTCritSectDelete(&m_critSect);
}

HRESULT UIFrameBufferPrivate::init(UIMachineView *pMachineView)
{
    LogRel2(("GUI: UIFrameBufferPrivate::init %p\n", this));

    /* Fetch passed view: */
    setView(pMachineView);

    /* Assign display: */
    m_comDisplay = gpMachine->uisession()->display();

    /* Initialize critical-section: */
    int rc = RTCritSectInit(&m_critSect);
    AssertRC(rc);

    /* Resize/rescale frame-buffer to the default size: */
    performResize(640, 480);
    performRescale();

#ifdef VBOX_WS_WIN
    CoCreateFreeThreadedMarshaler(this, m_pUnkMarshaler.asOutParam());
#endif

    return S_OK;
}

void UIFrameBufferPrivate::setView(UIMachineView *pMachineView)
{
    /* Disconnect old handlers: */
    if (m_pMachineView)
        cleanupConnections();

    /* Reassign machine-view: */
    m_pMachineView = pMachineView;
    /* Reassign index: */
    m_uScreenId = m_pMachineView ? m_pMachineView->screenId() : 0;

#ifdef VBOX_WS_NIX
    if (NativeWindowSubsystem::displayServerType() == VBGHDISPLAYSERVERTYPE_X11)
        /* Resync Qt and X11 Server (see xTracker #7547). */
        XSync(NativeWindowSubsystem::X11GetDisplay(), false);
    if (NativeWindowSubsystem::displayServerType() == VBGHDISPLAYSERVERTYPE_PURE_WAYLAND)
        m_iWinId = (m_pMachineView && m_pMachineView->machineWindow()) ? (LONG64)m_pMachineView->machineWindow()->winId() : 0;
    else
        m_iWinId = (m_pMachineView && m_pMachineView->viewport()) ? (LONG64)m_pMachineView->viewport()->winId() : 0;
#else
    /* Recache window ID: */
    m_iWinId = (m_pMachineView && m_pMachineView->viewport()) ? (LONG64)m_pMachineView->viewport()->winId() : 0;
#endif

    /* Reconnect new handlers: */
    if (m_pMachineView)
        prepareConnections();
}

void UIFrameBufferPrivate::attach()
{
    m_uFramebufferId = display().AttachFramebuffer(m_uScreenId, CFramebuffer(this));
}

void UIFrameBufferPrivate::detach()
{
    CFramebuffer comFramebuffer = display().QueryFramebuffer(m_uScreenId);
    if (!comFramebuffer.isNull())
    {
        display().DetachFramebuffer(m_uScreenId, m_uFramebufferId);
        m_uFramebufferId = QUuid();
    }
}

void UIFrameBufferPrivate::setMarkAsUnused(bool fUnused)
{
    lock();
#ifdef VBOX_WS_MAC
    std::lock_guard<std::mutex> guard(m_notifyMutex);
    m_scaleDamage.full = true;
    m_nsFirstNotify.store(0, std::memory_order_relaxed);
    m_uImageGeneration.fetch_add(1, std::memory_order_release);
#endif
    m_fUnused = fUnused;
    unlock();
}

void UIFrameBufferPrivate::setDevicePixelRatio(double dDevicePixelRatio)
{
    /* Make sure something changed: */
    if (devicePixelRatio() == dDevicePixelRatio)
        return;

    /* Cache device-pixel-ratio (dpr): */
    m_dDevicePixelRatio = dDevicePixelRatio;

    /* For 100% host OS scale-factor we don't need denominator: */
    if (devicePixelRatio() == 1.0)
        m_iSmallestDenominator = -1;
    else
    {
        /* Recalculate smallest dpr denominator: */
        const int iDenominator = 100; // precision, cause scale-factor is percentage
        const int iNumerator = static_cast<int>(devicePixelRatio() * iDenominator);
        const int iGreatestCommonDivisor = greatestCommonDivisor(iNumerator, iDenominator);
        /* We need smallest denominator after all: */
        m_iSmallestDenominator = iDenominator / iGreatestCommonDivisor;
    }
    //printf("m_iSmallestDenominator = %d\n", m_iSmallestDenominator);
}

HRESULT UIFrameBufferPrivate::FinalConstruct()
{
    return 0;
}

void UIFrameBufferPrivate::FinalRelease()
{
    return;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(Width)(ULONG *puWidth)
{
    if (!puWidth)
        return E_POINTER;
    *puWidth = (ULONG)width();
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(Height)(ULONG *puHeight)
{
    if (!puHeight)
        return E_POINTER;
    *puHeight = (ULONG)height();
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(BitsPerPixel)(ULONG *puBitsPerPixel)
{
    if (!puBitsPerPixel)
        return E_POINTER;
    *puBitsPerPixel = (ULONG)bitsPerPixel();
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(BytesPerLine)(ULONG *puBytesPerLine)
{
    if (!puBytesPerLine)
        return E_POINTER;
    *puBytesPerLine = (ULONG)bytesPerLine();
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(PixelFormat)(BitmapFormat_T *puPixelFormat)
{
    if (!puPixelFormat)
        return E_POINTER;
    *puPixelFormat = (BitmapFormat_T)pixelFormat();
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(HeightReduction)(ULONG *puHeightReduction)
{
    if (!puHeightReduction)
        return E_POINTER;
    *puHeightReduction = 0;
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(Overlay)(IFramebufferOverlay **ppOverlay)
{
    if (!ppOverlay)
        return E_POINTER;
    *ppOverlay = 0;
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(WinId)(LONG64 *pWinId)
{
    if (!pWinId)
        return E_POINTER;
    *pWinId = m_iWinId;
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::COMGETTER(Capabilities)(ComSafeArrayOut(FramebufferCapabilities_T, enmCapabilities))
{
    if (ComSafeArrayOutIsNull(enmCapabilities))
        return E_POINTER;

    com::SafeArray<FramebufferCapabilities_T> caps;
    if (uiCommon().isSeparateProcess())
    {
       caps.resize(2);
       caps[0] = FramebufferCapabilities_UpdateImage;
       caps[1] = FramebufferCapabilities_RenderCursor;
    }
    else
    {
       caps.resize(3);
       caps[0] = FramebufferCapabilities_VHWA;
       caps[1] = FramebufferCapabilities_VisibleRegion;
       caps[2] = FramebufferCapabilities_RenderCursor;
    }

    caps.detachTo(ComSafeArrayOutArg(enmCapabilities));
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::NotifyChange(ULONG uScreenId, ULONG uX, ULONG uY, ULONG uWidth, ULONG uHeight)
{
    CDisplaySourceBitmap sourceBitmap;
    if (!uiCommon().isSeparateProcess())
        display().QuerySourceBitmap(uScreenId, sourceBitmap);

    /* Lock access to frame-buffer: */
    lock();

    /* Make sure frame-buffer is used: */
    if (m_fUnused)
    {
        LogRel(("GUI: UIFrameBufferPrivate::NotifyChange: Screen=%lu, Origin=%lux%lu, Size=%lux%lu, Ignored!\n",
                (unsigned long)uScreenId,
                (unsigned long)uX, (unsigned long)uY,
                (unsigned long)uWidth, (unsigned long)uHeight));

        /* Unlock access to frame-buffer: */
        unlock();

        /* Ignore NotifyChange: */
        return E_FAIL;
    }

    /* Disable screen updates: */
    m_fUpdatesAllowed = false;

    /* While updates are disabled, visible region will be saved:  */
    m_pendingSyncVisibleRegion = QRegion();

    if (!uiCommon().isSeparateProcess())
    {
       /* Acquire new pending bitmap: */
       m_pendingSourceBitmap = sourceBitmap;
       m_fPendingSourceBitmap = true;
    }

    /* Widget resize is NOT thread-safe and *probably* never will be,
     * We have to notify machine-view with the async-signal to perform resize operation. */
    LogRel2(("GUI: UIFrameBufferPrivate::NotifyChange: Screen=%lu, Origin=%lux%lu, Size=%lux%lu, Sending to async-handler\n",
             (unsigned long)uScreenId,
             (unsigned long)uX, (unsigned long)uY,
             (unsigned long)uWidth, (unsigned long)uHeight));
#ifdef VBOX_WS_MAC
    {
        std::lock_guard<std::mutex> guard(m_notifyMutex);
        emit sigNotifyChange(uWidth, uHeight);
    }
#else
    emit sigNotifyChange(uWidth, uHeight);
#endif

    /* Unlock access to frame-buffer: */
    unlock();

    /* Give up control token to other thread: */
    RTThreadYield();

    /* Confirm NotifyChange: */
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::NotifyUpdate(ULONG uX, ULONG uY, ULONG uWidth, ULONG uHeight)
{
#ifdef VBOX_WS_MAC
    /* Only queued connections. Never enter the paint lock while holding
     * m_notifyMutex. Writers of m_fUnused hold both locks in that order. */
    uint64_t const nsStart = RTTimeNanoTS();
    std::lock_guard<std::mutex> guard(m_notifyMutex);
    m_nsNotifyWait += RTTimeNanoTS() - nsStart;
    ++m_cNotify;
#else
    lock();
#endif

    /* Make sure frame-buffer is used: */
    if (m_fUnused)
    {
        LogRel3(("GUI: UIFrameBufferPrivate::NotifyUpdate: Origin=%lux%lu, Size=%lux%lu, Ignored!\n",
                 (unsigned long)uX, (unsigned long)uY,
                 (unsigned long)uWidth, (unsigned long)uHeight));
        /* Unlock access to frame-buffer: */
#ifndef VBOX_WS_MAC
        unlock();
#endif

        /* Ignore NotifyUpdate: */
        return E_FAIL;
    }

    /* Widget update is NOT thread-safe and *seems* never will be,
     * We have to notify machine-view with the async-signal to perform update operation. */
    LogRel3(("GUI: UIFrameBufferPrivate::NotifyUpdate: Origin=%lux%lu, Size=%lux%lu, Sending to async-handler\n",
             (unsigned long)uX, (unsigned long)uY,
             (unsigned long)uWidth, (unsigned long)uHeight));
#ifdef VBOX_WS_MAC
    m_scaleDamage.add(uX, uY, uWidth, uHeight);
    if (!m_nsFirstNotify.load(std::memory_order_relaxed))
        m_nsFirstNotify.store(RTTimeNanoTS(), std::memory_order_release);
    m_uImageGeneration.fetch_add(1, std::memory_order_release);
#endif
    emit sigNotifyUpdate(uX, uY, uWidth, uHeight);
#ifndef VBOX_WS_MAC
    unlock();
#endif

    /* Confirm NotifyUpdate: */
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::NotifyUpdateImage(ULONG uX, ULONG uY,
                                                     ULONG uWidth, ULONG uHeight,
                                                     ComSafeArrayIn(BYTE, image))
{
    /* Wrapping received data: */
    com::SafeArray<BYTE> imageData(ComSafeArrayInArg(image));

    /* Lock access to frame-buffer: */
    lock();

    /* Make sure frame-buffer is used: */
    if (m_fUnused)
    {
        LogRel3(("GUI: UIFrameBufferPrivate::NotifyUpdateImage: Origin=%lux%lu, Size=%lux%lu, Ignored!\n",
                 (unsigned long)uX, (unsigned long)uY,
                 (unsigned long)uWidth, (unsigned long)uHeight));

        /* Unlock access to frame-buffer: */
        unlock();

        /* Ignore NotifyUpdate: */
        return E_FAIL;
    }
    /* Directly update m_image if update fits: */
    if (   m_fUpdatesAllowed
        && uX + uWidth <= (ULONG)m_image.width()
        && uY + uHeight <= (ULONG)m_image.height())
    {
        /* Copy to m_image: */
        uchar *pu8Dst = m_image.bits() + uY * m_image.bytesPerLine() + uX * 4;
        uchar *pu8Src = imageData.raw();
        ULONG h;
        for (h = 0; h < uHeight; ++h)
        {
            memcpy(pu8Dst, pu8Src, uWidth * 4);
            pu8Dst += m_image.bytesPerLine();
            pu8Src += uWidth * 4;
        }

        /* Widget update is NOT thread-safe and *seems* never will be,
         * We have to notify machine-view with the async-signal to perform update operation. */
        LogRel3(("GUI: UIFrameBufferPrivate::NotifyUpdateImage: Origin=%lux%lu, Size=%lux%lu, Sending to async-handler\n",
                 (unsigned long)uX, (unsigned long)uY,
                 (unsigned long)uWidth, (unsigned long)uHeight));
#ifdef VBOX_WS_MAC
        std::lock_guard<std::mutex> guard(m_notifyMutex);
        m_scaleDamage.add(uX, uY, uWidth, uHeight);
        if (!m_nsFirstNotify.load(std::memory_order_relaxed))
            m_nsFirstNotify.store(RTTimeNanoTS(), std::memory_order_release);
        m_uImageGeneration.fetch_add(1, std::memory_order_release);
#endif
        emit sigNotifyUpdate(uX, uY, uWidth, uHeight);
    }

    /* Unlock access to frame-buffer: */
    unlock();

    /* Confirm NotifyUpdateImage: */
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::VideoModeSupported(ULONG uWidth, ULONG uHeight, ULONG uBPP, BOOL *pfSupported)
{
    /* Make sure result pointer is valid: */
    if (!pfSupported)
    {
        LogRel2(("GUI: UIFrameBufferPrivate::IsVideoModeSupported: Mode: BPP=%lu, Size=%lux%lu, Invalid pfSupported pointer!\n",
                 (unsigned long)uBPP, (unsigned long)uWidth, (unsigned long)uHeight));

        return E_POINTER;
    }

    /* Lock access to frame-buffer: */
    lock();

    /* Make sure frame-buffer is used: */
    if (m_fUnused)
    {
        LogRel2(("GUI: UIFrameBufferPrivate::IsVideoModeSupported: Mode: BPP=%lu, Size=%lux%lu, Ignored!\n",
                 (unsigned long)uBPP, (unsigned long)uWidth, (unsigned long)uHeight));

        /* Unlock access to frame-buffer: */
        unlock();

        /* Ignore VideoModeSupported: */
        return E_FAIL;
    }

    /* Determine if supported: */
    *pfSupported = TRUE;
    const QSize screenSize = m_pMachineView->maximumGuestSize();
    if (   (screenSize.width() != 0)
        && (uWidth > (ULONG)screenSize.width())
        && (uWidth > (ULONG)width()))
        *pfSupported = FALSE;
    if (   (screenSize.height() != 0)
        && (uHeight > (ULONG)screenSize.height())
        && (uHeight > (ULONG)height()))
        *pfSupported = FALSE;
    if (*pfSupported)
       LogRel2(("GUI: UIFrameBufferPrivate::IsVideoModeSupported: Mode: BPP=%lu, Size=%lux%lu is supported\n",
                (unsigned long)uBPP, (unsigned long)uWidth, (unsigned long)uHeight));
    else
       LogRel(("GUI: UIFrameBufferPrivate::IsVideoModeSupported: Mode: BPP=%lu, Size=%lux%lu is NOT supported\n",
               (unsigned long)uBPP, (unsigned long)uWidth, (unsigned long)uHeight));

    /* Unlock access to frame-buffer: */
    unlock();

    /* Confirm VideoModeSupported: */
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::GetVisibleRegion(BYTE *pRectangles, ULONG uCount, ULONG *puCountCopied)
{
    PRTRECT rects = (PRTRECT)pRectangles;

    if (!rects)
        return E_POINTER;

    Q_UNUSED(uCount);
    Q_UNUSED(puCountCopied);

    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::SetVisibleRegion(BYTE *pRectangles, ULONG uCount)
{
    /* Make sure rectangles were passed: */
    if (!pRectangles)
    {
        LogRel2(("GUI: UIFrameBufferPrivate::SetVisibleRegion: Rectangle count=%lu, Invalid pRectangles pointer!\n",
                 (unsigned long)uCount));

        return E_POINTER;
    }

    /* Lock access to frame-buffer: */
    lock();

    /* Make sure frame-buffer is used: */
    if (m_fUnused)
    {
        LogRel2(("GUI: UIFrameBufferPrivate::SetVisibleRegion: Rectangle count=%lu, Ignored!\n",
                 (unsigned long)uCount));

        /* Unlock access to frame-buffer: */
        unlock();

        /* Ignore SetVisibleRegion: */
        return E_FAIL;
    }

    /* Compose region: */
    QRegion region;
    PRTRECT rects = (PRTRECT)pRectangles;
    for (ULONG uIndex = 0; uIndex < uCount; ++uIndex)
    {
        /* Get current rectangle: */
        QRect rect;
        rect.setLeft(rects->xLeft);
        rect.setTop(rects->yTop);
        /* Which is inclusive: */
        rect.setRight(rects->xRight - 1);
        rect.setBottom(rects->yBottom - 1);
        /* Append region: */
        region += rect;
        ++rects;
    }
    /* Tune according scale-factor: */
    if (scaleFactor() != 1.0 || devicePixelRatio() > 1.0)
        region = m_transform.map(region);

    if (m_fUpdatesAllowed)
    {
        /* We are directly updating synchronous visible-region: */
        m_syncVisibleRegion = region;
        /* And send async-signal to update asynchronous one: */
        LogRel2(("GUI: UIFrameBufferPrivate::SetVisibleRegion: Rectangle count=%lu, Sending to async-handler\n",
                 (unsigned long)uCount));
        emit sigSetVisibleRegion(region);
    }
    else
    {
        /* Save the region. */
        m_pendingSyncVisibleRegion = region;
        LogRel2(("GUI: UIFrameBufferPrivate::SetVisibleRegion: Rectangle count=%lu, Saved\n",
                 (unsigned long)uCount));
    }

    /* Unlock access to frame-buffer: */
    unlock();

    /* Confirm SetVisibleRegion: */
    return S_OK;
}

STDMETHODIMP UIFrameBufferPrivate::ProcessVHWACommand(BYTE *pCommand, LONG enmCmd, BOOL fGuestCmd)
{
    RT_NOREF(pCommand, enmCmd, fGuestCmd);
    return E_NOTIMPL;
}

STDMETHODIMP UIFrameBufferPrivate::Notify3DEvent(ULONG uType, ComSafeArrayIn(BYTE, data))
{
    /* Lock access to frame-buffer: */
    lock();

    /* Make sure frame-buffer is used: */
    if (m_fUnused)
    {
        LogRel2(("GUI: UIFrameBufferPrivate::Notify3DEvent: Ignored!\n"));

        /* Unlock access to frame-buffer: */
        unlock();

        /* Ignore Notify3DEvent: */
        return E_FAIL;
    }

    Q_UNUSED(data);
#ifdef VBOX_WITH_XPCOM
    Q_UNUSED(dataSize);
#endif /* VBOX_WITH_XPCOM */
    // com::SafeArray<BYTE> eventData(ComSafeArrayInArg(data));
    switch (uType)
    {
        case VBOX3D_NOTIFY_TYPE_3DDATA_VISIBLE:
        case VBOX3D_NOTIFY_TYPE_3DDATA_HIDDEN:
        {
            /// @todo wipe out whole case when confirmed
            // We are no more supporting this, am I right?
            AssertFailed();
            /* Confirm Notify3DEvent: */
            return S_OK;
        }

        case VBOX3D_NOTIFY_TYPE_TEST_FUNCTIONAL:
        {
            HRESULT hr = m_fUnused ? E_FAIL : S_OK;
            unlock();
            return hr;
        }

        default:
            break;
    }

    /* Unlock access to frame-buffer: */
    unlock();

    /* Ignore Notify3DEvent: */
    return E_INVALIDARG;
}

void UIFrameBufferPrivate::handleNotifyChange(int iWidth, int iHeight)
{
    LogRel2(("GUI: UIFrameBufferPrivate::handleNotifyChange: Size=%dx%d\n", iWidth, iHeight));

    /* Make sure machine-view is assigned: */
    AssertPtrReturnVoid(m_pMachineView);

    /* Lock access to frame-buffer: */
    lock();

    /* If there is NO pending source-bitmap: */
    if (!uiCommon().isSeparateProcess() && !m_fPendingSourceBitmap)
    {
        /* Do nothing, change-event already processed: */
        LogRel2(("GUI: UIFrameBufferPrivate::handleNotifyChange: Already processed.\n"));
        /* Unlock access to frame-buffer: */
        unlock();
        /* Return immediately: */
        return;
    }

    /* Release the current bitmap and keep the pending one: */
    m_sourceBitmap = m_pendingSourceBitmap;
    m_pendingSourceBitmap = 0;
    m_fPendingSourceBitmap = false;

    /* Unlock access to frame-buffer: */
    unlock();

    /* Perform frame-buffer resize: */
    performResize(iWidth, iHeight);
}

void UIFrameBufferPrivate::handlePaintEvent(QPaintEvent *pEvent)
{
    LogRel3(("GUI: UIFrameBufferPrivate::handlePaintEvent: Origin=%dx%d, Size=%dx%d\n",
             pEvent->rect().x(), pEvent->rect().y(),
             pEvent->rect().width(), pEvent->rect().height()));

    /* On mode switch the enqueued paint-event may still come
     * while the machine-view is already null (before the new machine-view set),
     * ignore paint-event in that case. */
    if (!m_pMachineView)
        return;

    /* Lock access to frame-buffer: */
#ifdef VBOX_WS_MAC
    const uint64_t nsBeforeLock = RTTimeNanoTS();
#endif
    lock();

    /* But if updates disabled: */
    if (!m_fUpdatesAllowed)
    {
        /* Unlock access to frame-buffer: */
        unlock();
        /* And return immediately: */
        return;
    }

    /* Time the actual Qt paint including the cursor and painter teardown.
     * A paint event need not correspond to one guest Present. */
#ifdef VBOX_WS_MAC
    const uint64_t nsNotify = m_nsFirstNotify.exchange(0, std::memory_order_acquire);
    const uint64_t nsStart = RTTimeNanoTS();
    m_nsPaintLock += nsStart - nsBeforeLock;
    if (nsNotify && nsNotify <= nsStart)
    {
        ++m_cNotifiedPaints;
        m_nsNotifyToPaint += nsStart - nsNotify;
    }
#endif
    paintDefault(pEvent);
#ifdef VBOX_WS_MAC
    const uint64_t nsElapsed = RTTimeNanoTS() - nsStart;
    ++m_cPaints;
    m_nsPaints += nsElapsed;
    m_nsSlowestPaint = qMax(m_nsSlowestPaint, nsElapsed);
#endif

    /* Unlock access to frame-buffer: */
    unlock();
}

void UIFrameBufferPrivate::handleSetVisibleRegion(const QRegion &region)
{
    /* Make sure async visible-region has changed or wasn't yet applied: */
    if (   m_asyncVisibleRegion == region
#ifdef VBOX_WITH_MASKED_SEAMLESS
        && m_asyncVisibleRegion == m_pMachineView->machineWindow()->mask()
#endif /* VBOX_WITH_MASKED_SEAMLESS */
           )
        return;

    /* We are accounting async visible-regions one-by-one
     * to keep corresponding viewport area always updated! */
    if (!m_asyncVisibleRegion.isEmpty())
        m_pMachineView->viewport()->update(m_asyncVisibleRegion - region);

    /* Remember last visible region: */
    m_asyncVisibleRegion = region;

#ifdef VBOX_WITH_MASKED_SEAMLESS
    /* We have to use async visible-region to apply to [Q]Widget [set]Mask: */
    m_pMachineView->machineWindow()->setMask(m_asyncVisibleRegion);
#endif /* VBOX_WITH_MASKED_SEAMLESS */
}

void UIFrameBufferPrivate::performResize(int iWidth, int iHeight)
{
    /* Make sure machine-view is assigned: */
    AssertReturnVoidStmt(m_pMachineView, LogRel(("GUI: UIFrameBufferPrivate::performResize: Size=%dx%d\n", iWidth, iHeight)));

    /* Invalidate visible-region (if necessary): */
    if (m_pMachineView->machineLogic()->visualStateType() == UIVisualStateType_Seamless &&
        (m_iWidth != iWidth || m_iHeight != iHeight))
    {
        lock();
        m_syncVisibleRegion = QRegion();
        m_asyncVisibleRegion = QRegion();
        unlock();
    }

    /* If source-bitmap invalid: */
    if (m_sourceBitmap.isNull())
    {
        /* Remember new size came from hint: */
        m_iWidth = iWidth;
        m_iHeight = iHeight;
        LogRel(("GUI: UIFrameBufferPrivate::performResize: Size=%dx%d, Using fallback buffer since no source bitmap is provided\n",
                m_iWidth, m_iHeight));

        /* And recreate fallback buffer: */
        m_image = QImage(m_iWidth, m_iHeight, QImage::Format_RGB32);
        m_image.fill(0);
    }
    /* If source-bitmap valid: */
    else
    {
        /* Acquire source-bitmap attributes: */
        BYTE *pAddress = NULL;
        ULONG ulWidth = 0;
        ULONG ulHeight = 0;
        ULONG ulBitsPerPixel = 0;
        ULONG ulBytesPerLine = 0;
        KBitmapFormat bitmapFormat = KBitmapFormat_Opaque;
        m_sourceBitmap.QueryBitmapInfo(pAddress,
                                       ulWidth,
                                       ulHeight,
                                       ulBitsPerPixel,
                                       ulBytesPerLine,
                                       bitmapFormat);
        Assert(ulBitsPerPixel == 32);

        /* Remember new actual size: */
        m_iWidth = (int)ulWidth;
        m_iHeight = (int)ulHeight;
        LogRel2(("GUI: UIFrameBufferPrivate::performResize: Size=%dx%d, Directly using source bitmap content\n",
                 m_iWidth, m_iHeight));

        /* Recreate QImage on the basis of source-bitmap content: */
        m_image = QImage(pAddress, m_iWidth, m_iHeight, ulBytesPerLine, QImage::Format_RGB32);

        /* Check whether guest color depth differs from the bitmap color depth: */
        ULONG ulGuestBitsPerPixel = 0;
        LONG xOrigin = 0;
        LONG yOrigin = 0;
        KGuestMonitorStatus monitorStatus = KGuestMonitorStatus_Enabled;
        display().GetScreenResolution(m_uScreenId, ulWidth, ulHeight, ulGuestBitsPerPixel, xOrigin, yOrigin, monitorStatus);

        /* Remind user if necessary, ignore text and VGA modes: */
        /* This check (supports graphics) is not quite right due to past mistakes
         * in the Guest Additions protocol, but in practice it should be fine. */
        if (   ulGuestBitsPerPixel != ulBitsPerPixel
            && ulGuestBitsPerPixel != 0
            && m_pMachineView->uimachine()->isGuestSupportsGraphics())
            UINotificationMessage::remindAboutWrongColorDepth(ulGuestBitsPerPixel, ulBitsPerPixel);
        else
            UINotificationMessage::forgetAboutWrongColorDepth();
    }

    lock();

    /* Enable screen updates: */
#ifdef VBOX_WS_MAC
    m_scaledFrame = QImage();
    m_uImageGeneration.fetch_add(1, std::memory_order_release);
#endif
    m_fUpdatesAllowed = true;

    if (!m_pendingSyncVisibleRegion.isEmpty())
    {
        /* Directly update synchronous visible-region: */
        m_syncVisibleRegion = m_pendingSyncVisibleRegion;
        m_pendingSyncVisibleRegion = QRegion();

        /* And send async-signal to update asynchronous one: */
        LogRel2(("GUI: UIFrameBufferPrivate::performResize: Rectangle count=%lu, Sending to async-handler\n",
                 (unsigned long)m_syncVisibleRegion.rectCount()));
        emit sigSetVisibleRegion(m_syncVisibleRegion);
    }

    /* Make sure that the current screen image is immediately displayed: */
    m_pMachineView->viewport()->update();

    unlock();

    /* Make sure action-pool knows frame-buffer size: */
    m_pMachineView->uimachine()->actionPool()->toRuntime()->setGuestScreenSize(m_pMachineView->screenId(),
                                                                               QSize(m_iWidth, m_iHeight));
}

void UIFrameBufferPrivate::performRescale()
{
//    printf("UIFrameBufferPrivate::performRescale\n");

    /* Make sure machine-view is assigned: */
    AssertPtrReturnVoid(m_pMachineView);

    /* Depending on current visual state: */
    switch (m_pMachineView->machineLogic()->visualStateType())
    {
        case UIVisualStateType_Scale:
            m_scaledSize = scaledSize().width() == m_iWidth && scaledSize().height() == m_iHeight ? QSize() : scaledSize();
            break;
        default:
            m_scaledSize = scaleFactor() == 1.0 ? QSize() : QSize((int)(m_iWidth * scaleFactor()), (int)(m_iHeight * scaleFactor()));
            break;
    }

    /* Update coordinate-system: */
    updateCoordinateSystem();

//    printf("UIFrameBufferPrivate::performRescale: Complete: Scale-factor=%f, Scaled-size=%dx%d\n",
//           scaleFactor(), scaledSize().width(), scaledSize().height());
}

void UIFrameBufferPrivate::sltMousePointerShapeOrPositionChange()
{
    /* Do we have view and valid cursor position?
     * Also, please take into account, we are not currently painting
     * framebuffer cursor if mouse integration is supported and enabled. */
    if (   m_pMachineView
        && !m_pMachineView->uimachine()->isHidingHostPointer()
        && m_pMachineView->uimachine()->isValidPointerShapePresent()
        && m_pMachineView->uimachine()->isValidCursorPositionPresent()
        && (   !m_pMachineView->uimachine()->isMouseIntegrated()
            || !m_pMachineView->uimachine()->isMouseSupportsAbsolute()))
    {
        /* Acquire cursor hotspot: */
        QPoint cursorHotspot = m_pMachineView->uimachine()->cursorHotspot();
        /* Apply the scale-factor if necessary: */
        cursorHotspot /= scaleFactor();
        /* Take the device-pixel-ratio into account: */
        if (!useUnscaledHiDPIOutput())
            cursorHotspot /= devicePixelRatio();

        /* Acquire cursor position and size: */
        QPoint cursorPosition = m_pMachineView->uimachine()->cursorPosition() - cursorHotspot;
        QSize cursorSize = m_pMachineView->uimachine()->cursorSize();
        /* Apply the scale-factor if necessary: */
        cursorPosition *= scaleFactor();
        cursorSize *= scaleFactor();
        /* Take the device-pixel-ratio into account: */
        if (useUnscaledHiDPIOutput())
        {
            cursorPosition /= devicePixelRatio();
            cursorSize /= devicePixelRatio();
        }

        /* Call for a viewport update, we need to update cumulative
         * region containing previous and current cursor rectagles. */
        const QRect cursorRectangle = QRect(cursorPosition, cursorSize);
        m_pMachineView->viewport()->update(QRegion(m_cursorRectangle) + cursorRectangle);

        /* Remember current cursor rectangle: */
        m_cursorRectangle = cursorRectangle;
    }
    /* Don't forget to clear the rectangle in opposite case: */
    else if (   m_pMachineView
             && m_cursorRectangle.isValid())
    {
        /* Call for a cursor area update: */
        m_pMachineView->viewport()->update(m_cursorRectangle);
    }
}

void UIFrameBufferPrivate::prepareConnections()
{
    /* Attach EMT connections: */
    connect(this, &UIFrameBufferPrivate::sigNotifyChange,
            m_pMachineView, &UIMachineView::sltHandleNotifyChange,
            Qt::QueuedConnection);
    connect(this, &UIFrameBufferPrivate::sigNotifyUpdate,
            m_pMachineView, &UIMachineView::sltHandleNotifyUpdate,
            Qt::QueuedConnection);
    connect(this, &UIFrameBufferPrivate::sigSetVisibleRegion,
            m_pMachineView, &UIMachineView::sltHandleSetVisibleRegion,
            Qt::QueuedConnection);

    /* Attach GUI connections: */
    connect(m_pMachineView->uimachine(), &UIMachine::sigMousePointerShapeChange,
            this, &UIFrameBufferPrivate::sltMousePointerShapeOrPositionChange);
    connect(m_pMachineView->uimachine(), &UIMachine::sigCursorPositionChange,
            this, &UIFrameBufferPrivate::sltMousePointerShapeOrPositionChange);
}

void UIFrameBufferPrivate::cleanupConnections()
{
    /* Detach EMT connections: */
    disconnect(this, &UIFrameBufferPrivate::sigNotifyChange,
               m_pMachineView, &UIMachineView::sltHandleNotifyChange);
    disconnect(this, &UIFrameBufferPrivate::sigNotifyUpdate,
               m_pMachineView, &UIMachineView::sltHandleNotifyUpdate);
    disconnect(this, &UIFrameBufferPrivate::sigSetVisibleRegion,
               m_pMachineView, &UIMachineView::sltHandleSetVisibleRegion);

    /* Detach GUI connections: */
    disconnect(m_pMachineView->uimachine(), &UIMachine::sigMousePointerShapeChange,
               this, &UIFrameBufferPrivate::sltMousePointerShapeOrPositionChange);
    disconnect(m_pMachineView->uimachine(), &UIMachine::sigCursorPositionChange,
               this, &UIFrameBufferPrivate::sltMousePointerShapeOrPositionChange);
}

void UIFrameBufferPrivate::updateCoordinateSystem()
{
    /* Reset to default: */
    m_transform = QTransform();

    /* Apply the scale-factor if necessary: */
    if (scaleFactor() != 1.0)
        m_transform = m_transform.scale(scaleFactor(), scaleFactor());

    /* Take the device-pixel-ratio into account: */
    if (useUnscaledHiDPIOutput())
        m_transform = m_transform.scale(1.0 / devicePixelRatio(), 1.0 / devicePixelRatio());
}

#ifdef VBOX_WS_MAC
/* Guest pixels are BGRX, so the high byte is not necessarily opaque.
 * Normalize a small band for a direct Source copy. This avoids a temporary
 * full-frame pixmap, a backing store clear and a separate blending pass. */
static void copyOpaqueBand(uchar *dst, int dstPitch, const uchar *src, int srcPitch, int width, int height)
{
    for (int y = 0; y < height; ++y)
    {
        const QRgb *in = reinterpret_cast<const QRgb *>(src + size_t(y) * srcPitch);
        QRgb *out = reinterpret_cast<QRgb *>(dst + size_t(y) * dstPitch);
        for (int x = 0; x < width; ++x)
            out[x] = in[x] | 0xff000000U;
    }
}


static bool drawOpaqueBands(QPainter &painter, const QImage &image, const QRect &physical,
                            const QRegion &clip, qreal dpr, int scale, uint64_t &cPixels)
{
    if (   !painter.isActive() || image.format() != QImage::Format_RGB32 || image.bytesPerLine() > INT32_MAX
        || (image.bytesPerLine() & 3) || (uintptr_t(image.constBits()) & 3)
        || (dpr != 1 && dpr != 2) || painter.device()->devicePixelRatioF() != dpr
        || physical.width() < 128 || physical.height() < 32
        || qint64(physical.width()) * physical.height() < 256 * 1024)
        return false;

    /* Round outwards to whole guest pixels, retaining the actual event clip. */
    const int x = physical.left() / scale;
    const int y = physical.top() / scale;
    const int w = physical.right() / scale + 1 - x;
    const int h = physical.bottom() / scale + 1 - y;
    if (!image.rect().contains(QRect(x, y, w, h)))
        return false;
    /* A QPaintEvent may span two distant cursor positions. Clip the CPU
     * reads as well as the paint, without allocating one image per span. */
    const int rectCount = clip.rectCount();
    bool split = rectCount > 1 && rectCount <= 128;
    auto sourceRect = [dpr, scale, &physical](const QRect &logical) {
        const QRect r = QRect(logical.topLeft() * dpr, logical.size() * dpr).intersected(physical);
        return r.isEmpty() ? QRect() : QRect(QPoint(r.left() / scale, r.top() / scale),
                                               QPoint(r.right() / scale, r.bottom() / scale));
    };
    int bandWidth = w;
    if (split)
    {
        int widest = 0;
        qint64 area = 0;
        for (const QRect &r : clip)
        {
            const QRect part = sourceRect(r);
            area += qint64(part.width()) * part.height();
            widest = qMax(widest, part.width());
        }
        /* Dense regions are cheaper as one pass. */
        split = area < qint64(w) * h * 3 / 4;
        if (split)
            bandWidth = widest;
    }
    QImage band(bandWidth, qMin(scale == 1 ? 32 : 128, h), QImage::Format_ARGB32_Premultiplied);
    if (band.isNull())
        return false;

    painter.save();
    painter.setClipRegion(clip, Qt::IntersectClip);
    painter.scale(1.0 / dpr, 1.0 / dpr);
    painter.setCompositionMode(QPainter::CompositionMode_Source);
    painter.setRenderHint(QPainter::SmoothPixmapTransform, false);
    auto draw = [&](int left, int top, int width, int height) {
        cPixels += uint64_t(width) * height;
        for (int i = 0; i < height; i += band.height())
        {
            const int rows = qMin(band.height(), height - i);
            copyOpaqueBand(band.bits(), int(band.bytesPerLine()), image.constScanLine(top + i) + size_t(left) * 4,
                           int(image.bytesPerLine()), width, rows);
            painter.drawImage(QRect(scale * left, scale * (top + i), scale * width, scale * rows),
                              band, QRect(0, 0, width, rows));
        }
    };
    if (!split)
        draw(x, y, w, h);
    else
        for (const QRect &r : clip)
        {
            const QRect part = sourceRect(r);
            if (!part.isEmpty())
                draw(part.x(), part.y(), part.width(), part.height());
        }
    painter.restore();
    return true;
}


/* Exact 2x smooth scaling. Qt's ARM NEON and SSE2 rasterizers truncate
 * after vertical interpolation, then after horizontal interpolation.
 * Two floor averages give floor((3*a + b)/4) without widening channels.
 * Keep all four bytes identical to QImage::scaled, including guest X. */
#if defined(__aarch64__)
using MacPixels = uint8x16_t;
static inline MacPixels macLoad(const QRgb *src) { return vld1q_u8(reinterpret_cast<const uint8_t *>(src)); }
static inline MacPixels macAvg(MacPixels a, MacPixels b) { return vhaddq_u8(a, b); }
static inline void macZip(QRgb *dst, MacPixels a, MacPixels b)
{
    uint32x4x2_t v = { { vreinterpretq_u32_u8(a), vreinterpretq_u32_u8(b) } };
    vst2q_u32(dst, v);
}
#elif defined(__SSE2__) || defined(_M_X64)
using MacPixels = __m128i;
static inline MacPixels macLoad(const QRgb *src)
{
    return _mm_xor_si128(_mm_loadu_si128(reinterpret_cast<const MacPixels *>(src)), _mm_set1_epi8(-1));
}
static inline MacPixels macAvg(MacPixels a, MacPixels b)
{
    /* SSE2 rounds up. Work on complemented inputs until the final store. */
    return _mm_avg_epu8(a, b);
}
static inline void macZip(QRgb *dst, MacPixels a, MacPixels b)
{
    a = _mm_xor_si128(a, _mm_set1_epi8(-1));
    b = _mm_xor_si128(b, _mm_set1_epi8(-1));
    _mm_storeu_si128(reinterpret_cast<MacPixels *>(dst), _mm_unpacklo_epi32(a, b));
    _mm_storeu_si128(reinterpret_cast<MacPixels *>(dst + 4), _mm_unpackhi_epi32(a, b));
}
#endif
static inline QRgb macFloorAvg(QRgb a, QRgb b)
{
    return (a & b) + (((a ^ b) & 0xfefefefeU) >> 1);
}
static void macSmoothRow(QRgb *dst, const QRgb *a, const QRgb *b, int w, bool leftEdge, bool rightEdge)
{
    if (leftEdge)
        dst[0] = macFloorAvg(a[0], macFloorAvg(a[0], b[0]));
    int x = 0;
#if defined(__aarch64__) || defined(__SSE2__) || defined(_M_X64)
    for (; x + 4 < w; x += 4)
    {
        const MacPixels left = macLoad(a + x), right = macLoad(a + x + 1);
        const MacPixels l = macAvg(left, macAvg(left, macLoad(b + x)));
        const MacPixels r = macAvg(right, macAvg(right, macLoad(b + x + 1)));
        const MacPixels mid = macAvg(l, r);
        macZip(dst + x * 2 + 1, macAvg(l, mid), macAvg(r, mid));
    }
#endif
    for (; x + 1 < w; ++x)
    {
        const QRgb l = macFloorAvg(a[x], macFloorAvg(a[x], b[x]));
        const QRgb r = macFloorAvg(a[x + 1], macFloorAvg(a[x + 1], b[x + 1]));
        const QRgb mid = macFloorAvg(l, r);
        dst[x * 2 + 1] = macFloorAvg(l, mid);
        dst[x * 2 + 2] = macFloorAvg(r, mid);
    }
    if (rightEdge)
        dst[2 * w - 1] = macFloorAvg(a[w - 1], macFloorAvg(a[w - 1], b[w - 1]));
}

static bool macSmoothDouble(QImage &frame, const QImage &image, const QRect &update = QRect())
{
    if (   image.format() != QImage::Format_RGB32 || (image.bytesPerLine() & 3)
        || (uintptr_t(image.constBits()) & 3) || image.width() > INT32_MAX / 8 || image.height() > INT32_MAX / 2)
        return false;
    const QSize size = image.size() * 2;
    if (frame.size() != size || frame.format() != image.format() || !frame.isDetached())
    {
        if (!update.isEmpty())
            return false;
        frame = QImage();
        frame = QImage(size, image.format());
        if (frame.isNull())
            return false;
    }
    /* For a changed texel, exactly one output pixel beyond each side
     * uses that texel. Read one adjacent input on each side, clamping
     * only at the real image edges, never at an internal patch edge. */
    const QRect dirty = update.isEmpty() ? image.rect() : update;
    if (!image.rect().contains(dirty))
        return false;
    const int x0 = qMax(0, dirty.left() - 1);
    const int x1 = qMin(image.width() - 1, dirty.right() + 1);
    const int y0 = qMax(0, dirty.top() * 2 - 1);
    const int y1 = qMin(size.height() - 1, dirty.bottom() * 2 + 2);
    for (int y = y0; y <= y1; ++y)
    {
        const int adjacent = qBound(0, y / 2 + ((y & 1) ? 1 : -1), image.height() - 1);
        const QRgb *line = reinterpret_cast<const QRgb *>(image.constScanLine(y / 2)) + x0;
        const QRgb *other = reinterpret_cast<const QRgb *>(image.constScanLine(adjacent)) + x0;
        macSmoothRow(reinterpret_cast<QRgb *>(frame.scanLine(y)) + x0 * 2, line, other, x1 - x0 + 1,
                     x0 == 0, x1 == image.width() - 1);
    }
    return true;
}

/* Keep the Qt fallback if another backend uses different rounding. */
static bool macSmoothMatchesQt()
{
    QImage source(17, 7, QImage::Format_RGB32), actual;
    if (source.isNull())
        return false;
    uint32_t value = 0x253167U;
    for (int y = 0; y < source.height(); ++y)
        for (int x = 0; x < source.width(); ++x)
        {
            value = value * 1664525U + 1013904223U;
            reinterpret_cast<QRgb *>(source.scanLine(y))[x] = value;
        }
    return macSmoothDouble(actual, source)
        && actual == source.scaled(actual.size(), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
}

static bool macCanSmoothDouble()
{
    static const bool s_fCompatible = macSmoothMatchesQt();
    return s_fCompatible;
}

/* Match QImage::scaled's 16.16 source positions and eight-bit weights.
 * Using the dimensions of a cropped patch instead shifts the sample phase. */
struct UIMacScaleAxis
{
    int src;
    int dst;
    qint64 start;
    qint64 step;

    UIMacScaleAxis(int s, int d) : src(s), dst(d), start(qint64(s) * 32768 / d - 32768), step(qint64(s) * 65536 / d) {}

    int first(int pos) const
    {
        if (pos <= 0)
            return 0;
        if (pos >= src)
            return dst;
        return int(qMin(qint64(dst), (qint64(pos) * 65536 - start + step - 1) / step));
    }

    int sample(int out, unsigned &weight) const
    {
        const qint64 fixed = qMax(qint64(0), start + out * step);
        const int index = int(fixed >> 16);
        weight = index + 1 < src ? unsigned((fixed >> 8) & 255) : 0;
        return index;
    }
};

static inline QRgb macMix(QRgb a, QRgb b, unsigned f)
{
    const unsigned mask = 0x00ff00ffU;
    const unsigned rb = (a & mask) * (256 - f) + (b & mask) * f;
    const unsigned ag = ((a >> 8) & mask) * (256 - f) + ((b >> 8) & mask) * f;
    return ((rb >> 8) & mask) | (ag & (mask << 8));
}

static void macPatchUpscale(QImage &frame, const QImage &image, const QRect &r)
{
    const UIMacScaleAxis ax(image.width(), frame.width()), ay(image.height(), frame.height());
    const int left = ax.first(r.left() - 1), right = ax.first(r.right() + 1);
    const int end = ay.first(r.bottom() + 1);
    for (int y = ay.first(r.top() - 1); y < end; ++y)
    {
        unsigned fy;
        const int sy = ay.sample(y, fy);
        const QRgb *a = reinterpret_cast<const QRgb *>(image.constScanLine(sy));
        const QRgb *b = fy ? reinterpret_cast<const QRgb *>(image.constScanLine(sy + 1)) : a;
        QRgb *out = reinterpret_cast<QRgb *>(frame.scanLine(y));
        for (int x = left; x < right; ++x)
        {
            unsigned fx;
            const int sx = ax.sample(x, fx);
            const QRgb l = macMix(a[sx], b[sx], fy);
            out[x] = fx ? macMix(l, macMix(a[sx + 1], b[sx + 1], fy), fx) : l;
        }
    }
}

static bool macCheckFractional()
{
    QImage src(17, 13, QImage::Format_RGB32);
    QImage dst(29, 21, QImage::Format_RGB32);
    if (src.isNull() || dst.isNull())
        return false;
    for (int y = 0; y < src.height(); ++y)
        for (int x = 0; x < src.width(); ++x)
            reinterpret_cast<QRgb *>(src.scanLine(y))[x] = 0xff000000U | ((x * 971731U + y * 65791U) & 0xffffffU);
    macPatchUpscale(dst, src, src.rect());
    return dst == src.scaled(dst.size(), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
}

static bool patchSmoothDouble(QImage &frame, const QImage &image, const UIMacScaleDamage &damage)
{
    if (   damage.full || !damage.right || damage.right > image.width() || damage.bottom > image.height()
        || !frame.isDetached() || image.format() != QImage::Format_RGB32 || frame.format() != image.format()
        || (image.bytesPerLine() & 3) || (uintptr_t(image.constBits()) & 3)
        || frame.width() < image.width() || frame.height() < image.height()
        || frame.width() > 32768 || frame.height() > 32768)
        return false;
    const bool doubled = frame.size() == image.size() * 2;
    if (doubled)
    {
        if (!macCanSmoothDouble())
            return false;
    }
    else
    {
        static const bool s_fCompatible = macCheckFractional();
        if (!s_fCompatible)
            return false;
    }
    const QRect bounds(damage.left, damage.top, damage.right - damage.left, damage.bottom - damage.top);
    const qint64 limit = qint64(image.width()) * image.height() / (doubled ? 4 : 8);
    const bool split = !damage.merged && damage.count > 1
                    && qint64(bounds.width()) * bounds.height() > qMin(limit, qint64(16384));
    const unsigned count = split ? damage.count : 1;
    auto rect = [&](unsigned i) {
        const auto &p = damage.parts[i];
        return split ? QRect(p.x, p.y, p.w, p.h) : bounds;
    };
    qint64 pixels = 0;
    for (unsigned i = 0; i < count; ++i)
        pixels += qint64(rect(i).width()) * rect(i).height();
    if (split && pixels >= qint64(bounds.width()) * bounds.height())
    {
        if (qint64(bounds.width()) * bounds.height() > limit)
            return false;
        if (doubled)
            return macSmoothDouble(frame, image, bounds);
        macPatchUpscale(frame, image, bounds);
        return true;
    }
    if (pixels > limit)
        return false;
    for (unsigned i = 0; i < count; ++i)
        if (!doubled)
            macPatchUpscale(frame, image, rect(i));
        else if (!macSmoothDouble(frame, image, rect(i)))
            return false;
    return true;
}


/* Keep the sample origin stable across paint events. With fractional scaling,
 * Qt's rasterizer can round to a different source pixel when a span starts
 * at a different clip edge. Render only the touched, screen-aligned tiles.
 * The scratch image is reused across the entire paint, not per tile. */
static void drawScaledGuestImage(QPainter &painter, const QImage &image, const QSize &size,
                                 const QRect &dirty, const QPoint &scroll, bool fSmooth)
{
    const QRect visible = dirty.translated(scroll).intersected(QRect(QPoint(), size));
    if (visible.isEmpty())
        return;

    const int side = 256;
    const bool fExact =    (size.width() == image.width() || size.width() == image.width() * 2)
                        && (size.height() == image.height() || size.height() == image.height() * 2);
    QImage tile;
    if (!fExact)
        tile = QImage(side, side, QImage::Format_RGB32);
    if (tile.isNull())
    {
        /* Exact 1:1 or 2:1 sampling, or allocation failure. */
        painter.setRenderHint(QPainter::SmoothPixmapTransform, fSmooth);
        painter.drawImage(QRectF(-scroll.x(), -scroll.y(), size.width(), size.height()), image, QRectF(image.rect()));
        return;
    }

    QPainter raster(&tile);
    raster.setRenderHint(QPainter::SmoothPixmapTransform, fSmooth);
    raster.setCompositionMode(QPainter::CompositionMode_Source);
    for (int y = visible.top() / side * side; y <= visible.bottom(); y += side)
        for (int x = visible.left() / side * side; x <= visible.right(); x += side)
        {
            raster.drawImage(QRectF(-x, -y, size.width(), size.height()), image, QRectF(image.rect()));
            /* Never copy the unused portion of an edge tile. */
            const QRect part = visible.intersected(QRect(x, y, side, side));
            painter.drawImage(part.topLeft() - scroll, tile, part.translated(-x, -y));
        }
}
#endif /* VBOX_WS_MAC */

void UIFrameBufferPrivate::paintDefault(QPaintEvent *pEvent)
{
    /* Make sure cached image is valid: */
    if (m_image.isNull())
        return;

    QSize effectiveSize = scaledSize().isValid() ? scaledSize() : m_image.size();
    if (!useUnscaledHiDPIOutput() && devicePixelRatio() != 1.0)
        effectiveSize *= devicePixelRatio();
    if (effectiveSize.isEmpty())
        return;

    const bool fScale = effectiveSize != m_image.size();
    const Qt::TransformationMode enmMode = fScale
        ? transformationMode(scalingOptimizationType(), m_pMachineView->visualStateType() == UIVisualStateType_Scale
                                                       ? 0.0 : scaleFactor())
        : Qt::FastTransformation;
    QImage scaled;
#ifdef VBOX_WS_MAC
    /* Only nearest-neighbour 2x draws have identical sample positions on
     * the Qt raster and QImage::scaled paths. Preserve the original filter
     * and rounding for fractional scaling and smooth HiDPI output. */
    const bool fDirect = enmMode == Qt::FastTransformation && effectiveSize == m_image.size() * 2;
    if (fScale && !fDirect)
    {
        /* A single update can produce several paint events (cursor, expose,
         * clipped redraws). Cache only the scaled guest pixels, never the
         * overlays. A notification during scaling invalidates the next paint. */
        uint64_t uGeneration = m_uImageGeneration.load(std::memory_order_acquire);
        if (   m_uScaledGeneration != uGeneration || m_scaledMode != enmMode
            || m_scaledFrame.size() != effectiveSize)
        {
            UIMacScaleDamage damage;
            {
                /* Take the bounds and their generation together. A concurrent
                 * notification after this snapshot goes to the next paint. */
                std::lock_guard<std::mutex> guard(m_notifyMutex);
                uGeneration = m_uImageGeneration.load(std::memory_order_acquire);
                damage = m_scaleDamage;
                m_scaleDamage = UIMacScaleDamage();
            }
            uint64_t const nsStart = RTTimeNanoTS();
            if (   m_scaledMode == Qt::SmoothTransformation && enmMode == m_scaledMode
                && m_scaledFrame.size() == effectiveSize && patchSmoothDouble(m_scaledFrame, m_image, damage))
            {
                if (effectiveSize == m_image.size() * 2)
                    ++m_cPatchedScales;
                else
                    ++m_cFractionalPatches;
            }
            else if (   enmMode == Qt::SmoothTransformation && effectiveSize == m_image.size() * 2
                     && macCanSmoothDouble() && macSmoothDouble(m_scaledFrame, m_image))
                ++m_cSmoothDoubles;
            else
            {
                m_scaledFrame = QImage();
                m_scaledFrame = m_image.scaled(effectiveSize, Qt::IgnoreAspectRatio, enmMode);
            }
            m_nsScaling += RTTimeNanoTS() - nsStart;
            ++m_cScales;
            m_uScaledGeneration = uGeneration;
            m_scaledMode = enmMode;
        }
        else
            ++m_cScaleHits;
        scaled = m_scaledFrame;
    }
    else
        m_scaledFrame = QImage();
#else
    if (fScale)
        scaled = m_image.scaled(effectiveSize, Qt::IgnoreAspectRatio, enmMode);
#endif

    /* Prepare the base and hidpi paint rectangles: */
    QRect paintRect = pEvent->rect();
    /* Adjust original rectangle the way that it can be fractionally upscaled to int values: */
    if (smallestDenominator() != -1)
    {
        paintRect.setLeft(roundNumberUpToNearest(paintRect.left(), smallestDenominator(), false /* up */));
        paintRect.setTop(roundNumberUpToNearest(paintRect.top(), smallestDenominator(), false /* up */));
        paintRect.setWidth(roundNumberUpToNearest(paintRect.width(), smallestDenominator(), true /* up */));
        paintRect.setHeight(roundNumberUpToNearest(paintRect.height(), smallestDenominator(), true /* up */));
    }
    QRect paintRectHiDPI = paintRect;

    /* Take the device-pixel-ratio into account: */
    paintRectHiDPI.moveTo(paintRectHiDPI.topLeft() * devicePixelRatio());
    paintRectHiDPI.setSize(paintRectHiDPI.size() * devicePixelRatio());

#ifdef VBOX_WS_MAC
    const bool fInBounds = QRect(QPoint(), effectiveSize).contains(paintRectHiDPI);
    bool fPainted = false;
#endif
    /* Make sure hidpi paint rectangle is within the image boundary: */
    paintRectHiDPI &= QRect(QPoint(0, 0), effectiveSize);
    if (paintRectHiDPI.isEmpty())
        return;

    /* Create painter: */
    QPainter painter(m_pMachineView->viewport());

    /* Depending on visual-state type: */
    switch (m_pMachineView->visualStateType())
    {
        case UIVisualStateType_Normal:
        case UIVisualStateType_Fullscreen:
        case UIVisualStateType_Scale:
        {
#ifdef VBOX_WS_MAC
            if (   fInBounds && (fDirect || !fScale || !scaled.isNull())
                && !m_pMachineView->contentsX() && !m_pMachineView->contentsY()
                && drawOpaqueBands(painter, scaled.isNull() ? m_image : scaled, paintRectHiDPI, pEvent->region(),
                                   devicePixelRatio(), fDirect ? 2 : 1, m_cNormalizedPixels))
            {
                fPainted = true;
                if (fDirect)
                    ++m_cOpaqueDoubles;
                else
                    ++m_cOpaqueCopies;
            }
            else
            {
                /* BGRX can have a zero X byte. Keep the original opaque
                 * background for paths that do not normalize it first. */
                painter.setCompositionMode(QPainter::CompositionMode_Source);
                painter.fillRect(paintRect, QColor(Qt::black));
            }
            painter.setCompositionMode(QPainter::CompositionMode_SourceAtop);
#endif /* VBOX_WS_MAC */

            break;
        }
        case UIVisualStateType_Seamless:
        {
            /* Adjust painter for erasing: */
            lock();
            painter.setClipRegion(QRegion(paintRect) - m_syncVisibleRegion);
            painter.setCompositionMode(QPainter::CompositionMode_Clear);
            unlock();

            /* Erase hidpi rectangle: */
            eraseImageRect(painter, paintRectHiDPI,
                           devicePixelRatio());

            /* Adjust painter for painting: */
            lock();
            painter.setClipRegion(QRegion(paintRect) & m_syncVisibleRegion);
            painter.setCompositionMode(QPainter::CompositionMode_SourceOver);
            unlock();

#ifdef VBOX_WITH_TRANSLUCENT_SEAMLESS
            /* In case of translucent seamless for Qt5 we need to fill the backing store first: */
            painter.setCompositionMode(QPainter::CompositionMode_Source);
            painter.fillRect(paintRect, QColor(Qt::black));
            painter.setCompositionMode(QPainter::CompositionMode_SourceAtop);
#endif /* VBOX_WITH_TRANSLUCENT_SEAMLESS */

            break;
        }
        default:
            break;
    }

    /* Keep the mapping anchored to the complete screen. Scaling each dirty
     * rectangle independently rounds fractional edges and leaves seams. */
#ifdef VBOX_WS_MAC
    if (!fPainted && fScale && scaled.isNull())
    {
        /* Fast integer scaling, or bounded fallback on allocation failure.
         * Keep the composition mode selected for this window above. */
        const qreal dDpr = devicePixelRatio();
        painter.save();
        painter.setClipRegion(pEvent->region(), Qt::IntersectClip);
        painter.scale(1.0 / dDpr, 1.0 / dDpr);
        drawScaledGuestImage(painter, m_image, effectiveSize, paintRectHiDPI,
                             QPoint(m_pMachineView->contentsX(), m_pMachineView->contentsY()),
                             enmMode == Qt::SmoothTransformation);
        painter.restore();
    }
    else if (!fPainted)
#endif
        drawImageRect(painter, fScale ? scaled : m_image, paintRectHiDPI,
                      m_pMachineView->contentsX(), m_pMachineView->contentsY(), devicePixelRatio());

    /* Paint cursor if it has valid shape and position.
     * Also, please take into account, we are not currently painting
     * framebuffer cursor if mouse integration is supported and enabled. */
    if (   !m_cursorRectangle.isNull()
        && !m_pMachineView->uimachine()->isHidingHostPointer()
        && m_pMachineView->uimachine()->isValidPointerShapePresent()
        && m_pMachineView->uimachine()->isValidCursorPositionPresent()
        && (   !m_pMachineView->uimachine()->isMouseIntegrated()
            || !m_pMachineView->uimachine()->isMouseSupportsAbsolute()))
    {
        /* Acquire session cursor shape pixmap: */
        QPixmap cursorPixmap = m_pMachineView->uimachine()->cursorShapePixmap();

        /* Take the device-pixel-ratio into account: */
        cursorPixmap.setDevicePixelRatio(devicePixelRatio());

        /* Draw sub-pixmap: */
        painter.drawPixmap(m_cursorRectangle, cursorPixmap);
    }
}

/* static */
Qt::TransformationMode UIFrameBufferPrivate::transformationMode(ScalingOptimizationType type, double dScaleFactor /* = 0 */)
{
    switch (type)
    {
        /* Check if optimization type is forced to be 'Performance': */
        case ScalingOptimizationType_Performance: return Qt::FastTransformation;
        default: break;
    }
    /* For integer-scaling we are choosing the 'Performance' optimization type ourselves: */
    return dScaleFactor && floor(dScaleFactor) == dScaleFactor ? Qt::FastTransformation : Qt::SmoothTransformation;;
}

/* static */
void UIFrameBufferPrivate::eraseImageRect(QPainter &painter, const QRect &rect,
                                          double dDevicePixelRatio)
{
    /* Prepare sub-pixmap: */
    QPixmap subPixmap = QPixmap(rect.width(), rect.height());
    /* Take the device-pixel-ratio into account: */
    subPixmap.setDevicePixelRatio(dDevicePixelRatio);

    /* Which point we should draw corresponding sub-pixmap? */
    QPoint paintPoint = rect.topLeft();
    /* Take the device-pixel-ratio into account: */
    paintPoint /= dDevicePixelRatio;

    /* Draw sub-pixmap: */
    painter.drawPixmap(paintPoint, subPixmap);
}

/* static */
void UIFrameBufferPrivate::drawImageRect(QPainter &painter, const QImage &image, const QRect &rect,
                                         int iContentsShiftX, int iContentsShiftY,
                                         double dDevicePixelRatio)
{
    /* Calculate offset: */
    const size_t offset = (rect.x() + iContentsShiftX) * image.depth() / 8 +
                          (rect.y() + iContentsShiftY) * image.bytesPerLine();

    /* Restrain boundaries: */
    const int iSubImageWidth = qMin(rect.width(), image.width() - rect.x() - iContentsShiftX);
    const int iSubImageHeight = qMin(rect.height(), image.height() - rect.y() - iContentsShiftY);

    /* Create sub-image (no copy involved): */
    QImage subImage = QImage(image.bits() + offset,
                             iSubImageWidth, iSubImageHeight,
                             image.bytesPerLine(), image.format());

    /* Create sub-pixmap on the basis of sub-image above (1st copy involved): */
    QPixmap subPixmap = QPixmap::fromImage(subImage);
    /* Take the device-pixel-ratio into account: */
    subPixmap.setDevicePixelRatio(dDevicePixelRatio);

    /* Which point we should draw corresponding sub-pixmap? */
    QPoint paintPoint = rect.topLeft();
    /* Take the device-pixel-ratio into account: */
    paintPoint /= dDevicePixelRatio;

    /* Draw sub-pixmap: */
    painter.drawPixmap(paintPoint, subPixmap);
}

/* static */
int UIFrameBufferPrivate::greatestCommonDivisor(int a, int b)
{
    /* Using simple Euclidean algorithm: */
    while (b)
    {
        a %= b;
        qSwap(a, b);
    }
    return a;
}

/* static */
int UIFrameBufferPrivate::roundNumberUpToNearest(int iNumber, int iNearest, bool fUp)
{
    /* Round passed iNumber up to iNearest: */
    int iResult = (iNumber / iNearest) * iNearest;
    /* Append iNearest if requested: */
    if (fUp && iResult < iNumber)
        iResult += iNearest;
    return iResult;
}


UIFrameBuffer::UIFrameBuffer()
    : m_fInitialized(false)
{
    prepare();
}

UIFrameBuffer::~UIFrameBuffer()
{
    cleanup();
}

HRESULT UIFrameBuffer::init(UIMachineView *pMachineView)
{
    const HRESULT rc = m_pFrameBuffer->init(pMachineView);
    m_fInitialized = true;
    return rc;
}

void UIFrameBuffer::attach()
{
    m_pFrameBuffer->attach();
}

void UIFrameBuffer::detach()
{
    m_pFrameBuffer->detach();
}

uchar *UIFrameBuffer::address()
{
    return m_pFrameBuffer->address();
}

int UIFrameBuffer::width() const
{
    return m_pFrameBuffer->width();
}

int UIFrameBuffer::height() const
{
    return m_pFrameBuffer->height();
}

int UIFrameBuffer::bitsPerPixel() const
{
    return m_pFrameBuffer->bitsPerPixel();
}

qsizetype UIFrameBuffer::bytesPerLine() const
{
    return m_pFrameBuffer->bytesPerLine();
}

void UIFrameBuffer::setView(UIMachineView *pMachineView)
{
    m_pFrameBuffer->setView(pMachineView);
}

void UIFrameBuffer::setMarkAsUnused(bool fUnused)
{
    m_pFrameBuffer->setMarkAsUnused(fUnused);
}

QSize UIFrameBuffer::scaledSize() const
{
    return m_pFrameBuffer->scaledSize();
}

void UIFrameBuffer::setScaledSize(const QSize &size /* = QSize() */)
{
    m_pFrameBuffer->setScaledSize(size);
}

int UIFrameBuffer::convertHostXTo(int iX) const
{
    return m_pFrameBuffer->convertHostXTo(iX);
}

int UIFrameBuffer::convertHostYTo(int iY) const
{
    return m_pFrameBuffer->convertHostXTo(iY);
}

double UIFrameBuffer::scaleFactor() const
{
    return m_pFrameBuffer->scaleFactor();
}

void UIFrameBuffer::setScaleFactor(double dScaleFactor)
{
    m_pFrameBuffer->setScaleFactor(dScaleFactor);
}

double UIFrameBuffer::devicePixelRatio() const
{
    return m_pFrameBuffer->devicePixelRatio();
}

void UIFrameBuffer::setDevicePixelRatio(double dDevicePixelRatio)
{
    m_pFrameBuffer->setDevicePixelRatio(dDevicePixelRatio);
}

bool UIFrameBuffer::useUnscaledHiDPIOutput() const
{
    return m_pFrameBuffer->useUnscaledHiDPIOutput();
}

void UIFrameBuffer::setUseUnscaledHiDPIOutput(bool fUseUnscaledHiDPIOutput)
{
    m_pFrameBuffer->setUseUnscaledHiDPIOutput(fUseUnscaledHiDPIOutput);
}

ScalingOptimizationType UIFrameBuffer::scalingOptimizationType() const
{
    return m_pFrameBuffer->scalingOptimizationType();
}

void UIFrameBuffer::setScalingOptimizationType(ScalingOptimizationType type)
{
    m_pFrameBuffer->setScalingOptimizationType(type);
}

void UIFrameBuffer::handleNotifyChange(int iWidth, int iHeight)
{
    m_pFrameBuffer->handleNotifyChange(iWidth, iHeight);
}

void UIFrameBuffer::handlePaintEvent(QPaintEvent *pEvent)
{
    m_pFrameBuffer->handlePaintEvent(pEvent);
}

void UIFrameBuffer::handleSetVisibleRegion(const QRegion &region)
{
    m_pFrameBuffer->handleSetVisibleRegion(region);
}

void UIFrameBuffer::performResize(int iWidth, int iHeight)
{
    m_pFrameBuffer->performResize(iWidth, iHeight);
}

void UIFrameBuffer::performRescale()
{
    m_pFrameBuffer->performRescale();
}

void UIFrameBuffer::viewportResized(QResizeEvent *pEvent)
{
    m_pFrameBuffer->viewportResized(pEvent);
}

void UIFrameBuffer::prepare()
{
    /* Creates COM object we are linked to: */
    m_pFrameBuffer.createObject();

    /* Take scaling optimization type into account: */
    setScalingOptimizationType(gEDataManager->scalingOptimizationType(uiCommon().managedVMUuid()));
}

void UIFrameBuffer::cleanup()
{
    /* Detach COM object we are linked to: */
    m_pFrameBuffer.setNull();
}

#include "UIFrameBuffer.moc"
