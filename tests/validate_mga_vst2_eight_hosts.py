"""Teste real do MGA Processador VST2 em oito hosts independentes."""
import argparse
import os
import sys
import numpy as np

from vstchain import VstChain


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin", default=os.path.join("plugins", "MGA Processador.dll"))
    parser.add_argument("--host", default="")
    args = parser.parse_args()
    plugin = os.path.abspath(args.plugin)
    if not os.path.isfile(plugin):
        raise SystemExit(f"DLL ausente: {plugin}")

    # Cada VstChain deve abrir seu próprio processo auxiliar, como ocorre por estação.
    VstChain.host_cmd = ([args.host] if args.host else
                         [sys.executable, os.path.abspath("main.py")])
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
        if len(set(pids)) != 8:
            raise RuntimeError(f"Os oito hosts não são processos independentes: {pids}")

        block = np.full((480, 2), 0.1, dtype=np.float32)
        for index, chain in enumerate(chains, start=1):
            output = chain.process(block, 48000)
            if not chain.last_process_ok:
                raise RuntimeError(
                    f"Estação {index}: falha no processamento VST: {chain.last_process_error}"
                )
            if output.shape != block.shape or not np.isfinite(output).all():
                raise RuntimeError(f"Estação {index}: saída inválida.")

        print("APROVADO: oito instâncias MGA Processador VST2 carregadas em oito processos "
              "independentes e processando áudio.", flush=True)
        print("PIDs: " + ", ".join(map(str, pids)), flush=True)
    finally:
        for chain in chains:
            try:
                chain.close()
            except Exception as exc:
                print(f"Aviso ao encerrar host VST: {exc}", flush=True)


if __name__ == "__main__":
    main()
