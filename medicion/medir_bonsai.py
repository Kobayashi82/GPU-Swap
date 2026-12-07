"""Mide VRAM y tiempos de carga/descarga de Bonsai 2.5 PTQ1 con distintos contextos.

Arranca el llama-server de Bonsai directamente (sin Llama-Swap) en el puerto 8199, con los mismos
parámetros que la entrada compartida, y apunta lo que ocupa en VRAM. Uso:
    uv run python medicion/medir_bonsai.py 16384 32768 65536
"""

import json
import subprocess
import sys
import time
import urllib.request

SERVIDOR = r"E:\ProjectAI\LLM\Llama-CPP (Bonsai)\bin\cuda\llama-server.exe"
MODELO = r"E:\ProjectAI\LLM\Llama-CPP (Bonsai)\models\Bonsai 2.5 27B\Ternary-Bonsai-2.5-27B-PTQ1_0-mtp.gguf"
PUERTO = 8199


def vram_mib() -> int:
    salida = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], text=True
    )
    return int(salida.strip().splitlines()[0])


def esperar_vram(objetivo, cond, limite=60.0) -> float:
    inicio = time.perf_counter()
    while time.perf_counter() - inicio < limite:
        if cond(vram_mib(), objetivo):
            return time.perf_counter() - inicio
        time.sleep(0.1)
    return float("nan")


def listo() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/health", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def pedir(texto: str, tokens: int) -> dict:
    cuerpo = json.dumps({
        "messages": [{"role": "user", "content": texto}],
        "max_tokens": tokens,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{PUERTO}/v1/chat/completions", cuerpo, {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def medir(contexto: int, paralelo: int) -> dict:
    base = vram_mib()
    cmd = [
        SERVIDOR, "-m", MODELO,
        "--spec-type", "draft-mtp", "--spec-draft-n-min", "0", "--spec-draft-n-max", "3", "--spec-draft-p-min", "0",
        "--jinja", "-fa", "on", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "--parallel", str(paralelo), "--kv-unified",
        "-ngl", "99", "-c", str(contexto), "--port", str(PUERTO),
    ]
    inicio = time.perf_counter()
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        while not listo():
            if proc.poll() is not None:
                return {"contexto": contexto, "paralelo": paralelo, "error": f"salió con {proc.returncode}"}
            time.sleep(0.1)
        carga = time.perf_counter() - inicio
        cargado = vram_mib()
        t = time.perf_counter()
        r = pedir("Write a short paragraph about a lighthouse keeper.", 200)
        primera = time.perf_counter() - t
        tras_peticion = vram_mib()
        tps = r.get("timings", {}).get("predicted_per_second")
    finally:
        t = time.perf_counter()
        proc.kill()
        proc.wait()
        muerto = time.perf_counter() - t
    liberado = esperar_vram(base + 150, lambda v, o: v <= o)
    return {
        "contexto": contexto, "paralelo": paralelo, "base_mib": base,
        "ocupa_mib": cargado - base, "ocupa_tras_peticion_mib": tras_peticion - base,
        "carga_s": round(carga, 1), "peticion_s": round(primera, 1), "tokens_s": round(tps or 0, 1),
        "descarga_s": round(muerto + liberado, 1),
    }


if __name__ == "__main__":
    paralelo = 3
    for c in sys.argv[1:] or ["16384", "32768", "65536"]:
        print(json.dumps(medir(int(c), paralelo)), flush=True)
