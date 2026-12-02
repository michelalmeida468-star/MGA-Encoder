"""Gera icon.png e icon.ico (ferramenta de desenvolvimento; os arquivos gerados já vêm no projeto)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import math
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

S = 512
app = QGuiApplication([])
img = QImage(S, S, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)

# fundo: quadrado arredondado com degradê azul-noite -> violeta
bg = QPainterPath()
bg.addRoundedRect(QRectF(16, 16, S - 32, S - 32), 110, 110)
g = QLinearGradient(0, 0, S, S)
g.setColorAt(0.0, QColor("#12203f"))
g.setColorAt(1.0, QColor("#5b2fb3"))
p.fillPath(bg, QBrush(g))
# brilho suave no topo
gl = QRadialGradient(QPointF(S * 0.35, S * 0.2), S * 0.6)
gl.setColorAt(0.0, QColor(255, 255, 255, 60))
gl.setColorAt(1.0, QColor(255, 255, 255, 0))
p.fillPath(bg, QBrush(gl))

# ondas de transmissão (arcos à esquerda e à direita de um ponto central)
cx, cy = S / 2, S / 2 + 6
for i, (r, alpha) in enumerate(((92, 255), (150, 215), (208, 160))):
    pen = QPen(QColor(120, 220, 255, alpha), 26 if i == 0 else 24, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
    p.drawArc(rect, int((-42) * 16), int(84 * 16))            # direita
    p.drawArc(rect, int((180 - 42) * 16), int(84 * 16))       # esquerda

# ponto central branco com contorno
p.setPen(Qt.NoPen)
p.setBrush(QColor(255, 255, 255))
p.drawEllipse(QPointF(cx, cy), 46, 46)
# indicador "no ar" (vermelho) no canto inferior direito
p.setBrush(QColor("#ff3b4e"))
p.setPen(QPen(QColor(255, 255, 255), 10))
p.drawEllipse(QPointF(S - 118, S - 118), 38, 38)
p.end()
img.save("icon.png")

from PIL import Image
im = Image.open("icon.png").convert("RGBA")
im.save("icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon.png / icon.ico gerados")
