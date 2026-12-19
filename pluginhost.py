"""Processo auxiliar que hospeda os plugins VST2 (.dll) e VST3.

Roda separado do programa principal: a janela do plugin e o processamento pesado não travam o MGA Encoder, e se um
plugin falhar só este processo é afetado (o programa reinicia o auxiliar sozinho).
Fala com o programa por uma conexão local (127.0.0.1) com mensagens: tipo(1 byte) + tamanho(4) + dados.
  'A' = bloco de áudio (seq uint32 + float32 estéreo intercalado)   'C' = comando JSON   'R' = resposta   'E' = evento
"""
import base64
import json
import os
import queue
import socket
import struct
import sys
import threading

import numpy as np

SR = 48000
HDR = struct.Struct("<cI")

AUDIO_QUEUE_MAXSIZE = 2


def enqueue_audio_frame(audio_q, data):
    """Mantém a fila limitada; ao saturar, devolve o bloco antigo para bypass imediato."""
    try:
        audio_q.put_nowait(data)
        return None
    except queue.Full:
        pass
    try:
        displaced = audio_q.get_nowait()
    except queue.Empty:
        displaced = None
    if displaced is None:
        return data
    try:
        audio_q.put_nowait(data)
    except queue.Full:
        return data
    return displaced


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("conexão encerrada")
        buf += chunk
    return bytes(buf)


def read_frame(sock):
    typ, n = HDR.unpack(recv_exact(sock, HDR.size))
    return typ, (recv_exact(sock, n) if n else b"")


def fit_window(win, w, h):
    """O plugin informa o tamanho da janela em pixels REAIS da tela; o Qt trabalha em pixels lógicos, que mudam com a
    escala do Windows (125%, 133%, 150%...). Dividir pela escala deixa a janela exatamente do tamanho do plugin,
    sem sobra em branco nem corte. O tamanho é fixo: acompanha só o que o próprio plugin pedir."""
    dpr = win.devicePixelRatioF() or 1.0
    win.setFixedSize(max(1, int(round(w / dpr))), max(1, int(round(h / dpr))))


class _Host:
    def __init__(self, sock, use_qt):
        self.sock, self.use_qt = sock, use_qt
        self.wlock = threading.Lock()
        self.proc_lock = threading.RLock()
        self.entries, self.order = {}, []
        self.next_id = 1
        self.stop = threading.Event()
        self.audio_q = queue.Queue(maxsize=AUDIO_QUEUE_MAXSIZE)
        self.cmd_q = queue.Queue()
        self.windows = {}
        self.qt = None

    # ---------------------------------------------------------------- comunicação
    def send(self, typ, payload):
        with self.wlock:
            self.sock.sendall(HDR.pack(typ, len(payload)) + payload)

    def reply(self, rid, **kw):
        self.send(b"R", json.dumps(dict(kw, rid=rid)).encode())

    def event(self, **kw):
        try:
            self.send(b"E", json.dumps(kw).encode())
        except OSError:
            pass

    def reader(self):
        try:
            while not self.stop.is_set():
                typ, data = read_frame(self.sock)
                if typ == b"A":
                    # Sobrecarga: não acumula áudio antigo; devolve o bloco deslocado em bypass.
                    bypass = enqueue_audio_frame(self.audio_q, data)
                    if bypass is not None:
                        self.send(b"A", bypass)
                elif typ == b"C":
                    self.cmd_q.put(json.loads(data))
        except Exception:
            pass
        self.stop.set()
        self.audio_q.put(None)
        self.cmd_q.put({"cmd": "shutdown", "rid": 0})

    # ---------------------------------------------------------------- áudio (thread própria)
    def audio_loop(self):
        while not self.stop.is_set():
            data = self.audio_q.get()
            if data is None:
                break
            if len(data) < 4 or (len(data) - 4) % 8:          # bloco malformado: descarta, não derruba a thread
                continue
            seq = data[:4]
            x = np.frombuffer(data, dtype="<f4", offset=4).reshape(-1, 2).astype(np.float32)
            with self.proc_lock:
                for pid in list(self.order):
                    e = self.entries.get(pid)
                    if e and e["enabled"] and not e["faulted"]:
                        try:
                            x = e["proc"](x)
                        except Exception as ex:
                            e["faulted"] = True
                            self.event(ev="fault", id=pid, error=f"{type(ex).__name__}: {ex}")
            try:
                self.send(b"A", seq + np.ascontiguousarray(x, dtype="<f4").tobytes())
            except OSError:
                break

    # ---------------------------------------------------------------- plugins
    def _load(self, cmd):
        path, state = cmd["path"], cmd.get("state")
        low = path.lower().rstrip("/\\")
        pid = self.next_id
        if path.startswith("builtin:"):                       # só para testes automáticos
            from pedalboard import Gain, Pedalboard
            board = Pedalboard([Gain(gain_db=float(path.split(":")[1]))])
            proc = lambda x: np.ascontiguousarray(board(np.ascontiguousarray(x.T), SR, reset=False).T)
            ent = dict(kind="teste", name="Ganho de teste", proc=proc, plugin=None, has_editor=False)
        elif low.endswith(".vst3"):
            from pedalboard import Pedalboard, load_plugin
            pl = load_plugin(path)
            if getattr(pl, "is_instrument", False):
                raise RuntimeError("Este plugin é um instrumento. Escolha um plugin de efeito.")
            if state:
                try:
                    pl.raw_state = base64.b64decode(state)
                except Exception:
                    pass
            board = Pedalboard([pl])
            proc = lambda x: np.ascontiguousarray(board(np.ascontiguousarray(x.T), SR, reset=False).T)
            ent = dict(kind="VST3", name=os.path.splitext(os.path.basename(low))[0], proc=proc, plugin=pl,
                       has_editor=True)
        else:
            from vst2host import Vst2Plugin
            holder = {}
            pl = Vst2Plugin(path, SR, 4096, on_resize=lambda w, h: self._resize(holder.get("id"), w, h))
            if state:
                pl.set_state(state)
            ent = dict(kind="VST2", name=pl.name, proc=pl.process, plugin=pl, has_editor=pl.has_editor, holder=holder)
            holder["id"] = pid
        self.next_id += 1
        ent.update(path=path, enabled=True, faulted=False)
        with self.proc_lock:
            self.entries[pid] = ent
            self.order.append(pid)
        return pid, ent

    def _state_of(self, ent):
        # VST2/VST3 não devem receber consultas de estado concorrentes ao process().
        with self.proc_lock:
            pl = ent["plugin"]
            if pl is None:
                return None
            if ent["kind"] == "VST2":
                return pl.get_state()
            try:
                return base64.b64encode(bytes(pl.raw_state)).decode()
            except Exception:
                return None

    # ---------------------------------------------------------------- janela do plugin
    def _resize(self, pid, w, h):
        # audioMasterSizeWindow pode ser chamado pela thread de áudio do VST.
        # Nunca manipular QWidget diretamente fora da thread gráfica.
        bridge = getattr(self, "_resize_bridge", None)
        if self.use_qt and bridge is not None:
            bridge.resize_requested.emit(int(pid), int(w), int(h))

    def _apply_resize(self, pid, w, h):
        win = self.windows.get(pid)
        if win is not None and self.use_qt:
            fit_window(win, int(w), int(h))

    def _open_editor(self, pid):
        ent = self.entries[pid]
        if not ent["has_editor"] or ent["plugin"] is None:
            raise RuntimeError("Este plugin não tem janela de edição.")
        if ent["kind"] == "VST3":
            self.event(ev="editor_opened", id=pid)
            ent["plugin"].show_editor()                       # bloqueia só ESTE processo, até fechar a janela
            self.event(ev="editor_closed", id=pid, state=self._state_of(ent))
            return
        pl = ent["plugin"]
        if pid in self.windows:
            self.windows[pid].raise_()
            return
        if not self.use_qt:                                    # modo de teste sem janela
            pl.open_editor(0)
            ent["test_editor"] = True
            self.event(ev="editor_opened", id=pid)
            return
        from PySide6.QtWidgets import QWidget

        host = self

        class Win(QWidget):
            def closeEvent(self, ev):
                try:
                    with host.proc_lock:
                        pl.close_editor()
                finally:
                    host.windows.pop(pid, None)
                    host.event(ev="editor_closed", id=pid, state=host._state_of(ent))
                ev.accept()
        w = Win()
        w.setWindowTitle(f"{ent['name']} — MGA Encoder")
        with self.proc_lock:
            size = pl.editor_rect() or (640, 400)
            fit_window(w, *size)
            w.show()
            self.windows[pid] = w
            got = pl.open_editor(int(w.winId()))
        if got:                                              # alguns plugins só informam o tamanho depois de abrir
            fit_window(w, *got)
        self.event(ev="editor_opened", id=pid)

    # ---------------------------------------------------------------- comandos (thread principal)
    def handle(self, cmd):
        name, rid = cmd.get("cmd"), cmd.get("rid", 0)
        try:
            if name == "load":
                pid, e = self._load(cmd)
                self.reply(rid, ok=True, id=pid, name=e["name"], kind=e["kind"], has_editor=e["has_editor"],
                           state=self._state_of(e))
            elif name == "config":
                with self.proc_lock:
                    self.order = [i for i in cmd.get("order", []) if i in self.entries]
                    for k, v in cmd.get("enabled", {}).items():
                        if int(k) in self.entries:
                            self.entries[int(k)]["enabled"] = bool(v)
                self.reply(rid, ok=True)
            elif name == "remove":
                pid = cmd["id"]
                with self.proc_lock:
                    e = self.entries.pop(pid, None)
                    if pid in self.order:
                        self.order.remove(pid)
                    if e and e["plugin"] is not None:
                        win = self.windows.pop(pid, None)
                        if win is not None:
                            win.hide()
                            win.deleteLater()
                        try:
                            if e["kind"] == "VST2":
                                e["plugin"].close()
                        except Exception:
                            pass
                self.reply(rid, ok=True)
            elif name == "editor":
                self.reply(rid, ok=True)
                self._open_editor(cmd["id"])
            elif name == "states":
                with self.proc_lock:
                    states = {str(i): self._state_of(e) for i, e in self.entries.items()}
                self.reply(rid, ok=True, states=states)
            elif name == "ping":
                self.reply(rid, ok=True)
            elif name == "shutdown":
                self.reply(rid, ok=True)
                self.stop.set()
        except Exception as ex:
            self.reply(rid, ok=False, error=f"{ex}")

    def idle_editors(self):
        # idle() também chama a API nativa do plugin; serializa com process()/close().
        with self.proc_lock:
            for pid in list(self.windows):
                e = self.entries.get(pid)
                if e and e["plugin"] is not None:
                    try:
                        e["plugin"].idle()
                    except Exception:
                        pass
            for e in self.entries.values():
                if e.get("test_editor"):
                    try:
                        e["plugin"].idle()
                    except Exception:
                        pass

    # ---------------------------------------------------------------- laço principal
    def run(self):
        threading.Thread(target=self.reader, daemon=True).start()
        threading.Thread(target=self.audio_loop, daemon=True).start()
        if self.use_qt:
            from PySide6.QtCore import QObject, QTimer, Qt, Signal
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance() or QApplication([])
            app.setQuitOnLastWindowClosed(False)

            class _ResizeBridge(QObject):
                resize_requested = Signal(int, int, int)

            self._resize_bridge = _ResizeBridge()
            self._resize_bridge.resize_requested.connect(self._apply_resize, Qt.QueuedConnection)

            def pump():
                while True:
                    try:
                        cmd = self.cmd_q.get_nowait()
                    except queue.Empty:
                        break
                    self.handle(cmd)
                self.idle_editors()
                if self.stop.is_set():
                    app.quit()
            t = QTimer()
            t.timeout.connect(pump)
            t.start(15)
            app.exec()
        else:
            while not self.stop.is_set():
                try:
                    self.handle(self.cmd_q.get(timeout=0.02))
                except queue.Empty:
                    pass
                self.idle_editors()
        self.stop.set()
        os._exit(0)


def run_host(port, token):
    use_qt = os.environ.get("MGA_HOST_NOGUI") != "1"
    sock = socket.create_connection(("127.0.0.1", int(port)), timeout=15)
    sock.settimeout(None)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.sendall(token.encode() + b"\n")
    _Host(sock, use_qt).run()


if __name__ == "__main__":
    if "--plugin-host" in sys.argv:
        i = sys.argv.index("--plugin-host")
        run_host(sys.argv[i + 1], sys.argv[i + 2])
