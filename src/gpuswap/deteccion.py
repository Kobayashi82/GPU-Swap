"""Detección de juegos y de si hay alguien delante del PC (Windows, ctypes).

Juego = la ventana de delante ocupa su monitor entero (o Windows dice que hay una aplicación D3D a pantalla completa)
y su programa no está en la lista de excluidos (navegadores, reproductores, Echo…). También cuenta como juego
cualquier programa de la lista `juegos_siempre` que esté delante, aunque vaya en ventana.

El vigía lo mira cada segundo y aplica márgenes: el bloqueo empieza tras `juego_entrar_s` seguidos y dura mientras el
programa del juego siga abierto, aunque se pase al escritorio o a otra ventana; acaba `juego_salir_s` después de
cerrarlo. Los de `juegos_solo_delante` (y los de Windows) solo bloquean mientras están delante.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger("gpuswap.deteccion")

# SHQueryUserNotificationState
QUNS_NOT_PRESENT, QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE = 1, 2, 3, 4
CLASES_ESCRITORIO = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

# De Windows: pueden ocupar la pantalla, pero siguen abiertos siempre. No se espera a que se cierren.
DE_WINDOWS = {"lockapp.exe", "logonui.exe", "searchhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
              "textinputhost.exe", "gamebar.exe", "explorer.exe", "applicationframehost.exe"}


@dataclass
class Delante:
    exe: str  # nombre del programa, en minúsculas ("game.exe"); "" si no se sabe
    completa: bool  # su ventana ocupa el monitor entero
    estado: int  # SHQueryUserNotificationState
    pid: int = 0  # su proceso; 0 si no se sabe


def es_juego(d: Delante, excluir: set[str], siempre: set[str]) -> bool:
    if d.exe in siempre:
        return True
    if d.exe in excluir:
        return False
    return d.completa or d.estado == QUNS_RUNNING_D3D_FULL_SCREEN


if sys.platform == "win32":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32")

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong

    def _pid(hwnd) -> int:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def _exe(pid: int) -> str:
        """El programa de ese proceso; "" si no se sabe o si ya ha acabado."""
        h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            # Un proceso acabado sigue existiendo mientras otro (Steam) lo tenga cogido: 259 es «en marcha».
            fin = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(h, ctypes.byref(fin)) and fin.value != 259:
                return ""
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return os.path.basename(buf.value).lower()
            return ""
        finally:
            kernel32.CloseHandle(h)

    def delante() -> Delante:
        estado = ctypes.c_int(0)
        shell32.SHQueryUserNotificationState(ctypes.byref(estado))
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return Delante("", False, estado.value)
        clase = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, clase, 256)
        if clase.value in CLASES_ESCRITORIO:
            return Delante("explorer.exe", False, estado.value)
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
        m = mi.rcMonitor
        completa = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
        pid = _pid(hwnd)
        return Delante(_exe(pid), completa, estado.value, pid)

    def sigue_abierto(pid: int, exe: str) -> bool:
        return _exe(pid) == exe  # con el nombre: Windows reutiliza los números de proceso

    def segundos_inactivo() -> float:
        li = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
        if not user32.GetLastInputInfo(ctypes.byref(li)):
            return 0.0
        return ((kernel32.GetTickCount64() & 0xFFFFFFFF) - li.dwTime) % 2**32 / 1000
else:  # pragma: no cover - solo Windows
    def delante() -> Delante:
        return Delante("", False, 0)

    def sigue_abierto(pid: int, exe: str) -> bool:
        return False

    def segundos_inactivo() -> float:
        return 0.0


class Vigia:
    """Mira cada segundo si hay un juego y se lo dice al árbitro, con márgenes de entrada y salida."""

    def __init__(self, arbitro, ajustes, detector=None, abierto=None):
        self.arb, self.aj = arbitro, ajustes
        self.detector = detector or delante
        self.abierto = abierto or sigue_abierto
        self.abiertos: dict[int, str] = {}  # juegos ya confirmados que siguen abiertos: proceso -> programa
        self.visto_juego: float | None = None  # desde cuándo hay juego delante (sin confirmar)
        self.visto_libre: float | None = None  # desde cuándo no lo hay (con el bloqueo puesto)
        self.ultimo: Delante | None = None
        self.juego_exe = ""
        self._tarea: asyncio.Task | None = None

    async def arrancar(self):
        self._tarea = asyncio.create_task(self._ciclo())

    async def parar(self):
        if self._tarea:
            self._tarea.cancel()
            try:
                await self._tarea
            except asyncio.CancelledError:
                pass

    async def _ciclo(self):
        while True:
            try:
                await self.mirar()
            except Exception:
                log.exception("fallo al mirar si hay un juego")
            await asyncio.sleep(1.0)

    async def mirar(self, ahora: float | None = None):
        ahora = time.monotonic() if ahora is None else ahora
        if not self.aj.juegos_auto:
            if self.arb.bloqueo.juego:
                await self.arb.poner_juego(False)
            self.abiertos.clear()
            return
        antes, d = self.ultimo, self.detector()
        self.ultimo = d
        excluir, siempre, solo_delante = ({x.lower() for x in l} for l in (
            self.aj.juegos_excluir, self.aj.juegos_siempre, self.aj.juegos_solo_delante))
        no_esperar = (excluir - siempre) | solo_delante | DE_WINDOWS
        juego = es_juego(d, excluir, siempre)
        if not juego or (antes and antes.pid != d.pid):
            self.visto_juego = None
        if juego:
            self.visto_juego = ahora if self.visto_juego is None else self.visto_juego
            if ahora - self.visto_juego >= self.aj.juego_entrar_s:
                # Sin ventana completa (solo lo dice Windows) puede ser un panel encima del juego: no se apunta.
                if d.pid and d.exe and d.exe not in no_esperar and (d.completa or d.exe in siempre):
                    self.abiertos[d.pid] = d.exe
                if not self.arb.bloqueo.juego:
                    self.juego_exe = d.exe
                    log.info("juego delante: %s", d.exe or "?")
                    await self.arb.poner_juego(True, d.exe)
        self.abiertos = {p: e for p, e in self.abiertos.items() if e not in no_esperar and self.abierto(p, e)}
        if not self.arb.bloqueo.juego:
            return
        if self.abiertos and self.juego_exe not in self.abiertos.values():  # se cerró uno y queda otro
            self.juego_exe = self.arb.bloqueo.juego_exe = next(iter(self.abiertos.values()))
        if juego or self.abiertos:
            self.visto_libre = None
            return
        self.visto_libre = ahora if self.visto_libre is None else self.visto_libre
        if ahora - self.visto_libre >= self.aj.juego_salir_s:
            log.info("se acabó el juego (%s)", self.juego_exe or "?")
            self.juego_exe = ""
            self.visto_libre = None
            await self.arb.poner_juego(False)
