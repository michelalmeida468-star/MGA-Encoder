"""Peças compartilhadas da interface (checkbox, pool de E/S, tarefas de plugin, validações)."""
import os
import sys

from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import (QColor, QIcon, QPainter, QPixmap, QPen, QPalette, QImage)
from PySide6.QtWidgets import (
    QCheckBox as _QtCheckBox, QWidget, QStyle, QStyleOptionButton,
)



class QCheckBox(_QtCheckBox):
    """Checkbox nativo com marca de seleção explícita, sem redesenhar o texto."""
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        indicator = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(self.palette().color(QPalette.HighlightedText), 2.0,
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y, w, h = indicator.x(), indicator.y(), indicator.width(), indicator.height()
        painter.drawLine(x + int(w*.22), y + int(h*.53), x + int(w*.43), y + int(h*.72))
        painter.drawLine(x + int(w*.43), y + int(h*.72), x + int(w*.80), y + int(h*.29))
        painter.end()


SERVER_TYPES = [("Icecast 2 (2.4 ou superior)", "icecast"), ("Shoutcast v1", "shoutcast1"),
                ("Shoutcast v2", "shoutcast2"), ("RadioBOSS Cloud (compatível com Icecast)", "radioboss_cloud"),
                ("Iniciar servidor interno", "internal")]
SERVER_SHORT = {"icecast": "Icecast", "shoutcast1": "Shoutcast v1", "shoutcast2": "Shoutcast v2",
                "radioboss_cloud": "RadioBOSS Cloud", "internal": "Servidor interno"}
FORMATS = [("MP3", "mp3"), ("AAC-LC", "aac"), ("Ogg Vorbis (só Icecast)", "vorbis"), ("Opus (só Icecast)", "opus")]
FORMAT_SHORT = {"mp3": "MP3", "aac": "AAC-LC", "vorbis": "Vorbis", "opus": "Opus"}
BITRATES = [16, 20, 24, 32, 40, 48, 56, 64, 72, 80, 96, 128, 160, 192, 256, 320]
SAMPLERATES = [22050, 32000, 44100, 48000]

_AUDIO_DEVICE_CACHE = {"input": None, "output": None}
# Pool próprio para esperas de IPC com o processo de plugins e consultas de áudio. O pool global tem só
# "núcleos" threads (2 em PCs modestos): um carregamento de VST de dezenas de segundos prendia todas e
# fazia a abertura do editor e a leitura de dispositivos ficarem na fila (a janela parecia travada).
_IO_POOL = QThreadPool()
_IO_POOL.setMaxThreadCount(max(6, 2 * QThreadPool.globalInstance().maxThreadCount()))

def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class _PluginJobSignals(QObject):
    finished = Signal(object, object)


class _PluginJob(QRunnable):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.signals = _PluginJobSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.callback(), None)
        except Exception as exc:
            self.signals.finished.emit(None, exc)


def make_icon(live: bool) -> QIcon:
    pm = QPixmap(resource("icon.png"))
    if pm.isNull():
        pm = QPixmap(64, 64)
        pm.fill(QColor("#3b2a8f"))
    pm = pm.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if live:
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor("white"))
        p.setBrush(QColor("#e74c3c"))
        p.drawEllipse(76, 76, 46, 46)
        p.end()
    return QIcon(pm)


def validate_dest(c):
    if not c.get("host", "").strip():
        return "Informe o endereço do servidor."
    if c["server_type"] != "internal" and not c.get("password"):
        return "Informe a senha da fonte."
    if c["server_type"] not in ("icecast", "radioboss_cloud", "internal") and c["format"] in ("vorbis", "opus"):
        return "Shoutcast aceita apenas MP3 e AAC. Escolha outro formato ou use Icecast."
    return None


def _station_vst_configs_equal(left, right):
    """Compara somente o estado persistido da cadeia, sem consultar o host VST."""
    def signature(entries):
        return [(entry.get("path"), bool(entry.get("enabled", True)), entry.get("state"))
                for entry in (entries or [])]
    return signature(left) == signature(right)


class WatermarkPage(QWidget):
    """Fundo do console com o símbolo isolado do MGA, sem o quadrado do ícone."""
    def __init__(self, image_path, parent=None):
        super().__init__(parent)
        source = QImage(image_path).convertToFormat(QImage.Format_ARGB32)
        # Remove o fundo roxo do ícone e conserva somente as ondas azuis,
        # o núcleo branco e o indicador vermelho. Assim a marca-d'água não
        # vira um quadrado borrado no meio da tela.
        for yy in range(source.height()):
            for xx in range(source.width()):
                color = source.pixelColor(xx, yy)
                hue, saturation, value, _ = color.getHsvF()
                keep_blue = 0.49 <= hue <= 0.63 and saturation > 0.25 and value > 0.35
                keep_red = (hue <= 0.035 or hue >= 0.955) and saturation > 0.45 and value > 0.35
                keep_white = saturation < 0.16 and value > 0.82
                if not (keep_blue or keep_red or keep_white):
                    color.setAlpha(0)
                    source.setPixelColor(xx, yy, color)
        self._watermark = QPixmap.fromImage(source)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._watermark.isNull():
            return
        side = max(210, min(370, int(min(max(self.width(), 1), max(self.height(), 1)) * 0.40)))
        mark = self._watermark.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setOpacity(0.105)
        x = (self.width() - mark.width()) // 2
        # Keep the watermark in the open lower half of the console, behind empty space.
        y = min(max(105, int(self.height() * 0.42)), max(0, self.height() - mark.height() - 12))
        painter.drawPixmap(x, y, mark)
        painter.end()
