"""Regressões para medição dBFS, atualização dos VUs e encaixe dos faders."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from PySide6.QtWidgets import QApplication

from engine import Destination, Engine, ENCODED_QUEUE_CHUNKS, SHARED_AUDIO_QUEUE_BLOCKS
from dsp import StageProfiler
from widgets import Fader, LevelMeter, StationLedMeter


_APP = QApplication.instance() or QApplication([])


class _Profiler:
    def record_ns(self, *_args):
        pass


class _StationProcessor:
    last_gain_reduction_db = 0.0

    def apply_output_gain(self, audio):
        return audio

    def apply_limiter(self, audio):
        return audio


class _GainVST:
    def active(self):
        return True

    def process(self, audio, _sample_rate):
        return audio * 2.0


class MeterCalibrationTests(unittest.TestCase):
    def test_stereo_peak_dbfs_is_calibrated_per_channel(self):
        audio = np.column_stack((
            np.full(256, 0.5, dtype=np.float32),
            np.full(256, 0.25, dtype=np.float32),
        ))
        left, right = Engine._peaks(audio)
        self.assertAlmostEqual(left, -6.0206, places=3)
        self.assertAlmostEqual(right, -12.0412, places=3)

    def test_station_output_meter_tracks_signal_after_vst_and_limiter(self):
        destination = Destination.__new__(Destination)
        destination.processing_bypass = False
        destination.station_vst = _GainVST()
        destination._station_vst_lock = threading.RLock()
        destination.station_processor = _StationProcessor()
        destination.performance_profiler = _Profiler()
        destination.input_level_dbfs = [-90.0, -90.0]
        destination.level_dbfs = [-90.0, -90.0]
        destination.level_rms_dbfs = [-90.0, -90.0]
        destination.input_clip_samples = 0
        destination.output_clip_samples = 0
        destination.silence_since = None
        destination.silence_active = False
        destination.last_audio_health = "Sem medição"
        destination.last_gain_reduction_db = 0.0

        audio = np.full((256, 2), 0.1, dtype=np.float32)
        destination.process_station_audio(audio)

        self.assertAlmostEqual(destination.input_level_dbfs[0], -20.0, places=3)
        self.assertAlmostEqual(destination.level_dbfs[0], -13.9794, places=3)
        self.assertGreater(destination.level_dbfs[0], destination.input_level_dbfs[0])

    def test_main_meter_keeps_input_and_output_measurements_separate(self):
        meter = LevelMeter()
        meter.set_levels(-8.0, -9.0, -24.0, -25.0)
        self.assertEqual(meter._target_levels, [-24.0, -25.0, -8.0, -9.0])
        self.assertEqual(meter._smooth_timer.interval(), 20)

    def test_unchanged_levels_do_not_wake_meter_animation_timers(self):
        meter = LevelMeter()
        meter.il = meter.ir = meter.l = meter.r = -18.0
        meter.set_levels(-18.0, -18.0, -18.0, -18.0)
        self.assertFalse(meter._smooth_timer.isActive())

        station_meter = StationLedMeter()
        station_meter.left = station_meter.right = -18.0
        station_meter.set_levels(-18.0, -18.0)
        self.assertFalse(station_meter._smooth_timer.isActive())

    def test_memory_optimizations_keep_audio_jitter_headroom_and_bound_diagnostics(self):
        profiler = StageProfiler()
        self.assertEqual(profiler._max_samples, 2048)
        for value in range(4096):
            profiler.record_ns("audio", value)
        self.assertEqual(len(profiler._samples["audio"]), 2048)
        self.assertEqual(SHARED_AUDIO_QUEUE_BLOCKS, 8)  # mantém 80 ms de tolerância de áudio
        self.assertEqual(ENCODED_QUEUE_CHUNKS, 128)  # fila codificada limitada a 512 KiB/estação

    def test_fader_snaps_to_integer_db_and_leaves_fractional_values_available(self):
        fader = Fader(compact=True)
        fader.setValue(1.1, emit=False)
        self.assertEqual(fader.value(), 1.1)  # Restaurar configurações não deve arredondar o ganho.
        fader.setValue(1.12, emit=True)
        self.assertEqual(fader.value(), 1.0)
        self.assertTrue(fader._snap_flash_active)

        fader.setValue(1.24, emit=True)
        self.assertEqual(fader.value(), 1.2)

        fader.setValue(-2.11, emit=True)
        self.assertEqual(fader.value(), -2.0)
        self.assertTrue(fader._snap_flash_active)


if __name__ == "__main__":
    unittest.main()
