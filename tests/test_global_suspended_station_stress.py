"""Stress test: shared audio must reach every station encoder with global DSP suspended."""
import threading
import time
import unittest
from types import SimpleNamespace

import numpy as np

from dsp import StageProfiler
from engine import Destination, Engine


class GlobalSuspendedStationStressTests(unittest.TestCase):
    STATIONS = 8
    BLOCKS = 1200
    FRAMES = 480
    SAMPLE_RATE = 48000
    BLOCK_SECONDS = FRAMES / SAMPLE_RATE

    def _make_station(self, station_index):
        station = Destination.__new__(Destination)
        station.id = f"stress-{station_index:02d}"
        station.cfg = {"audio_source_mode": "shared"}
        station.performance_profiler = StageProfiler()
        station.running = True
        station._shared_audio_q = None
        station._shared_audio_stop = None
        station._shared_audio_thread = None
        station._shared_audio_drops = 0
        station._shared_audio_last_drop_log = 0.0
        station.logs = []
        station.log = station.logs.append
        station.outputs = []
        station.output_lock = threading.Lock()
        station.received = threading.Event()
        station.gain = 0.50 + station_index * 0.05

        def process_station_audio(block, already_processed=False):
            return block * station.gain

        def write_encoder_input(pcm):
            with station.output_lock:
                station.outputs.append(pcm)
                if len(station.outputs) >= self.BLOCKS:
                    station.received.set()

        station.process_station_audio = process_station_audio
        station.write = write_encoder_input
        station._start_shared_audio_worker()
        return station

    def test_eight_simultaneous_encoders_receive_ordered_audio_with_global_chain_suspended(self):
        stations = [self._make_station(i) for i in range(self.STATIONS)]
        engine = Engine.__new__(Engine)
        engine.dests = {station.id: station for station in stations}
        engine.process_when_idle = False
        engine.chain = SimpleNamespace(editor_open=False)

        amplitudes = [0.10 + (i % 80) * 0.001 for i in range(self.BLOCKS)]
        started = time.perf_counter()
        next_deadline = started

        try:
            self.assertFalse(Engine._should_process_global(engine))
            for block_index, amplitude in enumerate(amplitudes):
                # Cada bloco tem um nível identificável; cada estação também aplica
                # um ganho exclusivo antes da fronteira de entrada do seu encoder.
                block = np.full((self.FRAMES, 2), amplitude, dtype=np.float32)
                self.assertFalse(Engine._should_process_global(engine))
                Engine._dispatch_station_audio(engine, block, streaming=True)
                next_deadline += self.BLOCK_SECONDS
                delay = next_deadline - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)

            for station in stations:
                self.assertTrue(
                    station.received.wait(5.0),
                    f"{station.id}: recebeu {len(station.outputs)} de {self.BLOCKS} blocos",
                )

            elapsed = time.perf_counter() - started
            for station_index, station in enumerate(stations):
                with station.output_lock:
                    received = list(station.outputs)
                self.assertEqual(
                    station._shared_audio_drops, 0,
                    f"{station.id}: houve descarte de blocos na fila",
                )
                self.assertEqual(
                    len(received), self.BLOCKS,
                    f"{station.id}: quantidade de blocos recebidos incorreta",
                )

                gain = station.gain
                for block_index, pcm in enumerate(received):
                    actual = np.frombuffer(pcm, dtype="<i2")
                    expected_value = np.asarray(
                        amplitudes[block_index] * gain * 32767.0
                    ).astype("<i2").item()
                    self.assertEqual(
                        actual.size, self.FRAMES * 2,
                        f"{station.id}, bloco {block_index}: tamanho PCM incorreto",
                    )
                    self.assertTrue(
                        np.all(actual == expected_value),
                        f"{station.id}, bloco {block_index}: áudio ausente, fora de ordem ou com ganho incorreto",
                    )

            self.assertFalse(Engine._should_process_global(engine))
            self.assertLess(
                elapsed, self.BLOCKS * self.BLOCK_SECONDS + 5.0,
                "O teste excedeu a janela de tempo real com margem de 5 segundos",
            )
        finally:
            for station in stations:
                station._stop_shared_audio_worker()


if __name__ == "__main__":
    unittest.main()
