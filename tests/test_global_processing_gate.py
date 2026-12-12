import unittest
from types import SimpleNamespace

from engine import Engine


class GlobalProcessingGateTests(unittest.TestCase):
    def _engine_stub(self, visible, editor_open, streaming=False):
        # streaming fica presente de propósito: não deve forçar a cadeia global.
        return SimpleNamespace(
            process_when_idle=visible,
            chain=SimpleNamespace(editor_open=editor_open),
            streaming=streaming,
        )

    def test_visible_interface_processes_global_chain_without_transmission(self):
        engine = self._engine_stub(visible=True, editor_open=False, streaming=False)
        self.assertTrue(Engine._should_process_global(engine))

    def test_hidden_interface_skips_global_chain_during_transmission(self):
        engine = self._engine_stub(visible=False, editor_open=False, streaming=True)
        self.assertFalse(Engine._should_process_global(engine))

    def test_open_global_plugin_editor_keeps_chain_running_when_hidden(self):
        engine = self._engine_stub(visible=False, editor_open=True, streaming=True)
        self.assertTrue(Engine._should_process_global(engine))

    def test_vst_chain_editor_open_method_is_called(self):
        engine = SimpleNamespace(
            process_when_idle=False,
            chain=SimpleNamespace(editor_open=lambda: False),
        )
        self.assertFalse(Engine._should_process_global(engine))
        engine.chain.editor_open = lambda: True
        self.assertTrue(Engine._should_process_global(engine))

    def test_hidden_interface_without_editor_skips_global_chain_when_idle(self):
        engine = self._engine_stub(visible=False, editor_open=False, streaming=False)
        self.assertFalse(Engine._should_process_global(engine))

    def test_station_audio_dispatch_is_independent_of_global_processing_gate(self):
        calls = []
        engine = SimpleNamespace(
            process_when_idle=False,
            chain=SimpleNamespace(editor_open=False),
            _write_all=lambda block: calls.append(block),
        )
        block = object()
        self.assertFalse(Engine._should_process_global(engine))
        Engine._dispatch_station_audio(engine, block, streaming=True)
        self.assertEqual(calls, [block])

    def test_station_audio_is_not_dispatched_when_not_streaming(self):
        calls = []
        engine = SimpleNamespace(_write_all=lambda block: calls.append(block))
        Engine._dispatch_station_audio(engine, object(), streaming=False)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
