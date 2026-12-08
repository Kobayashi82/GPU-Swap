"""Icono en la bandeja del sistema: un semáforo con el estado y el interruptor de pausa.

- Verde: libre. Azul: algún programa tiene la GPU. Naranja: en pausa. Rojo: juego.
- Clic: pausar / reanudar. Menú: abrir la página, pausar 30 min / 1 h / 2 h, reanudar, cerrar GPU Swap.
pystray va en su propio hilo; lo que cambia el estado se manda al bucle de asyncio del servidor.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import webbrowser

from PIL import Image, ImageDraw

log = logging.getLogger("gpuswap.bandeja")

COLORES = {"libre": "#3fb950", "ocupada": "#4493f8", "pausa": "#f5a524", "juego": "#f85149"}
TEXTOS = {
    "es": {"libre": "libre", "ocupada": "en uso: {q}", "pausa": "en pausa", "pausa_hasta": "en pausa hasta las {h}",
           "juego": "juego: {q}", "abrir": "Abrir GPU Swap", "pausar": "Pausar", "reanudar": "Reanudar",
           "p30": "Pausar 30 min", "p60": "Pausar 1 hora", "p120": "Pausar 2 horas", "cerrar": "Cerrar GPU Swap"},
    "en": {"libre": "free", "ocupada": "in use: {q}", "pausa": "paused", "pausa_hasta": "paused until {h}",
           "juego": "game: {q}", "abrir": "Open GPU Swap", "pausar": "Pause", "reanudar": "Resume",
           "p30": "Pause 30 min", "p60": "Pause 1 hour", "p120": "Pause 2 hours", "cerrar": "Close GPU Swap"},
}


def dibujar(estado: str) -> Image.Image:
    """Un semáforo pequeño: la luz del estado encendida, las otras apagadas."""
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((14, 2, 50, 62), radius=10, fill="#1f2329", outline="#5b6270", width=2)
    luces = [("juego", 13), ("pausa", 32), ("libre", 51)]
    encendida = {"juego": "juego", "pausa": "pausa", "libre": "libre", "ocupada": "libre"}[estado]
    for nombre, y in luces:
        color = COLORES["ocupada" if estado == "ocupada" and nombre == "libre" else nombre]
        d.ellipse((22, y - 8, 42, y + 8), fill=color if nombre == encendida else "#3a3f47")
    return im


class Bandeja:
    def __init__(self, arbitro, ajustes, lazo: asyncio.AbstractEventLoop, url: str):
        self.arb, self.aj, self.lazo, self.url = arbitro, ajustes, lazo, url
        self.icono = None
        self._estado = None

    def _t(self, k):
        return TEXTOS.get(self.aj.idioma, TEXTOS["es"])[k]

    def estado(self) -> tuple[str, str]:
        b = self.arb.bloqueo
        if b.juego:
            return "juego", self._t("juego").format(q=b.juego_exe or "?")
        if b.pausa:
            if b.pausa_hasta:
                import time
                return "pausa", self._t("pausa_hasta").format(h=time.strftime("%H:%M", time.localtime(b.pausa_hasta)))
            return "pausa", self._t("pausa")
        activos = sorted({t.cliente for t in self.arb.turnos.values() if t.estado in ("activo", "cancelando")})
        if activos:
            return "ocupada", self._t("ocupada").format(q=", ".join(activos))
        return "libre", self._t("libre")

    def arrancar(self):
        threading.Thread(target=self._correr, daemon=True, name="bandeja").start()

    def _correr(self):
        import pystray
        from pystray import Menu, MenuItem as Item

        def hacer(coro):
            asyncio.run_coroutine_threadsafe(coro, self.lazo)

        def alternar(_i=None, _it=None):
            hacer(self.arb.reanudar() if self.arb.bloqueo.pausa else self.arb.pausar())

        def pausar(m):
            return lambda _i, _it: hacer(self.arb.pausar(m))

        def cerrar(i, _it):
            log.info("cerrado desde la bandeja")
            i.stop()
            os._exit(0)

        menu = Menu(
            Item(lambda _i: "GPU Swap: " + self.estado()[1], None, enabled=False),
            Item(self._t("abrir"), lambda _i, _it: webbrowser.open(self.url)),
            Menu.SEPARATOR,
            Item(lambda _i: self._t("reanudar") if self.arb.bloqueo.pausa else self._t("pausar"), alternar,
                 default=True),
            Item(self._t("p30"), pausar(30)),
            Item(self._t("p60"), pausar(60)),
            Item(self._t("p120"), pausar(120)),
            Menu.SEPARATOR,
            Item(self._t("cerrar"), cerrar),
        )
        e, texto = self.estado()
        self._estado = e
        self.icono = pystray.Icon("gpuswap", dibujar(e), "GPU Swap: " + texto, menu)
        self.icono.run()

    def actualizar(self):
        """Lo llama el servidor cada segundo: cambia la luz y el texto si ha cambiado algo."""
        if self.icono is None:
            return
        e, texto = self.estado()
        try:
            if e != self._estado:
                self._estado = e
                self.icono.icon = dibujar(e)
            titulo = "GPU Swap: " + texto
            if self.icono.title != titulo:
                self.icono.title = titulo
        except Exception:
            log.debug("no se ha podido actualizar el icono", exc_info=True)
