"""Benchmark isolado do custo do processamento global quando não há transmissão.

Compara o caminho que Engine._work executa quando process_when_idle=True
com o caminho ocioso que deveria ocorrer quando não há consumidor do áudio.
Não mede captura física, VST comercial, FFmpeg nem rede.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

from dsp import Processor, PRESETS, NEUTRO

SR = 48000
BLOCK = 480
BLOCK_SECONDS = BLOCK / SR
BLOCKS = 1200  # 12 segundos de áudio por cenário


def percentile(values, p):
    return float(np.percentile(np.asarray(values, dtype=np.float64), p))


def make_processor(mode):
    proc = Processor(None, None)
    if mode in ("active_dsp", "active_dsp_bypassed"):
        active = next(
            (name for name, entry in PRESETS.items()
             if name != NEUTRO and isinstance(entry, (tuple, list))
             and len(entry) > 1 and isinstance(entry[1], dict)
             and (entry[1].get("enabled") or entry[1].get("deesser")
                  or entry[1].get("tube_mix", 0.0) > 0.0
                  or any(abs(float(b[1])) >= 0.01 for b in entry[1].get("user_eq", ())))),
            None,
        )
        if active is None:
            raise RuntimeError("Não foi encontrado preset ativo para o benchmark.")
        proc.set_preset(active)
        if mode == "active_dsp_bypassed":
            proc.set_bypass(True)
        return proc, active
    return proc, NEUTRO


def run_case(mode):
    proc, preset = make_processor(mode)
    t = np.arange(BLOCK, dtype=np.float32) / np.float32(SR)
    left = 0.22 * np.sin(2 * np.pi * 997.0 * t) + 0.04 * np.sin(2 * np.pi * 73.0 * t)
    right = 0.20 * np.sin(2 * np.pi * 997.0 * t + 0.17)
    block = np.column_stack((left, right)).astype(np.float32)
    timings = []

    # Aquecimento do backend, filtros e alocadores.
    for _ in range(100):
        if mode != "skipped":
            out = proc.process(block, SR)
            out = proc.apply_output_stage(out)
    timings.clear()

    cpu_start = time.process_time()
    wall_start = time.perf_counter()
    checksum = 0.0
    for _ in range(BLOCKS):
        started = time.perf_counter()
        if mode == "skipped":
            out = block
        elif mode == "limiter_only":
            out = proc.apply_output_stage(block)
        else:
            out = proc.process(block, SR)
            out = proc.apply_output_stage(out)
        timings.append((time.perf_counter() - started) * 1000.0)
        # Impede que o resultado seja completamente ignorado pelo benchmark.
        checksum += float(out[0, 0])
    wall = time.perf_counter() - wall_start
    cpu = time.process_time() - cpu_start
    audio_seconds = BLOCKS * BLOCK_SECONDS
    return {
        "mode": mode,
        "preset": preset,
        "blocks": BLOCKS,
        "audio_seconds": round(audio_seconds, 3),
        "wall_seconds": round(wall, 4),
        "cpu_seconds": round(cpu, 4),
        "cpu_one_core_percent_of_realtime": round(cpu / audio_seconds * 100.0, 2),
        "realtime_factor": round(audio_seconds / max(wall, 1e-9), 3),
        "block_ms": {
            "p50": round(percentile(timings, 50), 4),
            "p95": round(percentile(timings, 95), 4),
            "p99": round(percentile(timings, 99), 4),
            "max": round(max(timings), 4),
            "budget": round(BLOCK_SECONDS * 1000.0, 3),
        },
        "blocks_over_10ms": sum(x > BLOCK_SECONDS * 1000.0 for x in timings),
        "checksum": round(checksum, 6),
    }


def main():
    modes = ("skipped", "limiter_only", "active_dsp", "active_dsp_bypassed")
    results = [run_case(mode) for mode in modes]
    baseline = results[0]["cpu_seconds"]
    for item in results:
        item["incremental_cpu_vs_skipped_seconds"] = round(
            max(0.0, item["cpu_seconds"] - baseline), 4
        )
    report = {
        "title": "MGA global idle-processing benchmark",
        "sample_rate": SR,
        "block_frames": BLOCK,
        "block_ms": round(BLOCK_SECONDS * 1000.0, 3),
        "description": (
            "Benchmark sintético do caminho Processor global em ausência de transmissão. "
            "Não representa o motor completo nem plugins VST comerciais."
        ),
        "results": results,
    }
    output = Path("global_idle_processing_results.json")
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    if any(not np.isfinite(item["cpu_seconds"]) for item in results):
        raise SystemExit("Medição inválida: tempo não finito.")


if __name__ == "__main__":
    main()
