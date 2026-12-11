"""Testes para os formatos de transmissão distribuídos pelo MGA Encoder."""
import unittest

from app_gui import FORMATS
from engine import CODEC_ARGS
from settings import CUSTOM, PRESETS, Settings


class CodecCatalogTests(unittest.TestCase):
    def test_only_supported_and_distributable_formats_are_listed(self):
        formats = {key for _label, key in FORMATS}
        self.assertEqual(formats, {"mp3", "aac", "vorbis", "opus"})
        self.assertEqual(set(CODEC_ARGS), formats)

    def test_aac_lc_uses_ffmpeg_native_encoder(self):
        self.assertEqual(CODEC_ARGS["aac"][:2], ["-c:a", "aac"])

    def test_quality_presets_do_not_offer_he_aac(self):
        for _name, config in PRESETS:
            self.assertNotIn(config["format"], {"aacplus", "aac_he", "aac_he_v2"})

    def test_saved_he_aac_station_migrates_to_aac_lc(self):
        for legacy in ("aacplus", "aac_he", "aac_he_v2"):
            migrated = Settings._complete({"id": "legacy", "format": legacy, "preset": "HE-AAC antigo"})
            self.assertEqual(migrated["format"], "aac")
            self.assertEqual(migrated["preset"], CUSTOM)


if __name__ == "__main__":
    unittest.main()
