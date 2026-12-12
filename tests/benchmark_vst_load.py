"""Teste de carga multistação do transporte VST do MGA Encoder.

Modo padrão usa o efeito interno builtin: para medir transporte, processos auxiliares,
concorrência e prazos sem depender de plugins comerciais. Para testar plugins reais:
  python tests/benchmark_vst_load.py --vst2 "C:\\Plugins\\efeito.dll"
  python tests/benchmark_vst_load.py --vst3 "C:\\Plugins\\Efeito.vst3"
Os caminhos reais são necessários para validar CPU/latência do plugin específico.
"""
import argparse
import concurrent.futures
import json
import os
import statistics
import sys
import threading
import time
from pathlib import Path

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import vstchain

# Garante que cada auxiliar execute o despachante real do aplicativo (main.py),
# mesmo quando o benchmark é iniciado a partir da pasta tests.
vstchain.VstChain.host_cmd = [sys.executable, str(ROOT / "main.py")]



SR = 48000
BLOCK = 480                         # 10 ms por bloco
BLOCK_SECONDS = BLOCK / SR
STATION_COUNTS = (1, 2, 4, 8)


def percentile(values, p):
    return float(np.percentile(np.asarray(values, dtype=np.float64), p)) if values else 0.0


def tree_usage(proc):
    cpu = proc.cpu_times().user + proc.cpu_times().system
    rss = proc.memory_info().rss
    try:
        children = proc.children(recursive=True)
    except (psutil.Error, OSError):
        children = []
    for child in children:
        try:
            t = child.cpu_times()
            cpu += t.user + t.system
            rss += child.memory_info().rss
        except (psutil.Error, OSError):
            pass
    return cpu, rss


def run_case(stations, plugin_path, duration, mode, plugins_per_station=1):
    chains = []
    errors = []
    for index in range(stations):
        chain = vstchain.VstChain()
        try:
            for _ in range(plugins_per_station):
                chain.add(plugin_path)
            if not chain.active():
                raise RuntimeError("cadeia não ficou ativa após carregar plugin")
            chains.append(chain)
        except Exception as exc:
            errors.append("estação {}: {}".format(index + 1, exc))
            chain.close()
            break
    if errors:
        for chain in chains:
            chain.close()
        return {"stations": stations, "plugins_per_station": plugins_per_station,
                "mode": mode, "status": "falhou ao carregar",
                "errors": errors}

    stop = threading.Event()
    lock = threading.Lock()
    latencies = [[] for _ in chains]
    late = [0 for _ in chains]
    failures = [0 for _ in chains]
    processed = [0 for _ in chains]
    invalid = [0 for _ in chains]
    source = (np.sin(2 * np.pi * 440 * np.arange(BLOCK, dtype=np.float32) / SR) * 0.1)
    source = np.column_stack((source, source)).astype(np.float32)
    proc = psutil.Process(os.getpid())
    cpu_start, rss_start = tree_usage(proc)
    cpu_samples = []
    rss_peak = rss_start

    def monitor():
        nonlocal rss_peak
        previous_cpu, previous_time = tree_usage(proc)[0], time.perf_counter()
        while not stop.wait(0.5):
            now = time.perf_counter()
            current_cpu, rss = tree_usage(proc)
            elapsed = max(now - previous_time, 1e-6)
            cpu_samples.append(max(0.0, (current_cpu - previous_cpu) / elapsed * 100.0))
            rss_peak = max(rss_peak, rss)
            previous_cpu, previous_time = current_cpu, now

    def worker(index, chain):
        deadline = time.perf_counter()
        end = deadline + duration
        while time.perf_counter() < end and not stop.is_set():
            started = time.perf_counter()
            try:
                output = chain.process(source, SR)
                elapsed = time.perf_counter() - started
                latencies[index].append(elapsed * 1000.0)
                processed[index] += 1
                if elapsed > BLOCK_SECONDS:
                    late[index] += 1
                if output.shape != source.shape or not np.isfinite(output).all():
                    invalid[index] += 1
                if not chain.last_process_ok:
                    failures[index] += 1
            except Exception:
                failures[index] += 1
            deadline += BLOCK_SECONDS
            remaining = deadline - time.perf_counter()
            if remaining > 0:
                time.sleep(remaining)
            else:
                # Não tenta compensar atraso com uma rajada de blocos: conta deadline perdida.
                late[index] += 1
                deadline = time.perf_counter()

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=stations) as pool:
        futures = [pool.submit(worker, i, chain) for i, chain in enumerate(chains)]
        for future in futures:
            future.result()
    elapsed_total = time.perf_counter() - started
    stop.set()
    monitor_thread.join(timeout=2)
    cpu_end, rss_end = tree_usage(proc)
    all_latencies = [value for group in latencies for value in group]
    total_blocks = sum(processed)
    total_late = sum(late)
    total_failures = sum(failures)
    result = {
        "stations": stations, "plugins_per_station": plugins_per_station,
        "total_plugin_instances": stations * plugins_per_station,
        "mode": mode, "status": "concluído",
        "duration_seconds": round(elapsed_total, 2),
        "blocks_processed": total_blocks,
        "blocks_expected_approx": int(duration / BLOCK_SECONDS) * stations,
        "audio_failures": total_failures,
        "invalid_audio_blocks": sum(invalid),
        "late_blocks": total_late,
        "late_percent": round(100.0 * total_late / max(total_blocks, 1), 3),
        "latency_ms": {
            "p50": round(percentile(all_latencies, 50), 3),
            "p95": round(percentile(all_latencies, 95), 3),
            "p99": round(percentile(all_latencies, 99), 3),
            "max": round(max(all_latencies, default=0.0), 3),
            "audio_budget": round(BLOCK_SECONDS * 1000.0, 3),
        },
        "cpu_process_tree_avg_percent": round((cpu_end - cpu_start) / max(elapsed_total, 1e-6) * 100.0, 2),
        "cpu_process_tree_peak_sample_percent": round(max(cpu_samples, default=0.0), 2),
        "memory_start_mb": round(rss_start / 1048576, 2),
        "memory_end_mb": round(rss_end / 1048576, 2),
        "memory_peak_sample_mb": round(rss_peak / 1048576, 2),
        "per_station": [
            {"station": i + 1, "blocks": processed[i], "late_blocks": late[i],
             "timeouts": chains[i].process_timeouts,
             "latency_p95_ms": round(percentile(latencies[i], 95), 3)}
            for i in range(stations)
        ],
    }
    for chain in chains:
        chain.close()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vst2", help="caminho de plugin VST2 DLL")
    parser.add_argument("--vst3", help="caminho de plugin VST3")
    parser.add_argument("--duration", type=float, default=20.0, help="segundos por quantidade de estações")
    parser.add_argument("--plugins-per-station", type=int, default=1,
                        help="instâncias de plugin encadeadas em cada estação (útil para estresse sintético)")
    parser.add_argument("--output", default="vst_load_results.json")
    parser.add_argument("--mode", choices=("all", "vst2", "vst3", "transport"), default="all")
    args = parser.parse_args()

    scenarios = []
    if args.mode in ("all", "transport"):
        scenarios.append(("builtin:0.0", "transporte_sintetico"))
    if args.mode in ("all", "vst2") and args.vst2:
        scenarios.append((args.vst2, "VST2_real"))
    if args.mode in ("all", "vst3") and args.vst3:
        scenarios.append((args.vst3, "VST3_real"))
    if args.plugins_per_station < 1 or args.plugins_per_station > 16:
        parser.error("--plugins-per-station deve ficar entre 1 e 16")
    if not scenarios:
        parser.error("informe --vst2/--vst3 ou use --mode transport")

    results = []
    for plugin, mode in scenarios:
        for count in STATION_COUNTS:
            print("Iniciando {} com {} estação(ões)".format(mode, count), flush=True)
            results.append(run_case(count, plugin, args.duration, mode, args.plugins_per_station))

    report = {
        "sample_rate": SR, "block_frames": BLOCK,
        "block_budget_ms": round(BLOCK_SECONDS * 1000.0, 3),
        "plugins_per_station": args.plugins_per_station,
        "note": "O cenário transporte_sintetico valida o transporte IPC e o encadeamento de instâncias sintéticas; não substitui plugins VST2/VST3 reais.",
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    if any(item["status"] != "concluído" or item.get("audio_failures", 0) or
           item.get("invalid_audio_blocks", 0) for item in results):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
