import unittest

import numpy as np

from dsp import Processor, StageProfiler


class TestAudioStageInstrumentation(unittest.TestCase):
    def test_profiler_keeps_bounded_samples_and_reports_percentiles(self):
        profiler = StageProfiler(max_samples=3)
        for value in (1_000_000, 2_000_000, 3_000_000, 4_000_000):
            profiler.record_ns("stage", value)

        result = profiler.snapshot()["stage"]
        self.assertEqual(result["count"], 4)
        self.assertEqual(result["sample_count"], 3)
        self.assertEqual(result["sample_window"], 3)
        self.assertEqual(result["max_ms"], 4.0)
        self.assertGreaterEqual(result["p95_ms"], result["p50_ms"])

    def test_instrumentation_does_not_change_dsp_samples(self):
        measured = Processor(None, None)
        control = Processor(None, None)
        measured.performance_profiler = StageProfiler()
        measured.set_preset("MGA | Equilíbrio")
        control.set_preset("MGA | Equilíbrio")

        index = np.arange(480, dtype=np.float32)
        left = (0.2 * np.sin(2 * np.pi * 997 * index / 48000)).astype(np.float32)
        right = (0.15 * np.sin(2 * np.pi * 431 * index / 48000)).astype(np.float32)
        block = np.column_stack((left, right))

        for _ in range(12):
            measured_out = measured.process(block.copy(), 48000)
            control_out = control.process(block.copy(), 48000)
            np.testing.assert_array_equal(measured_out, control_out)
            measured_limited = measured.apply_limiter(measured_out)
            control_limited = control.apply_limiter(control_out)
            np.testing.assert_array_equal(measured_limited, control_limited)

        timings = measured.performance_profiler.snapshot()
        self.assertEqual(timings["dynamics"]["count"], 12)
        self.assertEqual(timings["limiter"]["count"], 12)
        self.assertGreaterEqual(timings["dynamics"]["total_ms"], 0.0)
        self.assertGreaterEqual(timings["limiter"]["total_ms"], 0.0)


if __name__ == "__main__":
    unittest.main()
