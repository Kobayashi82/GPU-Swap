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
    host: str = "0.0.0.0"  # también por la red local y WireGuard (10.0.0.2); detrás de CG-NAT, sin contraseña
    puerto: int = 8095
    # VRAM que se puede repartir: 12 282 MiB de la 4070 Super menos Windows (de día, dwm llega a ~1,1 GB), navegador...
    presupuesto_mib: int = 11000
    recursos: dict[str, Recurso] = field(default_factory=lambda: {
        "bonsai": Recurso("bonsai", 8900, compartido=True),  # Llama-Swap, entrada -shared, 24k
        # Llama-Swap, Strata con Qwen4 (strata-qwen4-35b-a3b-shared), 24k, reserva de 2,5 GB para Libra: 8,9 GB medidos
        "qwen4": Recurso("qwen4", 8900, compartido=True),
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
    # Un modelo (Llama-Swap, ComfyUI) que ha usado algún turno se descarga tras este rato sin turnos (0: nunca).
    # 10 min: recargar Qwen4 en frío cuesta ~20 s, mejor pasarse (es lo mismo que el ttl de Llama-Swap).
    sin_uso_s: float = 600.0
    idioma: str = "es"  # la página, la bandeja y el aviso: es | en
    # Juegos (deteccion.py): una ventana que ocupa todo su monitor y no es de estos programas, o uno de `siempre`.
    juegos_auto: bool = True
    juegos_excluir: list[str] = field(default_factory=lambda: [
        "electron.exe",  # Echo a pantalla completa
        "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe",
        "vlc.exe", "mpc-hc64.exe", "mpc-be64.exe", "potplayermini64.exe", "mpv.exe", "aimp.exe", "music hero.exe",
        "explorer.exe", "code.exe", "kdesktop.exe", "applicationframehost.exe", "powerpnt.exe", "teams.exe",
    ])
    juegos_siempre: list[str] = field(default_factory=list)  # cuentan como juego aunque vayan en ventana
    juego_entrar_s: float = 3.0  # segundos seguidos con el juego delante para bloquear
    juego_salir_s: float = 20.0  # segundos sin juego para volver a dar turnos
    # Aviso en pantalla (aviso.py) para los clientes que lo piden: solo con alguien delante y si ese programa lleva
    # un rato sin usar la GPU.
    aviso_s: int = 10
    aviso_presencia_s: float = 120.0  # hay alguien delante si ha tocado el ratón o el teclado en este tiempo
    aviso_tras_min: float = 10.0  # no se avisa si ese programa ha usado la GPU hace menos de esto
    aviso_posponer_min: float = 30.0


# Lo que se puede cambiar desde la página (y se guarda en data/ajustes.json); el resto, solo a mano en el archivo.
EDITABLES = {
    "idioma": str, "presupuesto_mib": int, "juegos_auto": bool, "juegos_excluir": list, "juegos_siempre": list,
    "juego_entrar_s": float, "juego_salir_s": float, "aviso_s": int, "aviso_presencia_s": float,
    "aviso_tras_min": float, "aviso_posponer_min": float, "sin_uso_s": float,
}


def cargar(archivo: Path = ARCHIVO) -> Ajustes:
    a = Ajustes()
    if not archivo.exists():
        return a
    datos = json.loads(archivo.read_text(encoding="utf-8"))
    for k, v in datos.items():
        if k == "recursos":
            for n, r in v.items():  # solo cambia lo medido; los recursos los define el código
                if n in a.recursos:
                    a.recursos[n] = Recurso(n, int(r["mib"]), a.recursos[n].compartido)
        elif hasattr(a, k):
            setattr(a, k, v)
    return a


def a_dict(a: Ajustes) -> dict:
    d = {k: getattr(a, k) for k in EDITABLES}
    d["recursos"] = {n: {"mib": r.mib, "compartido": r.compartido} for n, r in a.recursos.items()}
    return d


def aplicar(a: Ajustes, datos: dict):
    """Valida y cambia; si algo no vale, no cambia nada."""
    nuevos = {}
    for k, v in datos.items():
        if k == "recursos":
            for n, r in v.items():
                if n not in a.recursos:
                    raise KeyError(f"recurso desconocido: {n}")
                mib = int(r["mib"])
                if not 100 <= mib <= 24000:
                    raise ValueError(f"{n}: {mib} MiB no tiene sentido")
            continue
        if k not in EDITABLES:
            raise KeyError(f"no se puede cambiar: {k}")
        tipo = EDITABLES[k]
        if tipo is list:
            if not isinstance(v, list):
                raise TypeError(f"{k}: se esperaba una lista")
            v = [str(x).strip().lower() for x in v if str(x).strip()]
        elif tipo is bool:
            if not isinstance(v, bool):
                raise TypeError(f"{k}: se esperaba true o false")
        else:
            v = tipo(v)
        if k == "idioma" and v not in ("es", "en"):
            raise ValueError("idioma: es o en")
        if k == "presupuesto_mib" and not 2000 <= v <= 24000:
            raise ValueError("presupuesto_mib fuera de rango")
        if tipo in (int, float) and v < 0:
            raise ValueError(f"{k}: no puede ser negativo")
        nuevos[k] = v
    for k, v in nuevos.items():
        setattr(a, k, v)
    for n, r in datos.get("recursos", {}).items():
        a.recursos[n] = Recurso(n, int(r["mib"]), a.recursos[n].compartido)


def guardar(a: Ajustes, archivo: Path = ARCHIVO):
    archivo.parent.mkdir(parents=True, exist_ok=True)
    d = a_dict(a)
    d["recursos"] = {n: {"mib": r["mib"]} for n, r in d["recursos"].items()}
    tmp = archivo.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(archivo)
