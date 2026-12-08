"""Ajustes: valores por defecto aquí y, encima, los de data/ajustes.json si existe."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
ARCHIVO = RAIZ / "data" / "ajustes.json"


@dataclass(frozen=True)
class Recurso:
    nombre: str
    mib: int  # pico medido trabajando (fase 0)
    compartido: bool = False  # True: lo usan varios programas a la vez y cuenta una vez (Bonsai, ComfyUI)


@dataclass
class Ajustes:
    host: str = "127.0.0.1"
    puerto: int = 8095
    # VRAM que se puede repartir: 12 282 MiB de la 4070 Super menos Windows (de día, dwm llega a ~1,1 GB), navegador...
    presupuesto_mib: int = 11000
    recursos: dict[str, Recurso] = field(default_factory=lambda: {
        "bonsai": Recurso("bonsai", 8900, compartido=True),  # Llama-Swap, entrada -shared, 24k
        "libra": Recurso("libra", 2000),  # cada programa tiene el suyo
        "acestep": Recurso("acestep", 10800),  # turbo + vLLM
        "comfyui": Recurso("comfyui", 10900, compartido=True),  # FLUX.2 Klein 9B
        "letras": Recurso("letras", 6600),  # Radio Slop: separador + Whisper + MMS_FA (pico 6,5 GB)
    })
    ttl_s: float = 30.0  # un turno activo que no se renueva en este tiempo caduca
    ttl_espera_s: float = 30.0  # un turno en cola que nadie espera en este tiempo se quita
    gracia_s: float = 3.0  # lo que tiene un turno cortado para soltar antes de quitárselo
    espera_http_s: float = 20.0  # lo que dura como mucho cada long-poll
    tic_s: float = 0.2


def cargar(archivo: Path = ARCHIVO) -> Ajustes:
    a = Ajustes()
    if not archivo.exists():
        return a
    datos = json.loads(archivo.read_text(encoding="utf-8"))
    for k, v in datos.items():
        if k == "recursos":
            a.recursos = {n: Recurso(n, int(r["mib"]), bool(r.get("compartido", False))) for n, r in v.items()}
        elif hasattr(a, k):
            setattr(a, k, v)
    return a
