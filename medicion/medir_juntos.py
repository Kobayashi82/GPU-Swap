"""Bonsai (contexto dado, 3 slots) + Libra a la vez, y 3 peticiones simultáneas a Bonsai.

    uv run python medicion/medir_juntos.py 32768 <libra.json>
"""

import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
import medir_bonsai as mb  # noqa: E402

RS = r"E:\ProjectAI\Radio Slop"


def main():
    contexto, trabajos = int(sys.argv[1]), sys.argv[2]
    base = mb.vram_mib()
    cmd = [mb.SERVIDOR, "-m", mb.MODELO, "--spec-type", "draft-mtp", "--spec-draft-n-min", "0", "--spec-draft-n-max",
           "3", "--spec-draft-p-min", "0", "--jinja", "-fa", "on", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
           "--parallel", "3", "--kv-unified", "-ngl", "99", "-c", str(contexto), "--port", str(mb.PUERTO)]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        while not mb.listo():
            time.sleep(0.2)
        mb.pedir("Hi", 8)
        # Una sola y tres a la vez
        t = time.perf_counter()
        r = mb.pedir("Write a short paragraph about a lighthouse keeper.", 200)
        sola = (time.perf_counter() - t, r["timings"]["predicted_per_second"])
        t = time.perf_counter()
        with ThreadPoolExecutor(3) as ex:
            rs = list(ex.map(lambda i: mb.pedir(f"Write a short paragraph about lighthouse keeper number {i}.", 200),
                             range(3)))
        tres = (time.perf_counter() - t, [round(x["timings"]["predicted_per_second"], 1) for x in rs])
        con_bonsai = mb.vram_mib()
        # Libra con Bonsai cargado
        pico = [con_bonsai]
        fin = threading.Event()

        def muestrear():
            while not fin.is_set():
                pico[0] = max(pico[0], mb.vram_mib())
                time.sleep(0.2)

        threading.Thread(target=muestrear, daemon=True).start()
        t = time.perf_counter()
        salida = subprocess.run([RS + r"\data\tts\env-libra\Scripts\python.exe", RS + r"\radio\trabajos\libra.py",
                                 RS + r"\data\tts\models\libra", trabajos], cwd=RS + r"\data", capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                env={**__import__("os").environ, "HF_HUB_OFFLINE": "1"})
        libra_s = time.perf_counter() - t
        fin.set()
        hechas = [l for l in salida.stdout.splitlines() if l.startswith("@")]
    finally:
        proc.kill()
        proc.wait()
    total = 12282
    print(json.dumps({
        "contexto": contexto, "base_mib": base, "bonsai_mib": con_bonsai - base,
        "pico_juntos_mib": pico[0], "libre_en_pico_mib": total - pico[0],
        "sola": [round(sola[0], 1), round(sola[1], 1)], "tres_a_la_vez": [round(tres[0], 1), tres[1]],
        "libra_total_s": round(libra_s, 1), "libra": hechas,
    }))


if __name__ == "__main__":
    main()
