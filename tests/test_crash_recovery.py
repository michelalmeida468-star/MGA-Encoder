"""Testes de persistência e retomada após encerramento abrupto do MGA Encoder."""
# Abrange persistência por eventos VST2 e retomada seletiva após reboot do Windows.
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app_gui import MainWindow
from settings import DEST_DEFAULTS, Settings
from vstchain import VstChain
from vst2host import Vst2Plugin, audioMasterAutomate, audioMasterUpdateDisplay


class CrashRecoveryTests(unittest.TestCase):
    def _make_settings(self, path):
        settings = Settings(path)
        destinations = []
        for index in range(8):
            station = copy.deepcopy(DEST_DEFAULTS)
            station.update({
                "id": f"station-{index + 1}",
                "name": f"Estação {index + 1}",
                "host": "127.0.0.1",
                "port": 8000 + index,
                "station_vst_plugins": [{
                    "path": "C:/MGA/plugins/MGA Processador.dll",
                    "enabled": index != 3,
                    "state": f"estado-serializado-{index + 1}",
                }],
            })
            destinations.append(station)

        settings.data.update({
            "destinations": destinations,
            "theme": "MGA Studio",
            "input_source": "input",
            "input_device": "Dispositivo de teste",
            "input_gain_db": -3.5,
            "vst_enabled": True,
            "vst_plugins": [{
                "path": "C:/MGA/plugins/MGA Processador.dll",
                "enabled": True,
                "state": "estado-global-serializado",
            }],
            "resume_on_launch": True,
            "resume_destination_ids": ["station-1", "station-3", "station-6", "station-8"],
        })
        settings.profiles = {"Perfil de teste": copy.deepcopy(settings.data)}
        settings.active_profile = "Perfil de teste"
        self.assertTrue(settings.save(), settings.last_error)
        return settings

    def test_all_settings_stations_profiles_and_vst_states_survive_abrupt_process_exit(self):
        with tempfile.TemporaryDirectory(prefix="mga-crash-recovery-") as folder:
            path = Path(folder) / "config.json"
            expected = self._make_settings(path).data

            # O filho encerra sem executar finally, close ou rotina de limpeza.
            child = (
                "import os, sys; from settings import Settings; "
                "s=Settings(sys.argv[1]); "
                "assert len(s.data['destinations']) == 8; "
                "assert s.data['resume_on_launch'] is True; "
                "os._exit(73)"
            )
            result = subprocess.run([sys.executable, "-c", child, str(path)], cwd=str(ROOT))
            self.assertEqual(result.returncode, 73, "O processo filho não simulou a queda abrupta.")

            restored = Settings(path)
            self.assertEqual(restored.data["destinations"], expected["destinations"])
            self.assertEqual(restored.data["vst_plugins"], expected["vst_plugins"])
            self.assertEqual(restored.data["resume_destination_ids"], expected["resume_destination_ids"])
            self.assertTrue(restored.data["resume_on_launch"])
            self.assertEqual(restored.profiles["Perfil de teste"]["destinations"], expected["destinations"])
            self.assertEqual(restored.active_profile, "Perfil de teste")
            self.assertEqual(restored.data["input_gain_db"], -3.5)

    def test_corrupt_primary_configuration_recovers_from_backup(self):
        with tempfile.TemporaryDirectory(prefix="mga-config-backup-") as folder:
            path = Path(folder) / "config.json"
            settings = Settings(path)
            settings.data["theme"] = "Tema anterior"
            self.assertTrue(settings.save(), settings.last_error)
            settings.data["theme"] = "Tema mais recente"
            self.assertTrue(settings.save(), settings.last_error)

            path.write_text("{ arquivo interrompido", encoding="utf-8")
            restored = Settings(path)
            self.assertEqual(restored.data["theme"], "Tema anterior")
            self.assertIn("recuperadas", restored.load_error.lower())


    def test_windows_startup_is_enabled_by_default(self):
        with tempfile.TemporaryDirectory(prefix="mga-startup-default-") as folder:
            settings = Settings(Path(folder) / "config.json")
            self.assertTrue(settings.data["start_with_windows"])
            self.assertTrue(settings.data["start_minimized"])

    def test_vst2_native_automation_callback_notifies_state_change(self):
        plugin = Vst2Plugin.__new__(Vst2Plugin)
        calls = []
        plugin.on_state_changed = lambda: calls.append("changed")
        plugin._last_state_notify = 0.0
        plugin._master(None, audioMasterAutomate, 4, 0, None, 0.75)
        plugin._master(None, audioMasterAutomate, 4, 0, None, 0.80)
        self.assertEqual(calls, ["changed"])
        preset_plugin = Vst2Plugin.__new__(Vst2Plugin)
        preset_calls = []
        preset_plugin.on_state_changed = lambda: preset_calls.append("preset")
        preset_plugin._last_state_notify = 0.0
        preset_plugin._master(None, audioMasterUpdateDisplay, 0, 0, None, 0.0)
        self.assertEqual(preset_calls, ["preset"])

    def test_vst_parameter_change_event_requests_immediate_persistence(self):
        chain = VstChain()
        calls = []
        chain.on_state_changed = lambda: calls.append("changed")
        chain.items.append({"hid": 7, "state": None, "editor_open": True, "name": "MGA Processador"})
        chain._on_event({"ev": "state_changed", "id": 7})
        self.assertEqual(calls, ["changed"])
        chain._on_event({"ev": "editor_closed", "id": 7, "state": "latest-state"})
        self.assertEqual(calls, ["changed", "changed"])
        self.assertEqual(chain.items[0]["state"], "latest-state")

    def test_startup_resume_targets_only_stations_saved_as_running(self):
        stations = [{"id": f"station-{i}"} for i in range(1, 9)]
        fake = SimpleNamespace(
            cfg={"resume_on_launch": True,
                 "resume_destination_ids": ["station-2", "station-5", "station-8"]},
            engine=SimpleNamespace(dests={}),
            _dests=lambda: stations,
            _log_line=lambda message: None,
        )
        started = []
        fake._start_dest = lambda station, auto=False: started.append(station["id"]) or True

        MainWindow._resume_interrupted_destinations(fake)
        self.assertEqual(started, ["station-2", "station-5", "station-8"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
