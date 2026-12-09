"""Cliente de GPU Swap. Un solo archivo, sin dependencias: se puede copiar tal cual a cada programa.

    from gpuswap_cliente import turno, Denegado

    with turno("radio-slop", ["bonsai"], prioridad="fondo", segundos=100) as t:
        for trozo in escribir_dialogo():
            if t.cancelado():          # GPU Swap pide soltar la GPU: parar y repetir más tarde
                break

- Si GPU Swap no está en marcha, el bloque se ejecuta igual (t.sin_gpuswap es True) y nunca se cancela.
- Si la GPU está bloqueada (juego o pausa) y la prioridad no puede esperar, lanza Denegado("juego"|"pausa").
- Con aviso=True, si hay alguien delante del PC sale una cuenta atrás en pantalla antes de dar el turno; si la
  paran, Denegado("cancelado") o Denegado("pospuesto").
  Lo de fondo espera hasta que se pueda (o hasta `espera_max` segundos: entonces lanza Denegado("espera")).
- Mientras dura el bloque, un hilo renueva el turno (escuchando: el aviso de corte llega al momento). Si GPU Swap
  lo corta, t.cancelado() pasa a True y hay unos segundos (3) para salir del bloque; al salir se suelta solo.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager

URL = "http://127.0.0.1:8095"


class Denegado(Exception):
    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


class Turno:
    def __init__(self, datos: dict | None, url: str):
        self.datos = datos or {}
        self.id: str | None = self.datos.get("id")
        self.sin_gpuswap = datos is None
        self.motivo: str | None = None
        self._url = url
        self._cancelado = threading.Event()
        self._fin = threading.Event()

    def cancelado(self) -> bool:
        return self._cancelado.is_set()

    def esperar_cancelacion(self, segundos: float | None = None) -> bool:
        return self._cancelado.wait(segundos)

    def _renovar(self, escucha: float):
        """Renueva escuchando (long-poll): GPU Swap contesta al momento si corta el turno."""
        while not self._fin.is_set():
            try:
                d = _llamar(self._url, "POST", f"/turno/{self.id}/renovar", {"espera": escucha}, timeout=escucha + 10)
                if d.get("cancelar"):
                    self.motivo = d.get("motivo")
                    self._cancelado.set()
                    return
            except urllib.error.HTTPError as e:  # 404/409/410: ya no es nuestro
                if not self._fin.is_set():
                    self.motivo = _leer(e).get("motivo") or f"HTTP {e.code}"
                    self._cancelado.set()
                return
            except OSError:
                self._fin.wait(2)  # GPU Swap caído un momento: se sigue, y se vuelve a intentar


def _leer(e: urllib.error.HTTPError) -> dict:
    try:
        return json.loads(e.read() or b"{}")
    except (ValueError, OSError):
        return {}


def _llamar(url: str, metodo: str, ruta: str, datos: dict | None = None, timeout: float = 30) -> dict:
    cuerpo = json.dumps(datos).encode() if datos is not None else None
    req = urllib.request.Request(url + ruta, cuerpo, method=metodo,
                                 headers={"Content-Type": "application/json"} if cuerpo else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        texto = r.read()
        return json.loads(texto) if texto else {}


def pedir(cliente: str, necesita: list[str], prioridad: str = "fondo", segundos: float = 60, *,
          url: str = URL, espera_max: float | None = None, aviso: bool = False,
          parar: threading.Event | None = None) -> Turno:
    """Pide turno y espera a tenerlo. Hay que soltarlo con soltar(t) (o usar `with turno(...)`).
    parar: si se activa mientras espera, deja la cola y lanza Denegado("parado")."""
    tramo = 5.0 if parar is not None else 20.0
    limite = None if espera_max is None else time.monotonic() + espera_max
    espera = tramo if limite is None else max(0.0, min(tramo, espera_max))
    try:
        d = _llamar(url, "POST", "/turno", {"cliente": cliente, "necesita": list(necesita), "prioridad": prioridad,
                                            "segundos_estimados": segundos, "aviso": aviso, "espera": espera,
                                            "pid": os.getpid()},
                    timeout=espera + 10)
    except urllib.error.HTTPError as e:
        d = _leer(e)
        if e.code == 409:
            raise Denegado(d.get("denegado", "denegado")) from None
        raise
    except OSError:
        return Turno(None, url)  # sin GPU Swap: adelante
    while d.get("estado") in ("esperando", "avisando"):
        if parar is not None and parar.is_set():
            soltar(Turno(d, url))
            raise Denegado("parado")
        if limite is not None and time.monotonic() >= limite:
            soltar(Turno(d, url))
            raise Denegado("espera")
        espera = tramo if limite is None else max(0.0, min(tramo, limite - time.monotonic()))
        try:
            d = _llamar(url, "POST", f"/turno/{d['id']}/esperar", {"espera": espera}, timeout=espera + 10)
        except urllib.error.HTTPError as e:
            d = _leer(e)
            if e.code == 409:
                raise Denegado(d.get("denegado", "denegado")) from None
            raise Denegado(d.get("motivo") or d.get("estado") or f"HTTP {e.code}") from None
        except OSError:
            return Turno(None, url)  # GPU Swap se ha caído mientras esperábamos: adelante
    t = Turno(d, url)
    threading.Thread(target=t._renovar, args=(float(d.get("renovar_cada", 10)),), daemon=True,
                     name=f"gpuswap-{t.id}").start()
    return t


def soltar(t: Turno):
    t._fin.set()
    if t.sin_gpuswap or not t.id:
        return
    try:
        _llamar(t._url, "DELETE", f"/turno/{t.id}", timeout=5)
    except OSError:
        pass  # si no se puede avisar, caducará solo


@contextmanager
def turno(cliente: str, necesita: list[str], prioridad: str = "fondo", segundos: float = 60, *,
          url: str = URL, espera_max: float | None = None, aviso: bool = False,
          parar: threading.Event | None = None):
    t = pedir(cliente, necesita, prioridad, segundos, url=url, espera_max=espera_max, aviso=aviso, parar=parar)
    try:
        yield t
    finally:
        soltar(t)


def liberar(recursos: list[str] | None = None, *, url: str = URL) -> list[str] | None:
    """Pide a GPU Swap que descargue esos recursos (o todos) si ningún turno los usa. None si no está en marcha."""
    try:
        return _llamar(url, "POST", "/liberar", {"recursos": recursos}, timeout=15).get("descargados", [])
    except OSError:
        return None


def suelto(cliente: str, recursos: list[str] | None = None, *, url: str = URL) -> list[str] | None:
    """Avisa de que este programa no necesitará esos recursos (o ninguno) en un rato: GPU Swap los descarga si
    nadie más los usa ni los espera. Devuelve lo descargado; None si GPU Swap no está en marcha."""
    try:
        return _llamar(url, "POST", "/suelto", {"cliente": cliente, "recursos": recursos}, timeout=15).get(
            "descargados", [])
    except OSError:
        return None


def en_marcha(url: str = URL) -> bool:
    try:
        _llamar(url, "GET", "/estado", timeout=2)
        return True
    except OSError:
        return False


class Avisos:
    """Canal de avisos de un programa que carga recursos por su cuenta (el Libra de Echo…).

        avisos = Avisos("echo", {"libra": soltar_libra})   # soltar_libra() descarga y vuelve
        avisos.cargado("libra")                             # al cargarlo
        avisos.cargado("libra", False)                      # al soltarlo por su cuenta

    GPU Swap manda "suelta libra" cuando necesita sitio; la función se llama en el hilo del canal. Si GPU Swap no
    está en marcha, no pasa nada: se reintenta conectar cada pocos segundos.
    """

    def __init__(self, cliente: str, al_soltar: dict, url: str = URL):
        self.cliente, self.al_soltar, self.url = cliente, dict(al_soltar), url
        self.cargados: set[str] = set()
        self._fin = threading.Event()
        self._bloqueo = threading.Lock()
        self._conectado = False
        threading.Thread(target=self._bucle, daemon=True, name=f"gpuswap-avisos-{cliente}").start()

    def cargado(self, recurso: str, si: bool = True):
        with self._bloqueo:
            (self.cargados.add if si else self.cargados.discard)(recurso)
        if self._conectado:
            threading.Thread(target=self._decir, args=(recurso, si), daemon=True).start()

    def cerrar(self):
        self._fin.set()

    def _decir(self, recurso: str, si: bool):
        try:
            _llamar(self.url, "POST", "/cargado", {"cliente": self.cliente, "recurso": recurso, "cargado": si,
                                                    "pid": os.getpid()},
                    timeout=5)
        except OSError:
            pass

    def _bucle(self):
        from urllib.parse import quote
        while not self._fin.is_set():
            try:
                with urllib.request.urlopen(f"{self.url}/avisos?cliente={quote(self.cliente)}&pid={os.getpid()}", timeout=40) as r:
                    self._conectado = True
                    with self._bloqueo:
                        ya = list(self.cargados)
                    for recurso in ya:  # GPU Swap pudo reiniciarse: que sepa lo que tenemos
                        self._decir(recurso, True)
                    for linea in r:
                        if self._fin.is_set():
                            return
                        if linea.startswith(b"data: "):
                            self._aviso(json.loads(linea[6:]))
            except (OSError, ValueError):
                pass
            self._conectado = False
            self._fin.wait(3)

    def _aviso(self, msg: dict):
        if msg.get("tipo") != "suelta":
            return
        recurso = msg.get("recurso")
        fn = self.al_soltar.get(recurso)
        if fn is None:
            return
        try:
            fn()
        finally:
            self.cargado(recurso, False)
