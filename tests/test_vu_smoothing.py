"""Regressão dos medidores: envelope suave e pintura cacheada."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication
from widgets import LevelMeter, StationLedMeter


def main():
    app = QApplication.instance() or QApplication([])
    station = StationLedMeter()
    station.set_levels(-12.0, -18.0)
    assert station.left == -90.0 and station.right == -90.0, "O VU não pode saltar diretamente para a amostra."
    previous = station.left
    for _ in range(8):
        station.advance()
        assert previous < station.left <= -12.0, "Ataque do VU precisa avançar gradualmente."
        previous = station.left
    assert station.left > -20.0, "Ataque do VU está excessivamente lento."
    station.set_levels(-50.0, -55.0)
    previous = station.left
    for _ in range(8):
        station.advance()
        assert station.left < previous and station.left > -50.0, "Release precisa ser gradual."
        previous = station.left

    main_meter = LevelMeter()
    main_meter.set_levels(-6.0, -9.0, -12.0, -15.0)
    assert main_meter.l == -90.0 and main_meter.il == -90.0, "Medidor principal não pode saltar diretamente."
    main_meter.advance()
    assert -90.0 < main_meter.l < -6.0 and -90.0 < main_meter.il < -12.0
    main_meter.advance()
    assert main_meter.l > -90.0

    station.resize(600, 66)
    station.show()
    app.processEvents()
    station._build_vu_cache()
    assert station._vu_base is not None and station._vu_lit is not None
    print("OK: ataque/release interpolados, cache gráfico e VUs prontos para animação a 30 FPS.")


if __name__ == "__main__":
    main()
