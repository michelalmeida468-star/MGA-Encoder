"""Cadeia de plugins VST2 (.dll) e VST3 — lado do programa.

Os plugins rodam num PROCESSO SEPARADO (pluginhost.py). Assim a janela do plugin não trava o programa, um plugin com
defeito não derruba a transmissão, e se o processo falhar o áudio continua sem o plugin enquanto ele é reiniciado.
"""
import json
import os
import queue
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time

import numpy as np

from pluginhost import HDR, read_frame
from vst2host import is_vst2_candidate, pe_machine
from settings import data_dir

AVAILABLE = True
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PROCESS_TIMEOUT = 0.03           # 3x o orçamento de bloco de 10 ms; evita prender uma estação por 120 ms


class VstChain:
    host_cmd = None              # (testes) comando alternativo para iniciar o auxiliar

    def __init__(self):
        self.items = []          # dicts: path, name, kind, has_editor, enabled, hid, state, error, editor_open
        self.master = True
        self.faulted = False
        self.log = lambda msg: None
        self._lock = threading.RLock()
        self._wlock = threading.Lock()
        self._proc = None
        self._sock = None
        self._alive = False
        self._replies = {}
        self._reply_lock = threading.Lock()
        self._rid = 0
        self._audio_q = queue.Queue(maxsize=8)
        self._audio_pending = {}
        self._audio_pending_lock = threading.Lock()
        self.processed_blocks = 0
        self.process_timeouts = 0
        self.last_process_ok = False
        self.last_process_error = None
        self._seq = 0
        self._timeouts = 0
        self._bypass_until = 0.0
        self._restart_times = []
        self._last_restart_try = 0.0
        self._restart_pending = False

    # ---------------------------------------------------------------- processo auxiliar
    @property
    def editor_open(self):
        return any(it.get("editor_open") for it in self.items)

    def _command(self, port, token):
        base = self.host_cmd or ([sys.executable] if getattr(sys, "frozen", False)
                                 else [sys.executable, os.path.abspath(sys.argv[0])])
        return list(base) + ["--plugin-host", str(port), token]

    def _start_host(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(25)
        token = secrets.token_hex(16)
        try:
            log_path = data_dir() / "vst_host.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            # O descritor é herdado pelo processo filho; o Windows mantém sua cópia
            # após o fechamento do handle do processo pai.
            with log_path.open("a", encoding="utf-8", buffering=1) as host_log:
                host_log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Iniciando auxiliar: {self._command(srv.getsockname()[1], token)!r}\n")
                self._proc = subprocess.Popen(self._command(srv.getsockname()[1], token),
                                              stdin=subprocess.DEVNULL, stdout=host_log,
                                              stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
            self.log(f"Processo de plugins iniciado (PID {self._proc.pid}).")
            # Espera o auxiliar conectar, mas desiste logo se ele já tiver morrido (antes esperava 25 s em vão).
            deadline, conn = time.time() + 25, None
            srv.settimeout(0.5)
            while conn is None:
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    code = self._proc.poll() if self._proc is not None else None
                    if code is not None:
                        raise RuntimeError(f"o auxiliar encerrou ao iniciar (código {code})") from None
                    if time.time() > deadline:
                        raise TimeoutError("o auxiliar não respondeu em 25 s") from None
        except Exception as e:
            self._kill_proc()
            self.last_exit = f"falha ao iniciar: {e}"
            raise RuntimeError(f"Não foi possível iniciar o processo de plugins: {e}{self._host_log_tail()}") from e
        finally:
            srv.close()
        conn.settimeout(10)
        got = b""
        while not got.endswith(b"\n") and len(got) < 64:
            part = conn.recv(1)
            if not part:
                break
            got += part
        if got.strip().decode(errors="replace") != token:
            conn.close()
            self._kill_proc()
            raise RuntimeError("Processo de plugins não se identificou corretamente.")
        conn.settimeout(None)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock = conn
        self._alive = True
        threading.Thread(target=self._reader, args=(conn,), daemon=True).start()

    def _ensure_host(self):
        if not self._alive:
            self._start_host()

    def _kill_proc(self):
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            try:
                p.kill()
                p.wait(timeout=2.0)
            except Exception:
                try:
                    p.terminate()
                    p.wait(timeout=1.0)
                except Exception:
                    pass

    def _stop_host(self):
        if self._alive:
            try:
                self._send(b"C", json.dumps({"cmd": "shutdown", "rid": 0}).encode())
            except Exception:
                pass
        self._alive = False
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except Exception:
                pass
        self._kill_proc()

    def _send(self, typ, payload):
        with self._wlock:
            self._sock.sendall(HDR.pack(typ, len(payload)) + payload)

    def _reader(self, conn):
        try:
            while True:
                typ, data = read_frame(conn)
                if typ == b"A":
                    seq = struct.unpack_from("<I", data)[0]
                    with self._audio_pending_lock:
                        slot = self._audio_pending.get(seq)
                    if slot is not None:
                        slot[1] = data[4:]
                        slot[0].set()
                elif typ == b"R":
                    msg = json.loads(data)
                    with self._reply_lock:
                        slot = self._replies.get(msg.get("rid"))
                        if slot:
                            slot[1] = msg
                            slot[0].set()
                elif typ == b"E":
                    self._on_event(json.loads(data))
        except Exception as exc:
            reason = str(exc)
        else:
            reason = "conexão encerrada"
        if conn is self._sock:
            self._alive = False
            code = self._proc.poll() if self._proc is not None else None
            self.last_exit = f"código {code}: {reason}"
            self.log(f"Processo auxiliar VST encerrou inesperadamente (código {code}): {reason}")
            with self._reply_lock:
                pending = list(self._replies.values())
            for slot in pending:
                slot[0].set()

    def _on_event(self, ev):
        it = next((i for i in self.items if i.get("hid") == ev.get("id")), None)
        kind = ev.get("ev")
        if it is None:
            return
        if kind == "editor_opened":
            it["editor_open"] = True
        elif kind == "editor_closed":
            it["editor_open"] = False
            if ev.get("state"):
                it["state"] = ev["state"]
        elif kind == "fault":
            it["error"] = ev.get("error", "falha no plugin")
            self.log(f"Plugin “{it['name']}” falhou e foi desativado: {it['error']}")

    last_exit = ""

    @staticmethod
    def _host_log_tail(max_chars=700):
        """Final do vst_host.log: normalmente mostra por que o auxiliar caiu (DLL ausente, plugin que travou...)."""
        try:
            with (data_dir() / "vst_host.log").open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 4096))
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            return ""
        text = "\n".join(line for line in text.splitlines() if line.strip())[-max_chars:]
        return f"\n\nFinal do vst_host.log:\n{text}" if text else ""

    def _request(self, cmd, timeout=30.0):
        if not self._alive:
            why = f" Último encerramento: {self.last_exit}." if self.last_exit else ""
            raise RuntimeError(f"O processo de plugins não está ativo.{why}{self._host_log_tail()}")
        with self._lock:
            self._rid += 1
            rid = self._rid
        slot = [threading.Event(), None]
        with self._reply_lock:
            self._replies[rid] = slot
        try:
            self._send(b"C", json.dumps(dict(cmd, rid=rid)).encode())
            if not slot[0].wait(timeout) or slot[1] is None:
                raise RuntimeError("O processo de plugins não respondeu.")
            return slot[1]
        except OSError as e:
            self._alive = False
            raise RuntimeError(f"Conexão com o processo de plugins perdida: {e}") from e
        finally:
            with self._reply_lock:
                self._replies.pop(rid, None)

    def _sync(self):
        """Envia ordem e liga/desliga de cada plugin ao auxiliar."""
        if not self._alive:
            return
        loaded = [it for it in self.items if it.get("hid")]
        try:
            self._request({"cmd": "config", "order": [it["hid"] for it in loaded],
                           "enabled": {str(it["hid"]): bool(it["enabled"]) for it in loaded}}, timeout=5)
        except Exception:
            pass

    # ---------------------------------------------------------------- gerenciamento da lista
    def add(self, path, enabled=True, state_b64=None):
        low = path.lower().rstrip("/\\")
        if not (low.endswith((".vst3", ".dll")) or low.startswith("builtin:")
                or (sys.platform != "win32" and low.endswith(".so"))):
            raise ValueError("Escolha um plugin VST3 (.vst3) ou VST2 (.dll).")
        if low.endswith(".dll") and sys.platform == "win32":
            mach = pe_machine(path)
            if mach == "x86":
                raise ValueError("Este plugin é de 32 bits e o MGA Encoder é de 64 bits. Use a versão de 64 bits.")
        self._ensure_host()
        r = self._request({"cmd": "load", "path": path, "state": state_b64}, timeout=90)
        if not r.get("ok"):
            if not any(it.get("hid") for it in self.items):
                self._stop_host()
            raise RuntimeError(r.get("error", "falha ao carregar o plugin"))
        with self._lock:
            self.items.append(dict(path=path, name=r["name"], kind=r["kind"], has_editor=r["has_editor"],
                                   enabled=enabled, hid=r["id"], state=r.get("state") or state_b64, error=None,
                                   editor_open=False))
        self.faulted = False
        self._sync()

    def add_failed(self, entry, error):
        path = entry.get("path", "?")
        with self._lock:
            self.items.append(dict(path=path, name=os.path.splitext(os.path.basename(path.rstrip("/\\")))[0],
                                   kind="", has_editor=False, enabled=entry.get("enabled", True), hid=None,
                                   state=entry.get("state"), error=error, editor_open=False))

    def remove(self, i):
        # Só confirma a remoção local depois que o processo auxiliar confirmar a
        # remoção real. Antes, um timeout deixava a UI sem o item enquanto o host
        # continuava processando o plugin.
        with self._lock:
            if not 0 <= i < len(self.items):
                return False
            it = self.items[i]
        if it.get("editor_open"):
            raise RuntimeError("Feche a janela de configuração deste plugin antes de removê-lo.")
        if it.get("hid") and self._alive:
            reply = self._request({"cmd": "remove", "id": it["hid"]}, timeout=10)
            if not reply.get("ok"):
                raise RuntimeError(reply.get("error", "O processo auxiliar não confirmou a remoção."))
        with self._lock:
            # Usa a identidade do item, não o índice antigo: evita remover outro
            # plugin caso a lista tenha mudado enquanto a operação aguardava.
            try:
                self.items.remove(it)
            except ValueError:
                return False
            has_loaded = any(x.get("hid") for x in self.items)
        if not has_loaded:
            self._stop_host()                      # sem plugins: libera o processo (programa fica mais leve)
        return True

    def move(self, i, delta):
        with self._lock:
            j = i + delta
            if 0 <= i < len(self.items) and 0 <= j < len(self.items):
                self.items[i], self.items[j] = self.items[j], self.items[i]
                self._sync()
                return j
        return i

    def set_enabled(self, i, enabled):
        with self._lock:
            if 0 <= i < len(self.items):
                self.items[i]["enabled"] = enabled
        self._sync()

    def set_master(self, on):
        self.master = on

    # ---------------------------------------------------------------- áudio
    def active(self):
        return (self.master and self._alive and time.time() >= self._bypass_until
                and any(it["enabled"] and it.get("hid") and not it["error"] for it in self.items))

    def process(self, blk, sr=None):
        """Processa o bloco e aguarda somente a resposta correspondente."""
        if not self.active():
            self.last_process_ok = False
            return blk
        self._seq = (self._seq + 1) & 0xFFFFFFFF
        seq = self._seq
        slot = [threading.Event(), None]
        with self._audio_pending_lock:
            self._audio_pending[seq] = slot
        try:
            self._send(b"A", struct.pack("<I", seq) + np.ascontiguousarray(blk, dtype="<f4").tobytes())
        except OSError as exc:
            with self._audio_pending_lock:
                self._audio_pending.pop(seq, None)
            self._alive = False
            self.last_process_ok = False
            self.last_process_error = str(exc)
            return blk
        try:
            if not slot[0].wait(PROCESS_TIMEOUT) or slot[1] is None:
                self._timeouts += 1
                self.process_timeouts += 1
                self.last_process_ok = False
                self.last_process_error = "O processo auxiliar não respondeu dentro do prazo."
                if self._timeouts >= 5:
                    self._bypass_until = time.time() + 3.0
                    self._timeouts = 0
                    self.log("O processo VST excedeu repetidamente o prazo de áudio; ativando bypass e reiniciando o auxiliar isolado.")
                    self._abort_unresponsive_host()
                return blk
            self._timeouts = 0
            out = np.frombuffer(slot[1], dtype="<f4").reshape(-1, 2)
            if out.shape != blk.shape or not np.isfinite(out).all():
                self.last_process_ok = False
                self.last_process_error = "O plugin devolveu um bloco inválido."
                return blk
            self.processed_blocks += 1
            self.last_process_ok = True
            self.last_process_error = None
            return out.astype(np.float32, copy=False)
        finally:
            with self._audio_pending_lock:
                self._audio_pending.pop(seq, None)

    # ---------------------------------------------------------------- janela e estado
    def show_editor(self, i):
        """Abre a janela do plugin (no processo auxiliar) e volta na hora — o programa não trava."""
        it = self.items[i]
        if not self._alive and it.get("path"):
            self.maintain(force=True)             # o auxiliar caiu: sobe de novo e recarrega os plugins antes de abrir
            it = self.items[i] if i < len(self.items) else it
        if not it.get("hid"):
            raise RuntimeError(it["error"] or "Plugin não carregado." + self._host_log_tail())
        if not it["has_editor"]:
            raise RuntimeError("Este plugin não tem janela de edição.")
        r = self._request({"cmd": "editor", "id": it["hid"]}, timeout=15)
        if not r.get("ok"):
            raise RuntimeError(r.get("error", "não foi possível abrir a janela"))
        it["editor_open"] = True

    def refresh_states(self):
        if not self._alive:
            return
        try:
            r = self._request({"cmd": "states"}, timeout=3)
            for it in self.items:
                st = r.get("states", {}).get(str(it.get("hid")))
                if st:
                    it["state"] = st
        except Exception:
            pass

    def to_config(self, refresh=True):
        if refresh:
            self.refresh_states()
        return [{"path": it["path"], "enabled": it["enabled"], "state": it.get("state")} for it in self.items]

    # ---------------------------------------------------------------- vigilância (chamada pela interface)
    def _abort_unresponsive_host(self):
        """Encerra fora da thread de áudio um auxiliar que parou de responder."""
        if self._restart_pending:
            return
        self._restart_pending = True
        self._alive = False
        sock, self._sock = self._sock, None
        proc, self._proc = self._proc, None

        def cleanup():
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
            self._restart_pending = False

        threading.Thread(target=cleanup, name="MGA-VST-watchdog", daemon=True).start()

    def maintain(self, force=False):
        """Reinicia o processo de plugins se ele cair, recarregando os plugins e seus ajustes.

        force=True ignora o intervalo entre tentativas (uso: o usuário pediu para abrir um plugin)."""
        if self._restart_pending:
            return
        wanted = [it for it in self.items if it.get("path") and (it.get("hid") or it["error"] is None)]
        if self._alive or not wanted or not self.master:
            return
        now = time.time()
        self._restart_times = [t for t in self._restart_times if now - t < 120]
        if not force and (now - self._last_restart_try < 5 or len(self._restart_times) >= 5):
            return
        self._last_restart_try = now
        self._restart_times.append(now)
        self.log("O processo de plugins parou. Reiniciando…")
        self._stop_host()
        try:
            self._start_host()
            for it in self.items:
                if it.get("path") and not (it["error"] and not it.get("hid")):
                    r = self._request({"cmd": "load", "path": it["path"], "state": it.get("state")}, timeout=90)
                    it["hid"], it["error"] = (r["id"], None) if r.get("ok") else (None, r.get("error"))
                    it["editor_open"] = False
            self._sync()
            self.log("Plugins recarregados.")
        except Exception as e:
            self.log(f"Não foi possível reiniciar os plugins: {e}")

    def close(self):
        try:
            self.refresh_states()
        finally:
            self._stop_host()


def _walk_plugins(root, found, info, max_depth=4):
    """Procura plugins dentro de 'root': VST3 (.vst3) e DLLs de VST2 de 64 bits. Conta o que ignorou (para explicar ao usuário)."""
    base_depth = root.rstrip("\\/").count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath.rstrip("\\/").count(os.sep) - base_depth >= max_depth:
            dirnames[:] = []
        for d in list(dirnames):
            if d.lower().endswith(".vst3"):
                found.append((os.path.join(dirpath, d), "VST3"))
                dirnames.remove(d)
        for f in filenames:
            low = f.lower()
            p = os.path.join(dirpath, f)
            if low.endswith(".vst3"):
                found.append((p, "VST3"))
            elif low.endswith(".dll"):
                mach = pe_machine(p)
                if mach == "x86":
                    info["x86"] = info.get("x86", 0) + 1                 # plugin de 32 bits: não serve neste programa
                elif is_vst2_candidate(p):
                    found.append((p, "VST2"))
                else:
                    info["outras"] = info.get("outras", 0) + 1           # DLL de apoio, não é plugin


def _dedupe(found):
    seen, out = set(), []
    for p, k in sorted(found, key=lambda t: os.path.basename(t[0]).lower()):
        if p.lower() not in seen:
            seen.add(p.lower())
            out.append((p, k))
    return out


def scan_folder(folder):
    """Lê UMA pasta (e as subpastas) como o RadioCaster: devolve ([(caminho, 'VST2'|'VST3')], info)."""
    found, info = [], {}
    if folder and os.path.isdir(folder):
        _walk_plugins(folder, found, info)
    return _dedupe(found), info


def bundled_plugin_path():
    """Caminho do MGA Processador VST2 distribuído junto com o Encoder."""
    base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(base, "plugins", "MGA Processador.dll")
    return path if os.path.isfile(path) else ""


def scan_installed(extra_folders=()):
    """Plugins nas pastas padrão do Windows + as pastas que o usuário já escolheu. Devolve ([(caminho, tipo)], info)."""
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    cf = os.environ.get("CommonProgramFiles", r"C:\Program Files\Common Files")
    la = os.environ.get("LOCALAPPDATA", "")
    roots = [os.path.join(cf, "VST3"), os.path.join(la, "Programs", "Common", "VST3"),
             os.path.join(pf, "VSTPlugins"), os.path.join(pf, "Steinberg", "VSTPlugins"), os.path.join(cf, "VST2"),
             os.path.join(cf, "Steinberg", "VST2"), os.path.join(pf, "VST2"),
             os.path.join(os.path.dirname(bundled_plugin_path()), "") if bundled_plugin_path() else ""] + list(extra_folders)
    found, info = [], {}
    for root in roots:
        if root and os.path.isdir(root):
            _walk_plugins(root, found, info)
    return _dedupe(found), info
