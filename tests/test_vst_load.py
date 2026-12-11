"""Teste de carga IPC VST por estação, usando o efeito sintético interno do pluginhost.

Este teste mede o transporte, a serialização e o isolamento por processo. Não substitui
validação com DLLs VST2/VST3 comerciais instaladas no Windows.
"""
import json
import os
import statistics
import sys
import time
import unittest

import numpy as np
import psutil

from vstchain import VstChain


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "pluginhost.py")
SAMPLE_RATE = 48000
BLOCK_FRAMES = 256
BLOCK_DEADLINE_MS = BLOCK_FRAMES / SAMPLE_RATE * 1000.0
DURATION_SECONDS = float(os.environ.get("MGA_VST_LOAD_SECONDS", "1.5"))


def percentile(values, pct):
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), pct))


class VstLoadTests(unittest.TestCase):
    def test_simultaneous_station_load_1_2_4_8(self):
        parent = psutil.Process(os.getpid())
        source = (0.12 * np.sin(2 * np.pi * 997 *
                  np.arange(BLOCK_FRAMES, dtype=np.float32) / SAMPLE_RATE)).astype(np.float32)
        source = np.column_stack((source, source)).astype(np.float32)
        reports = []

        for station_count in (1, 2, 4, 8):
            chains = []
            try:
                for _ in range(station_count):
                    chain = VstChain()
                    chain.host_cmd = [sys.executable, HOST]
                    chain.add("builtin:6", enabled=True)
                    chains.append(chain)

                children = [psutil.Process(c._proc.pid) for c in chains if c._proc and c._proc.pid]
                tracked = [parent] + children
                cpu_before = sum(p.cpu_times().user + p.cpu_times().system
                                 for p in tracked if p.is_running())
                started = time.perf_counter()
                stop_at = started + DURATION_SECONDS
                latencies = []
                cycle_times = []
                blocks = 0
                invalid_blocks = 0
                while time.perf_counter() < stop_at:
                    cycle_start = time.perf_counter()
                    for chain in chains:
                        call_start = time.perf_counter()
                        output = chain.process(source)
                        latencies.append((time.perf_counter() - call_start) * 1000.0)
                        if output.shape != source.shape or not np.isfinite(output).all():
                            invalid_blocks += 1
                        blocks += 1
                    cycle_times.append((time.perf_counter() - cycle_start) * 1000.0)

                elapsed = time.perf_counter() - started
                cpu_after = sum(p.cpu_times().user + p.cpu_times().system
                                for p in tracked if p.is_running())
                cpu_pct_one_core = max(0.0, (cpu_after - cpu_before) / elapsed * 100.0)
                rss_mb = 0.0
                for proc in tracked:
                    try:
                        rss_mb += proc.memory_info().rss / (1024.0 * 1024.0)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                timeouts = sum(c.process_timeouts for c in chains)
                missed_cycles = sum(1 for ms in cycle_times if ms > BLOCK_DEADLINE_MS)
                report = {
                    "stations": station_count,
                    "duration_s": round(elapsed, 3),
                    "blocks_total": blocks,
                    "blocks_per_station": blocks // station_count,
                    "latency_ms_p50": round(percentile(latencies, 50), 3),
                    "latency_ms_p95": round(percentile(latencies, 95), 3),
                    "latency_ms_p99": round(percentile(latencies, 99), 3),
                    "latency_ms_max": round(max(latencies, default=0.0), 3),
                    "cycle_ms_p95": round(percentile(cycle_times, 95), 3),
                    "audio_deadline_ms": round(BLOCK_DEADLINE_MS, 3),
                    "cycles_over_audio_deadline": missed_cycles,
                    "timeouts": timeouts,
                    "invalid_blocks": invalid_blocks,
                    "cpu_percent_one_core_parent_plus_hosts": round(cpu_pct_one_core, 2),
                    "rss_mb_parent_plus_hosts": round(rss_mb, 2),
                }
                reports.append(report)
                print("MGA_VST_LOAD " + json.dumps(report, ensure_ascii=False, sort_keys=True))
                self.assertEqual(invalid_blocks, 0, f"Blocos inválidos com {station_count} estações")
                self.assertEqual(timeouts, 0, f"Timeouts VST com {station_count} estações")
            finally:
                for chain in chains:
                    chain.close()

        print("MGA_VST_LOAD_SUMMARY " + json.dumps(reports, ensure_ascii=False))
        self.assertEqual([r["stations"] for r in reports], [1, 2, 4, 8])


if __name__ == "__main__":
    unittest.main()
