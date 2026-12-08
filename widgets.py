"""Componentes visuais: fader de mesa de som e proteção contra a roda do mouse mudar valores sem querer."""
import time

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QScrollArea, QWidget


# ===== Escala única (em dB) usada pelo fader E pelos medidores: o mesmo número fica na mesma posição horizontal =====
SCALE_MARKS = (-60, -40, -30, -20, -10, -5, 0, 30)      # maior resolução visual nas faixas verde e amarela
SCALE_LEFT = 22.0
SCALE_RIGHT_MARGIN = 118.0                                         # reservado ao mostrador do valor


def scale_x0():
    return SCALE_LEFT


def scale_x1(width):
    return max(SCALE_LEFT + 100.0, width - SCALE_RIGHT_MARGIN)


def scale_db_to_x(db, width):
    # Reserva 46% da régua para verde, 42% para amarelo e só 12% para vermelho.
    # Os limites elétricos permanecem corretos: verde < -12 dBFS, amarelo até -1 dBFS,
    # vermelho a partir de -1 dBFS. A região vermelha fica visualmente mais curta,
    # sem esconder que qualquer pico acima de 0 dBFS já excede o teto digital.
    db = max(-60.0, min(30.0, float(db)))
    x0, x1 = scale_x0(), scale_x1(width)
    zones = ((-60.0, -12.0, 0.00, 0.46),
             (-12.0, -1.0, 0.46, 0.88),
             (-1.0, 30.0, 0.88, 1.00))
    for lo, hi, f0, f1 in zones:
        if db <= hi:
            frac = (db - lo) / (hi - lo)
            return x0 + (f0 + frac * (f1 - f0)) * (x1 - x0)
    return x1


def scale_x_to_db(x, width):
    x0, x1 = scale_x0(), scale_x1(width)
    f = max(0.0, min(1.0, (float(x) - x0) / (x1 - x0)))
    zones = ((0.00, 0.46, -60.0, -12.0),
             (0.46, 0.88, -12.0, -1.0),
             (0.88, 1.00, -1.0, 30.0))
    for f0, f1, lo, hi in zones:
        if f <= f1:
            frac = (f - f0) / (f1 - f0)
            return lo + frac * (hi - lo)
    return 30.0


# cores vivas dos medidores (estilo LED)
VU_GREEN, VU_YELLOW, VU_RED = QColor("#00e676"), QColor("#ffea00"), QColor("#ff1744")


def zone_color(db):
    """Verde abaixo de -12 dBFS, amarelo de -12 a -1 dBFS e vermelho a partir de -1 dBFS."""
    return VU_GREEN if db < -12.0 else (VU_YELLOW if db < -1.0 else VU_RED)


class Fader(QWidget):
    """Fader horizontal estilo mesa de som, com escala em dB e medidor de nível de entrada embaixo."""
    valueChanged = Signal(float)
    MARKS = (-60, -40, -30, -20, -10, -5, 0, 30)      # escala "de console": mais detalhe perto de 0 dB
    SUB = 4                                                      # divisões menores entre as marcas
    METER_MARKS = (-60, -40, -20, -10, -6, -3, 0)

    def __init__(self, compact=False):
        super().__init__()
        self.compact = compact          # compacto: sem medidor próprio (usa o VU da tela principal), só escala, botão e CLIP
        self._db = 0.0
        self._drag = False
        self._level = -90.0
        self._clip_until = 0.0
        self._clip_drawn = False
        self.setMinimumHeight(84 if compact else 118)
        self.setMinimumWidth(360)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip("Arraste o botão para ajustar o nível de entrada.\nDuplo clique = 0 dB. Roda do mouse = ajuste fino.")

    # ---------------------------------------------------------------- escala
    def _x0(self):
        return scale_x0()

    def _x1(self):
        return scale_x1(self.width())

    def db_to_x(self, db):
        return scale_db_to_x(db, self.width())

    def x_to_db(self, x):
        return scale_x_to_db(x, self.width())

    # ---------------------------------------------------------------- valor
    def value(self):
        return self._db

    def setValue(self, db, emit=False):
        db = round(max(self.MARKS[0], min(self.MARKS[-1], float(db))) * 10) / 10
        if abs(db) < 0.4:
            db = 0.0                                    # "ímã" no 0 dB (ganho unitário)
        if db != self._db:
            self._db = db
            self.update()
            if emit:
                self.valueChanged.emit(db)

    def set_level(self, db):
        """Nível de entrada (dBFS) depois do fader; acende CLIP se encostar no máximo."""
        if db > -1.0:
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
        for i, mk in enumerate(m):                      # escala em dB, como numa mesa de som
            x = self.db_to_x(mk)
            zero = (mk == 0)
            p.setPen(QPen(hl if zero else txt, 2 if zero else 1))
            p.drawLine(QPointF(x, 22), QPointF(x, 31))
            label = "0" if zero else (f"+{mk}" if mk > 0 else f"{mk}".replace("-", "−"))
            p.setPen(hl if zero else txt)
            p.drawText(QRectF(x - 20, 4, 40, 15), Qt.AlignCenter, label)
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
            for mk in self.METER_MARKS:
                xm = mx0 + (mx1 - mx0) * (mk + 60) / 60.0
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
            p.drawText(QRectF(bx, 88, max(10, self.width() - bx - 6), 14), Qt.AlignLeft | Qt.AlignVCenter, "nível de entrada")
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
        p.setPen(QPen(hl if self.hasFocus() else QColor("#4a4f5e"), 1.6))
        p.setBrush(g)
        p.drawRoundedRect(kr, 5, 5)
        p.setPen(QPen(QColor("#3b3f4c"), 1))
        for dy in (-12, -7, 7, 12):
            p.drawLine(QPointF(kr.left() + 4, cy + dy), QPointF(kr.right() - 4, cy + dy))
        p.setPen(QPen(QColor("#e8392f"), 2.4))
        p.drawLine(QPointF(kx, kr.top() + 3), QPointF(kx, kr.bottom() - 3))

        if not self.compact:
            mx0, mx1, my, mh = x0 - 8, x1 + 8, 70.0, 11.0    # nível de entrada
            frac = max(0.0, min(1.0, (self._level + 60.0) / 60.0))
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
        val = "−∞" if self._db <= self.MARKS[0] else f"{self._db:+.1f}".replace("-", "−")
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
    """Medidores estéreo ENTRADA e SAÍDA em segmentos de LED, com a MESMA escala em dB do fader (de −60 a +30).
    Acima de 0 dB é a zona de estouro: o medidor mostra quanto passou do limite."""
    RULER_H, ROW_H, GAP = 16, 8, 2
    SEG, SEG_GAP = 1, 0

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(70)
        self.il = self.ir = self.l = self.r = -90.0
        self.hold = [(-90.0, 0.0)] * 4                 # (nível, instante) do marcador de pico de cada barra
        self.threshold = None
        self.bg = QColor(38, 42, 52)
        self._key = None

    def set_levels(self, out_l, out_r, in_l=None, in_r=None):
        in_l = out_l if in_l is None else in_l
        in_r = out_r if in_r is None else in_r
        old = [self.il, self.ir, self.l, self.r]
        # Ataque rápido e retorno suave: evita o aspecto de degraus sem atrasar a leitura da modulação.
        targets = (in_l, in_r, out_l, out_r)
        n = [v * (0.78 if v >= prev else 0.34) + prev * (0.22 if v >= prev else 0.66)
             for v, prev in zip(targets, old)]
        now = time.time()
        for i, v in enumerate((in_l, in_r, out_l, out_r)):          # marcador de pico: sobe na hora, desce depois de 1,5 s
            hv, ht = self.hold[i]
            if v >= hv or now - ht > 1.5:
                self.hold[i] = (v, now) if v >= hv else (max(v, hv - 6.0), now - 1.4)
        if any(abs(a - b) > 0.15 for a, b in zip(n, old)):
            self.il, self.ir, self.l, self.r = n
            self.update()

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
            pm.fill(bg if not lit else Qt.transparent)
            p = QPainter(pm)
            step = self.SEG + self.SEG_GAP
            for k in range(int(bw // step)):
                x = k * step
                col = QColor(zone_color(scale_x_to_db(bx0 + x + self.SEG / 2, w)))
                if not lit:
                    col.setAlpha(60)                                  # LED apagado: a cor da zona bem fraquinha
                p.fillRect(QRectF(x, 0, self.SEG, self.ROW_H), col)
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
        for mk in SCALE_MARKS:                                        # régua em dB (os mesmos números do fader)
            x = scale_db_to_x(mk, w)
            zero = (mk == 0)
            p.setPen(QPen(VU_RED if zero else txt, 2 if zero else 1))
            p.drawLine(QPointF(x, self.RULER_H - 5), QPointF(x, self.RULER_H - 1))
            label = "0" if zero else (f"+{mk}" if mk > 0 else f"{mk}".replace("-", "−"))
            p.setPen(QColor("#ff5c7a") if mk > 0 else (QColor("#ff1744") if zero else txt))
            p.drawText(QRectF(x - 20, 0, 40, self.RULER_H - 5), Qt.AlignCenter, label)
        for i, ch in enumerate("LRLR"):
            y = self._row_y(i)
            p.drawPixmap(QPointF(bx0, y), dim)
            p.setPen(dim_txt)
            p.drawText(QRectF(0, y - 1, 14, self.ROW_H + 2), Qt.AlignCenter, ch)
        px = scale_x1(w) + 30                                         # legendas à direita
        p.setPen(dim_txt)
        p.drawText(QRectF(px, self._row_y(0), 90, 10), Qt.AlignLeft | Qt.AlignVCenter, "ENTRADA")
        p.drawText(QRectF(px, self._row_y(2), 90, 10), Qt.AlignLeft | Qt.AlignVCenter, "SAÍDA")
        p.end()
        self._static, self._lit, self._key = st, lit, (w, h, dpr, self.bg.name(), pal.cacheKey())

    def paintEvent(self, _):
        w, h = self.width(), self.height()
        if self._key != (w, h, self.devicePixelRatioF(), self.bg.name(), self.palette().cacheKey()):
            self._build()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._static)
        bx0 = scale_x0() - 8
        for i, v in enumerate((self.il, self.ir, self.l, self.r)):     # LEDs acesos até o nível atual
            y = self._row_y(i)
            lw = max(0.0, scale_db_to_x(v, w) - bx0) if v > -59.5 else 0.0
            if lw > 0:
                # Cada segmento recebe a cor da sua própria faixa em dB.
                # Não usar gradiente global: ele colore incorretamente os LEDs
                # verdes quando o nível já alcançou as regiões amarela/vermelha.
                p.setPen(Qt.NoPen)
                step = self.SEG + self.SEG_GAP
                end_x = min(scale_x1(w), bx0 + lw)
                x = bx0
                while x < end_x:
                    seg_w = min(self.SEG, end_x - x)
                    db_at_segment = scale_x_to_db(x + seg_w / 2, w)
                    p.setBrush(zone_color(db_at_segment))
                    p.drawRect(QRectF(x, y, seg_w, self.ROW_H))
                    x += step
            hv, _t = self.hold[i]
            if hv > -59.5:
                p.fillRect(QRectF(scale_db_to_x(hv, w) - 1, y, 2, self.ROW_H), QColor(255, 255, 255, 235))
        if self.threshold is not None:                                 # limite do início automático
            x = scale_db_to_x(self.threshold, w)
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
            p.drawText(QRectF(px, self._row_y(row) + 10, 90, 11), Qt.AlignLeft | Qt.AlignVCenter, f"{txt} dB")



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
