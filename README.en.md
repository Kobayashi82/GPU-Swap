<div align="center">

# 🚦 GPU Swap

**GPU turns for the AI programs on your PC.**

Programs ask for a turn, GPU Swap decides who goes and loads or unloads models from VRAM.<br>
If you're gaming, nobody goes.

In development

[Español](README.md) · **English**

</div>

When several AI programs share a single graphics card (a voice assistant, an AI-generated radio, a narrative game,
ComfyUI…), sooner or later two of them overlap, VRAM overflows and the PC starts stuttering. GPU Swap is the traffic
officer that prevents it: it does for the whole GPU what Llama-Swap does for LLMs.

## What it does

- **Turns.** Each program asks for a turn saying what it needs (an LLM, a music model, ComfyUI…), waits until it gets
  it, does its work and lets go.
- **Priorities.** What someone is waiting for goes first; background work can be cut short and redone later.
- **Shared turns.** If what two programs need fits at the same time, both go.
- **Loading and unloading.** Unloads whatever is in the way from VRAM before letting the next one in.
- **Expiry.** If a program hangs while holding a turn, the turn is taken back.
- **Games and pause.** With a full-screen game, or with the pause switch on, it unloads everything and gives no turns.
- **Notice.** For programs that ask for it, a small window with a countdown before using the GPU, with Cancel and
  Postpone.

## Technology

- **Python**, local HTTP service with a turn API and a status page.
- **Llama-Swap** for LLMs and **ComfyUI** for images.
- **nvidia-smi** and Windows APIs to detect games and GPU use.

## Usage

- Starts with Windows (no window). By hand: `GPU Swap.vbs`; to close it, `GPU Swap - Close.vbs`.
- Status and settings page: http://127.0.0.1:8095/ (also from the local network and from the VPS at http://10.0.0.2:8095/)
- Tray icon: click to pause or resume; menu with 30 min, 1 h and 2 h pauses.
- `GPU Swap - Pausa.vbs` toggles the pause (for a hotkey or a K-Desktop command).
- Programs use `src/gpuswap/cliente.py` (a single file, no dependencies):

```python
from gpuswap_cliente import turno

with turno("radio-slop", ["acestep"], prioridad="fondo", segundos=60) as t:
    compose(cancelled=t.cancelado)
```

If GPU Swap isn't running, programs keep working as if they had the turn.

## Status

Works with Echo and Radio Slop; Anyone will use it once it has its GPU part. The full design (in Spanish) is in
[GPU Swap.md](GPU%20Swap.md).
