"""Gera as imagens do instalador (ferramenta de desenvolvimento; os .bmp gerados já vêm no projeto)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPixmap
from PIL import Image

app = QGuiApplication([])
icon = QPixmap("icon.png")


def to_bmp(img: QImage, path):
    img.save("_tmp.png")
    Image.open("_tmp.png").convert("RGB").save(path, "BMP")
    os.remove("_tmp.png")


# faixa lateral da tela de boas-vindas (proporção 164x314, em dobro para telas de alta resolução)
W, H = 328, 628
banner = QImage(W, H, QImage.Format_RGB32)
p = QPainter(banner)
p.setRenderHint(QPainter.Antialiasing)
p.setRenderHint(QPainter.SmoothPixmapTransform)
g = QLinearGradient(0, 0, W, H)
g.setColorAt(0, QColor("#12203f"))
g.setColorAt(1, QColor("#5b2fb3"))
p.fillRect(0, 0, W, H, g)
size = 240
p.drawPixmap(int((W - size) / 2), 120, size, size, icon)
p.setPen(QColor("white"))
f = QFont()
f.setPointSize(22)
f.setBold(True)
p.setFont(f)
p.drawText(QRectF(0, 390, W, 50), Qt.AlignCenter, "MGA Encoder")
f2 = QFont()
f2.setPointSize(11)
p.setFont(f2)
p.setPen(QColor(220, 225, 255))
p.drawText(QRectF(20, 445, W - 40, 80), Qt.AlignHCenter | Qt.TextWordWrap, "Encoder de rádio\npara a Internet")
p.end()
to_bmp(banner, "wizard_banner.bmp")

# ícone pequeno do cabeçalho (55x55 em dobro)
small = QImage(110, 110, QImage.Format_RGB32)
small.fill(QColor("white"))
p = QPainter(small)
p.setRenderHint(QPainter.SmoothPixmapTransform)
p.drawPixmap(5, 5, 100, 100, icon)
p.end()
to_bmp(small, "wizard_small.bmp")

# ícone da página "Sobre" (sobre fundo branco, como a área de páginas do instalador)
about = QImage(192, 192, QImage.Format_RGB32)
about.fill(QColor("white"))
p = QPainter(about)
p.setRenderHint(QPainter.SmoothPixmapTransform)
p.drawPixmap(0, 0, 192, 192, icon)
p.end()
to_bmp(about, "about_icon.bmp")
print("imagens do instalador geradas")
