"""Juegos (vigía con márgenes), aviso en pantalla (con un avisador falso), ajustes y página."""

import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from gpuswap import ajustes as ajustes_mod
from gpuswap.ajustes import Ajustes
from gpuswap.deteccion import QUNS_RUNNING_D3D_FULL_SCREEN, Delante, Vigia, es_juego
from gpuswap.nucleo import Arbitro
from gpuswap.servidor import crear_app

EXCLUIR = {"chrome.exe", "electron.exe"}


def test_es_juego():
    assert es_juego(Delante("game.exe", True, 0), EXCLUIR, set())
    assert not es_juego(Delante("game.exe", False, 5), EXCLUIR, set())
    assert es_juego(Delante("game.exe", False, QUNS_RUNNING_D3D_FULL_SCREEN), EXCLUIR, set())
    assert not es_juego(Delante("chrome.exe", True, 0), EXCLUIR, set())  # vídeo a pantalla completa
    assert not es_juego(Delante("electron.exe", True, QUNS_RUNNING_D3D_FULL_SCREEN), EXCLUIR, set())  # Echo
    assert es_juego(Delante("minecraft.exe", False, 5), EXCLUIR, {"minecraft.exe"})


class Falso:
    def __init__(self):
        self.d = Delante("code.exe", False, 5)

    def __call__(self):
        return self.d


async def test_vigia_con_margenes():
    aj = Ajustes(juego_entrar_s=3, juego_salir_s=20)
    arb = Arbitro(aj)
    det = Falso()
    v = Vigia(arb, aj, det)
    await v.mirar(0)
    assert not arb.bloqueo.juego
    det.d = Delante("game.exe", True, 3)
    await v.mirar(10)
    await v.mirar(12)
    assert not arb.bloqueo.juego  # aún no han pasado 3 s
    await v.mirar(13)
    assert arb.bloqueo.juego and arb.bloqueo.juego_exe == "game.exe"
    det.d = Delante("explorer.exe", False, 5)  # alt-tab un momento
    await v.mirar(20)
    det.d = Delante("game.exe", True, 3)
    await v.mirar(25)
    det.d = Delante("explorer.exe", False, 5)
    await v.mirar(30)
    await v.mirar(49)
    assert arb.bloqueo.juego  # 19 s sin juego
    await v.mirar(50)
    assert not arb.bloqueo.juego


async def test_bloquea_mientras_el_juego_siga_abierto():
    aj = Ajustes(juego_entrar_s=3, juego_salir_s=20)
    arb, det, vivos = Arbitro(aj), Falso(), {7, 8, 9}
    v = Vigia(arb, aj, det, lambda pid, exe: pid in vivos)
    escritorio = Delante("explorer.exe", False, 5, 1)
    det.d = Delante("game.exe", True, 3, 7)
    await v.mirar(0)
    await v.mirar(3)
    det.d = escritorio
    await v.mirar(10)
    await v.mirar(5000)
    assert arb.bloqueo.juego  # en segundo plano, pero abierto
    det.d = Delante("otro.exe", True, 3, 8)  # otro juego, con el primero aún abierto
    await v.mirar(5001)
    await v.mirar(5004)
    det.d = escritorio
    vivos.discard(7)
    await v.mirar(5100)
    assert arb.bloqueo.juego and arb.bloqueo.juego_exe == "otro.exe"
    vivos.discard(8)
    await v.mirar(5200)
    await v.mirar(5219)
    assert arb.bloqueo.juego
    await v.mirar(5220)
    assert not arb.bloqueo.juego


async def test_solo_delante_y_excluir_sobre_la_marcha():
    aj = Ajustes(juego_entrar_s=3, juego_salir_s=20)
    arb, det = Arbitro(aj), Falso()
    v = Vigia(arb, aj, det, lambda pid, exe: True)  # nunca se cierran
    for t0, exe in ((0, "telegram.exe"), (1000, "visor.exe")):
        det.d = Delante(exe, True, 2, 7)
        await v.mirar(t0)
        await v.mirar(t0 + 3)
        assert arb.bloqueo.juego
        det.d = Delante("explorer.exe", False, 5, 1)
        await v.mirar(t0 + 10)
        await v.mirar(t0 + 30)
        assert arb.bloqueo.juego == (exe == "visor.exe")
    aj.juegos_excluir = [*aj.juegos_excluir, "visor.exe"]  # desde la página: deja de bloquear
    await v.mirar(1040)
    await v.mirar(1060)
    assert not arb.bloqueo.juego


async def test_vigia_apagado():
    aj = Ajustes(juegos_auto=False)
    arb = Arbitro(aj)
    det = Falso()
    det.d = Delante("game.exe", True, 3)
    v = Vigia(arb, aj, det)
    for s in range(10):
        await v.mirar(s)
    assert not arb.bloqueo.juego


class AvisadorFalso:
    def __init__(self, respuesta="ok", presente=True):
        self.respuesta, self.presente, self.mostrados = respuesta, presente, []

    def hace_falta(self, t, arb):
        from gpuswap.aviso import Avisador
        return Avisador(arb.aj, presencia=lambda: 0 if self.presente else 9999).hace_falta(t, arb)

    async def mostrar(self, t):
        self.mostrados.append(t.cliente)
        await asyncio.sleep(0.05)
        return self.respuesta


async def test_aviso_ok_y_luego_turno():
    arb = Arbitro(Ajustes())
    arb.avisador = AvisadorFalso("ok")
    t = arb.crear("anyone", ["bonsai"], "fondo", aviso=True)
    assert t.estado == "avisando"
    await arb.esperar(t, 1)
    assert t.estado == "activo"
    assert arb.avisador.mostrados == ["anyone"]


@pytest.mark.parametrize("respuesta", ["cancelado", "pospuesto"])
async def test_aviso_parado(respuesta):
    arb = Arbitro(Ajustes())
    arb.avisador = AvisadorFalso(respuesta)
    t = arb.crear("anyone", ["bonsai"], "fondo", aviso=True)
    await arb.esperar(t, 1)
    assert t.estado == "denegado" and t.motivo == respuesta


async def test_sin_nadie_delante_no_avisa():
    arb = Arbitro(Ajustes())
    arb.avisador = AvisadorFalso(presente=False)
    t = arb.crear("anyone", ["bonsai"], "fondo", aviso=True)
    assert t.estado == "activo" and arb.avisador.mostrados == []


async def test_no_avisa_si_acaba_de_usarla():
    arb = Arbitro(Ajustes())
    arb.avisador = AvisadorFalso()
    t1 = arb.crear("anyone", ["bonsai"], "fondo")  # sin aviso: la usa
    await arb.soltar(t1)
    t2 = arb.crear("anyone", ["bonsai"], "fondo", aviso=True)
    assert t2.estado == "activo" and arb.avisador.mostrados == []


async def test_soltar_mientras_avisa():
    arb = Arbitro(Ajustes())
    arb.avisador = AvisadorFalso()
    t = arb.crear("anyone", ["bonsai"], "fondo", aviso=True)
    await arb.soltar(t)
    await asyncio.sleep(0.1)
    assert t.estado == "terminado"


def test_aplicar_ajustes():
    a = Ajustes()
    ajustes_mod.aplicar(a, {"idioma": "en", "presupuesto_mib": 10500, "juegos_siempre": ["Game.EXE", " "]})
    assert a.idioma == "en" and a.presupuesto_mib == 10500 and a.juegos_siempre == ["game.exe"]
    # el tamaño de cada recurso se mide solo: no se cambia a mano
    for malo in ({"idioma": "fr"}, {"presupuesto_mib": 50}, {"ttl_s": 1}, {"juegos_auto": "si"},
                 {"recursos": {"letras": {"mib": 7000}}}, {"aviso_s": -1}):
        with pytest.raises((KeyError, TypeError, ValueError)):
            ajustes_mod.aplicar(a, malo)
    assert a.idioma == "en" and a.recursos["letras"].mib == Ajustes().recursos["letras"].mib  # lo malo no cambia


def test_guardar_y_cargar(tmp_path):
    a = Ajustes()
    ajustes_mod.aplicar(a, {"idioma": "en"})
    f = tmp_path / "ajustes.json"
    ajustes_mod.guardar(a, f)
    assert "recursos" not in f.read_text(encoding="utf-8")
    b = ajustes_mod.cargar(f)
    assert b.idioma == "en" and b.recursos["bonsai"].compartido
    # un ajustes.json de antes, con tamaños a mano: se ignoran
    f.write_text('{"idioma": "en", "recursos": {"libra": {"mib": 2100}}}', encoding="utf-8")
    assert ajustes_mod.cargar(f).recursos["libra"].mib == Ajustes().recursos["libra"].mib


async def test_pagina_y_ajustes(tmp_path):
    f = tmp_path / "ajustes.json"
    app = crear_app(Ajustes(), sondear=False, archivo=f)
    async with TestClient(TestServer(app)) as c:
        r = await c.get("/")
        assert r.status == 200 and "GPU Swap" in await r.text()
        r = await c.get("/ajustes")
        assert (await r.json())["presupuesto_mib"] == 11000
        r = await c.post("/ajustes", json={"presupuesto_mib": 10000})
        assert r.status == 200 and json.loads(f.read_text(encoding="utf-8"))["presupuesto_mib"] == 10000
        r = await c.post("/ajustes", json={"idioma": "klingon"})
        assert r.status == 400
        r = await c.get("/estado")
        d = await r.json()
        assert d["presupuesto_mib"] == 10000 and "inactivo_s" in d and d["avisando"] == []
