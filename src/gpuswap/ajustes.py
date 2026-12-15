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
    # Estimación inicial (fase 0). El reparto usa lo medido de verdad (medidor.Tamaños) en cuanto lo hay: por eso
    # no se ajusta a mano ni desde la página.
    mib: int
    compartido: bool = False  # True: lo usan varios programas a la vez y cuenta una vez (Bonsai, ComfyUI)


@dataclass
class Ajustes:
    host: str = "0.0.0.0"  # también por la red local y WireGuard (10.0.0.2); detrás de CG-NAT, sin contraseña
    puerto: int = 8095
    # VRAM que pueden sumar los turnos que van a la vez (uno solo entra siempre, aunque la pase): 12 282 MiB de la 4070 Super menos Windows (de día, dwm llega a ~1,1 GB), navegador...
    presupuesto_mib: int = 11000
    recursos: dict[str, Recurso] = field(default_factory=lambda: {
        "bonsai": Recurso("bonsai", 8900, compartido=True),  # Llama-Swap, entrada -shared, 24k
        # Llama-Swap, Strata con Qwen4 (strata-qwen4-35b-a3b-shared), 24k, reserva de 2,5 GB para Libra: 8,9 GB medidos
        "qwen4": Recurso("qwen4", 8900, compartido=True),
        "libra": Recurso("libra", 2000),  # cada programa tiene el suyo
        "acestep": Recurso("acestep", 10800),  # turbo + vLLM
        "acemusic": Recurso("acemusic", 8200),  # ACE Music v1 Flash INT8 y, al acabar, el alineado de la letra
        "comfyui": Recurso("comfyui", 10900, compartido=True),  # FLUX.2 Klein 9B
        "letras": Recurso("letras", 6600),  # Radio Slop: separador + Whisper + MMS_FA (pico 6,5 GB)
    })
    # Lo que ocupan otros programas por encima de lo normal (total - presupuesto) se resta del sitio para lo de fondo,
    # pero solo si pasa de esto: un navegador con vídeo no debe dejar sin turno a lo que llena la gráfica él solo.
    ajena_margen_mib: int = 1024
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
        "snippingtool.exe",
    ])
    juegos_siempre: list[str] = field(default_factory=list)  # cuentan como juego aunque vayan en ventana
    # Un juego bloquea hasta que se cierra; estos, que suelen quedarse abiertos, solo mientras están delante.
    juegos_solo_delante: list[str] = field(default_factory=lambda: ["telegram.exe", "k-fitness.exe"])
    juego_entrar_s: float = 3.0  # segundos seguidos con el juego delante para bloquear
    juego_salir_s: float = 20.0  # segundos tras cerrarse el juego para volver a dar turnos
    # Aviso en pantalla (aviso.py) para los clientes que lo piden: solo con alguien delante y si ese programa lleva
    # un rato sin usar la GPU.
    aviso_s: int = 10
    aviso_presencia_s: float = 120.0  # hay alguien delante si ha tocado el ratón o el teclado en este tiempo
    aviso_tras_min: float = 10.0  # no se avisa si ese programa ha usado la GPU hace menos de esto
    aviso_posponer_min: float = 30.0


# Lo que se puede cambiar desde la página (y se guarda en data/ajustes.json); el resto, solo a mano en el archivo.
EDITABLES = {
    "idioma": str, "presupuesto_mib": int, "juegos_auto": bool, "juegos_excluir": list, "juegos_siempre": list,
    "juegos_solo_delante": list,
    "juego_entrar_s": float, "juego_salir_s": float, "aviso_s": int, "aviso_presencia_s": float,
    "aviso_tras_min": float, "aviso_posponer_min": float, "sin_uso_s": float,
}


def cargar(archivo: Path = ARCHIVO) -> Ajustes:
    a = Ajustes()
    if not archivo.exists():
        return a
    datos = json.loads(archivo.read_text(encoding="utf-8"))
    for k, v in datos.items():
        # «recursos» (tamaños a mano, hasta el 10-dic) se ignora: el tamaño se mide solo (medidor.Tamaños)
        if k != "recursos" and hasattr(a, k):
            setattr(a, k, v)
    return a


def a_dict(a: Ajustes) -> dict:
    """Lo editable y, solo para leer, los recursos con su estimación inicial."""
    d = {k: getattr(a, k) for k in EDITABLES}
    d["recursos"] = {n: {"mib": r.mib, "compartido": r.compartido} for n, r in a.recursos.items()}
    return d


def aplicar(a: Ajustes, datos: dict):
    """Valida y cambia; si algo no vale, no cambia nada."""
    nuevos = {}
    for k, v in datos.items():
        if k == "recursos":
            raise KeyError("recursos: el tamaño de cada uno se mide solo, no se ajusta")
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


def guardar(a: Ajustes, archivo: Path = ARCHIVO):
    archivo.parent.mkdir(parents=True, exist_ok=True)
    d = {k: getattr(a, k) for k in EDITABLES}
    tmp = archivo.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(archivo)
