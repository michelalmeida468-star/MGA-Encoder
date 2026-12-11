import threading
import time
import unittest

from engine import Destination


class _OldChain:
    def __init__(self):
        self.closed = False

    def to_config(self, refresh=False):
        return [{"path": "old.vst3", "enabled": True, "state": None}]

    def close(self):
        self.closed = True


class StationVstLifecycleTests(unittest.TestCase):
    def test_replaced_chain_is_not_closed_while_audio_holds_chain_lock(self):
        destination = Destination.__new__(Destination)
        destination._station_vst_lock = threading.RLock()
        destination.station_vst = _OldChain()
        destination.log = lambda _message: None
        old = destination.station_vst

        entered = threading.Event()
        release = threading.Event()

        def simulate_audio_block():
            with destination._station_vst_lock:
                entered.set()
                release.wait(2)

        audio = threading.Thread(target=simulate_audio_block)
        audio.start()
        self.assertTrue(entered.wait(1))

        configured = threading.Event()

        def remove_chain():
            destination._configure_station_vst({"station_vst_plugins": []})
            configured.set()

        update = threading.Thread(target=remove_chain)
        update.start()
        time.sleep(0.05)
        self.assertFalse(old.closed, "a cadeia ainda está sendo usada pelo bloco de áudio")
        self.assertFalse(configured.is_set())

        release.set()
        audio.join(1)
        update.join(2)

        self.assertTrue(configured.is_set())
        self.assertIsNone(destination.station_vst)
        self.assertTrue(old.closed)


if __name__ == "__main__":
    unittest.main()
