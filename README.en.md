<div align="center">

# 🚦 GPU Swap

> **Archived (December 2026).** It is now part of [K-Lab](https://gitea.kobayashi82.net/Kobayashi82/K-Lab), rewritten in Rust with the same API.

**GPU turns for the AI programs on your PC.**

Programs ask for a turn, GPU Swap decides who goes and loads or unloads models from VRAM.<br>
If you're gaming, nobody goes.

[Español](README.md) · **English**

![The GPU Swap page: VRAM and RAM per program](docs/images/gpu-swap.png)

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
- **Idle unload.** A model nobody has used or is waiting for in a few minutes is unloaded; if the program says it's
  done for a while, right away.
- **Expiry.** If a program hangs while holding a turn, the turn is taken back.
- **Games and pause.** While a full-screen game stays open, or with the pause switch on, it unloads everything and gives no turns.
- **Notice.** For programs that ask for it, a small window with a countdown before using the GPU, with Cancel and
  Postpone.
- **Real measurement.** Every 2 s it measures the VRAM, RAM, CPU and GPU of each process and assigns it to a program (a
  model by its port, a program by its folder and its children), with no sizes written by hand. The sharing uses the
  measured peak of each resource's last loads.
- **Page.** Last-hour VRAM and RAM charts per program, temperature, power, each program's processes, turns and a
  history (saved to disk) with one turn per row.

## Technology

- **Python**, local HTTP service with a turn API and a status page.
- **Llama-Swap** for LLMs and **ComfyUI** for images.
- **nvidia-smi**, Windows per-process GPU counters and **psutil** to measure; Windows APIs to detect games.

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

Finished and in use with Echo, Radio Slop and K-Fitness; Anyone, now on hold, also asks for turns. The full design (in Spanish) is in
[GPU Swap.md](GPU%20Swap.md).
