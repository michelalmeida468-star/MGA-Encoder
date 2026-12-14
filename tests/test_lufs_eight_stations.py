"""Teste de precisão e carga do LUFS com oito estações simultâneas."""
import math
import concurrent.futures
import ctypes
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


def process_rss_mb():
    if sys.platform == "win32":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)
            ]
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        if ok:
            return counters.WorkingSetSize / (1024 * 1024), counters.PeakWorkingSetSize / (1024 * 1024)
    return None, None


def run():
    station_count = 8
    sample_rate = 48000
    block_frames = 480
    duration_s = float(os.environ.get("MGA_LUFS_BENCH_SECONDS", "6"))
    blocks = int(duration_s * sample_rate / block_frames)
    meters = [LoudnessMeter(sample_rate) for _ in range(station_count)]

    # Tom estéreo de 1 kHz, -20 dBFS de pico.
    # Referência analítica independente: resposta em frequência dos filtros K-weighting.
    phase = np.arange(block_frames, dtype=np.float64) / sample_rate
    mono = (0.1 * np.sin(2.0 * math.pi * 1000.0 * phase)).astype(np.float32)
    block = np.column_stack((mono, mono)).astype(np.float32, copy=False)
    original = block.copy()

    # Aquece SciPy, buffers e os oito workers antes da medição. Assim,
    # o pico contabilizado representa o processamento contínuo, não a carga
    # inicial do importador e a criação das threads do benchmark.
    for meter in meters:
        meter.process(block)
    for meter in meters:
        meter.reset()

    def station_worker(meter):
        for _ in range(blocks):
            meter.process(block)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=station_count)
    warmup = [pool.submit(lambda: None) for _ in range(station_count)]
    for future in warmup:
        future.result()

    tracemalloc.start()
    before_current, before_peak = tracemalloc.get_traced_memory()
    rss_before, rss_peak_before = process_rss_mb()
    cpu_start = time.process_time()
    wall_start = time.perf_counter()

    # Oito workers independentes executam ao mesmo tempo, como no motor real.
    try:
        futures = [pool.submit(station_worker, meter) for meter in meters]
        for future in futures:
            future.result()
    finally:
        pool.shutdown(wait=True)

    wall_elapsed = time.perf_counter() - wall_start
    cpu_elapsed = time.process_time() - cpu_start
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_after, rss_peak_after = process_rss_mb()

    omega = 2.0 * math.pi * 1000.0 / sample_rate
    z1 = complex(math.cos(-omega), math.sin(-omega))
    z2 = z1 * z1
    sb0, sb1, sb2, sa1, sa2 = LoudnessMeter.SHELF
    hb0, hb1, hb2, ha1, ha2 = LoudnessMeter.RLB
    shelf_h = (sb0 + sb1*z1 + sb2*z2) / (1.0 + sa1*z1 + sa2*z2)
    rlb_h = (hb0 + hb1*z1 + hb2*z2) / (1.0 + ha1*z1 + ha2*z2)
    expected_energy = 2.0 * (0.1**2 / 2.0) * abs(shelf_h * rlb_h)**2
    expected_lufs = -0.691 + 10.0 * math.log10(expected_energy)
    values = [m.short_term_lufs for m in meters]
    integrated = [m.integrated_lufs for m in meters]
    assert all(v is not None for v in values), "Short-term LUFS ausente."
    assert all(v is not None for v in integrated), "Integrated LUFS ausente."
    errors = [abs(v - expected_lufs) for v in values]
    assert max(errors) <= 0.10, f"Erro acima de 0.35 LU: {values}"
    assert max(values) - min(values) <= 0.01, "Estações idênticas divergiram."
    assert max(abs(v - expected_lufs) for v in integrated) <= 0.10, f"Integrated fora da referência: {integrated}"
    assert np.array_equal(block, original), "O medidor modificou o áudio de entrada."

    realtime_factor = wall_elapsed / duration_s
    assert realtime_factor < 1.5, (
        f"Oito estações não acompanharam o tempo real: {realtime_factor:.2f}x a duração do áudio."
    )
    cpu_cores_used = cpu_elapsed / wall_elapsed if wall_elapsed else 0.0
    python_peak_mb = max(0, peak - before_peak) / (1024 * 1024)
    assert python_peak_mb < 32.0, f"Pico de memória Python excessivo: {python_peak_mb:.2f} MB."
    if rss_before is not None and rss_after is not None:
        rss_growth_mb = max(0.0, rss_after - rss_before)
        rss_peak_mb = max(rss_peak_before or 0.0, rss_peak_after or 0.0)
        assert rss_growth_mb < 64.0, f"Crescimento de RAM do processo excessivo: {rss_growth_mb:.2f} MB."
    else:
        rss_growth_mb = None
        rss_peak_mb = None

    print("LUFS_EIGHT_STATIONS: PASS")
    print(f"stations={station_count}; duration_s={duration_s:.1f}; blocks_per_station={blocks}")
    print(f"reference_lufs={expected_lufs:.2f}; measured_min={min(values):.2f}; measured_max={max(values):.2f}")
    print(f"max_abs_error_lu={max(errors):.3f}; integrated_min={min(integrated):.2f}; integrated_max={max(integrated):.2f}")
    print(f"cpu_seconds={cpu_elapsed:.3f}; wall_seconds={wall_elapsed:.3f}; realtime_factor={realtime_factor:.3f}x; cpu_cores_used={cpu_cores_used:.3f}")
    print(f"python_memory_current_mb={max(0,current-before_current)/(1024*1024):.3f}; python_memory_peak_mb={python_peak_mb:.3f}; process_rss_growth_mb={rss_growth_mb}; process_peak_rss_mb={rss_peak_mb}")


if __name__ == "__main__":
    run()
