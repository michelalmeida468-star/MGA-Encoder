"""Vigia do MGA Encoder: um processo minúsculo que reinicia o programa se ele cair ou travar.

O programa principal, ao abrir, inicia este vigia (o mesmo executável com --guardian). O vigia só usa a
biblioteca padrão (não carrega Qt, numpy nem scipy) e fica esperando o programa terminar:

  * saída normal (Sair / fechar de verdade): o programa grava saida_normal.flag e o vigia também encerra;
  * qualquer outro fim (aborto, falha, "Encerrar tarefa", falta de memória...): reinicia o programa,
    que retoma as transmissões sozinho (resume_on_launch). Registra o código de saída em vigia.log;
  * interface sem responder por mais de 2 minutos (sem batimento): encerra o processo e reinicia.

Se o programa cair várias vezes seguidas, a espera entre tentativas aumenta (3 s, 10 s, 30 s, 1 min, 2 min,
5 min), mas o vigia nunca desiste."""
import os
import subprocess
import sys
import time
from pathlib import Path

POLL_S = 2.0                 # de quanto em quanto tempo confere o programa
HANG_AFTER_S = 120.0         # sem batimento da interface por este tempo = travado
STARTUP_GRACE_S = 240.0      # tempo extra para a primeira abertura (computadores lentos)
SUSPEND_GAP_S = 30.0         # pausa maior que isso entre conferências = computador dormiu; ignora o relógio
RESTART_DELAYS = (3, 10, 30, 60, 120, 300)
RESTART_WINDOW_S = 600       # quedas dentro desta janela contam para aumentar a espera
MEMORY_LOG_EVERY_S = 60.0
LOG_MAX_BYTES = 256 * 1024
GUARDIAN_ALIVE_S = 15.0      # o vigia "bate" no arquivo vigia.pid; mais velho que isso = não está rodando


class Files:
    def __init__(self, data_dir):
        d = Path(data_dir)
        self.clean = d / "saida_normal.flag"
        self.heartbeat = d / "batimento.txt"
        self.app_pid = d / "app.pid"
        self.guardian_pid = d / "vigia.pid"
        self.log = d / "vigia.log"


# ------------------------------------------------------------------ lado do programa principal
def register_app(data_dir, pid=None):
    """Chamado pelo programa ao abrir: anota o PID e apaga a marca de saída normal anterior."""
    f = Files(data_dir)
    try:
        f.clean.unlink()
    except OSError:
        pass
    _write(f.app_pid, str(pid or os.getpid()))
    beat(data_dir)


def beat(data_dir):
    """Batimento da interface (chamado pelo temporizador da janela principal)."""
    _write(Files(data_dir).heartbeat, repr(time.time()))


def mark_clean_exit(data_dir, pid=None):
    """Chamado quando o programa vai fechar de propósito: o vigia não deve reiniciá-lo."""
    _write(Files(data_dir).clean, str(pid or os.getpid()))


def guardian_running(data_dir, now=None):
    try:
        age = (now if now is not None else time.time()) - Files(data_dir).guardian_pid.stat().st_mtime
    except OSError:
        return False
    return age < GUARDIAN_ALIVE_S


def guardian_command(app_pid=None):
    args = [a for a in sys.argv[1:] if not a.startswith("--restarted")]
    base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(sys.argv[0])]
    return base + ["--guardian", str(app_pid or os.getpid()), "--"] + args


def start_guardian(data_dir, system=None):
    """Inicia o vigia, se ainda não houver um rodando. Devolve True se iniciou."""
    if guardian_running(data_dir):
        return False
    try:
        (system or SystemApi()).spawn(guardian_command())
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ utilidades
def _write(path, text):
    try:
        Path(path).write_text(text, encoding="utf-8")
    except OSError:
        pass


def _read_int(path):
    try:
        return int(Path(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _mtime(path):
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


class SystemApi:
    """Chamadas ao sistema operacional (Windows de verdade; POSIX só para testes e desenvolvimento)."""

    def __init__(self):
        self._win = sys.platform == "win32"
        if self._win:
            import ctypes
            from ctypes import wintypes
            self._ct, self._wt = ctypes, wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            self._k = k

    # --- esperar o fim de um processo
    def wait(self, pid, timeout):
        """(morreu, código). Espera até `timeout` segundos."""
        if self._win:
            ct, wt, k = self._ct, self._wt, self._k
            handle = k.OpenProcess(0x00100000 | 0x1000, False, pid)      # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            if not handle:
                return True, None                                        # já não existe
            try:
                if k.WaitForSingleObject(handle, int(timeout * 1000)) == 0:
                    code = wt.DWORD()
                    k.GetExitCodeProcess(handle, ct.byref(code))
                    return True, int(code.value)
                return False, None
            finally:
                k.CloseHandle(handle)
        end = time.time() + timeout
        while time.time() < end:
            if not self.alive(pid):
                return True, None
            time.sleep(min(0.1, max(0.0, end - time.time())))
        return (not self.alive(pid)), None

    def alive(self, pid):
        if self._win:
            return not self.wait(pid, 0)[0]
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        try:                                                              # processo zumbi = já terminou
            with open(f"/proc/{pid}/stat", "rb") as fh:
                return fh.read().rsplit(b")", 1)[1].split()[0] != b"Z"
        except OSError:
            return True

    def kill(self, pid):
        if self._win:
            handle = self._k.OpenProcess(0x0001, False, pid)              # PROCESS_TERMINATE
            if handle:
                try:
                    self._k.TerminateProcess(handle, 1)
                finally:
                    self._k.CloseHandle(handle)
            return
        try:
            os.kill(pid, 9)
        except OSError:
            pass

    def spawn(self, cmd):
        kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                  "close_fds": True}
        if self._win:
            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW: sobrevive ao processo que o criou
            kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
        else:
            kwargs["start_new_session"] = True
        return subprocess.Popen(cmd, **kwargs).pid

    def memory(self, pid):
        """(memória do programa em MB, livre no sistema em MB, total em MB) ou None."""
        try:
            if self._win:
                ct, wt = self._ct, self._wt

                class Status(ct.Structure):
                    _fields_ = [("length", wt.DWORD), ("load", wt.DWORD), ("total", ct.c_ulonglong),
                                ("avail", ct.c_ulonglong), ("totalpage", ct.c_ulonglong),
                                ("availpage", ct.c_ulonglong), ("totalvirt", ct.c_ulonglong),
                                ("availvirt", ct.c_ulonglong), ("availext", ct.c_ulonglong)]

                class Counters(ct.Structure):
                    _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD), ("peak_ws", ct.c_size_t),
                                ("ws", ct.c_size_t), ("peak_paged", ct.c_size_t), ("paged", ct.c_size_t),
                                ("peak_nonpaged", ct.c_size_t), ("nonpaged", ct.c_size_t),
                                ("pagefile", ct.c_size_t), ("peak_pagefile", ct.c_size_t)]
                status = Status()
                status.length = ct.sizeof(Status)
                ct.WinDLL("kernel32").GlobalMemoryStatusEx(ct.byref(status))
                handle = self._k.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED | VM_READ
                ws = 0
                if handle:
                    try:
                        c = Counters()
                        c.cb = ct.sizeof(Counters)
                        ct.WinDLL("psapi").GetProcessMemoryInfo(wt.HANDLE(handle), ct.byref(c), c.cb)
                        ws = c.ws
                    finally:
                        self._k.CloseHandle(handle)
                return ws / 1e6, status.avail / 1e6, status.total / 1e6
            info = dict(line.split(":")[0:2] for line in open("/proc/meminfo").read().splitlines())
            kb = lambda key: int(info[key].split()[0]) / 1024.0
            ws = 0.0
            try:
                ws = int(open(f"/proc/{pid}/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
            except OSError:
                pass
            return ws, kb("MemAvailable"), kb("MemTotal")
        except Exception:
            return None


# ------------------------------------------------------------------ o vigia
class Guardian:
    def __init__(self, data_dir, pid, args=(), system=None, clock=time.time, sleep=time.sleep, relaunch=None):
        self.files = Files(data_dir)
        self.pid = int(pid)
        self.args = [a for a in args if not a.startswith("--restarted")]
        self.system = system or SystemApi()
        self.clock, self.sleep = clock, sleep
        self._relaunch = relaunch or self._default_relaunch
        self.restarts = []                 # instantes das reinicializações recentes
        self.started_at = clock()
        self._last_tick = clock()
        self._ignore_hang_until = 0.0
        self._last_mem_log = 0.0
        self._hang_kill = False

    # ----- registro
    def log(self, text):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.clock()))} {text}\n"
        try:
            path = self.files.log
            if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
                keep = path.read_bytes()[-LOG_MAX_BYTES // 2:]
                path.write_bytes(keep[keep.find(b"\n") + 1:])
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass

    def _default_relaunch(self, code):
        base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(sys.argv[0])]
        return base + self.args + [f"--restarted={code}"]

    # ----- laço principal
    def run(self):
        self.log(f"Vigia iniciado (programa PID {self.pid}).")
        while True:
            _write(self.files.guardian_pid, str(os.getpid()))
            dead, code = self.system.wait(self.pid, POLL_S)
            if not dead:
                self._while_alive()
                continue
            if self._on_exit(code) == "stop":
                self.log("Vigia encerrado.")
                _write(self.files.guardian_pid, "0")
                try:
                    self.files.guardian_pid.unlink()
                except OSError:
                    pass
                return

    def _while_alive(self):
        now = self.clock()
        if now - self._last_tick > SUSPEND_GAP_S:                  # computador dormiu: dá tempo ao batimento voltar
            self._ignore_hang_until = now + 60.0
        self._last_tick = now
        if now - self._last_mem_log >= MEMORY_LOG_EVERY_S:
            self._last_mem_log = now
            mem = self.system.memory(self.pid)
            if mem:
                self.log(f"memória: programa {mem[0]:.0f} MB, livre {mem[1]:.0f} de {mem[2]:.0f} MB")
        if now < self._ignore_hang_until:
            return
        beat = _mtime(self.files.heartbeat)
        if beat is None or beat < self.started_at:
            stale = now - self.started_at > STARTUP_GRACE_S         # ainda abrindo
        else:
            stale = now - beat > HANG_AFTER_S
        if stale:
            self.log(f"Interface sem responder há mais de {int(HANG_AFTER_S)} s: encerrando o processo para reiniciar.")
            self._hang_kill = True
            self.system.kill(self.pid)

    def _clean_exit(self):
        marked = _read_int(self.files.clean)
        if marked is not None and marked == self.pid:
            try:
                self.files.clean.unlink()
            except OSError:
                pass
            return True
        return False

    def _other_instance(self):
        other = _read_int(self.files.app_pid)
        if other and other != self.pid and self.system.alive(other):
            return other
        return None

    def _next_delay(self):
        now = self.clock()
        self.restarts = [t for t in self.restarts if now - t < RESTART_WINDOW_S]
        delay = RESTART_DELAYS[min(len(self.restarts), len(RESTART_DELAYS) - 1)]
        self.restarts.append(now)
        return delay

    def _on_exit(self, code):
        hung, self._hang_kill = self._hang_kill, False
        if self._clean_exit():
            self.log(f"Programa fechado normalmente (código {code}).")
            return "stop"
        other = self._other_instance()
        if other:                                                    # outra cópia já foi aberta: passa a vigiá-la
            self.log(f"Programa PID {self.pid} terminou; passando a vigiar a cópia PID {other}.")
            self._track(other)
            return "continue"
        if code == 0 and not hung:
            self.log("Programa terminou com código 0 sem marca de saída normal: não será reiniciado.")
            return "stop"
        shown = "desconhecido" if code is None else f"{code} (0x{code & 0xFFFFFFFF:08X})"
        mem = self.system.memory(self.pid)
        mem_txt = f"; memória livre {mem[1]:.0f} de {mem[2]:.0f} MB" if mem else ""
        reason = "interface travada" if hung else "encerramento inesperado"
        delay = self._next_delay()
        self.log(f"{reason.capitalize()} (código {shown}{mem_txt}). Reiniciando em {delay} s.")
        self.sleep(delay)
        other = self._other_instance()
        if other:
            self._track(other)
            return "continue"
        try:
            new_pid = self._relaunch("travado" if hung else ("desconhecido" if code is None else code))
        except Exception as exc:
            self.log(f"Não foi possível reiniciar o programa: {exc}. Nova tentativa em seguida.")
            return "continue"                                        # o pid antigo continua "morto": tenta de novo
        if isinstance(new_pid, (list, tuple)):                       # _relaunch padrão devolve a linha de comando
            new_pid = self.system.spawn(new_pid)
        self.log(f"Programa reiniciado (novo PID {new_pid}).")
        self._track(new_pid)
        return "continue"

    def _track(self, pid):
        self.pid = int(pid)
        self.started_at = self.clock()
        self._ignore_hang_until = 0.0


def run_guardian_from_argv(argv):
    """Ponto de entrada: main.py --guardian <pid> -- <argumentos originais do programa>."""
    from settings import data_dir
    i = argv.index("--guardian")
    pid = int(argv[i + 1])
    rest = argv[argv.index("--", i) + 1:] if "--" in argv[i:] else []
    Guardian(data_dir(), pid, rest).run()
