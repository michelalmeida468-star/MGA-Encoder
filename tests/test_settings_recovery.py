import json
import tempfile
import unittest
from pathlib import Path

from settings import Settings


class SettingsRecoveryTests(unittest.TestCase):
    def test_corrupt_primary_recovers_last_valid_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            settings = Settings(path)
            settings.data["dsp_preset"] = "MGA | Presença"
            self.assertTrue(settings.save())

            settings.data["dsp_preset"] = "MGA | Voz e Jornalismo"
            self.assertTrue(settings.save())
            self.assertTrue(path.with_suffix(".bak").exists())

            path.write_text('{"current": ', encoding="utf-8")
            recovered = Settings(path)

            self.assertEqual(recovered.data["dsp_preset"], "MGA | Presença")
            self.assertIn("cópia de segurança", recovered.load_error)

    def test_missing_primary_and_backup_is_normal_first_run(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(Path(folder) / "config.json")
            self.assertIsNone(settings.load_error)
            self.assertFalse(settings.data["resume_on_launch"])
            self.assertEqual(settings.data["resume_destination_ids"], [])

    def test_save_leaves_valid_json_and_no_temporary_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            settings = Settings(path)
            settings.data["resume_on_launch"] = True
            settings.data["resume_destination_ids"] = ["abc12345"]
            self.assertTrue(settings.save())
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(payload["current"]["resume_on_launch"])
            self.assertEqual(payload["current"]["resume_destination_ids"], ["abc12345"])
            self.assertFalse(path.with_suffix(".tmp").exists())





    def test_eight_stations_and_vst2_parameters_survive_process_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            settings = Settings(path)
            stations = []
            for index in range(8):
                stations.append({
                    "id": f"station{index + 1:02d}",
                    "name": f"Estação {index + 1}",
                    "station_vst_plugins": [{
                        "path": r"C:\\Program Files\\MGA Encoder\\plugins\\MGA Processador.dll",
                        "enabled": True,
                        # Estado opaco representativo do bloco serializado pelo VST2.
                        "state": f"vst2-state-{index + 1}-threshold=-{index + 10}.5;ratio={index + 2}.0",
                    }],
                    "audio_source_mode": "input" if index % 2 == 0 else "output",
                    "audio_input_device": f"Entrada {index + 1}",
                    "audio_output_device": f"Saída {index + 1}",
                })
            settings.data["destinations"] = stations
            settings.data["resume_destination_ids"] = [item["id"] for item in stations]
            settings.data["resume_on_launch"] = True
            self.assertTrue(settings.save(), settings.last_error)

            # Nova instância simula o processo depois de fechar/reiniciar.
            recovered = Settings(path)
            self.assertTrue(recovered.data["resume_on_launch"])
            self.assertEqual(recovered.data["resume_destination_ids"], [item["id"] for item in stations])
            self.assertEqual(len(recovered.data["destinations"]), 8)
            for expected, actual in zip(stations, recovered.data["destinations"]):
                self.assertEqual(actual["id"], expected["id"])
                self.assertEqual(actual["audio_source_mode"], expected["audio_source_mode"])
                self.assertEqual(actual["audio_input_device"], expected["audio_input_device"])
                self.assertEqual(actual["audio_output_device"], expected["audio_output_device"])
                self.assertEqual(actual["station_vst_plugins"], expected["station_vst_plugins"])

    def test_resume_requests_all_eight_previously_running_stations(self):
        from app_gui import MainWindow

        station_ids = [f"station{index + 1:02d}" for index in range(8)]
        stations = [{"id": station_id, "name": station_id} for station_id in station_ids]
        started = []
        logs = []
        fake = type("RecoveryHarness", (), {})()
        fake.cfg = {"resume_destination_ids": station_ids, "resume_on_launch": True}
        fake.engine = type("EngineHarness", (), {"dests": {}})()
        fake._dests = lambda: stations
        fake._start_dest = lambda cfg, auto=False: (started.append((cfg["id"], auto)) or True)
        fake._log_line = logs.append

        MainWindow._resume_interrupted_destinations(fake)

        self.assertEqual([item[0] for item in started], station_ids)
        self.assertTrue(all(item[1] for item in started))
        self.assertIn("8 estação(ões); 8 iniciada(s)", logs[-1])

    @unittest.skipUnless(__import__("sys").platform == "win32", "teste real do Registro disponível apenas no Windows")
    def test_windows_startup_registry_entry_can_be_enabled_and_read_back(self):
        from settings import get_windows_startup, set_windows_startup

        previous_enabled, previous_minimized = get_windows_startup()
        try:
            ok, error = set_windows_startup(True, minimized=True)
            self.assertTrue(ok, error)
            enabled, minimized = get_windows_startup()
            self.assertTrue(enabled)
            self.assertTrue(minimized)
        finally:
            ok, error = set_windows_startup(previous_enabled, minimized=previous_minimized)
            self.assertTrue(ok, error)


if __name__ == "__main__":
    unittest.main()
