import threading
import unittest

from engine import Destination
from vstchain import VstChain


class _Processor:
    def __init__(self, active=False):
        self._active = active
        self.bypass_values = []
        self.presets = []
        self.output_gains = []

    def active(self):
        return self._active

    def set_preset(self, name):
        self.presets.append(name)

    def set_bypass(self, enabled):
        self.bypass_values.append(bool(enabled))

    def set_output_gain_db(self, value):
        self.output_gains.append(float(value))


def _chain(kind, enabled=True, loaded=True, error=None):
    chain = VstChain()
    chain.master = True
    chain._alive = True
    chain._bypass_until = 0.0
    chain.items = [{
        "kind": kind,
        "enabled": enabled,
        "hid": 7 if loaded else None,
        "error": error,
    }]
    return chain


class StationProcessingStatusTests(unittest.TestCase):
    def _destination(self, processor_active=False, vst=None):
        destination = Destination.__new__(Destination)
        destination.station_processor = _Processor(processor_active)
        destination.station_vst = vst
        destination._station_vst_lock = threading.RLock()
        return destination

    def test_vst2_enabled_and_loaded_is_active(self):
        chain = _chain("VST2")
        self.assertTrue(self._destination(vst=chain).processing_active())

    def test_vst3_enabled_and_loaded_is_active(self):
        chain = _chain("VST3")
        self.assertTrue(self._destination(vst=chain).processing_active())

    def test_disabled_unloaded_or_faulted_plugin_is_inactive(self):
        for chain in (
            _chain("VST2", enabled=False),
            _chain("VST3", loaded=False),
            _chain("VST2", error="plugin fault"),
        ):
            with self.subTest(chain=chain.items[0]):
                self.assertFalse(self._destination(vst=chain).processing_active())

    def test_bypass_button_state_disables_plugin_processing_without_removing_plugin(self):
        for kind in ("VST2", "VST3"):
            with self.subTest(kind=kind):
                chain = _chain(kind)
                chain.set_enabled(0, False)
                self.assertFalse(chain.active())
                self.assertEqual(len(chain.items), 1)
                self.assertEqual(chain.items[0]["kind"], kind)
                chain.set_enabled(0, True)
                self.assertTrue(chain.active())

    def test_station_wide_bypass_disables_internal_and_vst_processing(self):
        for kind in ("VST2", "VST3"):
            with self.subTest(kind=kind):
                destination = self._destination(processor_active=True, vst=_chain(kind))
                destination.processing_bypass = False
                self.assertTrue(destination.processing_active())
                destination.set_processing_bypass(True)
                self.assertFalse(destination.processing_active())
                self.assertTrue(destination.station_vst.items[0]["enabled"])
                destination.set_processing_bypass(False)
                self.assertTrue(destination.processing_active())

    def test_station_internal_dsp_is_always_neutral(self):
        destination = Destination.__new__(Destination)
        destination.station_processor = _Processor()
        destination.eng = type("EngineStub", (), {"proc": type("GlobalProcessor", (), {"bypass": True})()})()
        destination.cfg = {"station_dsp_enabled": True, "station_dsp_preset": "MGA | Presença", "output_gain_db": 0.0}
        destination.log = lambda message: None
        destination._configure_station_dsp(destination.cfg)
        from dsp import NEUTRO
        self.assertEqual(destination.station_processor.presets, [NEUTRO])
        self.assertEqual(destination.station_processor.bypass_values, [False])

    def test_processing_status_never_waits_for_audio_lock(self):
        class BusyLock:
            def acquire(self, blocking=True):
                self.blocking = blocking
                return False
            def release(self):
                raise AssertionError("lock não deveria ser adquirido")

        destination = self._destination(processor_active=True, vst=_chain("VST3"))
        destination._last_processing_active = True
        destination._station_vst_lock = BusyLock()
        self.assertTrue(destination.processing_active())
        self.assertFalse(destination._station_vst_lock.blocking)

    def test_processing_status_cache_respects_station_bypass(self):
        destination = self._destination(processor_active=True, vst=_chain("VST2"))
        destination.processing_bypass = True
        destination._last_processing_active = True
        self.assertFalse(destination.processing_active())
        self.assertFalse(destination._last_processing_active)

    def test_only_vst_plugins_count_as_active_processing(self):
        self.assertFalse(self._destination(processor_active=True).processing_active())
        self.assertTrue(self._destination(processor_active=True, vst=_chain("VST3")).processing_active())
        self.assertFalse(self._destination().processing_active())


if __name__ == "__main__":
    unittest.main()
