<div align="center">

# 🚦 GPU Swap

**Turnos de GPU para los programas de IA de tu PC.**

Los programas piden la vez, GPU Swap decide quién pasa y carga o descarga los modelos de la VRAM.<br>
Si estás jugando, no pasa nadie.

En desarrollo

**Español** · [English](README.en.md)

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
- **Caducidad.** Si un programa se cuelga con el turno, se lo quita.
- **Juegos y pausa.** Con un juego a pantalla completa, o con el interruptor de pausa, descarga todo y no da turnos.
- **Aviso.** Para quien lo pida, una ventanita con cuenta atrás antes de usar la GPU, con Cancelar y Posponer.

## Tecnología

- **Python**, servicio HTTP local con API de turnos y página de estado.
- **Llama-Swap** para los LLM y **ComfyUI** para las imágenes.
- **nvidia-smi** y las API de Windows para detectar juegos y uso de la GPU.

## Estado

En desarrollo. El diseño completo está en [GPU Swap.md](GPU%20Swap.md).
