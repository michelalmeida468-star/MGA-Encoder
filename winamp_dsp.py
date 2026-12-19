"""Hospeda plugins DSP do Winamp (dsp_*.dll) — EXPERIMENTAL.

Só funciona com DLLs do mesmo tipo do programa (64 bits). A maioria dos plugins antigos do Winamp é de
32 bits e não pode ser carregada. Um plugin com defeito pode fechar o programa.
"""
import ctypes
import os
import struct
import sys
import threading
from ctypes import CFUNCTYPE, POINTER, Structure, c_char_p, c_int, c_short, c_void_p

import numpy as np

CHUNK = 576          # tamanho de bloco usado pelo próprio Winamp


class Module(Structure):
    pass


_CONFIG = CFUNCTYPE(None, POINTER(Module))
_INIT = CFUNCTYPE(c_int, POINTER(Module))
_MODIFY = CFUNCTYPE(c_int, POINTER(Module), POINTER(c_short), c_int, c_int, c_int, c_int)
_QUIT = CFUNCTYPE(None, POINTER(Module))
Module._fields_ = [("description", c_char_p), ("hwndParent", c_void_p), ("hDllInstance", c_void_p),
                   ("Config", _CONFIG), ("Init", _INIT), ("ModifySamples", _MODIFY), ("Quit", _QUIT),
                   ("userData", c_void_p)]


class Header(Structure):
    _fields_ = [("version", c_int), ("description", c_char_p),
                ("getModule", CFUNCTYPE(POINTER(Module), c_int)), ("key", c_void_p)]


def _is_32bit_python() -> bool:
    return struct.calcsize("P") * 8 == 32


def list_modules(path):
    """Devolve (lib, header, [descrições]) de uma DLL de DSP do Winamp."""
    if sys.platform == "win32":
        try:
            os.add_dll_directory(os.path.dirname(os.path.abspath(path)))
        except Exception:
            pass
    try:
        lib = ctypes.CDLL(path)
    except OSError as e:
        bits = "32 bits" if not _is_32bit_python() else "64 bits"
        raise RuntimeError(f"Não foi possível carregar a DLL (este programa é de {'64' if bits == '32 bits' else '32'} "
                           f"bits; plugins de {bits} não funcionam aqui): {e}") from e
    try:
        getter = lib.winampDSPGetHeader2
    except AttributeError:
        raise RuntimeError("Esta DLL não é um plugin DSP do Winamp (winampDSPGetHeader2 não encontrado).") from None
    getter.restype = POINTER(Header)
    hdr = getter()
    if not hdr:
        raise RuntimeError("O plugin não devolveu o cabeçalho DSP.")
    names, i = [], 0
    while True:
        m = hdr.contents.getModule(i)
        if not m:
            break
        names.append((m.contents.description or b"").decode("latin-1", "replace"))
        i += 1
        if i > 32:
            break
    return lib, hdr, names


class WinampPlugin:
    def __init__(self, path, index=0):
        self.path, self.index = path, index
        self.lib, self.hdr, self.names = list_modules(path)
        if index >= len(self.names):
            raise RuntimeError("Módulo do plugin não encontrado.")
        self.mod = self.hdr.contents.getModule(index)
        self.name = self.names[index] or os.path.basename(path)
        self.mod.contents.hwndParent = None
        if self.mod.contents.Init(self.mod) != 0:
            raise RuntimeError("O plugin recusou iniciar (Init retornou erro).")
        self.faulted = False

    def process(self, x, sr):
        out = np.array(x, dtype=np.float32, copy=True)
        n = out.shape[0]
        for i in range(0, n, CHUNK):
            # Arredonda (e não trunca) e usa a mesma escala na ida e na volta: sem erro de ganho nem distorção extra
            seg = np.ascontiguousarray(np.rint(np.clip(out[i:i + CHUNK], -1.0, 1.0) * 32767.0), dtype="<i2")
            ptr = seg.ctypes.data_as(POINTER(c_short))
            self.mod.contents.ModifySamples(self.mod, ptr, seg.shape[0], 16, 2, int(sr))
            out[i:i + CHUNK] = seg.astype(np.float32) / 32767.0
        return out

    def configure(self):
        self.mod.contents.Config(self.mod)

    def close(self):
        try:
            self.mod.contents.Quit(self.mod)
        except Exception:
            pass


class WinampChain:
    def __init__(self):
        self.items = []     # dicts: path, index, name, enabled, plugin, error
        self.master = True
        self._lock = threading.RLock()

    def add(self, path, index=0, enabled=True):
        plugin = WinampPlugin(path, index)
        with self._lock:
            self.items.append(dict(path=path, index=index, name=plugin.name, enabled=enabled,
                                   plugin=plugin, error=None))

    def add_failed(self, entry, error):
        with self._lock:
            self.items.append(dict(path=entry.get("path", "?"), index=entry.get("index", 0),
                                   name=os.path.basename(entry.get("path", "?")),
                                   enabled=entry.get("enabled", True), plugin=None, error=error))

    def remove(self, i):
        with self._lock:
            if 0 <= i < len(self.items):
                it = self.items.pop(i)
                if it["plugin"]:
                    it["plugin"].close()

    def set_enabled(self, i, on):
        with self._lock:
            if 0 <= i < len(self.items):
                self.items[i]["enabled"] = on

    def move(self, i, d):
        with self._lock:
            j = i + d
            if 0 <= i < len(self.items) and 0 <= j < len(self.items):
                self.items[i], self.items[j] = self.items[j], self.items[i]
                return j
        return i

    def active(self):
        return self.master and any(it["enabled"] and it["plugin"] and not it["plugin"].faulted
                                   for it in self.items)

    def process(self, x, sr):
        with self._lock:
            for it in self.items:
                p = it["plugin"]
                if it["enabled"] and p and not p.faulted:
                    try:
                        x = p.process(x, sr)
                    except Exception:
                        p.faulted = True
        return x

    def configure(self, i):
        it = self.items[i]
        if it["plugin"] is None:
            raise RuntimeError(it["error"] or "Plugin não carregado.")
        it["plugin"].configure()

    def to_config(self):
        return [{"path": it["path"], "index": it["index"], "enabled": it["enabled"]} for it in self.items]

    def close(self):
        with self._lock:                      # evita fechar um plugin enquanto o áudio ainda o está usando
            for it in self.items:
                if it["plugin"]:
                    it["plugin"].faulted = True
                    it["plugin"].close()
