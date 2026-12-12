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

    def test_hidden_interface_without_editor_skips_global_chain_when_idle(self):
        engine = self._engine_stub(visible=False, editor_open=False, streaming=False)
        self.assertFalse(Engine._should_process_global(engine))


if __name__ == "__main__":
    unittest.main()
