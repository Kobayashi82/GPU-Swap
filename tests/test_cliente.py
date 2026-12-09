"""Servidor HTTP de verdad (en un hilo) y la librería cliente, como la usarán los programas."""

import asyncio
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest
from aiohttp import web

from gpuswap import cliente
from gpuswap.ajustes import Ajustes
from gpuswap.servidor import crear_app


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def url():
    yield from servidor(ttl_s=1.5, gracia_s=0.5, ttl_espera_s=2, tic_s=0.05, espera_http_s=1)


@pytest.fixture
def url_real():
    """Con los tiempos de verdad (ttl 30 s, 3 s para soltar)."""
    yield from servidor()


APPS = {}  # url -> la app de aiohttp, para mirar dentro


def servidor(**kw):
    puerto = puerto_libre()
    aj = Ajustes(puerto=puerto, **kw)
    listo = threading.Event()
    lazo = asyncio.new_event_loop()
    runner = web.AppRunner(crear_app(aj, sondear=False))

    def servir():
        asyncio.set_event_loop(lazo)
        lazo.run_until_complete(runner.setup())
        lazo.run_until_complete(web.TCPSite(runner, "127.0.0.1", puerto).start())
        listo.set()
        lazo.run_forever()

    hilo = threading.Thread(target=servir, daemon=True)
    hilo.start()
    listo.wait(5)
    APPS[f"http://127.0.0.1:{puerto}"] = runner.app
    yield f"http://127.0.0.1:{puerto}"
    asyncio.run_coroutine_threadsafe(runner.cleanup(), lazo).result(5)
    lazo.call_soon_threadsafe(lazo.stop)
    hilo.join(5)


def llamar(url, metodo, ruta, datos=None):
    try:
        return 200, cliente._llamar(url, metodo, ruta, datos, timeout=5)
    except urllib.error.HTTPError as e:
        return e.code, cliente._leer(e)


def test_sin_gpuswap():
    with cliente.turno("echo", ["bonsai"], "inmediata", url=f"http://127.0.0.1:{puerto_libre()}") as t:
        assert t.sin_gpuswap and not t.cancelado()


def test_turno_simple(url):
    with cliente.turno("echo", ["bonsai", "libra"], "inmediata", segundos=5, url=url) as t:
        assert not t.sin_gpuswap
        e = llamar(url, "GET", "/estado")[1]
        assert [a["cliente"] for a in e["activos"]] == ["echo"]
        assert e["en_uso_mib"] == 10900
        time.sleep(2)  # más que el ttl: el hilo lo renueva
        assert llamar(url, "GET", f"/turno/{t.id}")[1]["estado"] == "activo"
    codigo, d = llamar(url, "GET", f"/turno/{t.id}")
    assert codigo == 410 and d["estado"] == "terminado"


def test_corte_de_lo_de_fondo(url):
    """Radio Slop compone con ACE-Step; llega Echo; Radio Slop se entera, suelta, y Echo entra."""
    orden = []

    def radio():
        with cliente.turno("radio-slop", ["acestep"], "fondo", url=url) as t:
            orden.append("radio empieza")
            assert t.esperar_cancelacion(5)
            orden.append(f"radio cortada: {t.motivo}")

    hilo = threading.Thread(target=radio)
    hilo.start()
    while not orden:
        time.sleep(0.05)
    with cliente.turno("echo", ["bonsai", "libra"], "inmediata", url=url):
        orden.append("echo entra")
    hilo.join(5)
    assert orden[0] == "radio empieza"
    assert orden[1].startswith("radio cortada: cortado por echo")
    assert orden[2] == "echo entra"


def test_fondo_espera_su_vez(url):
    """Lo de fondo espera más que un long-poll (espera_http_s=1) y entra cuando se suelta."""
    t1 = cliente.pedir("radio-slop", ["acestep"], "fondo", url=url)
    resultado = {}

    def anyone():
        inicio = time.monotonic()
        with cliente.turno("anyone", ["comfyui"], "fondo", url=url):
            resultado["espero"] = time.monotonic() - inicio

    hilo = threading.Thread(target=anyone)
    hilo.start()
    time.sleep(2.5)
    cliente.soltar(t1)
    hilo.join(5)
    assert resultado["espero"] >= 2.4


def test_espera_max(url):
    t1 = cliente.pedir("radio-slop", ["acestep"], "fondo", url=url)
    try:
        with pytest.raises(cliente.Denegado) as e:
            cliente.pedir("anyone", ["comfyui"], "fondo", url=url, espera_max=0.5)
        assert e.value.motivo == "espera"
        assert llamar(url, "GET", "/estado")[1]["cola"] == []
    finally:
        cliente.soltar(t1)


def test_pausa(url):
    assert llamar(url, "POST", "/pausa", {"minutos": None})[0] == 200
    with pytest.raises(cliente.Denegado) as e:
        cliente.pedir("echo", ["bonsai"], "inmediata", url=url)
    assert e.value.motivo == "pausa"
    assert llamar(url, "DELETE", "/pausa")[1]["bloqueo"] is None
    with cliente.turno("echo", ["bonsai"], "inmediata", url=url) as t:
        assert not t.sin_gpuswap


def test_peticiones_malas(url):
    assert llamar(url, "POST", "/turno", {"cliente": "x", "necesita": ["gpt5"]})[0] == 400
    assert llamar(url, "POST", "/turno", {"cliente": "x", "necesita": ["bonsai"], "prioridad": "ya"})[0] == 400
    assert llamar(url, "POST", "/turno/t999/renovar")[0] == 404
    req = urllib.request.Request(url + "/turno", b"no es json", method="POST",
                                 headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 400
    assert json.loads(urllib.request.urlopen(url + "/estado", timeout=5).read())["bloqueo"] is None


def test_aviso_de_corte_al_momento(url_real):
    """Con los tiempos reales, el que está de fondo se entera del corte enseguida, no al renovar."""
    t = cliente.pedir("radio-slop", ["acestep"], "fondo", url=url_real)
    try:
        time.sleep(0.3)  # que el hilo esté ya escuchando
        inicio = time.monotonic()
        echo = threading.Thread(target=lambda: cliente.soltar(
            cliente.pedir("echo", ["bonsai", "libra"], "inmediata", url=url_real)))
        echo.start()
        assert t.esperar_cancelacion(2)
        assert time.monotonic() - inicio < 1
    finally:
        cliente.soltar(t)
    echo.join(5)


def test_el_cliente_dice_su_pid_y_hay_historia(url):
    """El PID sirve para atribuirle sus procesos (y los de sus hijos) en el medidor."""
    import os

    from gpuswap.servidor import GESTOR
    t = cliente.pedir("echo", ["libra"], "rapida", 5, url=url)
    cliente.soltar(t)
    gestor = APPS[url][GESTOR]
    assert gestor.pids["echo"][0] == os.getpid()
    ctx = gestor.contexto()
    assert ctx["clientes"]["echo"][0] == os.getpid() and 8188 in ctx["puertos"]
    # Sin medidor (tests), la historia está vacía pero responde; olvidar medidas también.
    assert llamar(url, "GET", "/historia?desde=0") == (200, {"puntos": [], "nombres": {}})
    codigo, tam = llamar(url, "POST", "/medidas/olvidar", {"recurso": "qwen4"})
    assert codigo == 200 and tam["qwen4"]["medido"] is None and tam["qwen4"]["mib"] == tam["qwen4"]["ajuste"]
    assert llamar(url, "POST", "/medidas/olvidar", {"recurso": "nada"})[0] == 400
