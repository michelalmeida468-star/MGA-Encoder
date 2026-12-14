"""Benchmark de oito transmissões reais do motor MGA com DSP global suspenso.

Executa oito Destination reais, oito processos FFmpeg MP3, oito servidores internos
HTTP e oito clientes ouvintes. O áudio sintético entra pelo mesmo distribuidor usado
pelo motor; cada estação mantém seu DSP próprio ativo. Não usa VST comercial nem
servidores Icecast externos.
"""
import argparse
import http.client
import json
import math
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine import Destination, Engine, INT_SR


BLOCK_FRAMES = 480
BLOCK_SECONDS = BLOCK_FRAMES / INT_SR
STATION_COUNT = 8


def process_tree_usage(root):
    """Retorna CPU, RSS, memória privada (USS) e detalhamento por processo.

    No Windows, somar RSS pode contar páginas compartilhadas repetidamente.
    USS aproxima a memória que seria liberada se cada processo fosse encerrado.
    """
    cpu_seconds = 0.0
    rss_bytes = 0
    private_bytes = 0
    details = []
    processes = [root]
    try:
        processes.extend(root.children(recursive=True))
    except (psutil.Error, OSError):
        pass
    for proc in processes:
        try:
            times = proc.cpu_times()
            cpu_seconds += times.user + times.system
            mem = proc.memory_info()
            rss = int(mem.rss)
            try:
                full = proc.memory_full_info()
                private = int(getattr(full, "uss", 0) or getattr(full, "private", 0) or rss)
            except (psutil.Error, OSError, AttributeError):
                private = rss
            rss_bytes += rss
            private_bytes += private
            try:
                name = proc.name()
            except (psutil.Error, OSError):
                name = "processo"
            details.append({
                "pid": proc.pid,
                "name": name,
                "rss_mb": round(rss / 1048576, 2),
                "private_mb": round(private / 1048576, 2),
            })
        except (psutil.Error, OSError):
            continue
    return cpu_seconds, rss_bytes, private_bytes, details


class Listener:
    def __init__(self, port, mount):
        self.port = port
        self.mount = mount
        self.bytes_received = 0
        self.error = None
        self.stop = threading.Event()
        self.conn = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.conn = conn
        try:
            conn.request("GET", self.mount)
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError("HTTP {}".format(response.status))
            while not self.stop.is_set():
                chunk = response.read(8192)
                if not chunk:
                    break
                self.bytes_received += len(chunk)
        except Exception as exc:
            if not self.stop.is_set():
                self.error = str(exc)
        finally:
            conn.close()

    def close(self):
        self.stop.set()
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
        self.thread.join(timeout=2.0)


def percentile(values, p):
    return float(np.percentile(np.asarray(values, dtype=np.float64), p)) if values else 0.0


def run_benchmark(ffmpeg, duration, base_port, output_path, require_vst2=False):
    engine = None
    destinations = []
    listeners = []
    monitor_stop = threading.Event()
    cpu_samples = []
    rss_samples = []
    private_samples = []
    peak_private_processes = []
    monitor_errors = []
    root_proc = psutil.Process(os.getpid())
    cpu_start = rss_start = private_start = 0
    cpu_end = rss_end = private_end = 0
    end_processes = []
    started = None
    deadline_misses = 0
    sent_blocks = 0
    dispatch_times = []
    report = {}

    with tempfile.TemporaryDirectory(prefix="mga-eight-stations-") as temp_dir:
        try:
            engine = Engine(ffmpeg_path=ffmpeg, event_log=str(Path(temp_dir) / "events.log"))
            engine.process_when_idle = False
            # editor_open é consultado pelo motor; não deve ser sobrescrito.
            if engine._should_process_global():
                raise RuntimeError("A cadeia global não está suspensa no início do ensaio.")

            for index in range(STATION_COUNT):
                port = base_port + index
                cfg = {
                    "id": "stress-{:02d}".format(index + 1),
                    "name": "Estação de teste {:02d}".format(index + 1),
                    "server_type": "internal",
                    "host": "127.0.0.1",
                    "bind_host": "127.0.0.1",
                    "port": port,
                    "mount": "/stream",
                    "max_listeners": 4,
                    "format": "mp3",
                    "bitrate": 128,
                    "samplerate": INT_SR,
                    "channels": 2,
                    "station_name": "MGA Stress {:02d}".format(index + 1),
                    "auto_reconnect": True,
                    "reconnect_interval": 1,
                    "audio_source_mode": "shared",
                    "station_dsp_enabled": True,
                    "station_dsp_preset": "MGA | Equilíbrio",
                    "processing_bypass": False,
                }
                destination = Destination(engine, cfg)
                engine.dests[destination.id] = destination
                destination.start()
                if require_vst2:
                    chain = destination.station_vst
                    if chain is None or not chain.active():
                        raise RuntimeError("{} não carregou o MGA Processador VST2.".format(destination.id))
                    if len(chain.items) != 1 or chain.items[0].get("name", "").casefold() != "mga processador":
                        raise RuntimeError("{} não está usando exatamente uma instância do MGA Processador.".format(destination.id))
                destinations.append(destination)

            for destination in destinations:
                deadline = time.monotonic() + 10.0
                while not destination.connected and time.monotonic() < deadline:
                    time.sleep(0.05)
                if not destination.connected:
                    raise RuntimeError("{} não conectou ao servidor interno: {}".format(
                        destination.id, destination.status
                    ))
                listeners.append(Listener(destination.cfg["port"], destination.cfg["mount"]))

            for destination in destinations:
                deadline = time.monotonic() + 10.0
                while (destination._local_server is None or
                       destination._local_server.listener_count < 1) and time.monotonic() < deadline:
                    time.sleep(0.05)
                if destination._local_server is None or destination._local_server.listener_count < 1:
                    raise RuntimeError("O ouvinte HTTP não conectou em {}".format(destination.id))

            source_index = np.arange(BLOCK_FRAMES, dtype=np.float32)
            phase = 2.0 * math.pi * 997.0 * source_index / INT_SR
            base_wave = (np.sin(phase) * 0.12).astype(np.float32)
            source = np.column_stack((base_wave, base_wave)).astype(np.float32)

            cpu_start, rss_start, private_start, _ = process_tree_usage(root_proc)
            monitor_start = time.perf_counter()

            def monitor():
                previous_cpu = process_tree_usage(root_proc)[0]
                previous_time = time.perf_counter()
                while not monitor_stop.wait(0.5):
                    now = time.perf_counter()
                    current_cpu, rss, private, details = process_tree_usage(root_proc)
                    elapsed = max(now - previous_time, 1e-6)
                    cpu_samples.append(max(0.0, (current_cpu - previous_cpu) / elapsed * 100.0))
                    rss_samples.append(rss / (1024.0 * 1024.0))
                    private_mb = private / (1024.0 * 1024.0)
                    private_samples.append(private_mb)
                    if private_mb >= max(private_samples):
                        peak_private_processes[:] = details
                    previous_cpu, previous_time = current_cpu, now

            monitor_thread = threading.Thread(target=monitor, name="MGA-Stress-Monitor", daemon=True)
            monitor_thread.start()

            started = time.perf_counter()
            end = started + duration
            next_deadline = started
            while time.perf_counter() < end:
                if engine._should_process_global():
                    raise RuntimeError("A cadeia global foi reativada durante o teste.")
                # Mantém o relógio de captura atualizado para impedir que o worker
                # de ociosidade injete blocos de silêncio sobre a fonte sintética.
                engine._last_audio = engine._clock = time.time()
                block_started = time.perf_counter()
                Engine._dispatch_station_audio(engine, source, streaming=True)
                dispatch_times.append((time.perf_counter() - block_started) * 1000.0)
                sent_blocks += 1
                next_deadline += BLOCK_SECONDS
                remaining = next_deadline - time.perf_counter()
                if remaining > 0:
                    time.sleep(remaining)
                else:
                    deadline_misses += 1
                    # Não dispara rajada de recuperação; mantém o relógio de áudio real.
                    next_deadline = time.perf_counter()

            elapsed = time.perf_counter() - started
            monitor_stop.set()
            monitor_thread.join(timeout=3.0)
            cpu_end, rss_end, private_end, end_processes = process_tree_usage(root_proc)

            # Dá tempo para FFmpeg esvaziar o último bloco e para os ouvintes lerem os dados.
            time.sleep(1.0)
            station_results = []
            for index, destination in enumerate(destinations):
                listener = listeners[index]
                station_results.append({
                    "station": destination.cfg["name"],
                    "connected": bool(destination.connected),
                    "status": destination.status,
                    "blocks_enqueued": sent_blocks,
                    "queue_drops": int(destination._shared_audio_drops),
                    "audio_queue_capacity_blocks": int(destination._shared_audio_q.maxsize) if destination._shared_audio_q else 0,
                    "audio_queue_peak_blocks": int(destination._shared_audio_queue_peak),
                    "audio_queue_peak_ms": round(destination._shared_audio_queue_peak * BLOCK_SECONDS * 1000.0, 2),
                    "encoder_alive": bool(destination._proc and destination._proc.p.poll() is None),
                    "encoder_failed": bool(destination._proc.failed) if destination._proc else True,
                    "encoded_bytes_sent": int(destination.bytes_sent),
                    "encoded_queue_depth": destination._out_q.qsize() if destination._out_q else None,
                    "listener_bytes_received": int(listener.bytes_received),
                    "listener_error": listener.error,
                    "reconnects": int(destination.reconnects),
                    "station_dsp_active": bool(destination.station_processor.active()),
                    "station_vst_instances": len(destination.cfg.get("station_vst_plugins", []) or []),
                    "stage_timings": destination.performance_profiler.snapshot(),
                })

            cpu_core_avg = (cpu_end - cpu_start) / max(elapsed, 1e-6) * 100.0
            cpu_machine_avg = cpu_core_avg / max(psutil.cpu_count(logical=True) or 1, 1)
            report = {
                "status": "completed",
                "scenario": "8 destinos MGA + 8 FFmpeg MP3 + 8 servidores HTTP internos + 8 ouvintes" + (" + 8 hosts MGA Processador VST2" if require_vst2 else ""),
                "global_chain_suspended": not engine._should_process_global(),
                "station_dsp_enabled": True,
                "external_vst_tested": False,
                "mga_processador_vst2_tested": bool(require_vst2),
                "external_icecast_tested": False,
                "duration_seconds": round(elapsed, 2),
                "sample_rate_hz": INT_SR,
                "block_frames": BLOCK_FRAMES,
                "block_duration_ms": round(BLOCK_SECONDS * 1000.0, 3),
                "source_blocks_dispatched": sent_blocks,
                "source_deadline_misses": deadline_misses,
                "dispatch_latency_ms": {
                    "p50": round(percentile(dispatch_times, 50), 4),
                    "p95": round(percentile(dispatch_times, 95), 4),
                    "p99": round(percentile(dispatch_times, 99), 4),
                    "max": round(max(dispatch_times, default=0.0), 4),
                },
                "cpu": {
                    "process_tree_average_one_core_percent": round(cpu_core_avg, 2),
                    "process_tree_average_machine_percent": round(cpu_machine_avg, 2),
                    "process_tree_peak_sample_one_core_percent": round(max(cpu_samples, default=0.0), 2),
                    "logical_cpu_count": psutil.cpu_count(logical=True),
                },
                "memory": {
                    "process_tree_start_mb": round(rss_start / 1048576, 2),
                    "process_tree_end_mb": round(rss_end / 1048576, 2),
                    "process_tree_peak_sample_mb": round(max(rss_samples + [rss_end / 1048576], default=0.0), 2),
                    "process_tree_private_start_mb": round(private_start / 1048576, 2),
                    "process_tree_private_end_mb": round(private_end / 1048576, 2),
                    "process_tree_private_peak_sample_mb": round(max(private_samples + [private_end / 1048576], default=0.0), 2),
                    "private_memory_processes_at_peak": peak_private_processes,
                    "private_memory_processes_at_end": end_processes,
                    "measurement": "USS (memória privada) somada por processo; RSS apresentado apenas para comparação. USS evita dupla contagem de páginas compartilhadas quando suportado pelo Windows/psutil.",
                },
                "stability": {
                    "total_station_queue_drops": sum(item["queue_drops"] for item in station_results),
                    "max_station_audio_queue_depth_blocks": max((item["audio_queue_peak_blocks"] for item in station_results), default=0),
                    "max_station_audio_queue_depth_ms": max((item["audio_queue_peak_ms"] for item in station_results), default=0.0),
                    "total_audio_queue_capacity_mb": round(STATION_COUNT * 8 * BLOCK_FRAMES * 2 * 4 / 1048576, 3),
                    "encoder_failures": sum(1 for item in station_results if not item["encoder_alive"] or item["encoder_failed"]),
                    "disconnected_stations": sum(1 for item in station_results if not item["connected"]),
                    "stations_without_listener_data": sum(1 for item in station_results if item["listener_bytes_received"] <= 0),
                    "total_listener_bytes_received": sum(item["listener_bytes_received"] for item in station_results),
                },
                "stations": station_results,
                "notes": [
                    "Medição de execução real do motor Destination, DSP individual, processos FFmpeg e servidores internos.",
                    "Não inclui hardware real de captura, VST comercial, servidor Icecast/Shoutcast externo ou tráfego de internet.",
                    "CPU é reportada como percentual de um núcleo e como percentual normalizado pela quantidade de CPUs lógicas.",
                    "Tempos por etapa coletados no worker: dinâmica, limitador, métricas de entrada/saída, conversão PCM, escrita no stdin do FFmpeg e bloco total.",
                    "A escrita FFmpeg mede a chamada p.write(), incluindo flush e espera pelo lock do encoder; não mede codificação interna nem envio de rede.",
                    "A instrumentação usa perf_counter_ns e amostras limitadas; não altera amostras, parâmetros, ordem nem algoritmos do áudio.",
                    "RSS da árvore pode contar páginas compartilhadas mais de uma vez; use process_tree_private_peak_sample_mb (USS) como referência principal quando disponível.",
                    "O detalhamento por processo identifica se a memória está no programa principal ou nos processos FFmpeg.",
                ],
            }

            failures = []
            if deadline_misses > max(3, int(sent_blocks * 0.01)):
                failures.append("excesso de prazos perdidos na geração dos blocos")
            if any(item["queue_drops"] for item in station_results):
                failures.append("descarte de áudio em fila de estação")
            if any(not item["encoder_alive"] or item["encoder_failed"] for item in station_results):
                failures.append("falha ou encerramento de processo FFmpeg")
            if any(not item["connected"] or item["listener_bytes_received"] <= 0 for item in station_results):
                failures.append("estação sem conexão ou sem dados recebidos pelo ouvinte")
            if any(item["reconnects"] for item in station_results):
                failures.append("houve reconexão durante o teste")
            if engine._should_process_global():
                failures.append("cadeia global foi executada")
            if failures:
                report["status"] = "failed"
                report["failures"] = failures
        finally:
            monitor_stop.set()
            for listener in listeners:
                listener.close()
            if engine is not None:
                engine.close()

    Path(output_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    if report.get("status") != "completed":
        raise SystemExit(2)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg", default="ffmpeg.exe")
    parser.add_argument("--duration", type=float, default=60.0)
    parser.add_argument("--base-port", type=int, default=18760)
    parser.add_argument("--output", default="mga_eight_station_suspended_report.json")
    parser.add_argument("--require-vst2", action="store_true", help="Exige uma instância ativa do MGA Processador VST2 em cada estação.")
    args = parser.parse_args()
    if args.duration < 10 or args.duration > 600:
        parser.error("--duration deve ficar entre 10 e 600 segundos")
    if args.base_port < 1024 or args.base_port > 65000:
        parser.error("--base-port inválida")
    run_benchmark(args.ffmpeg, args.duration, args.base_port, args.output, require_vst2=args.require_vst2)


if __name__ == "__main__":
    main()
