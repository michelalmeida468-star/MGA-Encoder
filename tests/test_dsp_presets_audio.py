"""Bateria PCM contínua dos 24 presets internos do MGA Encoder.

Gera três sinais estéreo determinísticos (música multibanda, voz sintética e
variação dinâmica), processa em blocos de 10 ms e registra o PCM de entrada e
saída de cada preset. O JSON é atualizado após cada preset para sobreviver a
falhas/interrupções do job.
"""
import json
import math
import unittest
from pathlib import Path

import numpy as np

from dsp import NEUTRO, PRESETS, Processor

SR = 48000
BLOCK = 480
LOOKAHEAD_FRAMES = round(SR * 0.005)  # 5 ms do limitador lookahead.
REPORT_PATH = Path("dsp_preset_audio_report.json")


def _stereo(samples):
    samples = np.clip(samples, -0.85, 0.85).astype(np.float32)
    right = 0.91 * samples + 0.025 * np.roll(samples, 17)
    return np.column_stack((samples, right.astype(np.float32))).astype(np.float32)


def make_signals():
    rng = np.random.default_rng(20261211)

    t = np.arange(SR * 8, dtype=np.float64) / SR
    music = (
        0.15 * np.sin(2 * np.pi * 55 * t)
        + 0.12 * np.sin(2 * np.pi * 110 * t)
        + 0.10 * np.sin(2 * np.pi * 440 * t)
        + 0.08 * np.sin(2 * np.pi * 1000 * t)
        + 0.07 * np.sin(2 * np.pi * 2800 * t)
        + 0.04 * np.sin(2 * np.pi * 6500 * t)
        + 0.008 * rng.standard_normal(len(t))
    )
    music *= 0.72 + 0.22 * np.sin(2 * np.pi * 0.7 * t) ** 2

    tv = np.arange(SR * 6, dtype=np.float64) / SR
    f0 = 115 + 9 * np.sin(2 * np.pi * 2.1 * tv)
    phase = 2 * np.pi * np.cumsum(f0) / SR
    voice = sum((0.20 / h) * np.sin(h * phase) for h in range(1, 24))
    voice += (
        0.18 * np.sin(2 * np.pi * 720 * tv)
        + 0.12 * np.sin(2 * np.pi * 1450 * tv)
        + 0.08 * np.sin(2 * np.pi * 2850 * tv)
    )
    syllables = 0.25 + 0.75 * np.maximum(0, np.sin(2 * np.pi * 3.2 * tv)) ** 1.5
    voice = voice * syllables + 0.018 * rng.standard_normal(len(tv)) * (
        np.sin(2 * np.pi * 0.8 * tv) > 0.35
    )

    td = np.arange(SR * 8, dtype=np.float64) / SR
    dynamic = np.zeros_like(td)
    for start, end, level in ((0, 2, 0.025), (2, 4, 0.22), (4, 6, 0.06), (6, 8, 0.35)):
        mask = (td >= start) & (td < end)
        dynamic[mask] = level * (
            np.sin(2 * np.pi * 90 * td[mask])
            + 0.55 * np.sin(2 * np.pi * 900 * td[mask])
            + 0.30 * np.sin(2 * np.pi * 4200 * td[mask])
        )

    return {
        "musica_multibanda": _stereo(music),
        "voz_sintetica": _stereo(voice),
        "variacao_dinamica": _stereo(dynamic),
    }


def _db(value):
    return 20.0 * math.log10(max(float(value), 1e-12))


def _measure_signal(preset_name, source):
    processor = Processor(None, None)
    processor.set_preset(preset_name)
    output_blocks = []
    gr_peak = 0.0

    for offset in range(0, len(source), BLOCK):
        block = source[offset:offset + BLOCK]
        if len(block) != BLOCK:
            break
        processed = processor.process(block, SR)
        gr_peak = max(gr_peak, float(processor.last_gain_reduction_db))
        output_blocks.append(processor.apply_output_stage(processed).copy())

    if processor.faulted:
        raise AssertionError(f"{preset_name}: {processor.last_error}")

    output = np.concatenate(output_blocks, axis=0)
    aligned_frames = len(output) - LOOKAHEAD_FRAMES
    input_audio = source[:aligned_frames].astype(np.float64)
    output_audio = output[LOOKAHEAD_FRAMES:].astype(np.float64)
    difference = output_audio - input_audio
    input_rms = float(np.sqrt(np.mean(input_audio ** 2)))
    output_rms = float(np.sqrt(np.mean(output_audio ** 2)))
    difference_rms = float(np.sqrt(np.mean(difference ** 2)))
    correlation = float(np.corrcoef(input_audio.ravel(), output_audio.ravel())[0, 1])

    return {
        "entrada": {
            "rms_dbfs": round(_db(input_rms), 4),
            "pico_dbfs": round(_db(np.max(np.abs(input_audio))), 4),
        },
        "saida": {
            "rms_dbfs": round(_db(output_rms), 4),
            "pico_dbfs": round(_db(np.max(np.abs(output_audio))), 4),
        },
        "diferenca": {
            "rms_db_relativa": round(_db(difference_rms / max(input_rms, 1e-12)), 4),
            "correlacao": round(correlation, 7),
            "amostras_alteradas_pct": round(
                100.0 * np.count_nonzero(np.abs(difference) > 1e-7) / difference.size, 4
            ),
        },
        "reducao_de_ganho_maxima_db": round(gr_peak, 4),
        "amostras_finitas": bool(np.isfinite(output_audio).all()),
        "frames_comparados_alinhados": int(aligned_frames),
        "latencia_compensada_frames": LOOKAHEAD_FRAMES,
        "latencia_compensada_ms": 5.0,
    }


def _write_report(report):
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


class AllPresetPCMTests(unittest.TestCase):
    def test_all_24_presets_on_three_pcm_signals(self):
        self.assertEqual(len(PRESETS), 24, f"Esperadas 24 entradas, encontradas {len(PRESETS)}")
        self.assertIn(NEUTRO, PRESETS)

        sources = make_signals()
        report = {
            "projeto": "MGA Encoder 4.0",
            "tipo": "teste PCM sintético determinístico; não é gravação real",
            "sample_rate_hz": SR,
            "canais": 2,
            "block_frames": BLOCK,
            "block_duration_ms": 10,
            "catalogo": {"total": len(PRESETS), "neutro": NEUTRO, "perfis_ativos": len(PRESETS) - 1},
            "sinais": {
                name: {"frames": int(len(audio)), "duracao_segundos": round(len(audio) / SR, 3)}
                for name, audio in sources.items()
            },
            "criterio": {
                "neutro": "diferenca RMS relativa abaixo de -70 dB nos tres sinais",
                "perfil_ativo": "diferenca RMS relativa acima de -60 dB em pelo menos um sinal",
                "integridade": "sem falha DSP e todas as amostras finitas",
            },
            "presets": {},
            "resumo": {"concluidos": 0, "alteram_audio": [], "nao_detectados": [], "falhas": []},
        }
        _write_report(report)

        for preset_name in PRESETS:
            preset_result = {"status": "PROCESSANDO", "sinais": {}}
            report["presets"][preset_name] = preset_result
            _write_report(report)

            try:
                for signal_name, source in sources.items():
                    preset_result["sinais"][signal_name] = _measure_signal(preset_name, source)

                deltas = [
                    values["diferenca"]["rms_db_relativa"]
                    for values in preset_result["sinais"].values()
                ]
                finite = all(
                    values["amostras_finitas"]
                    for values in preset_result["sinais"].values()
                )
                if not finite:
                    raise AssertionError(f"{preset_name}: saída contém NaN ou infinito")

                if preset_name == NEUTRO:
                    self.assertLess(
                        max(deltas), -70.0,
                        f"{preset_name}: saída neutra excedeu a diferença esperada: {deltas}",
                    )
                    preset_result["status"] = "NEUTRO_CONFIRMADO"
                else:
                    self.assertGreater(
                        max(deltas), -60.0,
                        f"{preset_name}: nenhuma alteração PCM mensurável: {deltas}",
                    )
                    preset_result["status"] = "ALTERA_AUDIO"
                    report["resumo"]["alteram_audio"].append(preset_name)

                report["resumo"]["concluidos"] += 1
            except Exception as exc:
                preset_result["status"] = "FALHA"
                preset_result["erro"] = str(exc)
                report["resumo"]["falhas"].append(preset_name)
                _write_report(report)
                raise
            finally:
                _write_report(report)

        self.assertEqual(report["resumo"]["concluidos"], 24)
        self.assertEqual(len(report["resumo"]["alteram_audio"]), 23)
        self.assertEqual(report["resumo"]["falhas"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
