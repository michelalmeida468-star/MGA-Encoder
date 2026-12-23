"""Motor de áudio: captura (entrada ou saída), processamento, codificação (FFmpeg) e envio a VÁRIOS servidores."""
import collections
import os
import queue
import shutil
import json
import struct
import subprocess
import sys
import threading
import time
import wave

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
from dsp import Processor, PRESETS as DSP_PRESETS, NEUTRO as DSP_NEUTRO
from servers import ConnectError, InternalStreamServer, connect_source, fetch_stats, update_metadata
from vstchain import VstChain
from winamp_dsp import WinampChain
from settings import data_dir

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
# O módulo wave não passa de 4 GiB e alguns players leem o tamanho com sinal (2 GiB):
# a gravação é dividida em partes (_002, _003...) antes desse limite (~3 h a 48 kHz estéreo 16 bits).
RECORD_SEGMENT_BYTES = 2 * 1024**3 - 4 * 1024**2
INT_SR = 48000          # formato interno: 48 kHz estéreo (tudo é convertido para ele)
FRAME_BYTES = 4         # int16 x 2 canais

_RECORDING_JOURNAL_LOCK = threading.Lock()

def _recording_journal_path():
    return os.path.join(str(data_dir()), "recording_recovery.json")

def _recording_history_path():
    return os.path.join(str(data_dir()), "recording_history.json")

def _load_recording_history():
    try:
        with open(_recording_history_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []

def _remember_recording(path, station_id="", station_name="Estação"):
    if not path:
        return
    entry = {"path": os.path.abspath(path), "station_id": str(station_id),
             "station_name": str(station_name), "recorded_at": time.time()}
    try:
        history = _load_recording_history()
        history = [x for x in history if os.path.abspath(x.get("path", "")) != entry["path"]]
        history.append(entry)
        # Mantém um histórico limitado para evitar crescimento indefinido.
        _save_json_atomic(_recording_history_path(), history[-500:])
    except Exception:
        pass

def _save_json_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def diagnose_wav_file(path, station_name=""):
    """Audita estrutura PCM WAV, tamanho físico/lógico, alinhamento e duração."""
    result = {"path": os.path.abspath(path) if path else "", "station_name": station_name,
              "status": "inconsistente", "size_bytes": 0, "duration_seconds": 0.0,
              "frames": 0, "sample_rate": 0, "channels": 0, "issues": []}
    try:
        if not path or not os.path.isfile(path):
            result["issues"].append("Arquivo não encontrado")
            return result
        size = os.path.getsize(path)
        result["size_bytes"] = size
        if size < 44:
            result["issues"].append("Arquivo menor que o cabeçalho WAV mínimo")
            return result
        with open(path, "rb") as f:
            header = f.read(44)
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            result["issues"].append("Assinatura RIFF/WAVE inválida")
            return result
        riff_size = struct.unpack_from("<I", header, 4)[0]
        fmt_size = struct.unpack_from("<I", header, 16)[0]
        audio_format, channels, sample_rate, byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", header, 20)
        data_size = struct.unpack_from("<I", header, 40)[0]
        result.update({"sample_rate": sample_rate, "channels": channels, "bits_per_sample": bits})
        if fmt_size < 16 or audio_format != 1:
            result["issues"].append("Formato não é PCM WAV padrão")
        if channels < 1 or sample_rate < 1 or bits < 1 or block_align < 1:
            result["issues"].append("Parâmetros de áudio inválidos no cabeçalho")
            return result
        expected_align = channels * ((bits + 7) // 8)
        if block_align != expected_align:
            result["issues"].append(f"Alinhamento de quadro divergente ({block_align}; esperado {expected_align})")
        expected_rate = sample_rate * block_align
        if byte_rate != expected_rate:
            result["issues"].append(f"Taxa de bytes divergente ({byte_rate}; esperado {expected_rate})")
        physical_data = max(0, size - 44)
        if riff_size + 8 != size:
            result["issues"].append(f"Tamanho RIFF declarado ({riff_size + 8} bytes) difere do arquivo ({size} bytes)")
        if data_size != physical_data:
            result["issues"].append(f"Dados declarados ({data_size} bytes) diferem dos dados físicos ({physical_data} bytes)")
        if physical_data % block_align:
            result["issues"].append("Dados terminam no meio de um quadro de áudio")
        usable_data = min(data_size, physical_data)
        usable_data -= usable_data % block_align
        frames = usable_data // block_align
        result["frames"] = frames
        result["duration_seconds"] = frames / float(sample_rate)
        try:
            with wave.open(path, "rb") as wav:
                result["wave_frames"] = wav.getnframes()
                if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth() * 8) != (channels, sample_rate, bits):
                    result["issues"].append("Parâmetros lidos pela biblioteca WAV divergem do cabeçalho")
        except Exception as exc:
            result["issues"].append("Leitura WAV falhou: " + str(exc))
        result["status"] = "íntegro" if not result["issues"] else "inconsistente"
        if frames == 0:
            result["issues"].append("Arquivo não contém áudio")
            result["status"] = "incompleto"
    except Exception as exc:
        result["issues"].append("Falha na análise: " + str(exc))
    return result

def diagnose_recording_history():
    """Audita os arquivos WAV registrados pelo aplicativo, sem modificar os arquivos."""
    reports = []
    for item in _load_recording_history():
        reports.append(diagnose_wav_file(item.get("path", ""), item.get("station_name", "Estação")))
    return reports

def _load_recording_journal():
    try:
        with open(_recording_journal_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []

def _save_recording_journal(items):
    _save_json_atomic(_recording_journal_path(), items)

def _register_recording(path, station_id, station_name):
    entry = {"path": os.path.abspath(path), "station_id": str(station_id),
             "station_name": str(station_name), "started_at": time.time(),
             "channels": 2, "sample_width": 2, "sample_rate": INT_SR}
    with _RECORDING_JOURNAL_LOCK:
        items = [x for x in _load_recording_journal() if x.get("path") != entry["path"]]
        items.append(entry)
        _save_recording_journal(items)

def _unregister_recording(path):
    if not path:
        return
    target = os.path.abspath(path)
    with _RECORDING_JOURNAL_LOCK:
        items = [x for x in _load_recording_journal() if os.path.abspath(x.get("path", "")) != target]
        _save_recording_journal(items)

def recover_interrupted_recordings():
    """Finaliza cabeçalhos WAV de gravações interrompidas por queda/encerramento abrupto."""
    recovered, skipped = [], []
    with _RECORDING_JOURNAL_LOCK:
        items = _load_recording_journal()
        remaining = []
        for item in items:
            path = item.get("path", "")
            try:
                if not path or not os.path.isfile(path):
                    skipped.append(path or "Arquivo sem caminho")
                    continue
                size = os.path.getsize(path)
                data_size = max(0, size - 44)
                data_size -= data_size % 4  # quadro estéreo de 16 bits
                if size < 44 or data_size <= 0 or data_size > 0xFFFFFFFF - 36:
                    skipped.append(path)
                    remaining.append(item)
                    continue
                with open(path, "r+b") as f:
                    header = f.read(44)
                    if len(header) != 44 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                        skipped.append(path)
                        remaining.append(item)
                        continue
                    f.seek(4); f.write(struct.pack("<I", 36 + data_size))
                    f.seek(40); f.write(struct.pack("<I", data_size))
                    f.flush(); os.fsync(f.fileno())
                _remember_recording(path, item.get("station_id", ""), item.get("station_name", "Estação"))
                recovered.append({"path": path, "station_name": item.get("station_name", "Estação"),
                                  "bytes": data_size})
            except Exception:
                remaining.append(item)
                skipped.append(path)
        _save_recording_journal(remaining)
    return recovered, skipped

CODEC_ARGS = {
    "mp3": ["-c:a", "libmp3lame", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3"],
    "aac": ["-c:a", "aac", "-f", "adts"],
    "vorbis": ["-c:a", "libvorbis", "-f", "ogg"],
    "opus": ["-c:a", "libopus", "-application", "audio", "-f", "ogg"],
}


def to_db(v) -> float:
    return 20.0 * float(np.log10(max(float(v), 1e-5)))


try:
    from scipy.signal import lfilter as _lfilter, resample_poly as _resample_poly
except Exception:                                   # sem scipy: pico de amostra no lugar do pico verdadeiro
    _lfilter = None
    _resample_poly = None

METER_MODES = ("peak", "truepeak", "rms")


def true_peak_channels(x):
    """Pico verdadeiro (ITU-R BS.1770 Anexo 2): sobreamostragem 4x para achar picos entre as amostras."""
    x = np.asarray(x, dtype=np.float32)
    if _resample_poly is not None and x.ndim == 2 and x.shape[0] >= 8:
        try:
            x = _resample_poly(x, 4, 1, axis=0)
        except Exception:
            pass
    p = np.abs(x).max(axis=0)
    return [to_db(p[0]), to_db(p[1]) if len(p) > 1 else to_db(p[0])]


class RmsMeter:
    """Nível RMS com integração de ~300 ms (balística de VU), contínuo entre os blocos."""
    TAU = 0.065      # constante de tempo de 1ª ordem: ~99% em 300 ms

    def __init__(self):
        self.power = np.zeros(2, dtype=np.float64)

    def process(self, x, sr=48000):
        x = np.asarray(x, dtype=np.float32)
        if x.ndim == 2 and x.shape[0]:
            ms = np.mean(np.square(x, dtype=np.float64), axis=0)
            if ms.shape[0] == 1:
                ms = np.repeat(ms, 2)
            self.power += (ms[:2] - self.power) * (1.0 - float(np.exp(-x.shape[0] / float(sr) / self.TAU)))
        return [to_db(float(np.sqrt(v))) for v in self.power]


def meter_levels(mode, x, rms: "RmsMeter", sr=48000):
    """Níveis (dB) por canal no modo escolhido: peak, truepeak ou rms."""
    if mode == "truepeak":
        return true_peak_channels(x)
    if mode == "rms":
        return rms.process(x, sr)
    p = np.abs(x).max(axis=0)
    return [to_db(p[0]), to_db(p[1]) if len(p) > 1 else to_db(p[0])]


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
        self.failed = False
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
                    # Nunca descartar bytes codificados isoladamente: isso corrompe
                    # frames/containers. Sinaliza falha e reinicia o encoder por inteiro.
                    self.failed = True
                    self.log("Fila de áudio codificado saturada; reiniciando encoder para evitar fluxo corrompido.")
                    try:
                        self.p.kill()
                    except Exception:
                        pass
                    return
        except Exception as exc:
            self.failed = True
            self.log(f"Falha ao ler a saída do FFmpeg: {exc}")

    def _read_err(self):
        try:
            for line in iter(self.p.stderr.readline, b""):
                txt = line.decode("utf-8", "replace").strip()
                if txt:
                    self.log(f"ffmpeg: {txt}")
        except Exception:
            self.failed = True
        try:
            code = self.p.wait(timeout=2)       # poll() logo após o EOF pode ainda devolver None
        except subprocess.TimeoutExpired:
            code = None
        if code not in (None, 0):
            self.failed = True

    def write(self, data: bytes) -> bool:
        if self.failed or self.p.poll() is not None:
            return False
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



class LoudnessMeter:
    """Medidor BS.1770 com filtros K-weighting vetorizados e estado contínuo."""
    SHELF = (1.53512485958697, -2.69169618940638, 1.19839281085285, -1.69065929318241, 0.73248077421585)
    RLB = (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621)
    SEGMENT_SAMPLES = 4800
    BIN_MIN, BIN_MAX, BIN_STEP = -100.0, 20.0, 0.1

    def __init__(self, sample_rate=INT_SR):
        if int(sample_rate) != 48000:
            raise ValueError("LoudnessMeter requer áudio interno a 48 kHz.")
        self.reset()

    def reset(self):
        self._shelf_b = self.SHELF[:3]
        self._shelf_a = (1.0, self.SHELF[3], self.SHELF[4])
        self._rlb_b = self.RLB[:3]
        self._rlb_a = (1.0, self.RLB[3], self.RLB[4])
        self._shelf_zi = [np.zeros(2, dtype=np.float64) for _ in range(2)]
        self._rlb_zi = [np.zeros(2, dtype=np.float64) for _ in range(2)]
        self._pending_energy = np.empty(0, dtype=np.float64)
        self._recent_100ms = collections.deque(maxlen=30)
        bins = int(round((self.BIN_MAX - self.BIN_MIN) / self.BIN_STEP)) + 1
        self._hist_count = [0] * bins
        self._hist_energy = [0.0] * bins
        self.momentary_lufs = None
        self.short_term_lufs = None
        self.integrated_lufs = None

    @staticmethod
    def _to_lufs(energy):
        import math
        return -0.691 + 10.0 * math.log10(energy) if energy > 1e-14 else None

    def _add_integrated_block(self, energy):
        loudness = self._to_lufs(energy)
        if loudness is None or loudness < self.BIN_MIN:
            return
        index = int(round((min(self.BIN_MAX, loudness) - self.BIN_MIN) / self.BIN_STEP))
        self._hist_count[index] += 1
        self._hist_energy[index] += energy
        absolute_gate_index = int(round((-70.0 - self.BIN_MIN) / self.BIN_STEP))
        absolute_count = sum(self._hist_count[absolute_gate_index:])
        if not absolute_count:
            self.integrated_lufs = None
            return
        absolute_energy = sum(self._hist_energy[absolute_gate_index:])
        preliminary = self._to_lufs(absolute_energy / absolute_count)
        relative_gate = max(-70.0, (preliminary if preliminary is not None else -70.0) - 10.0)
        gate_index = max(absolute_gate_index, int(round((relative_gate - self.BIN_MIN) / self.BIN_STEP)))
        gated_count = sum(self._hist_count[gate_index:])
        gated_energy = sum(self._hist_energy[gate_index:])
        self.integrated_lufs = self._to_lufs(gated_energy / gated_count) if gated_count else None

    def process(self, audio):
        """Mede o áudio final sem modificar o buffer recebido."""
        lfilter = _lfilter                    # importado na abertura do programa, não no 1º bloco de áudio
        samples = np.asarray(audio, dtype=np.float64)
        if samples.ndim != 2 or samples.shape[0] == 0:
            return
        channels = min(2, samples.shape[1])
        if channels < 1:
            return
        channel_energy = np.zeros(samples.shape[0], dtype=np.float64)
        for ch in range(channels):
            shelf, self._shelf_zi[ch] = lfilter(
                self._shelf_b, self._shelf_a, samples[:, ch], zi=self._shelf_zi[ch]
            )
            weighted, self._rlb_zi[ch] = lfilter(
                self._rlb_b, self._rlb_a, shelf, zi=self._rlb_zi[ch]
            )
            channel_energy += weighted * weighted
        if self._pending_energy.size:
            channel_energy = np.concatenate((self._pending_energy, channel_energy))
        complete = (channel_energy.size // self.SEGMENT_SAMPLES) * self.SEGMENT_SAMPLES
        for offset in range(0, complete, self.SEGMENT_SAMPLES):
            energy = float(np.mean(channel_energy[offset:offset + self.SEGMENT_SAMPLES]))
            self._recent_100ms.append(energy)
            recent = self._recent_100ms
            if len(recent) >= 4:
                momentary_energy = sum(tuple(recent)[-4:]) / 4.0
                self.momentary_lufs = self._to_lufs(momentary_energy)
                self._add_integrated_block(momentary_energy)
            if len(recent) == 30:
                self.short_term_lufs = self._to_lufs(sum(recent) / 30.0)
        self._pending_energy = channel_energy[complete:].copy()


class LoudnessLeveler:
    """Nivelamento automático: um integrador lento que leva o LUFS medido na saída ao alvo.

    Malha fechada sobre o LUFS (BS.1770) já medido depois do limitador, então compensa plugins, fader e limitador.
    Sobe devagar e desce mais rápido (evita bombeamento); congela em silêncio/pausas para não amplificar ruído."""
    K = 0.25                 # ganho do integrador (1/s); com a medição de 3 s fica longe da oscilação
    UP_DB_S = 1.0            # velocidade máxima ao aumentar o ganho
    DOWN_DB_S = 3.0          # velocidade máxima ao reduzir o ganho
    MAX_BOOST_DB = 12.0
    MAX_CUT_DB = 12.0
    GATE_LUFS = -45.0        # abaixo disso não há programa: mantém o ganho atual

    def __init__(self):
        self.gain_db = 0.0

    def reset(self):
        self.gain_db = 0.0

    def update(self, measured_lufs, target_lufs, dt, gate_lufs=None):
        """measured_lufs: leitura lenta (short-term, 3 s). gate_lufs: leitura rápida (momentary, 400 ms), que
        detecta a pausa logo: a média de 3 s demora a cair e faria o ganho subir no começo do silêncio."""
        gate = measured_lufs if gate_lufs is None else gate_lufs
        if measured_lufs is None or gate is None or gate < self.GATE_LUFS or dt <= 0:
            return self.gain_db
        step = self.K * (float(target_lufs) - float(measured_lufs)) * dt
        step = max(-self.DOWN_DB_S * dt, min(self.UP_DB_S * dt, step))
        self.gain_db = max(-self.MAX_CUT_DB, min(self.MAX_BOOST_DB, self.gain_db + step))
        return self.gain_db


class Destination:
    """Uma transmissão: seu próprio encoder (FFmpeg), conexão com o servidor, estatísticas e reconexão."""
    _leveler = None
    CONN_KEYS = ("server_type", "host", "port", "username", "password", "mount", "sid", "bind_host", "max_listeners", "auto_reconnect", "reconnect_interval")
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
        self._record_lock = threading.Lock()
        self._recorder = None
        self.recording_path = None
        self.recording_started_at = None
        self.recording_error = None
        self._out_q = None
        self._sock = None
        self._local_server = None
        self._stop = threading.Event()
        self._reconnect = threading.Event()
        self._respawn_ev = threading.Event()
        self._threads = []
        self._last_sent = None
        # Impede que falhas/latência do servidor criem threads ilimitadas de metadados.
        self._meta_push_lock = threading.Lock()
        self._meta_push_pending = False
        self._meta_push_last_attempt = 0.0
        # histórico e estatísticas da sessão (continuam visíveis depois de parar)
        self.events = collections.deque(maxlen=300)      # (epoch, tipo, mensagem)
        self.reconnects = 0
        self.attempts = 0
        self.last_error = None
        self.last_error_t = None
        self.connected_since = None
        self.connected_total_s = 0.0
        self.disconnected_at = None          # instante em que ficou sem conexão (usado pelos avisos)
        self.stopped_at = None
        self._had_connection = False
        self._last_conn_err = (None, 0.0)
        # Cadeia DSP exclusiva desta estação: preset, estado dinâmico, ganho e limiter próprios.
        self.station_processor = Processor(None, None)
        self.station_vst = None  # cadeia VST2/VST3 exclusiva desta estação
        self._station_vst_lock = threading.RLock()
        self._last_processing_active = False
        # BYPASS geral da estação: desvia DSP interno e VST sem alterar presets/ajustes.
        self.processing_bypass = bool(cfg.get("processing_bypass", False))
        # Medição própria desta transmissão: entrada pré-DSP e saída pós-DSP/ganho/limitador.
        self.input_level_dbfs = [-90.0, -90.0]
        self.level_dbfs = [-90.0, -90.0]
        self.level_meter_db = [-90.0, -90.0]  # pico pré-limiter: escala visual −21…+12 dB
        self._vu_lock = threading.Lock()
        self._vu_peak = [-90.0, -90.0]        # maior pico desde a última leitura da interface
        self._rms_meter = RmsMeter()
        self.level_rms_dbfs = [-90.0, -90.0]
        # Loudness do sinal final, depois do DSP, ganho de saída e limiter.
        self.loudness_meter = LoudnessMeter(INT_SR)
        self.lufs_momentary = None
        self.lufs_short_term = None
        self.lufs_integrated = None
        # Saúde de áudio individual: contadores acumulados e silêncio sustentado.
        self.output_clip_samples = 0
        self.input_clip_samples = 0
        self.silence_since = None
        self.silence_active = False
        self.last_audio_health = "Sem medição"
        self._last_health_event = 0.0
        self._station_cap = None
        self._station_q = None
        self._station_thread = None
        self._station_stop = None
        self._station_last_audio = None
        # Fonte compartilhada: worker/fila próprios para não bloquear outras estações.
        self._shared_audio_q = None
        self._shared_audio_stop = None
        self._shared_audio_thread = None
        self._shared_audio_drops = 0
        self._shared_audio_last_drop_log = 0.0
        self.last_gain_reduction_db = 0.0
        self._configure_station_dsp(self.cfg)
        self._configure_station_vst(self.cfg)

    def _configure_station_vst(self, cfg):
        """Carrega a cadeia VST exclusiva e troca sem interromper a cadeia anterior."""
        import vstchain
        wanted = list(cfg.get("station_vst_plugins", []) or [])
        # Em instalação nova, a primeira estação recebe automaticamente o
        # processador distribuído dentro do próprio MGA Encoder. Depois que o
        # operador salvar a escolha, a marca impede reativar um plugin removido.
        if not wanted and not cfg.get("station_vst_initialized", False):
            bundled = vstchain.bundled_plugin_path()
            if bundled:
                wanted = [{"path": bundled, "enabled": True}]
                cfg["station_vst_plugins"] = wanted
                cfg["station_vst_initialized"] = True
        with self._station_vst_lock:
            current_chain = self.station_vst
            current = current_chain.to_config(refresh=False) if current_chain is not None else []
        def signature(entries):
            return [(x.get("path"), bool(x.get("enabled", True)), x.get("state")) for x in entries]
        if current_chain is not None and signature(current) == signature(wanted):
            return
        candidate = None
        errors = []
        if wanted:
            candidate = vstchain.VstChain()
            candidate.log = self.log
            for entry in wanted:
                try:
                    candidate.add(entry["path"], bool(entry.get("enabled", True)), entry.get("state"))
                except Exception as exc:
                    candidate.add_failed(entry, str(exc))
                    errors.append("{}: {}".format(entry.get("path", "plugin"), exc))
        # O áudio mantém o lock durante process(); a cadeia antiga só é encerrada
        # depois que nenhum bloco puder mais estar usando sua instância.
        with self._station_vst_lock:
            old_chain = self.station_vst
            self.station_vst = candidate
        if old_chain is not None and old_chain is not candidate:
            old_chain.close()
        if errors:
            self.log("Falha ao carregar plugin(s) desta estação: " + " | ".join(errors))

    def _configure_station_dsp(self, cfg):
        """Configura exclusivamente o DSP desta estação, sem herdar o processador global."""
        # Perfis internos removidos: estação usa somente plugins VST.
        # Mantém Processor em neutro para ganho de saída e limiter de segurança.
        self.station_processor.set_preset(DSP_NEUTRO)
        self.station_processor.set_bypass(False)
        self.station_processor.set_output_gain_db(float(cfg.get("output_gain_db", 0.0) or 0.0))

    def set_processing_bypass(self, enabled):
        """Desvia toda a cadeia de processamento da estação; mantém ganho de saída e limiter de segurança."""
        self.processing_bypass = bool(enabled)

    def processing_active(self):
        """Consulta rápida para a interface; nunca espera o lock do bloco de áudio.

        O indicador usa o último estado confirmado se o motor estiver ocupado.
        """
        if getattr(self, "processing_bypass", False):
            self._last_processing_active = False
            return False
        lock = getattr(self, "_station_vst_lock", None)
        if lock is None:
            return bool(self.station_processor.active())
        # process_station_audio mantém este lock enquanto aguarda o VST responder.
        # A interface não pode ficar presa atrás de um plugin lento só para atualizar
        # um indicador. Se estiver ocupado, devolve o último estado conhecido.
        if not lock.acquire(blocking=False):
            return bool(getattr(self, "_last_processing_active", False))
        try:
            chain = self.station_vst
            active = bool(chain is not None and chain.active())
            self._last_processing_active = active
            return active
        finally:
            lock.release()

    @property
    def auto_level_db(self):
        """Ganho aplicado agora pelo nivelamento automático (0 se desligado)."""
        return float(self._leveler.gain_db) if (self._leveler is not None and self.cfg.get("auto_loudness")) else 0.0

    def process_station_audio(self, block, already_processed=False):
        """Mede e processa o áudio pela cadeia exclusiva desta estação."""
        if getattr(block, "ndim", 0) == 2 and block.shape[0]:
            in_abs = np.abs(block)
            in_peak = np.max(in_abs, axis=0)
            self.input_level_dbfs = [
                to_db(float(in_peak[0])),
                to_db(float(in_peak[1] if len(in_peak) > 1 else in_peak[0]))
            ]
            self.input_clip_samples += int(np.count_nonzero(in_abs >= 0.999))
            # Considera silêncio abaixo de -60 dBFS; exige persistência para evitar falsos positivos.
            rms = float(np.sqrt(np.mean(np.square(block, dtype=np.float64))))
            now = time.monotonic()
            if to_db(rms) <= -60.0:
                if self.silence_since is None:
                    self.silence_since = now
                self.silence_active = (now - self.silence_since) >= 5.0
            else:
                self.silence_since = None
                self.silence_active = False
        # O timbre é processado exclusivamente pela cadeia VST desta estação.
        source = np.asarray(block, dtype=np.float32)
        if self.processing_bypass:
            # Bypass dos plugins VST; ganho e limiter de segurança permanecem ativos.
            processed = source
            self.last_gain_reduction_db = 0.0
        else:
            processed = source
            with self._station_vst_lock:
                chain = self.station_vst
                if chain is not None and chain.active():
                    processed = chain.process(processed, INT_SR)
        self.last_gain_reduction_db = float(self.station_processor.last_gain_reduction_db)
        auto_level = bool(self.cfg.get("auto_loudness"))
        if auto_level:
            if self._leveler is None:
                self._leveler = LoudnessLeveler()
            if self._leveler.gain_db:
                processed = processed * np.float32(10.0 ** (self._leveler.gain_db / 20.0))
        elif self._leveler is not None and self._leveler.gain_db:
            self._leveler.reset()                  # desligou o nivelamento: volta ao ganho normal
        pre_limiter = self.station_processor.apply_output_gain(processed)
        if getattr(pre_limiter, "ndim", 0) == 2 and pre_limiter.shape[0]:
            meter_peak = np.max(np.abs(pre_limiter), axis=0)
            mode = getattr(self.eng, "meter_mode", "peak")
            if mode == "peak":
                self.level_meter_db = [
                    to_db(float(meter_peak[0])),
                    to_db(float(meter_peak[1] if len(meter_peak) > 1 else meter_peak[0]))
                ]
            else:
                self.level_meter_db = meter_levels(mode, pre_limiter, self._rms_meter, INT_SR)
            self._note_vu_peak(self.level_meter_db)
            self.output_clip_samples += int(np.count_nonzero(np.abs(pre_limiter) > 1.0))
        out = self.station_processor.apply_limiter(pre_limiter)
        if getattr(out, "ndim", 0) == 2 and out.shape[0]:
            self.loudness_meter.process(out)
            self.lufs_momentary = self.loudness_meter.momentary_lufs
            self.lufs_short_term = self.loudness_meter.short_term_lufs
            self.lufs_integrated = self.loudness_meter.integrated_lufs
            if auto_level:
                measured = self.lufs_short_term if self.lufs_short_term is not None else self.lufs_momentary
                self._leveler.update(measured, float(getattr(self.eng, "lufs_target", -16.0)),
                                     out.shape[0] / float(INT_SR), self.lufs_momentary)
        if getattr(out, "ndim", 0) == 2 and out.shape[0]:
            out_abs = np.abs(out)
            peak = np.max(out_abs, axis=0)
            self.level_dbfs = [
                to_db(float(peak[0])),
                to_db(float(peak[1] if len(peak) > 1 else peak[0]))
            ]
            rms_channels = np.sqrt(np.mean(np.square(out, dtype=np.float64), axis=0))
            self.level_rms_dbfs = [
                to_db(float(rms_channels[0])),
                to_db(float(rms_channels[1] if len(rms_channels) > 1 else rms_channels[0]))
            ]
        if self.silence_active:
            self.last_audio_health = "Silêncio > 5 s"
        elif self.output_clip_samples:
            self.last_audio_health = "Sobrecarga detectada"
        elif max(self.input_level_dbfs) < -40.0:
            self.last_audio_health = "Sinal baixo"
        else:
            self.last_audio_health = "Áudio normal"
        return out

    def _note_vu_peak(self, levels):
        lock = getattr(self, "_vu_lock", None)
        if lock is None:
            return
        with lock:
            self._vu_peak = [max(a, b) for a, b in zip(self._vu_peak, levels)]

    def consume_vu_peak(self):
        """Maior pico (dB) por canal desde a última chamada. A interface lê em ~40 Hz e não perde transientes."""
        lock = getattr(self, "_vu_lock", None)
        if lock is None:
            return [-90.0, -90.0]
        with lock:
            peak, self._vu_peak = self._vu_peak, [-90.0, -90.0]
        return peak

    def log(self, msg):
        self.eng._log(f"[{self.cfg.get('name', '?')}] {msg}")

    def event(self, kind, msg):
        """kind: info | ok | erro | parou"""
        ts = time.time()
        self.events.append((ts, kind, msg))
        if kind == "erro":
            self.last_error, self.last_error_t = msg, ts
        self.eng._persist_event(self.cfg.get("name", "?"), ts, kind, msg)

    def connected_seconds(self, now=None):
        """Tempo acumulado efetivamente conectado nesta sessão, inclusive após reconexões."""
        total = self.connected_total_s
        if self.connected_since is not None:
            total += max(0.0, (time.time() if now is None else now) - self.connected_since)
        return total

    def _mark_disconnected(self, when=None):
        if self.connected_since is not None:
            self.connected_total_s += max(0.0, (time.time() if when is None else when) - self.connected_since)
            self.connected_since = None
        self.connected = False

    # ---------------------------------------------------------------- ciclo de vida
    def start(self):
        if self.running:
            return
        # Cada transmissão começa uma nova janela de loudness integrado.
        self.loudness_meter.reset()
        if self._leveler is not None:
            self._leveler.reset()
        self.lufs_momentary = self.lufs_short_term = self.lufs_integrated = None
        self._stop = threading.Event()
        self._reconnect.clear()
        self._respawn_ev.clear()
        self._out_q = queue.Queue(maxsize=300)
        self._proc = FFmpegProc(self.eng.ffmpeg_for(self.cfg), self.cfg, self._out_q, self.log)
        self.bytes_sent = 0
        self.listeners = self.server_peak = None
        self.connected = False
        self.started_at = time.time()
        self.stopped_at = None
        self.reconnects = self.attempts = 0
        self.last_error = self.last_error_t = self.connected_since = None
        self.connected_total_s = 0.0
        self._had_connection = False
        self._last_conn_err = (None, 0.0)
        self.status = "Conectando ao servidor..."
        self.disconnected_at = time.time()
        self.running = True
        try:
            if self.cfg.get("audio_source_mode", "shared") != "shared":
                self._start_station_capture()
            else:
                self._start_shared_audio_worker()
        except Exception:
            self.running = False
            self._stop.set()
            with self._plock:
                if self._proc:
                    self._proc.close()
                self._proc = None
            raise
        self.event("info", "Iniciada")
        self._threads = [threading.Thread(target=self._sender, args=(self._stop,), daemon=True),
                         threading.Thread(target=self._stats_loop, args=(self._stop,), daemon=True)]
        for t in self._threads:
            t.start()
        c = self.cfg
        self.log(f"Iniciada → {c['host']}:{c['port']} ({c['format'].upper()} {c['bitrate']} kbps)")

    def stop(self):
        if not self.running and self._proc is None:
            self.stop_recording()
            return
        self.stop_recording()
        self.running = False
        self._stop_shared_audio_worker()
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2)
        with self._plock:
            if self._proc:
                self._proc.close()
            self._proc = None
        self._close_sock()
        self._mark_disconnected()
        self.listeners = None
        self.stopped_at = time.time()
        self.status = "Parado"
        self.event("parou", "Parada")
        self.log("Encerrada.")

    def _start_shared_audio_worker(self):
        """Worker exclusivo para áudio compartilhado, com fila curta e limitada."""
        if self._shared_audio_thread is not None and self._shared_audio_thread.is_alive():
            return
        audio_q = queue.Queue(maxsize=3)
        stop = threading.Event()
        self._shared_audio_q = audio_q
        self._shared_audio_stop = stop

        def worker():
            while not stop.is_set():
                try:
                    block = audio_q.get(timeout=0.05)
                except queue.Empty:
                    continue
                if block is None:
                    break
                try:
                    out = self.process_station_audio(block, already_processed=False)
                except Exception as exc:
                    self.log(f"Falha no processamento individual; áudio em bypass de segurança: {exc}")
                    out = block
                try:
                    safe = np.clip(out, -1.0, 1.0)
                    self.write((safe * 32767.0).astype("<i2").tobytes())
                except Exception as exc:
                    if self.running:
                        self.log(f"Falha ao entregar áudio desta estação: {exc}")

        thread = threading.Thread(target=worker, name=f"MGA-SharedAudio-{self.id}", daemon=True)
        self._shared_audio_thread = thread
        thread.start()

    def enqueue_shared_audio(self, block):
        """Enfileira sem esperar o DSP/VST; descarta áudio antigo quando a estação atrasa."""
        audio_q = self._shared_audio_q
        stop = self._shared_audio_stop
        if audio_q is None or stop is None or stop.is_set() or not self.running:
            return False
        item = np.array(block, dtype=np.float32, copy=True, order="C")
        try:
            audio_q.put_nowait(item)
            return True
        except queue.Full:
            try:
                audio_q.get_nowait()
            except queue.Empty:
                pass
            self._shared_audio_drops += 1
            now = time.monotonic()
            if now - self._shared_audio_last_drop_log >= 5.0:
                self._shared_audio_last_drop_log = now
                self.log(f"Processamento atrasado; descartados {self._shared_audio_drops} blocos antigos para preservar o tempo real.")
            try:
                audio_q.put_nowait(item)
                return True
            except queue.Full:
                self._shared_audio_drops += 1
                return False

    def _stop_shared_audio_worker(self):
        stop, self._shared_audio_stop = self._shared_audio_stop, None
        audio_q, self._shared_audio_q = self._shared_audio_q, None
        thread, self._shared_audio_thread = self._shared_audio_thread, None
        if stop:
            stop.set()
        if audio_q is not None:
            try:
                audio_q.put_nowait(None)
            except queue.Full:
                try:
                    audio_q.get_nowait()
                    audio_q.put_nowait(None)
                except (queue.Empty, queue.Full):
                    pass
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
            if thread.is_alive():
                self.log("Aviso: worker de áudio compartilhado não encerrou no prazo de segurança.")

    def _start_station_capture(self):
        """Abre uma fonte exclusiva e um worker isolado desta estação."""
        mode = self.cfg.get("audio_source_mode", "shared")
        if mode == "shared":
            return
        if self._station_cap is not None:
            expected = self.cfg.get("audio_input_device" if mode == "input" else "audio_output_device", "")
            if self._station_cap.get("kind") == mode and self._station_cap.get("label") == expected:
                return
            self._stop_station_capture()
        station_q = queue.Queue(maxsize=40)
        station_stop = threading.Event()
        label = self.cfg.get("audio_input_device" if mode == "input" else "audio_output_device", "")
        if mode == "input":
            if sd is None:
                raise RuntimeError("sounddevice indisponível para a fonte independente.")
            devices = list_input_devices()
            idx = next((i for name, i in devices if name == label), None)
            if idx is None:
                raise RuntimeError("Selecione um dispositivo de entrada válido para esta estação.")
            info = sd.query_devices(idx)
            sr = int(info["default_samplerate"])
            ch = max(1, min(2, int(info["max_input_channels"])))
            def callback(indata, frames, time_info, status):
                try:
                    station_q.put_nowait((indata.copy(), status))
                except queue.Full:
                    try:
                        station_q.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        station_q.put_nowait((indata.copy(), status))
                    except queue.Full:
                        pass
            stream = sd.InputStream(device=idx, channels=ch, samplerate=sr, blocksize=1024,
                                    dtype="float32", callback=callback)
            try:
                stream.start()
            except Exception:
                try:
                    stream.close()
                finally:
                    raise
            def close():
                try:
                    stream.stop()
                finally:
                    stream.close()
            device_name, kind = info["name"], "input"
        elif mode == "output":
            if pyaudio is None:
                raise RuntimeError("PyAudioWPatch indisponível para captura independente da saída.")
            pa = pyaudio.PyAudio()
            try:
                info = next((d for d in pa.get_loopback_device_info_generator() if d["name"] == label), None)
                if info is None:
                    raise RuntimeError("Selecione um dispositivo de saída/loopback válido para esta estação.")
                sr, ch = int(info["defaultSampleRate"]), max(1, min(2, int(info["maxInputChannels"])))
                def callback(in_data, frame_count, time_info, status):
                    try:
                        raw = np.frombuffer(in_data, dtype=np.float32).reshape(-1, ch).copy()
                        try:
                            station_q.put_nowait((raw, status))
                        except queue.Full:
                            try:
                                station_q.get_nowait()
                            except queue.Empty:
                                pass
                            try:
                                station_q.put_nowait((raw, status))
                            except queue.Full:
                                pass
                    except Exception as exc:
                        self.log(f"Erro na captura independente: {exc}")
                    return (None, pyaudio.paContinue)
                stream = pa.open(format=pyaudio.paFloat32, channels=ch, rate=sr, input=True,
                                 input_device_index=info["index"], frames_per_buffer=1024,
                                 stream_callback=callback)
            except Exception:
                pa.terminate()
                raise
            def close():
                try:
                    if stream.is_active():
                        stream.stop_stream()
                    stream.close()
                finally:
                    pa.terminate()
            device_name, kind = info["name"], "output"
        else:
            raise RuntimeError("Modo de fonte independente desconhecido.")

        cap = {"kind": kind, "sr": sr, "ch": ch, "device": device_name, "label": label,
               "rs": self.eng._make_resampler(sr), "close": close}
        self._station_q = station_q
        self._station_stop = station_stop
        self._station_cap = cap

        def worker():
            last_audio = None
            while not station_stop.is_set():
                try:
                    raw, status = station_q.get(timeout=0.05)
                except queue.Empty:
                    if self.running and (last_audio is None or time.monotonic() - last_audio >= 0.1):
                        try:
                            silence = np.zeros((4800, 2), dtype=np.float32)
                            out = self.process_station_audio(silence)
                            self.write((np.clip(out, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
                            last_audio = time.monotonic()
                        except Exception as exc:
                            if not station_stop.is_set():
                                self.log(f"Falha ao manter silêncio na fonte independente: {exc}")
                    elif not self.running and (last_audio is None or time.monotonic() - last_audio >= 0.25):
                        self.input_level_dbfs = [-90.0, -90.0]
                        self.level_dbfs = [-90.0, -90.0]
                        self.level_meter_db = [-90.0, -90.0]
                    continue
                if station_stop.is_set():
                    break
                try:
                    block = self.eng._prep(raw, cap)
                    if block.shape[0]:
                        out = self.process_station_audio(block)
                        if self.running:
                            self.write((np.clip(out, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
                        last_audio = time.monotonic()
                except Exception as exc:
                    if not station_stop.is_set():
                        self.log(f"Falha no processamento da fonte independente: {exc}")

        thread = threading.Thread(target=worker, name=f"MGA-StationAudio-{self.id}", daemon=True)
        self._station_thread = thread
        try:
            thread.start()
        except Exception:
            station_stop.set()
            try:
                close()
            finally:
                self._station_cap = self._station_q = self._station_thread = self._station_stop = None
            raise
        self.log(f"Fonte independente ativa: {device_name} ({sr} Hz, {ch} canal(is))")

    def _stop_station_capture(self):
        cap, self._station_cap = self._station_cap, None
        station_stop, self._station_stop = self._station_stop, None
        thread, self._station_thread = self._station_thread, None
        if station_stop:
            station_stop.set()
        if cap:
            try:
                cap["close"]()
            except Exception as exc:
                self.log(f"Aviso ao fechar fonte independente: {exc}")
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
            if thread.is_alive():
                self.log("Aviso: worker da fonte exclusiva não encerrou no prazo de segurança.")
        self._station_q = None

    def _close_sock(self):
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except Exception:
                pass
        local_server, self._local_server = self._local_server, None
        if local_server is not None:
            try:
                local_server.close()
            except Exception as exc:
                self.log(f"Aviso ao encerrar o servidor interno: {exc}")

    def _connect_destination(self):
        if self.cfg.get("server_type") == "internal":
            server = InternalStreamServer(
                self.cfg.get("bind_host", "0.0.0.0"),
                int(self.cfg["port"]),
                self.cfg.get("mount", "/stream"),
                int(self.cfg.get("max_listeners", 100)),
                self.cfg.get("format", "mp3"),
                self.cfg.get("station_name", "Rádio MGA"),
                int(self.cfg.get("bitrate", 128)),
            )
            try:
                server.start()
            except OSError as exc:
                raise ConnectError(f"não foi possível iniciar o servidor interno na porta {self.cfg['port']}: {exc}") from exc
            self._local_server = server
            self.log(f"Servidor interno iniciado: http://{self.cfg.get('host') or 'localhost'}:{server.port}{server.mount}")
            return server.publisher
        return connect_source(self.cfg)

    # ---------------------------------------------------------------- áudio
    def start_recording(self, path: str):
        """Grava em WAV o PCM estéreo processado que esta estação envia ao encoder."""
        if not self.running:
            raise RuntimeError("Inicie a transmissão antes de começar a gravação.")
        with self._record_lock:
            if self._recorder is not None:
                raise RuntimeError("Esta estação já está gravando.")
            recorder = wave.open(path, "wb")
            try:
                recorder.setnchannels(2)
                recorder.setsampwidth(2)
                recorder.setframerate(INT_SR)
            except Exception:
                recorder.close()
                raise
            try:
                _register_recording(path, self.id, self.cfg.get("name", "Estação"))
            except Exception:
                recorder.close()
                raise RuntimeError("Não foi possível criar o registro de recuperação da gravação.") from None
            self._recorder = recorder
            self.recording_path = path
            self._record_base, self._record_part, self._record_bytes = path, 1, 0
            self.recording_started_at = time.monotonic()
            self.recording_error = None
            self._record_sync_at = time.monotonic()
        self.event("info", f"Gravação WAV iniciada: {os.path.basename(path)}")
        return path

    def stop_recording(self):
        with self._record_lock:
            recorder, self._recorder = self._recorder, None
            path, self.recording_path = self.recording_path, None
            self.recording_started_at = None
            if recorder is not None:
                try:
                    recorder.close()
                except Exception as exc:
                    self.event("erro", f"Falha ao finalizar o WAV: {exc}")
            if path:
                _remember_recording(path, self.id, self.cfg.get("name", "Estação"))
                _unregister_recording(path)
        if path:
            self.event("info", f"Gravação WAV finalizada: {os.path.basename(path)}")
        return path

    _record_base, _record_part, _record_bytes = None, 1, 0

    def _rotate_recording_locked(self):
        """Abre a próxima parte do WAV antes de fechar a atual (chamar com _record_lock)."""
        old, old_path = self._recorder, self.recording_path
        root, ext = os.path.splitext(self._record_base or old_path)
        part = self._record_part + 1
        new_path = f"{root}_{part:03d}{ext}"
        new = wave.open(new_path, "wb")
        try:
            new.setnchannels(2)
            new.setsampwidth(2)
            new.setframerate(INT_SR)
            _register_recording(new_path, self.id, self.cfg.get("name", "Estação"))
        except Exception:
            new.close()
            raise
        self._recorder, self.recording_path = new, new_path
        self._record_part, self._record_bytes = part, 0
        try:
            old.close()
        except Exception as exc:
            self.event("erro", f"Falha ao finalizar a parte anterior do WAV: {exc}")
        _remember_recording(old_path, self.id, self.cfg.get("name", "Estação"))
        _unregister_recording(old_path)
        self.event("info", f"Gravação WAV dividida: continua em {os.path.basename(new_path)}")

    def write(self, pcm: bytes):
        with self._record_lock:
            recorder = self._recorder
            if recorder is not None:
                try:
                    recorder.writeframesraw(pcm)
                    self._record_bytes += len(pcm)
                    now = time.monotonic()
                    if now - getattr(self, "_record_sync_at", 0.0) >= 5.0:
                        fh = getattr(recorder, "_file", None)   # atributo interno do wave
                        if fh is not None:
                            fh.flush()
                            os.fsync(fh.fileno())
                        self._record_sync_at = now
                    if self._record_bytes >= RECORD_SEGMENT_BYTES:
                        self._rotate_recording_locked()
                except Exception as exc:
                    self.recording_error = str(exc)
                    try:
                        recorder.close()
                    except Exception:
                        pass
                    failed_path = self.recording_path
                    self._recorder = None
                    self.recording_path = None
                    self.recording_started_at = None
                    _unregister_recording(failed_path)
                    self.event("erro", f"Falha na gravação WAV: {exc}")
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
            self._proc = FFmpegProc(self.eng.ffmpeg_for(self.cfg), self.cfg, self._out_q, self.log)

    # ---------------------------------------------------------------- mudanças com a transmissão no ar
    def apply(self, new_cfg) -> str:
        """Aplica configurações; alterações de fonte são transacionadas com rollback."""
        old = dict(self.cfg)
        new = dict(new_cfg)
        source_keys = ("audio_source_mode", "audio_input_device", "audio_output_device")
        source_changed = any(old.get(k, "shared") != new.get(k, "shared") for k in source_keys)

        if source_changed:
            new_mode = new.get("audio_source_mode", "shared")
            if new_mode == "shared" and self.eng._cap is None:
                return "Fonte não alterada: ative primeiro a captura compartilhada ou selecione uma fonte exclusiva."
            self._stop_station_capture()
            if old.get("audio_source_mode", "shared") == "shared":
                self._stop_shared_audio_worker()
            self.cfg = new
            self._configure_station_dsp(new)
            self._configure_station_vst(new)
            try:
                if new_mode != "shared":
                    self._start_station_capture()
                elif self.running:
                    self._start_shared_audio_worker()
            except Exception as exc:
                self._stop_station_capture()
                self._stop_shared_audio_worker()
                self.cfg = old
                rollback_error = None
                if old.get("audio_source_mode", "shared") != "shared":
                    try:
                        self._start_station_capture()
                    except Exception as rollback_exc:
                        rollback_error = rollback_exc
                elif self.running:
                    self._start_shared_audio_worker()
                self._configure_station_dsp(old)
                self._configure_station_vst(old)
                self.event("erro", f"Falha ao trocar fonte; configuração anterior restaurada: {exc}")
                if rollback_error:
                    self.event("erro", f"Não foi possível reabrir a fonte anterior: {rollback_error}")
                    return f"Falha ao trocar fonte: {exc}. A fonte anterior também não pôde ser reaberta: {rollback_error}"
                return f"Fonte não alterada; a configuração anterior foi restaurada: {exc}"
            self.event("info", "Fonte de áudio desta estação atualizada")
            return "Fonte de áudio individual ativa; modulação e processamento iniciados."

        self.cfg = new
        self._configure_station_dsp(new)
        self._configure_station_vst(new)
        if new.get("audio_source_mode", "shared") != "shared" and self._station_cap is None:
            try:
                self._start_station_capture()
            except Exception as exc:
                return f"Falha ao iniciar a pré-escuta desta estação: {exc}"
        if not self.running:
            return "Configurações salvas; fonte individual em monitoramento."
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
            current_proc = self._proc
            if current_proc is not None and current_proc.failed:
                self._respawn_ev.set()
            if self._reconnect.is_set() or (self._respawn_ev.is_set() and ogg):
                self._reconnect.clear()
                self._respawn_ev.clear()
                self._close_sock()
                sock = None
                self._mark_disconnected()
                self.disconnected_at = time.time()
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
                    sock = self._connect_destination()
                except ConnectError as e:
                    self.connected = False
                    self.status = f"Sem conexão: {e}. Tentando de novo…"
                    self.log(self.status)
                    last_msg, last_t = self._last_conn_err          # evita repetir o mesmo erro a cada 5 s
                    if str(e) != last_msg or time.time() - last_t > 120:
                        self.event("erro", f"Falha ao conectar: {e}")
                        self._last_conn_err = (str(e), time.time())
                    retry_seconds = max(1, min(120, int(self.cfg.get("reconnect_interval", 5) or 5)))
                    next_try = (time.time() + retry_seconds if self.cfg.get("auto_reconnect", True) else float("inf"))
                    need_restart = ogg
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
                self.schedule_meta_push(delay=1.0)
            try:
                sock.sendall(chunk)
                self.bytes_sent += len(chunk)
            except OSError as e:
                self.log(f"Conexão perdida ({e}). Reconectando…")
                self.event("erro", f"Conexão perdida: {e}")
                self._close_sock()
                sock = None
                self._mark_disconnected()
                self.disconnected_at = time.time()
                self.listeners = None
                self.status = "Conexão perdida. Reconectando…"
                retry_seconds = max(1, min(120, int(self.cfg.get("reconnect_interval", 5) or 5)))
                next_try = (time.time() + retry_seconds if self.cfg.get("auto_reconnect", True) else float("inf"))
                need_restart = ogg
        self._close_sock()

    def _stats_loop(self, stop):
        warned = False
        stop.wait(3)
        while not stop.is_set():
            if self.connected:
                try:
                    if self.cfg.get("server_type") == "internal":
                        listeners = self._local_server.listener_count if self._local_server else 0
                        self.listeners = listeners
                        self.server_peak = max(int(self.server_peak or 0), listeners)
                        stop.wait(1)
                        continue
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

    def schedule_meta_push(self, delay=0.0):
        """Agenda no máximo uma atualização por estação e limita tentativas em falha de rede."""
        now = time.monotonic()
        with self._meta_push_lock:
            if self._meta_push_pending or now - self._meta_push_last_attempt < 5.0:
                return False
            self._meta_push_pending = True
            self._meta_push_last_attempt = now

        def worker():
            try:
                self.push_meta(delay)
            except Exception as exc:
                self.log(f"Falha ao atualizar metadados: {exc}")
            finally:
                with self._meta_push_lock:
                    self._meta_push_pending = False

        try:
            threading.Thread(target=worker, name=f"MGA-MetadataPush-{self.id}", daemon=True).start()
            return True
        except Exception:
            with self._meta_push_lock:
                self._meta_push_pending = False
            raise

    def push_meta(self, delay=0.0):
        if delay:
            time.sleep(delay)
        if self.cfg.get("server_type") == "internal":
            return  # O servidor interno ainda não publica metadados ICY dinâmicos.
        text = (self.cfg.get("station_meta_text") or self.eng.station_now_playing.get(self.id) or self.eng.now_playing or "").strip()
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
        self.winamp = WinampChain()
        self.proc = Processor(self.chain, self.winamp)
        self.log_q = queue.Queue()
        self.level = [-90.0, -90.0]
        self.in_level = [-90.0, -90.0]
        self.meter_mode = "peak"              # peak | truepeak | rms (medidor de saída)
        self.lufs_target = -16.0              # alvo do nivelamento automático e da faixa colorida de LUFS
        self._rms_main = RmsMeter()
        self._vu_lock = threading.Lock()
        self._vu_in = [-90.0, -90.0]
        self._vu_out = [-90.0, -90.0]
        self.dests = {}
        self.now_playing = ""
        self.station_now_playing = {}
        self._station_meta_poll = {}
        self._station_meta_errors = {}
        self.meta_cfg = {"mode": "manual", "file": "", "url": "", "format": "auto", "template": "",
                         "separator": "~", "interval": 5, "fallback": "", "manual": ""}
        self.auto_cfg = {"enabled": False, "threshold": -45.0, "hold": 0.5}
        self.armed = True
        self.auto_start_request = False
        self.process_when_idle = True      # a interface liga/desliga: com a janela visível o áudio passa pela predefinição e pelos plugins mesmo sem transmitir
        self._cap = None
        self._gen = 0
        self._aq = queue.Queue(maxsize=100)
        self._quit = False
        self._meta_quit = False
        self._meta_wake = threading.Event()
        self._last_audio = self._clock = time.time()
        self._sig_since = self._sil_since = None
        self._warned_prep = False
        self._capture_stalled = False
        # Diagnóstico de captura: contadores baratos atualizados nos callbacks.
        self._diag_lock = threading.Lock()
        self._diag = {
            "callback_blocks": 0, "queue_drops": 0, "callback_status": 0,
            "input_overflows": 0, "input_underflows": 0, "clipped_blocks": 0,
            "clipped_samples": 0, "max_queue": 0, "last_callback": None,
            "last_block_frames": 0, "capture_errors": 0,
            "processed_blocks": 0, "processing_errors": 0,
            "last_processing_ms": 0.0, "max_processing_ms": 0.0,
            "output_clip_samples": 0,
        }
        self._work_thread = threading.Thread(target=self._work, name="MGA-AudioWorker", daemon=True)
        self._meta_thread = threading.Thread(target=self._meta_loop, name="MGA-Metadata", daemon=True)
        self._work_thread.start()
        self._meta_thread.start()

    @property
    def capturing(self):
        """Indica se a captura global de áudio está aberta."""
        return self._cap is not None

    @property
    def streaming(self):
        """Indica se existe ao menos uma estação transmitindo."""
        return any(destination.running for destination in self.dests.values())

    def _persist_event(self, station, timestamp, kind, message):
        """Grava eventos de estação/captura em arquivo sem interromper o motor."""
        path = self.event_log
        if not path:
            return
        try:
            line = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(timestamp))} | {station} | {kind.upper()} | {message}\n"
            with self._ev_lock:
                folder = os.path.dirname(os.path.abspath(path))
                if folder:
                    os.makedirs(folder, exist_ok=True)
                with open(path, "a", encoding="utf-8") as stream:
                    stream.write(line)
        except Exception as exc:
            self._log(f"Não foi possível gravar o histórico de eventos: {exc}")

    def _log(self, msg):
        self.log_q.put(time.strftime("%H:%M:%S ") + msg)

    # ------------------------------------------------------------ captura
    def start_capture(self, kind, label=""):
        """kind: 'input' (microfone/linha/mesa) ou 'output' (o que toca nos alto-falantes)."""
        self.stop_capture()
        self._capture_stalled = False
        if kind == "output":
            self._start_loopback(label)
        else:
            self._start_input(label)

    def stop_capture(self):
        cap, self._cap = self._cap, None
        if cap:
            try:
                cap["close"]()
            except Exception as e:
                self._log(f"Aviso ao fechar a captura: {e}")
        # Descarta blocos da geração anterior para que uma troca de dispositivo
        # não introduza atraso perceptível na nova captura.
        while True:
            try:
                self._aq.get_nowait()
            except queue.Empty:
                break
        self.level = [-90.0, -90.0]

    def _make_resampler(self, sr):
        if sr == INT_SR or StreamResampler is None:
            return None
        return StreamResampler(float(sr), float(INT_SR), 2)

    def _next_gen(self):
        self._gen += 1
        return self._gen

    # ---- captura: chamados pelo thread de áudio do driver. Nunca podem lançar exceção. ----
    CLIP_LEVEL = 0.99885          # -0,01 dBFS, o mesmo limite mostrado na tela de Status

    def _diag_callback(self, indata, status, frames):
        """Contadores baratos do driver (blocos, avisos, overflow/underflow, clipping)."""
        try:
            overflow = underflow = False
            if status:
                over = getattr(status, "input_overflow", None)
                if over is None:                       # PyAudio entrega um inteiro (bit 0 = underflow, bit 1 = overflow)
                    code = int(status)
                    overflow, underflow = bool(code & 0x2), bool(code & 0x1)
                else:                                  # sounddevice entrega CallbackFlags
                    overflow, underflow = bool(over), bool(getattr(status, "input_underflow", False))
            clipped = int(np.count_nonzero(np.abs(indata) >= self.CLIP_LEVEL)) if getattr(indata, "size", 0) else 0
            with self._diag_lock:
                d = self._diag
                d["callback_blocks"] += 1
                d["last_callback"] = time.time()
                d["last_block_frames"] = int(frames)
                if status:
                    d["callback_status"] += 1
                d["input_overflows"] += int(overflow)
                d["input_underflows"] += int(underflow)
                if clipped:
                    d["clipped_blocks"] += 1
                    d["clipped_samples"] += clipped
        except Exception:
            pass

    def _enqueue_audio(self, gen, block):
        """Entrega o bloco ao thread de processamento. Fila cheia: descarta o mais antigo (latência limitada)."""
        dropped = False
        try:
            self._aq.put_nowait((gen, block))
        except queue.Full:
            try:
                self._aq.get_nowait()
            except queue.Empty:
                pass
            try:
                self._aq.put_nowait((gen, block))
            except queue.Full:
                pass
            dropped = True
        size = self._aq.qsize()
        with self._diag_lock:
            if dropped:
                self._diag["queue_drops"] += 1
            if size > self._diag["max_queue"]:
                self._diag["max_queue"] = size

    def diagnostics(self):
        """Instantâneo para a tela de Status: captura, fila, DSP e encoders."""
        with self._diag_lock:
            d = dict(self._diag)
        cap = self._cap
        dests = list(self.dests.values())
        procs = 0
        for x in dests:
            proc = getattr(x, "_proc", None)
            popen = getattr(proc, "p", None)
            if popen is not None and popen.poll() is None:
                procs += 1
        d.update(
            capturing=cap is not None,
            capture_kind=(cap or {}).get("kind", "—"),
            device=(cap or {}).get("device", "—"),
            sample_rate=(cap or {}).get("sr", 0),
            channels=(cap or {}).get("ch", 0),
            queue_size=self._aq.qsize(),
            queue_capacity=self._aq.maxsize,
            capture_stalled=bool(self._capture_stalled),
            dsp_faulted=bool(getattr(self.proc, "faulted", False)),
            ffmpeg_available=bool(self.ffmpeg) and (os.path.isfile(self.ffmpeg) or shutil.which(self.ffmpeg) is not None),
            encoder_processes=procs,
            running_destinations=sum(1 for x in dests if x.running),
        )
        return d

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
            try:
                self._diag_callback(indata, status, frames)
                self._enqueue_audio(gen, indata.copy())
            except Exception:
                with self._diag_lock:
                    self._diag["capture_errors"] += 1
        stream = sd.InputStream(device=idx, channels=ch, samplerate=sr, blocksize=1024, dtype="float32", callback=cb)
        stream.start()
        self._cap = dict(kind="input", sr=sr, ch=ch, gen=gen, device=info["name"],
                         rs=self._make_resampler(sr), close=lambda: (stream.stop(), stream.close()))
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
                    raw = np.frombuffer(in_data, dtype=np.float32).reshape(-1, ch).copy()
                    self._diag_callback(raw, status, frame_count)
                    self._enqueue_audio(gen, raw)
                except Exception:
                    with self._diag_lock:
                        self._diag["capture_errors"] += 1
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
        self._cap = dict(kind="output", sr=sr, ch=ch, gen=gen, device=info["name"],
                         rs=self._make_resampler(sr), close=close)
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

    def _note_main_peak(self, in_peak, out_peak):
        with self._vu_lock:
            if in_peak is not None:
                self._vu_in = [max(a, b) for a, b in zip(self._vu_in, in_peak)]
            if out_peak is not None:
                self._vu_out = [max(a, b) for a, b in zip(self._vu_out, out_peak)]

    def consume_vu(self):
        """(entrada, saída): maior pico por canal desde a última leitura."""
        with self._vu_lock:
            inp, out = self._vu_in, self._vu_out
            self._vu_in, self._vu_out = [-90.0, -90.0], [-90.0, -90.0]
        return inp, out

    def _write_all(self, audio):
        """Distribui áudio sem bloquear: cada estação processa em seu próprio worker."""
        for d in list(self.dests.values()):
            if not d.running or d.cfg.get("audio_source_mode", "shared") != "shared":
                continue
            try:
                if not d.enqueue_shared_audio(audio):
                    d.log("Worker de áudio ainda não está disponível; bloco ignorado.")
            except Exception as exc:
                d.log(f"Falha ao enfileirar áudio da estação: {exc}")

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
            try:
                blk = self._prep(raw, cap)
            except Exception as e:
                if not self._warned_prep:
                    self._log(f"Erro ao preparar o áudio: {e}")
                    self._warned_prep = True
                continue
            if blk.shape[0] == 0:
                continue
            if self._capture_stalled:
                self._capture_stalled = False
                ts = time.time()
                self._log("Captura de áudio recuperada.")
                self._persist_event("Captura", ts, "ok", "Recebimento de áudio recuperado")
            self._last_audio = self._clock = time.time()
            # Medidor de entrada: nível bruto capturado, antes do fader de entrada (dBFS).
            raw_input_peak = self._peaks(blk)
            self.in_level = raw_input_peak
            self._note_main_peak(raw_input_peak, None)
            # Mantém a lógica de início automático sensível ao sinal já ajustado pelo fader.
            blk = self.proc.apply_gain(blk)
            post_input_gain_peak = self._peaks(blk)
            streaming = self.streaming
            process_started = time.perf_counter()
            if streaming or self.chain.editor_open or self.process_when_idle:   # o VU de saída mostra o efeito do plugin
                out = blk
                try:
                    if self.proc.active():
                        was_faulted = self.proc.faulted
                        out = self.proc.process(blk, INT_SR)
                        if self.proc.faulted and not was_faulted:
                            with self._diag_lock:
                                self._diag["processing_errors"] += 1
                            self._log(f"Falha no DSP; processamento nativo desativado: {self.proc.last_error or 'erro não identificado'}")
                        # Só há etapa de saída global quando existe processamento global ativo. Sem ele nada
                        # é aplicado aqui: o áudio vai direto às estações, que têm cadeia, ganho e limitador próprios.
                        out = self.proc.apply_output_stage(out)
                except Exception as e:
                    self.proc.faulted = True
                    with self._diag_lock:
                        self._diag["processing_errors"] += 1
                    self._log(f"Erro no processamento de áudio — bypass ativado: {e}")
                    out = self.proc.apply_output_stage(blk)
                if streaming:
                    # A etapa de saída de cada estação aplica seu DSP, ganho e limiter próprios.
                    self._write_all(blk)
                elapsed_ms = (time.perf_counter() - process_started) * 1000.0
                with self._diag_lock:
                    self._diag["processed_blocks"] += 1
                    self._diag["last_processing_ms"] = elapsed_ms
                    self._diag["max_processing_ms"] = max(self._diag["max_processing_ms"], elapsed_ms)
                    if out is not blk:                    # sem processamento global, não há o que contar aqui
                        self._diag["output_clip_samples"] += int(np.count_nonzero(np.abs(out) > 1.0))
                self.level = meter_levels(self.meter_mode, out, self._rms_main, INT_SR)  # após DSP, plugins e fader final
            else:
                self.level = (post_input_gain_peak if self.meter_mode == "peak"
                              else meter_levels(self.meter_mode, blk, self._rms_main, INT_SR))
            self._note_main_peak(None, self.level)
            self._auto_logic(max(post_input_gain_peak))

    def _idle(self):
        """Sem áudio chegando: zera o medidor e, se houver transmissão, envia silêncio (mantém o servidor conectado)."""
        now = time.time()
        cap = self._cap
        if cap is not None:
            with self._diag_lock:
                last_cb = self._diag.get("last_callback")
            if last_cb is not None and now - last_cb > 2.0 and not self._capture_stalled:
                self._capture_stalled = True
                msg = f"Sem novos blocos de captura há {now - last_cb:.1f} s ({cap.get('device', 'dispositivo desconhecido')})."
                self._log("ALERTA: " + msg)
                self._persist_event("Captura", now, "erro", msg)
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
            self._write_all(np.zeros((frames, 2), dtype=np.float32))
            self._clock += frames / INT_SR

    def _auto_logic(self, lvl):
        now, a = time.time(), self.auto_cfg
        loud = lvl > a["threshold"]
        # A detecção continua ativa mesmo com outras estações no ar: assim,
        # estações ainda paradas também podem iniciar sem tocar nas transmissões existentes.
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

    def ffmpeg_for(self, cfg=None):
        """Todas as transmissões usam o FFmpeg padrão distribuído com o MGA."""
        return self.ffmpeg

    # ------------------------------------------------------------ transmissões
    def start_dest(self, cfg):
        if cfg.get("audio_source_mode", "shared") == "shared" and self._cap is None:
            raise RuntimeError("Nenhuma entrada de áudio compartilhada ativa. Escolha uma fonte na estação ou ative a captura geral.")
        d = self.dests.get(cfg["id"])
        if d is None:
            d = self.dests[cfg["id"]] = Destination(self, cfg)
        elif not d.running:
            d.cfg = dict(cfg)
            d._configure_station_dsp(d.cfg)
            d._configure_station_vst(d.cfg)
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

    def preview_dest_source(self, cfg) -> str:
        """Abre a fonte exclusiva e inicia modulação/VU mesmo sem transmissão no ar."""
        d = self.dests.get(cfg["id"])
        if d is None:
            d = self.dests[cfg["id"]] = Destination(self, cfg)
        return d.apply(cfg)

    def apply_dest(self, cfg) -> str:
        d = self.dests.get(cfg["id"])
        if d is None:
            d = self.dests[cfg["id"]] = Destination(self, cfg)
        return d.apply(cfg)

    def remove_dest(self, dest_id):
        d = self.dests.pop(dest_id, None)
        if d:
            d.stop()
            d._stop_station_capture()
            if d.station_vst is not None:
                d.station_vst.close()
                d.station_vst = None

    # ------------------------------------------------------------ metadados (RDS)
    def refresh_meta(self):
        self._meta_wake.set()

    def _meta_loop(self):
        """Lê metadados isoladamente por estação e só envia quando o título muda."""
        while not self._meta_quit:
            woke = self._meta_wake.wait(0.5)
            self._meta_wake.clear()
            now = time.time()
            for d in list(self.dests.values()):
                dc = d.cfg
                mode = dc.get("station_meta_mode", "manual") or "manual"
                if mode == "inherit":  # compatibilidade com configurações antigas sem fonte própria
                    mode = "manual"
                if mode == "xml_file":
                    mode = "file"
                station_text = ""
                try:
                    if mode == "manual":
                        station_text = rds.clean_text(dc.get("station_meta_manual", dc.get("station_meta_text", "")))
                    elif mode in ("file", "url"):
                        interval = max(2, int(dc.get("station_meta_interval", 5) or 5))
                        if woke or now - self._station_meta_poll.get(d.id, 0) >= interval:
                            self._station_meta_poll[d.id] = now
                            source = {"mode": mode, "file": dc.get("station_meta_file", ""),
                                      "url": dc.get("station_meta_url", ""),
                                      "format": dc.get("station_meta_format", "auto"),
                                      "template": dc.get("station_meta_template", ""),
                                      "separator": dc.get("station_meta_separator", "~"),
                                      "fallback": dc.get("station_meta_fallback", "")}
                            station_text = rds.clean_text(rds.fetch(source) or source["fallback"])
                        else:
                            station_text = self.station_now_playing.get(d.id, "")
                    else:
                        station_text = ""
                    if station_text:
                        self._station_meta_errors.pop(d.id, None)
                except Exception as ex:
                    msg = f"Metadados da estação {dc.get('name', d.id)}: {ex}"
                    if self._station_meta_errors.get(d.id) != msg:
                        self._log(msg)
                        self._station_meta_errors[d.id] = msg
                    station_text = self.station_now_playing.get(d.id, "")
                if station_text and station_text != self.station_now_playing.get(d.id):
                    self.station_now_playing[d.id] = station_text
                if d.running and d.connected and station_text and station_text != d._last_sent:
                    d.schedule_meta_push()

    def close(self):
        self._meta_quit = self._quit = True
        self._meta_wake.set()
        self.stop_all(manual=False)
        for destination in list(self.dests.values()):
            destination._stop_station_capture()
            if destination.station_vst is not None:
                destination.station_vst.close()
                destination.station_vst = None
        self.stop_capture()
        for thread in (self._work_thread, self._meta_thread):
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=2.0)
        self.winamp.close()
        self.chain.close()
