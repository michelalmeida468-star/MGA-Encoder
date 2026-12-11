"""Espectro e dinâmica dos três presets valvulados do MGA Encoder.

Executa varredura senoidal 20 Hz–20 kHz em três níveis de entrada,
mede resposta relativa, THD, harmônicos pares/ímpares e fator de crista.
Também executa um teste multitone/burst para observar comportamento dinâmico.
Não aplica o limitador final: mede a saída direta do DSP do preset.
"""
import csv
import json
import math
import os
import sys
from datetime import datetime, timezone

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dsp import Processor, PRESETS

SR = 48000
BLOCK = 480
PRESETS_TO_TEST = (
    "MGA | Valvulado Suave",
    "MGA | Valvulado para Locução",
    "MGA | Valvulado de Estúdio",
)
LEVELS_DBFS = (-30.0, -20.0, -10.0)
FREQUENCIES = sorted(set(int(round(x)) for x in np.geomspace(20, 20000, 60)))
DURATION_SECONDS = 1.5
SETTLE_SECONDS = 0.5


def db(value):
    return 20.0 * math.log10(max(float(value), 1e-12))


def make_processor(name):
    p = Processor(vst_chain=None, winamp_chain=None)
    p.set_preset(name)
    return p


def process_signal(processor, signal):
    out = np.empty_like(signal, dtype=np.float32)
    for start in range(0, len(signal), BLOCK):
        stop = min(start + BLOCK, len(signal))
        out[start:stop] = processor.process(signal[start:stop], SR)
    return out


def spectral_metrics(signal, frequency, input_peak):
    # Janela de exatamente 1 s e frequências inteiras: FFT coerente sem leakage.
    x = np.asarray(signal, dtype=np.float64)
    n = len(x)
    spectrum = np.fft.rfft(x * np.hanning(n))
    window_gain = np.sum(np.hanning(n)) / 2.0
    mags = np.abs(spectrum) / max(window_gain, 1e-12)
    fundamental_bin = int(round(frequency * n / SR))
    fundamental = float(mags[fundamental_bin])
    harmonic_bins = []
    for order in range(2, 11):
        hz = frequency * order
        if hz >= SR / 2:
            break
        harmonic_bins.append((order, int(round(hz * n / SR))))
    harmonic_amps = [(order, float(mags[k])) for order, k in harmonic_bins]
    even_sq = sum(a * a for order, a in harmonic_amps if order % 2 == 0)
    odd_sq = sum(a * a for order, a in harmonic_amps if order % 2 == 1)
    total_harm_sq = even_sq + odd_sq
    thd = math.sqrt(total_harm_sq) / max(fundamental, 1e-15)
    rms = float(np.sqrt(np.mean(x * x)))
    peak = float(np.max(np.abs(x)))
    return {
        "fundamental_dbfs_peak": db(fundamental),
        "response_db": db(fundamental / max(input_peak, 1e-15)),
        "thd_percent": 100.0 * thd,
        "even_harmonics_percent": 100.0 * math.sqrt(even_sq) / max(fundamental, 1e-15),
        "odd_harmonics_percent": 100.0 * math.sqrt(odd_sq) / max(fundamental, 1e-15),
        "crest_factor_db": db(peak / max(rms, 1e-15)),
        "output_rms_dbfs": db(rms),
        "output_peak_dbfs": db(peak),
        "harmonics_measured": len(harmonic_amps),
    }


def run_sweep():
    rows = []
    total_samples = int(DURATION_SECONDS * SR)
    settle = int(SETTLE_SECONDS * SR)
    for preset in PRESETS_TO_TEST:
        for level in LEVELS_DBFS:
            input_peak = 10.0 ** (level / 20.0)
            for frequency in FREQUENCIES:
                processor = make_processor(preset)
                t = np.arange(total_samples, dtype=np.float64) / SR
                signal = (input_peak * np.sin(2.0 * np.pi * frequency * t)).astype(np.float32)
                stereo = np.column_stack((signal, signal))
                output = process_signal(processor, stereo)
                metrics = spectral_metrics(output[settle:, 0], frequency, input_peak)
                rows.append({
                    "preset": preset, "input_level_dbfs_peak": level,
                    "frequency_hz": frequency, **metrics,
                    "gain_reduction_mean_db": float(processor.last_gain_reduction_db),
                })
    return rows


def run_multitone():
    rows = []
    dynamic_levels_dbfs_rms = (-30.0, -20.0, -13.0)
    duration = 5.0
    n = int(duration * SR)
    t = np.arange(n, dtype=np.float64) / SR
    # Sinais multitone com fases determinísticas e bursts para exercitar recuperação.
    freqs = (60, 250, 1000, 3000, 7000, 12000)
    base = sum(np.sin(2 * np.pi * f * t + i * 0.73) for i, f in enumerate(freqs)) / len(freqs)
    envelope = np.ones(n, dtype=np.float64)
    envelope[int(1.0*SR):int(1.5*SR)] = 0.25
    envelope[int(2.0*SR):int(2.35*SR)] = 1.8
    envelope[int(3.0*SR):int(3.5*SR)] = 0.4
    signal = base * envelope
    signal /= max(float(np.sqrt(np.mean(signal * signal))), 1e-12)
    for preset in PRESETS_TO_TEST:
        for level in dynamic_levels_dbfs_rms:
            rms_in_target = 10.0 ** (level / 20.0)
            x = (signal * rms_in_target).astype(np.float32)
            stereo = np.column_stack((x, x))
            processor = make_processor(preset)
            y_stereo = np.empty_like(stereo)
            gr_blocks = []
            for block_start in range(0, n, BLOCK):
                block_stop = min(block_start + BLOCK, n)
                y_stereo[block_start:block_stop] = processor.process(stereo[block_start:block_stop], SR)
                gr_blocks.append(float(processor.last_gain_reduction_db))
            y = y_stereo[:, 0]
            gr_blocks = np.asarray(gr_blocks, dtype=np.float64)
            # Estatísticas globais e por janela de 500 ms para observar recuperação.
            for start in range(0, n, SR // 2):
                stop = min(start + SR // 2, n)
                xi, yo = x[start:stop], y[start:stop]
                rms_in = float(np.sqrt(np.mean(xi.astype(np.float64)**2)))
                rms_out = float(np.sqrt(np.mean(yo.astype(np.float64)**2)))
                peak_out = float(np.max(np.abs(yo)))
                crest_in = db(np.max(np.abs(xi)) / max(rms_in, 1e-15))
                crest_out = db(peak_out / max(rms_out, 1e-15))
                first_block = start // BLOCK
                last_block = min(int(math.ceil(stop / BLOCK)), len(gr_blocks))
                gr_window = gr_blocks[first_block:last_block]
                rows.append({
                    "preset": preset, "input_level_dbfs_rms": level,
                    "input_peak_dbfs": db(float(np.max(np.abs(x)))),
                    "window_start_s": start / SR,
                    "input_rms_dbfs": db(rms_in), "output_rms_dbfs": db(rms_out),
                    "output_peak_dbfs": db(peak_out),
                    "input_crest_factor_db": crest_in,
                    "output_crest_factor_db": crest_out,
                    "gain_reduction_mean_db": float(np.mean(gr_window)) if len(gr_window) else 0.0,
                    "gain_reduction_max_db": float(np.max(gr_window)) if len(gr_window) else 0.0,
                })
    return rows


def main():
    sweep = run_sweep()
    dynamic = run_multitone()
    os.makedirs("valvulados_spectral_report", exist_ok=True)
    with open("valvulados_spectral_report/sweep.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(sweep[0]))
        writer.writeheader()
        writer.writerows(sweep)
    with open("valvulados_spectral_report/dynamics.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(dynamic[0]))
        writer.writeheader()
        writer.writerows(dynamic)

    summary = {}
    for preset in PRESETS_TO_TEST:
        subset = [r for r in sweep if r["preset"] == preset]
        summary[preset] = {
            "sweep_points": len(subset),
            "levels_dbfs_peak": list(LEVELS_DBFS),
            "frequency_range_hz": [min(FREQUENCIES), max(FREQUENCIES)],
            "mean_thd_percent_by_level": {
                str(level): float(np.mean([r["thd_percent"] for r in subset if r["input_level_dbfs_peak"] == level]))
                for level in LEVELS_DBFS
            },
            "mean_even_harmonics_percent_by_level": {
                str(level): float(np.mean([r["even_harmonics_percent"] for r in subset if r["input_level_dbfs_peak"] == level]))
                for level in LEVELS_DBFS
            },
            "mean_odd_harmonics_percent_by_level": {
                str(level): float(np.mean([r["odd_harmonics_percent"] for r in subset if r["input_level_dbfs_peak"] == level]))
                for level in LEVELS_DBFS
            },
            "response_db_range_by_level": {
                str(level): [
                    float(min(r["response_db"] for r in subset if r["input_level_dbfs_peak"] == level)),
                    float(max(r["response_db"] for r in subset if r["input_level_dbfs_peak"] == level)),
                ] for level in LEVELS_DBFS
            },
            "crest_factor_mean_db_by_level": {
                str(level): float(np.mean([r["crest_factor_db"] for r in subset if r["input_level_dbfs_peak"] == level]))
                for level in LEVELS_DBFS
            },
            "mean_thd_percent_by_level_is_mean_over_frequency_points": True,
        }
    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "sample_rate_hz": SR, "block_frames": BLOCK,
        "method": "48kHz stereo; sine sweep, 1.5s per point, first 0.5s excluded; FFT on last 1s; harmonics 2-10 below Nyquist; no final safety limiter.",
        "frequency_points_hz": FREQUENCIES,
        "input_levels_dbfs_peak": list(LEVELS_DBFS),
        "sweep_measurements": len(sweep),
        "dynamic_windows": len(dynamic),
        "dynamic_input_levels_dbfs_rms": [-30.0, -20.0, -13.0],
        "dynamic_method": "Multitone com envelope de atenuação e bursts; sinal normalizado por RMS para os níveis -30, -20 e -13 dBFS RMS; redução de ganho capturada bloco a bloco e agregada em janelas de 500 ms.",
        "summary": summary,
        "limitations": [
            "A resposta inclui os efeitos dinâmicos dependentes do nível e do estado do AGC; não é uma medição de filtro linear isolado.",
            "THD e harmônicos são calculados apenas para ordens 2 a 10 abaixo de Nyquist; em frequências altas há menos harmônicos disponíveis.",
            "O estágio valvulado é uma saturação digital tanh assimétrica em paralelo, não um modelo físico de válvula.",
            "O teste é sintético e offline; não substitui escuta crítica nem teste de transmissão real."
        ]
    }
    with open("valvulados_spectral_report/report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({"sweep_measurements": len(sweep), "dynamic_windows": len(dynamic), "summary": summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
