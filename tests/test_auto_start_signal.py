"""Testes do início automático por sinal de áudio."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import engine as engine_module


class AutoStartSignalTests(unittest.TestCase):
    def setUp(self):
        self.engine = engine_module.Engine("ffmpeg")
        self.engine.auto_cfg = {"enabled": True, "threshold": -45.0, "hold": 0.5}

    def tearDown(self):
        self.engine.close()

    def test_signal_triggers_even_when_another_station_is_live(self):
        live_station = SimpleNamespace(running=True)
        self.engine.dests["live"] = live_station

        with patch.object(engine_module.time, "time", side_effect=[100.0, 100.6]):
            self.engine._auto_logic(-20.0)
            self.engine._auto_logic(-20.0)

        self.assertTrue(self.engine.auto_start_request)
        self.assertTrue(live_station.running, "A detecção não pode parar a estação que já está no ar.")

    def test_signal_below_threshold_does_not_trigger(self):
        with patch.object(engine_module.time, "time", side_effect=[100.0, 100.6]):
            self.engine._auto_logic(-60.0)
            self.engine._auto_logic(-60.0)

        self.assertFalse(self.engine.auto_start_request)

    def test_detector_rearms_after_one_second_of_silence(self):
        with patch.object(engine_module.time, "time",
                          side_effect=[100.0, 100.6, 101.0, 102.1, 103.0, 103.6]):
            self.engine._auto_logic(-20.0)
            self.engine._auto_logic(-20.0)
            self.assertTrue(self.engine.auto_start_request)
            self.engine.auto_start_request = False
            self.engine._auto_logic(-90.0)
            self.engine._auto_logic(-90.0)
            self.assertTrue(self.engine.armed)
            self.engine._auto_logic(-20.0)
            self.engine._auto_logic(-20.0)

        self.assertTrue(self.engine.auto_start_request)


if __name__ == "__main__":
    unittest.main()
