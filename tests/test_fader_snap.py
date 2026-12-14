"""Regressões do encaixe magnético, precisão fracionária e destaque dos faders."""
import os
import sys
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication

from widgets import Fader, SnapSlider

app = QApplication.instance() or QApplication([])


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    fader = Fader(compact=True)

    # Restaurar/configurar valores não deve forçar o encaixe.
    fader.setValue(1.1, emit=False)
    check(fader.value() == 1.1, "Valor fracionário foi alterado ao restaurar configuração.")

    # Arraste/ajuste interativo encaixa em inteiros positivos e negativos.
    fader.setValue(1.12, emit=True)
    check(fader.value() == 1.0, "Não encaixou em +1 dB.")
    check(fader._snap_flash_active, "Destaque visual de encaixe não foi ativado.")

    fader.setValue(1.24, emit=True)
    check(fader.value() == 1.2, "Valor fracionário intermediário não foi preservado.")

    fader.setValue(-2.11, emit=True)
    check(fader.value() == -2.0, "Não encaixou em -2 dB.")

    fader.setValue(0.4, emit=True)
    check(fader.value() == 0.4, "Valor fracionário fora da zona de encaixe foi arredondado.")

    # O realce ao passar o mouse deve ativar/desativar sem mudar o ganho.
    before = fader.value()
    QApplication.sendEvent(fader, QEvent(QEvent.Enter))
    check(fader._hovered, "Destaque de mouse não foi ativado.")
    check(fader.value() == before, "Hover alterou o ganho.")
    QApplication.sendEvent(fader, QEvent(QEvent.Leave))
    check(not fader._hovered, "Destaque de mouse não foi desativado.")
    check(fader.value() == before, "Saída do mouse alterou o ganho.")


    # Fader real das estações: usa a mesma escala em décimos de dB.
    station = SnapSlider(Qt.Horizontal)
    station.setRange(-240, 120)
    station.resize(220, 36)
    station.show()
    app.processEvents()
    station.setValue(99)
    station.setSliderDown(True)
    station._snap_from_interaction()
    check(station.value() == 100, "Fader da estação não encaixou em +10 dB.")
    check(station._snap_flash_active, "Fader da estação não ativou o brilho ao encaixar.")
    station.repaint()  # executa paintEvent com o contorno luminoso ativo
    station.setValue(-121)
    station._snap_from_interaction()
    check(station.value() == -120, "Fader da estação não encaixou em -12 dB.")
    station.setValue(114)
    station._snap_from_interaction()
    check(station.value() == 114, "Fader da estação não preservou o valor fracionário +11,4 dB.")
    station.setSliderDown(False)
    station.setValue(0)
    before_station = station.value()
    QApplication.sendEvent(station, QEvent(QEvent.Enter))
    check(station._hovered, "Hover do fader da estação não foi ativado.")
    check(station.value() == before_station, "Hover alterou o nível de saída da estação.")
    QApplication.sendEvent(station, QEvent(QEvent.Leave))
    check(not station._hovered, "Hover do fader da estação não foi desativado.")

    print("OK: Fader principal e fader real das estações; encaixe, frações, brilho e hover validados.")


if __name__ == "__main__":
    main()
