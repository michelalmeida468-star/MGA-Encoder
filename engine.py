"""Motor de áudio: captura (entrada ou saída), processamento, codificação (FFmpeg) e envio a VÁRIOS servidores."""
import collections
import os
import queue
import subprocess
import sys
import threading
import time

import numpy as np

try:
    import sounddevice as sd
except Exception:
    sd = None
try:
    import pyaudiowpatch as pyaudio      # captura da saída (alto-falantes) via WASAPI loopback
except Exception:
    pyaudio = None
try:
    from pedalboard.io import StreamResampler
except Exception:
    StreamResampler = None

import rds
from dsp import Processor
from servers import ConnectError, connect_source, fetch_stats, update_metadata
from vstchain import VstChain

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
INT_SR = 48000          # formato interno: 48 kHz estéreo (tudo é convertido para ele)
FRAME_BYTES = 4         # int16 x 2 canais

CODEC_ARGS = {
    "mp3": ["-c:a", "libmp3lame", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3"],
    "aac": ["-c:a", "aac", "-f", "adts"],
    "vorbis": ["-c:a", "libvorbis", "-f", "ogg"],
    "opus": ["-c:a", "libopus", "-application", "audio", "-f", "ogg"],
}


def to_db(v) -> float:
    return 20.0 * float(np.log10(max(float(v), 1e-5)))


def list_input_devices():
    """[(rótulo, índice)] das entradas de áudio (microfone, linha, mesa, mixagem estéreo...)."""
    out = []
    if sd is None:
        return out
    try:
        apis = sd.query_hostapis()
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                api = apis[d["hostapi"]]["name"]
                if "WDM-KS" in api:
                    continue
                out.append((f'{d["name"]} [{api}]', i))
    except Exception:
        pass
    return out


def list_output_devices():
    """Saídas (alto-falantes/fones) que podem ser capturadas: [(rótulo, índice)]."""
    out = []
    if pyaudio is None:
        return out
    try:
        p = pyaudio.PyAudio()
        try:
            for d in p.get_loopback_device_info_generator():
                out.append((d["name"], d["index"]))
        finally:
            p.terminate()
    except Exception:
        pass
    return out


def loopback_available() -> bool:
    return pyaudio is not None


class FFmpegProc:
    """FFmpeg: PCM s16le entra por stdin, áudio codificado sai por stdout."""

    def __init__(self, ffmpeg, cfg, out_q, log):
        self.out_q, self.log = out_q, log
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error",
               "-f", "s16le", "-ar", str(INT_SR), "-ac", "2", "-i", "pipe:0",
               "-vn", "-ar", str(cfg["samplerate"]), "-ac", str(cfg["channels"]),
               "-b:a", f'{cfg["bitrate"]}k', "-flush_packets", "1"]
        cmd += CODEC_ARGS[cfg["format"]] + ["pipe:1"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self):
        try:
            while True:
                d = self.p.stdout.read1(4096)
                if not d:
                    break
                try:
                    self.out_q.put_nowait(d)
                except queue.Full:
                    try:
                        self.out_q.get_nowait()
                        self.out_q.put_nowait(d)
                    except Exception:
                        pass
        except Exception:
            pass

    def _read_err(self):
        try:
            for line in iter(self.p.stderr.readline, b""):
                txt = line.decode("utf-8", "replace").strip()
                if txt:
                    self.log(f"ffmpeg: {txt}")
        except Exception:
            pass

    def write(self, data: bytes) -> bool:
        try:
            self.p.stdin.write(data)
            self.p.stdin.flush()
            return True
        except Exception:
            return False

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.terminate()
            self.p.wait(timeout=1.5)
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass


class Destination:
    """Uma transmissão: seu próprio encoder (FFmpeg), conexão com o servidor, estatísticas e reconexão."""
    CONN_KEYS = ("server_type", "host", "port", "username", "password", "mount", "sid")
    ENC_KEYS = ("format", "bitrate", "samplerate", "channels")

    def __init__(self, engine, cfg):
        self.eng = engine
        self.cfg = dict(cfg)
        self.id = cfg["id"]
        self.running = False
        self.connected = False
        self.status = "Parado"
        self.listeners = None
        self.server_peak = None
        self.bytes_sent = 0
        self.started_at = None
        self._proc = None
        self._plock = threading.Lock()
        self._out_q = None
        self._sock = None
        self._stop = threading.Event()
        self._reconnect = threading.Event()
        self._respawn_ev = threading.Event()
        self._threads = []
        self._last_sent = None
        # histórico e estatísticas da sessão (continuam visíveis depois de parar)
        self.events = collections.deque(maxlen=300)      # (epoch, tipo, mensagem)
        self.reconnects = 0
        self.attempts = 0
        self.last_error = None
        self.last_error_t = None
        self.connected_since = None
        self.disconnected_at = None          # instante em que ficou sem conexão (usado pelos avisos)
        self.stopped_at = None
        self._had_connection = False
        self._last_conn_err = (None, 0.0)

    def log(self, msg):
        self.eng._log(f"[{self.cfg.get('name', '?')}] {msg}")

    def event(self, kind, msg):
        """kind: info | ok | erro | parou"""
        ts = time.time()
        self.events.append((ts, kind, msg))
        if kind == "erro":
            self.last_error, self.last_error_t = msg, ts
        self.eng._persist_event(self.cfg.get("name", "?"), ts, kind, msg)

    # ---------------------------------------------------------------- ciclo de vida
    def start(self):
        if self.running:
            return
        self._stop = threading.Event()
        self._reconnect.clear()
        self._respawn_ev.clear()
        self._out_q = queue.Queue(maxsize=24)
        self._proc = FFmpegProc(self.eng.ffmpeg, self.cfg, self._out_q, self.log)
        self.bytes_sent = 0
        self.listeners = self.server_peak = None
        self.connected = False
        self.started_at = time.time()
        self.stopped_at = None
        self.reconnects = self.attempts = 0
        self.last_error = self.last_error_t = self.connected_since = None
        self._had_connection = False
        self._last_conn_err = (None, 0.0)
        self.status = "Conectando ao servidor..."
        self.disconnected_at = time.time()
        self.running = True
        self.event("info", "Iniciada")
        self._threads = [threading.Thread(target=self._sender, args=(self._stop,), daemon=True),
                         threading.Thread(target=self._stats_loop, args=(self._stop,), daemon=True)]
        for t in self._threads:
            t.start()
        c = self.cfg
        self.log(f"Iniciada → {c['host']}:{c['port']} ({c['format'].upper()} {c['bitrate']} kbps)")

    def stop(self):
        if not self.running and self._proc is None:
            return
        self.running = False
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2)
        with self._plock:
            if self._proc:
                self._proc.close()
            self._proc = None
        self._close_sock()
        self.connected = False
        self.listeners = None
        self.connected_since = None
        self.stopped_at = time.time()
        self.status = "Parado"
        self.event("parou", "Parada")
        self.log("Encerrada.")

    def _close_sock(self):
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- áudio
    def write(self, pcm: bytes):
        with self._plock:
            p = self._proc
            ok = p.write(pcm) if p else True
        if not ok and self.running:
            self._respawn_ev.set()

    def _respawn(self):
        with self._plock:
            if self._proc:
                self._proc.close()
            while True:
                try:
                    self._out_q.get_nowait()
                except queue.Empty:
                    break
            self._proc = FFmpegProc(self.eng.ffmpeg, self.cfg, self._out_q, self.log)

    # ---------------------------------------------------------------- mudanças com a transmissão no ar
    def apply(self, new_cfg) -> str:
        """Aplica novas configurações SEM parar o programa. Devolve uma descrição do que foi feito."""
        old, new = self.cfg, dict(new_cfg)
        self.cfg = new
        if not self.running:
            return "Salvo."
        self.event("info", "Configuração alterada ao vivo")
        ogg = new["format"] in ("vorbis", "opus")
        conn = any(old.get(k) != new.get(k) for k in self.CONN_KEYS)
        enc = any(old.get(k) != new.get(k) for k in self.ENC_KEYS)
        if conn or old["format"] != new["format"] or (ogg and enc):
            self._reconnect.set()
            return "Aplicado: reconectando ao servidor (os ouvintes dessa transmissão podem ter uma breve interrupção)."
        if enc:
            self._respawn_ev.set()
            return "Aplicado: qualidade trocada ao vivo, sem desconectar do servidor."
        if any(old.get(k) != new.get(k) for k in ("station_name", "genre", "description", "url", "public")):
            return "Salvo. Nome/gênero/descrição só mudam no servidor na próxima conexão."
        return "Aplicado."

    # ---------------------------------------------------------------- threads
    def _sender(self, stop):
        sock, next_try, need_restart = None, 0.0, False
        while not stop.is_set():
            ogg = self.cfg["format"] in ("vorbis", "opus")
            if self._reconnect.is_set() or (self._respawn_ev.is_set() and ogg):
                self._reconnect.clear()
                self._respawn_ev.clear()
                self._close_sock()
                sock = None
                self.connected = False
                self.connected_since = None
                self.listeners = None
                self.status = "Reconectando..."
                self.event("info", "Reconectando para aplicar mudanças")
                next_try, need_restart = 0.0, False
                try:
                    self._respawn()
                except Exception as e:
                    self.log(f"Falha ao reiniciar o encoder: {e}")
                    next_try = time.time() + 5
            elif self._respawn_ev.is_set():
                self._respawn_ev.clear()
                self.event("info", "Encoder reiniciado")
                try:
                    self._respawn()
                except Exception as e:
                    self.log(f"Falha ao reiniciar o encoder: {e}")
            try:
                chunk = self._out_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if sock is None:
                if time.time() < next_try:
                    continue
                if ogg and need_restart:
                    try:
                        self._respawn()
                    except Exception as e:
                        self.log(f"Falha ao reiniciar o encoder: {e}")
                    need_restart = False
                    continue
                try:
                    self.status = "Conectando ao servidor..."
                    self.attempts += 1
                    sock = connect_source(self.cfg)
                except ConnectError as e:
                    self.connected = False
                    self.status = f"Sem conexão: {e}. Tentando de novo…"
                    self.log(self.status)
                    last_msg, last_t = self._last_conn_err          # evita repetir o mesmo erro a cada 5 s
                    if str(e) != last_msg or time.time() - last_t > 120:
                        self.event("erro", f"Falha ao conectar: {e}")
                        self._last_conn_err = (str(e), time.time())
                    next_try, need_restart = time.time() + 5, ogg
                    continue
                self._sock = sock
                self.connected = True
                self.connected_since = time.time()
                self.disconnected_at = None
                self.status = "No ar"
                self._last_sent = None
                self._last_conn_err = (None, 0.0)
                if self._had_connection:
                    self.reconnects += 1
                self._had_connection = True
                self.event("ok", "Conectada — no ar" + (" (reconexão)" if self.reconnects else ""))
                self.log("Conectada — no ar.")
                threading.Thread(target=self.push_meta, args=(1.0,), daemon=True).start()
            try:
                sock.sendall(chunk)
                self.bytes_sent += len(chunk)
            except OSError as e:
                self.log(f"Conexão perdida ({e}). Reconectando…")
                self.event("erro", f"Conexão perdida: {e}")
                self._close_sock()
                sock = None
                self.connected = False
                self.connected_since = None
                self.disconnected_at = time.time()
                self.listeners = None
                self.status = "Conexão perdida. Reconectando…"
                next_try, need_restart = time.time() + 2, ogg
        self._close_sock()

    def _stats_loop(self, stop):
        warned = False
        stop.wait(3)
        while not stop.is_set():
            if self.connected:
                try:
                    s = fetch_stats(self.cfg)
                    if s:
                        self.listeners = s["listeners"]
                        self.server_peak = s["peak"]
                        warned = False
                except Exception as e:
                    if not warned:
                        self.log(f"Não consegui ler os ouvintes: {e}")
                        warned = True
            stop.wait(5)

    def push_meta(self, delay=0.0):
        if delay:
            time.sleep(delay)
        text = self.eng.now_playing
        if text and self.connected and text != self._last_sent:
            ok, msg = update_metadata(self.cfg, text)
            if ok:
                self._last_sent = text
            self.log(msg)


class Engine:
    def __init__(self, ffmpeg_path="ffmpeg", event_log=None):
        self.ffmpeg = ffmpeg_path
        self.event_log = str(event_log) if event_log else None
        self._ev_lock = threading.Lock()
        self.chain = VstChain()
        self.chain.log = self._log
        self.proc = Processor(self.chain)
        self.log_q = queue.Queue()
        self.level = [-90.0, -90.0]
        self.in_level = [-90.0, -90.0]
        self.dests = {}
        self.now_playing = ""
        self.meta_cfg = {"mode": "manual", "file": "", "url": "", "format": "auto", "template": "",
                         "separator": "~", "interval": 5, "fallback": "", "manual": ""}
        self.auto_cfg = {"enabled": False, "threshold": -45.0, "hold": 0.5}
        self.armed = True
        self.auto_start_request = False
        self.process_when_idle = True      # a interface liga/desliga: com a janela visível o áudio passa pela predefinição e pelos plugins mesmo sem transmitir
        self._cap = None
        self._gen = 0
        # Fila curta para não acumular segundos de áudio antigo se houver sobrecarga.
        self._aq = queue.Queue(maxsize=12)
        self._capture_overruns = 0
        self._last_overrun_log = 0.0
        self._quit = False
        self._meta_quit = False
        self._meta_wake = threading.Event()
        self._last_audio = self._clock = time.time()
        self._sig_since = self._sil_since = None
        self._warned_prep = False
        threading.Thread(target=self._work, daemon=True).start()
        threading.Thread(target=self._meta_loop, daemon=True).start()

    def _log(self, msg):
        self.log_q.put(time.strftime("%H:%M:%S ") + msg)

    def _persist_event(self, name, ts, kind, msg):
        """Acrescenta o evento ao arquivo eventos.log (com rodízio em ~1 MB)."""
        if not self.event_log:
            return
        try:
            with self._ev_lock:
                if os.path.exists(self.event_log) and os.path.getsize(self.event_log) > 1_000_000:
                    os.replace(self.event_log, self.event_log + ".antigo")
                with open(self.event_log, "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))} [{name}] {kind.upper()} {msg}\n")
        except Exception:
            pass

    @property
    def streaming(self) -> bool:
        return any(d.running for d in list(self.dests.values()))

    @property
    def capturing(self) -> bool:
        return self._cap is not None

    # ------------------------------------------------------------ captura
    def start_capture(self, kind, label=""):
        """kind: 'input' (microfone/linha/mesa) ou 'output' (o que toca nos alto-falantes)."""
        self.stop_capture()
        if kind == "output":
            self._start_loopback(label)
        else:
            self._start_input(label)

    def stop_capture(self):
        cap, self._cap = self._cap, None
        if cap:
            try:
                cap["close"]()
            except Exception:
                pass
        self.level = [-90.0, -90.0]

    def _make_resampler(self, sr):
        if sr == INT_SR or StreamResampler is None:
            return None
        return StreamResampler(float(sr), float(INT_SR), 2)

    def _next_gen(self):
        self._gen += 1
        return self._gen

    def _queue_capture_block(self, gen, block):
        """Mantém a captura próxima do tempo real: em sobrecarga, descarta o bloco mais antigo."""
        try:
            self._aq.put_nowait((gen, block))
            return
        except queue.Full:
            self._capture_overruns += 1
        try:
            self._aq.get_nowait()
        except queue.Empty:
            pass
        try:
            self._aq.put_nowait((gen, block))
        except queue.Full:
            self._capture_overruns += 1

    def _start_input(self, label):
        if sd is None:
            raise RuntimeError("Biblioteca de áudio 'sounddevice' indisponível.")
        idx = None
        for lb, i in list_input_devices():
            if lb == label:
                idx = i
        if idx is None:
            idx = sd.default.device[0]
            if idx is None or idx < 0:
                raise RuntimeError("Nenhum dispositivo de entrada de áudio encontrado.")
        info = sd.query_devices(idx)
        sr, ch, gen = int(info["default_samplerate"]), max(1, min(2, int(info["max_input_channels"]))), self._next_gen()

        def cb(indata, frames, time_info, status):
            self._queue_capture_block(gen, indata.copy())
        stream = sd.InputStream(device=idx, channels=ch, samplerate=sr, blocksize=1024, dtype="float32", callback=cb)
        stream.start()
        self._cap = dict(kind="input", sr=sr, ch=ch, gen=gen, rs=self._make_resampler(sr),
                         close=lambda: (stream.stop(), stream.close()))
        self._log(f"Entrada: {info['name']} ({sr} Hz, {ch} canal(is))")

    def _start_loopback(self, label):
        if pyaudio is None:
            raise RuntimeError("A captura da saída (alto-falantes) precisa da biblioteca PyAudioWPatch, "
                               "que não está disponível nesta instalação.")
        p = pyaudio.PyAudio()
        try:
            info = None
            for d in p.get_loopback_device_info_generator():
                if d["name"] == label:
                    info = d
            if info is None:
                info = p.get_default_wasapi_loopback()
            ch, sr, gen = int(info["maxInputChannels"]), int(info["defaultSampleRate"]), self._next_gen()

            def cb(in_data, frame_count, time_info, status):
                try:
                    self._queue_capture_block(
                        gen, np.frombuffer(in_data, dtype=np.float32).reshape(-1, ch).copy())
                except Exception:
                    pass
                return (None, pyaudio.paContinue)
            stream = p.open(format=pyaudio.paFloat32, channels=ch, rate=sr, input=True,
                            input_device_index=info["index"], frames_per_buffer=1024, stream_callback=cb)
        except Exception:
            p.terminate()
            raise

        def close():
            try:
                stream.stop_stream()
                stream.close()
            finally:
                p.terminate()
        self._cap = dict(kind="output", sr=sr, ch=ch, gen=gen, rs=self._make_resampler(sr), close=close)
        self._log(f"Capturando a saída: {info['name']} ({sr} Hz, {ch} canais)")

    # ------------------------------------------------------------ processamento
    def _prep(self, raw, cap):
        """Qualquer entrada -> float32 estéreo a 48 kHz."""
        x = raw
        if x.shape[1] == 1:
            x = np.repeat(x, 2, axis=1)
        elif x.shape[1] > 2:
            x = x[:, :2]
        if cap["sr"] != INT_SR:
            if cap["rs"] is not None:
                x = np.ascontiguousarray(cap["rs"].process(np.ascontiguousarray(x.T)).T)
            else:                                        # reserva simples (interpolação linear)
                n_out = int(round(len(x) * INT_SR / cap["sr"]))
                pos = np.linspace(0, len(x) - 1, n_out)
                x = np.stack([np.interp(pos, np.arange(len(x)), x[:, c]) for c in (0, 1)], axis=1)
        return x.astype(np.float32, copy=False)

    @staticmethod
    def _peaks(x):
        p = np.abs(x).max(axis=0)
        return [to_db(p[0]), to_db(p[1]) if len(p) > 1 else to_db(p[0])]

    def _write_all(self, pcm):
        for d in list(self.dests.values()):
            if d.running:
                d.write(pcm)

    def _work(self):
        while not self._quit:
            try:
                gen, raw = self._aq.get(timeout=0.1)
            except queue.Empty:
                self._idle()
                continue
            cap = self._cap
            if cap is None or gen != cap["gen"]:
                continue
            if self._capture_overruns and time.time() - self._last_overrun_log >= 10:
                self._log("Aviso: a captura ficou sobrecarregada; blocos antigos foram descartados para preservar o tempo real.")
                self._last_overrun_log = time.time()
                self._capture_overruns = 0
            try:
                blk = self._prep(raw, cap)
            except Exception as e:
                if not self._warned_prep:
                    self._log(f"Erro ao preparar o áudio: {e}")
                    self._warned_prep = True
                continue
            if blk.shape[0] == 0:
                continue
            self._last_audio = self._clock = time.time()
            blk = self.proc.apply_gain(blk)
            pre = self._peaks(blk)
            self.in_level = pre
            streaming = self.streaming
            if streaming or self.chain.editor_open or self.process_when_idle:   # o VU de saída mostra o efeito do plugin
                out = blk
                if self.proc.active():
                    try:
                        out = self.proc.process(blk, INT_SR)
                    except Exception as e:
                        self.proc.faulted = True
                        self._log(f"Erro no processamento de áudio — desativado: {e}")
                # Ganho de saída independente: aplicado depois do processamento e dos plugins VST e antes do encoder.
                out = self.proc.apply_output_gain(out)
                out = self.proc.apply_limiter(out)
                if streaming:
                    self._write_all((np.clip(out, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
                self.level = self._peaks(out) if out is not blk else self._peaks(out)  # VU de SAÍDA: sinal efetivamente enviado ao stream
            else:
                self.level = pre
            self._auto_logic(max(pre))

    def _idle(self):
        """Sem áudio chegando: zera o medidor e, se houver transmissão, envia silêncio (mantém o servidor conectado)."""
        now = time.time()
        if now - self._last_audio > 0.5:
            self.level = [-90.0, -90.0]
            self.in_level = [-90.0, -90.0]
            self._auto_logic(-90.0)
        if not self.streaming:
            self._clock = now
            return
        if now - self._last_audio < 0.2:
            return
        frames = int((now - self._clock) * INT_SR)
        if frames >= 960:
            frames = min(frames, INT_SR)
            self._write_all(bytes(frames * FRAME_BYTES))
            self._clock += frames / INT_SR

    def _auto_logic(self, lvl):
        now, a = time.time(), self.auto_cfg
        loud = lvl > a["threshold"]
        if self.streaming:
            self._sig_since = None
            return
        if not self.armed:                      # precisa de ~1 s de silêncio para rearmar
            if loud:
                self._sil_since = None
            else:
                self._sil_since = self._sil_since or now
                if now - self._sil_since >= 1.0:
                    self.armed = True
            return
        if a["enabled"] and loud:
            self._sig_since = self._sig_since or now
            if now - self._sig_since >= a["hold"]:
                self.auto_start_request = True
                self.armed = False
                self._sig_since = None
        else:
            self._sig_since = None

    # ------------------------------------------------------------ transmissões
    def start_dest(self, cfg):
        if self._cap is None:
            raise RuntimeError("Nenhuma entrada de áudio ativa.")
        d = self.dests.get(cfg["id"])
        if d is None:
            d = self.dests[cfg["id"]] = Destination(self, cfg)
        elif not d.running:
            d.cfg = dict(cfg)
        d.start()
        return d

    def stop_dest(self, dest_id, manual=True):
        d = self.dests.get(dest_id)
        if d:
            d.stop()
        if manual and not self.streaming:
            self.armed = False

    def stop_all(self, manual=True):
        for d in list(self.dests.values()):
            d.stop()
        if manual:
            self.armed = False

    def apply_dest(self, cfg) -> str:
        d = self.dests.get(cfg["id"])
        return d.apply(cfg) if d else "Salvo."

    def remove_dest(self, dest_id):
        d = self.dests.pop(dest_id, None)
        if d:
            d.stop()

    # ------------------------------------------------------------ metadados (RDS)
    def refresh_meta(self):
        self._meta_wake.set()

    def _meta_loop(self):
        last_poll, last_err = 0.0, None
        while not self._meta_quit:
            woke = self._meta_wake.wait(0.5)
            self._meta_wake.clear()
            c = dict(self.meta_cfg)
            try:
                if c["mode"] == "manual":
                    text = rds.clean_text(c["manual"])
                else:
                    if not woke and time.time() - last_poll < max(2, int(c["interval"])):
                        continue
                    last_poll = time.time()
                    text = rds.fetch(c)
                if last_err:
                    self._log("RDS: leitura da fonte normalizada.")
                    last_err = None
            except Exception as ex:
                msg = f"RDS: falha ao ler a fonte ({ex})"
                if msg != last_err:
                    self._log(msg)
                    last_err = msg
                continue
            text = text or rds.clean_text(c["fallback"])
            if text and text != self.now_playing:
                self.now_playing = text
                self._log(f"RDS: {text}")
                for d in list(self.dests.values()):
                    if d.running and d.connected:
                        threading.Thread(target=d.push_meta, daemon=True).start()

    def close(self):
        self._meta_quit = self._quit = True
        self.stop_all(manual=False)
        self.stop_capture()
        self.chain.close()
