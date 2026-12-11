"""Executa todos os presets sobre gravações WAV reais fornecidas pelo operador.

Uso:
  python tests/run_dsp_real_recordings.py --input gravacao_voz.wav musica.wav
  python tests/run_dsp_real_recordings.py --input gravacao.wav --output-dir resultados

Requisitos: WAV PCM mono/estéreo, 48 kHz, 8/16/24/32 bits.
Gera um WAV de saída por preset e um JSON com medições objetivas.
A comparação auditiva e o teste de transmissão continuam sendo etapas humanas.
"""
import argparse
import json
import math
import re
import wave
from pathlib import Path

import numpy as np

from dsp import PRESETS, NEUTRO, Processor

SR = 48000
BLOCK = 480
LOOKAHEAD_FRAMES = round(SR * 0.005)


def read_wav(path):
    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.getnframes()
        compression = wav.getcomptype()
        raw = wav.readframes(frames)

    if compression != "NONE":
        raise ValueError(f"{path}: WAV comprimido não suportado ({compression})")
    if rate != SR:
        raise ValueError(f"{path}: frequência {rate} Hz; converta para 48000 Hz sem alterar a duração.")
    if channels not in (1, 2):
        raise ValueError(f"{path}: esperado WAV mono ou estéreo; encontrado {channels} canais.")

    if width == 1:
        audio = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        audio = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        data = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        values = (data[:, 0].astype(np.int32)
                  | (data[:, 1].astype(np.int32) << 8)
                  | (data[:, 2].astype(np.int32) << 16))
        values = np.where(values & 0x800000, values - 0x1000000, values)
        audio = values.astype(np.float32) / 8388608.0
    elif width == 4:
        audio = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"{path}: profundidade PCM de {width * 8} bits não suportada.")

    audio = audio.reshape(-1, channels)
    if channels == 1:
        audio = np.repeat(audio, 2, axis=1)
    if len(audio) < BLOCK:
        raise ValueError(f"{path}: gravação muito curta; mínimo de 10 ms.")
    if not np.isfinite(audio).all():
        raise ValueError(f"{path}: gravação contém amostras inválidas.")
    return audio.astype(np.float32, copy=False), {
        "sample_rate_hz": rate, "channels_original": channels,
        "bits_per_sample": width * 8, "frames": frames,
        "duration_seconds": round(frames / rate, 3),
    }


def db(value):
    return round(20.0 * math.log10(max(float(value), 1e-12)), 4)


def write_wav(path, audio):
    pcm = np.clip(audio, -1.0, 1.0)
    pcm = np.rint(pcm * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        wav.writeframes(pcm.tobytes())


def slug(name):
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_").lower()
    return value or "preset"


def process_recording(preset_name, source):
    processor = Processor(None, None)
    processor.set_preset(preset_name)
    chunks = []
    max_gr = 0.0

    for start in range(0, len(source), BLOCK):
        block = source[start:start + BLOCK]
        if len(block) != BLOCK:
            break
        wet = processor.process(block, SR)
        max_gr = max(max_gr, float(processor.last_gain_reduction_db))
        chunks.append(processor.apply_output_stage(wet).copy())

    if processor.faulted:
        raise RuntimeError(f"Falha DSP em {preset_name}: {processor.last_error}")

    output = np.concatenate(chunks, axis=0)
    aligned_frames = len(output) - LOOKAHEAD_FRAMES
    dry = source[:aligned_frames].astype(np.float64)
    wet = output[LOOKAHEAD_FRAMES:].astype(np.float64)
    delta = wet - dry
    dry_rms = float(np.sqrt(np.mean(dry ** 2)))
    wet_rms = float(np.sqrt(np.mean(wet ** 2)))
    delta_rms = float(np.sqrt(np.mean(delta ** 2)))
    corr = float(np.corrcoef(dry.ravel(), wet.ravel())[0, 1])

    return output, {
        "status": "OK",
        "entrada_rms_dbfs": db(dry_rms),
        "saida_rms_dbfs": db(wet_rms),
        "entrada_pico_dbfs": db(np.max(np.abs(dry))),
        "saida_pico_dbfs": db(np.max(np.abs(wet))),
        "diferenca_rms_db_relativa": db(delta_rms / max(dry_rms, 1e-12)),
        "correlacao": round(corr, 7),
        "amostras_alteradas_pct": round(
            100.0 * np.count_nonzero(np.abs(delta) > 1e-7) / delta.size, 4
        ),
        "reducao_de_ganho_maxima_db": round(max_gr, 4),
        "amostras_finitas": bool(np.isfinite(wet).all()),
        "frames_comparados_alinhados": aligned_frames,
        "latencia_compensada_frames": LOOKAHEAD_FRAMES,
        "latencia_compensada_ms": 5.0,
    }


def main():
    parser = argparse.ArgumentParser(description="Teste dos presets MGA com gravações WAV reais.")
    parser.add_argument("--input", nargs="+", required=True, help="Um ou mais WAVs reais em 48 kHz.")
    parser.add_argument("--output-dir", default="real_audio_results", help="Pasta de saída.")
    args = parser.parse_args()

    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    report = {
        "projeto": "MGA Encoder 4.0",
        "tipo": "gravações reais fornecidas pelo operador; processamento offline",
        "presets_total": len(PRESETS),
        "presets": {},
        "arquivos": {},
    }

    for input_name in args.input:
        source_path = Path(input_name)
        source, metadata = read_wav(source_path)
        file_key = source_path.name
        report["arquivos"][file_key] = {"entrada": metadata, "resultados": {}}

        for preset_name in PRESETS:
            output, metrics = process_recording(preset_name, source)
            output_path = outdir / f"{source_path.stem}__{slug(preset_name)}.wav"
            write_wav(output_path, output)
            metrics["arquivo_saida"] = str(output_path)
            report["arquivos"][file_key]["resultados"][preset_name] = metrics
            report["presets"].setdefault(preset_name, {})[file_key] = metrics

            report_path = outdir / "real_audio_report.json"
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        print(f"Concluído: {source_path.name} — {len(PRESETS)} presets.")

    print(f"Relatório: {outdir / 'real_audio_report.json'}")


if __name__ == "__main__":
    main()
