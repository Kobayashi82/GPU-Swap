"""Gestor de VRAM: qué hay cargado de verdad (aunque nadie tenga turno) y descargar lo que estorbe.

- Bonsai y Qwen4: lo que Llama-Swap tenga en marcha (/running); las entradas con «qwen4» en el nombre (Strata) son
  «qwen4», el resto «bonsai». Se descarga modelo a modelo (/api/models/unload/<m>).
- ComfyUI: si tiene modelos en la GPU (/system_stats). Se suelta con POST /free.
- Lo que vive dentro de un programa (el Libra de Echo…): el programa avisa con POST /cargado y, para descargarlo, se
  le manda "suelta <recurso>" por su canal de avisos (SSE). Si el canal se cierra, se da por descargado (el programa
  se ha cerrado, y con él su VRAM).

Reglas:
- Lo que usan los turnos activos no se toca.
- Si lo cargado más lo que piden los turnos no cabe en el presupuesto, se descarga lo que no se usa, empezando por lo
  que lleva más tiempo sin usarse.
- Al empezar un bloqueo (juego o pausa) se descarga todo lo que hayan cargado los clientes; lo que el usuario cargue
  durante la pausa no se toca.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from dataclasses import dataclass, field
from urllib.parse import quote

import aiohttp

from gpuswap.ajustes import Ajustes
from gpuswap.nucleo import ACTIVOS, Arbitro

log = logging.getLogger("gpuswap.recursos")

ENFRIAR_S = 5.0  # tras pedir una descarga, no repetirla antes de esto
SONDEO_S = 2.0
COMFY_CARGADO_MIB = 512  # ComfyUI con más VRAM de torch que esto: tiene modelos cargados


def es_qwen4(modelo: str) -> bool:
    """Las entradas de Llama-Swap que sirve Strata con Qwen4 son el recurso «qwen4»; las demás, «bonsai»."""
    return "qwen4" in modelo.lower()


@dataclass
class Cargado:
    fuente: str  # "llama-swap" | "comfyui" | "cliente"
    desde: float
    uso: float
    nuestro: bool = False  # lo ha usado algún turno: se puede descargar al bloquear
    modelos: list[str] = field(default_factory=list)  # Llama-Swap: qué modelos hay en marcha


class Gestor:
    def __init__(self, ajustes: Ajustes, arbitro: Arbitro, llama_swap: str = "http://127.0.0.1:8082",
                 comfyui: str = "http://127.0.0.1:8188", sondear: bool = True):
        self.aj, self.arb = ajustes, arbitro
        self.llama_swap, self.comfyui, self.sondear = llama_swap, comfyui, sondear
        self.cargados: dict[tuple[str, str], Cargado] = {}
        self.pedidas: dict[tuple[str, str], float] = {}
        self.vram_mib: int | None = None
        self.vram_total_mib: int | None = None
        self._despertar = asyncio.Event()
        self._tarea: asyncio.Task | None = None
        self._sesion: aiohttp.ClientSession | None = None
        self._ultimo_sondeo = 0.0
        self._bloqueado_antes = False
        arbitro.al_cambiar = self.despertar

    # ---------- ciclo ----------

    async def arrancar(self):
        self._sesion = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        self._tarea = asyncio.create_task(self._ciclo())

    async def parar(self):
        if self._tarea:
            self._tarea.cancel()
            try:
                await self._tarea
            except asyncio.CancelledError:
                pass
        if self._sesion:
            await self._sesion.close()

    def despertar(self):
        self._despertar.set()

    async def _ciclo(self):
        while True:
            try:
                await asyncio.wait_for(self._despertar.wait(), 1.0)
            except TimeoutError:
                pass
            self._despertar.clear()
            try:
                if self.sondear and time.monotonic() - self._ultimo_sondeo >= SONDEO_S:
                    await self.sondeo()
                await self.desalojar()
            except Exception:
                log.exception("fallo en el gestor de VRAM")

    # ---------- qué hay cargado ----------

    async def sondeo(self):
        self._ultimo_sondeo = time.monotonic()
        await asyncio.gather(self._sondear_llama(), self._sondear_comfyui(), self._sondear_vram())

    async def _get(self, url: str):
        async with self._sesion.get(url) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def _sondear_llama(self):
        try:
            d = await self._get(f"{self.llama_swap}/running")
            modelos = [m["model"] for m in d.get("running", []) if m.get("state", "ready") != "stopped"]
        except (aiohttp.ClientError, TimeoutError, ValueError):
            modelos = []
        # Cada modelo de Llama-Swap cuenta como su recurso: Qwen4 (Strata) o Bonsai (el resto, llama-server).
        qwen4 = [m for m in modelos if es_qwen4(m)]
        otros = [m for m in modelos if not es_qwen4(m)]
        self._poner(("*", "qwen4"), "llama-swap", bool(qwen4), qwen4)
        self._poner(("*", "bonsai"), "llama-swap", bool(otros), otros)

    async def _sondear_comfyui(self):
        try:
            d = await self._get(f"{self.comfyui}/system_stats")
            dev = (d.get("devices") or [{}])[0]
            cargado = dev.get("torch_vram_total", 0) / 2**20 > COMFY_CARGADO_MIB
        except (aiohttp.ClientError, TimeoutError, ValueError):
            cargado = False
        self._poner(("*", "comfyui"), "comfyui", cargado)

    async def _sondear_vram(self):
        def leer():
            r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return (int(x) for x in r.stdout.splitlines()[0].split(","))
        try:
            self.vram_mib, self.vram_total_mib = await asyncio.to_thread(leer)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            self.vram_mib = None

    def _poner(self, clave, fuente: str, cargado: bool, modelos: list[str] | None = None):
        ahora = time.monotonic()
        if cargado:
            c = self.cargados.get(clave)
            if c is None:
                self.cargados[clave] = c = Cargado(fuente, ahora, ahora)
                log.info("cargado: %s", "/".join(clave))
            if modelos is not None:
                c.modelos = modelos
        elif self.cargados.pop(clave, None) is not None:
            log.info("descargado: %s", "/".join(clave))
            self.pedidas.pop(clave, None)

    def reportar(self, cliente: str, recurso: str, cargado: bool):
        """Un programa dice que ha cargado o soltado algo suyo (Libra…)."""
        if recurso not in self.aj.recursos:
            raise ValueError(f"recurso desconocido: {recurso}")
        clave = ("*" if self.aj.recursos[recurso].compartido else cliente, recurso)
        self._poner(clave, "cliente", cargado)
        self.despertar()

    def desconectado(self, cliente: str):
        """Se ha cerrado el canal de avisos del programa: lo suyo ya no ocupa (o no se le puede pedir que lo suelte)."""
        for clave in [k for k, c in self.cargados.items() if k[0] == cliente and c.fuente == "cliente"]:
            self._poner(clave, "cliente", False)

    # ---------- descargar ----------

    def _necesarios(self) -> set[tuple[str, str]]:
        return self.arb._claves([t for t in self.arb.turnos.values() if t.estado in ACTIVOS])

    async def desalojar(self):
        necesarios = self._necesarios()
        ahora = time.monotonic()
        for k in necesarios:
            if k in self.cargados:
                self.cargados[k].uso = ahora
                self.cargados[k].nuestro = True
        bloqueado = self.arb.bloqueo.motivo is not None
        empieza_bloqueo = bloqueado and not self._bloqueado_antes
        self._bloqueado_antes = bloqueado
        if bloqueado:
            # Una vez, al empezar: fuera todo lo de los clientes. Después, lo que se cargue es del usuario.
            if empieza_bloqueo:
                for k, c in list(self.cargados.items()):
                    if k not in necesarios and (c.nuestro or c.fuente == "cliente"):
                        await self.descargar(k, "bloqueo")
            return
        total = self.arb._mib(necesarios | self.cargados.keys())
        if total <= self.aj.presupuesto_mib:
            return
        for k in sorted((k for k in self.cargados if k not in necesarios), key=lambda k: self.cargados[k].uso):
            await self.descargar(k, "hace falta sitio")
            total -= self.aj.recursos[k[1]].mib
            if total <= self.aj.presupuesto_mib:
                break

    async def liberar(self, recursos: list[str] | None = None) -> list[str]:
        """Descarga lo que se pida (o todo) si ningún turno activo lo está usando."""
        necesarios = self._necesarios()
        hechos = []
        for k in list(self.cargados):
            if k not in necesarios and (recursos is None or k[1] in recursos):
                await self.descargar(k, "pedido", forzar=True)
                hechos.append("/".join(k))
        return hechos

    async def descargar(self, clave, motivo: str, forzar: bool = False):
        ahora = time.monotonic()
        if not forzar and ahora - self.pedidas.get(clave, -ENFRIAR_S) < ENFRIAR_S:
            return
        self.pedidas[clave] = ahora
        c = self.cargados.get(clave)
        if c is None:
            return
        dueño, recurso = clave
        log.info("descargo %s (%s)", "/".join(clave), motivo)
        self.arb.historial.append({"t": time.time(), "evento": "descarga", "recurso": recurso,
                                   "cliente": None if dueño == "*" else dueño, "motivo": motivo})
        try:
            if c.fuente == "llama-swap":
                for m in c.modelos:
                    async with self._sesion.post(f"{self.llama_swap}/api/models/unload/{quote(m, safe='')}") as r:
                        r.raise_for_status()
                self._poner(clave, c.fuente, False)
            elif c.fuente == "comfyui":
                async with self._sesion.post(f"{self.comfyui}/free",
                                             json={"unload_models": True, "free_memory": True}) as r:
                    r.raise_for_status()
                self._poner(clave, c.fuente, False)
            else:
                colas = self.arb.avisos.get(dueño, [])
                if not colas:
                    self._poner(clave, c.fuente, False)  # sin canal: no se le puede pedir
                for cola in colas:
                    cola.put_nowait({"tipo": "suelta", "recurso": recurso, "motivo": motivo})
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("no he podido descargar %s: %s", "/".join(clave), e)

    def estado(self) -> dict:
        ahora = time.monotonic()
        return {
            "vram_mib": self.vram_mib, "vram_total_mib": self.vram_total_mib,
            "cargados": [{"recurso": r, "cliente": None if d == "*" else d, "fuente": c.fuente,
                          "mib": self.aj.recursos[r].mib, "sin_usar_s": round(ahora - c.uso, 1),
                          **({"modelos": c.modelos} if c.modelos else {})}
                         for (d, r), c in sorted(self.cargados.items())],
        }


def evento_sse(datos: dict) -> bytes:
    return f"data: {json.dumps(datos, ensure_ascii=False)}\n\n".encode()
