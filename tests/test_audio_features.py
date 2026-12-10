"""Testes dos novos recursos de processamento e transmissão."""
import socket
import unittest

import numpy as np

from dsp import PRESETS, _TubeStage
from servers import ICECAST, InternalStreamServer, _protocol_type
from settings import DEST_DEFAULTS


class TubeCharacterTests(unittest.TestCase):
    def test_three_valve_presets_are_available(self):
        names = (
            "MGA | Valvulado Suave",
            "MGA | Valvulado para Locução",
            "MGA | Valvulado de Estúdio",
        )
        for name in names:
            self.assertIn(name, PRESETS)
            self.assertGreater(PRESETS[name][1]["tube_mix"], 0)

    def test_tube_stage_adds_controlled_harmonics(self):
        stage = _TubeStage(drive=1.7, mix=0.25, asymmetry=0.04)
        x = np.tile(np.linspace(-0.8, 0.8, 2048, dtype=np.float32)[:, None], (1, 2))
        y = stage.process(x)
        self.assertEqual(y.shape, x.shape)
        self.assertTrue(np.isfinite(y).all())
        self.assertGreater(float(np.max(np.abs(y - x))), 1e-5)


class ServerFeatureTests(unittest.TestCase):
    def test_radioboss_cloud_uses_icecast_protocol(self):
        self.assertEqual(_protocol_type("radioboss_cloud"), ICECAST)

    def test_station_reconnect_defaults(self):
        self.assertTrue(DEST_DEFAULTS["auto_reconnect"])
        self.assertEqual(DEST_DEFAULTS["reconnect_interval"], 5)

    def test_internal_server_streams_audio_to_listener(self):
        server = InternalStreamServer("127.0.0.1", 0, "/stream", 2, "mp3", "Rádio de Teste", 128)
        server.start()
        client = None
        try:
            client = socket.create_connection(("127.0.0.1", server.port), timeout=3)
            client.settimeout(3)
            client.sendall(b"GET /stream HTTP/1.0\r\nHost: localhost\r\n\r\n")
            response = b""
            while b"\r\n\r\n" not in response:
                response += client.recv(1024)
            self.assertIn(b"200 OK", response)
            server.publish(b"audio-test-frame")
            payload = client.recv(64)
            self.assertIn(b"audio-test-frame", payload)
            self.assertEqual(server.listener_count, 1)
        finally:
            if client is not None:
                client.close()
            server.close()


if __name__ == "__main__":
    unittest.main()
