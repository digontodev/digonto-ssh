"""Terminal widget: draws an emulator Screen, sends keys to the SSH session."""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import sys

from PySide6.QtCore import QElapsedTimer, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import (QClipboard, QColor, QCursor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication,
                           QKeySequence, QPainter)
from PySide6.QtWidgets import QApplication, QMenu, QScrollBar, QWidget

from . import termtheme
from .emulator import BOLD, DIM, ITALIC, REVERSE, RGB, STRIKE, UNDER, Screen

MAC = sys.platform == "darwin"
# "Homebrew" look (as in the macOS Terminal profile): green text on black
BG, FG, SEL = QColor("#000000"), QColor("#28FE14"), QColor(40, 254, 20, 80)
CURSOR = QColor(60, 200, 45)
ANSI = ["#000000", "#C80000", "#00B800", "#C8C800", "#4A4AFF", "#C800C8", "#00B8C8", "#BFBFBF",
        "#666666", "#FF3030", "#00E600", "#F0F000", "#6A6AFF", "#F030F0", "#00F0F0", "#FFFFFF"]
WORD = set("-_.,/~:@%+=?&#$!*")       # characters that belong to a "word" when double-clicking (paths, URLs, user@host)
FONTS = ["Cascadia Mono", "Menlo", "Consolas", "DejaVu Sans Mono", "Ubuntu Mono", "Liberation Mono", "Courier New"]


# Same shortcuts on every computer (Linux, Windows, macOS: "Ctrl" is the Cmd key there). Changeable in Account > Terminal shortcuts.
DEFAULT_SHORTCUTS = {"copy": "Ctrl+C", "paste": "Ctrl+V", "zoom_in": "Ctrl++", "zoom_out": "Ctrl+-"}
SHORTCUTS = dict(DEFAULT_SHORTCUTS)


def key_text(e):
    try:
        return QKeySequence(e.keyCombination()).toString(QKeySequence.PortableText)
    except Exception:  # noqa: BLE001
        return ""


def palette(i):
    if i < 16:
        return QColor(ANSI[i])
    if i < 232:
        i -= 16
        v = [0, 95, 135, 175, 215, 255]
        return QColor(v[i // 36], v[(i // 6) % 6], v[i % 6])
    g = 8 + (i - 232) * 10
    return QColor(g, g, g)


def to_color(c, default):
    if c == -1:
        return default
    if c & RGB:
        return QColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
    return palette(c)


KEYS = {Qt.Key_Return: b"\r", Qt.Key_Enter: b"\r", Qt.Key_Backspace: b"\x7f", Qt.Key_Tab: b"\t", Qt.Key_Escape: b"\x1b",
        Qt.Key_Insert: b"\x1b[2~", Qt.Key_Delete: b"\x1b[3~", Qt.Key_PageUp: b"\x1b[5~", Qt.Key_PageDown: b"\x1b[6~"}
FKEYS = {Qt.Key_F1: "OP", Qt.Key_F2: "OQ", Qt.Key_F3: "OR", Qt.Key_F4: "OS", Qt.Key_F5: "[15~", Qt.Key_F6: "[17~",
         Qt.Key_F7: "[18~", Qt.Key_F8: "[19~", Qt.Key_F9: "[20~", Qt.Key_F10: "[21~", Qt.Key_F11: "[23~", Qt.Key_F12: "[24~"}


class TermView(QWidget):
    def __init__(self, session, size=None):
        super().__init__()
        self.setMouseTracking(True)
        self.session = session
        self.screen = Screen(80, 24)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_InputMethodEnabled, True)
        self.setCursor(Qt.IBeamCursor)
        self.pt = size or termtheme.size()
        self.family = termtheme.family()
        self._metrics()
        self.offset = 0                 # lines scrolled back
        self.sel = None                 # ((row, col), (row, col)): rows index all_lines(), cols are gaps between cells
        self.anchor = None
        self._unit = "char"             # what a drag extends by: char / word / line (after a double / triple click)
        self._wacc = 0.0                # wheel / trackpad scrolling that is not a whole line yet
        self._last_dbl = QElapsedTimer()
        self._drag = QTimer(self, interval=40, timeout=self._drag_scroll)   # selecting past the top / bottom edge
        self.bar = QScrollBar(Qt.Vertical, self)
        self.bar.setCursor(Qt.ArrowCursor)
        self.bar.setStyleSheet(
            "QScrollBar:vertical{background:transparent;width:10px;margin:4px 2px 4px 0}"
            "QScrollBar::handle:vertical{background:rgba(255,255,255,70);border-radius:4px;min-height:28px}"
            "QScrollBar::handle:vertical:hover{background:rgba(255,255,255,120)}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0}QScrollBar::add-page,QScrollBar::sub-page{background:none}")
        self.bar.valueChanged.connect(self._bar_moved)
        self.bar.hide()
        self.blink = True
        self._timer = QTimer(self, singleShot=True, interval=15, timeout=self.update)
        self._bt = QTimer(self, interval=530, timeout=self._blink)
        self._bt.start()
        session.data.connect(self.on_data)

    def attach(self, session):
        """use a new connection (after a reconnect) but keep what is on the screen"""
        try:
            self.session.data.disconnect(self.on_data)
        except (RuntimeError, TypeError):
            pass
        self.session = session
        session.data.connect(self.on_data)
        session.resize(self.screen.cols, self.screen.rows)

    def _metrics(self):
        self.font_n = QFont(self.family, self.pt)
        self.font_n.setStyleHint(QFont.Monospace)
        self.font_n.setFixedPitch(True)
        self.font_b = QFont(self.font_n)
        self.font_b.setBold(True)
        self.font_i = QFont(self.font_n)
        self.font_i.setItalic(True)
        # every character cell must be a whole number of pixels wide, otherwise typed text drifts away from the cursor
        self.font_n.setKerning(False)
        fm = QFontMetricsF(self.font_n)
        adv = fm.horizontalAdvance("M")
        cw = max(1, round(adv))
        self.font_n.setLetterSpacing(QFont.AbsoluteSpacing, cw - adv)
        self.font_b = QFont(self.font_n)
        self.font_b.setBold(True)
        self.font_i = QFont(self.font_n)
        self.font_i.setItalic(True)
        fm = QFontMetricsF(self.font_n)
        self.cw, self.ch, self.asc = cw, max(1, round(fm.height())), round(fm.ascent())

    def set_font(self, family, pt):
        """Settings: another font or size (colours are read when painting)"""
        self.family, self.pt = family, max(7, min(32, int(pt)))
        self._metrics()
        self.resizeEvent(None)
        self.update()

    def _blink(self):
        self.blink = not self.blink
        if self.hasFocus():
            self.update()

    # ---- data in
    def on_data(self, data):
        sc = self.screen
        at_bottom = self.offset == 0
        alt_before, drop_before, total_before = sc.alt is not None, sc.dropped, sc.dropped + len(sc.scroll)
        sc.feed(data)
        if sc.responses:
            for r in sc.responses:
                self.session.send(r)
            sc.responses.clear()
        if (sc.alt is not None) != alt_before:          # vim / less opened or closed: old selection means nothing now
            self.sel = self.anchor = None
            self.offset = 0
        else:
            gone = sc.dropped - drop_before              # history full: the oldest lines left, keep the selection on its text
            if gone and (self.sel or self.anchor):
                mv = lambda pt: (pt[0] - gone, pt[1]) if pt else pt
                self.anchor = mv(self.anchor)
                self.sel = (mv(self.sel[0]), mv(self.sel[1])) if self.sel else None
                if self.sel and min(self.sel)[0] < 0:
                    self.sel = None
            if not at_bottom:
                self.offset = min(len(sc.scroll), self.offset + (sc.dropped + len(sc.scroll)) - total_before)
        self._sync_bar()
        if not self._timer.isActive():
            self._timer.start()

    # ---- size
    PAD_X, PAD_Y = 14, 12         # space around the text, like the prototype

    def resizeEvent(self, e):
        cols, rows = self.sizes()
        if (cols, rows) != (self.screen.cols, self.screen.rows):
            self.screen.resize(cols, rows)
            self.session.resize(cols, rows)
            self.sel = self.anchor = None
            self.offset = min(self.offset, len(self.screen.scroll))
        self.bar.setGeometry(self.width() - 12, 0, 12, self.height())
        self._sync_bar()
        super().resizeEvent(e)

    # ---- scrollbar (shows where you are in the history; hidden when there is none)
    def _sync_bar(self):
        n = len(self.screen.scroll) if self.screen.alt is None else 0
        self.bar.blockSignals(True)
        self.bar.setRange(0, n)
        self.bar.setPageStep(self.screen.rows)
        self.bar.setValue(n - self.offset)
        self.bar.blockSignals(False)
        self.bar.setVisible(n > 0)

    def _bar_moved(self, v):
        self.offset = max(0, self.bar.maximum() - v)
        self._extend_drag()
        self.update()

    def scroll_lines(self, n):
        """n > 0: back into the history"""
        if self.screen.alt is not None:
            return
        self.offset = max(0, min(len(self.screen.scroll), self.offset + n))
        self._sync_bar()
        self.update()

    def sizes(self):
        return (max(2, (self.width() - 2 * self.PAD_X) // self.cw),
                max(2, (self.height() - 2 * self.PAD_Y) // self.ch))

    def zoom(self, d):
        self.pt = min(32, max(7, self.pt + d))
        self._metrics()
        self.resizeEvent(None)
        self.update()

    # ---- painting
    def _lines(self):
        al = self.screen.all_lines()
        total = len(al)
        first = max(0, total - self.screen.rows - self.offset)
        return al, first

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), BG)
        p.translate(self.PAD_X, self.PAD_Y)
        al, first = self._lines()
        sc = self.screen
        sel = self._sel_norm()
        for r in range(sc.rows):
            idx = first + r
            if idx >= len(al):
                break
            row = al[idx]
            y = r * self.ch
            x = 0
            run_start, run_key, run_txt = 0, None, []
            cells = []
            for c, (ch, fg, bg, at) in enumerate(row[:sc.cols]):
                inv = bool(at & REVERSE)
                f = to_color(fg, FG)
                b = to_color(bg, BG)
                if at & BOLD and 0 <= fg < 8:
                    f = palette(fg + 8)
                if inv:
                    f, b = (b if bg != -1 else BG), (f if fg != -1 else FG)
                if at & DIM:
                    f = QColor(f.red() // 2 + BG.red() // 2, f.green() // 2 + BG.green() // 2, f.blue() // 2 + BG.blue() // 2)
                cells.append((ch, f, b, at))
            c = 0
            n = len(cells)
            while c < n:
                ch, f, b, at = cells[c]
                e = c + 1
                while e < n and cells[e][1] == f and cells[e][2] == b and cells[e][3] == at and not (cells[e][0] and len(cells[e][0]) > 1):
                    e += 1
                if b != BG:
                    p.fillRect(c * self.cw, y, (e - c) * self.cw, self.ch, b)
                text = "".join(x_[0] if x_[0] != "" else "" for x_ in cells[c:e])
                if text.strip(" ") != "":
                    p.setPen(f)
                    p.setFont(self.font_b if at & BOLD else self.font_i if at & ITALIC else self.font_n)
                    wide = any(len(x_[0]) == 0 or ord(x_[0][0]) > 0x2E80 for x_ in cells[c:e])
                    if wide:
                        for k in range(c, e):
                            t = cells[k][0]
                            if t.strip():
                                p.drawText(k * self.cw, y + self.asc, t)
                    else:
                        p.drawText(c * self.cw, y + self.asc, text)
                    if at & UNDER:
                        p.drawLine(c * self.cw, y + self.ch - 2, e * self.cw, y + self.ch - 2)
                    if at & STRIKE:
                        p.drawLine(c * self.cw, y + self.ch // 2, e * self.cw, y + self.ch // 2)
                c = e
            if sel:
                (r1, c1), (r2, c2) = sel
                if r1 <= idx <= r2:
                    a = c1 if idx == r1 else 0
                    z = c2 if idx == r2 else sc.cols
                    if z > a:
                        p.fillRect(a * self.cw, y, (z - a) * self.cw, self.ch, SEL)
        if self.offset == 0 and sc.cursor_visible:
            x, y = sc.cx * self.cw, sc.cy * self.ch
            if self.hasFocus():
                if self.blink:
                    p.fillRect(x, y, self.cw, self.ch, QColor(CURSOR.red(), CURSOR.green(), CURSOR.blue(), 230))
                    ch = sc.lines[sc.cy][sc.cx][0]
                    if ch.strip():
                        p.setPen(BG)
                        p.setFont(self.font_n)
                        p.drawText(x, y + self.asc, ch)
            else:
                p.setPen(CURSOR)
                p.drawRect(x, y, self.cw - 1, self.ch - 1)
        p.end()

    # ---- selection / clipboard
    def _point(self, pos):
        """(line in all_lines, gap between cells) under a mouse position; the line may lie above / below the window"""
        _al, first = self._lines()
        r = int((pos.y() - self.PAD_Y) // self.ch)
        c = int(round((pos.x() - self.PAD_X) / self.cw))
        return first + r, min(self.screen.cols, max(0, c))

    def _cell(self, pos):
        al, first = self._lines()
        c = min(self.screen.cols - 1, max(0, (pos.x() - self.PAD_X) // self.cw))
        r = min(self.screen.rows - 1, max(0, (pos.y() - self.PAD_Y) // self.ch))
        return first + r, c

    def _clamp(self, pt):
        n = len(self.screen.all_lines())
        r, c = pt
        if r < 0:
            return 0, 0
        if r >= n:
            return n - 1, self.screen.cols
        return r, c

    def _sel_norm(self):
        if not self.sel:
            return None
        a, b = self.sel
        a, b = (a, b) if a <= b else (b, a)
        return (a, b) if a != b else None

    def _word(self, r, c):
        """gaps around the word at cell (r, c)"""
        row = self.screen.all_lines()[r]
        isw = lambda ch: bool(ch) and (ch.isalnum() or ch in WORD or ord(ch[0]) > 0x2E80)
        if not (0 <= c < len(row)) or not isw(row[c][0]):
            return (r, c), (r, min(c + 1, self.screen.cols))
        a = z = c
        while a > 0 and (isw(row[a - 1][0]) or row[a - 1][0] == ""):
            a -= 1
        while z < len(row) - 1 and (isw(row[z + 1][0]) or row[z + 1][0] == ""):
            z += 1
        return (r, a), (r, z + 1)

    def _line(self, r):
        """a whole logical line: rows joined by wrapping count as one"""
        al = self.screen.all_lines()
        a = z = r
        while a > 0 and getattr(al[a - 1], "wrapped", False):
            a -= 1
        while z < len(al) - 1 and getattr(al[z], "wrapped", False):
            z += 1
        return (a, 0), (z, self.screen.cols)

    def _set_head(self, pos):
        """drag: move the moving end of the selection (by letter, word or line)"""
        if not self.anchor:
            return
        head = self._clamp(self._point(pos))
        if self._unit == "char":
            self.sel = (self.anchor, head)
            return
        cell = (head[0], min(self.screen.cols - 1, head[1]))
        pick = self._word if self._unit == "word" else (lambda r, _c: self._line(r))
        h1, h2 = pick(*cell)
        a1, a2 = self._sel_base
        self.sel = (min(a1, h1), max(a2, h2))

    def _extend_drag(self):
        if QApplication.mouseButtons() & Qt.LeftButton and self.anchor:
            self._set_head(self.mapFromGlobal(QCursor.pos()))

    def _drag_scroll(self):
        """while selecting, the mouse is above / below the text: scroll along (faster the further away)"""
        if not (QApplication.mouseButtons() & Qt.LeftButton) or not self.anchor:
            self._drag.stop()
            return
        y = self.mapFromGlobal(QCursor.pos()).y()
        if y < self.PAD_Y:
            self.scroll_lines(1 + int((self.PAD_Y - y) // self.ch))
        elif y > self.height() - self.PAD_Y:
            self.scroll_lines(-(1 + int((y - self.height() + self.PAD_Y) // self.ch)))
        else:
            self._drag.stop()
            return
        self._extend_drag()
        self.update()

    def selected_text(self):
        s = self._sel_norm()
        if not s:
            return ""
        al = self.screen.all_lines()
        (r1, c1), (r2, c2) = s
        out, cur = [], ""
        for r in range(r1, min(r2, len(al) - 1) + 1):
            row = al[r]
            a = c1 if r == r1 else 0
            z = c2 if r == r2 else len(row)
            piece = "".join(x[0] for x in row[a:z])
            if r < r2 and z >= len(row) and getattr(row, "wrapped", False):
                cur += piece                    # a long line that only wrapped on screen: copy it as one line
            else:
                out.append((cur + piece).rstrip())
                cur = ""
        if cur:
            out.append(cur.rstrip())
        return "\n".join(out)

    def select_all(self):
        al = self.screen.all_lines()
        last = len(al) - 1
        while last > 0 and all(c[0] == " " for c in al[last]):
            last -= 1
        self.sel = ((0, 0), (last, self.screen.cols))
        self.update()

    def clear_history(self):
        self.screen.dropped += len(self.screen.scroll)
        self.screen.scroll.clear()
        self.offset = 0
        self.sel = self.anchor = None
        self._sync_bar()
        self.update()

    def copy(self):
        t = self.selected_text()
        if t:
            QGuiApplication.clipboard().setText(t)
        return bool(t)

    def paste(self, text=None):
        t = QGuiApplication.clipboard().text() if text is None else text
        if not t:
            return
        t = t.replace("\r\n", "\n").replace("\n", "\r")
        if self.screen.bracketed:
            t = "\x1b[200~" + t + "\x1b[201~"
        self.offset = 0
        self._sync_bar()
        self.session.send(t.encode("utf-8"))

    def _menu(self, gpos):
        m = QMenu(self)
        cp = m.addAction(_t("Copy"), self.copy)
        cp.setShortcut(QKeySequence(SHORTCUTS["copy"]))
        cp.setEnabled(bool(self._sel_norm()))
        ps = m.addAction(_t("Paste"), self.paste)
        ps.setShortcut(QKeySequence(SHORTCUTS["paste"]))
        ps.setEnabled(bool(QGuiApplication.clipboard().text()))
        m.addAction(_t("Select all"), self.select_all)
        m.addSeparator()
        m.addAction(_t("Clear history"), self.clear_history).setEnabled(bool(self.screen.scroll))
        m.exec(gpos)

    # ---- mouse reporting for programs that ask for it (vim, htop, mc, tmux ...). Hold Shift to select text instead.
    def _reporting(self, e):
        return bool(self.screen.mouse) and not (e.modifiers() & Qt.ShiftModifier) and self.offset == 0

    def _report(self, e, btn, press=True, motion=False):
        pt = e.position().toPoint()
        c = min(self.screen.cols - 1, max(0, (pt.x() - self.PAD_X) // self.cw)) + 1
        r = min(self.screen.rows - 1, max(0, (pt.y() - self.PAD_Y) // self.ch)) + 1
        m = e.modifiers()
        code = btn + (4 if m & Qt.ShiftModifier else 0) + (8 if m & Qt.AltModifier else 0) + (16 if m & Qt.ControlModifier else 0)
        if motion:
            code += 32
        if self.screen.mouse_sgr:
            data = f"\x1b[<{code};{c};{r}{'M' if press else 'm'}"
        else:
            if not press and btn < 64:
                code = 3 + (code & ~3)
            data = "\x1b[M" + chr(32 + code) + chr(min(255, 32 + c)) + chr(min(255, 32 + r))
        self.session.send(data.encode("latin-1", "replace"))

    @staticmethod
    def _btn(e):
        return {Qt.LeftButton: 0, Qt.MiddleButton: 1, Qt.RightButton: 2}.get(e.button())

    def mousePressEvent(self, e):
        self.setFocus()
        if self._reporting(e) and self._btn(e) is not None:
            self._down = self._btn(e)
            self._report(e, self._down)
            return
        pos = e.position().toPoint()
        if e.button() == Qt.LeftButton:
            triple = self._last_dbl.isValid() and self._last_dbl.elapsed() < QGuiApplication.styleHints().mouseDoubleClickInterval()
            if triple:                                          # third click: the whole line
                self._unit = "line"
                r, _c = self._cell(pos)
                self._sel_base = self._line(r)
                self.sel = self._sel_base
                self.anchor = self._sel_base[0]
                self._last_dbl.invalidate()
            elif e.modifiers() & Qt.ShiftModifier and self.sel:   # Shift+click: make the selection reach here
                a, b = self._sel_norm() or self.sel
                self.anchor = a
                self._unit = "char"
                self.sel = (a, self._clamp(self._point(pos)))
            else:
                self._unit = "char"
                self.anchor = self._clamp(self._point(pos))
                self.sel = None
            self.update()
        elif e.button() == Qt.MiddleButton:
            cb = QGuiApplication.clipboard()
            self.paste(cb.text(QClipboard.Selection) or cb.text())
        elif e.button() == Qt.RightButton:
            self._menu(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._reporting(e):
            if self.screen.mouse == 1003 or (self.screen.mouse == 1002 and e.buttons()):
                b = getattr(self, "_down", 0) if e.buttons() else 3
                self._report(e, b, True, True)
            return
        if e.buttons() & Qt.LeftButton and self.anchor:
            y = e.position().y()
            if (y < self.PAD_Y or y > self.height() - self.PAD_Y) and not self._drag.isActive():
                self._drag.start()
            self._set_head(e.position().toPoint())
            self.update()

    def mouseReleaseEvent(self, e):
        if self._reporting(e) and self._btn(e) is not None:
            self._report(e, self._btn(e), False)
            return
        if e.button() == Qt.LeftButton:
            self._drag.stop()
            if not self._sel_norm():
                self.sel = None
            else:                                               # Linux: selected text is also the middle-click text
                cb = QGuiApplication.clipboard()
                if cb.supportsSelection():
                    cb.setText(self.selected_text(), QClipboard.Selection)
            self.update()

    def mouseDoubleClickEvent(self, e):
        if self._reporting(e) and self._btn(e) is not None:
            self._report(e, self._btn(e))
            return
        if e.button() != Qt.LeftButton:
            return
        r, c = self._cell(e.position().toPoint())
        self._unit = "word"
        self._sel_base = self._word(r, c)
        self.sel = self._sel_base
        self.anchor = self._sel_base[0]
        self._last_dbl.start()
        self.update()

    def wheelEvent(self, e):
        if e.modifiers() & (Qt.ControlModifier if not MAC else Qt.MetaModifier):
            self._wacc = 0.0
            if e.angleDelta().y():
                self.zoom(1 if e.angleDelta().y() > 0 else -1)
            return
        # trackpads send many small pixel steps, mouse wheels 120 per notch (= 3 lines): add them up, move whole lines
        px, ang = e.pixelDelta().y(), e.angleDelta().y()
        self._wacc += px / self.ch if px else ang / 40.0
        n = int(self._wacc)
        if not n:
            return
        self._wacc -= n
        if self._reporting(e):
            for _ in range(min(abs(n), 5)):
                self._report(e, 64 if n > 0 else 65)
            return
        if self.screen.alt is not None:       # vim / less: wheel = arrow keys
            self.session.send(self.screen.key_bytes_cursor("A" if n > 0 else "B") * min(abs(n), 10))
            return
        self.scroll_lines(n)
        self._extend_drag()

    # ---- keyboard
    def focusInEvent(self, e):
        if self.screen.focus_rep:
            self.session.send(b"\x1b[I")
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        if self.screen.focus_rep:
            self.session.send(b"\x1b[O")
        super().focusOutEvent(e)

    def focusNextPrevChild(self, nxt):
        return False

    def inputMethodEvent(self, e):
        if e.commitString():
            self.session.send(e.commitString().encode("utf-8"))

    def keyPressEvent(self, e):
        k, mods, text = e.key(), e.modifiers(), e.text()
        ctrl = Qt.MetaModifier if MAC else Qt.ControlModifier          # real Ctrl key
        if k in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock):
            return
        sq = key_text(e)
        if sq in (SHORTCUTS["copy"], "Ctrl+Shift+C", "Ctrl+Ins"):
            if self._sel_norm():
                self.copy()
                return
            if not (sq == "Ctrl+C" and not MAC):      # nothing selected: Ctrl+C is the normal "interrupt" key
                return
        elif sq in (SHORTCUTS["paste"], "Ctrl+Shift+V", "Shift+Ins"):
            self.paste()
            return
        elif sq in (SHORTCUTS["zoom_in"], "Ctrl++", "Ctrl+=", "Ctrl+Shift++"):
            self.zoom(1)
            return
        elif sq in (SHORTCUTS["zoom_out"], "Ctrl+-"):
            self.zoom(-1)
            return
        if self.screen.alt is None and mods & Qt.ShiftModifier and not mods & (ctrl | Qt.AltModifier):
            page = self.screen.rows - 1
            jump = {Qt.Key_PageUp: page, Qt.Key_PageDown: -page, Qt.Key_Home: 10 ** 9, Qt.Key_End: -10 ** 9}.get(k)
            if jump:                                    # Shift+PgUp / PgDn / Home / End: scroll the history
                self.scroll_lines(jump)
                return
        self.offset = 0
        self._sync_bar()
        if self.sel and text:
            self.sel = None
        data = None
        arrows = {Qt.Key_Up: "A", Qt.Key_Down: "B", Qt.Key_Right: "C", Qt.Key_Left: "D", Qt.Key_Home: "H", Qt.Key_End: "F"}
        if k in arrows:
            if mods & (ctrl | Qt.ShiftModifier | Qt.AltModifier):
                m = 1 + (1 if mods & Qt.ShiftModifier else 0) + (2 if mods & Qt.AltModifier else 0) + (4 if mods & ctrl else 0)
                data = f"\x1b[1;{m}{arrows[k]}".encode()
            else:
                data = self.screen.key_bytes_cursor(arrows[k])
        elif k in FKEYS:
            data = ("\x1b" + FKEYS[k]).encode()
        elif k in KEYS:
            data = KEYS[k]
            if k == Qt.Key_Tab and mods & Qt.ShiftModifier:
                data = b"\x1b[Z"
        elif mods & ctrl and Qt.Key_A <= k <= Qt.Key_Z:
            data = bytes([k - Qt.Key_A + 1])
        elif mods & ctrl and k in (Qt.Key_BracketLeft, Qt.Key_2, Qt.Key_Space):
            data = b"\x1b" if k == Qt.Key_BracketLeft else b"\x00"
        elif mods & ctrl and k == Qt.Key_Backslash:
            data = b"\x1c"
        elif mods & ctrl and k == Qt.Key_BracketRight:
            data = b"\x1d"
        elif text:
            data = text.encode("utf-8")
            if mods & Qt.AltModifier and not MAC:
                data = b"\x1b" + data
        if data:
            self.session.send(data)
            e.accept()
