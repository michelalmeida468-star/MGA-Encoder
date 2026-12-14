"""Teste de precisão e carga do LUFS com oito estações simultâneas."""
import math
import os
import sys
import time
import tracemalloc
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import LoudnessMeter


def run():
    station_count = 8
    sample_rate = 48000
    block_frames = 480
    duration_s = float(os.environ.get("MGA_LUFS_BENCH_SECONDS", "6"))
    blocks = int(duration_s * sample_rate / block_frames)
    meters = [LoudnessMeter(sample_rate) for _ in range(station_count)]

    # Tom estéreo de 1 kHz, -20 dBFS de pico.
    # Resultado analítico após K-weighting em 48 kHz: aproximadamente -19.30 LUFS.
    phase = np.arange(block_frames, dtype=np.float64) / sample_rate
    mono = (0.1 * np.sin(2.0 * math.pi * 1000.0 * phase)).astype(np.float32)
    block = np.column_stack((mono, mono)).astype(np.float32, copy=False)
    original = block.copy()

    tracemalloc.start()
    before_current, before_peak = tracemalloc.get_traced_memory()
    cpu_start = time.process_time()
    wall_start = time.perf_counter()
    for _ in range(blocks):
        for meter in meters:
            meter.process(block)
    wall_elapsed = time.perf_counter() - wall_start
    cpu_elapsed = time.process_time() - cpu_start
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    expected_lufs = -19.30
    values = [m.short_term_lufs for m in meters]
    integrated = [m.integrated_lufs for m in meters]
    assert all(v is not None for v in values), "Short-term LUFS ausente."
    assert all(v is not None for v in integrated), "Integrated LUFS ausente."
    errors = [abs(v - expected_lufs) for v in values]
    assert max(errors) <= 0.35, f"Erro acima de 0.35 LU: {values}"
    assert max(values) - min(values) <= 0.01, "Estações idênticas divergiram."
    assert max(abs(v - expected_lufs) for v in integrated) <= 0.35, f"Integrated fora da referência: {integrated}"
    assert np.array_equal(block, original), "O medidor modificou o áudio de entrada."

    cpu_per_station_second = cpu_elapsed / (duration_s * station_count)
    assert cpu_per_station_second < 1.0, (
        f"CPU excessiva: {cpu_per_station_second:.3f} s de CPU por estação-segundo."
    )
    python_peak_mb = max(0, peak - before_peak) / (1024 * 1024)
    assert python_peak_mb < 32.0, f"Pico de memória Python excessivo: {python_peak_mb:.2f} MB."

    print("LUFS_EIGHT_STATIONS: PASS")
    print(f"stations={station_count}; duration_s={duration_s:.1f}; blocks_per_station={blocks}")
    print(f"reference_lufs={expected_lufs:.2f}; measured_min={min(values):.2f}; measured_max={max(values):.2f}")
    print(f"max_abs_error_lu={max(errors):.3f}; integrated_min={min(integrated):.2f}; integrated_max={max(integrated):.2f}")
    print(f"cpu_seconds={cpu_elapsed:.3f}; wall_seconds={wall_elapsed:.3f}; cpu_seconds_per_station_second={cpu_per_station_second:.4f}")
    print(f"python_memory_current_mb={max(0,current-before_current)/(1024*1024):.3f}; python_memory_peak_mb={python_peak_mb:.3f}")


if __name__ == "__main__":
    run()
