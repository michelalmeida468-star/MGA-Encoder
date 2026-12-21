"""Medidor Pico/TP/VU, alvo de LUFS e TLS da estação, com a janela real (sem hardware de áudio)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_home = tempfile.TemporaryDirectory(prefix="mga-ui-")
os.environ["APPDATA"] = _home.name
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication  # noqa: E402

import themes  # noqa: E402
from app_gui import DestDialog, MainWindow  # noqa: E402
from engine import Engine  # noqa: E402
from settings import Settings, data_dir, new_destination  # noqa: E402


class UiFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.settings = Settings(Path(_home.name) / "config.json")
        themes.apply_theme(cls.app, cls.settings.data.get("theme"))
        cls.engine = Engine("ffmpeg", event_log=data_dir() / "ui-eventos.log")
        cls.window = MainWindow(cls.settings, cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.window.close()

    def test_meter_mode_reaches_engine_and_config(self):
        w = self.window
        for key in ("truepeak", "rms", "peak"):
            w.cb_meter_mode.setCurrentIndex(w.cb_meter_mode.findData(key))
            self.assertEqual(self.engine.meter_mode, key)
            self.assertEqual(w.cfg["meter_mode"], key)
        w.sp_lufs_target.setValue(-14.0)
        self.assertEqual(w.cfg["lufs_target"], -14.0)
        w.read_ui()
        self.assertEqual(w.cfg["lufs_target"], -14.0)

    def test_meter_controls_are_on_the_visible_options_page(self):
        w = self.window
        w.open_page("opts")
        self.app.processEvents()
        self.assertTrue(w._pages["opts"].isVisible())
        self.assertTrue(w.cb_meter_mode.isVisible() and w.sp_lufs_target.isVisible())   # não ficam no painel oculto
        w._pages["opts"].grab().save(os.path.join(_home.name, "opts.png"))

    def test_lufs_target_presets_and_engine_sync(self):
        w = self.window
        w.cb_lufs_preset.setCurrentIndex(w.cb_lufs_preset.findData(-18.0))
        w.cb_lufs_preset.activated.emit(w.cb_lufs_preset.currentIndex())
        self.assertEqual(w.sp_lufs_target.value(), -18.0)
        self.assertEqual(self.engine.lufs_target, -18.0)
        w.sp_lufs_target.setValue(-15.5)                                # valor livre: preset vira "Personalizado"
        self.assertEqual(w.cb_lufs_preset.currentText(), "Personalizado")
        self.assertEqual(self.engine.lufs_target, -15.5)
        w.sp_lufs_target.setValue(-16.0)
        self.assertEqual(w.cb_lufs_preset.currentData(), -16.0)

    def test_station_dialog_saves_auto_loudness(self):
        cfg = new_destination()
        dlg = DestDialog(cfg, engine=None)
        self.assertFalse(dlg.result_cfg()["auto_loudness"])
        dlg.chk_auto_loudness.setChecked(True)
        self.assertTrue(dlg.result_cfg()["auto_loudness"])
        dlg.close()

    def test_station_dialog_saves_tls_only_for_icecast(self):
        cfg = new_destination()
        cfg.update(server_type="icecast", tls=True, host="radio.exemplo", port=8443)
        dlg = DestDialog(cfg, engine=None)
        dlg.show()
        self.assertTrue(dlg.chk_tls.isChecked())
        self.assertTrue(dlg.result_cfg()["tls"])
        dlg.cb_type.setCurrentIndex(dlg.cb_type.findData("shoutcast1"))
        self.assertFalse(dlg.result_cfg()["tls"])               # Shoutcast não tem TLS na fonte
        dlg.close()


if __name__ == "__main__":
    unittest.main()
