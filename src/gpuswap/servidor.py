"""API HTTP de GPU Swap (escucha en 0.0.0.0:8095: el PC, la red local y el VPS por WireGuard).

POST   /turno                 {cliente, necesita, prioridad, segundos_estimados, aviso, espera}
                              → 200 {id, estado: "activo"|"esperando", ...} | 409 {denegado} | 400
POST   /turno/{id}/esperar    {espera} → como arriba
POST   /turno/{id}/renovar    {espera: s} → renueva y escucha hasta que cambie el estado (long-poll)
                              → 200 {estado, cancelar, caduca_en} | 410 si ya acabó | 404
DELETE /turno/{id}            → 204
GET    /turno/{id}
GET    /estado
POST   /pausa                 {minutos: null|N}
DELETE /pausa
GET    /avisos?cliente=X      SSE: {"tipo": "suelta", "recurso"} | {"tipo": "cancela", "turno"}
POST   /cargado               {cliente, recurso, cargado}: lo que el programa tiene cargado por su cuenta (Libra…)
POST   /liberar               {recursos: [..] | null}: descarga lo que no use ningún turno activo
POST   /suelto                {cliente, recursos: [..] | null}: ese programa no lo necesitará pronto; se descarga si
                              nadie lo usa, espera ni lo ha usado hace poco (ver recursos.py)
GET    /historial?desde=T     los eventos (turnos, descargas, pausas, juegos) desde T; se guardan en data/historial.jsonl
GET    /historia?desde=T      lo medido cada 2 s (la última hora): VRAM, RAM, uso y lo de cada programa
POST   /medidas/olvidar       {recurso: X | null}: olvida los tamaños medidos (vuelve al de los ajustes hasta medir)
GET    /                      la página (web/index.html)
GET    /ajustes, POST /ajustes   los ajustes que se pueden cambiar desde la página (se guardan en data/ajustes.json)
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from aiohttp import web

from gpuswap import __version__, deteccion
from gpuswap import ajustes as ajustes_mod
from gpuswap.ajustes import Ajustes
from gpuswap.aviso import Avisador
from gpuswap.deteccion import Vigia
from gpuswap.nucleo import FINALES, Arbitro, Denegado, ErrorPeticion
from gpuswap.recursos import Gestor, evento_sse

CLAVE = web.AppKey("arbitro", Arbitro)
GESTOR = web.AppKey("gestor", Gestor)
CANALES = web.AppKey("canales", set)
AJUSTES = web.AppKey("ajustes", Ajustes)
VIGIA = web.AppKey("vigia", object)
ARCHIVO = web.AppKey("archivo", object)
WEB = Path(__file__).parent / "web"


def _json(datos, status=200):
    return web.json_response(datos, status=status, dumps=lambda d: json.dumps(d, ensure_ascii=False))


async def _cuerpo(request) -> dict:
    if not request.can_read_body:
        return {}
    try:
        datos = await request.json()
    except json.JSONDecodeError as e:
        raise web.HTTPBadRequest(text=f"JSON no válido: {e}") from None
    if not isinstance(datos, dict):
        raise web.HTTPBadRequest(text="se esperaba un objeto JSON")
    return datos


def _turno(request):
    arb = request.app[CLAVE]
    t = arb.buscar(request.match_info["id"])
    if t is None:
        raise web.HTTPNotFound(text="turno desconocido")
    return arb, t


def _respuesta(arb, t):
    d = arb.describir(t)
    if t.estado == "denegado":
        return _json({**d, "denegado": t.motivo}, 409)
    if t.estado in FINALES:
        return _json(d, 410)
    return _json(d)


def _espera(arb, datos) -> float:
    try:
        return max(0.0, min(float(datos.get("espera", arb.aj.espera_http_s)), arb.aj.espera_http_s))
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text="espera no válida") from None


async def pedir(request):
    arb = request.app[CLAVE]
    d = await _cuerpo(request)
    try:
        t = arb.crear(str(d.get("cliente") or ""), d.get("necesita"), d.get("prioridad", "fondo"),
                      float(d.get("segundos_estimados", 60)), bool(d.get("aviso", False)))
        request.app[GESTOR].registrar_pid(t.cliente, d.get("pid"))
    except Denegado as e:
        return _json({"estado": "denegado", "denegado": e.motivo}, 409)
    except (ErrorPeticion, TypeError, ValueError) as e:
        return _json({"error": str(e)}, 400)
    if t.estado in ("esperando", "avisando"):
        await arb.esperar(t, _espera(arb, d))
    return _respuesta(arb, t)


async def esperar(request):
    arb, t = _turno(request)
    d = await _cuerpo(request)
    if t.estado in ("esperando", "avisando"):
        await arb.esperar(t, _espera(arb, d))
    return _respuesta(arb, t)


async def ver(request):
    arb, t = _turno(request)
    return _respuesta(arb, t)


async def renovar(request):
    arb, t = _turno(request)
    d = await _cuerpo(request)
    return _respuesta(arb, await arb.renovar(t, _espera(arb, d) if "espera" in d else 0))


async def soltar(request):
    arb, t = _turno(request)
    await arb.soltar(t)
    return web.Response(status=204)


async def estado(request):
    d = {"version": __version__, "idioma": request.app[AJUSTES].idioma, **request.app[CLAVE].estado(),
         **request.app[GESTOR].estado()}
    v = request.app[VIGIA]
    if v is not None and v.ultimo is not None:
        d["delante"] = {"exe": v.ultimo.exe, "pantalla_completa": v.ultimo.completa}
    d["inactivo_s"] = round(deteccion.segundos_inactivo(), 1)
    return _json(d)


async def avisos(request):
    arb, gestor = request.app[CLAVE], request.app[GESTOR]
    cliente = request.query.get("cliente", "")
    if not cliente:
        return _json({"error": "falta ?cliente="}, 400)
    gestor.registrar_pid(cliente, request.query.get("pid"))
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
    await resp.prepare(request)
    cola: asyncio.Queue = asyncio.Queue()
    arb.avisos.setdefault(cliente, []).append(cola)
    tarea = asyncio.current_task()
    request.app[CANALES].add(tarea)
    try:
        await resp.write(b": conectado\n\n")
        while True:
            try:
                msg = await asyncio.wait_for(cola.get(), 15)
            except TimeoutError:
                await resp.write(b": ping\n\n")
                continue
            await resp.write(evento_sse(msg))
    except (ConnectionResetError, ConnectionError, asyncio.CancelledError):
        pass
    finally:
        request.app[CANALES].discard(tarea)
        colas = arb.avisos.get(cliente, [])
        if cola in colas:
            colas.remove(cola)
        if not colas:
            arb.avisos.pop(cliente, None)
            gestor.desconectado(cliente)
    return resp


async def cargado(request):
    d = await _cuerpo(request)
    try:
        request.app[GESTOR].reportar(str(d["cliente"]), str(d["recurso"]), bool(d["cargado"]))
        request.app[GESTOR].registrar_pid(str(d["cliente"]), d.get("pid"))
    except (KeyError, ValueError) as e:
        return _json({"error": str(e)}, 400)
    return web.Response(status=204)


async def liberar(request):
    d = await _cuerpo(request)
    recursos = d.get("recursos")
    return _json({"descargados": await request.app[GESTOR].liberar(recursos)})


async def suelto(request):
    d = await _cuerpo(request)
    if not d.get("cliente"):
        return _json({"error": "falta el cliente"}, 400)
    return _json({"descargados": await request.app[GESTOR].suelto(d["cliente"], d.get("recursos"))})


async def historia(request):
    m = request.app[GESTOR].medidor
    try:
        desde = float(request.query.get("desde", 0))
    except ValueError:
        return _json({"error": "desde no válido"}, 400)
    if m is None:
        return _json({"puntos": [], "nombres": {}})
    return _json({"puntos": m.desde(desde), "nombres": dict(m.nombres)})


async def ver_historial(request):
    try:
        desde = float(request.query.get("desde", 0))
    except ValueError:
        return _json({"error": "desde no válido"}, 400)
    return _json({"eventos": request.app[CLAVE].historial.desde(desde)})


async def olvidar(request):
    d = await _cuerpo(request)
    r = d.get("recurso")
    if r is not None and r not in request.app[AJUSTES].recursos:
        return _json({"error": f"recurso desconocido: {r}"}, 400)
    request.app[GESTOR].tamaños.olvidar(r)
    request.app[GESTOR].despertar()
    return _json(request.app[GESTOR].estado()["tamaños"])


async def pausar(request):
    arb = request.app[CLAVE]
    d = await _cuerpo(request)
    minutos = d.get("minutos")
    try:
        minutos = float(minutos) if minutos is not None else None
    except (TypeError, ValueError):
        return _json({"error": "minutos no válidos"}, 400)
    await arb.pausar(minutos)
    return _json(arb.estado())


async def reanudar(request):
    arb = request.app[CLAVE]
    await arb.reanudar()
    return _json(arb.estado())


async def pagina(request):
    return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


async def ver_ajustes(request):
    return _json(ajustes_mod.a_dict(request.app[AJUSTES]))


async def cambiar_ajustes(request):
    d = await _cuerpo(request)
    try:
        ajustes_mod.aplicar(request.app[AJUSTES], d)
    except (KeyError, TypeError, ValueError) as e:
        return _json({"error": str(e)}, 400)
    if request.app[ARCHIVO] is not None:
        ajustes_mod.guardar(request.app[AJUSTES], request.app[ARCHIVO])
    request.app[GESTOR].despertar()
    return _json(ajustes_mod.a_dict(request.app[AJUSTES]))


def crear_app(ajustes: Ajustes, arbitro: Arbitro | None = None, sondear: bool = True,
              llama_swap: str = "http://127.0.0.1:8082", comfyui: str = "http://127.0.0.1:8188",
              juegos: bool = False, aviso: bool = False, bandeja: bool = False,
              archivo: Path | None = None) -> web.Application:
    """juegos, aviso y bandeja: lo que toca la pantalla del usuario; apagado en los tests, encendido en __main__."""
    app = web.Application()
    app[AJUSTES] = ajustes
    app[ARCHIVO] = archivo  # dónde guardar los cambios de la página (None: no se guardan)
    app[CLAVE] = arbitro or Arbitro(ajustes)
    if archivo is not None:
        app[CLAVE].historial.abrir(archivo.parent / "historial.jsonl")
    app[GESTOR] = Gestor(ajustes, app[CLAVE], llama_swap, comfyui, sondear,
                         medidas=archivo.parent / "medidas.json" if archivo is not None else None)
    app[CANALES] = set()
    app[VIGIA] = Vigia(app[CLAVE], ajustes) if juegos else None
    if aviso:
        app[CLAVE].avisador = Avisador(ajustes)

    async def cerrar_canales(app):
        for t in list(app[CANALES]):
            t.cancel()

    app.on_shutdown.append(cerrar_canales)

    async def ciclo(app):
        await app[CLAVE].arrancar()
        await app[GESTOR].arrancar()
        if app[VIGIA]:
            await app[VIGIA].arrancar()
        tareas = []
        if bandeja:
            from gpuswap.bandeja import Bandeja
            b = Bandeja(app[CLAVE], ajustes, asyncio.get_running_loop(), f"http://127.0.0.1:{ajustes.puerto}/")
            b.arrancar()

            async def refrescar():
                while True:
                    await asyncio.sleep(1)
                    b.actualizar()

            tareas.append(asyncio.create_task(refrescar()))
        yield
        for t in tareas:
            t.cancel()
        if app[VIGIA]:
            await app[VIGIA].parar()
        await app[GESTOR].parar()
        await app[CLAVE].parar()

    app.cleanup_ctx.append(ciclo)
    app.add_routes([
        web.get("/", pagina),
        web.get("/ajustes", ver_ajustes),
        web.post("/ajustes", cambiar_ajustes),
        web.post("/turno", pedir),
        web.get("/turno/{id}", ver),
        web.post("/turno/{id}/esperar", esperar),
        web.post("/turno/{id}/renovar", renovar),
        web.delete("/turno/{id}", soltar),
        web.get("/estado", estado),
        web.post("/pausa", pausar),
        web.delete("/pausa", reanudar),
        web.get("/avisos", avisos),
        web.post("/cargado", cargado),
        web.post("/liberar", liberar),
        web.post("/suelto", suelto),
        web.get("/historia", historia),
        web.get("/historial", ver_historial),
        web.post("/medidas/olvidar", olvidar),
    ])
    return app
