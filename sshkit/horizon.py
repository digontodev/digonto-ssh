"""The Digonto horizon animation (from the Digonto Studio installer), for the live wallpaper and the
screen saver: a dusk sky with twinkling stars, a sun that slowly rises and sets over the water,
soft moving waves and a shimmering reflection."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient

NIGHT, PLUM, WINE = "#1D1548", "#4A1F6E", "#8A2150"
PINK, AMBER = "#FF6F8E", "#FFB05A"
CYCLE = 90.0          # seconds for one sunrise + sunset


class Horizon:
    def __init__(self):
        self._sky = None
        self._glow = None

    def _sky_layer(self, w, h):
        if self._sky is None or self._sky.size().width() != w or self._sky.size().height() != h:
            pm = QPixmap(w, h)
            p = QPainter(pm)
            sky = QLinearGradient(0, 0, 0, h)
            sky.setColorAt(0, QColor(NIGHT))
            sky.setColorAt(0.6, QColor(PLUM))
            sky.setColorAt(1, QColor(WINE))
            p.fillRect(0, 0, w, h, sky)
            horizon = h * 0.64
            water = QLinearGradient(0, horizon, 0, h)
            water.setColorAt(0, QColor(110, 30, 90))
            water.setColorAt(1, QColor(NIGHT))
            p.fillRect(QRectF(0, horizon, w, h - horizon), water)
            p.end()
            self._sky = pm
        return self._sky

    def paint(self, p: QPainter, w: int, h: int, t: float):
        """draw one frame; t = seconds since start"""
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, self._sky_layer(w, h))
        horizon = h * 0.64
        u = h / 800.0
        r = 70 * u
        # the sun: slow ease up and down around the horizon line
        phase = (t % CYCLE) / CYCLE
        lift = 0.5 - 0.5 * math.cos(phase * 2 * math.pi)          # 0 -> 1 -> 0
        ease = lift * lift * (3 - 2 * lift)
        sx = w / 2
        sy = horizon + r - ease * (r + 120 * u)
        gs = int(840 * u)
        if self._glow is None or self._glow.width() != gs:
            self._glow = QPixmap(gs, gs)
            self._glow.fill(Qt.transparent)
            gp = QPainter(self._glow)
            rg = QRadialGradient(QPointF(gs / 2, gs / 2), gs / 2)
            rg.setColorAt(0, QColor(255, 176, 90, 150))
            rg.setColorAt(1, QColor(255, 111, 142, 0))
            gp.fillRect(0, 0, gs, gs, rg)
            gp.end()
        if ease > 0.01:
            p.setOpacity(ease)
            p.drawPixmap(int(sx - gs / 2), int(sy - gs / 2), self._glow)
            p.setOpacity(1)
        p.save()
        p.setClipRect(QRectF(0, 0, w, horizon))
        g = QLinearGradient(0, sy - r, 0, sy + r)
        g.setColorAt(0, QColor(AMBER))
        g.setColorAt(1, QColor(PINK))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(sx, sy), r, r)
        p.restore()
        # stars, brighter while the sun is down
        p.setPen(Qt.NoPen)
        for i in range(70):
            x = ((i * 89) % 400) / 400 * w
            y = ((i * 53) % 97) / 97 * horizon * 0.75 + 6
            a = int((70 + 70 * math.sin(t * 1.6 + i)) * (1.15 - ease))
            p.setBrush(QColor(255, 255, 255, max(0, min(255, a))))
            s = (1.7 if i % 5 == 0 else 1.1) * max(1.0, u)
            p.drawEllipse(QPointF(x, y), s, s)
        # horizon line and moving waves
        p.setPen(QPen(QColor(255, 190, 130, 220), max(1.5, 2 * u)))
        p.drawLine(QPointF(0, horizon), QPointF(w, horizon))
        step = max(16, int(w / 80))
        for k in range(9):
            y = horizon + (10 + k * k * 5.5) * u
            amp = (1.5 + k * 0.7) * u
            pts = QPolygonF([QPointF(x, y + amp * math.sin(x / ((30.0 + k * 6) * u) + t * (0.9 + k * 0.2) + k))
                             for x in range(0, w + step, step)])
            pen = QPen(QColor(255, 160, 120, max(10, 80 - k * 8)), 1)
            pen.setCosmetic(True)            # thin lines take the fast drawing path
            p.setPen(pen)
            p.drawPolyline(pts)
        # reflection of the sun
        vis = max(0.0, min(1.0, (horizon - (sy - r)) / (2 * r)))
        p.setPen(Qt.NoPen)
        for k in range(12):
            rw = (r * 1.6 - k * 8 * u) + 8 * u * math.sin(t * 2.4 + k * 1.7)
            if rw <= 4:
                continue
            a = int((150 - k * 11) * vis)
            p.setBrush(QColor(255, 180, 110, max(0, a)))
            yy = horizon + (6 + k * (7 + k * 0.9)) * u
            p.drawRoundedRect(QRectF(sx - rw / 2 + 4 * u * math.sin(t * 1.6 + k), yy, rw, 3 * u), 1.5, 1.5)


# ------------------------------------------------------------------------------------------- the widget --
from PySide6.QtCore import QElapsedTimer, QTimer  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402


class HorizonView(QWidget):
    """the horizon, calm and light on the computer: about 15 frames a second, only while it can be seen,
    the window is in front and the terminal is quiet; a still picture with 'reduce motion'."""

    FPS = 15

    def __init__(self, parent=None, still=False):
        super().__init__(parent)
        self.h = Horizon()
        self.still = still
        self.clock = QElapsedTimer()
        self.clock.start()
        self.t0 = 30.0              # start with the sun a little above the water
        self.paused_at = None
        self.busy_until = 0
        self.timer = QTimer(self, interval=int(1000 / self.FPS), timeout=self._tick)
        self.setMinimumHeight(120)

    def t(self):
        if self.paused_at is not None:
            return self.paused_at
        return self.t0 + self.clock.elapsed() / 1000.0

    def poke_busy(self, ms=1500):
        """the terminal is printing: stand still for a moment"""
        self.busy_until = self.clock.elapsed() + ms

    def _should_run(self):
        w = self.window()
        return (not self.still and self.isVisible() and w is not None and w.isActiveWindow()
                and not w.isMinimized())

    def sync(self):
        """start or stop the timer (call on show/hide/activate changes)"""
        run = self._should_run()
        if run and not self.timer.isActive():
            if self.paused_at is not None:
                self.t0 = self.paused_at - self.clock.elapsed() / 1000.0
                self.paused_at = None
            self.timer.start()
        elif not run and self.timer.isActive():
            self.timer.stop()
            self.paused_at = self.t()
        self.update()

    def _tick(self):
        if self.clock.elapsed() < self.busy_until:
            return
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.sync)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.sync()

    def paintEvent(self, _):
        from PySide6.QtGui import QPainter, QPainterPath
        p = QPainter(self)
        path = QPainterPath()
        path.addRoundedRect(self.rect(), 14, 14)
        p.setClipPath(path)
        self.h.paint(p, self.width(), self.height(), self.t())
        p.end()
