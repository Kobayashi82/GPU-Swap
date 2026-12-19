<div align="center">

# 🚦 GPU Swap

> **Archivado (diciembre de 2026).** Ahora es parte de [K-Lab](https://gitea.kobayashi82.net/Kobayashi82/K-Lab), reescrito en Rust y con la misma API.

**Turnos de GPU para los programas de IA de tu PC.**

Los programas piden la vez, GPU Swap decide quién pasa y carga o descarga los modelos de la VRAM.<br>
Si estás jugando, no pasa nadie.

**Español** · [English](README.en.md)

![La página de GPU Swap: VRAM y RAM por programa](docs/images/gpu-swap.png)

</div>

Cuando varios programas de IA comparten una sola tarjeta gráfica (un asistente de voz, una radio generada por IA, un
juego narrativo, ComfyUI…), tarde o temprano dos coinciden, la VRAM se desborda y el PC va a trompicones. GPU Swap es
el agente de tráfico que lo evita: hace con toda la GPU lo que Llama-Swap hace con los LLM.

## Qué hace

- **Turnos.** Cada programa pide turno diciendo qué necesita (un LLM, un modelo de música, ComfyUI…), espera a que se
  lo den, trabaja y lo suelta.
- **Prioridades.** Lo que alguien está esperando pasa delante; lo de segundo plano se puede cortar y repetir luego.
- **Turnos compartidos.** Si lo que necesitan dos programas cabe a la vez, pasan los dos.
- **Carga y descarga.** Descarga de la VRAM lo que sobra antes de dar paso al siguiente.
- **Sin uso.** Un modelo que nadie usa ni espera desde hace unos minutos se descarga solo; si el programa avisa de que
  ha acabado por un rato, al momento.
- **Caducidad.** Si un programa se cuelga con el turno, se lo quita.
- **Juegos y pausa.** Mientras haya un juego a pantalla completa abierto, o con el interruptor de pausa, descarga todo y no da turnos.
- **Aviso.** Para quien lo pida, una ventanita con cuenta atrás antes de usar la GPU, con Cancelar y Posponer.
- **Medición real.** Mide cada 2 s la VRAM, la RAM, la CPU y la GPU de cada proceso y lo reparte por programa (un modelo
  por su puerto, un programa por su carpeta y sus hijos), sin tamaños escritos a mano. El reparto usa el pico medido de
  las últimas cargas de cada recurso.
- **Página.** Gráficas de VRAM y RAM por programa de la última hora, temperatura, consumo, procesos de cada programa,
  turnos e historial (guardado en disco) con un turno por fila.

## Tecnología

- **Python**, servicio HTTP local con API de turnos y página de estado.
- **Llama-Swap** para los LLM y **ComfyUI** para las imágenes.
- **nvidia-smi**, los contadores de GPU por proceso de Windows y **psutil** para medir; las API de Windows para
  detectar juegos.

## Uso

- Arranca con Windows (sin ventana). A mano: `GPU Swap.vbs`; para cerrarlo, `GPU Swap - Close.vbs`.
- Página de estado y ajustes: http://127.0.0.1:8095/ (también desde la red local y desde el VPS en http://10.0.0.2:8095/)
- Icono en la bandeja: clic para pausar o reanudar; menú con pausas de 30 min, 1 h y 2 h.
- `GPU Swap - Pausa.vbs` alterna la pausa (para un atajo de teclado o un comando de K-Desktop).
- Los programas usan `src/gpuswap/cliente.py` (un solo archivo, sin dependencias):

```python
from gpuswap_cliente import turno

with turno("radio-slop", ["acestep"], prioridad="fondo", segundos=60) as t:
    componer(cancelado=t.cancelado)
```

Si GPU Swap no está en marcha, los programas siguen funcionando como si tuvieran el turno.

## Estado

Terminado y en uso con Echo, Radio Slop y K-Fitness; Anyone, ahora aparcado, también pide turno. El diseño completo está en
[GPU Swap.md](GPU%20Swap.md).
