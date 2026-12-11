"""Bateria individual de medições objetivas dos 23 presets do MGA Encoder.

Os sinais são sintéticos e determinísticos. As medições caracterizam o DSP em
ambiente sem hardware; não substituem escuta crítica nem teste de transmissão.
"""
import math
import unittest

import numpy as np

from dsp import NEUTRO, PRESETS, Processor


SAMPLE_RATE = 48000
DURATION_SECONDS = 3.0
FREQUENCY_BANDS = (
    ("subgrave/grave", 20.0, 120.0),
    ("grave/médio-grave", 120.0, 500.0),
    ("médio", 500.0, 2200.0),
    ("presença", 2200.0, 6500.0),
    ("agudo", 6500.0, 12000.0),
)


def reference_signal():
    """Multitom estéreo com variação de nível para exercitar AGC e multibanda."""
    count = int(SAMPLE_RATE * DURATION_SECONDS)
    t = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    envelope = 0.68 + 0.25 * np.sin(2.0 * np.pi * 0.7 * t)
    tones = (
        0.19 * np.sin(2.0 * np.pi * 60.0 * t)
        + 0.17 * np.sin(2.0 * np.pi * 250.0 * t)
        + 0.15 * np.sin(2.0 * np.pi * 1000.0 * t)
        + 0.13 * np.sin(2.0 * np.pi * 3500.0 * t)
        + 0.10 * np.sin(2.0 * np.pi * 9000.0 * t)
    )
    mono = (envelope * tones).astype(np.float32)
    right = (mono * 0.91 + 0.012 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    return np.column_stack((mono, right)).astype(np.float32)


def audio_metrics(audio):
    """RMS, pico e fator de crista em dB, calculados nos dois canais juntos."""
    values = np.asarray(audio, dtype=np.float64)
    rms = float(np.sqrt(np.mean(np.square(values))))
    peak = float(np.max(np.abs(values)))
    floor = 1e-12
    rms_dbfs = 20.0 * math.log10(max(rms, floor))
    peak_dbfs = 20.0 * math.log10(max(peak, floor))
    crest_db = peak_dbfs - rms_dbfs
    return {
        "rms_dbfs": rms_dbfs,
        "peak_dbfs": peak_dbfs,
        "crest_db": crest_db,
    }


def band_response_db(source, output):
    """Variação de energia espectral saída/entrada em cinco regiões do espectro."""
    # Descarta o início para reduzir a influência da inicialização dos filtros.
    start = int(0.25 * SAMPLE_RATE)
    x = np.asarray(source[start:], dtype=np.float64)
    y = np.asarray(output[start:], dtype=np.float64)
    window = np.hanning(len(x))[:, None]
    x_spec = np.fft.rfft(x * window, axis=0)
    y_spec = np.fft.rfft(y * window, axis=0)
    frequencies = np.fft.rfftfreq(len(x), 1.0 / SAMPLE_RATE)
    result = {}
    for label, low, high in FREQUENCY_BANDS:
        selected = (frequencies >= low) & (frequencies < high)
        input_energy = float(np.sum(np.abs(x_spec[selected]) ** 2))
        output_energy = float(np.sum(np.abs(y_spec[selected]) ** 2))
        ratio_db = 10.0 * math.log10(max(output_energy, 1e-24) / max(input_energy, 1e-24))
        result[label] = ratio_db
    return result


def measure_dynamic_reduction(name, source):
    """Estima GR real pela diferença de compressão entre dois níveis de entrada.

    A comparação é feita antes do limitador final: a diferença entre a variação
    de nível na entrada e na saída revela quanto a cadeia dinâmica comprimiu.
    Ganhos tonais fixos se cancelam nessa comparação.
    """
    input_levels = []
    output_levels = []
    for scale in (0.25, 0.75):
        processor = Processor(None)
        processor.set_preset(name)
        test_input = (source * np.float32(scale)).astype(np.float32)
        processed = processor.process(test_input, SAMPLE_RATE)
        if processor.faulted:
            raise AssertionError(f"DSP entrou em falha: {processor.last_error}")
        input_levels.append(audio_metrics(test_input)["rms_dbfs"])
        output_levels.append(audio_metrics(processed)["rms_dbfs"])
    input_span = input_levels[1] - input_levels[0]
    output_span = output_levels[1] - output_levels[0]
    return max(0.0, input_span - output_span)


def measure_preset(name, source):
    processor = Processor(None)
    processor.set_preset(name)
    processed = processor.process(source.copy(), SAMPLE_RATE)
    if processor.faulted:
        raise AssertionError(f"DSP entrou em falha: {processor.last_error}")
    reported_reduction = float(processor.last_gain_reduction_db)
    # Inclui fader/limitador final, como no caminho imediatamente anterior ao encoder.
    output = processor.apply_output_stage(processed)
    return {
        "input": audio_metrics(source),
        "output": audio_metrics(output),
        "frequency": band_response_db(source, output),
        "reported_gain_reduction_db": reported_reduction,
        "dynamic_gain_reduction_db": measure_dynamic_reduction(name, source),
        "faulted": processor.faulted,
        "samples": output,
    }


def _make_preset_test(index, preset_name):
    def test_preset_measurements(self):
        source = reference_signal()
        measured = measure_preset(preset_name, source)
        before = measured["input"]
        after = measured["output"]
        response = measured["frequency"]
        reduction = measured["dynamic_gain_reduction_db"]
        reported_reduction = measured["reported_gain_reduction_db"]

        with self.subTest(preset=preset_name, metric="integridade"):
            self.assertFalse(measured["faulted"])
            self.assertTrue(np.isfinite(measured["samples"]).all())
            self.assertGreater(after["rms_dbfs"], -90.0)
            self.assertGreater(after["peak_dbfs"], -90.0)

        with self.subTest(preset=preset_name, metric="RMS/pico/fator_de_crista"):
            for key in ("rms_dbfs", "peak_dbfs", "crest_db"):
                self.assertTrue(math.isfinite(before[key]), f"Entrada: {key}")
                self.assertTrue(math.isfinite(after[key]), f"Saída: {key}")
            self.assertGreaterEqual(after["crest_db"], 0.0)

        with self.subTest(preset=preset_name, metric="resposta_de_frequencia"):
            self.assertEqual(set(response), {band[0] for band in FREQUENCY_BANDS})
            self.assertTrue(all(math.isfinite(value) for value in response.values()))
            if preset_name != NEUTRO:
                # Todo perfil ativo deve produzir efeito espectral/dinâmico mensurável.
                self.assertGreater(
                    max(abs(value) for value in response.values()),
                    0.02,
                    "Nenhuma alteração mensurável nas cinco regiões de frequência.",
                )

        with self.subTest(preset=preset_name, metric="reducao_de_ganho"):
            self.assertTrue(math.isfinite(reduction))
            self.assertTrue(math.isfinite(reported_reduction))
            self.assertGreaterEqual(reduction, 0.0)
            self.assertGreaterEqual(reported_reduction, 0.0)
            if preset_name == NEUTRO:
                self.assertLessEqual(reduction, 0.10)
            else:
                self.assertGreater(
                    reduction,
                    0.05,
                    "A comparação entre dois níveis não detectou compressão dinâmica.",
                )

        if preset_name != NEUTRO:
            with self.subTest(preset=preset_name, metric="alteracao_do_sinal"):
                self.assertGreater(
                    float(np.sqrt(np.mean(np.square(measured["samples"] - source)))),
                    1e-5,
                )

        print(
            "MEDICAO | {name} | RMS {rms_in:.2f}->{rms_out:.2f} dBFS"
            " | pico {peak_in:.2f}->{peak_out:.2f} dBFS"
            " | crista {crest_in:.2f}->{crest_out:.2f} dB"
            " | GR medida {gr:.2f} dB (telemetria {reported:.2f} dB) | bandas {bands}".format(
                name=preset_name,
                rms_in=before["rms_dbfs"], rms_out=after["rms_dbfs"],
                peak_in=before["peak_dbfs"], peak_out=after["peak_dbfs"],
                crest_in=before["crest_db"], crest_out=after["crest_db"],
                gr=reduction, reported=reported_reduction,
                bands=", ".join(f"{key}:{value:+.2f}" for key, value in response.items()),
            )
        )
    return test_preset_measurements


class PresetMeasurementTests(unittest.TestCase):
    """Um caso de teste independente para cada preset cadastrado."""

    def test_catalog_contains_exactly_24_presets(self):
        self.assertEqual(len(PRESETS), 24, f"Catálogo atual: {len(PRESETS)} presets")
        self.assertIn(NEUTRO, PRESETS)


for _index, _name in enumerate(PRESETS):
    setattr(
        PresetMeasurementTests,
        f"test_preset_{_index + 1:02d}_measurements",
        _make_preset_test(_index, _name),
    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
