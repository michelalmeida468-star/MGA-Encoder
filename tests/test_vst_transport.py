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


    def test_remove_keeps_item_when_host_does_not_confirm(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(path="plugin.vst3", hid=7, editor_open=False)]
        chain._request = lambda *_args, **_kwargs: {"ok": False, "error": "host ocupado"}
        with self.assertRaisesRegex(RuntimeError, "host ocupado"):
            chain.remove(0)
        self.assertEqual(len(chain.items), 1)
        self.assertEqual(chain.items[0]["hid"], 7)

    def test_remove_deletes_item_only_after_host_acknowledges(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(path="plugin.vst3", hid=7, editor_open=False)]
        chain._request = lambda *_args, **_kwargs: {"ok": True}
        chain._stop_host = lambda: None
        self.assertTrue(chain.remove(0))
        self.assertEqual(chain.items, [])

    def test_remove_refuses_plugin_with_open_editor(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(path="plugin.vst3", hid=7, editor_open=True)]
        with self.assertRaisesRegex(RuntimeError, "Feche a janela"):
            chain.remove(0)
        self.assertEqual(len(chain.items), 1)


    def test_repeated_timeouts_enter_temporary_safe_bypass(self):
        chain = vstchain.VstChain()
        chain._alive = True
        chain.items = [dict(enabled=True, hid=1, error=None)]
        chain._send = lambda typ, payload: None
        old_timeout = vstchain.PROCESS_TIMEOUT
        vstchain.PROCESS_TIMEOUT = 0.001
        try:
            source = np.zeros((32, 2), dtype=np.float32)
            for _ in range(5):
                output = chain.process(source)
                np.testing.assert_array_equal(output, source)
        finally:
            vstchain.PROCESS_TIMEOUT = old_timeout
        self.assertEqual(chain.process_timeouts, 5)
        self.assertGreater(chain._bypass_until, __import__("time").time())
        self.assertFalse(chain.active())
        self.assertFalse(chain._alive)

if __name__ == "__main__":
    unittest.main()
