"""Gestor de VRAM con un Llama-Swap y un ComfyUI de mentira, y el canal de avisos con la librería cliente."""

import asyncio
import socket
import threading
import time

import pytest
from aiohttp import web

from gpuswap import cliente
from gpuswap.ajustes import Ajustes
from gpuswap.servidor import GESTOR, crear_app


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Falsos:
    """Llama-Swap y ComfyUI en un mismo puerto."""

    def __init__(self):
        self.llama: list[str] = []
        self.comfy_mib = 0
        self.descargas: list[str] = []

    def app(self):
        async def running(_):
            return web.json_response({"running": [{"model": m, "state": "ready"} for m in self.llama]})

        async def unload(r):
            m = r.match_info["m"]
            self.descargas.append(m)
            self.llama.remove(m)
            return web.Response(text="OK")

        async def stats(_):
            return web.json_response({"devices": [{"torch_vram_total": self.comfy_mib * 2**20}]})

        async def free(_):
            self.descargas.append("comfyui")
            self.comfy_mib = 0
            return web.Response()

        a = web.Application()
        a.add_routes([web.get("/running", running), web.post("/api/models/unload/{m}", unload),
                      web.get("/system_stats", stats), web.post("/free", free)])
        return a


class Servidores:
    def __init__(self):
        self.falsos = Falsos()
        self.puerto, pf = puerto_libre(), puerto_libre()
        aj = Ajustes(puerto=self.puerto, ttl_s=5, gracia_s=0.5, ttl_espera_s=5, tic_s=0.05, espera_http_s=1)
        self.aj = aj
        self.app = crear_app(aj, llama_swap=f"http://127.0.0.1:{pf}", comfyui=f"http://127.0.0.1:{pf}")
        self.url = f"http://127.0.0.1:{self.puerto}"
        self.lazo = asyncio.new_event_loop()
        self.runners = [web.AppRunner(self.app), web.AppRunner(self.falsos.app())]
        listo = threading.Event()

        def servir():
            asyncio.set_event_loop(self.lazo)
            for r, p in zip(self.runners, (self.puerto, pf)):
                self.lazo.run_until_complete(r.setup())
                self.lazo.run_until_complete(web.TCPSite(r, "127.0.0.1", p).start())
            listo.set()
            self.lazo.run_forever()

        self.hilo = threading.Thread(target=servir, daemon=True)
        self.hilo.start()
        listo.wait(5)

    @property
    def gestor(self):
        return self.app[GESTOR]

    def sondear(self):
        asyncio.run_coroutine_threadsafe(self.gestor.sondeo(), self.lazo).result(5)

    def cerrar(self):
        for r in self.runners:
            asyncio.run_coroutine_threadsafe(r.cleanup(), self.lazo).result(5)
        self.lazo.call_soon_threadsafe(self.lazo.stop)
        self.hilo.join(5)


@pytest.fixture
def s():
    x = Servidores()
    yield x
    x.cerrar()


def esperar(cond, limite=3.0):
    fin = time.monotonic() + limite
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_bonsai_ocioso_se_descarga_para_ace(s):
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("radio-slop", ["acestep"], "fondo", url=s.url):
        assert esperar(lambda: s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared"])


def test_bonsai_en_uso_no_se_toca(s):
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("radio-slop", ["bonsai"], "fondo", url=s.url):
        with cliente.turno("echo", ["bonsai", "libra"], "inmediata", url=s.url):
            time.sleep(0.5)
    assert s.falsos.descargas == []


def test_qwen4_es_su_propio_recurso(s):
    s.falsos.llama = ["strata-qwen4-35b-a3b-shared"]
    s.sondear()
    assert [c["recurso"] for c in s.gestor.estado()["cargados"]] == ["qwen4"]


def test_qwen4_con_libra_cabe_y_no_se_toca(s):
    s.falsos.llama = ["strata-qwen4-35b-a3b-shared"]
    s.sondear()
    with cliente.turno("radio-slop", ["qwen4"], "fondo", url=s.url):
        with cliente.turno("echo", ["qwen4", "libra"], "inmediata", url=s.url):
            time.sleep(0.5)
    assert s.falsos.descargas == []


def test_bonsai_ocioso_se_descarga_para_qwen4(s):
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("echo", ["qwen4"], "inmediata", url=s.url):
        assert esperar(lambda: s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared"])


def test_comfyui_se_suelta_para_bonsai(s):
    s.falsos.comfy_mib = 9000
    s.sondear()
    assert [c["recurso"] for c in s.gestor.estado()["cargados"]] == ["comfyui"]
    with cliente.turno("echo", ["bonsai"], "inmediata", url=s.url):
        assert esperar(lambda: s.falsos.descargas == ["comfyui"])


def test_cabe_no_descarga(s):
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("radio-slop", ["libra"], "fondo", url=s.url):
        time.sleep(0.5)
    assert s.falsos.descargas == []


def test_libra_de_echo_por_aviso(s):
    soltado = threading.Event()
    av = cliente.Avisos("echo", {"libra": soltado.set}, url=s.url)
    try:
        assert esperar(lambda: av._conectado)
        av.cargado("libra")
        assert esperar(lambda: any(c["cliente"] == "echo" for c in s.gestor.estado()["cargados"]))
        s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
        s.sondear()
        with cliente.turno("radio-slop", ["acestep"], "fondo", url=s.url):
            assert soltado.wait(3)
            assert esperar(lambda: s.gestor.estado()["cargados"] == [])
    finally:
        av.cerrar()


def test_libra_en_turno_no_se_pide(s):
    soltado = threading.Event()
    av = cliente.Avisos("echo", {"libra": soltado.set}, url=s.url)
    try:
        assert esperar(lambda: av._conectado)
        av.cargado("libra")
        with cliente.turno("echo", ["bonsai", "libra"], "inmediata", url=s.url):
            with cliente.turno("radio-slop", ["bonsai"], "fondo", url=s.url):
                time.sleep(0.5)
        assert not soltado.is_set()
    finally:
        av.cerrar()


def test_canal_cerrado_da_por_descargado(s):
    av = cliente.Avisos("echo", {"libra": lambda: None}, url=s.url)
    assert esperar(lambda: av._conectado)
    av.cargado("libra")
    assert esperar(lambda: s.gestor.estado()["cargados"] != [])
    av.cerrar()
    # El hilo sale al siguiente ping; aquí se fuerza cerrando el servidor de avisos desde el gestor
    s.gestor.desconectado("echo")
    assert s.gestor.estado()["cargados"] == []


def test_liberar(s):
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("radio-slop", ["bonsai"], "fondo", url=s.url):
        assert cliente.liberar(url=s.url) == []  # Bonsai está en uso: no se toca
    assert cliente.liberar(["bonsai"], url=s.url) == ["*/bonsai"]
    s.falsos.comfy_mib = 9000
    s.sondear()
    assert cliente.liberar(url=s.url) == ["*/comfyui"]
    assert s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared", "comfyui"]


def test_pausa_descarga_lo_de_los_clientes(s):
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("echo", ["bonsai"], "inmediata", url=s.url):
        pass  # Bonsai pasa a ser «nuestro»
    time.sleep(1.2)  # que el gestor lo marque
    cliente._llamar(s.url, "POST", "/pausa", {})
    assert esperar(lambda: s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared"])
    # Lo que el usuario cargue durante la pausa no se toca
    s.falsos.llama = ["llama-qwen3.5-4b"]
    s.sondear()
    time.sleep(1.2)
    assert s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared"]
    cliente._llamar(s.url, "DELETE", "/pausa")


def test_sin_gpuswap_avisos_y_liberar():
    url = f"http://127.0.0.1:{puerto_libre()}"
    av = cliente.Avisos("echo", {"libra": lambda: None}, url=url)
    av.cargado("libra")  # no falla
    av.cerrar()
    assert cliente.liberar(url=url) is None
    assert cliente.en_marcha(url) is False


def test_parar_mientras_espera(s):
    t1 = cliente.pedir("radio-slop", ["acestep"], "fondo", url=s.url)
    parar = threading.Event()
    threading.Timer(0.5, parar.set).start()
    with pytest.raises(cliente.Denegado) as e:
        cliente.pedir("anyone", ["comfyui"], "fondo", url=s.url, parar=parar)
    assert e.value.motivo == "parado"
    cliente.soltar(t1)


def test_sin_uso_se_descarga(s):
    s.aj.sin_uso_s = 1.0
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    time.sleep(2)
    assert s.falsos.descargas == []  # lo cargó el usuario (ningún turno lo ha usado): no se toca
    with cliente.turno("echo", ["bonsai"], "inmediata", url=s.url):
        time.sleep(2)
        assert s.falsos.descargas == []  # en uso: no se toca aunque pase el rato
    # Sin turnos: al rato se descarga
    assert esperar(lambda: s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared"], 4)


def test_suelto(s):
    s.aj.sin_uso_s = 60
    s.falsos.llama = ["llama-bonsai2.5-27b-ptq1-shared"]
    s.sondear()
    with cliente.turno("echo", ["bonsai"], "inmediata", url=s.url):
        time.sleep(1.2)
    # Echo lo acaba de usar: que Anyone lo suelte no lo descarga
    assert cliente.suelto("anyone", ["bonsai"], url=s.url) == []
    # Si es Echo quien lo suelta (y nadie más lo ha usado), fuera ya
    assert cliente.suelto("echo", ["bonsai"], url=s.url) == ["*/bonsai"]
    assert s.falsos.descargas == ["llama-bonsai2.5-27b-ptq1-shared"]
    assert cliente.suelto("echo", url=f"http://127.0.0.1:{puerto_libre()}") is None  # sin GPU Swap
