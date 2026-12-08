"""Punto de entrada: `uv run gpuswap [--puerto N] [--sin-bandeja]`."""

import argparse
import logging

from aiohttp import web

from gpuswap import __version__, ajustes
from gpuswap.servidor import crear_app


def main() -> None:
    p = argparse.ArgumentParser(prog="gpuswap", description="Turnos de GPU para Echo, Radio Slop y Anyone")
    p.add_argument("--puerto", type=int)
    p.add_argument("--sin-bandeja", action="store_true", help="sin icono en la bandeja")
    args = p.parse_args()
    aj = ajustes.cargar()
    if args.puerto:
        aj.puerto = args.puerto
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.info("GPU Swap %s en http://%s:%d", __version__, aj.host, aj.puerto)
    app = crear_app(aj, juegos=True, aviso=True, bandeja=not args.sin_bandeja, archivo=ajustes.ARCHIVO)
    web.run_app(app, host=aj.host, port=aj.puerto, print=None)


if __name__ == "__main__":
    main()
