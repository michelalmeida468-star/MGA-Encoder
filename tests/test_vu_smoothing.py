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
    assert station.left == -30.0 and station.right == -30.0, "O VU não pode saltar diretamente para a amostra."
    previous = station.left
    attack_steps = 0
    for _ in range(8):
        station.advance()
        assert previous <= station.left <= -12.0, "Ataque do VU não pode retroceder nem ultrapassar o alvo."
        if station.left > previous:
            attack_steps += 1
        previous = station.left
    assert attack_steps >= 2, "Ataque do VU precisa avançar gradualmente."
    assert abs(station.left - (-12.0)) < 0.1, "Ataque do VU não alcançou o alvo."
    assert station.left > -20.0, "Ataque do VU está excessivamente lento."
    station.set_levels(-50.0, -55.0)
    previous = station.left
    release_steps = 0
    for _ in range(8):
        station.advance()
        assert -50.0 <= station.left <= previous, "Release do VU não pode avançar nem cair abaixo do alvo."
        if station.left < previous:
            release_steps += 1
        previous = station.left
    assert release_steps >= 2, "Release precisa ser gradual."

    # Escala do VU de estação: −21…+12 dB e zonas de cor distintas.
    assert StationLedMeter.MARKS == (-21,-18,-15,-12,-9,-6,-3,0,3,6,9,12)
    assert StationLedMeter.lit_led_count(-21)==1
    assert StationLedMeter.lit_led_count(-3)==7
    assert StationLedMeter.lit_led_count(0)==8
    assert StationLedMeter.lit_led_count(6)==10
    assert StationLedMeter.lit_led_count(9)==11
    assert StationLedMeter.lit_led_count(12)==12
    assert StationLedMeter.led_color(-3).name()=="#35d06f"
    assert StationLedMeter.led_color(0).name()=="#ffd43b"
    assert StationLedMeter.led_color(6).name()=="#ffd43b"
    assert StationLedMeter.led_color(9).name()=="#f04438"
    assert StationLedMeter.led_color(12).name()=="#f04438"

    main_meter = LevelMeter()
    main_meter.set_levels(-6.0, -9.0, -12.0, -15.0)
    assert main_meter.l == -90.0 and main_meter.il == -90.0, "Medidor principal não pode saltar diretamente."
    main_meter.advance()
    assert -90.0 < main_meter.l < -6.0 and -90.0 < main_meter.il < -12.0
    main_meter.advance()
    assert main_meter.l > -90.0

    station.set_levels(-3.0, 9.0)
    for _ in range(20):
        station.advance()
    assert abs(station.left - (-3.0)) < 0.1 and abs(station.right - 9.0) < 0.1
    station.set_levels(-90.0, -90.0)
    station.resize(600, 66)
    station.show()
    app.processEvents()
    assert len(station._led_positions)==12
    assert station._led_positions[-1] < station.width()-8, "LED +12 não pode ser cortado."
    assert station._vu_base is not None, "LEDs apagados devem estar desenhados ao abrir."
    station._build_vu_cache()
    assert station._vu_base is not None and len(station._led_positions) == 12
    print("OK: ataque/release interpolados, cache gráfico e VUs prontos para animação a 30 FPS.")


if __name__ == "__main__":
    main()
