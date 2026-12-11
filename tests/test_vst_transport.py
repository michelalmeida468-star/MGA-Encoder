import unittest
import numpy as np

import vstchain


class VstTransportTests(unittest.TestCase):
    def test_process_uses_reply_for_the_same_audio_block(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(enabled=True, hid=1, error=None)]
        chain._send = lambda typ, payload: self._reply(chain, payload)

        source = np.full((256, 2), 0.1, dtype=np.float32)
        output = chain.process(source)

        np.testing.assert_allclose(output, source * 2.0)
        self.assertTrue(chain.last_process_ok)
        self.assertEqual(chain.processed_blocks, 1)

    @staticmethod
    def _reply(chain, payload):
        seq = int.from_bytes(payload[:4], "little")
        with chain._audio_pending_lock:
            slot = chain._audio_pending[seq]
        audio = np.frombuffer(payload[4:], dtype="<f4").copy() * 2.0
        slot[1] = audio.astype("<f4").tobytes()
        slot[0].set()

    def test_disabled_or_missing_plugin_is_not_reported_active(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(enabled=False, hid=1, error=None)]
        self.assertFalse(chain.active())

    def test_timeout_is_reported_instead_of_claiming_processing(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(enabled=True, hid=1, error=None)]
        chain._send = lambda typ, payload: None
        old_timeout = vstchain.PROCESS_TIMEOUT
        vstchain.PROCESS_TIMEOUT = 0.001
        try:
            source = np.zeros((32, 2), dtype=np.float32)
            output = chain.process(source)
        finally:
            vstchain.PROCESS_TIMEOUT = old_timeout
        np.testing.assert_array_equal(output, source)
        self.assertFalse(chain.last_process_ok)
        self.assertEqual(chain.process_timeouts, 1)


if __name__ == "__main__":
    unittest.main()
