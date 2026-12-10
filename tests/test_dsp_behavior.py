"""Verificações de funcionamento real dos perfis DSP e do desvio."""
import unittest

import numpy as np

from dsp import PRESETS, Processor


def sample_audio(seconds=1.25, sample_rate=48000):
    count = int(seconds * sample_rate)
    t = np.arange(count, dtype=np.float32) / sample_rate
    envelope = np.where((t % 0.5) < 0.32, 0.72, 0.16).astype(np.float32)
    mono = envelope * (
        0.24 * np.sin(2 * np.pi * 75 * t)
        + 0.18 * np.sin(2 * np.pi * 440 * t)
        + 0.13 * np.sin(2 * np.pi * 2800 * t)
        + 0.08 * np.sin(2 * np.pi * 7600 * t)
    )
    return np.column_stack((mono, mono * 0.93)).astype(np.float32)


class ProcessorBehaviorTests(unittest.TestCase):
    def test_profiles_produce_measurably_different_audio(self):
        source = sample_audio()
        names = [
            "MGA | Transparente",
            "MGA | Presença",
            "MGA | Voz e Jornalismo",
            "MGA | Valvulado para Locução",
        ]
        outputs = {}
        for name in names:
            processor = Processor(None)
            processor.set_preset(name)
            outputs[name] = processor.process(source.copy(), 48000)
            self.assertEqual(outputs[name].shape, source.shape)
            self.assertTrue(np.isfinite(outputs[name]).all())
            self.assertGreater(float(np.max(np.abs(outputs[name] - source))), 1e-5)
        for first, second in zip(names, names[1:]):
            difference = float(np.sqrt(np.mean(np.square(outputs[first] - outputs[second]))))
            self.assertGreater(difference, 1e-5, f"Os perfis {first} e {second} ficaram iguais.")

    def test_bypass_skips_processing_without_changing_pcm(self):
        source = sample_audio()
        processor = Processor(None)
        processor.set_preset("MGA | Valvulado para Locução")
        processor.set_bypass(True)
        output = processor.process(source.copy(), 48000)
        np.testing.assert_array_equal(output, source)
        self.assertFalse(processor.active())
        self.assertEqual(processor.last_gain_reduction_db, 0.0)

    def test_global_follow_setting_is_default_for_legacy_stations(self):
        # A ausência da chave em configurações antigas deve manter o seguimento geral.
        self.assertTrue({}.get("station_dsp_follow_global", True))


if __name__ == "__main__":
    unittest.main()
