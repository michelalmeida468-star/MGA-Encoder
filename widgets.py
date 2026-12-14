"""Componentes visuais: fader de mesa de som e proteção contra a roda do mouse mudar valores sem querer."""
import time

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QScrollArea, QSizePolicy, QWidget, QSlider, QStyle, QStyleOptionSlider


# ===== Escalas independentes: ganho dos faders (dB) e nível digital dos medidores (dBFS) =====
FADER_MIN_DB, FADER_MAX_DB = -60.0, 12.0
FADER_MARKS = (-60, -40, -30, -20, -10, 0, 6, 12)
FADER_LABEL_MARKS = (-60, -40, -30, -20, -10, 0, 12)
METER_MIN_DBFS, METER_MAX_DBFS = -60.0, 0.0
METER_MARKS = (-60, -40, -30, -24, -18, -12, -9, -6, -3, 0)
SCALE_LEFT = 22.0
SCALE_RIGHT_MARGIN = 126.0  # reservado ao mostrador numérico e às legendas


def scale_x0():
    return SCALE_LEFT


def scale_x1(width):
    return max(SCALE_LEFT + 72.0, width - SCALE_RIGHT_MARGIN)


def fader_db_to_x(db, width):
    """Converte ganho do fader (dB) em posição; régua linear em decibéis."""
    db = max(FADER_MIN_DB, min(FADER_MAX_DB, float(db)))
    x0, x1 = scale_x0(), scale_x1(width)
    return x0 + (db - FADER_MIN_DB) / (FADER_MAX_DB - FADER_MIN_DB) * (x1 - x0)


def fader_x_to_db(x, width):
    """Converte posição do controle em ganho (dB)."""
    x0, x1 = scale_x0(), scale_x1(width)
    frac = max(0.0, min(1.0, (float(x) - x0) / (x1 - x0)))
    return FADER_MIN_DB + frac * (FADER_MAX_DB - FADER_MIN_DB)


def meter_dbfs_to_x(dbfs, width):
    """Converte nível de pico digital em dBFS; 0 dBFS é o limite da régua."""
    dbfs = max(METER_MIN_DBFS, min(METER_MAX_DBFS, float(dbfs)))
    x0, x1 = scale_x0(), scale_x1(width)
    return x0 + (dbfs - METER_MIN_DBFS) / (METER_MAX_DBFS - METER_MIN_DBFS) * (x1 - x0)


# cores vivas dos medidores (estilo LED)
VU_GREEN, VU_YELLOW, VU_RED = QColor("#00e676"), QColor("#ffea00"), QColor("#ff1744")


def zone_color(db):
    """Verde até -12 dB, amarelo de -12 a -1 dB e vermelho a partir de -1 dB (perto de estourar / estourando)."""
    return VU_GREEN if db < -12.0 else (VU_YELLOW if db < -1.0 else VU_RED)


class SnapSlider(QSlider):
    """Slider de saída das estações: encaixe em dB inteiros, frações e realce visual."""
    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self._snap_flash_active = False
        self._hovered = False
        self._last_snap_value = None
        self._snap_flash_timer = QTimer(self)
        self._snap_flash_timer.setSingleShot(True)
        self._snap_flash_timer.setInterval(380)
        self._snap_flash_timer.timeout.connect(self._end_snap_flash)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover, True)

    def _snap_from_interaction(self):
        if not self.isSliderDown():
            return
        value = self.value()                 # unidade: décimos de dB
        integer_value = int(round(value / 10.0)) * 10
        if abs(value - integer_value) <= 1:  # zona magnética de ±0,1 dB
            if value != integer_value:
                self.setValue(integer_value)
            if self._last_snap_value != integer_value:
                self._snap_flash_active = True
                self._last_snap_value = integer_value
                self._snap_flash_timer.start()
            self.update()
        else:
            self._last_snap_value = None
            if self._snap_flash_active:
                self._snap_flash_active = False
                self._snap_flash_timer.stop()
                self.update()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self._snap_from_interaction()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._snap_from_interaction()

    def mouseReleaseEvent(self, event):
        self._snap_from_interaction()
        super().mouseReleaseEvent(event)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def _end_snap_flash(self):
        self._snap_flash_active = False
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not (self._snap_flash_active or self._hovered):
            return
        option = QStyleOptionSlider()
        option.initFrom(self)
        option.orientation = self.orientation()
        option.minimum = self.minimum()
        option.maximum = self.maximum()
        option.sliderPosition = self.sliderPosition()
        option.sliderValue = self.value()
        option.singleStep = self.singleStep()
        option.pageStep = self.pageStep()
        option.subControls = QStyle.SC_All
        handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        if handle.isNull():
            return
        painter = QPainter(self)
        color = QColor("#ffffff") if self._snap_flash_active else self.palette().highlight().color()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(color, 2.8 if self._snap_flash_active else 2.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(handle.adjusted(-3, -3, 3, 3), 6, 6)
        painter.end()


class Fader(QWidget):
    """Fader horizontal estilo mesa de som, com escala em dB e medidor de nível de entrada embaixo."""
    valueChanged = Signal(float)
    MARKS = FADER_MARKS
    SUB = 4

    def __init__(self, compact=False):
        super().__init__()
        self.compact = compact          # compacto: sem medidor próprio (usa o VU da tela principal), só escala, botão e CLIP
        self._db = 0.0
        self._drag = False
        self._level = -90.0
        self._clip_until = 0.0
        self._clip_drawn = False
        self._snap_flash_active = False
        self._last_snap_value = None
        self._hovered = False
        self._snap_flash_timer = QTimer(self)
        self._snap_flash_timer.setSingleShot(True)
        self._snap_flash_timer.setInterval(380)
        self._snap_flash_timer.timeout.connect(self._end_snap_flash)
        self.setMouseTracking(True)
        self.setMinimumHeight(84 if compact else 118)
        self.setMinimumWidth(360)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip("Ajuste de ganho em dB (não é medição de nível).\nArraste o botão; duplo clique = 0 dB. Roda do mouse = ajuste fino.")

    # ---------------------------------------------------------------- escala
    def _x0(self):
        return scale_x0()

    def _x1(self):
        return scale_x1(self.width())

    def db_to_x(self, db):
        return fader_db_to_x(db, self.width())

    def x_to_db(self, x):
        return fader_x_to_db(x, self.width())

    # ---------------------------------------------------------------- valor
    def value(self):
        return self._db

    def setValue(self, db, emit=False):
        db = round(max(FADER_MIN_DB, min(FADER_MAX_DB, float(db))) * 10) / 10
        nearest_integer = round(db)
        if emit and abs(db - nearest_integer) <= 0.18:
            db = float(nearest_integer)                 # encaixe magnético em qualquer inteiro
            if self._last_snap_value != nearest_integer:
                self._snap_flash_active = True
                self._last_snap_value = nearest_integer
                self._snap_flash_timer.start()
        else:
            self._last_snap_value = None                # mantém valores fracionários livres
        if db != self._db:
            self._db = db
            self.update()
            if emit:
                self.valueChanged.emit(db)

    def _end_snap_flash(self):
        self._snap_flash_active = False
        self.update()

    def enterEvent(self, ev):
        self._hovered = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hovered = False
        self.update()
        super().leaveEvent(ev)

    def set_level(self, db):
        """Pico digital bruto da entrada (dBFS), antes do fader; alerta ao atingir escala cheia."""
        if db >= 0.0:
            self._clip_until = time.time() + 1.5
        if abs(db - self._level) > 0.4 or (self._clip_until and time.time() > self._clip_until):
            self._level = db
            if self.compact:
                if (time.time() < self._clip_until) != self._clip_drawn:   # só repinta quando a luz CLIP muda
                    self.update(int(self._x1()) + 24, 46, self.width(), 34)
            else:
                self.update(0, 64, self.width(), 26)           # só a faixa do medidor e a luz CLIP

    # ---------------------------------------------------------------- mouse / teclado
    def _knob_x(self):
        return self.db_to_x(self._db)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._drag = True
            self.setFocus()
            self.setValue(self.x_to_db(ev.position().x()), emit=True)

    def mouseMoveEvent(self, ev):
        if self._drag:
            self.setValue(self.x_to_db(ev.position().x()), emit=True)

    def mouseReleaseEvent(self, ev):
        self._drag = False

    def mouseDoubleClickEvent(self, ev):
        self.setValue(0.0, emit=True)

    def wheelEvent(self, ev):
        step = 0.1 if ev.modifiers() & Qt.ShiftModifier else (2.0 if ev.modifiers() & Qt.ControlModifier else 0.5)
        self.setValue(self._db + (1 if ev.angleDelta().y() > 0 else -1) * step, emit=True)
        ev.accept()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Left, Qt.Key_Down):
            self.setValue(self._db - 0.5, emit=True)
        elif k in (Qt.Key_Right, Qt.Key_Up):
            self.setValue(self._db + 0.5, emit=True)
        elif k == Qt.Key_PageDown:
            self.setValue(self._db - 5, emit=True)
        elif k == Qt.Key_PageUp:
            self.setValue(self._db + 5, emit=True)
        elif k == Qt.Key_Home:
            self.setValue(0.0, emit=True)
        else:
            super().keyPressEvent(ev)

    # ---------------------------------------------------------------- desenho
    # A escala (números, marcas, molduras) é desenhada UMA vez e guardada; a cada atualização só o que se mexe é redesenhado.
    def _fonts(self):
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, self.font().pointSizeF() - 1.5))
        return small

    def _build_static(self):
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        txt, hl, base = pal.windowText().color(), pal.highlight().color(), pal.base().color()
        dim = QColor(txt)
        dim.setAlpha(120)
        x0, x1 = self._x0(), self._x1()
        small = self._fonts()
        p.setFont(small)
        m = self.MARKS
        for i, mk in enumerate(m):
            x = self.db_to_x(mk)
            zero = (mk == 0)
            p.setPen(QPen(hl if zero else txt, 2 if zero else 1))
            p.drawLine(QPointF(x, 22), QPointF(x, 31))
            if mk in FADER_LABEL_MARKS:
                label = "0" if zero else (f"+{mk}" if mk > 0 else f"{mk}".replace("-", "−"))
                p.setPen(hl if zero else txt)
                p.drawText(QRectF(x - 15, 4, 30, 15), Qt.AlignCenter, label)
            if i < len(m) - 1:
                p.setPen(QPen(dim, 1))
                for s_ in range(1, self.SUB):
                    xs = x + (self.db_to_x(m[i + 1]) - x) * s_ / self.SUB
                    p.drawLine(QPointF(xs, 25), QPointF(xs, 31))
        p.setPen(QPen(QColor(0, 0, 0, 90), 1))          # canaleta
        p.setBrush(base.darker(130))
        p.drawRoundedRect(QRectF(x0 - 8, 39.0, (x1 - x0) + 16, 10), 5, 5)
        if not self.compact:
            mx0, mx1, my, mh = x0 - 8, x1 + 8, 70.0, 11.0   # fundo do medidor + números
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(mx0, my, mx1 - mx0, mh), 3, 3)
            p.setFont(small)
            for mk in METER_MARKS:
                xm = mx0 + (mx1 - mx0) * (mk - METER_MIN_DBFS) / (METER_MAX_DBFS - METER_MIN_DBFS)
                p.setPen(QPen(dim, 1))
                p.drawLine(QPointF(xm, my + mh), QPointF(xm, my + mh + 4))
                p.setPen(dim)
                p.drawText(QRectF(xm - 18, my + mh + 4, 36, 13), Qt.AlignCenter, f"{mk}".replace("-", "−"))
        bx = x1 + 30                                    # moldura do mostrador + legenda
        ry, rh = (8, 38) if self.compact else (14, 40)
        p.setPen(QPen(QColor(0, 0, 0, 90), 1))
        p.setBrush(base.darker(125))
        p.drawRoundedRect(QRectF(bx, ry, self.width() - bx - 8, rh), 7, 7)
        if not self.compact:
            p.setPen(dim)
            p.drawText(QRectF(bx, 88, max(10, self.width() - bx - 6), 14), Qt.AlignLeft | Qt.AlignVCenter, "pico de entrada (dBFS)")
        p.end()
        return pm

    def paintEvent(self, ev):
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.palette().cacheKey(), self.font().key())
        if getattr(self, "_static_key", None) != key:
            self._static, self._static_key = self._build_static(), key
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, self._static)
        pal = self.palette()
        txt, hl, base = pal.windowText().color(), pal.highlight().color(), pal.base().color()
        x0, x1 = self._x0(), self._x1()
        cy, kx = 44.0, self._knob_x()

        fill = QColor(hl)                                # preenchimento da canaleta até o botão
        fill.setAlpha(190)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(x0 - 8, cy - 5, kx - (x0 - 8), 10), 5, 5)

        kw, kh = 24.0, 40.0                              # botão metálico
        kr = QRectF(kx - kw / 2, cy - kh / 2, kw, kh)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawRoundedRect(kr.translated(1.5, 2.5), 5, 5)
        g = QLinearGradient(kr.left(), 0, kr.right(), 0)
        g.setColorAt(0.0, QColor("#8f93a3"))
        g.setColorAt(0.45, QColor("#eef0f6"))
        g.setColorAt(1.0, QColor("#9a9eae"))
        knob_outline = QColor("#ffffff") if self._snap_flash_active else (hl if (self._hovered or self.hasFocus()) else QColor("#4a4f5e"))
        p.setPen(QPen(knob_outline, 2.8 if self._snap_flash_active else (2.2 if self._hovered else 1.6)))
        p.setBrush(g)
        p.drawRoundedRect(kr, 5, 5)
        p.setPen(QPen(QColor("#3b3f4c"), 1))
        for dy in (-12, -7, 7, 12):
            p.drawLine(QPointF(kr.left() + 4, cy + dy), QPointF(kr.right() - 4, cy + dy))
        p.setPen(QPen(QColor("#e8392f"), 2.4))
        p.drawLine(QPointF(kx, kr.top() + 3), QPointF(kx, kr.bottom() - 3))

        if not self.compact:
            mx0, mx1, my, mh = x0 - 8, x1 + 8, 70.0, 11.0    # nível de entrada
            frac = max(0.0, min(1.0, (self._level - METER_MIN_DBFS) / (METER_MAX_DBFS - METER_MIN_DBFS)))
            gm = QLinearGradient(mx0, 0, mx1, 0)
            gm.setColorAt(0.0, QColor(0, 200, 80))
            gm.setColorAt(0.78, QColor(230, 200, 0))
            gm.setColorAt(1.0, QColor(230, 40, 40))
            p.setPen(Qt.NoPen)
            p.setBrush(gm)
            p.drawRoundedRect(QRectF(mx0, my, (mx1 - mx0) * frac, mh), 3, 3)

        bx = x1 + 30                                     # valor e luz de CLIP
        ry, rh, ly = (8, 38, 52) if self.compact else (14, 40, 64)
        box = QRectF(bx, ry, self.width() - bx - 8, rh)
        f = QFont(self.font())
        f.setPointSizeF(self.font().pointSizeF() + 4)
        f.setBold(True)
        p.setFont(f)
        p.setPen(hl if self._db == 0 else txt)
        val = "−∞" if self._db <= FADER_MIN_DB else f"{self._db:+.1f}".replace("-", "−")
        p.drawText(box, Qt.AlignCenter, f"{val} dB")
        clip_on = time.time() < self._clip_until
        self._clip_drawn = clip_on
        led = QRectF(bx, ly, 58, 22)
        p.setPen(QPen(QColor(0, 0, 0, 90), 1))
        p.setBrush(QColor("#ff2d3d") if clip_on else QColor("#4a1f24"))
        p.drawRoundedRect(led, 5, 5)
        p.setFont(self._fonts())
        p.setPen(QColor("white") if clip_on else QColor("#a06a70"))
        p.drawText(led, Qt.AlignCenter, "CLIP")


class LevelMeter(QWidget):
    """Medidores de pico digital estéreo. A régua é dBFS: −60 a 0; acima de 0 indica sobrecarga interna."""
    RULER_H, ROW_H, GAP = 16, 9, 1
    SEG, SEG_GAP = 4, 1

    def __init__(self, station_style=False):
        super().__init__()
        self.station_style = bool(station_style)
        self.setMinimumHeight(58 if self.station_style else 48)
        self.il = self.ir = self.l = self.r = -90.0
        self.hold = [(-90.0, 0.0)] * 4                 # (nível, instante) do marcador de pico de cada barra
        self.threshold = None
        self.bg = QColor(38, 42, 52)
        self.setToolTip("Medidor de pico digital por canal. A escala é dBFS: 0 dBFS é o teto digital; não é medidor VU analógico nem loudness LUFS.")
        self._key = None

    def set_levels(self, out_l, out_r, in_l=None, in_r=None):
        """Recebe amostras sem saltos visuais; a animação é interpolada no timer leve da interface."""
        in_l = out_l if in_l is None else in_l
        in_r = out_r if in_r is None else in_r
        self._targets = [float(in_l), float(in_r), float(out_l), float(out_r)]
        now = time.monotonic()
        for i, value in enumerate(self._targets):
            hv, ht = self.hold[i]
            if value >= hv or now - ht > 1.5:
                self.hold[i] = (value, now) if value >= hv else (max(value, hv - 6.0), now - 1.4)

    def advance(self):
        """Avança envelope com ataque rápido e soltura suave; chamado a ~30 FPS."""
        targets = getattr(self, "_targets", [self.il, self.ir, self.l, self.r])
        current = [self.il, self.ir, self.l, self.r]
        changed = False
        for i, (value, target) in enumerate(zip(current, targets)):
            alpha = 0.58 if target > value else 0.17
            updated = value + (target - value) * alpha
            if abs(updated - target) < 0.035:
                updated = target
            if abs(updated - value) >= 0.035:
                current[i] = updated
                changed = True
        if changed:
            self.il, self.ir, self.l, self.r = current
            self.update()
        return changed

    def _paint_station_meter(self):
        """Duas barras de saída L/R no estilo console, com escala dBFS e pico numérico."""
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        palette = self.palette()
        text_color = palette.windowText().color()
        dim = QColor(text_color)
        dim.setAlpha(155)
        left, right = 24.0, max(110.0, float(w) - 62.0)
        top = 18.0
        row_h = 12.0
        gap = 8.0
        ticks = (-60, -40, -30, -20, -12, -6, -3, 0)

        def xpos(db):
            db = max(-60.0, min(0.0, float(db)))
            return left + (db + 60.0) / 60.0 * (right - left)

        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        p.setFont(font)
        p.setPen(dim)
        for tick in ticks:
            x = xpos(tick)
            label = "0" if tick == 0 else str(tick).replace("-", "−")
            p.drawText(QRectF(x - 14, 0, 28, 13), Qt.AlignCenter, label)
            p.drawLine(QPointF(x, 13), QPointF(x, 16))

        for index, (channel, value) in enumerate((("L", self.l), ("R", self.r))):
            y = top + index * (row_h + gap)
            p.setPen(dim)
            p.drawText(QRectF(0, y - 1, 17, row_h + 2), Qt.AlignCenter, channel)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(95, 100, 110, 48))
            p.drawRoundedRect(QRectF(left, y, right - left, row_h), 3, 3)

            level = max(-60.0, min(0.0, float(value)))
            end = xpos(level)
            if end > left:
                p.save()
                p.setClipRect(QRectF(left, y, end - left, row_h))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#20d45a"))
                p.drawRect(QRectF(left, y, xpos(-12) - left, row_h))
                p.setBrush(QColor("#ffc928"))
                p.drawRect(QRectF(xpos(-12), y, xpos(-6) - xpos(-12), row_h))
                p.setBrush(QColor("#f04444"))
                p.drawRect(QRectF(xpos(-6), y, right - xpos(-6), row_h))
                p.restore()

            hold_value, _ = self.hold[index + 2]
            if hold_value > -59.5:
                p.setPen(QPen(QColor(255, 255, 255, 235), 2))
                hx = xpos(hold_value)
                p.drawLine(QPointF(hx, y - 1), QPointF(hx, y + row_h + 1))

            p.setPen(zone_color(value) if value > -59.5 else dim)
            number = "−∞" if value <= -59.5 else f"{value:.1f}".replace("-", "−")
            p.drawText(QRectF(right + 5, y - 1, 56, row_h + 2), Qt.AlignRight | Qt.AlignVCenter, number)

        p.end()

    def _row_y(self, i):
        return self.RULER_H + i * (self.ROW_H + self.GAP) + (5 if i >= 2 else 0)

    def _build(self):
        """Desenha uma vez só a parte fixa (régua, LEDs apagados e acesos) para a repintura ser barata."""
        dpr = self.devicePixelRatioF()
        w, h = self.width(), self.height()
        bx0, bx1 = scale_x0() - 8, scale_x1(w) + 8
        bw = int(bx1 - bx0)
        bg = self.bg
        pal = self.palette()
        txt = pal.windowText().color()
        dim_txt = QColor(txt)
        dim_txt.setAlpha(140)

        def bars(lit):
            pm = QPixmap(int(bw * dpr), int(self.ROW_H * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            grad = QLinearGradient(0, 0, bw, 0)
            stops = (
                (0.00, QColor("#00d875")),
                (0.70, QColor("#00e676")),
                (0.90, QColor("#ffe34d")),
                (0.97, QColor("#ffb52e")),
                (1.00, QColor("#ff3548")),
            )
            for position, color in stops:
                if not lit:
                    color.setAlpha(48)
                grad.setColorAt(position, color)
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(0, 0, bw, self.ROW_H), 2.5, 2.5)
            p.end()
            return pm
        dim, lit = bars(False), bars(True)

        st = QPixmap(int(w * dpr), int(h * dpr))
        st.setDevicePixelRatio(dpr)
        st.fill(Qt.transparent)
        p = QPainter(st)
        p.setRenderHint(QPainter.Antialiasing)
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, self.font().pointSizeF() - 1.5))
        p.setFont(small)
        for mk in METER_MARKS:
            x = meter_dbfs_to_x(mk, w)
            zero = (mk == 0)
            p.setPen(QPen(VU_RED if zero else txt, 2 if zero else 1))
            p.drawLine(QPointF(x, self.RULER_H - 5), QPointF(x, self.RULER_H - 1))
            p.setPen(QColor("#ff1744") if zero else txt)
            label = "0" if zero else f"{mk}".replace("-", "−")
            p.drawText(QRectF(x - 15, 0, 30, self.RULER_H - 5), Qt.AlignCenter, label)
        for i, ch in enumerate("LRLR"):
            y = self._row_y(i)
            p.drawPixmap(QPointF(bx0, y), dim)
            p.setPen(dim_txt)
            p.drawText(QRectF(0, y - 1, 14, self.ROW_H + 2), Qt.AlignCenter, ch)
        px = scale_x1(w) + 30                                         # legendas à direita
        p.setPen(dim_txt)
        p.drawText(QRectF(px, self._row_y(0), 96, 10), Qt.AlignLeft | Qt.AlignVCenter, "ENTRADA dBFS")
        p.drawText(QRectF(px, self._row_y(2), 96, 10), Qt.AlignLeft | Qt.AlignVCenter, "SAÍDA dBFS")
        p.end()
        self._static, self._lit, self._key = st, lit, (w, h, dpr, self.bg.name(), pal.cacheKey())

    def paintEvent(self, _):
        if self.station_style:
            self._paint_station_meter()
            return
        w, h = self.width(), self.height()
        if self._key != (w, h, self.devicePixelRatioF(), self.bg.name(), self.palette().cacheKey()):
            self._build()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._static)
        bx0 = scale_x0() - 8
        for i, v in enumerate((self.il, self.ir, self.l, self.r)):     # LEDs acesos até o nível atual
            y = self._row_y(i)
            lw = max(0.0, min(float(self.width()), meter_dbfs_to_x(v, w) - bx0)) if v > -59.5 else 0.0
            if lw > 0:
                p.save()
                p.setRenderHint(QPainter.Antialiasing)
                p.setClipRect(QRectF(bx0, y, lw, self.ROW_H))
                p.drawPixmap(QPointF(bx0, y), self._lit)
                p.restore()
            hv, _t = self.hold[i]
            if hv > -59.5:
                p.fillRect(QRectF(meter_dbfs_to_x(hv, w) - 1, y, 2, self.ROW_H), QColor(255, 255, 255, 235))
        if self.threshold is not None:                                 # limite do início automático
            x = meter_dbfs_to_x(self.threshold, w)
            p.setPen(QPen(QColor(255, 255, 255, 190), 1, Qt.DashLine))
            p.drawLine(QPointF(x, self.RULER_H), QPointF(x, self._row_y(1) + self.ROW_H))
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        px = scale_x1(w) + 30
        for row, vals in ((0, (self.il, self.ir)), (2, (self.l, self.r))):          # valor numérico do pico
            v = max(vals)
            p.setPen(zone_color(v) if v > -59.5 else QColor(150, 150, 150))
            txt = "−∞" if v <= -59.5 else f"{v:+.1f}".replace("-", "−")
            over = v > 0.0
            p.setPen(VU_RED if over or v >= -0.1 else (zone_color(v) if v > -59.5 else QColor(150, 150, 150)))
            p.drawText(QRectF(px, self._row_y(row) + 10, 96, 11), Qt.AlignLeft | Qt.AlignVCenter, f"{txt} dBFS")



class StationLedMeter(QWidget):
    """VU estéreo horizontal segmentado, com escala numérica dBFS e alerta de clipping."""
    MARKS = (-21, -18, -15, -12, -9, -6, -3, 0, 3, 6, 9, 12)
    SEGMENTS = 48

    def __init__(self, parent=None, compact=False):
        super().__init__(parent)
        self.compact = bool(compact)
        self.left = self.right = -90.0
        self.target_left = self.target_right = -90.0
        self.clip_left = self.clip_right = False
        self._vu_cache_key = None
        self._vu_base = self._vu_lit = None
        self.setMinimumSize(128 if self.compact else 300, 38 if self.compact else 66)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip("VU estéreo compacto · escala dBFS de −21 a +12; verde até −3, amarelo/laranja de 0 a +6 e vermelho de +9 a +12.")

    def set_levels(self, left, right):
        self.target_left, self.target_right = float(left), float(right)
        clip_left, clip_right = self.target_left >= 0.0, self.target_right >= 0.0
        if clip_left != self.clip_left or clip_right != self.clip_right:
            self.clip_left, self.clip_right = clip_left, clip_right
            self.update()

    def advance(self):
        """Interpolação por frame: ataque ágil e release progressivo, sem saltos de 100 ms."""
        changed = False
        values = []
        for current, target in ((self.left, self.target_left), (self.right, self.target_right)):
            alpha = 0.56 if target > current else 0.16
            updated = current + (target - current) * alpha
            if abs(updated - target) < 0.035:
                updated = target
            values.append(updated)
            changed = changed or abs(updated - current) >= 0.035
        if changed:
            self.left, self.right = values
            self.update()
        return changed

    def _build_vu_cache(self):
        """Pré-renderiza régua e segmentos: cada frame redesenha só o trecho aceso."""
        w, h = self.width(), self.height()
        dpr = self.devicePixelRatioF()
        key = (w, h, dpr, self.palette().cacheKey(), self.font().key(), self.compact)
        if self._vu_cache_key == key:
            return
        x0 = 13.0 if self.compact else 24.0
        x1 = max(x0 + (60.0 if self.compact else 100.0), float(w) - (5.0 if self.compact else 48.0))
        ruler_y, row1_y, row2_y, row_h = ((0.0, 15.0, 26.0, 6.0) if self.compact
                                           else (3.0, 27.0, 47.0, 11.0))
        base = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        base.setDevicePixelRatio(dpr)
        base.fill(Qt.transparent)
        p = QPainter(base)
        fg = self.palette().windowText().color()
        dim = QColor(fg); dim.setAlpha(175)
        font = QFont(self.font())
        font.setPointSizeF(max(6.0 if self.compact else 7.0,
                               font.pointSizeF() - (2.0 if self.compact else 1.0)))
        font.setBold(True); p.setFont(font); p.setPen(dim)
        def xpos(db):
            return x0 + ((db + 21.0) / 33.0) * (x1 - x0)
        for mark in (-21, -12, -3, 0, 6, 12):
            x = xpos(mark)
            if not self.compact or mark in (-21, 0, 12):
                label = "0" if mark == 0 else str(mark).replace("-", "−")
                p.drawText(QRectF(x - 13.0, ruler_y, 26.0, 12.0), Qt.AlignCenter, label)
            p.drawLine(QPointF(x, 12.0 if self.compact else 16.0),
                       QPointF(x, 14.0 if self.compact else 20.0))
        for channel, yy in (("L", row1_y), ("R", row2_y)):
            p.setPen(dim)
            p.drawText(QRectF(0.0, yy - 1.0, 11.0 if self.compact else 18.0,
                              row_h + 2.0), Qt.AlignCenter, channel)
            p.setPen(Qt.NoPen); p.setBrush(QColor(95, 100, 110, 55))
            p.drawRoundedRect(QRectF(x0, yy, x1 - x0, row_h), 3.0, 3.0)
        p.end()
        lit = QPixmap(max(1, int((x1 - x0) * dpr)), max(1, int(row_h * dpr)))
        lit.setDevicePixelRatio(dpr); lit.fill(Qt.transparent)
        lp = QPainter(lit); lp.setRenderHint(QPainter.Antialiasing)
        gap = 1.0 if self.compact else 2.0
        seg_w = max(1.0, ((x1 - x0) - 47 * gap) / 48)
        for i in range(48):
            sx = i * (seg_w + gap)
            center_db = -21.0 + ((i + 0.5) / 48) * 33.0
            lp.setPen(Qt.NoPen); lp.setBrush(self._zone_color(center_db))
            lp.drawRoundedRect(QRectF(sx, 0, seg_w, row_h), 1.5, 1.5)
        lp.end()
        self._vu_base, self._vu_lit = base, lit
        self._vu_geometry = (x0, x1, row1_y, row2_y, row_h)
        self._vu_cache_key = key

    @staticmethod
    def _zone_color(db):
        if db >= 9.0:
            return QColor("#ff3038")
        if db >= 0.0:
            return QColor("#ffb52e")
        return QColor("#00e676")

    def paintEvent(self, event):
        self._build_vu_cache()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._vu_base)
        x0, x1, row1_y, row2_y, row_h = self._vu_geometry
        gap = 1.0 if self.compact else 2.0
        seg_w = max(1.0, ((x1 - x0) - 47 * gap) / 48)
        for value, yy in ((self.left, row1_y), (self.right, row2_y)):
            lit_count = 0 if value < -21.0 else min(48, 1 + int((min(12.0, value) + 21.0) / 33.0 * 47))
            if lit_count > 0:
                clip_right = x0 + lit_count * seg_w + max(0, lit_count - 1) * gap
                p.save()
                p.setClipRect(QRectF(x0, yy, min(x1 - x0, clip_right - x0), row_h))
                p.drawPixmap(QPointF(x0, yy), self._vu_lit)
                p.restore()
        if self.clip_left or self.clip_right:
            p.setPen(QColor("#ff3038"))
            p.drawText(QRectF(self.width() - 39.0, 0.0, 38.0, 12.0),
                       Qt.AlignRight | Qt.AlignVCenter, "CLIP")
        p.end()


class WheelGuard(QObject):
    """A roda do mouse ROLA a página. Só muda combo/número/fader se você tiver CLICADO nele e o mouse ainda estiver em cima."""
    TYPES = (QComboBox, QAbstractSpinBox, Fader)

    def eventFilter(self, obj, ev):
        if not isinstance(obj, self.TYPES):
            return False
        t = ev.type()
        if t == QEvent.MouseButtonPress:
            obj.setProperty("wheelOk", True)
        elif t in (QEvent.Leave, QEvent.FocusOut):
            obj.setProperty("wheelOk", False)
        elif t == QEvent.Wheel and not obj.property("wheelOk"):
            parent = obj.parent()
            while parent is not None and not isinstance(parent, QScrollArea):
                parent = parent.parent()
            if parent is not None:
                fwd = QWheelEvent(ev.position(), ev.globalPosition(), ev.pixelDelta(), ev.angleDelta(),
                                  ev.buttons(), ev.modifiers(), ev.phase(), ev.inverted())
                QApplication.sendEvent(parent.viewport(), fwd)
            return True
        return False


class VerticalLevelMeter(QWidget):
    """Medidor estéreo vertical estilo console, com escala real em dBFS de -21 a +12."""
    TICKS = (-21, -18, -15, -12, -9, -6, -3, 0, 3, 6, 9, 12)
    GREEN = QColor("#00e676")
    AMBER = QColor("#ffb52e")
    RED = QColor("#ff3038")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.left = self.right = -90.0
        self.target_left = self.target_right = -90.0
        self.setMinimumSize(210, 184)
        self.setMaximumWidth(420)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip(
            "Medidor estéreo de pico após DSP e ganho de saída, antes do limitador de segurança. "
            "Escala em dBFS: -21 a +12; verde até -3, amarelo/laranja em 0/+3/+6 "
            "e vermelho em +9/+12. Valores positivos indicam nível acima de 0 dBFS antes da proteção."
        )

    def set_levels(self, left, right):
        """Recebe os picos L/R medidos no áudio real da estação, sem salto visual."""
        self.target_left = float(left)
        self.target_right = float(right)

    def advance(self):
        """Envelope leve a ~30 FPS: ataque rápido e soltura suave."""
        changed = False
        values = []
        for current, target in ((self.left, self.target_left), (self.right, self.target_right)):
            alpha = 0.62 if target > current else 0.20
            updated = current + (target - current) * alpha
            if abs(updated - target) < 0.035:
                updated = target
            values.append(updated)
            changed = changed or abs(updated - current) >= 0.035
        if changed:
            self.left, self.right = values
            self.update()
        return changed

    @classmethod
    def lit_segment_count(cls, db):
        """Quantidade de LEDs acesos: cada marca representa exatamente seu limiar dBFS."""
        value = float(db)
        return sum(1 for tick in cls.TICKS if value >= tick)

    @classmethod
    def segment_color(cls, tick):
        if tick >= 9:
            return QColor(cls.RED)
        if tick >= 0:
            return QColor(cls.AMBER)
        return QColor(cls.GREEN)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(2, 2, -2, -2)
        text = self.palette().windowText().color()
        dim = QColor(text)
        dim.setAlpha(185)

        # Duas colunas simétricas, com a escala numérica do lado externo de cada canal.
        center = r.center().x()
        col_w = 17.0
        col_gap = 58.0
        left_x = center - col_gap / 2.0 - col_w
        right_x = center + col_gap / 2.0
        top = r.top() + 24.0
        bottom = r.bottom() - 34.0
        total_h = max(70.0, bottom - top)
        gap = 2.0
        seg_h = max(4.0, (total_h - gap * (len(self.TICKS) - 1)) / len(self.TICKS))

        title_font = QFont(self.font())
        title_font.setBold(True)
        title_font.setPointSizeF(max(8.0, self.font().pointSizeF()))
        p.setFont(title_font)
        p.setPen(dim)
        p.drawText(QRectF(r.left(), r.top(), r.width(), 17.0), Qt.AlignCenter,
                   "VU ESTÉREO  ·  dBFS")

        small = QFont(self.font())
        small.setBold(True)
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1.0))
        p.setFont(small)

        for channel_index, (name, value, x) in enumerate((
            ("LEFT", self.left, left_x), ("RIGHT", self.right, right_x)
        )):
            labels_left = channel_index == 0
            label_x = x - 34.0 if labels_left else x + col_w + 3.0
            label_w = 29.0
            for index, tick in enumerate(self.TICKS):
                y = bottom - seg_h - index * (seg_h + gap)
                color = self.segment_color(tick)
                lit = value >= tick
                inactive = QColor(color)
                inactive.setAlpha(24)
                p.setPen(Qt.NoPen)
                p.setBrush(inactive)
                p.drawRoundedRect(QRectF(x, y, col_w, seg_h), 3.0, 3.0)
                if lit:
                    glow = QColor(color)
                    glow.setAlpha(65)
                    p.setBrush(glow)
                    p.drawRoundedRect(QRectF(x - 2.0, y - 1.0, col_w + 4.0, seg_h + 2.0), 4.0, 4.0)
                    bright = QLinearGradient(x, y, x + col_w, y + seg_h)
                    bright.setColorAt(0.0, color.lighter(145))
                    bright.setColorAt(0.5, color)
                    bright.setColorAt(1.0, color.darker(115))
                    p.setBrush(bright)
                    p.drawRoundedRect(QRectF(x, y, col_w, seg_h), 3.0, 3.0)

                p.setPen(QPen(dim if not lit else color.lighter(125), 1.0))
                p.drawLine(QPointF(x - 3.0, y + seg_h / 2.0),
                           QPointF(x if labels_left else x + col_w, y + seg_h / 2.0))
                label = f"+{tick}" if tick > 0 else ("0" if tick == 0 else str(tick).replace("-", "−"))
                p.setPen(dim)
                p.drawText(QRectF(label_x, y - 1.0, label_w, seg_h + 2.0),
                           (Qt.AlignRight if labels_left else Qt.AlignLeft) | Qt.AlignVCenter, label)

            # Leitura numérica exata do pico interpolado, além dos degraus de 3 dB.
            p.setPen(self.segment_color(value) if value >= -21.0 else dim)
            number = "−∞" if value <= -90.0 else f"{value:+.1f}".replace("-", "−")
            p.drawText(QRectF(x - 22.0, bottom + 3.0, col_w + 44.0, 13.0),
                       Qt.AlignCenter, number)
            p.setPen(text)
            p.drawText(QRectF(x - 22.0, bottom + 16.0, col_w + 44.0, 13.0),
                       Qt.AlignCenter, name)

        p.end()
