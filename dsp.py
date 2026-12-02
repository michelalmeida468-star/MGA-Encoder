"""Processamento de áudio: predefinições internas (EQ + compressor + limiter), VST3 e DSP do Winamp.

Ordem do sinal: ganho de entrada -> predefinição interna -> plugins VST3 -> plugins DSP do Winamp.
Tudo pode ser trocado com a transmissão no ar.
"""
import threading

import numpy as np

try:
    from pedalboard import (Clipping, Compressor, Gain, HighpassFilter, HighShelfFilter, LowShelfFilter,
                            NoiseGate, Pedalboard, PeakFilter)
    AVAILABLE = True
except Exception:
    AVAILABLE = False

NEUTRO = "Neutro (sem processamento)"

# Cada etapa: (tipo, parâmetros...). hpf2 = filtro de graves de 12 dB/oitava.
# Ajustados para entrada em torno de -18 dBFS (rms); use o 'ganho de entrada' para chegar a esse nível.
# Valores iniciais convencionais de rádio: corte de graves inaudíveis, redução de "caixa" (~250-350 Hz),
# presença (3-5 kHz), brilho (>9 kHz), compressão suave e limiter para evitar estouro.
PRESETS = {
    NEUTRO: ("Sem nenhum processamento: o áudio sai como entrou.", []),
    "Só proteção (limiter)": (
        "Apenas evita estouro (teto em -1 dB). Bom quando o programa já vem processado.",
        [("limit", -1.0, 100)]),
    "Voz clara (locução)": (
        "Locução mais nítida e presente: corta graves de rumor, reduz o abafado, realça a inteligibilidade, "
        "suaviza o 'S' e deixa o volume da voz constante.",
        [("hpf2", 90), ("gate", -58, 3, 5, 150), ("peak", 250, -2.5, 1.0), ("peak", 3500, 3.0, 0.9),
         ("peak", 6500, -2.0, 3.0), ("high", 9000, 2.0), ("comp", -20, 3.0, 10, 120), ("gain", 6.5),
         ("limit", -1.0, 80)]),
    "Música clara": (
        "Música com graves firmes, médios limpos e brilho no agudo, com compressão suave que preserva a dinâmica.",
        [("hpf2", 28), ("low", 100, 1.5), ("peak", 300, -1.5, 0.8), ("peak", 3000, 1.0, 0.9),
         ("high", 10000, 2.5), ("comp", -18, 2.0, 20, 200), ("gain", 3.0), ("limit", -1.0, 100)]),
    "Locução + música (misto)": (
        "Equilíbrio para programação que alterna fala e música.",
        [("hpf2", 60), ("peak", 250, -1.5, 1.0), ("peak", 3500, 2.0, 0.9), ("high", 9000, 2.0),
         ("comp", -20, 2.5, 10, 150), ("gain", 6.0), ("limit", -1.0, 80)]),
    "Rádio streaming (volume constante)": (
        "Volume alto e uniforme para web rádio, bom em fones e celular; realça levemente graves e agudos.",
        [("hpf2", 30), ("low", 90, 1.5), ("high", 9000, 1.5), ("comp", -22, 3.5, 12, 160), ("gain", 9.0),
         ("limit", -1.0, 60)]),
    "FM (forte e encorpado)": (
        "Som denso e forte, no estilo de rádio FM: graves cheios, presença na voz e compressão firme. "
        "Reduza o ganho de entrada se o medidor passar do vermelho.",
        [("hpf2", 35), ("low", 100, 2.5), ("peak", 350, -2.0, 1.0), ("peak", 4000, 2.0, 0.9),
         ("high", 12000, 2.0), ("comp", -24, 4.0, 6, 120), ("gain", 13.0), ("limit", -0.5, 40)]),
}


def _build(steps):
    out = []
    for st in steps:
        k = st[0]
        if k == "hpf2":
            out += [HighpassFilter(st[1]), HighpassFilter(st[1])]
        elif k == "low":
            out.append(LowShelfFilter(cutoff_frequency_hz=st[1], gain_db=st[2], q=0.7))
        elif k == "high":
            out.append(HighShelfFilter(cutoff_frequency_hz=st[1], gain_db=st[2], q=0.7))
        elif k == "peak":
            out.append(PeakFilter(cutoff_frequency_hz=st[1], gain_db=st[2], q=st[3]))
        elif k == "gate":
            out.append(NoiseGate(threshold_db=st[1], ratio=st[2], attack_ms=st[3], release_ms=st[4]))
        elif k == "comp":
            out.append(Compressor(threshold_db=st[1], ratio=st[2], attack_ms=st[3], release_ms=st[4]))
        elif k == "gain":
            out.append(Gain(gain_db=st[1]))
        elif k == "limit":
            # Limitador previsível (sem ganho extra): compressor rápido 20:1 + corte de segurança no teto.
            # O Limiter da biblioteca é um "maximizador" que soma volume, por isso não é usado.
            out.append(Compressor(threshold_db=st[1] - 1.5, ratio=20.0, attack_ms=1.0, release_ms=st[2]))
            out.append(Clipping(threshold_db=st[1]))
    return out


class Processor:
    """Junta ganho de entrada, predefinição interna, VST3 e DSP do Winamp."""

    def __init__(self, vst_chain, winamp_chain):
        self.vst = vst_chain
        self.winamp = winamp_chain
        self.gain_lin = 1.0
        self.preset = NEUTRO
        self._board = None
        self._lock = threading.Lock()
        self.faulted = False

    def set_gain_db(self, db):
        self.gain_lin = float(10 ** (float(db) / 20.0))

    def set_preset(self, name):
        steps = PRESETS.get(name, PRESETS[NEUTRO])[1]
        board = Pedalboard(_build(steps)) if (AVAILABLE and steps) else None
        with self._lock:
            self.preset, self._board, self.faulted = name, board, False

    def apply_gain(self, blk):
        return blk if self.gain_lin == 1.0 else blk * np.float32(self.gain_lin)

    def active(self):
        return (self._board is not None and not self.faulted) or self.vst.active() or self.winamp.active()

    def process(self, blk, sr):
        """blk: (frames, 2) float32 -> (frames, 2) float32."""
        out = blk
        with self._lock:
            board = self._board
            if board is not None and not self.faulted:
                try:
                    a = np.ascontiguousarray(out.T, dtype=np.float32)
                    out = np.ascontiguousarray(board(a, sr, reset=False).T)
                except Exception:
                    self.faulted = True
        if self.vst.active():
            out = self.vst.process(out, sr)
        if self.winamp.active():
            out = self.winamp.process(out, sr)
        return out
