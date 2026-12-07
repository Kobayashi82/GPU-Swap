"""Mide FLUX.2 Klein 9B en ComfyUI (:8188, ya arrancado): imagen en frío, en caliente y /free.

    uv run python medicion/medir_comfyui.py
"""

import json
import subprocess
import threading
import time
import urllib.request

URL = "http://127.0.0.1:8188"


def vram_mib() -> int:
    s = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], text=True)
    return int(s.strip().splitlines()[0])


def post(ruta, datos):
    req = urllib.request.Request(URL + ruta, json.dumps(datos).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        cuerpo = r.read()
        return json.loads(cuerpo) if cuerpo else None


def get(ruta):
    with urllib.request.urlopen(URL + ruta, timeout=30) as r:
        return json.load(r)


def flujo(semilla, lado=1024):
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "Flux 2\\Flux 2 Klein 9B fp8.safetensors",
                                                     "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "Flux 2\\qwen_3_8b_fp8mixed.safetensors",
                                                     "type": "flux2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "Flux\\flux2-vae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text":
              "Portrait of a weary radio operator in a dim bunker, retro sci-fi, cinematic lighting"}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                                                    "cfg": 1.0}},
        "7": {"class_type": "RandomNoise", "inputs": {"noise_seed": semilla}},
        "8": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "9": {"class_type": "Flux2Scheduler", "inputs": {"steps": 4, "width": lado, "height": lado}},
        "10": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": lado, "height": lado, "batch_size": 1}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["7", 0], "guider": ["6", 0],
                                                                 "sampler": ["8", 0], "sigmas": ["9", 0],
                                                                 "latent_image": ["10", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": "gpuswap-medicion"}},
    }


def generar(semilla):
    pico = [vram_mib()]
    fin = threading.Event()

    def muestrear():
        while not fin.is_set():
            pico[0] = max(pico[0], vram_mib())
            time.sleep(0.2)

    threading.Thread(target=muestrear, daemon=True).start()
    t = time.perf_counter()
    pid = post("/prompt", {"prompt": flujo(semilla)})["prompt_id"]
    while True:
        h = get(f"/history/{pid}")
        if pid in h and h[pid].get("status", {}).get("completed") is not None:
            break
        time.sleep(0.2)
    fin.set()
    estado = h[pid]["status"]
    return time.perf_counter() - t, pico[0], estado.get("status_str")


def main():
    base = vram_mib()
    frio, pico_frio, e1 = generar(1)
    tras = vram_mib()
    caliente, pico_cal, e2 = generar(2)
    t = time.perf_counter()
    post("/free", {"unload_models": True, "free_memory": True})
    while vram_mib() > base + 150 and time.perf_counter() - t < 30:
        time.sleep(0.1)
    print(json.dumps({
        "recurso": "comfyui-klein9b", "estado": [e1, e2], "comfyui_vacio_mib": base,
        "tras_imagen_mib": tras - base, "pico_mib": max(pico_frio, pico_cal) - base,
        "frio_s": round(frio, 1), "caliente_s": round(caliente, 1),
        "free_s": round(time.perf_counter() - t, 1), "tras_free_mib": vram_mib() - base,
    }))


if __name__ == "__main__":
    main()
