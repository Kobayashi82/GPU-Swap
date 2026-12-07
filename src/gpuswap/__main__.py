"""Punto de entrada: `uv run gpuswap`."""

from gpuswap import PUERTO, __version__


def main() -> None:
    print(f"GPU Swap {__version__} (puerto {PUERTO}): el servidor llega en la fase 1.")


if __name__ == "__main__":
    main()
