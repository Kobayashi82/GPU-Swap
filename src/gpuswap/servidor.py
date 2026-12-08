"""API HTTP de GPU Swap (solo 127.0.0.1).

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
"""

from __future__ import annotations

import asyncio
import json

from aiohttp import web

from gpuswap import __version__
from gpuswap.ajustes import Ajustes
from gpuswap.nucleo import FINALES, Arbitro, Denegado, ErrorPeticion
from gpuswap.recursos import Gestor, evento_sse

CLAVE = web.AppKey("arbitro", Arbitro)
GESTOR = web.AppKey("gestor", Gestor)
CANALES = web.AppKey("canales", set)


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
    except Denegado as e:
        return _json({"estado": "denegado", "denegado": e.motivo}, 409)
    except (ErrorPeticion, TypeError, ValueError) as e:
        return _json({"error": str(e)}, 400)
    if t.estado == "esperando":
        await arb.esperar(t, _espera(arb, d))
    return _respuesta(arb, t)


async def esperar(request):
    arb, t = _turno(request)
    d = await _cuerpo(request)
    if t.estado == "esperando":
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
    return _json({"version": __version__, **request.app[CLAVE].estado(), **request.app[GESTOR].estado()})


async def avisos(request):
    arb, gestor = request.app[CLAVE], request.app[GESTOR]
    cliente = request.query.get("cliente", "")
    if not cliente:
        return _json({"error": "falta ?cliente="}, 400)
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
    except (KeyError, ValueError) as e:
        return _json({"error": str(e)}, 400)
    return web.Response(status=204)


async def liberar(request):
    d = await _cuerpo(request)
    recursos = d.get("recursos")
    return _json({"descargados": await request.app[GESTOR].liberar(recursos)})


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


def crear_app(ajustes: Ajustes, arbitro: Arbitro | None = None, sondear: bool = True,
              llama_swap: str = "http://127.0.0.1:8082", comfyui: str = "http://127.0.0.1:8188") -> web.Application:
    app = web.Application()
    app[CLAVE] = arbitro or Arbitro(ajustes)
    app[GESTOR] = Gestor(ajustes, app[CLAVE], llama_swap, comfyui, sondear)
    app[CANALES] = set()

    async def cerrar_canales(app):
        for t in list(app[CANALES]):
            t.cancel()

    app.on_shutdown.append(cerrar_canales)

    async def ciclo(app):
        await app[CLAVE].arrancar()
        await app[GESTOR].arrancar()
        yield
        await app[GESTOR].parar()
        await app[CLAVE].parar()

    app.cleanup_ctx.append(ciclo)
    app.add_routes([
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
    ])
    return app
