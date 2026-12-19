import http.client
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import alerts
import engine
import servers


def ogg_page(flags, granule, body=b"x" * 10):
    return (b"OggS" + bytes([0, flags]) + granule.to_bytes(8, "little", signed=True)
            + b"\x01\x00\x00\x00" + b"\x00\x00\x00\x00" + b"\x00\x00\x00\x00" + bytes([1, len(body)]) + body)


class WavRotationTests(unittest.TestCase):
    def test_recording_is_split_before_wav_limit(self):
        d = engine.Destination.__new__(engine.Destination)
        d.id, d.cfg, d.running = "t", {"name": "T"}, False
        d._record_lock, d._plock, d._proc = threading.Lock(), threading.Lock(), None
        d._recorder = d.recording_path = None
        d.events = []
        d.event = lambda kind, msg: d.events.append((kind, msg))
        d.recording_error = d.recording_started_at = None
        d._respawn_ev = threading.Event()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(engine, "RECORD_SEGMENT_BYTES", 4000), \
                mock.patch.object(engine, "_register_recording"), \
                mock.patch.object(engine, "_unregister_recording"), \
                mock.patch.object(engine, "_remember_recording"):
            path = os.path.join(tmp, "rec.wav")
            d.running = True
            d.start_recording(path)
            for _ in range(5):
                d.write(b"\0" * 3000)
            d.stop_recording()
            names = sorted(os.listdir(tmp))
            self.assertEqual(names, ["rec.wav", "rec_002.wav", "rec_003.wav"][:len(names)])
            self.assertGreaterEqual(len(names), 3)
            self.assertIsNone(d.recording_error)


class OggHeaderTests(unittest.TestCase):
    def test_keeps_only_header_pages(self):
        h = servers._OggHeaders()
        stream = ogg_page(2, 0) + ogg_page(0, 0) + ogg_page(0, 960) + ogg_page(0, 1920)
        for i in range(0, len(stream), 7):          # entrega em pedaços arbitrários
            h.feed(stream[i:i + 7])
        self.assertTrue(h.done)
        self.assertEqual(h.head, ogg_page(2, 0) + ogg_page(0, 0))

    def test_new_bos_resets_headers(self):
        h = servers._OggHeaders()
        h.feed(ogg_page(2, 0) + ogg_page(0, 960))
        h.feed(ogg_page(2, 0, b"y" * 10))
        self.assertFalse(h.done)
        self.assertEqual(h.head, ogg_page(2, 0, b"y" * 10))


class InternalServerTests(unittest.TestCase):
    def test_late_ogg_listener_gets_headers_and_slow_listener_is_dropped(self):
        srv = servers.InternalStreamServer("127.0.0.1", 0, "/s", 5, "opus", "T", 64).start()
        try:
            head = ogg_page(2, 0) + ogg_page(0, 0)
            srv.publish(head + ogg_page(0, 960))
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3)
            conn.request("GET", "/s")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(len(head)), head)
            conn.close()
            slow = servers.queue.Queue(maxsize=2)
            with srv._lock:
                srv._clients.add(slow)
            for _ in range(4):
                srv.publish(b"abcd")
            items = []
            while not slow.empty():
                items.append(slow.get_nowait())
            self.assertIs(items[0], None)   # o ouvinte lento é desconectado
        finally:
            srv.close()


class HeaderAndMailTests(unittest.TestCase):
    def test_newlines_in_station_fields_cannot_inject_headers(self):
        sent = []

        class FakeSock:
            def sendall(self, data):
                sent.append(data)

            def recv(self, n):
                return b"HTTP/1.1 200 OK\r\n\r\n"

            def settimeout(self, t):
                pass

            def close(self):
                pass
        cfg = dict(server_type="icecast", host="h", port=8000, format="mp3", bitrate=128, samplerate=44100,
                   channels=2, password="p", station_name="A\r\nX-Evil: 1", genre="g\nh",
                   description="d\r\n\r\nGET /", url="u")
        with mock.patch("socket.create_connection", return_value=FakeSock()):
            servers.connect_source(cfg)
        text = sent[0].decode()
        self.assertNotIn("\r\nX-Evil", text)
        self.assertEqual(text.count("\r\n\r\n"), 1)

    def test_plain_smtp_login_is_refused(self):
        cfg = dict(smtp_host="h", mail_to="a@b.c", smtp_security="none", smtp_user="u", smtp_pass="p")
        with self.assertRaises(ValueError):
            alerts.send_email(cfg, "s", "b")



class VuPeakAccumulationTests(unittest.TestCase):
    def test_peak_between_ui_reads_is_not_lost(self):
        import threading as th
        d = engine.Destination.__new__(engine.Destination)
        d._vu_lock, d._vu_peak = th.Lock(), [-90.0, -90.0]
        for lv in ([-30.0, -31.0], [-6.0, -9.0], [-40.0, -40.0]):    # o pico fica no meio
            d._note_vu_peak(lv)
        self.assertEqual(d.consume_vu_peak(), [-6.0, -9.0])
        self.assertEqual(d.consume_vu_peak(), [-90.0, -90.0])           # leitura zera o acumulador

    def test_engine_main_meter_accumulates(self):
        import threading as th
        e = engine.Engine.__new__(engine.Engine)
        e._vu_lock, e._vu_in, e._vu_out = th.Lock(), [-90.0] * 2, [-90.0] * 2
        e._note_main_peak([-20.0, -25.0], None)
        e._note_main_peak([-35.0, -10.0], None)
        e._note_main_peak(None, [-3.0, -4.0])
        self.assertEqual(e.consume_vu(), ([-20.0, -10.0], [-3.0, -4.0]))


class WinampScalingTests(unittest.TestCase):
    def test_passthrough_is_symmetric_and_rounded(self):
        import types
        import numpy as np
        import winamp_dsp
        plugin = winamp_dsp.WinampPlugin.__new__(winamp_dsp.WinampPlugin)
        plugin.mod = types.SimpleNamespace(contents=types.SimpleNamespace(ModifySamples=lambda *a: 0))
        x = np.array([[1.0, -1.0], [0.3, -0.3], [0.123456, 0.0]], dtype=np.float32)
        y = plugin.process(x, 48000)
        self.assertEqual(float(y[0, 0]), 1.0)                      # antes: 0.99997 (escala 32767/32768)
        self.assertLessEqual(float(np.max(np.abs(y - x))), 0.5 / 32767 + 1e-7)   # antes: até 1/32767 (truncava)


if __name__ == "__main__":
    unittest.main()


class PluginPoolTests(unittest.TestCase):
    def test_gui_uses_dedicated_io_pool_and_never_blocks_on_editor(self):
        import re
        src = open(os.path.join(os.path.dirname(__file__), "..", "app_gui.py"), encoding="utf-8").read()
        self.assertNotIn("QThreadPool.globalInstance().start(", src)      # nada concorre com o pool global
        self.assertIn("_IO_POOL = QThreadPool()", src)
        body = src[src.index("    def _vst_edit(self):"):src.index("    def _vst_move(self")]
        self.assertIn("_run_bg(", body)                                    # show_editor fora da thread gráfica
        self.assertNotIn("self.chain.show_editor(i)\n        except", body)
        self.assertIn("_station_vst_pending_editor", src)                  # duplo clique enfileirado, não ignorado
