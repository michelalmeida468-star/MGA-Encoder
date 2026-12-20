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
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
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
        root = os.path.join(os.path.dirname(__file__), "..")
        src = "".join(open(os.path.join(root, f), encoding="utf-8").read()
                      for f in ("app_gui.py", "ui_common.py", "dest_dialog.py", "main_ui.py", "main_stations.py", "main_vst.py"))
        self.assertNotIn("QThreadPool.globalInstance().start(", src)      # nada concorre com o pool global
        self.assertIn("_IO_POOL = QThreadPool()", src)
        body = src[src.index("    def _vst_edit(self):"):src.index("    def _vst_move(self")]
        self.assertIn("_run_bg(", body)                                    # show_editor fora da thread gráfica
        self.assertNotIn("self.chain.show_editor(i)\n        except", body)
        self.assertIn("_station_vst_pending_editor", src)                  # duplo clique enfileirado, não ignorado


@unittest.skipUnless(__import__("shutil").which("openssl"), "openssl não disponível")
class IcecastTlsTests(unittest.TestCase):
    def _server(self, tmp):
        import socket
        import ssl
        import subprocess
        crt, key = os.path.join(tmp, "c.pem"), os.path.join(tmp, "k.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                        "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
                       check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        seen = []

        def serve():
            try:
                c, _ = srv.accept()
                with ctx.wrap_socket(c, server_side=True) as t:
                    seen.append(t.recv(4096))
                    t.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            except Exception as exc:                      # cliente recusou o certificado
                seen.append(exc)
        threading.Thread(target=serve, daemon=True).start()
        return srv, crt, seen

    def cfg(self, port, tls):
        return dict(server_type="icecast", host="localhost", port=port, format="mp3", bitrate=128, samplerate=44100,
                    channels=2, password="segredo", tls=tls)

    def test_untrusted_certificate_is_refused(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            srv, _crt, _seen = self._server(tmp)
            with self.assertRaises(servers.ConnectError) as cm:
                servers.connect_source(self.cfg(srv.getsockname()[1], True))
            self.assertIn("certificado", str(cm.exception))
            srv.close()

    def test_trusted_certificate_connects_and_encrypts_password(self):
        import ssl
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            srv, crt, seen = self._server(tmp)
            real = ssl.create_default_context
            with mock.patch("ssl.create_default_context", lambda *a, **k: real(cafile=crt)):
                sock = servers.connect_source(self.cfg(srv.getsockname()[1], True))
            self.assertTrue(hasattr(sock, "cipher") and sock.cipher())
            sock.close()
            time.sleep(0.2)
            self.assertIn(b"Authorization: Basic", seen[0])
            srv.close()

    def test_tls_flag_is_ignored_for_shoutcast(self):
        self.assertFalse(servers._use_tls(dict(server_type="shoutcast1", tls=True, host="h", port=1)))
        self.assertEqual(servers._base_url(dict(server_type="icecast", tls=True, host="h", port=8443)), "https://h:8443")


class MeterModeTests(unittest.TestCase):
    def test_true_peak_sees_between_samples(self):
        import numpy as np
        n = np.arange(4800)
        x = np.sin(2 * np.pi * 12000 * n / 48000 + np.pi / 4)        # amostras em ±0,707; pico real = 1,0
        blk = np.stack([x, x], axis=1).astype(np.float32)
        sample_db = engine.to_db(float(np.abs(blk).max()))
        tp = engine.meter_levels("truepeak", blk, engine.RmsMeter())
        self.assertAlmostEqual(sample_db, -3.0, delta=0.2)
        self.assertGreater(tp[0], -0.6)                               # perto de 0 dBTP
        self.assertEqual(engine.meter_levels("peak", blk, engine.RmsMeter())[0], sample_db)

    def test_rms_converges_to_signal_rms_with_vu_ballistics(self):
        import numpy as np
        rms = engine.RmsMeter()
        t = np.arange(1024)
        blk = (0.5 * np.sin(2 * np.pi * 1000 * t / 48000)).astype(np.float32)
        blk = np.stack([blk, blk], axis=1)
        first = rms.process(blk)[0]
        for _ in range(60):                                           # ~1,3 s
            last = rms.process(blk)[0]
        self.assertLess(first, last - 3)                              # sobe gradualmente (integração ~300 ms)
        self.assertAlmostEqual(last, 20 * np.log10(0.5 / np.sqrt(2)), delta=0.1)

    def test_lufs_target_band_colors(self):
        from widgets import lufs_status
        self.assertEqual(lufs_status(-16.4, -16.0)[0], "#3ddc84")
        self.assertEqual(lufs_status(-14.0, -16.0)[0], "#ffb020")
        self.assertEqual(lufs_status(-22.0, -16.0)[0], "#ff5a5f")
        self.assertEqual(lufs_status(None)[0], "#8a94a6")
        self.assertIn("acima", lufs_status(-12.0, -16.0)[1])


class NoGlobalDspWorkTests(unittest.TestCase):
    def test_idle_global_processor_does_no_work_and_audio_passes_unchanged(self):
        import types
        import numpy as np
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            e = engine.Engine("ffmpeg", event_log=os.path.join(tmp, "e.log"))
            calls = []

            def boom(*a, **k):
                calls.append("output_stage")
                raise AssertionError("etapa de saída global não deveria rodar")
            e.proc = types.SimpleNamespace(active=lambda: False, apply_gain=lambda b: b, apply_output_stage=boom,
                                           process=boom, faulted=False, last_error=None)
            e._prep = lambda raw, cap: raw
            e._cap = {"gen": 1, "device": "teste"}
            e.process_when_idle = True
            sent = []
            e._write_all = lambda a: sent.append(a)
            blk = (np.ones((1024, 2), np.float32) * 0.5)
            e._aq.put((1, blk))
            with mock.patch.object(engine.Engine, "streaming", new_callable=mock.PropertyMock, return_value=True):
                t = threading.Thread(target=e._work, daemon=True)
                t.start()
                deadline = time.time() + 3
                while e._aq.qsize() and time.time() < deadline:
                    time.sleep(0.01)
                time.sleep(0.2)
                e._quit = True
                t.join(2)
            self.assertEqual(calls, [])
            self.assertTrue(sent and np.array_equal(sent[0], blk))          # a estação recebe o áudio intacto
            self.assertAlmostEqual(e.level[0], -6.02, delta=0.1)
