"""Testes de codificação AAC por perfil com executáveis FFmpeg reais.

AAC-LC é obrigatório no pacote padrão. HE-AAC/HE-AAC v2 só são exercitados
quando MGA_TEST_FFMPEG_AACPLUS aponta para uma compilação FDK AAC fornecida
pelo mantenedor e cuja distribuição/uso tenham sido licenciados.
"""
import os
import shutil
import subprocess
import tempfile
import unittest


DEFAULT_FFMPEG = os.environ.get("MGA_TEST_FFMPEG") or (
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "ffmpeg.exe")
    if os.name == "nt" else "ffmpeg"
)
FDK_FFMPEG = os.environ.get("MGA_TEST_FFMPEG_AACPLUS", "").strip()


def encode_profile(ffmpeg, encoder, profile, bitrate, channels=2, seconds=2):
    with tempfile.NamedTemporaryFile(suffix=".aac", delete=False) as output:
        path = output.name
    try:
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=997:sample_rate=44100",
            "-t", str(seconds), "-c:a", encoder,
            "-b:a", f"{bitrate}k", "-ar", "44100", "-ac", str(channels),
        ]
        if profile:
            command += ["-profile:a", profile]
        command += ["-f", "adts", "-y", path]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr.strip() or "FFmpeg não conseguiu codificar o perfil.")
        with open(path, "rb") as encoded:
            data = encoded.read()
        if len(data) < 1024:
            raise AssertionError(f"Fluxo AAC muito pequeno ou vazio: {len(data)} bytes.")
        if data[0] != 0xFF or (data[1] & 0xF6) != 0xF0:
            raise AssertionError("A saída não contém cabeçalho ADTS válido.")
        return data
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


class AACProfileEncodingTests(unittest.TestCase):
    def test_aac_lc_is_encoded_by_bundled_ffmpeg(self):
        ffmpeg = DEFAULT_FFMPEG
        if not (os.path.isfile(ffmpeg) or shutil.which(ffmpeg)):
            self.skipTest("FFmpeg padrão ainda não foi preparado neste ambiente.")
        data = encode_profile(ffmpeg, "aac", None, 128)
        self.assertGreater(len(data), 1024)

    @unittest.skipUnless(FDK_FFMPEG, "FDK AAC não fornecido/licenciado neste ambiente.")
    def test_he_aac_is_really_encoded(self):
        data = encode_profile(FDK_FFMPEG, "libfdk_aac", "aac_he", 64)
        self.assertGreater(len(data), 1024)

    @unittest.skipUnless(FDK_FFMPEG, "FDK AAC não fornecido/licenciado neste ambiente.")
    def test_he_aac_v2_is_really_encoded(self):
        data = encode_profile(FDK_FFMPEG, "libfdk_aac", "aac_he_v2", 32)
        self.assertGreater(len(data), 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
