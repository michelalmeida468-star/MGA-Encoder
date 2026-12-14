"""Leitura de plugins VST2 (.dll) via ctypes — roda dentro do processo auxiliar de plugins.

Implementa o suficiente do padrão VST 2.4 para efeitos de áudio: carregar, processar, salvar/restaurar estado e
abrir a janela do plugin. Só carrega DLLs do mesmo tipo do programa (64 bits).
"""
import base64
import ctypes
import json
import os
import struct
import sys
import time
from ctypes import CFUNCTYPE, POINTER, Structure, c_char, c_float, c_int16, c_int32, c_ssize_t, c_void_p

import numpy as np

# ---- códigos do padrão VST 2.4 (conferidos em cabeçalhos de referência)
effOpen, effClose, effSetProgram, effGetProgram = 0, 1, 2, 3
effSetSampleRate, effSetBlockSize, effMainsChanged = 10, 11, 12
effEditGetRect, effEditOpen, effEditClose, effEditIdle = 13, 14, 15, 19
effGetChunk, effSetChunk = 23, 24
effGetEffectName, effGetVendorString, effGetProductString = 45, 47, 48
effStartProcess, effStopProcess = 71, 72
FLAG_HAS_EDITOR, FLAG_CAN_REPLACING, FLAG_PROGRAM_CHUNKS, FLAG_IS_SYNTH = 1, 1 << 4, 1 << 5, 1 << 8
K_EFFECT_MAGIC = 0x56737450          # 'VstP'

audioMasterAutomate, audioMasterVersion, audioMasterCurrentId, audioMasterIdle, audioMasterGetTime = 0, 1, 2, 3, 7
audioMasterUpdateDisplay = 42
audioMasterNeedIdle, audioMasterSizeWindow, audioMasterGetSampleRate, audioMasterGetBlockSize = 14, 15, 16, 17
audioMasterGetVendorString, audioMasterGetProductString, audioMasterGetVendorVersion = 32, 33, 34
audioMasterCanDo, audioMasterGetLanguage = 37, 38

MASTER_T = CFUNCTYPE(c_ssize_t, c_void_p, c_int32, c_int32, c_ssize_t, c_void_p, c_float)
DISPATCH_T = CFUNCTYPE(c_ssize_t, c_void_p, c_int32, c_int32, c_ssize_t, c_void_p, c_float)
PROCESS_T = CFUNCTYPE(None, c_void_p, POINTER(POINTER(c_float)), POINTER(POINTER(c_float)), c_int32)
SETPARAM_T = CFUNCTYPE(None, c_void_p, c_int32, c_float)
GETPARAM_T = CFUNCTYPE(c_float, c_void_p, c_int32)


class AEffect(Structure):
    _fields_ = [("magic", c_int32), ("dispatcher", DISPATCH_T), ("process", PROCESS_T),
                ("setParameter", SETPARAM_T), ("getParameter", GETPARAM_T),
                ("numPrograms", c_int32), ("numParams", c_int32), ("numInputs", c_int32), ("numOutputs", c_int32),
                ("flags", c_int32), ("resvd1", c_ssize_t), ("resvd2", c_ssize_t),
                ("initialDelay", c_int32), ("realQualities", c_int32), ("offQualities", c_int32), ("ioRatio", c_float),
                ("object", c_void_p), ("user", c_void_p), ("uniqueID", c_int32), ("version", c_int32),
                ("processReplacing", PROCESS_T), ("processDoubleReplacing", c_void_p), ("future", c_char * 56)]


class ERect(Structure):
    _fields_ = [("top", c_int16), ("left", c_int16), ("bottom", c_int16), ("right", c_int16)]


class VstTimeInfo(Structure):
    _fields_ = [("samplePos", ctypes.c_double), ("sampleRate", ctypes.c_double), ("nanoSeconds", ctypes.c_double),
                ("ppqPos", ctypes.c_double), ("tempo", ctypes.c_double), ("barStartPos", ctypes.c_double),
                ("cycleStartPos", ctypes.c_double), ("cycleEndPos", ctypes.c_double),
                ("timeSigNumerator", c_int32), ("timeSigDenominator", c_int32), ("smpteOffset", c_int32),
                ("smpteFrameRate", c_int32), ("samplesToNextClock", c_int32), ("flags", c_int32)]


def pe_machine(path):
    """'x64', 'x86' ou None (não é um executável do Windows). Evita o erro enigmático ao abrir DLL de 32 bits."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head[:2] != b"MZ":
                return None
            f.seek(struct.unpack_from("<I", head, 60)[0])
            sig = f.read(6)
            if sig[:4] != b"PE\0\0":
                return None
            m = struct.unpack("<H", sig[4:6])[0]
            return {0x8664: "x64", 0x14C: "x86", 0xAA64: "arm64"}.get(m, f"0x{m:x}")
    except OSError:
        return None


def pe_exports(path):
    """Nomes exportados por uma DLL do Windows, lendo só a tabela de exportações (rápido, mesmo em DLL de 100 MB).
    Devolve None se o arquivo não for um executável do Windows."""
    try:
        with open(path, "rb") as f:
            dos = f.read(64)
            if dos[:2] != b"MZ":
                return None
            f.seek(struct.unpack_from("<I", dos, 60)[0])
            hdr = f.read(24)
            if hdr[:4] != b"PE\0\0":
                return None
            _machine, nsec, _ts, _ptr, _nsyms, optsize, _chars = struct.unpack_from("<HHIIIHH", hdr, 4)
            opt = f.read(optsize)
            magic = struct.unpack_from("<H", opt, 0)[0]
            dd = 96 if magic == 0x10B else 112                    # PE32 ou PE32+
            exp_rva, _exp_size = struct.unpack_from("<II", opt, dd)
            sections = []
            for _ in range(nsec):
                sec = f.read(40)
                _n, vsize, vaddr, rawsize, rawptr = struct.unpack_from("<8sIIII", sec, 0)
                sections.append((vaddr, max(vsize, rawsize), rawptr))

            def to_off(rva):
                for va, size, ptr in sections:
                    if va <= rva < va + size:
                        return rva - va + ptr
                return None
            if exp_rva == 0:
                return set()
            off = to_off(exp_rva)
            if off is None:
                return set()
            f.seek(off)
            ed = f.read(40)
            n_names, names_rva = struct.unpack_from("<I", ed, 24)[0], struct.unpack_from("<I", ed, 32)[0]
            f.seek(to_off(names_rva))
            ptrs = struct.unpack(f"<{n_names}I", f.read(4 * n_names))
            out = set()
            for rva in ptrs:
                o = to_off(rva)
                if o is None:
                    continue
                f.seek(o)
                name = b""
                while len(name) < 128:
                    ch = f.read(1)
                    if not ch or ch == b"\0":
                        break
                    name += ch
                out.add(name.decode("latin-1"))
            return out
    except (OSError, struct.error, TypeError):
        return None


def is_vst2_candidate(path):
    """True se a DLL exporta o ponto de entrada de um plugin VST2 (VSTPluginMain ou o antigo 'main')."""
    exp = pe_exports(path)
    if exp is None:                                  # não é PE (ex.: testes no Linux): procura o nome no arquivo
        try:
            with open(path, "rb") as f:
                return b"VSTPluginMain" in f.read(64 * 1024 * 1024)
        except OSError:
            return False
    return "VSTPluginMain" in exp or "main" in exp


looks_like_vst2 = is_vst2_candidate                 # nome antigo, mantido por compatibilidade


class Vst2Plugin:
    def __init__(self, path, sr=48000, block=4096, on_resize=None, on_state_changed=None):
        self.path, self.sr, self.block, self.on_resize = path, float(sr), int(block), on_resize
        self.on_state_changed = on_state_changed
        self._last_state_notify = 0.0
        self.editor_open = False
        if sys.platform == "win32":
            mach = pe_machine(path)
            mine = "x64" if struct.calcsize("P") == 8 else "x86"
            if mach and mach != mine:
                raise RuntimeError(f"Este plugin é de {'32' if mach == 'x86' else mach} bits e o MGA Encoder é de "
                                   f"{'64' if mine == 'x64' else '32'} bits. Use a versão de 64 bits do plugin.")
            try:
                os.add_dll_directory(os.path.dirname(os.path.abspath(path)))
            except Exception:
                pass
        try:
            self.lib = ctypes.CDLL(path)
        except OSError as e:
            raise RuntimeError(f"Não foi possível carregar a DLL: {e}") from e
        entry = None
        for sym in ("VSTPluginMain", "main"):
            try:
                entry = getattr(self.lib, sym)
                break
            except AttributeError:
                continue
        if entry is None:
            raise RuntimeError("Esta DLL não é um plugin VST2: ela não exporta VSTPluginMain nem main. "
                               "(Se for o Stereo Tool, use o arquivo vst_stereo_tool_*.dll da pasta VST do download.)")
        entry.restype = POINTER(AEffect)
        entry.argtypes = [MASTER_T]
        self._timeinfo = VstTimeInfo()
        self._sample_pos = 0
        self._master_cb = MASTER_T(self._master)            # precisa ficar referenciado enquanto o plugin existir
        self.p = entry(self._master_cb)
        if not self.p or self.p.contents.magic != K_EFFECT_MAGIC:
            raise RuntimeError("A DLL não devolveu um efeito VST válido.")
        self.eff = self.p.contents
        self.ptr = ctypes.cast(self.p, c_void_p)
        self.flags = self.eff.flags
        if self.flags & FLAG_IS_SYNTH:
            raise RuntimeError("Este plugin é um instrumento. Escolha um plugin de efeito.")
        self.n_in, self.n_out = self.eff.numInputs, self.eff.numOutputs
        if self.n_out < 1:
            raise RuntimeError("Este plugin não tem saída de áudio.")
        self._disp(effOpen)
        self._disp(effSetSampleRate, opt=self.sr)
        self._disp(effSetBlockSize, value=self.block)
        self._disp(effMainsChanged, value=1)
        self._disp(effStartProcess)
        self.name = self._str(effGetEffectName) or os.path.splitext(os.path.basename(path))[0]
        self.vendor = self._str(effGetVendorString)
        self.has_editor = bool(self.flags & FLAG_HAS_EDITOR)
        n = max(self.n_in, 1), max(self.n_out, 2)
        self._in = [np.zeros(self.block, np.float32) for _ in range(n[0])]
        self._out = [np.zeros(self.block, np.float32) for _ in range(n[1])]
        fp = POINTER(c_float)
        self._in_ptrs = (fp * len(self._in))(*[a.ctypes.data_as(fp) for a in self._in])
        self._out_ptrs = (fp * len(self._out))(*[a.ctypes.data_as(fp) for a in self._out])
        self._fn = self.eff.processReplacing if (self.flags & FLAG_CAN_REPLACING) else None
        if self._fn is None and not self.eff.process:
            raise RuntimeError("Plugin sem função de processamento.")

    # ------------------------------------------------------------------ chamadas ao plugin
    def _disp(self, op, index=0, value=0, ptr=None, opt=0.0):
        return self.eff.dispatcher(self.ptr, op, index, value, ptr, opt)

    def _str(self, op):
        buf = ctypes.create_string_buffer(256)
        try:
            self._disp(op, ptr=ctypes.addressof(buf))
        except Exception:
            return ""
        return buf.value.decode("latin-1", "replace").strip()

    def _master(self, eff, op, index, value, ptr, opt):
        """Chamadas que o plugin faz ao programa (host)."""
        try:
            if op == audioMasterAutomate or op == audioMasterUpdateDisplay:
                # O plugin sinaliza alterações de parâmetros/preset ao host. O host
                # agenda a captura do estado fora desta callback nativa.
                now = time.monotonic()
                if self.on_state_changed and now - self._last_state_notify >= 0.10:
                    self._last_state_notify = now
                    self.on_state_changed()
                return 0
            if op == audioMasterVersion:
                return 2400
            if op in (audioMasterCurrentId, audioMasterIdle, audioMasterNeedIdle):
                return 0
            if op == audioMasterGetTime:
                ti = self._timeinfo
                ti.samplePos, ti.sampleRate, ti.tempo = float(self._sample_pos), self.sr, 120.0
                ti.ppqPos = self._sample_pos / self.sr * 2.0
                ti.timeSigNumerator, ti.timeSigDenominator = 4, 4
                ti.flags = 2 | (1 << 9) | (1 << 10)          # tocando | ppq válido | tempo válido
                return ctypes.addressof(ti)
            if op == audioMasterSizeWindow:
                if self.on_resize:
                    self.on_resize(int(index), int(value))
                return 1
            if op == audioMasterGetSampleRate:
                return int(self.sr)
            if op == audioMasterGetBlockSize:
                return self.block
            if op in (audioMasterGetVendorString, audioMasterGetProductString) and ptr:
                text = b"MGA" if op == audioMasterGetVendorString else b"MGA Encoder"
                ctypes.memmove(ptr, text + b"\0", len(text) + 1)
                return 1
            if op == audioMasterGetVendorVersion:
                return 1000
            if op == audioMasterCanDo and ptr:
                return 1 if ctypes.string_at(ptr) in (b"sizeWindow", b"supplyIdle", b"sendVstTimeInfo") else 0
            if op == audioMasterGetLanguage:
                return 1
        except Exception:
            pass
        return 0

    # ------------------------------------------------------------------ áudio
    def process(self, x):
        """x: (frames, 2) float32 -> (frames, 2) float32."""
        n = x.shape[0]
        out = np.empty((n, 2), np.float32)
        for s in range(0, n, self.block):
            seg = x[s:s + self.block]
            m = seg.shape[0]
            if len(self._in) == 1:
                self._in[0][:m] = seg.mean(axis=1)
            else:
                self._in[0][:m], self._in[1][:m] = seg[:, 0], seg[:, 1]
                for extra in self._in[2:]:
                    extra[:m] = 0.0
            for o in self._out:
                o[:m] = 0.0
            (self._fn or self.eff.process)(self.ptr, self._in_ptrs, self._out_ptrs, m)
            self._sample_pos += m
            left = self._out[0][:m]
            right = self._out[1][:m] if self.n_out >= 2 else left
            out[s:s + m, 0], out[s:s + m, 1] = left, right
        np.nan_to_num(out, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
        return out

    # ------------------------------------------------------------------ estado
    def get_state(self) -> str:
        # Salva também o programa/preset selecionado. Alguns VST2 (incluindo o
        # MGA Processador) expõem os parâmetros individualmente, sem chunks.
        d = {"v": 1}
        if self.eff.numPrograms > 0:
            try:
                d["program"] = int(self._disp(effGetProgram))
            except Exception:
                pass
        if self.flags & FLAG_PROGRAM_CHUNKS:
            p = c_void_p()
            size = self._disp(effGetChunk, index=0, ptr=ctypes.addressof(p))
            if size > 0 and p.value:
                d["chunk"] = base64.b64encode(ctypes.string_at(p.value, size)).decode()
        if "chunk" not in d:
            d["params"] = [float(self.eff.getParameter(self.ptr, i)) for i in range(self.eff.numParams)]
        return base64.b64encode(json.dumps(d).encode()).decode()

    def set_state(self, b64):
        try:
            d = json.loads(base64.b64decode(b64))
            program = d.get("program")
            if isinstance(program, int) and self.eff.numPrograms > 0 and 0 <= program < self.eff.numPrograms:
                self._disp(effSetProgram, value=program)
            if "chunk" in d:
                data = base64.b64decode(d["chunk"])
                buf = ctypes.create_string_buffer(data, len(data))
                self._disp(effSetChunk, index=0, value=len(data), ptr=ctypes.addressof(buf))
            elif "params" in d:
                for i, v in enumerate(d["params"][:self.eff.numParams]):
                    self.eff.setParameter(self.ptr, i, float(v))
        except Exception:
            pass

    # ------------------------------------------------------------------ janela do plugin
    def editor_rect(self):
        r = c_void_p()
        self._disp(effEditGetRect, ptr=ctypes.addressof(r))
        if not r.value:
            return None
        rect = ERect.from_address(r.value)
        w, h = rect.right - rect.left, rect.bottom - rect.top
        return (w, h) if w > 0 and h > 0 else None

    def open_editor(self, hwnd):
        self._disp(effEditOpen, ptr=hwnd)
        self.editor_open = True
        return self.editor_rect()

    def idle(self):
        if self.editor_open:
            self._disp(effEditIdle)

    def close_editor(self):
        if self.editor_open:
            self.editor_open = False
            self._disp(effEditClose)

    def close(self):
        try:
            self.close_editor()
            self._disp(effStopProcess)
            self._disp(effMainsChanged, value=0)
            self._disp(effClose)
        except Exception:
            pass
