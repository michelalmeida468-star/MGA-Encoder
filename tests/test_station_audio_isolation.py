import threading
import time
import unittest

import numpy as np

from dsp import StageProfiler
from engine import Destination, Engine, SHARED_AUDIO_QUEUE_BLOCKS


class StationAudioIsolationTests(unittest.TestCase):
    def _station(self, station_id, delay=0.0):
        station = Destination.__new__(Destination)
        station.id = station_id
        station.running = True
        station.cfg = {"audio_source_mode": "shared"}
        station.performance_profiler = StageProfiler()
        station._shared_audio_q = None
        station._shared_audio_stop = None
        station._shared_audio_thread = None
        station._shared_audio_drops = 0
        station._shared_audio_queue_peak = 0
        station._shared_audio_last_drop_log = 0.0
        station.logs = []
        station.outputs = []
        station.log = station.logs.append
        station.write = station.outputs.append
        station.processed = threading.Event()

        def process(block, already_processed=False):
            if delay:
                time.sleep(delay)
            station.processed.set()
            return block

        station.process_station_audio = process
        station._start_shared_audio_worker()
        return station

    def test_slow_station_does_not_block_distribution_to_other_stations(self):
        slow = self._station("slow", delay=0.25)
        fast = self._station("fast")
        engine = Engine.__new__(Engine)
        engine.dests = {"slow": slow, "fast": fast}
        block = np.ones((480, 2), dtype=np.float32) * 0.1

        started = time.perf_counter()
        Engine._write_all(engine, block)
        elapsed = time.perf_counter() - started

        try:
            self.assertLess(elapsed, 0.05)
            self.assertTrue(fast.processed.wait(0.5))
            self.assertTrue(slow.processed.wait(0.5))
        finally:
            slow._stop_shared_audio_worker()
            fast._stop_shared_audio_worker()

    def test_shared_station_queue_is_bounded_and_drops_old_audio(self):
        station = self._station("bounded", delay=0.2)
        block = np.ones((480, 2), dtype=np.float32) * 0.1
        try:
            for _ in range(12):
                station.enqueue_shared_audio(block)
            self.assertLessEqual(station._shared_audio_q.qsize(), SHARED_AUDIO_QUEUE_BLOCKS)
            self.assertEqual(station._shared_audio_q.maxsize, SHARED_AUDIO_QUEUE_BLOCKS)
            self.assertLessEqual(station._shared_audio_queue_peak, SHARED_AUDIO_QUEUE_BLOCKS)
            self.assertGreater(station._shared_audio_drops, 0)
        finally:
            station._stop_shared_audio_worker()



    def test_station_uses_vst_only_and_keeps_output_safety_stage(self):
        class Profiler:
            def record_ns(self, *_args):
                pass

        class InternalProcessor:
            last_gain_reduction_db = 0.0

            def process(self, *_args, **_kwargs):
                raise AssertionError("DSP interno não deve ser executado")

            def apply_output_gain(self, block):
                return block * 0.5

            def apply_limiter(self, block):
                return np.clip(block, -0.8, 0.8)

        class Vst:
            def __init__(self):
                self.calls = 0

            def active(self):
                return True

            def process(self, block, _sr):
                self.calls += 1
                return block * 2.0

        station = Destination.__new__(Destination)
        station.performance_profiler = Profiler()
        station.station_processor = InternalProcessor()
        station.station_vst = Vst()
        station._station_vst_lock = threading.RLock()
        station.processing_bypass = False
        station.last_gain_reduction_db = 0.0
        station.input_level_dbfs = [-90.0, -90.0]
        station.input_clip_samples = 0
        station.output_clip_samples = 0
        station.silence_since = None
        station.silence_active = False
        station.last_audio_health = "Sem medição"
        station._last_health_event = 0.0

        source = np.full((480, 2), 0.25, dtype=np.float32)
        output = station.process_station_audio(source)

        self.assertEqual(station.station_vst.calls, 1)
        np.testing.assert_allclose(output, 0.25, atol=1e-6)

    def test_station_bypass_skips_vst_but_keeps_output_safety_stage(self):
        class Profiler:
            def record_ns(self, *_args):
                pass

        class InternalProcessor:
            last_gain_reduction_db = 0.0

            def process(self, *_args, **_kwargs):
                raise AssertionError("DSP interno não deve ser executado")

            def apply_output_gain(self, block):
                return block * 2.0

            def apply_limiter(self, block):
                return np.clip(block, -0.8, 0.8)

        class Vst:
            def active(self):
                return True

            def process(self, *_args, **_kwargs):
                raise AssertionError("VST não deve rodar em bypass")

        station = Destination.__new__(Destination)
        station.performance_profiler = Profiler()
        station.station_processor = InternalProcessor()
        station.station_vst = Vst()
        station._station_vst_lock = threading.RLock()
        station.processing_bypass = True
        station.last_gain_reduction_db = 0.0
        station.input_level_dbfs = [-90.0, -90.0]
        station.input_clip_samples = 0
        station.output_clip_samples = 0
        station.silence_since = None
        station.silence_active = False
        station.last_audio_health = "Sem medição"
        station._last_health_event = 0.0

        source = np.full((480, 2), 0.6, dtype=np.float32)
        output = station.process_station_audio(source)

        np.testing.assert_allclose(output, 0.8, atol=1e-6)

if __name__ == "__main__":
    unittest.main()
