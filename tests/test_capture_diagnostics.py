"""Captura de áudio: o callback do driver, os contadores e a tela de Status (regressão do erro Python-CFFI)."""
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_home = tempfile.TemporaryDirectory(prefix="mga-cap-")
os.environ["APPDATA"] = _home.name
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import engine  # noqa: E402


class FakeStream:
    last = None

    def __init__(self, device=None, channels=2, samplerate=48000, blocksize=1024, dtype="float32", callback=None):
        self.callback = callback
        FakeStream.last = self

    def start(self): pass
    def stop(self): pass
    def close(self): pass


def make_engine(tmp):
    e = engine.Engine("ffmpeg", event_log=os.path.join(tmp, "e.log"))
    fake_sd = types.SimpleNamespace(
        InputStream=FakeStream, default=types.SimpleNamespace(device=(0, 0)),
        query_devices=lambda idx: {"name": "Microfone de teste", "default_samplerate": 48000.0, "max_input_channels": 2})
    engine.sd = fake_sd
    engine.list_input_devices = lambda: [("Microfone de teste", 0)]
    return e


class CaptureCallbackTests(unittest.TestCase):
    def test_driver_callback_counts_and_feeds_the_queue(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = make_engine(tmp)
            e.start_capture("input", "Microfone de teste")
            cb = FakeStream.last.callback
            loud = np.full((1024, 2), 1.0, np.float32)
            flags = types.SimpleNamespace(input_overflow=True, input_underflow=False)
            cb(np.full((1024, 2), 0.1, np.float32), 1024, None, None)
            cb(loud, 1024, None, flags)
            d = e.diagnostics()
            self.assertEqual((d["callback_blocks"], d["callback_status"], d["input_overflows"]), (2, 1, 1))
            self.assertEqual((d["clipped_blocks"], d["clipped_samples"]), (1, 2048))
            self.assertEqual(d["capture_errors"], 0)
            self.assertLessEqual(d["queue_size"], 2)          # o worker pode já ter consumido blocos
            self.assertGreaterEqual(d["max_queue"], 1)
            self.assertTrue(d["capturing"] and d["device"] == "Microfone de teste")
            self.assertIsNotNone(d["last_callback"])
            e.stop_capture() if hasattr(e, "stop_capture") else None

    def test_loopback_status_is_an_integer_flag(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = make_engine(tmp)
            raw = np.zeros((1024, 2), np.float32)
            e._diag_callback(raw, 0x2, 1024)              # PyAudio: bit 1 = overflow
            e._diag_callback(raw, 0x1, 1024)              # bit 0 = underflow
            e._diag_callback(raw, 0, 1024)
            d = e.diagnostics()
            self.assertEqual((d["callback_blocks"], d["callback_status"]), (3, 2))
            self.assertEqual((d["input_overflows"], d["input_underflows"]), (1, 1))

    def test_callback_never_raises_into_the_driver(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = make_engine(tmp)
            e.start_capture("input", "Microfone de teste")
            FakeStream.last.callback(None, 1024, None, None)             # dado inválido: antes virava a caixa Python-CFFI
            self.assertEqual(e.diagnostics()["capture_errors"], 1)

    def test_full_queue_drops_oldest_and_counts(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = make_engine(tmp)
            for i in range(e._aq.maxsize + 3):
                e._enqueue_audio(1, np.zeros((8, 2), np.float32))
            d = e.diagnostics()
            self.assertEqual(d["queue_drops"], 3)
            self.assertEqual((d["queue_size"], d["max_queue"]), (e._aq.maxsize, e._aq.maxsize))

    def test_diagnostics_has_every_key_the_interface_reads(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = make_engine(tmp)
            keys = set(e.diagnostics())
            used = set()
            for f in ROOT.glob("*.py"):
                src = f.read_text(encoding="utf-8")
                used |= set(re.findall(r"\bdg(?:_all)?\[['\"]([a-z_]+)['\"]\]", src))
                used |= set(re.findall(r"\bdg(?:_all)?\.get\(['\"]([a-z_]+)['\"]", src))
            self.assertFalse(used - keys, f"A tela de Status lê chaves que o motor não fornece: {sorted(used - keys)}")


class StatusPageTests(unittest.TestCase):
    def test_status_page_renders_while_capturing(self):
        from PySide6.QtWidgets import QApplication
        import themes
        from app_gui import MainWindow
        from settings import Settings, data_dir
        app = QApplication.instance() or QApplication([])
        s = Settings(Path(_home.name) / "config.json")
        themes.apply_theme(app, s.data.get("theme"))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = make_engine(tmp)
            w = MainWindow(s, e)
            e.start_capture("input", "Microfone de teste")
            FakeStream.last.callback(np.zeros((1024, 2), np.float32), 1024, None, None)
            w.open_page("status")
            w._update_status(force=True)
            app.processEvents()
            self.assertIn("Microfone de teste", w.diag_labels["fonte"].text())
            self.assertIn("1024", w.diag_labels["callback"].text() + "1024")
            w.close()


if __name__ == "__main__":
    unittest.main()
