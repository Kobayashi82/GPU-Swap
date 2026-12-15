"""Núcleo de turnos: quién usa la GPU, quién espera y a quién se corta. Sin HTTP.

Reglas:
- Un turno pide recursos (bonsai, libra…) con una prioridad: inmediata > rápida > fondo.
- Se concede si lo que piden los turnos activos más él cabe en el presupuesto de VRAM. Los recursos compartidos
  (Bonsai, ComfyUI) cuentan una vez; los demás, una vez por programa (el Libra de Echo y el de Radio Slop son dos).
- El presupuesto solo decide quién va a la vez. A nadie se le niega el turno por tamaño: lo que pide uno solo entra
  siempre, aunque lo pase (Windows manda lo que sobre a la RAM), y mientras tanto no entra nada más.
- Si no cabe, un turno inmediato o rápido corta a los de menor prioridad: se les avisa ("cancelar") y tienen
  `gracia_s` para soltar; después se les quita. Lo de fondo no corta a nadie: espera.
- Mientras un turno rápido o inmediato espera a que se suelte lo cortado, lo que necesita queda reservado: lo de
  detrás no se lo puede quitar. Lo de fondo que espera no reserva (lo pequeño puede colarse).
- Lo de fondo, además, espera si otros programas (Blender, una IA a mano…) ocupan tanta VRAM que no cabría. Lo
  inmediato y lo rápido entran igual: hay alguien esperando la respuesta.
- Con bloqueo (juego o pausa) no se concede nada: lo activo se corta, lo inmediato y rápido se deniega al momento y
  lo de fondo espera a que acabe.
- Un turno activo caduca si no se renueva en `ttl_s`; uno en cola, si nadie lo espera en `ttl_espera_s`.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from collections import deque
from pathlib import Path
from dataclasses import dataclass, field

from gpuswap.ajustes import Ajustes

PRIORIDADES = {"inmediata": 0, "rapida": 1, "fondo": 2}
ACTIVOS = ("activo", "cancelando")
FINALES = ("terminado", "caducado", "cortado", "denegado")
RETENER_FINALES_S = 60.0


class Denegado(Exception):
    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


class ErrorPeticion(ValueError):
    pass


@dataclass(eq=False)
class Turno:
    id: str
    cliente: str
    necesita: frozenset[str]
    prioridad: str
    segundos: float
    creado: float
    aviso: bool = False
    estado: str = "esperando"
    concedido: float | None = None
    caduca: float = 0.0
    plazo: float | None = None  # cuando está cancelando: hasta cuándo tiene para soltar
    motivo: str | None = None  # por qué terminó (o por qué se le canceló)
    visto: float = 0.0
    escuchando: int = 0
    fin: float | None = None

    @property
    def rango(self) -> int:
        return PRIORIDADES[self.prioridad]


@dataclass
class Bloqueo:
    juego: bool = False
    juego_exe: str = ""
    pausa: bool = False
    pausa_hasta: float | None = None  # reloj de pared (time.time), para enseñarlo

    @property
    def motivo(self) -> str | None:
        return "juego" if self.juego else "pausa" if self.pausa else None


class Historial(deque):
    """Lo que va pasando. Con archivo (data/historial.jsonl), cada evento se guarda en una línea y sobrevive a los
    reinicios; al abrirlo se apunta «arranque» (los ids de turno vuelven a empezar desde ahí)."""

    def __init__(self, maxlen: int = 2000):
        super().__init__(maxlen=maxlen)
        self.archivo: Path | None = None
        self._escritos = 0

    def abrir(self, archivo: Path):
        self.archivo = archivo
        if archivo.exists():
            lineas = archivo.read_text(encoding="utf-8").splitlines()
            for linea in lineas[-self.maxlen:]:
                try:
                    super().append(json.loads(linea))
                except ValueError:
                    pass
            self._escritos = len(lineas)
        self.append({"t": time.time(), "evento": "arranque"})

    def append(self, e: dict):
        super().append(e)
        if self.archivo is None:
            return
        try:
            self.archivo.parent.mkdir(parents=True, exist_ok=True)
            if self._escritos >= 2 * self.maxlen:  # que no crezca sin fin: se queda con lo que hay en memoria
                self.archivo.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in self), encoding="utf-8")
                self._escritos = len(self)
            else:
                with self.archivo.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
                self._escritos += 1
        except OSError as err:
            logging.getLogger("gpuswap").warning("no he podido guardar el historial: %s", err)

    def desde(self, t: float) -> list[dict]:
        return [e for e in self if e["t"] > t]


class Arbitro:
    def __init__(self, ajustes: Ajustes, reloj=time.monotonic):
        self.aj = ajustes
        self.reloj = reloj
        self.turnos: dict[str, Turno] = {}
        self.bloqueo = Bloqueo()
        self.historial = Historial()
        self._ids = itertools.count(1)
        self._cambio = asyncio.Condition()
        self._tarea: asyncio.Task | None = None
        self.avisos: dict[str, list[asyncio.Queue]] = {}
        self.al_cambiar = lambda: None  # el gestor de VRAM se engancha aquí
        self.avisador = None  # aviso.Avisador: la ventanita de cuenta atrás (fase 4)
        self.ultimo_uso: dict[str, float] = {}  # cliente -> última vez que tuvo la GPU (reloj del árbitro)
        self.medido = lambda recurso: None  # medidor.Tamaños.mib: el pico medido de verdad, si lo hay

        self.ajena_mib = 0  # VRAM de los programas que no pasan por aquí, Windows incluido (medidor)
        self.ajena_programas: list[str] = []
        self.total_mib: int | None = None

    # ---------- ciclo ----------

    async def arrancar(self):
        self._tarea = asyncio.create_task(self._vigilar())

    async def parar(self):
        if self._tarea:
            self._tarea.cancel()
            try:
                await self._tarea
            except asyncio.CancelledError:
                pass

    async def _vigilar(self):
        while True:
            await asyncio.sleep(self.aj.tic_s)
            await self.tic()

    async def tic(self):
        """Caducidades, plazos de corte y fin de la pausa con tiempo; luego reparte."""
        ahora = self.reloj()
        for t in list(self.turnos.values()):
            if t.estado == "activo" and ahora > t.caduca:
                self._acabar(t, "caducado", "sin renovar")
            elif t.estado == "cancelando" and ahora > min(t.plazo, t.caduca):
                self._acabar(t, "cortado", t.motivo)
            elif t.estado == "esperando" and not t.escuchando and ahora - t.visto > self.aj.ttl_espera_s:
                self._acabar(t, "caducado", "nadie esperaba")
            elif t.estado in FINALES and ahora - t.fin > RETENER_FINALES_S:
                del self.turnos[t.id]
        if self.bloqueo.pausa_hasta is not None and time.time() >= self.bloqueo.pausa_hasta:
            self._reanudar()
        await self._avisar_cambio()

    # ---------- API ----------

    def crear(self, cliente: str, necesita, prioridad: str = "fondo", segundos: float = 60,
              aviso: bool = False) -> Turno:
        necesita = frozenset(necesita or ())
        if not cliente:
            raise ErrorPeticion("falta el cliente")
        if prioridad not in PRIORIDADES:
            raise ErrorPeticion(f"prioridad desconocida: {prioridad}")
        if not necesita:
            raise ErrorPeticion("hay que decir qué recursos necesita")
        if desconocidos := necesita - self.aj.recursos.keys():
            raise ErrorPeticion(f"recursos desconocidos: {', '.join(sorted(desconocidos))}")
        if self.bloqueo.motivo and prioridad != "fondo":
            raise Denegado(self.bloqueo.motivo)
        ahora = self.reloj()
        t = Turno(id=f"t{next(self._ids)}", cliente=cliente, necesita=necesita, prioridad=prioridad,
                  segundos=float(segundos), creado=ahora, aviso=aviso, visto=ahora)
        self.turnos[t.id] = t
        self._apuntar("pide", t)
        if aviso and self.avisador is not None and self.avisador.hace_falta(t, self):
            t.estado = "avisando"
            self._apuntar("aviso", t)
            asyncio.get_running_loop().create_task(self._avisar(t))
            return t
        self._repartir()
        return t

    async def _avisar(self, t: Turno):
        """Cuenta atrás en pantalla; si nadie la para, el turno pasa a la cola como cualquier otro."""
        try:
            r = await self.avisador.mostrar(t)
        except Exception as e:  # sin ventana, se sigue: el aviso es una cortesía
            r = "ok"
            self.historial.append({"t": time.time(), "evento": "aviso_fallido", "turno": t.id, "motivo": repr(e)})
        if t.estado != "avisando":
            return  # lo soltaron mientras tanto
        if r == "ok":
            t.estado, t.visto = "esperando", self.reloj()
            if self.bloqueo.motivo and t.prioridad != "fondo":
                self._acabar(t, "denegado", self.bloqueo.motivo)
            else:
                self._repartir()
        else:
            self._acabar(t, "denegado", r)  # "cancelado" | "pospuesto"
        await self._avisar_cambio()

    async def esperar(self, t: Turno, segundos: float) -> Turno:
        """Espera hasta que el turno cambia de estado o pasan `segundos`."""
        antes = t.estado
        t.escuchando += 1
        try:
            async with self._cambio:
                await asyncio.wait_for(self._cambio.wait_for(lambda: t.estado != antes), segundos)
        except TimeoutError:
            pass
        finally:
            t.escuchando -= 1
            t.visto = self.reloj()
        return t

    async def renovar(self, t: Turno, espera: float = 0) -> Turno:
        """Renueva y, si se pide, se queda escuchando (long-poll) hasta que cambie el estado: así el que tiene el
        turno se entera al momento de que se le corta. Vuelve a renovar al terminar."""
        if t.estado == "activo":
            t.caduca = self.reloj() + self.aj.ttl_s
            if espera > 0:
                await self.esperar(t, min(espera, self.aj.ttl_s / 2))
        if t.estado in ACTIVOS:
            t.caduca = self.reloj() + self.aj.ttl_s
        return t

    async def soltar(self, t: Turno):
        if t.estado in ACTIVOS:
            self._acabar(t, "terminado", "cortado a tiempo" if t.estado == "cancelando" else None)
        elif t.estado in ("esperando", "avisando"):
            self._acabar(t, "terminado", "dejó la cola")
        await self._avisar_cambio()

    async def pausar(self, minutos: float | None = None):
        self.bloqueo.pausa = True
        self.bloqueo.pausa_hasta = time.time() + minutos * 60 if minutos else None
        self.historial.append({"t": time.time(), "evento": "pausa", "minutos": minutos})
        self._bloquear()
        await self._avisar_cambio()

    async def reanudar(self):
        self._reanudar()
        await self._avisar_cambio()

    def _reanudar(self):
        if self.bloqueo.pausa:
            self.bloqueo.pausa = False
            self.bloqueo.pausa_hasta = None
            self.historial.append({"t": time.time(), "evento": "reanuda"})
            self._repartir()

    async def poner_juego(self, hay: bool, exe: str = ""):
        if hay == self.bloqueo.juego:
            return
        self.bloqueo.juego, self.bloqueo.juego_exe = hay, exe if hay else ""
        self.historial.append({"t": time.time(), "evento": "juego" if hay else "fin_juego", "motivo": exe or None})
        if hay:
            self._bloquear()
        else:
            self._repartir()
        await self._avisar_cambio()

    def poner_ajena(self, mib: int, total: int | None, programas: list[str]):
        self.ajena_mib, self.total_mib, self.ajena_programas = mib, total, programas
        self._repartir()  # puede haberse hecho sitio; si concede, el próximo tic avisa a quien espera

    def buscar(self, id: str) -> Turno | None:
        return self.turnos.get(id)

    def posicion(self, t: Turno) -> int | None:
        if t.estado != "esperando":
            return None
        cola = sorted((x for x in self.turnos.values() if x.estado == "esperando"), key=lambda x: (x.rango, x.creado))
        return cola.index(t) + 1

    def estado(self) -> dict:
        activos = [t for t in self.turnos.values() if t.estado in ACTIVOS]
        return {
            "bloqueo": self.bloqueo.motivo,
            "juego_exe": self.bloqueo.juego_exe or None,
            "pausa_hasta": self.bloqueo.pausa_hasta,
            "presupuesto_mib": self.aj.presupuesto_mib,
            "ajena_mib": self.ajena_mib,
            "en_uso_mib": self._mib(self._claves(activos)),
            "activos": [self.describir(t) for t in activos],
            "avisando": [self.describir(t) for t in self.turnos.values() if t.estado == "avisando"],
            "cola": [self.describir(t) for t in sorted(
                (x for x in self.turnos.values() if x.estado == "esperando"), key=lambda x: (x.rango, x.creado))],
            "historial": list(self.historial)[-50:],
        }

    def describir(self, t: Turno) -> dict:
        d = {"id": t.id, "cliente": t.cliente, "necesita": sorted(t.necesita), "prioridad": t.prioridad,
             "estado": t.estado, "segundos": t.segundos}
        ahora = self.reloj()
        if t.estado in ACTIVOS:
            d["caduca_en"] = round(t.caduca - ahora, 1)
            d["renovar_cada"] = round(self.aj.ttl_s / 3, 1)
            d["lleva"] = round(ahora - t.concedido, 1)
        if t.estado == "cancelando":
            d["cancelar"] = True
            d["plazo_en"] = round(t.plazo - ahora, 1)
        if t.estado == "esperando":
            d["posicion"] = self.posicion(t)
            if not self.bloqueo.motivo and self._falta_por_ajena(
                    [x for x in self.turnos.values() if x.estado in ACTIVOS], t):
                d["espera_vram"] = {"mib": self.ajena_mib, "programas": self.ajena_programas}
        if t.motivo:
            d["motivo"] = t.motivo
        return d

    # ---------- reparto ----------

    def _claves(self, turnos) -> set[tuple[str, str]]:
        """(dueño, recurso): los compartidos son de todos ("*"), los demás de cada programa."""
        return {("*" if self.aj.recursos[r].compartido else t.cliente, r) for t in turnos for r in t.necesita}

    def mib(self, recurso: str) -> int:
        """Lo que ocupa un recurso: el pico medido en sus últimas cargas o, si aún no se ha medido, el de los ajustes."""
        return self.medido(recurso) or self.aj.recursos[recurso].mib

    def _mib(self, claves) -> int:
        return sum(self.mib(r) for _, r in {("*" if self.aj.recursos[r].compartido else c, r)
                                                          for c, r in claves})

    def _cabe(self, turnos) -> bool:
        claves = self._claves(turnos)
        # Lo de uno solo cabe siempre; y los que usan solo parte de eso mismo no añaden nada.
        return self._mib(claves) <= self.aj.presupuesto_mib or any(self._claves([t]) == claves for t in turnos)

    def _falta_por_ajena(self, activos: list[Turno], t: Turno) -> bool:
        """Lo de fondo no entra si otros programas ya ocupan el sitio que necesita."""
        if t.prioridad != "fondo" or self.total_mib is None:
            return False
        claves = self._claves(activos)
        if self._claves([t]) <= claves:
            return False  # usa algo que ya está en marcha: no añade nada
        extra = self.ajena_mib - max(0, self.total_mib - self.aj.presupuesto_mib)
        return extra > self.aj.ajena_margen_mib and \
            self._mib(claves | self._claves([t])) + extra > self.aj.presupuesto_mib

    def _repartir(self):
        activos = [t for t in self.turnos.values() if t.estado in ACTIVOS]
        cola = sorted((t for t in self.turnos.values() if t.estado == "esperando"), key=lambda t: (t.rango, t.creado))
        if self.bloqueo.motivo:
            for t in cola:
                if t.prioridad != "fondo":
                    self._acabar(t, "denegado", self.bloqueo.motivo)
            return
        reservado: list[Turno] = []
        for t in cola:
            if self._falta_por_ajena(activos, t):
                continue
            if self._cabe(activos + reservado + [t]):
                self._conceder(t)
                activos.append(t)
                continue
            if t.prioridad == "fondo":
                continue  # espera sin reservar ni cortar
            # Lo que ya se está cortando se irá; si con eso basta, a esperar.
            quedan = [a for a in activos if a.estado == "activo"]
            if not self._cabe(quedan + reservado + [t]):
                victimas = []
                for v in sorted((a for a in quedan if a.rango > t.rango),
                                key=lambda a: (-a.rango, -(a.concedido or 0))):
                    victimas.append(v)
                    if self._cabe([a for a in quedan if a not in victimas] + reservado + [t]):
                        break
                else:
                    victimas = None  # ni cortando todo lo que puede cabe: espera a los de su nivel
                if victimas:
                    for v in victimas:
                        self._cancelar(v, f"cortado por {t.cliente} ({t.prioridad})")
            reservado.append(t)

    def _bloquear(self):
        for t in list(self.turnos.values()):
            if t.estado == "activo":
                self._cancelar(t, self.bloqueo.motivo)
        self._repartir()

    def _conceder(self, t: Turno):
        ahora = self.reloj()
        t.estado, t.concedido, t.caduca = "activo", ahora, ahora + self.aj.ttl_s
        self.ultimo_uso[t.cliente] = ahora
        self._apuntar("concede", t)

    def _cancelar(self, t: Turno, motivo: str):
        t.estado, t.motivo = "cancelando", motivo
        t.plazo = self.reloj() + self.aj.gracia_s
        self._apuntar("cancela", t, motivo)
        for cola in self.avisos.get(t.cliente, []):
            cola.put_nowait({"tipo": "cancela", "turno": t.id, "motivo": motivo})

    def _acabar(self, t: Turno, estado: str, motivo: str | None = None):
        if t.estado in ACTIVOS:
            self.ultimo_uso[t.cliente] = self.reloj()
        t.estado, t.fin = estado, self.reloj()
        if motivo:
            t.motivo = motivo
        self._apuntar(estado, t, motivo)
        if estado != "denegado":
            self._repartir()

    def _apuntar(self, evento: str, t: Turno, motivo: str | None = None):
        e = {"t": time.time(), "evento": evento, "turno": t.id, "cliente": t.cliente, "prioridad": t.prioridad,
             "necesita": sorted(t.necesita)}
        if motivo:
            e["motivo"] = motivo
        self.historial.append(e)
        self.al_cambiar()

    async def _avisar_cambio(self):
        async with self._cambio:
            self._cambio.notify_all()
