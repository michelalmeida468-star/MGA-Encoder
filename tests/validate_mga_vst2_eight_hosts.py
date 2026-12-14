"""Teste real de oito hosts VST2 e restauração do estado salvo após reinício."""
import argparse
import base64
import json
import os
import sys
import psutil
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vstchain import VstChain


def _memory_report(pids):
    """Mede RSS e USS dos oito processos VST2 reais; USS evita somar páginas compartilhadas."""
    rows = []
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            info = proc.memory_info()
            try:
                full = proc.memory_full_info()
                private = int(getattr(full, "uss", 0) or getattr(full, "private", 0) or info.rss)
            except (psutil.Error, OSError, AttributeError):
                private = int(info.rss)
            rows.append({
                "pid": int(pid),
                "rss_mb": round(info.rss / 1048576, 2),
                "private_mb": round(private / 1048576, 2),
            })
        except (psutil.Error, OSError):
            continue
    return {
        "process_count": len(rows),
        "rss_sum_mb": round(sum(x["rss_mb"] for x in rows), 2),
        "private_sum_mb": round(sum(x["private_mb"] for x in rows), 2),
        "processes": rows,
    }


def _open_eight(plugin, host):
    VstChain.host_cmd = ([host] if host else [sys.executable, str(ROOT / "main.py")])
    chains = []
    try:
        for index in range(8):
            chain = VstChain()
            chain.log = lambda message, i=index: print(f"[estação {i + 1}] {message}", flush=True)
            chain.add(plugin, enabled=True)
            if not chain.active():
                raise RuntimeError(f"Estação {index + 1}: VST não ficou ativo.")
            chains.append(chain)

        pids = [chain._proc.pid for chain in chains]
        print("MEMORIA_VST2_OITO_HOSTS: " + json.dumps(_memory_report(pids), ensure_ascii=False), flush=True)
        if len(set(pids)) != 8:
            raise RuntimeError(f"Os oito hosts não são processos independentes: {pids}")

        block = np.full((480, 2), 0.1, dtype=np.float32)
        for index, chain in enumerate(chains, start=1):
            output = chain.process(block, 48000)
            if not chain.last_process_ok:
                raise RuntimeError(f"Estação {index}: falha no processamento VST: {chain.last_process_error}")
            if output.shape != block.shape or not np.isfinite(output).all():
                raise RuntimeError(f"Estação {index}: saída inválida.")
        return chains, pids
    except Exception:
        for chain in chains:
            try:
                chain.close()
            except Exception:
                pass
        raise


def _close_all(chains):
    for chain in chains:
        chain.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin", default=str(ROOT / "plugins" / "MGA Processador.dll"))
    parser.add_argument("--host", default="")
    args = parser.parse_args()
    plugin = os.path.abspath(args.plugin)
    if not os.path.isfile(plugin):
        raise SystemExit(f"DLL ausente: {plugin}")

    first, first_pids = _open_eight(plugin, args.host)
    try:
        saved = [chain.to_config(refresh=True) for chain in first]
        if any(len(config) != 1 or config[0].get("path") != plugin for config in saved):
            raise RuntimeError("O checkpoint não preservou a configuração das oito instâncias.")
        saved_states = []
        for index, config in enumerate(saved, start=1):
            state = config[0].get("state")
            if not state:
                raise RuntimeError(f"Estação {index}: o VST2 não forneceu estado para persistência.")
            saved_states.append(json.loads(base64.b64decode(state).decode("utf-8")))
    finally:
        _close_all(first)

    # Simula reinicialização: novos objetos/processos recebem os estados serializados.
    restored = []
    try:
        VstChain.host_cmd = ([args.host] if args.host else [sys.executable, str(ROOT / "main.py")])
        for index, config in enumerate(saved, start=1):
            chain = VstChain()
            chain.log = lambda message, i=index: print(f"[restauração estação {i}] {message}", flush=True)
            for entry in config:
                chain.add(entry["path"], enabled=entry["enabled"], state_b64=entry.get("state"))
            if not chain.active():
                raise RuntimeError(f"Estação {index}: plugin não foi restaurado.")
            restored.append(chain)

        restored_pids = [chain._proc.pid for chain in restored]
        if len(set(restored_pids)) != 8 or set(restored_pids).intersection(first_pids):
            raise RuntimeError("A restauração não criou oito processos auxiliares novos e independentes.")

        block = np.full((480, 2), 0.1, dtype=np.float32)
        for index, (chain, config) in enumerate(zip(restored, saved), start=1):
            current = chain.to_config(refresh=True)
            if len(current) != len(config) or current[0]["path"] != config[0]["path"]:
                raise RuntimeError(f"Estação {index}: configuração VST divergente após reinício.")
            if current[0]["enabled"] != config[0]["enabled"]:
                raise RuntimeError(f"Estação {index}: estado ligado/desligado não foi preservado.")
            restored_state = json.loads(base64.b64decode(current[0]["state"]).decode("utf-8"))
            expected_state = saved_states[index - 1]
            if restored_state.get("program") != expected_state.get("program"):
                raise RuntimeError(f"Estação {index}: preset/programa VST2 não foi restaurado.")
            if not np.allclose(restored_state.get("params", []), expected_state.get("params", []), rtol=0.0, atol=1e-6):
                raise RuntimeError(f"Estação {index}: parâmetros VST2 não foram restaurados integralmente.")
            output = chain.process(block, 48000)
            if not chain.last_process_ok or output.shape != block.shape or not np.isfinite(output).all():
                raise RuntimeError(f"Estação {index}: áudio não foi processado após a restauração.")

        print("APROVADO: oito instâncias VST2 processaram áudio; após encerrar os hosts, "
              "oito novos processos foram criados e restaurados a partir dos estados serializados.", flush=True)
        print("PIDs anteriores: " + ", ".join(map(str, first_pids)), flush=True)
        print("PIDs restaurados: " + ", ".join(map(str, restored_pids)), flush=True)
        print("MEMORIA_VST2_OITO_HOSTS_RESTAURADOS: " + json.dumps(_memory_report(restored_pids), ensure_ascii=False), flush=True)
    finally:
        _close_all(restored)


if __name__ == "__main__":
    main()
