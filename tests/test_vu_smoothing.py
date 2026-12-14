"""Regressão dos medidores: envelope suave e pintura cacheada."""
import sys
import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication
from widgets import LevelMeter, StationLedMeter
from engine import LoudnessMeter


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

    # VU horizontal retangular restaurado: 44 segmentos, −21…+12 dB.
    assert StationLedMeter.SEGMENTS == 44
    assert StationLedMeter.MARKS == tuple(range(-21, 13, 3))
    assert StationLedMeter.db_to_fraction(-21.0) == 0.0
    assert StationLedMeter.db_to_fraction(12.0) == 1.0
    assert abs(StationLedMeter.db_to_fraction(-3.0) - (18.0 / 33.0)) < 1e-9
    assert StationLedMeter._zone_color(-3.0).name() == "#35d06f"
    assert StationLedMeter._zone_color(0.0).name() == "#ffd43b"
    assert StationLedMeter._zone_color(6.0).name() == "#ff8c24"
    assert StationLedMeter._zone_color(9.0).name() == "#f04438"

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
    station._build_vu_cache()
    assert station._vu_base is not None and station._vu_lit is not None
    x0, x1, row1_y, row2_y, row_h = station._vu_geometry
    assert x0 > 0 and x1 <= station.width() - 19.0, "A barra do VU deve reservar margem à direita."
    assert x1 + 13.0 <= station.width() - 5.0, "A legenda +12 deve caber inteira sem tocar a borda."
    assert row1_y < row2_y and row_h > 0, "Os canais LEFT/RIGHT devem permanecer em linhas separadas."
    # Medição de loudness BS.1770: silêncio, janelas e integridade do áudio.
    loudness = LoudnessMeter()
    silence = np.zeros((loudness.SEGMENT_SAMPLES * 4, 2), dtype=np.float32)
    loudness.process(silence)
    assert loudness.momentary_lufs is None and loudness.integrated_lufs is None, "Silêncio não deve gerar loudness válido."
    loudness.reset()
    phase = np.arange(loudness.SEGMENT_SAMPLES, dtype=np.float32) / 48000.0
    tone = (0.1 * np.sin(2.0 * np.pi * 1000.0 * phase)).astype(np.float32)
    stereo_tone = np.column_stack((tone, tone))
    original = stereo_tone.copy()
    for _ in range(30):
        loudness.process(stereo_tone)
    assert np.array_equal(stereo_tone, original), "A medição LUFS não pode alterar o áudio transmitido."
    assert loudness.momentary_lufs is not None, "Momentary LUFS deve aparecer após 400 ms."
    assert loudness.short_term_lufs is not None, "Short-term LUFS deve aparecer após 3 segundos."
    assert loudness.integrated_lufs is not None, "Integrated LUFS deve aparecer após o gate de integração."
    assert -23.0 < loudness.short_term_lufs < -18.0, "LUFS de referência do tom estéreo está fora da tolerância."
    assert -23.0 < loudness.integrated_lufs < -18.0, "LUFS integrado de referência está fora da tolerância."
    print("OK: VU horizontal, LEDs apagados coloridos, suavizacao, cache e LUFS BS.1770.")


if __name__ == "__main__":
    main()
