"""Nivelamento automático de loudness: convergência ao alvo, limites, silêncio e integração na estação."""
import os
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import engine  # noqa: E402

DT = 1024 / 48000.0


def simulate(input_lufs, target=-16.0, seconds=90, silence=None):
    """Malha fechada: o 'medidor' é a média de 3 s (short-term) da entrada + ganho aplicado."""
    lev = engine.LoudnessLeveler()
    window = deque([input_lufs] * 141, maxlen=141)
    trace = []
    for i in range(int(seconds / DT)):
        level_in = input_lufs if not (silence and silence[0] <= i * DT < silence[1]) else -80.0
        out_level = level_in + lev.gain_db
        window.append(out_level)
        energy = sum(10 ** (v / 10) for v in window) / len(window)
        measured = 10 * np.log10(energy)
        lev.update(measured, target, DT, gate_lufs=out_level)
        trace.append((measured, lev.gain_db))
    return lev, trace


class LevelerTests(unittest.TestCase):
    def test_quiet_and_loud_inputs_converge_to_target_without_oscillating(self):
        for input_lufs in (-24.0, -20.0, -9.0):
            lev, trace = simulate(input_lufs)
            tail = np.array([m for m, _ in trace[-int(20 / DT):]])
            self.assertLess(abs(tail.mean() - (-16.0)), 0.3, input_lufs)
            self.assertLess(tail.std(), 0.1, f"oscilando com entrada {input_lufs}")
            self.assertAlmostEqual(lev.gain_db, -16.0 - input_lufs, delta=0.3)

    def test_no_overshoot_when_boosting(self):
        _, trace = simulate(-22.0)
        self.assertLess(max(m for m, _ in trace), -16.0 + 0.8)       # nunca passa do alvo de forma audível

    def test_gain_is_clamped(self):
        lev, _ = simulate(-50.0)                                       # abaixo do gate: não faz nada
        self.assertEqual(lev.gain_db, 0.0)
        lev, _ = simulate(-34.0)
        self.assertEqual(lev.gain_db, engine.LoudnessLeveler.MAX_BOOST_DB)
        lev, _ = simulate(+6.0)
        self.assertEqual(lev.gain_db, -engine.LoudnessLeveler.MAX_CUT_DB)

    def test_silence_freezes_the_gain(self):
        lev, trace = simulate(-22.0, seconds=60, silence=(40, 50))
        before = trace[int(39.5 / DT)][1]
        during = trace[int(49.5 / DT)][1]
        self.assertAlmostEqual(before, during, delta=0.05)             # não sobe durante a pausa

    def test_reduction_is_faster_than_boost(self):
        up = engine.LoudnessLeveler()
        down = engine.LoudnessLeveler()
        for _ in range(int(2 / DT)):
            up.update(-30.0, -16.0, DT)
            down.update(5.0, -16.0, DT)
        self.assertAlmostEqual(up.gain_db, 2.0, delta=0.1)             # 1 dB/s
        self.assertAlmostEqual(down.gain_db, -6.0, delta=0.1)          # 3 dB/s


class StationIntegrationTests(unittest.TestCase):
    def test_station_reaches_the_target_loudness(self):
        from settings import new_destination
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            os.environ["APPDATA"] = tmp
            e = engine.Engine("ffmpeg", event_log=os.path.join(tmp, "e.log"))
            e.lufs_target = -16.0
            cfg = new_destination()
            cfg["auto_loudness"] = True
            d = engine.Destination(e, cfg)
            rng = np.random.default_rng(1)
            for i in range(int(60 * 48000 / 1024)):                    # 60 s de ruído baixo (~-30 LUFS)
                block = (rng.standard_normal((1024, 2)) * 0.025).astype(np.float32)
                d.process_station_audio(block)
            self.assertGreater(d.auto_level_db, 8.0)
            self.assertAlmostEqual(d.lufs_short_term, -16.0, delta=1.0)
            d.cfg["auto_loudness"] = False                             # desligar volta ao ganho normal
            d.process_station_audio((rng.standard_normal((1024, 2)) * 0.025).astype(np.float32))
            self.assertEqual(d.auto_level_db, 0.0)


if __name__ == "__main__":
    unittest.main()
