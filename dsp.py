"""Processamento de áudio: predefinições internas e cadeia de plugins VST2/VST3.

Ordem do sinal: ganho de entrada -> predefinição interna -> plugins VST2/VST3.
O ganho de saída é aplicado pelo motor depois desta cadeia.
"""
import math
import threading

import numpy as np

try:
    from pedalboard import (Compressor, Gain, HighpassFilter, HighShelfFilter,
                            LowpassFilter, LowShelfFilter, NoiseGate, Pedalboard, PeakFilter)
    AVAILABLE = True
except Exception:
    AVAILABLE = False

NEUTRO = "Neutro (sem processamento)"

# Cada etapa: (tipo, parâmetros...). hpf2 = filtro de graves de 12 dB/oitava.
# Ajustados para entrada em torno de -18 dBFS (rms); use o 'ganho de entrada' para chegar a esse nível.
# Valores conservadores: corte de graves inaudíveis, redução de "caixa" (~250-350 Hz),
# presença moderada, compressão de banda larga e limitação de pico na saída.
PRESETS = {
    NEUTRO: ("Sem equalização ou compressão; mantém apenas a proteção de pico de segurança na saída.", []),
    "Só proteção (limiter)": (
        "Sem equalização ou compressão; limitador de pico mais conservador, com teto em -3 dBFS.",
        [("limit", -3.0, 120)]),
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
        "Pré-ajuste de banda larga com graves moderados, presença e controle de picos. Não é processamento FM multibanda.",
        [("hpf2", 35), ("low", 100, 1.5), ("peak", 350, -1.5, 1.0), ("peak", 4000, 1.5, 0.9),
         ("high", 12000, 1.0), ("comp", -24, 3.0, 12, 180), ("gain", 8.0), ("limit", -1.0, 120)]),
}


# --- Predefinições adicionais: combinações próprias de equalização e compressão de banda larga.
# Não são modelos de processadores comerciais nem substituem processamento multibanda profissional.
PRESETS.update({
    "Pop FM — alto e brilhante": (
        "Graves moderados, voz presente e agudos controlados, com compressão em dois estágios.",
        [("hpf2", 35), ("low", 100, 1.5), ("peak", 300, -1.5, 1.0), ("peak", 3500, 2.0, 0.9), ("high", 10000, 2.0),
         ("comp", -28, 2.0, 60, 800), ("comp", -22, 3.0, 12, 180), ("gain", 8.0),
         ("limit", -1.0, 120)]),
    "Urbano / Funk — graves fortes": (
        "Graves controlados e médios limpos. Evita reforço harmônico artificial que pode aumentar a distorção.",
        [("hpf2", 32), ("low", 70, 2.0), ("low", 120, 1.0), ("peak", 250, -2.0, 1.0), ("peak", 3000, 1.5, 0.9),
         ("high", 9000, 1.5), ("comp", -26, 2.0, 50, 500), ("comp", -22, 3.5, 12, 180),
         ("gain", 8.0), ("limit", -1.0, 120)]),
    "Sertanejo / Pagode — voz e calor": (
        "Voz à frente com calor nos médios-graves, violão e instrumentos de corda claros e compressão suave "
        "que não achata a música.",
        [("hpf2", 50), ("low", 150, 1.5), ("peak", 300, -1.5, 1.0), ("peak", 2500, 2.0, 0.9), ("peak", 5000, 1.5, 1.0),
         ("high", 10000, 1.5), ("comp", -24, 2.0, 40, 400), ("comp", -20, 3.0, 10, 160), ("gain", 10.5),
         ("limit", -1.0, 120)]),
    "Rock / Pop-Rock — médios firmes": (
        "Guitarras e bateria com ataque: médios firmes, presença na faixa de 2 a 5 kHz e brilho moderado.",
        [("hpf2", 40), ("low", 90, 1.0), ("peak", 400, -1.5, 1.0), ("peak", 2000, 1.5, 0.8), ("peak", 4500, 1.5, 1.0),
         ("high", 10000, 1.5), ("comp", -26, 2.0, 50, 600), ("comp", -21, 3.0, 12, 180),
         ("gain", 8.0), ("limit", -1.0, 120)]),
    "Gospel / Louvor — amplo e suave": (
        "Som aberto e agradável de ouvir por muito tempo: graves macios, vozes e coros claros, compressão leve.",
        [("hpf2", 40), ("low", 120, 1.5), ("peak", 350, -1.0, 1.0), ("peak", 3000, 1.0, 0.9), ("high", 9000, 2.0),
         ("comp", -22, 2.0, 40, 450), ("gain", 7.0), ("limit", -1.0, 80)]),
    "Notícias / Esportes / Talk — voz forte": (
        "Foco total na locução: corta graves, realça a inteligibilidade, controla o 'S' e mantém o volume da voz "
        "constante mesmo com variação de microfone.",
        [("hpf2", 100), ("gate", -58, 2.0, 5, 150), ("peak", 200, -2.0, 1.0), ("peak", 2800, 3.5, 0.9),
         ("peak", 6500, -2.0, 3.0), ("high", 8000, 1.0), ("comp", -24, 3.0, 50, 500), ("comp", -20, 4.0, 6, 120),
         ("gain", 13.0), ("limit", -1.0, 120)]),
    "Natural e constante (estilo Breakaway)": (
        "Volume mais uniforme com compressão lenta e equalização mínima; não é um AGC de transmissão dedicado.",
        [("hpf2", 30), ("low", 100, 1.0), ("high", 10000, 1.5), ("comp", -30, 1.8, 200, 1200),
         ("comp", -22, 2.2, 30, 250), ("gain", 10.0), ("limit", -1.0, 80)]),
    "Denso e moderno (estilo Stereo Tool)": (
        "Compressão em estágios e equalização moderada, sem geração artificial de harmônicos.",
        [("hpf2", 32), ("low", 90, 1.5), ("peak", 320, -1.5, 1.0), ("peak", 3800, 2.0, 0.9), ("high", 11000, 2.0),
         ("comp", -30, 2.0, 120, 1000), ("comp", -24, 3.0, 30, 250),
         ("comp", -20, 4.0, 10, 180), ("gain", 8.0), ("limit", -1.0, 120)]),
    "Clássico / Jazz / MPB — dinâmica preservada": (
        "Quase não comprime: mantém os contrastes entre trechos fortes e fracos. Só controla variações grandes "
        "e protege contra estouro.",
        [("hpf2", 25), ("peak", 300, -0.8, 0.8), ("high", 12000, 1.0), ("comp", -18, 1.5, 60, 500), ("gain", 2.5),
         ("limit", -1.0, 100)]),
    "AM / Comunitária — foco na voz": (
        "Para rádio AM ou caixas pequenas: corta graves e agudos extremos, realça a voz e comprime forte para "
        "ser ouvida mesmo com ruído ambiente.",
        [("hpf2", 120), ("lpf2", 7500), ("gate", -55, 2.0, 5, 150), ("peak", 250, -2.0, 1.0), ("peak", 2500, 4.0, 0.9),
         ("comp", -26, 3.5, 30, 300), ("comp", -20, 5.0, 5, 100), ("gain", 15.5), ("limit", -1.0, 120)]),
    "Madrugada / Noturno — suave": (
        "Som mais calmo para programação noturna: graves e agudos levemente reduzidos, volume uniforme e baixo.",
        [("hpf2", 40), ("low", 100, -1.0), ("high", 9000, -1.5), ("comp", -24, 3.0, 60, 600), ("gain", 7.5),
         ("limit", -1.5, 100)]),
})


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
        elif k == "lpf2":                                      # corte de agudos (12 dB/oitava): rádio AM/comunitária
            out += [LowpassFilter(st[1]), LowpassFilter(st[1])]
        elif k == "gate":
            out.append(NoiseGate(threshold_db=st[1], ratio=st[2], attack_ms=st[3], release_ms=st[4]))
        elif k == "comp":
            out.append(Compressor(threshold_db=st[1], ratio=st[2], attack_ms=st[3], release_ms=st[4]))
        elif k == "gain":
            out.append(Gain(gain_db=st[1]))
    return out


class LookaheadLimiter:
    """Limitador de pico estéreo com lookahead, ataque imediato e recuperação suave."""

    def __init__(self, threshold_db=-1.0, release_ms=120.0, lookahead_ms=5.0, sample_rate=48000):
        self.ceiling = float(10.0 ** (float(threshold_db) / 20.0))
        self.release_ms = max(10.0, float(release_ms))
        self.lookahead = max(1, int(round(float(sample_rate) * float(lookahead_ms) / 1000.0)))
        self.release_coeff = 1.0 - math.exp(-1.0 / (float(sample_rate) * self.release_ms / 1000.0))
        self.delay = np.zeros((self.lookahead, 2), dtype=np.float32)
        self.gain = 1.0

    def process(self, block):
        x = np.asarray(block, dtype=np.float32)
        if x.ndim != 2 or x.shape[1] != 2 or x.shape[0] == 0:
            return x
        frames = x.shape[0]
        joined = np.concatenate((self.delay, x), axis=0)
        peaks = np.max(np.abs(joined), axis=1)
        windows = np.lib.stride_tricks.sliding_window_view(peaks, self.lookahead + 1)
        future_peak = np.max(windows, axis=1)[:frames]
        target = np.minimum(1.0, self.ceiling / np.maximum(future_peak, 1e-12))

        gains = np.empty(frames, dtype=np.float32)
        gain = self.gain
        for i, wanted in enumerate(target):
            if wanted < gain:                 # ataque: reduz imediatamente, usando a janela de antecipação
                gain = float(wanted)
            else:                             # recuperação: sobe suavemente para evitar bombeamento
                gain += self.release_coeff * (float(wanted) - gain)
            gains[i] = gain

        out = joined[:frames] * gains[:, None]
        self.delay = joined[frames:].copy()
        self.gain = gain
        return out.astype(np.float32, copy=False)


class Processor:
    """Junta ganho de entrada, predefinição interna e plugins VST2/VST3."""

    def __init__(self, vst_chain):
        self.vst = vst_chain
        self.gain_lin = 1.0
        self.output_gain_lin = 1.0
        self.preset = NEUTRO
        self._board = None
        self._lock = threading.Lock()
        self.faulted = False
        self._limiter = LookaheadLimiter(-1.0, 120.0)

    def set_gain_db(self, db):
        self.gain_lin = float(10 ** (float(db) / 20.0))

    def set_output_gain_db(self, db):
        self.output_gain_lin = float(10 ** (float(db) / 20.0))

    def apply_output_gain(self, blk):
        return blk if self.output_gain_lin == 1.0 else blk * np.float32(self.output_gain_lin)

    def apply_limiter(self, blk):
        return self._limiter.process(blk)

    def set_preset(self, name):
        steps = PRESETS.get(name, PRESETS[NEUTRO])[1]
        limit_step = next((st for st in reversed(steps) if st[0] == "limit"), ("limit", -1.0, 120.0))
        audio_steps = [st for st in steps if st[0] != "limit"]
        board = Pedalboard(_build(audio_steps)) if (AVAILABLE and audio_steps) else None
        limiter = LookaheadLimiter(limit_step[1], limit_step[2], sample_rate=48000)
        with self._lock:
            self.preset, self._board, self._limiter, self.faulted = name, board, limiter, False

    def apply_gain(self, blk):
        return blk if self.gain_lin == 1.0 else blk * np.float32(self.gain_lin)

    def active(self):
        return (self._board is not None and not self.faulted) or self.vst.active()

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
        return out
