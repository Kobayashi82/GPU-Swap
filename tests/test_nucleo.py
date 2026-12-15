"""Reglas de reparto con clientes simulados (sin HTTP)."""

import asyncio

import pytest

from gpuswap.ajustes import Ajustes
from gpuswap.nucleo import Arbitro, Denegado, ErrorPeticion


def arbitro(**kw) -> Arbitro:
    aj = Ajustes(ttl_s=kw.pop("ttl_s", 5), gracia_s=kw.pop("gracia_s", 0.3), ttl_espera_s=kw.pop("ttl_espera_s", 5),
                 tic_s=0.05, **kw)
    return Arbitro(aj)


@pytest.fixture
async def arb():
    a = arbitro()
    await a.arrancar()
    yield a
    await a.parar()


def test_validacion():
    a = arbitro()
    with pytest.raises(ErrorPeticion):
        a.crear("echo", [], "inmediata")
    with pytest.raises(ErrorPeticion):
        a.crear("echo", ["gpt5"], "inmediata")
    with pytest.raises(ErrorPeticion):
        a.crear("echo", ["bonsai"], "ya")


async def test_mas_grande_que_el_presupuesto(arb):
    """Nadie se queda sin turno por tamaño: lo que pasa del presupuesto entra solo, y lo demás espera."""
    arb.medido = {"qwen4": 8694, "libra": 2361, "comfyui": 11405}.get
    comfy = arb.crear("anyone", ["comfyui"], "fondo")
    libra = arb.crear("radio-slop", ["libra"], "fondo")
    assert comfy.estado == "activo" and libra.estado == "esperando"
    echo = arb.crear("echo", ["qwen4", "libra"], "inmediata")  # 11 055: corta a ComfyUI y entra sola
    assert comfy.estado == "cancelando" and echo.estado == "esperando"
    await arb.soltar(comfy)
    assert echo.estado == "activo" and libra.estado == "esperando"
    # Otro que usa el mismo Qwen4 no añade nada: entra
    assert arb.crear("anyone", ["qwen4"], "rapida").estado == "activo"
    await arb.soltar(echo)
    assert libra.estado == "esperando"  # Qwen4 (Anyone) + su Libra siguen sin caber juntos


async def test_grande_con_parte_ya_en_uso(arb):
    """Radio Slop escribe con Qwen4 y Echo pide Qwen4 + Libra: entra sin cortarla, aunque la suma pase."""
    arb.medido = {"qwen4": 8694, "libra": 2361}.get
    radio = arb.crear("radio-slop", ["qwen4"], "fondo")
    echo = arb.crear("echo", ["qwen4", "libra"], "inmediata")
    assert radio.estado == "activo" and echo.estado == "activo"


async def test_bonsai_compartido(arb):
    """Echo, Radio Slop y Anyone usan Bonsai a la vez: nadie espera."""
    ts = [arb.crear(c, ["bonsai"], p) for c, p in
          [("radio-slop", "fondo"), ("anyone", "rapida"), ("echo", "inmediata")]]
    assert [t.estado for t in ts] == ["activo"] * 3
    # Echo con Libra también cabe (Bonsai 8,9 + Libra 2,0 ≤ 11)
    assert arb.crear("echo", ["bonsai", "libra"], "inmediata").estado == "activo"


async def test_libra_por_programa(arb):
    """El Libra de Echo y el de Radio Slop son dos: con Bonsai no caben los dos."""
    radio = arb.crear("radio-slop", ["libra"], "fondo")
    echo = arb.crear("echo", ["bonsai", "libra"], "inmediata")
    assert radio.estado == "cancelando" and echo.estado == "esperando"
    await arb.soltar(radio)
    assert echo.estado == "activo"


async def test_fondo_espera_y_no_corta(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    bonsai = arb.crear("anyone", ["bonsai"], "fondo")
    assert ace.estado == "activo" and bonsai.estado == "esperando"
    await arb.soltar(ace)
    assert bonsai.estado == "activo"


async def test_rapida_corta_fondo(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    any_ = arb.crear("anyone", ["bonsai"], "rapida")
    assert ace.estado == "cancelando" and any_.estado == "esperando"
    assert "anyone" in ace.motivo
    await arb.soltar(ace)  # Radio Slop suelta a tiempo
    assert any_.estado == "activo"
    assert ace.estado == "terminado"


async def test_corte_forzado_al_pasar_la_gracia(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    echo = arb.crear("echo", ["bonsai", "libra"], "inmediata")
    await arb.esperar(echo, 2)
    assert echo.estado == "activo"
    assert ace.estado == "cortado"


async def test_rapida_no_corta_a_echo(arb):
    echo = arb.crear("echo", ["bonsai", "libra"], "inmediata")
    img = arb.crear("anyone", ["comfyui"], "rapida")
    assert echo.estado == "activo" and img.estado == "esperando"
    await arb.esperar(img, 0.5)
    assert echo.estado == "activo" and img.estado == "esperando"


async def test_inmediata_corta_rapida(arb):
    img = arb.crear("anyone", ["comfyui"], "rapida")
    echo = arb.crear("echo", ["bonsai"], "inmediata")
    assert img.estado == "cancelando" and echo.estado == "esperando"


async def test_reserva_para_lo_urgente(arb):
    """Mientras Anyone (rápida) espera a que se suelte lo cortado, uno de fondo que cabría ahora no se cuela."""
    libra = arb.crear("radio-slop", ["libra"], "fondo")
    img = arb.crear("anyone", ["comfyui"], "rapida")
    assert libra.estado == "cancelando"
    echo_libra = arb.crear("echo", ["libra"], "fondo")  # 2 + 2 GB cabría, pero con ComfyUI no
    assert echo_libra.estado == "esperando"
    await arb.soltar(libra)
    assert img.estado == "activo" and echo_libra.estado == "esperando"


async def test_bonsai_compartido_tras_corte(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    any_ = arb.crear("anyone", ["bonsai"], "rapida")
    otro = arb.crear("radio-slop", ["bonsai"], "fondo")
    await arb.soltar(ace)
    assert any_.estado == "activo"
    assert otro.estado == "activo"  # Bonsai es compartido: pasa con Anyone


async def test_orden_por_prioridad(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    fondo = arb.crear("anyone", ["comfyui"], "fondo")
    rapida = arb.crear("anyone", ["bonsai"], "rapida")
    assert arb.posicion(rapida) == 1 and arb.posicion(fondo) == 2
    await arb.soltar(ace)
    assert rapida.estado == "activo" and fondo.estado == "esperando"


async def test_caducidad():
    a = arbitro(ttl_s=0.2)
    await a.arrancar()
    try:
        t = a.crear("radio-slop", ["acestep"], "fondo")
        otro = a.crear("anyone", ["bonsai"], "fondo")
        await a.esperar(otro, 2)
        assert t.estado == "caducado" and otro.estado == "activo"
    finally:
        await a.parar()


async def test_renovar_evita_caducidad():
    a = arbitro(ttl_s=0.3)
    await a.arrancar()
    try:
        t = a.crear("radio-slop", ["acestep"], "fondo")
        for _ in range(6):
            await asyncio.sleep(0.1)
            await a.renovar(t)
        assert t.estado == "activo"
    finally:
        await a.parar()


async def test_cola_abandonada():
    a = arbitro(ttl_espera_s=0.2)
    await a.arrancar()
    try:
        a.crear("radio-slop", ["acestep"], "fondo")
        t = a.crear("anyone", ["bonsai"], "fondo")
        await asyncio.sleep(0.5)
        assert t.estado == "caducado"
    finally:
        await a.parar()


async def test_pausa(arb):
    activo = arb.crear("radio-slop", ["bonsai"], "fondo")
    await arb.pausar()
    assert activo.estado == "cancelando"
    with pytest.raises(Denegado) as e:
        arb.crear("echo", ["bonsai"], "inmediata")
    assert e.value.motivo == "pausa"
    fondo = arb.crear("anyone", ["bonsai"], "fondo")
    await arb.esperar(fondo, 0.5)
    assert fondo.estado == "esperando"  # lo de fondo espera a que acabe
    await arb.reanudar()
    assert fondo.estado == "activo"


async def test_pausa_con_tiempo(arb):
    await arb.pausar(minutos=0.5 / 60)
    t = arb.crear("anyone", ["bonsai"], "fondo")
    await arb.esperar(t, 2)
    assert t.estado == "activo" and arb.bloqueo.motivo is None


async def test_juego_deniega_lo_que_espera(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    any_ = arb.crear("anyone", ["bonsai"], "rapida")
    fondo = arb.crear("anyone", ["comfyui"], "fondo")
    await arb.poner_juego(True)
    assert any_.estado == "denegado" and any_.motivo == "juego"
    assert fondo.estado == "esperando"
    assert ace.estado == "cancelando"
    await arb.poner_juego(False)
    await arb.esperar(fondo, 2)
    assert fondo.estado == "activo"


async def test_estado(arb):
    arb.crear("echo", ["bonsai", "libra"], "inmediata")
    e = arb.estado()
    assert e["en_uso_mib"] == 10900
    assert len(e["activos"]) == 1 and e["cola"] == []


async def test_renovar_escuchando_se_entera_del_corte(arb):
    ace = arb.crear("radio-slop", ["acestep"], "fondo")
    escucha = asyncio.create_task(arb.renovar(ace, espera=10))
    await asyncio.sleep(0.1)
    arb.crear("echo", ["bonsai"], "inmediata")
    t = await asyncio.wait_for(escucha, 1)
    assert t.estado == "cancelando"


async def test_vram_ocupada_por_otros(arb):
    """Lo de fondo espera si otros programas ocupan su sitio; lo inmediato entra, y al liberarse entra todo."""
    arb.medido = {"acemusic": 8044, "comfyui": 11405, "qwen4": 8694}.get
    arb.poner_ajena(6000, 12282, ["Blender"])
    radio = arb.crear("radio-slop", ["acemusic"], "fondo")
    assert radio.estado == "esperando"
    assert arb.describir(radio)["espera_vram"] == {"mib": 6000, "programas": ["Blender"]}
    echo = arb.crear("echo", ["qwen4"], "inmediata")
    assert echo.estado == "activo"
    assert arb.crear("anyone", ["qwen4"], "fondo").estado == "activo"  # ya está en marcha: no añade nada
    await arb.soltar(echo)
    for t in list(arb.turnos.values()):
        if t.cliente == "anyone":
            await arb.soltar(t)
    assert radio.estado == "esperando"
    espera = asyncio.create_task(arb.esperar(radio, 2))
    await asyncio.sleep(0)
    arb.poner_ajena(1900, 12282, [])
    assert (await espera).estado == "activo"
    await arb.soltar(radio)
    assert arb.crear("anyone", ["comfyui"], "fondo").estado == "activo"  # llena la gráfica, con lo normal de Windows


def test_vram_ajena():
    from gpuswap.medidor import vram_ajena
    g = [{"id": "windows", "tipo": "windows", "nombre": "Windows", "vram": 1500},
         {"id": "app:blender", "tipo": "app", "nombre": "Blender", "vram": 5000},
         {"id": "modelo:x", "tipo": "modelo", "nombre": "x", "vram": 3000},
         {"id": "prog:radio slop", "tipo": "programa", "nombre": "Radio Slop", "vram": 2000}]
    assert vram_ajena(11000, g, {"prog:radio slop"}) == {"mib": 6000, "programas": ["Blender"]}
    assert vram_ajena(None, g, set()) == {"mib": 0, "programas": []}
