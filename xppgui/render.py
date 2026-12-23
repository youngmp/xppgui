"""
Painting XPP's display lists with Qt, and turning Qt input into X events.

XCanvas shows one or more XPP windows (with their mapped subwindows) at
their XPP geometry.  It keeps a backing pixmap per XPP window and only
paints the primitives added since the last frame, so long trajectories
draw incrementally while XPP integrates.  Primitives drawn in XOR mode
(rubber bands, cross-hairs) are painted on top every frame.

Mouse and keyboard input on the canvas is forwarded to the XPP window
under the pointer, in that window's coordinates, the way an X server
would deliver it; so XPP's own code handles clicks in the plot, zoom
boxes, the AUTO point picker and so on.
"""
import struct

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal, QSize
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QPainter, QPen,
                           QPixmap, QPolygonF, QBrush, QFontDatabase)
from PySide6.QtWidgets import QWidget, QSizePolicy

from . import core as X

# XPP's symbol font maps Latin letters to Greek ones
_GREEK = dict(zip("abgdezhqiklmnxoprstufcywABGDEZHQIKLMNXOPRSTUFCYW",
                  "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"))

_MONO = None


def mono_family():
    global _MONO
    if _MONO is None:
        f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        _MONO = f.family()
    return _MONO


def qt_key_to_x(ev):
    """Map a QKeyEvent to (keysym, state) or None."""
    k = ev.key()
    mods = ev.modifiers()
    state = (X.ShiftMask if mods & Qt.ShiftModifier else 0) | \
        (X.ControlMask if mods & Qt.ControlModifier else 0)
    special = {
        Qt.Key_Return: "Return", Qt.Key_Enter: "Return", Qt.Key_Escape: "Escape",
        Qt.Key_Backspace: "BackSpace", Qt.Key_Tab: "Tab", Qt.Key_Delete: "Delete",
        Qt.Key_Home: "Home", Qt.Key_End: "End", Qt.Key_Left: "Left", Qt.Key_Right: "Right",
        Qt.Key_Up: "Up", Qt.Key_Down: "Down", Qt.Key_PageUp: "PageUp",
        Qt.Key_PageDown: "PageDown",
    }
    if k in special:
        return X.XK[special[k]], state
    t = ev.text()
    if t and 32 <= ord(t[0]) < 127:
        return ord(t[0]), state & ~X.ShiftMask
    return None


class Painter:
    """Paints display-list primitives with XPP's pixel geometry."""

    def __init__(self, core, invert=False):
        self.core = core
        self.invert = invert
        self._fonts = {}
        self._pens = {}

    def color(self, rgb):
        if self.invert:
            if rgb == 0xFFFFFF:
                rgb = 0x1E2228
            elif rgb == 0x000000:
                rgb = 0xE6E8EB
        return QColor((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255)

    def qfont(self, fid):
        f = self._fonts.get(fid)
        if f is None:
            w, h, asc, sym = self.core.font(fid) if fid else (7, 13, 10, False)
            f = QFont(mono_family())
            f.setPixelSize(max(6, int(h * 0.82)))
            f.setStyleHint(QFont.Monospace)
            fm = QFontMetrics(f)
            cw = fm.horizontalAdvance("M") or 1
            stretch = int(100 * w / cw)
            if 50 < stretch < 200:
                f.setStretch(stretch)
            f = (f, sym, w)
            self._fonts[fid] = f
        return f

    def paint(self, p, ops, txt):
        last = None
        for o in ops:
            key = (o.fg, o.lw, o.dash)
            if key != last:
                pen = QPen(self.color(o.fg))
                pen.setWidthF(max(1.0, float(o.lw)))
                pen.setCapStyle(Qt.FlatCap)
                if o.dash:
                    pen.setStyle(Qt.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                last = key
            t = o.type
            if t == X.XOP_LINE:
                p.drawLine(QPointF(o.x + .5, o.y + .5), QPointF(o.x2 + .5, o.y2 + .5))
            elif t == X.XOP_POINT:
                p.drawPoint(QPointF(o.x + .5, o.y + .5))
            elif t == X.XOP_RECT:
                p.drawRect(QRectF(o.x + .5, o.y + .5, o.w, o.h))
            elif t == X.XOP_FILLRECT:
                p.fillRect(QRect(o.x, o.y, o.w, o.h), self.color(o.fg))
            elif t in (X.XOP_ARC, X.XOP_FILLARC):
                r = QRectF(o.x, o.y, o.w, o.h)
                if t == X.XOP_FILLARC:
                    p.setBrush(QBrush(self.color(o.fg)))
                    if abs(o.a2) >= 360 * 64:
                        p.drawEllipse(r)
                    else:
                        p.drawPie(r, o.a1 // 4, o.a2 // 4)
                    p.setBrush(Qt.NoBrush)
                else:
                    if abs(o.a2) >= 360 * 64:
                        p.drawEllipse(r)
                    else:
                        p.drawArc(r, o.a1 // 4, o.a2 // 4)
            elif t == X.XOP_TEXT:
                s = txt[o.text:o.text + o.tlen].decode("latin-1", "replace")
                f, sym, cw = self.qfont(o.font)
                if sym:
                    s = "".join(_GREEK.get(c, c) for c in s)
                p.setFont(f)
                p.drawText(QPointF(o.x, o.y), s)
            elif t == X.XOP_FILLPOLY:
                xy = struct.unpack_from("%di" % (o.tlen // 4), txt, o.text)
                p.save()
                p.setRenderHint(QPainter.Antialiasing, False)   # no seams between facets
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(self.color(o.fg)))
                p.drawPolygon(QPolygonF([QPointF(o.x + a, o.y + b) for a, b in zip(xy[::2], xy[1::2])]))
                p.restore()


class _Backing:
    __slots__ = ("pix", "gen", "drawn", "size", "bg", "dpr")

    def __init__(self):
        self.pix = None
        self.gen = -1
        self.drawn = 0
        self.size = None
        self.bg = None
        self.dpr = 1.0


class XCanvas(QWidget):
    """Shows XPP windows.  `roots` is a list of window ids; each is drawn
    at (x - ox, y - oy) where (ox, oy) is the position of the first root,
    or at the origin for a single top-level window."""

    clicked = Signal()

    def __init__(self, core, parent=None, roots=(), toplevel=False):
        super().__init__(parent)
        self.core = core
        self.roots = list(roots)
        self.toplevel = toplevel
        self.painter = Painter(core)
        self._back = {}
        self._hover = None
        self._pressed = None
        self._grab_win = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._serial = None
        self.wants_resize = None   # callback(w, h)
        self.cursor_pos_cb = None  # callback(window, x, y) for hover readouts
        # fit=True: scale XPP's window to fit the widget and center it
        # (used where the widget's size is ours, not XPP's, e.g. the AUTO
        # stability circle)
        self.fit = False
        self.on_key = None

    def set_invert(self, inv):
        self.painter.invert = inv
        self._back.clear()
        self._fonts_reset()
        self.update()

    def _fonts_reset(self):
        self.painter._fonts.clear()

    def set_roots(self, roots):
        if list(roots) != self.roots:
            self.roots = list(roots)
            self.update()

    # ---- geometry -----------------------------------------------------
    def _origin(self):
        if not self.roots:
            return 0, 0
        if self.toplevel:
            return 0, 0
        i = self.core.info(self.roots[0])
        return (i.x, i.y) if i else (0, 0)

    def _tree(self):
        """[(info, abs_x, abs_y)] in paint order."""
        out = []
        ox, oy = self._origin()

        def rec(info, ax, ay):
            out.append((info, ax, ay))
            kids = [self.core.info(c) for c in self.core.children(info.id)]
            kids = [k for k in kids if k and k.mapped]
            kids.sort(key=lambda k: k.stack)
            for k in kids:
                rec(k, ax + k.x + k.bw, ay + k.y + k.bw)

        infos = [self.core.info(r) for r in self.roots]
        infos = [i for i in infos if i and (i.mapped or self.toplevel)]
        infos.sort(key=lambda k: k.stack)
        for i in infos:
            if self.toplevel:
                rec(i, 0, 0)
            else:
                rec(i, i.x - ox, i.y - oy)
        return out

    def content_size(self):
        tree = self._tree()
        if not tree:
            return QSize(200, 150)
        w = max(a + i.w for i, a, b in tree)
        h = max(b + i.h for i, a, b in tree)
        return QSize(w, h)

    # ---- painting -----------------------------------------------------
    def _backing(self, info):
        b = self._back.get(info.id)
        if b is None:
            b = self._back[info.id] = _Backing()
        dpr = self.devicePixelRatioF()
        size = (info.w, info.h)
        if b.pix is None or b.size != size or b.gen != info.gen or b.bg != info.bg \
                or b.dpr != dpr or info.nops < b.drawn:
            pm = QPixmap(max(1, int(info.w * dpr)), max(1, int(info.h * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(self.painter.color(info.bg))
            b.pix, b.size, b.gen, b.drawn, b.bg, b.dpr = pm, size, info.gen, 0, info.bg, dpr
        if info.nops > b.drawn:
            gen, ops, txt = self.core.ops(info.id, start=b.drawn)
            if gen != b.gen:
                b.gen = -1
                return self._backing(self.core.info(info.id) or info)
            p = QPainter(b.pix)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.TextAntialiasing, True)
            self.painter.paint(p, ops, txt)
            p.end()
            b.drawn += len(ops)
        return b

    def _button_label(self, info):
        """XPP's buttons are small bordered windows holding one string.
        Returns that string if `info` looks like one, else None."""
        if not self.toplevel or not self.roots or info.id == self.roots[0]:
            return None
        if info.bw <= 0 or info.h > 40 or info.nops == 0 or info.nops > 3 or info.nxops:
            return None
        if self.core.children(info.id):
            return None
        gen, ops, txt = self.core.ops(info.id)
        texts = [o for o in ops if o.type == X.XOP_TEXT]
        if len(texts) != 1 or any(o.type not in (X.XOP_TEXT, X.XOP_FILLRECT) for o in ops):
            return None
        o = texts[0]
        return txt[o.text:o.text + o.tlen].decode("latin-1", "replace").strip()

    def _paint_button(self, p, info, ax, ay, label):
        from . import theme
        c = theme.colors()
        hot = self._hover == info.id or info.bw >= 2
        r = QRectF(ax - info.bw + 0.5, ay - info.bw + 0.5, info.w + 2 * info.bw - 1, info.h + 2 * info.bw - 1)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(theme.ACCENT if hot else c["border"]), 1))
        p.setBrush(QColor(c["sel"] if hot else c["panel"]))
        p.drawRoundedRect(r, 4, 4)
        f = QFont(self.font())
        f.setPixelSize(max(9, min(13, info.h - 4)))
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        p.drawText(r, Qt.AlignCenter, label)
        p.restore()

    def _fit_transform(self):
        """(scale, dx, dy) mapping XPP window pixels to widget pixels."""
        if not self.fit:
            return 1.0, 0.0, 0.0
        cs = self.content_size()
        if cs.width() <= 0 or cs.height() <= 0:
            return 1.0, 0.0, 0.0
        sc = min(self.width() / cs.width(), self.height() / cs.height())
        return sc, (self.width() - cs.width() * sc) / 2.0, (self.height() - cs.height() * sc) / 2.0

    def _map(self, posf):
        """Widget position -> XPP window position (QPoint)."""
        sc, dx, dy = self._fit_transform()
        return QPoint(int((posf.x() - dx) / sc), int((posf.y() - dy) / sc))

    def _paint_fit(self, p):
        # drawn as vectors at the fitted scale, so it stays crisp
        sc, dx, dy = self._fit_transform()
        p.translate(dx, dy)
        p.scale(sc, sc)
        p.setRenderHint(QPainter.Antialiasing, True)
        for info, ax, ay in self._tree():
            p.save()
            p.translate(ax, ay)
            p.fillRect(QRectF(0, 0, info.w, info.h), self.painter.color(info.bg))
            gen, ops, txt = self.core.ops(info.id)
            self.painter.paint(p, ops, txt)
            if info.nxops:
                gen, xops, txt = self.core.ops(info.id, xor=True)
                self.painter.paint(p, xops, txt)
            p.restore()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), self.palette().window())
        if self.fit:
            self._paint_fit(p)
            p.end()
            return
        live = set()
        for info, ax, ay in self._tree():
            live.add(info.id)
            label = self._button_label(info)
            if label:
                self._paint_button(p, info, ax, ay, label)
                continue
            b = self._backing(info)
            p.drawPixmap(ax, ay, b.pix)
            if info.bw and not self.toplevel and info.id not in self.roots:
                pass
            if info.nxops:
                gen, xops, txt = self.core.ops(info.id, xor=True)
                p.save()
                p.translate(ax, ay)
                p.setRenderHint(QPainter.Antialiasing, False)
                p.setCompositionMode(QPainter.RasterOp_SourceXorDestination)
                self.painter.paint(p, xops, txt)
                p.restore()
            if info.bw and self.toplevel and info.id != self.roots[0]:
                p.setPen(QPen(self.painter.color(info.border), info.bw))
                p.drawRect(ax - 1, ay - 1, info.w + 1, info.h + 1)
        if not self.toplevel and len(self.roots) > 1:
            # outline extra graphics windows, highlight the current one
            _, cur = self.core.graph_windows()
            for idx, r in enumerate(self.roots):
                i = self.core.info(r)
                if not i or not i.mapped:
                    continue
                ox, oy = self._origin()
                pen = QPen(QColor("#2a9d8f") if idx == cur else QColor(128, 128, 128, 160))
                pen.setWidth(2 if idx == cur else 1)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawRect(i.x - ox, i.y - oy, i.w - 1, i.h - 1)
        p.end()
        for k in list(self._back):
            if k not in live:
                del self._back[k]

    def refresh(self):
        self.update()

    # ---- input --------------------------------------------------------
    def _target(self, pos):
        """Deepest mapped XPP window under pos: (info, local_x, local_y)."""
        hit = None
        for info, ax, ay in self._tree():
            if ax <= pos.x() < ax + info.w and ay <= pos.y() < ay + info.h:
                hit = (info, pos.x() - ax, pos.y() - ay)
        return hit

    def _deliver(self, pos, mask):
        """Like X: the event goes to the deepest window selecting it, else
        propagates up; returns (win, x, y) or None."""
        tree = self._tree()
        chain = []
        for info, ax, ay in tree:
            if ax <= pos.x() < ax + info.w and ay <= pos.y() < ay + info.h:
                chain.append((info, ax, ay))
        for info, ax, ay in reversed(chain):
            if info.mask & mask or not self.toplevel:
                return info.id, pos.x() - ax, pos.y() - ay
        if chain:
            info, ax, ay = chain[-1]
            return info.id, pos.x() - ax, pos.y() - ay
        return None

    def mousePressEvent(self, ev):
        self.setFocus()
        self.clicked.emit()
        pos = self._map(ev.position())
        t = self._deliver(pos, X.ButtonPressMask)
        if not t:
            return
        btn = {Qt.LeftButton: 1, Qt.MiddleButton: 2, Qt.RightButton: 3}.get(ev.button(), 1)
        self._grab_win = t
        self.core.push_button(t[0], t[1], t[2], btn, True, self._state(ev))

    def mouseReleaseEvent(self, ev):
        pos = self._map(ev.position())
        btn = {Qt.LeftButton: 1, Qt.MiddleButton: 2, Qt.RightButton: 3}.get(ev.button(), 1)
        if self._grab_win:
            win = self._grab_win[0]
            ax, ay = self._abs_of(win)
            self.core.push_button(win, pos.x() - ax, pos.y() - ay, btn, False, self._state(ev))
        self._grab_win = None

    def _abs_of(self, win):
        for info, ax, ay in self._tree():
            if info.id == win:
                return ax, ay
        return 0, 0

    def _state(self, ev):
        s = 0
        if ev.modifiers() & Qt.ShiftModifier:
            s |= X.ShiftMask
        if ev.modifiers() & Qt.ControlModifier:
            s |= X.ControlMask
        b = ev.buttons()
        if b & Qt.LeftButton:
            s |= 1 << 8
        if b & Qt.MiddleButton:
            s |= 1 << 9
        if b & Qt.RightButton:
            s |= 1 << 10
        return s

    def mouseMoveEvent(self, ev):
        pos = self._map(ev.position())
        hit = self._target(pos)
        if self.toplevel:
            # crossing events for XPP's button highlights
            hid = hit[0].id if hit else None
            if hid != self._hover:
                if self._hover:
                    self.core.push_crossing(self._hover, False)
                if hid:
                    self.core.push_crossing(hid, True)
                self._hover = hid
                self.update()
        if self.cursor_pos_cb and hit:
            self.cursor_pos_cb(hit[0].id, hit[1], hit[2])
        if self._grab_win:
            win = self._grab_win[0]
            ax, ay = self._abs_of(win)
            self.core.push_motion(win, pos.x() - ax, pos.y() - ay, self._state(ev))
        elif hit and (hit[0].mask & X.PointerMotionMask):
            self.core.push_motion(hit[0].id, hit[1], hit[2], self._state(ev))

    def leaveEvent(self, ev):
        if self._hover:
            self.core.push_crossing(self._hover, False)
            self._hover = None

    def keyPressEvent(self, ev):
        k = qt_key_to_x(ev)
        if k is None:
            return super().keyPressEvent(ev)
        if self.on_key and self.on_key(ev):
            return
        pos = self.mapFromGlobal(self.cursor().pos())
        t = self._deliver(pos, X.KeyPressMask)
        win = t[0] if t else (self.roots[0] if self.roots else 0)
        self.core.push_key(k[0], win, k[1])

    def focusNextPrevChild(self, nxt):
        return False   # Tab goes to XPP

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.wants_resize:
            self.wants_resize(self.width(), self.height())

    def sizeHint(self):
        return self.content_size() if self.toplevel else QSize(720, 520)
