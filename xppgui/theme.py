"""
Look and feel: a quiet instrument-panel style.  Neutral slate surfaces,
one teal accent for primary actions, monospace for numbers, and the plot
kept the colour XPP draws it (white by default) unless "dark plot" is on.

Icons are drawn here with QPainter so the app ships no image files.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QIcon, QPainter, QPainterPath,
                           QPalette, QPen, QPixmap, QPolygonF)

ACCENT = "#2a9d8f"
ACCENT_DARK = "#1f7a6f"
DANGER = "#d1495b"

LIGHT = dict(bg="#f4f5f7", panel="#ffffff", panel2="#eef0f3", border="#d9dde3",
             text="#1d232b", subtle="#66707c", sel="#d7efec", key="#e7eaee", key_text="#3b4652",
             console_bg="#1e2228", console_fg="#d8dee4")
DARK = dict(bg="#16191e", panel="#1e2228", panel2="#252a31", border="#323842",
            text="#e6e8eb", subtle="#9aa3ad", sel="#1f4440", key="#2d333c", key_text="#c9d1d9",
            console_bg="#111418", console_fg="#d8dee4")


def is_dark():
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        pal = QGuiApplication.palette()
        return pal.color(QPalette.Window).lightness() < 128


def colors():
    return DARK if is_dark() else LIGHT


def stylesheet():
    c = colors()
    return """
    QMainWindow, QDialog {{ background: {bg}; }}
    QWidget {{ color: {text}; font-size: 13px; }}
    QToolBar {{ background: {panel}; border: none; border-bottom: 1px solid {border};
               padding: 4px 6px; spacing: 2px; }}
    QToolBar QToolButton {{ padding: 5px 8px; border-radius: 6px; }}
    QToolBar QToolButton:hover {{ background: {panel2}; }}
    QToolBar QToolButton#runButton {{ background: {accent}; color: white; font-weight: 600; }}
    QToolBar QToolButton#runButton:hover {{ background: {accent_dark}; }}
    QToolBar QToolButton#stopButton {{ color: {danger}; font-weight: 600; }}
    QDockWidget {{ titlebar-close-icon: none; }}
    QDockWidget::title {{ background: {bg}; padding: 6px 10px; font-weight: 600;
                          color: {subtle}; text-transform: uppercase; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ padding: 6px 12px; color: {subtle}; border: none;
                   border-bottom: 2px solid transparent; }}
    QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}
    QTableWidget, QTableView, QPlainTextEdit, QListWidget {{
        background: {panel}; border: 1px solid {border}; border-radius: 6px;
        gridline-color: {panel2}; selection-background-color: {sel}; selection-color: {text};
        alternate-background-color: {panel2}; }}
    QHeaderView::section {{ background: {panel2}; border: none; border-right: 1px solid {border};
                           padding: 4px 6px; color: {subtle}; font-weight: 600; }}
    QLineEdit, QComboBox, QDoubleSpinBox {{ background: {panel}; border: 1px solid {border};
        border-radius: 5px; padding: 4px 6px; selection-background-color: {accent}; }}
    QLineEdit:focus, QComboBox:focus {{ border: 1px solid {accent}; }}
    QPushButton {{ background: {panel}; border: 1px solid {border}; border-radius: 6px;
                  padding: 5px 10px; }}
    QPushButton:hover {{ border-color: {accent}; }}
    QPushButton#primary {{ background: {accent}; border-color: {accent}; color: white; font-weight: 600; }}
    QPushButton#primary:hover {{ background: {accent_dark}; }}
    QPushButton#danger {{ color: {danger}; font-weight: 600; }}
    QToolButton {{ border-radius: 5px; padding: 3px 6px; }}
    QToolButton:hover {{ background: {panel2}; }}
    QFrame#commandPanel, QFrame#autoSide {{ background: {panel}; border-right: 1px solid {border}; }}
    QLabel#sideTitle {{ color: {subtle}; font-weight: 700; letter-spacing: 1px; padding: 6px 4px; }}
    QListWidget#commandList {{ border: none; background: transparent; }}
    QListWidget#commandList::item {{ padding: 0px; border-radius: 6px; }}
    QListWidget#commandList::item:hover {{ background: {panel2}; }}
    QListWidget#commandList::item:selected {{ background: {sel}; }}
    QLabel#keycap {{ background: {key}; color: {key_text}; border-radius: 4px; padding: 1px 6px;
                    font-family: monospace; font-size: 11px; min-width: 14px; }}
    QLabel#menuHint {{ color: {subtle}; font-size: 11px; }}
    QLabel#subtle {{ color: {subtle}; }}
    QLabel#formTitle {{ font-size: 15px; font-weight: 600; padding-bottom: 6px; }}
    QLabel#promptLabel {{ font-weight: 600; }}
    QLabel#sliderValue {{ font-family: monospace; color: {accent}; }}
    QFrame#sliderRow {{ background: {panel}; border: 1px solid {border}; border-radius: 6px; }}
    QFrame#plotFrame {{ background: {panel}; border: 1px solid {border}; border-radius: 8px; }}
    QFrame#autoNotice {{ background: {panel}; border: 1px solid {accent}; border-radius: 6px; }}
    QLabel#banner {{ background: {accent}; color: white; border-radius: 6px; padding: 6px 12px;
                    font-weight: 600; }}
    QLabel#infoLine {{ color: {subtle}; font-family: monospace; padding: 2px 4px; }}
    QFrame#consoleHeader {{ background: {panel}; border-top: 1px solid {border}; }}
    QToolButton#consoleToggle {{ font-weight: 600; color: {subtle}; padding: 3px 6px; }}
    QLabel#consoleBadge {{ background: {accent}; color: white; border-radius: 8px;
                          padding: 0px 7px; font-size: 11px; }}
    QPlainTextEdit#console {{ background: {console_bg}; color: {console_fg}; border: none;
                             border-radius: 0; selection-background-color: {accent}; }}
    QStatusBar {{ background: {panel}; border-top: 1px solid {border}; color: {subtle}; }}
    QMenu {{ background: {panel}; border: 1px solid {border}; padding: 4px; }}
    QMenu::item {{ padding: 5px 24px 5px 12px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {sel}; }}
    QMenu::item:disabled {{ color: {subtle}; font-weight: 600; }}
    QMenu#xppPopup QWidget:hover {{ background: {sel}; border-radius: 4px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 24px; }}
    QScrollBar::handle:vertical:hover {{ background: {subtle}; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {border}; border-radius: 4px; min-width: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QSlider::groove:horizontal {{ height: 4px; background: {border}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {panel}; border: 2px solid {accent}; width: 12px;
                                 margin: -6px 0; border-radius: 7px; }}
    QSlider::handle:horizontal:disabled {{ border-color: {border}; }}
    """.format(accent=ACCENT, accent_dark=ACCENT_DARK, danger=DANGER, **c)


def _icon(draw, size=22):
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    col = QColor(colors()["text"])
    pen = QPen(col, 1.8)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    draw(p, size, col)
    p.end()
    return QIcon(pm)


def icon(name):
    def play(p, s, c):
        p.setBrush(QColor("white"))
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([QPointF(7, 5), QPointF(17, 11), QPointF(7, 17)]))

    def cont(p, s, c):
        p.drawLine(QPointF(5, 6), QPointF(5, 16))
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(9, 6), QPointF(17, 11), QPointF(9, 16)]))

    def stop(p, s, c):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(DANGER))
        p.drawRoundedRect(QRectF(6, 6, 10, 10), 2, 2)

    def erase(p, s, c):
        p.drawRoundedRect(QRectF(4, 6, 14, 10), 2, 2)
        p.drawLine(QPointF(9, 6), QPointF(9, 16))

    def restore(p, s, c):
        path = QPainterPath()
        path.arcMoveTo(QRectF(5, 5, 12, 12), 60)
        path.arcTo(QRectF(5, 5, 12, 12), 60, 280)
        p.drawPath(path)
        p.drawLine(QPointF(15, 4), QPointF(15.5, 8))
        p.drawLine(QPointF(15.5, 8), QPointF(11.5, 8))

    def fit(p, s, c):
        for x0, y0, dx, dy in ((4, 4, 1, 1), (18, 4, -1, 1), (4, 18, 1, -1), (18, 18, -1, -1)):
            p.drawLine(QPointF(x0, y0), QPointF(x0 + 4 * dx, y0))
            p.drawLine(QPointF(x0, y0), QPointF(x0, y0 + 4 * dy))
        p.drawEllipse(QRectF(8, 8, 6, 6))

    def ncline(p, s, c):
        p.setPen(QPen(QColor("#e76f51"), 1.8))
        path = QPainterPath(QPointF(3, 16))
        path.cubicTo(QPointF(8, 2), QPointF(13, 20), QPointF(19, 6))
        p.drawPath(path)
        p.setPen(QPen(QColor("#2a9d8f"), 1.8))
        p.drawLine(QPointF(4, 6), QPointF(18, 17))

    def dfield(p, s, c):
        for x in (6, 11, 16):
            for y in (6, 11, 16):
                p.drawLine(QPointF(x - 2, y + 1), QPointF(x + 2, y - 1))

    def eq(p, s, c):
        p.drawLine(QPointF(3, 11), QPointF(19, 11))
        p.drawLine(QPointF(11, 3), QPointF(11, 19))
        p.setBrush(QColor(ACCENT))
        p.drawEllipse(QRectF(8, 8, 6, 6))

    def auto(p, s, c):
        path = QPainterPath(QPointF(3, 17))
        path.lineTo(QPointF(10, 10))
        path.cubicTo(QPointF(13, 7), QPointF(16, 6), QPointF(19, 6))
        p.drawPath(path)
        p.setPen(QPen(c, 1.2, Qt.DashLine))
        p.drawLine(QPointF(10, 10), QPointF(19, 16))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(DANGER))
        p.drawEllipse(QRectF(8, 8, 4, 4))

    def xvst(p, s, c):
        p.drawLine(QPointF(3, 18), QPointF(19, 18))
        p.drawLine(QPointF(3, 4), QPointF(3, 18))
        path = QPainterPath(QPointF(4, 12))
        path.cubicTo(QPointF(8, 2), QPointF(10, 20), QPointF(14, 10))
        path.cubicTo(QPointF(16, 6), QPointF(18, 10), QPointF(19, 11))
        p.drawPath(path)

    def open_(p, s, c):
        p.drawLine(QPointF(4, 7), QPointF(4, 17))
        p.drawLine(QPointF(4, 17), QPointF(18, 17))
        p.drawLine(QPointF(18, 17), QPointF(18, 9))
        p.drawLine(QPointF(18, 9), QPointF(10, 9))
        p.drawLine(QPointF(10, 9), QPointF(8, 7))
        p.drawLine(QPointF(8, 7), QPointF(4, 7))

    def mouse(p, s, c):
        p.drawLine(QPointF(6, 4), QPointF(6, 17))
        p.drawLine(QPointF(6, 17), QPointF(9.5, 13.5))
        p.drawLine(QPointF(9.5, 13.5), QPointF(12, 19))
        p.drawLine(QPointF(9.5, 13.5), QPointF(15, 13.5))
        p.drawLine(QPointF(15, 13.5), QPointF(6, 4))

    table = dict(run=play, cont=cont, stop=stop, erase=erase, restore=restore, fit=fit,
                 ncline=ncline, dfield=dfield, eq=eq, auto=auto, xvst=xvst, open=open_,
                 mouse=mouse)
    return _icon(table[name])


def app_icon():
    """A phase portrait: a limit cycle around a fixed point."""
    pm = QPixmap(256, 256)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#1e2228"))
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 52, 52)
    p.setPen(QPen(QColor(ACCENT), 14, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(128, 128))
    import math
    pts = []
    for i in range(0, 400):
        t = i / 400 * 6.4 * math.pi
        r = 78 * (1 - math.exp(-t / 3.2))
        pts.append(QPointF(128 + r * math.cos(t) * 1.05, 128 + r * math.sin(t) * 0.82))
    path = QPainterPath(pts[0])
    for q in pts[1:]:
        path.lineTo(q)
    p.drawPath(path)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#e76f51"))
    p.drawEllipse(QPointF(128, 128), 14, 14)
    p.end()
    return QIcon(pm)
