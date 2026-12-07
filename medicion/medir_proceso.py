"""Ejecuta un comando y apunta la VRAM que gasta: pico, tras cargar (línea "@carga") y tiempos.

    uv run python medicion/medir_proceso.py <nombre> <cwd> -- <comando...>
Variables de entorno extra con MEDIR_ENV="A=1;B=2".
"""

import json
import os
import subprocess
import sys
import threading
import time


def vram_mib() -> int:
    s = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], text=True)
    return int(s.strip().splitlines()[0])


def main():
    nombre, cwd = sys.argv[1], sys.argv[2]
    cmd = sys.argv[sys.argv.index("--") + 1:]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for par in filter(None, os.environ.get("MEDIR_ENV", "").split(";")):
        k, v = par.split("=", 1)
        env[k] = v
    base = vram_mib()
    pico = [base]
    fin = threading.Event()

    def muestrear():
        while not fin.is_set():
            pico[0] = max(pico[0], vram_mib())
            time.sleep(0.2)

    threading.Thread(target=muestrear, daemon=True).start()
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    tras_carga = carga = None
    hechas = []
    for linea in proc.stdout:
        if linea.startswith("@"):
            print(linea.rstrip(), file=sys.stderr, flush=True)
        if linea.startswith("@carga"):
            carga, tras_carga = time.perf_counter() - t0, vram_mib()
        elif linea.startswith("@hecha"):
            hechas.append(float(linea.split()[1]))
    proc.wait()
    total = time.perf_counter() - t0
    fin.set()
    t = time.perf_counter()
    while vram_mib() > base + 150 and time.perf_counter() - t < 30:
        time.sleep(0.1)
    print(json.dumps({
        "recurso": nombre, "codigo": proc.returncode, "base_mib": base,
        "tras_carga_mib": None if tras_carga is None else tras_carga - base, "pico_mib": pico[0] - base,
        "carga_s": None if carga is None else round(carga, 1), "piezas_s": hechas, "total_s": round(total, 1),
        "liberar_s": round(time.perf_counter() - t, 1),
    }))


if __name__ == "__main__":
    main()
