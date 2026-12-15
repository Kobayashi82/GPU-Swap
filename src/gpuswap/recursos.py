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
- Sin uso: un modelo de Llama-Swap o ComfyUI que haya usado algún turno y lleve `sin_uso_s` sin turnos (y nadie lo
  espere en la cola) se descarga. Lo que el usuario cargue por su cuenta no se toca (Llama-Swap tiene su ttl).
- Suelto: un programa avisa de que no lo va a necesitar pronto (POST /suelto; Anyone cuando el personaje se va). Se
  descarga ya si nadie lo usa ni lo espera y ningún otro programa lo ha usado en los últimos `sin_uso_s`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlparse

import aiohttp

from gpuswap.ajustes import Ajustes
from gpuswap.medidor import Medidor, Tamaños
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
    usos: dict[str, float] = field(default_factory=dict)  # cliente -> última vez que lo usó un turno suyo


class Gestor:
    def __init__(self, ajustes: Ajustes, arbitro: Arbitro, llama_swap: str = "http://127.0.0.1:8082",
                 comfyui: str = "http://127.0.0.1:8188", sondear: bool = True, medidas: Path | None = None):
        self.aj, self.arb = ajustes, arbitro
        self.llama_swap, self.comfyui, self.sondear = llama_swap, comfyui, sondear
        self.cargados: dict[tuple[str, str], Cargado] = {}
        self.pedidas: dict[tuple[str, str], float] = {}
        self.vram_mib: int | None = None
        self.vram_total_mib: int | None = None
        self.puertos_modelos: dict[str, int] = {}  # modelo de Llama-Swap en marcha -> su puerto
        self.pids: dict[str, tuple[int, float]] = {}  # cliente -> (pid, creado): para atribuirle sus procesos
        self.tamaños = Tamaños(medidas)
        arbitro.medido = self.tamaños.mib
        self.medidor = Medidor(self.contexto, self.tamaños,
                               {n for n, r in ajustes.recursos.items() if r.compartido}) if sondear else None
        self._despertar = asyncio.Event()
        self._tarea: asyncio.Task | None = None
        self._sesion: aiohttp.ClientSession | None = None
        self._ultimo_sondeo = 0.0
        self._ajenas: deque[dict] = deque(maxlen=3)
        self._muestra_t = 0.0
        self._bloqueado_antes = False
        arbitro.al_cambiar = self.despertar

    # ---------- ciclo ----------

    async def arrancar(self):
        self._sesion = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        self._tarea = asyncio.create_task(self._ciclo())
        if self.medidor:
            self.medidor.arrancar()

    async def parar(self):
        if self.medidor:
            self.medidor.parar()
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
        await asyncio.gather(self._sondear_llama(), self._sondear_comfyui())
        m = self.medidor.ultimo if self.medidor else None
        if m and m["gpu"].get("usada") is not None:
            self.vram_mib, self.vram_total_mib = m["gpu"]["usada"], m["gpu"]["total"]
        if m and m["t"] != self._muestra_t:
            # El menor de las últimas muestras: al cargar o soltar un modelo, las dos medidas no van a la par un momento.
            self._muestra_t = m["t"]
            self._ajenas.append(m["ajena"])
            menor = min(self._ajenas, key=lambda a: a["mib"])
            if len(self._ajenas) == self._ajenas.maxlen:
                self.arb.poner_ajena(menor["mib"], m["gpu"].get("total"), m["ajena"]["programas"])

    async def _get(self, url: str):
        async with self._sesion.get(url) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def _sondear_llama(self):
        try:
            d = await self._get(f"{self.llama_swap}/running")
            corriendo = [m for m in d.get("running", []) if m.get("state", "ready") != "stopped"]
            modelos = [m["model"] for m in corriendo]
            puertos = {}
            for m in corriendo:
                try:
                    puertos[m["model"]] = urlparse(m.get("proxy", "")).port
                except ValueError:
                    pass
            self.puertos_modelos = {k: v for k, v in puertos.items() if v}
        except (aiohttp.ClientError, TimeoutError, ValueError):
            modelos = []
            self.puertos_modelos = {}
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

    def registrar_pid(self, cliente: str, pid):
        """El programa dice su PID (al pedir turno o al avisar de lo que carga): sus procesos cuentan para él."""
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return
        if pid <= 0 or self.pids.get(cliente, (None,))[0] == pid:
            return
        try:
            import psutil
            self.pids[cliente] = (pid, psutil.Process(pid).create_time())
        except Exception:  # ya no existe, o sin permiso
            pass

    def contexto(self) -> dict:
        """Para el medidor (lo llama desde su hilo): copias de lo que necesita."""
        puertos = {}
        for m, p in list(self.puertos_modelos.items()):
            r = "qwen4" if es_qwen4(m) else "bonsai"
            puertos[p] = {"id": "modelo:" + m, "nombre": m, "tipo": "modelo", "recurso": r, "detalle": m}
        cp = urlparse(self.comfyui).port
        if cp:
            puertos[cp] = {"id": "modelo:comfyui", "nombre": "ComfyUI", "tipo": "modelo", "recurso": "comfyui"}
        recursos: dict[str, set[str]] = {}
        for t in list(self.arb.turnos.values()):
            if t.estado in ACTIVOS:
                recursos.setdefault(t.cliente, set()).update(t.necesita)
        for (dueño, r), c in list(self.cargados.items()):
            if c.fuente == "cliente" and dueño != "*":
                recursos.setdefault(dueño, set()).add(r)
        return {"puertos": puertos, "clientes": dict(self.pids),
                "recursos_cliente": {c: sorted(v) for c, v in recursos.items()}}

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

    def _esperados(self) -> set[tuple[str, str]]:
        """Lo que piden los turnos en la cola (o avisando): no se descarga, que lo van a usar enseguida."""
        return self.arb._claves([t for t in self.arb.turnos.values() if t.estado in ("esperando", "avisando")])

    async def desalojar(self):
        necesarios = self._necesarios()
        ahora = time.monotonic()
        for t in self.arb.turnos.values():
            if t.estado in ACTIVOS:
                for k in self.arb._claves([t]):
                    if k in self.cargados:
                        self.cargados[k].usos[t.cliente] = ahora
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
        if self.aj.sin_uso_s > 0:
            esperados = self._esperados()
            for k, c in list(self.cargados.items()):
                if (c.nuestro and c.fuente in ("llama-swap", "comfyui") and k not in necesarios
                        and k not in esperados and ahora - c.uso >= self.aj.sin_uso_s):
                    await self.descargar(k, "sin uso")
        total = self.arb._mib(necesarios | self.cargados.keys())
        if total <= self.aj.presupuesto_mib:
            return
        for k in sorted((k for k in self.cargados if k not in necesarios), key=lambda k: self.cargados[k].uso):
            await self.descargar(k, "hace falta sitio")
            total -= self.arb.mib(k[1])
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

    async def suelto(self, cliente: str, recursos: list[str] | None = None) -> list[str]:
        """El programa no lo va a necesitar pronto: se descarga ya si nadie lo usa ni lo espera y ningún otro programa
        lo ha usado en los últimos `sin_uso_s` (si no, ya se descargará cuando lleve ese rato sin uso)."""
        necesarios, esperados = self._necesarios(), self._esperados()
        ahora = time.monotonic()
        hechos = []
        for k, c in list(self.cargados.items()):
            if recursos is not None and k[1] not in recursos:
                continue
            c.usos.pop(cliente, None)
            otros = max(c.usos.values(), default=None)
            if (not c.nuestro or k in necesarios or k in esperados
                    or (otros is not None and ahora - otros < self.aj.sin_uso_s)):
                continue
            await self.descargar(k, f"suelto ({cliente})", forzar=True)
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
        medidas = self.tamaños.describir()
        m = self.medidor.ultimo if self.medidor else None
        return {
            "vram_mib": self.vram_mib, "vram_total_mib": self.vram_total_mib,
            "cargados": [{"recurso": r, "cliente": None if d == "*" else d, "fuente": c.fuente,
                          "mib": self.arb.mib(r), "sin_usar_s": round(ahora - c.uso, 1),
                          **({"modelos": c.modelos} if c.modelos else {})}
                         for (d, r), c in sorted(self.cargados.items())],
            "tamaños": {n: {"mib": self.arb.mib(n), "ajuste": r.mib, "compartido": r.compartido,
                            "medido": self.tamaños.mib(n), **medidas.get(n, {"picos": [], "ahora": None})}
                        for n, r in self.aj.recursos.items()},
            "medidor": {k: m[k] for k in ("t", "gpu", "ram", "grupos")} if m else None,
        }


def evento_sse(datos: dict) -> bytes:
    return f"data: {json.dumps(datos, ensure_ascii=False)}\n\n".encode()
