"""Aviso en pantalla antes de usar la GPU (para los clientes que lo piden, como Anyone).

Una ventanita sin foco (no roba el teclado a un juego o a lo que estés escribiendo), siempre encima y algo
transparente, en la esquina de abajo a la derecha, con una cuenta atrás: si nadie hace nada, adelante; «Cancelar» o
«Posponer» la paran. Se muestra en un proceso aparte (`python -m gpuswap.aviso`), que escribe el resultado en su salida:
ok | cancelado | pospuesto.

Solo se avisa si hay alguien delante del PC (ratón o teclado en los últimos `aviso_presencia_s`) y si ese programa no
ha usado la GPU en los últimos `aviso_tras_min` (si ya estaba trabajando hace un momento, no tiene sentido avisar).
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from gpuswap import deteccion

NOMBRES = {"anyone": "Anyone", "echo": "Echo", "radio-slop": "Radio Slop"}
TEXTOS = {
    "es": {"titulo": "GPU Swap", "va": "{c} va a usar la gráfica", "en": "en {n} s", "cancelar": "Cancelar",
           "posponer": "Posponer {m} min"},
    "en": {"titulo": "GPU Swap", "va": "{c} is about to use the GPU", "en": "in {n} s", "cancelar": "Cancel",
           "posponer": "Snooze {m} min"},
}


class Avisador:
    def __init__(self, ajustes, presencia=deteccion.segundos_inactivo):
        self.aj = ajustes
        self.presencia = presencia

    def hace_falta(self, t, arbitro) -> bool:
        if self.presencia() > self.aj.aviso_presencia_s:
            return False  # no hay nadie delante: a nadie molesta
        ultimo = arbitro.ultimo_uso.get(t.cliente)
        return ultimo is None or arbitro.reloj() - ultimo > self.aj.aviso_tras_min * 60

    async def mostrar(self, t) -> str:
        p = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "gpuswap.aviso", "--cliente", t.cliente, "--segundos", str(self.aj.aviso_s),
            "--idioma", self.aj.idioma, "--posponer", str(int(self.aj.aviso_posponer_min)),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            salida, _ = await asyncio.wait_for(p.communicate(), self.aj.aviso_s + 30)
        except TimeoutError:
            p.kill()
            return "ok"
        r = salida.decode(errors="replace").strip().splitlines()
        return r[-1] if r and r[-1] in ("ok", "cancelado", "pospuesto") else "ok"


def ventana(cliente: str, segundos: int, idioma: str, posponer: int) -> str:
    import tkinter as tk

    tx = TEXTOS.get(idioma, TEXTOS["es"])
    resultado = {"r": "ok"}
    raiz = tk.Tk()
    raiz.overrideredirect(True)
    raiz.attributes("-topmost", True)
    raiz.attributes("-alpha", 0.94)
    fondo, borde, texto, tenue, acento = "#16181d", "#2c313a", "#e8eaed", "#9aa0a6", "#f5a524"
    raiz.configure(bg=borde)
    marco = tk.Frame(raiz, bg=fondo, padx=16, pady=12)
    marco.pack(padx=1, pady=1)
    tk.Label(marco, text="🚦 " + tx["titulo"], bg=fondo, fg=tenue, font=("Segoe UI", 9)).pack(anchor="w")
    tk.Label(marco, text=tx["va"].format(c=NOMBRES.get(cliente, cliente)), bg=fondo, fg=texto,
             font=("Segoe UI Semibold", 12)).pack(anchor="w", pady=(2, 0))
    cuenta = tk.Label(marco, text=tx["en"].format(n=segundos), bg=fondo, fg=acento, font=("Segoe UI", 10))
    cuenta.pack(anchor="w")
    barra = tk.Canvas(marco, width=280, height=4, bg=borde, highlightthickness=0)
    barra.pack(pady=(8, 10))
    relleno = barra.create_rectangle(0, 0, 280, 4, fill=acento, width=0)
    botones = tk.Frame(marco, bg=fondo)
    botones.pack(fill="x")

    def salir(r):
        resultado["r"] = r
        raiz.destroy()

    def boton(txt, r):
        b = tk.Label(botones, text=txt, bg=borde, fg=texto, font=("Segoe UI", 10), padx=12, pady=4, cursor="hand2")
        b.bind("<Button-1>", lambda _e: salir(r))
        b.bind("<Enter>", lambda _e: b.configure(bg="#3a404b"))
        b.bind("<Leave>", lambda _e: b.configure(bg=borde))
        return b

    boton(tx["posponer"].format(m=posponer), "pospuesto").pack(side="right")
    boton(tx["cancelar"], "cancelado").pack(side="right", padx=(0, 8))

    raiz.update_idletasks()
    w, h = raiz.winfo_reqwidth(), raiz.winfo_reqheight()
    x0, y0, x1, y1 = _area_trabajo()
    raiz.geometry(f"+{x1 - w - 16}+{y1 - h - 16}")
    _sin_foco(raiz)

    total_ms = segundos * 1000
    inicio = [None]

    def paso():
        import time
        if inicio[0] is None:
            inicio[0] = time.monotonic()
        quedan = max(0.0, total_ms / 1000 - (time.monotonic() - inicio[0]))
        cuenta.configure(text=tx["en"].format(n=int(quedan + 0.999)))
        barra.coords(relleno, 0, 0, 280 * quedan / (total_ms / 1000), 4)
        if quedan <= 0:
            salir("ok")
        else:
            raiz.after(50, paso)

    paso()
    raiz.mainloop()
    return resultado["r"]


def _area_trabajo():
    """El área de trabajo del monitor principal (sin la barra de tareas)."""
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
        return r.left, r.top, r.right, r.bottom
    except Exception:
        return 0, 0, 1920, 1040


def _sin_foco(raiz):
    """WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW: no quita el foco ni sale en la barra de tareas."""
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(raiz.winfo_id())
        gwl_exstyle = -20
        estilo = ctypes.windll.user32.GetWindowLongW(hwnd, gwl_exstyle)
        ctypes.windll.user32.SetWindowLongW(hwnd, gwl_exstyle, estilo | 0x08000000 | 0x00000080)
    except Exception:
        pass


def main():
    p = argparse.ArgumentParser(prog="gpuswap.aviso")
    p.add_argument("--cliente", required=True)
    p.add_argument("--segundos", type=int, default=10)
    p.add_argument("--idioma", default="es")
    p.add_argument("--posponer", type=int, default=30)
    a = p.parse_args()
    print(ventana(a.cliente, a.segundos, a.idioma, a.posponer), flush=True)


if __name__ == "__main__":
    main()
