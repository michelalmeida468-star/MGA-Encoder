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


if __name__ == "__main__":
    unittest.main()
