"""Processo auxiliar de plugins: recuperação automática e mensagens de erro com o motivo real."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import vstchain  # noqa: E402


class HostRecoveryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self._tmp.name
        self._old_cmd = vstchain.VstChain.host_cmd
        vstchain.VstChain.host_cmd = [sys.executable, str(ROOT / "main.py")]

    def tearDown(self):
        vstchain.VstChain.host_cmd = self._old_cmd
        if self._old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old
        self._tmp.cleanup()

    def test_dead_host_is_restarted_when_the_user_opens_a_plugin(self):
        chain = vstchain.VstChain()
        chain.add("builtin:6")
        chain._proc.kill()                                           # simula a queda do auxiliar
        deadline = time.time() + 5
        while chain._alive and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(chain._alive)
        with self.assertRaises(RuntimeError) as cm:
            chain.show_editor(0)                                     # o plugin de teste não tem janela
        self.assertIn("não tem janela", str(cm.exception))          # chegou até o plugin: o auxiliar voltou
        self.assertTrue(chain._alive)
        chain._stop_host()

    def test_startup_failure_reports_exit_code_and_log_quickly(self):
        vstchain.VstChain.host_cmd = [sys.executable, "-c", "import sys; print('boom: DLL ausente'); sys.exit(3)"]
        chain = vstchain.VstChain()
        t = time.time()
        with self.assertRaises(RuntimeError) as cm:
            chain.add("builtin:6")
        self.assertLess(time.time() - t, 10)                         # antes esperava 25 s
        msg = str(cm.exception)
        self.assertIn("código 3", msg)
        self.assertIn("boom: DLL ausente", msg)                      # trecho do vst_host.log

    def test_inactive_message_includes_last_exit_reason(self):
        chain = vstchain.VstChain()
        chain.last_exit = "código 1: conexão encerrada"
        with self.assertRaises(RuntimeError) as cm:
            chain._request({"cmd": "ping"})
        self.assertIn("código 1: conexão encerrada", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
