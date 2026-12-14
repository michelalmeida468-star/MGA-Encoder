"""Processamento DSP nativo do MGA Encoder.

Cadeia: ganho de entrada -> AGC com gate de ruído -> crossover complementar de 5 bandas
-> compressão por banda com acoplamento -> plugins VST/Winamp -> ganho de saída
-> limitador lookahead de segurança.

Implementação original baseada em técnicas gerais de processamento dinâmico. Não
reproduz código, nomes ou parâmetros proprietários de processadores comerciais.
"""
import collections
import math
import threading
import time

import numpy as np

try:
    from pedalboard import LowpassFilter, HighpassFilter, Pedalboard, PeakFilter, Compressor
except Exception:
    LowpassFilter = HighpassFilter = Pedalboard = PeakFilter = Compressor = None


class StageProfiler:
    """Estatísticas de tempo por etapa; amostras limitadas para controlar RAM."""
    def __init__(self, max_samples=2048):
        self._lock = threading.Lock()
        self._max_samples = int(max_samples)
        self._samples = collections.defaultdict(
            lambda: collections.deque(maxlen=self._max_samples)
        )
        self._counts = collections.Counter()
        self._totals_ns = collections.Counter()
        self._max_ns = collections.Counter()

    def record_ns(self, stage, elapsed_ns):
        value = max(0, int(elapsed_ns))
        with self._lock:
            self._samples[stage].append(value)
            self._counts[stage] += 1
            self._totals_ns[stage] += value
            self._max_ns[stage] = max(self._max_ns[stage], value)

    def snapshot(self):
        with self._lock:
            result = {}
            for stage, samples in self._samples.items():
                values = sorted(samples)
                count = self._counts[stage]
                def percentile(p):
                    if not values:
                        return 0.0
                    index = min(len(values) - 1, int((len(values) - 1) * p))
                    return values[index] / 1_000_000.0
                result[stage] = {
                    "count": count,
                    "sample_count": len(values),
                    "sample_window": self._max_samples,
                    "total_ms": round(self._totals_ns[stage] / 1_000_000.0, 3),
                    "mean_ms": round(self._totals_ns[stage] / max(count, 1) / 1_000_000.0, 4),
                    "p50_ms": round(percentile(0.50), 4),
                    "p95_ms": round(percentile(0.95), 4),
                    "p99_ms": round(percentile(0.99), 4),
                    "max_ms": round(self._max_ns[stage] / 1_000_000.0, 4),
                }
            return result


NEUTRO = "Neutro (sem processamento)"

# Parâmetros de cada perfil: AGC, dinâmica por banda e correção tonal muito leve.
# Thresholds e tempos são pontos de partida conservadores, não presets copiados.
PRESETS = {
    NEUTRO: ("Sem AGC ou compressão multibanda; mantém apenas o limitador final de segurança.",
             dict(enabled=False, ceiling=-1.0, release=180.0)),
    "MGA | Transparente": (
        "Controle discreto: preserva a dinâmica musical, corrige apenas excessos e mantém picos sob controle.",
        dict(enabled=True, agc_target=-20.0, agc_ratio=1.45, agc_max=6.0, agc_min=-5.0,
             agc_attack=450.0, agc_release=2200.0, gate=-58.0, hpf=25.0,
             thresholds=(-25.0, -25.0, -25.0, -26.0, -27.0), ratios=(1.35, 1.35, 1.3, 1.25, 1.2),
             max_reduction=3.0, attacks=(45, 40, 35, 30, 25), releases=(420, 380, 340, 300, 260),
             band_gains=(0.0, 0.0, 0.0, 0.0, 0.0), coupling=0.18, ceiling=-1.2, release=180.0)),
    "MGA | Equilíbrio": (
        "Perfil geral para programação musical: AGC lento, cinco bandas moderadas e equilíbrio tonal natural.",
        dict(enabled=True, agc_target=-19.0, agc_ratio=1.8, agc_max=9.0, agc_min=-7.0,
             agc_attack=300.0, agc_release=1800.0, gate=-56.0, hpf=28.0,
             thresholds=(-25.0, -25.0, -24.0, -25.0, -26.0), ratios=(1.7, 1.65, 1.6, 1.55, 1.45),
             max_reduction=4.5, attacks=(35, 30, 25, 22, 18), releases=(360, 330, 300, 270, 240),
             band_gains=(0.2, 0.2, 0.0, 0.25, 0.15), coupling=0.22, ceiling=-1.2, release=150.0)),
    "MGA | Presença": (
        "Maior densidade e presença para música popular. Compressão mais firme, sem perseguir volume a qualquer custo.",
        dict(enabled=True, agc_target=-18.5, agc_ratio=2.0, agc_max=10.0, agc_min=-8.0,
             agc_attack=240.0, agc_release=1500.0, gate=-55.0, hpf=30.0,
             thresholds=(-26.0, -25.0, -24.0, -24.0, -25.0), ratios=(2.0, 1.9, 1.85, 1.75, 1.6),
             max_reduction=6.0, attacks=(28, 25, 22, 18, 15), releases=(300, 280, 260, 230, 210),
             band_gains=(0.25, 0.1, 0.0, 0.35, 0.2), coupling=0.28, ceiling=-1.0, release=130.0)),
    "MGA | Voz e Jornalismo": (
        "Para locução: AGC mais atento, graves desnecessários controlados e compressão multibanda para inteligibilidade estável.",
        dict(enabled=True, agc_target=-18.0, agc_ratio=2.1, agc_max=12.0, agc_min=-9.0,
             agc_attack=160.0, agc_release=1100.0, gate=-54.0, hpf=65.0,
             thresholds=(-29.0, -26.0, -24.0, -24.0, -25.0), ratios=(2.2, 1.9, 1.8, 1.75, 1.6),
             max_reduction=6.0, attacks=(18, 20, 18, 14, 12), releases=(260, 280, 250, 220, 200),
             band_gains=(0.0, -0.2, 0.15, 0.4, -0.1), coupling=0.30,
             eq=((120.0, -1.0, 0.8), (2800.0, 1.0, 0.9), (4800.0, 0.4, 0.8)),
             deesser=True, deess_threshold=-28.0, deess_ratio=2.8, ceiling=-1.2, release=140.0)),
    "MGA | Rock Aberto": (
        "Rock e pop-rock com dinâmica aberta, graves firmes e agudos suaves. Recuperação lenta para preservar impacto e reduzir fadiga.",
        dict(enabled=True, agc_target=-20.0, agc_ratio=1.65, agc_max=7.0, agc_min=-6.0,
             agc_attack=420.0, agc_release=2300.0, gate=-58.0, hpf=28.0,
             thresholds=(-24.0, -25.0, -25.0, -26.0, -27.0), ratios=(1.55, 1.5, 1.45, 1.4, 1.3),
             max_reduction=3.8, attacks=(45, 40, 35, 32, 28), releases=(520, 480, 440, 400, 360),
             band_gains=(0.25, 0.1, 0.0, 0.15, -0.1), coupling=0.38, ceiling=-1.3, release=190.0)),
    "MGA | Rock Denso": (
        "Rock e pop-rock de maior densidade, com ataque controlado e recuperação médio-rápida. Mais presença sem esmagar transientes.",
        dict(enabled=True, agc_target=-19.0, agc_ratio=1.9, agc_max=8.0, agc_min=-7.0,
             agc_attack=280.0, agc_release=1650.0, gate=-56.0, hpf=30.0,
             thresholds=(-25.0, -25.0, -24.0, -24.0, -25.0), ratios=(1.9, 1.8, 1.75, 1.7, 1.55),
             max_reduction=5.2, attacks=(30, 28, 24, 20, 18), releases=(300, 280, 260, 240, 220),
             band_gains=(0.2, 0.1, 0.0, 0.25, 0.0), coupling=0.32, ceiling=-1.1, release=150.0)),
    "MGA | Pop Contemporâneo": (
        "Pop e programação variada com equilíbrio tonal, voz à frente e densidade moderada para transições consistentes entre faixas.",
        dict(enabled=True, agc_target=-19.0, agc_ratio=1.85, agc_max=8.0, agc_min=-7.0,
             agc_attack=300.0, agc_release=1750.0, gate=-56.0, hpf=28.0,
             thresholds=(-25.0, -25.0, -24.5, -24.0, -25.5), ratios=(1.75, 1.7, 1.65, 1.6, 1.45),
             max_reduction=4.8, attacks=(34, 30, 26, 23, 20), releases=(360, 330, 300, 280, 250),
             band_gains=(0.15, 0.05, 0.0, 0.25, 0.05), coupling=0.30, ceiling=-1.2, release=160.0)),
    "MGA | Urbano e Graves": (
        "R&B, hip-hop, arrocha e música eletrônica com controle reforçado da região grave, preservando articulação e evitando bombeamento.",
        dict(enabled=True, agc_target=-19.0, agc_ratio=1.85, agc_max=8.0, agc_min=-7.0,
             agc_attack=330.0, agc_release=1900.0, gate=-56.0, hpf=27.0,
             thresholds=(-27.0, -25.0, -24.0, -24.5, -26.0), ratios=(2.0, 1.75, 1.6, 1.55, 1.4),
             max_reduction=5.0, attacks=(38, 32, 26, 24, 22), releases=(420, 360, 320, 290, 270),
             band_gains=(0.1, 0.0, 0.0, 0.2, 0.0), coupling=0.34, ceiling=-1.2, release=170.0)),
    "MGA | Suave e Acústico": (
        "MPB, sertanejo acústico, jazz leve e baladas. Compressão baixa, recuperação lenta e agudos discretos para audição prolongada.",
        dict(enabled=True, agc_target=-21.0, agc_ratio=1.45, agc_max=5.0, agc_min=-5.0,
             agc_attack=500.0, agc_release=2600.0, gate=-59.0, hpf=25.0,
             thresholds=(-24.0, -25.0, -25.0, -26.0, -28.0), ratios=(1.35, 1.35, 1.3, 1.25, 1.2),
             max_reduction=2.8, attacks=(55, 50, 45, 40, 35), releases=(600, 560, 520, 480, 440),
             band_gains=(0.0, 0.0, 0.0, 0.0, -0.2), coupling=0.42, ceiling=-1.5, release=220.0)),
    "MGA | Notícias Dinâmico": (
        "Notícias, entrevistas e fala ao vivo com recuperação ágil, controle de proximidade e ruído sem gate agressivo.",
        dict(enabled=True, agc_target=-19.0, agc_ratio=2.0, agc_max=10.0, agc_min=-8.0,
             agc_attack=190.0, agc_release=1450.0, gate=-57.0, hpf=70.0,
             thresholds=(-28.0, -26.0, -24.5, -24.0, -26.0), ratios=(2.0, 1.85, 1.75, 1.65, 1.45),
             max_reduction=5.5, attacks=(22, 22, 20, 18, 16), releases=(330, 320, 290, 260, 240),
             band_gains=(0.0, -0.1, 0.1, 0.3, -0.15), coupling=0.38,
             eq=((110.0, -1.2, 0.8), (2600.0, 1.1, 0.9), (5200.0, 0.2, 0.8)),
             deesser=True, deess_threshold=-29.0, deess_ratio=2.6, ceiling=-1.3, release=160.0)),
    "MGA | Esportes e Ao Vivo": (
        "Esportes, locução enérgica e programas ao vivo. Controle rápido de variações, mas com gate mais baixo para não elevar ruído de ambiente.",
        dict(enabled=True, agc_target=-19.0, agc_ratio=2.0, agc_max=9.0, agc_min=-8.0,
             agc_attack=170.0, agc_release=1700.0, gate=-61.0, hpf=45.0,
             thresholds=(-27.0, -26.0, -25.0, -24.5, -26.0), ratios=(2.0, 1.9, 1.8, 1.7, 1.5),
             max_reduction=5.5, attacks=(20, 22, 20, 18, 16), releases=(390, 360, 330, 300, 280),
             band_gains=(0.0, 0.0, 0.1, 0.25, -0.1), coupling=0.42, ceiling=-1.3, release=170.0)),

    "MGA | Entrevistas e Voz Natural": (
        "Entrevistas, podcast e locução natural. Equalização corretiva suave e de-esser moderado, sem gate agressivo.",
        dict(enabled=True, agc_target=-20.0, agc_ratio=1.7, agc_max=7.0, agc_min=-7.0,
             agc_attack=260.0, agc_release=1800.0, gate=-62.0, hpf=55.0,
             thresholds=(-28.0, -27.0, -26.0, -26.0, -28.0), ratios=(1.7, 1.6, 1.55, 1.5, 1.35),
             max_reduction=4.0, attacks=(28, 28, 25, 22, 20), releases=(420, 400, 360, 330, 300),
             band_gains=(0.0, 0.0, 0.2, 0.25, -0.1), coupling=0.25,
             eq=((120.0, -1.0, 0.8), (3000.0, 0.8, 0.9), (5000.0, 0.2, 0.8)),
             deesser=True, deess_threshold=-30.0, deess_ratio=2.5, ceiling=-1.5, release=180.0)),
    "MGA | Música Dinâmica": (
        "Programação musical com preservação de transientes, baixa redução média e controle final de picos.",
        dict(enabled=True, agc_target=-21.0, agc_ratio=1.4, agc_max=5.0, agc_min=-5.0,
             agc_attack=520.0, agc_release=2600.0, gate=-60.0, hpf=25.0,
             thresholds=(-23.0, -24.0, -24.0, -25.0, -27.0), ratios=(1.3, 1.35, 1.35, 1.3, 1.2),
             max_reduction=2.5, attacks=(60, 55, 50, 45, 40), releases=(620, 580, 540, 500, 460),
             band_gains=(0.0, 0.0, 0.0, 0.0, 0.0), coupling=0.20,
             eq=((90.0, 0.0, 0.8), (1000.0, 0.0, 0.9), (8000.0, -0.2, 0.8)),
             ceiling=-1.5, release=220.0)),
    "MGA | Audição em Ambientes Ruidosos": (
        "Perfil de inteligibilidade para caixas pequenas e ambientes ruidosos; presença moderada, sem exagero de loudness.",
        dict(enabled=True, agc_target=-18.5, agc_ratio=2.0, agc_max=9.0, agc_min=-8.0,
             agc_attack=220.0, agc_release=1400.0, gate=-58.0, hpf=45.0,
             thresholds=(-27.0, -26.0, -25.0, -24.0, -25.0), ratios=(1.9, 1.8, 1.75, 1.7, 1.5),
             max_reduction=5.0, attacks=(24, 24, 22, 20, 18), releases=(340, 320, 300, 280, 250),
             band_gains=(0.0, 0.1, 0.2, 0.45, 0.0), coupling=0.30,
             eq=((140.0, -1.0, 0.8), (2500.0, 1.0, 0.9), (4500.0, 0.5, 0.8),),
             ceiling=-1.2, release=150.0)),

    "MGA | Rádio Popular": (
        "Som consistente para programação popular e sequências musicais variadas; densidade moderada, graves firmes e voz clara.",
        dict(enabled=True, agc_target=-18.8, agc_ratio=1.95, agc_max=9.0, agc_min=-7.5,
             agc_attack=260.0, agc_release=1650.0, gate=-57.0, hpf=30.0,
             thresholds=(-25.5, -25.0, -24.5, -24.0, -25.0), ratios=(1.85, 1.8, 1.75, 1.7, 1.5),
             max_reduction=5.0, attacks=(30, 28, 24, 21, 18), releases=(350, 330, 300, 270, 240),
             band_gains=(0.15, 0.05, 0.0, 0.25, 0.05), coupling=0.30, ceiling=-1.2, release=160.0)),
    "MGA | Arrocha e Seresta": (
        "Para arrocha, brega e seresta: controle cuidadoso dos graves, médios estáveis e presença vocal sem excesso de brilho.",
        dict(enabled=True, agc_target=-19.2, agc_ratio=1.8, agc_max=8.0, agc_min=-7.0,
             agc_attack=340.0, agc_release=2050.0, gate=-58.0, hpf=28.0,
             thresholds=(-26.0, -25.0, -24.5, -25.0, -26.0), ratios=(1.8, 1.7, 1.65, 1.6, 1.4),
             max_reduction=4.5, attacks=(38, 34, 30, 27, 23), releases=(440, 410, 370, 340, 300),
             band_gains=(0.0, 0.1, 0.0, 0.2, -0.1), coupling=0.34, ceiling=-1.3, release=180.0)),
    "MGA | Dance e Eletrônica": (
        "Mais controle de transientes e energia sustentada para dance e eletrônica; limitador conservador para evitar aspereza.",
        dict(enabled=True, agc_target=-18.5, agc_ratio=2.05, agc_max=9.0, agc_min=-8.0,
             agc_attack=210.0, agc_release=1500.0, gate=-58.0, hpf=27.0,
             thresholds=(-27.0, -26.0, -25.0, -24.5, -25.0), ratios=(2.0, 1.9, 1.85, 1.75, 1.55),
             max_reduction=5.5, attacks=(24, 22, 20, 18, 16), releases=(320, 300, 280, 250, 220),
             band_gains=(0.1, 0.0, 0.0, 0.2, 0.0), coupling=0.28, ceiling=-1.2, release=145.0)),
    "MGA | Clássicos e Flashback": (
        "Preserva a dinâmica e o timbre de gravações antigas, suaviza variações entre faixas e evita excesso de agudos.",
        dict(enabled=True, agc_target=-20.5, agc_ratio=1.55, agc_max=7.0, agc_min=-6.0,
             agc_attack=430.0, agc_release=2400.0, gate=-60.0, hpf=28.0,
             thresholds=(-24.0, -25.0, -25.0, -26.0, -27.0), ratios=(1.5, 1.45, 1.4, 1.35, 1.25),
             max_reduction=3.5, attacks=(48, 44, 40, 36, 32), releases=(540, 500, 460, 420, 380),
             band_gains=(0.0, 0.0, 0.0, 0.0, -0.2), coupling=0.40, ceiling=-1.5, release=210.0)),
    "MGA | Festival e Alta Energia": (
        "Perfil enérgico para blocos musicais intensos; maior densidade com recuperação controlada e redução máxima limitada.",
        dict(enabled=True, agc_target=-18.0, agc_ratio=2.15, agc_max=10.0, agc_min=-8.0,
             agc_attack=190.0, agc_release=1450.0, gate=-56.0, hpf=30.0,
             thresholds=(-26.5, -25.5, -24.5, -24.0, -24.5), ratios=(2.1, 2.0, 1.9, 1.8, 1.6),
             max_reduction=6.0, attacks=(22, 21, 19, 17, 15), releases=(300, 280, 260, 235, 210),
             band_gains=(0.1, 0.0, 0.0, 0.25, 0.0), coupling=0.32, ceiling=-1.2, release=140.0)),
    "MGA | Fala e Podcast Suave": (
        "Para podcasts e conversas longas: nivelamento suave, gate baixo e recuperação lenta para preservar naturalidade.",
        dict(enabled=True, agc_target=-20.5, agc_ratio=1.55, agc_max=7.0, agc_min=-7.0,
             agc_attack=320.0, agc_release=2200.0, gate=-64.0, hpf=58.0,
             thresholds=(-29.0, -28.0, -27.0, -27.0, -29.0), ratios=(1.55, 1.5, 1.45, 1.4, 1.3),
             max_reduction=3.5, attacks=(34, 32, 30, 27, 24), releases=(500, 470, 430, 390, 350),
             band_gains=(0.0, -0.1, 0.0, 0.15, -0.1), coupling=0.24,
             deesser=True, deess_threshold=-31.0, deess_ratio=2.2, ceiling=-1.5, release=190.0)),

}

PRESETS.update({
    "MGA | Valvulado Suave": (
        "Coloração harmônica discreta, corpo moderado e suavidade. Preserva a dinâmica e evita saturação evidente.",
        dict(PRESETS["MGA | Suave e Acústico"][1], tube_drive=1.45, tube_mix=0.16, tube_asymmetry=0.025)),
    "MGA | Valvulado para Locução": (
        "Coloração harmônica mais presente para voz: densidade e corpo sem exagerar nos graves nem endurecer as sibilâncias.",
        dict(PRESETS["MGA | Voz e Jornalismo"][1], tube_drive=1.75, tube_mix=0.23, tube_asymmetry=0.045)),
    "MGA | Valvulado de Estúdio": (
        "Enriquecimento harmônico moderado, com transparência e definição para música, voz e produção de estúdio.",
        dict(PRESETS["MGA | Transparente"][1], tube_drive=1.60, tube_mix=0.20, tube_asymmetry=0.035)),
})

_CROSSOVERS = (120.0, 500.0, 2200.0, 6500.0)


def _db(x):
    return 20.0 * math.log10(max(float(x), 1e-9))


def _lin(db):
    return 10.0 ** (float(db) / 20.0)


class _Crossover:
    """Divisão complementar de banda com filtros nativos otimizados."""
    def __init__(self, fc, sr):
        if Pedalboard is None:
            raise RuntimeError("A biblioteca pedalboard é necessária para o crossover multibanda.")
        # Um passa-baixa e um passa-alta complementares por divisão.
        # Não encadear filtros iguais aqui: isso altera a fase e pode criar
        # cancelamento profundo exatamente na frequência de cruzamento.
        self.low = Pedalboard([LowpassFilter(float(fc))])
        self.high = Pedalboard([HighpassFilter(float(fc))])
        self.sr = float(sr)

    def split(self, x):
        # pedalboard recebe canais x amostras e mantém o estado entre blocos.
        a = np.ascontiguousarray(x.T, dtype=np.float32)
        # O buffer retornado pelo Pedalboard já é proprietário e permanece vivo
        # através da view transposta. Evitamos duas cópias por divisão sem alterar
        # qualquer amostra; a próxima divisão volta a receber uma matriz contígua
        # em canais x frames por meio de x.T.
        lo = self.low(a, self.sr, reset=False).T
        hi = self.high(a, self.sr, reset=False).T
        return lo, hi


class _TubeStage:
    """Coloração harmônica suave inspirada na saturação de circuitos valvulados.

    Não simula uma válvula física específica. Usa uma curva não linear suave,
    assimetria controlada e mistura paralela para acrescentar harmônicos sem
    substituir a dinâmica principal do MGA.
    """
    def __init__(self, drive=1.5, mix=0.2, asymmetry=0.03):
        self.drive = max(1.0, min(3.0, float(drive)))
        self.mix = max(0.0, min(0.5, float(mix)))
        self.asymmetry = max(0.0, min(0.12, float(asymmetry)))

    def process(self, block):
        x = np.asarray(block, dtype=np.float32)
        if x.ndim != 2 or x.shape[0] == 0 or self.mix <= 0.0:
            return x
        driven = np.tanh(x * np.float32(self.drive)).astype(np.float32) / np.float32(self.drive)
        if self.asymmetry:
            even = np.square(driven, dtype=np.float32)
            even -= np.mean(even, axis=0, keepdims=True)
            driven = driven + even * np.float32(self.asymmetry)
        return (x * np.float32(1.0 - self.mix) + driven * np.float32(self.mix)).astype(np.float32, copy=False)


class _Dynamics:
    def __init__(self, cfg, sr):
        self.cfg, self.sr = cfg, sr
        self.tube = (_TubeStage(cfg.get('tube_drive', 1.5), cfg.get('tube_mix', 0.0), cfg.get('tube_asymmetry', 0.03)) if cfg.get('tube_mix', 0.0) else None)
        self.agc_gain = 1.0
        self.last_gain_reduction_db = 0.0
        self.band_gain = np.ones(5, dtype=np.float64)
        self.subsonic = Pedalboard([HighpassFilter(float(cfg.get("hpf", 28.0))),
                                    HighpassFilter(float(cfg.get("hpf", 28.0)))])
        # EQ de perfil + EQ do operador em série. O EQ personalizado não apaga
        # correções suaves definidas pelo preset. Bandas com ganho zero são omitidas.
        eq = tuple(cfg.get("eq", ())) + tuple(cfg.get("user_eq", ()))
        active_eq = [(f, g, q) for f, g, q in eq if abs(float(g)) >= 0.01]
        self.eq_enabled = bool(active_eq)
        self.eq = Pedalboard([PeakFilter(cutoff_frequency_hz=float(f), gain_db=float(g), q=float(q))
                              for f, g, q in active_eq])
        # De-esser dedicado: isola a faixa de sibilância, comprime-a e recompõe
        # somente a diferença. Não atua como simples corte fixo de agudos.
        self.deess_enabled = bool(cfg.get("deesser", False))
        if self.deess_enabled:
            self.deess_band = Pedalboard([HighpassFilter(float(cfg.get("deess_low", 5200.0))),
                                          LowpassFilter(float(cfg.get("deess_high", 10500.0)))])
            self.deess_comp = Pedalboard([Compressor(threshold_db=float(cfg.get("deess_threshold", -27.0)),
                                                     ratio=float(cfg.get("deess_ratio", 3.0)),
                                                     attack_ms=float(cfg.get("deess_attack", 2.0)),
                                                     release_ms=float(cfg.get("deess_release", 85.0)))])
        else:
            self.deess_band = self.deess_comp = None
        self.cross = [_Crossover(fc, sr) for fc in _CROSSOVERS]
        self.agc_env = 0.0

    @staticmethod
    def _smooth(current, target, dt, attack_ms, release_ms):
        ms = attack_ms if target < current else release_ms
        coeff = 1.0 - math.exp(-dt / max(ms / 1000.0, 0.001))
        return current + coeff * (target - current)

    def _apply_deesser(self, x, sr):
        if not self.deess_enabled or x.size == 0:
            return x
        source = np.ascontiguousarray(x.T)
        sibilance = self.deess_band(source, float(sr), reset=False)
        controlled = self.deess_comp(sibilance, float(sr), reset=False)
        # Recompõe a banda original menos a redução dinâmica detectada.
        return (x.T - (sibilance - controlled)).T.astype(np.float32, copy=False)

    def process(self, x, sr):
        if x.shape[0] == 0:
            return x
        if self.tube is not None:
            x = self.tube.process(x)
        enabled = bool(self.cfg.get("enabled"))
        dt = x.shape[0] / float(sr)
        if enabled:
            x = self.subsonic(np.ascontiguousarray(x.T), float(sr), reset=False).T.copy()
        if self.eq_enabled:
            x = self.eq(np.ascontiguousarray(x.T), float(sr), reset=False).T.copy()
        # O perfil neutro pode usar EQ/de-esser do operador sem ligar AGC ou multibanda.
        if not enabled:
            return self._apply_deesser(x, sr)
        # AGC estéreo vinculado: detecta RMS conjunto para não deslocar a imagem estéreo.
        rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
        level = _db(rms)
        gate = self.cfg["gate"]
        if level < gate:
            agc_target = self.agc_gain  # congelamento: não levanta ruído em pausas
        else:
            target_level = self.cfg["agc_target"]
            ratio = self.cfg["agc_ratio"]
            desired_db = (target_level + (level-target_level)/ratio) - level
            desired_db = min(self.cfg["agc_max"], max(self.cfg["agc_min"], desired_db))
            agc_target = _lin(desired_db)
        self.agc_gain = self._smooth(self.agc_gain, agc_target, dt,
                                     self.cfg["agc_attack"], self.cfg["agc_release"])
        x = (x * np.float32(self.agc_gain)).astype(np.float32, copy=False)

        # Quatro divisões complementares produzem cinco bandas recombináveis.
        bands, remainder = [], x
        for split in self.cross:
            lo, remainder = split.split(remainder)
            bands.append(lo)
        bands.append(remainder)

        reductions = np.zeros(5, dtype=np.float64)
        for i, band in enumerate(bands):
            brms = float(np.sqrt(np.mean(np.square(band, dtype=np.float64))))
            blevel = _db(brms)
            threshold = self.cfg["thresholds"][i]
            ratio = self.cfg["ratios"][i]
            reduction = max(0.0, (blevel-threshold) * (1.0 - 1.0/ratio))
            reductions[i] = min(self.cfg["max_reduction"], reduction)
        # Acoplamento leve: movimentos correlacionados entre bandas vizinhas evitam timbre instável.
        coupled = reductions.copy()
        amount = float(self.cfg.get("coupling", 0.0))
        for i in range(5):
            neighbors = [reductions[j] for j in (i-1, i+1) if 0 <= j < 5]
            if neighbors:
                coupled[i] = (1.0-amount)*reductions[i] + amount*(sum(neighbors)/len(neighbors))
        out = np.zeros_like(x)
        for i, band in enumerate(bands):
            target_db = -coupled[i] + self.cfg["band_gains"][i]
            target_gain = _lin(target_db)
            self.band_gain[i] = self._smooth(self.band_gain[i], target_gain, dt,
                                             self.cfg["attacks"][i], self.cfg["releases"][i])
            out += band * np.float32(self.band_gain[i])
        agc_reduction = max(0.0, -20.0 * math.log10(max(self.agc_gain, 1e-6)))
        band_reduction = float(np.mean(np.maximum(0.0, -20.0 * np.log10(np.maximum(self.band_gain, 1e-6)))))
        self.last_gain_reduction_db = agc_reduction + band_reduction
        return self._apply_deesser(out, sr)


class LookaheadLimiter:
    """Limitador estéreo lookahead com ataque imediato e recuperação suave."""
    def __init__(self, threshold_db=-1.0, release_ms=150.0, lookahead_ms=5.0, sample_rate=48000):
        self.ceiling = _lin(threshold_db)
        self.release_ms = max(10.0, float(release_ms))
        self.lookahead = max(1, int(round(float(sample_rate) * float(lookahead_ms) / 1000.0)))
        self.sr = float(sample_rate)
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
        coeff = 1.0 - math.exp(-1.0 / (self.sr * self.release_ms / 1000.0))
        gains = np.empty(frames, dtype=np.float32)
        gain = self.gain
        for i, wanted in enumerate(target):
            if wanted < gain:
                gain = float(wanted)
            else:
                gain += coeff * (float(wanted) - gain)
            gains[i] = gain
        out = joined[:frames] * gains[:, None]
        self.delay = joined[frames:].copy()
        self.gain = gain
        return out.astype(np.float32, copy=False)


class Processor:
    """DSP MGA com integração compatível com VST e Winamp existentes."""
    def __init__(self, vst_chain, winamp_chain=None):
        self.vst = vst_chain
        self.winamp = winamp_chain
        self.gain_lin = 1.0
        self.output_gain_lin = 1.0
        self.preset = NEUTRO
        self._lock = threading.RLock()
        self.faulted = False
        self._cfg = PRESETS[NEUTRO][1]
        self._dynamics = None
        self._limiter = LookaheadLimiter(-1.0, 180.0)
        self._eq_override = None
        self._deesser_override = None
        self.last_error = None
        self.bypass = False
        self.last_gain_reduction_db = 0.0
        self.performance_profiler = None

    def _record_stage_time(self, stage, started_ns):
        profiler = self.performance_profiler
        if profiler is not None:
            profiler.record_ns(stage, time.perf_counter_ns() - started_ns)

    def set_bypass(self, enabled):
        """Desvia a cadeia de efeitos, preservando o limitador final de segurança."""
        with self._lock:
            self.bypass = bool(enabled)
            if self.bypass:
                self.last_gain_reduction_db = 0.0

    def set_gain_db(self, db):
        self.gain_lin = _lin(db)

    def set_output_gain_db(self, db):
        self.output_gain_lin = _lin(db)

    def apply_gain(self, blk):
        return blk if self.gain_lin == 1.0 else blk * np.float32(self.gain_lin)

    def set_controls(self, eq=None, deesser=None):
        """Controles do operador, somados às correções próprias do preset."""
        if eq is not None:
            self._eq_override = tuple(tuple(float(v) for v in band) for band in eq)
        if deesser is not None:
            self._deesser_override = bool(deesser)
        self.set_preset(self.preset)

    def set_preset(self, name):
        cfg = dict(PRESETS.get(name, PRESETS[NEUTRO])[1])
        if self._eq_override is not None:
            cfg["user_eq"] = self._eq_override
        if self._deesser_override is not None:
            cfg["deesser"] = self._deesser_override
        user_eq_active = any(abs(float(b[1])) >= 0.01 for b in cfg.get("user_eq", ()))
        dynamics = _Dynamics(cfg, 48000) if (cfg.get("enabled") or user_eq_active or cfg.get("deesser") or cfg.get("tube_mix", 0.0) > 0.0) else None
        limiter = LookaheadLimiter(cfg.get("ceiling", -1.0), cfg.get("release", 180.0), sample_rate=48000)
        with self._lock:
            self.preset, self._cfg, self._dynamics, self._limiter = name, cfg, dynamics, limiter
            self.faulted = False
            self.last_error = None

    def active(self):
        if self.bypass:
            return False
        return (self._dynamics is not None and not self.faulted) or \
               (self.vst is not None and self.vst.active()) or \
               (self.winamp is not None and self.winamp.active())

    def process(self, blk, sr=48000):
        out = np.asarray(blk, dtype=np.float32)
        with self._lock:
            if self.bypass:
                self.last_gain_reduction_db = 0.0
                return out
            dynamics = self._dynamics
            if dynamics is not None and not self.faulted:
                try:
                    stage_started = time.perf_counter_ns()
                    out = dynamics.process(out, sr)
                    self._record_stage_time("dynamics", stage_started)
                    self.last_gain_reduction_db = float(dynamics.last_gain_reduction_db)
                except Exception as exc:
                    self.faulted = True
                    self.last_error = str(exc)
                    self.last_gain_reduction_db = 0.0
            else:
                self.last_gain_reduction_db = 0.0
        if self.vst is not None and self.vst.active():
            out = self.vst.process(out, sr)
        if self.winamp is not None and self.winamp.active():
            out = self.winamp.process(out, sr)
        return np.asarray(out, dtype=np.float32)

    def apply_output_stage(self, blk):
        """Fader pós-DSP seguido do limitador de segurança, antes do encoder."""
        out = blk if self.output_gain_lin == 1.0 else blk * np.float32(self.output_gain_lin)
        return self._limiter.process(out)

    # Compatibilidade com chamadas de versões anteriores.
    def apply_output_gain(self, blk):
        return blk if self.output_gain_lin == 1.0 else blk * np.float32(self.output_gain_lin)

    def apply_limiter(self, blk):
        stage_started = time.perf_counter_ns()
        out = self._limiter.process(blk)
        self._record_stage_time("limiter", stage_started)
        return out
