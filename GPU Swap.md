# GPU Swap — Turnos de GPU para los programas de IA del PC

> Nombre: **GPU Swap** (carpeta `E:\ProjectAI\GPU Swap`, repo `GPU-Swap`, paquete `gpuswap`).

## Idea

Varios programas del PC usan la misma GPU (RTX 4070 Super, 12 GB): Echo (Bonsai + Libra), Radio Slop
(Bonsai + ACE-Step + Libra), Anyone (Bonsai y, a veces, ComfyUI), ComfyUI a mano y los juegos. Hoy cada uno intenta
adivinar si la GPU está libre, y si dos coinciden la VRAM se desborda y el PC va a trompicones.

**Clientes de GPU Swap: solo Echo, Radio Slop y Anyone.** Los juegos y ComfyUI usado a mano no pasan por GPU Swap (no se
modifican): GPU Swap los detecta y les hace sitio (ver «Eventos de fuera»).

GPU Swap es un **agente de tráfico**: los programas le piden turno, él decide quién pasa, carga y descarga lo que haga
falta de la VRAM, y cierra el paso cuando el PC está ocupado con un juego. Es lo que Llama-Swap hace para los LLM, pero
para todo lo que usa la GPU.

## Qué hace

- **Turnos.** Un programa pide turno diciendo qué necesita ("Bonsai", "ACE-Step + Libra", "ComfyUI"), con qué
  prioridad y cuánto calcula que tardará. Espera hasta que se lo dan, trabaja y lo suelta.
- **Turnos cortos.** Se pide turno por pieza (un diálogo, una canción, una respuesta), no por tanda: entre pieza y pieza
  puede colarse alguien con más prioridad.
- **Prioridades.**
  - **Interactiva**: alguien está esperando la respuesta (Echo hablando contigo, Anyone con el personaje en el
    comunicador). Pasa la primera en cuanto termina la pieza en curso.
  - **Fondo**: producción de Radio Slop, despertares de Anyone, imágenes, resúmenes.
  - Dentro de cada prioridad, por orden de llegada (con envejecimiento para que nadie espere para siempre).
- **Turnos compartidos.** Si lo que necesitan dos programas cabe a la vez (por ejemplo, los dos usan Bonsai, que tiene
  un slot para cada uno), pasan los dos. Si no cabe, GPU Swap descarga lo que sobra antes de dar paso.
- **Carga y descarga.** Descargar modelos deja de ser cosa de cada programa: lo hace GPU Swap según quién tenga el turno.
- **Caducidad.** El turno se renueva mientras se trabaja. Si un programa se cuelga y deja de renovarlo, GPU Swap se lo
  quita y libera lo suyo.
- **El PC en uso.** Con un juego, ComfyUI usado a mano o la GPU ocupada por un programa que no es de los suyos,
  **descarga todo lo de sus clientes y no da turnos a nadie** hasta que acabe (Echo incluido: Bonsai ocupa demasiada
  VRAM para jugar a la vez).
- **Aviso en pantalla.** Para los programas que lo pidan (Anyone), una ventanita con cuenta atrás de 10 s antes de usar
  la GPU, con Cancelar / Posponer. Solo si hay alguien delante del PC y no ha habido actividad reciente de ese programa.
- **Si GPU Swap no está en marcha**, los programas siguen funcionando como si tuvieran el turno (no rompe nada).

## Recursos

Cada cosa que ocupa VRAM es un **recurso**, con su consumo medido y la forma de cargarlo y descargarlo:

| Recurso | Quién lo usa | Cargar / descargar |
|---|---|---|
| `bonsai` | Echo, Radio Slop, Anyone | Llama-Swap: entrada compartida `llama-bonsai2.5-27b-ptq1-shared` (un slot por programa, contexto unificado). Se carga con la primera petición; `/unload` para descargar. `/upstream/<modelo>/slots` dice si está trabajando. |
| `comfyui` | Anyone (imágenes) | ComfyUI en :8188: `POST /free` para soltar modelos al terminar. |
| `libra` | Echo | Dentro del proceso de Echo: GPU Swap le pide que lo suelte por su canal de avisos. |
| `acestep`, `libra` | Radio Slop | Dentro de Radio Slop: igual, por su canal de avisos. |

Parakeet (Echo) va por CPU: no es un recurso. Si Echo cambia de TTS (por ejemplo a uno más ligero), se cambia aquí.

Los recursos que viven dentro de un programa (Libra, ACE-Step…) los carga y descarga ese programa; GPU Swap solo le
dice cuándo. Cada cliente mantiene abierto un canal (SSE) por el que recibe "suelta X" y "cancela".

## Eventos de fuera: juegos y ComfyUI a mano

No pasan por GPU Swap, así que no se les puede hacer esperar: se detectan y se les hace sitio.

**Detección** (cada 1-2 s):
- **Pantalla completa**: `SHQueryUserNotificationState` (`QUNS_RUNNING_D3D_FULL_SCREEN`, modo presentación…).
- **Uso ajeno de la GPU**: `nvidia-smi` (uso y procesos con VRAM). Lo que no sea llama-server, ComfyUI ni un proceso de
  un cliente, con uso alto sostenido unos segundos, es ajeno (un juego en ventana, Ollama…).
- **ComfyUI a mano**: trabajos en su cola (`/queue`) que no ha pedido ningún cliente.

**Reacción**:
1. Cancela las piezas de fondo en curso (las interactivas también: con un juego no hay sitio para nadie).
2. Descarga todo lo de sus clientes: Bonsai (`/unload` de Llama-Swap), y pide a Echo y Radio Slop que suelten Libra y
   ACE-Step.
3. No da turnos hasta que el evento termine (con un margen de unos segundos, para no cargar y descargar si se juega a
   ratos).

Durante el segundo o dos que tarda en reaccionar, el juego o ComfyUI pueden quedarse sin VRAM: el controlador de NVIDIA
usa entonces la memoria del sistema (va lento un momento, no falla). Con un juego no se nota porque tarda más en cargar.

**Opcional, más adelante**: una extensión de ComfyUI (un nodo personalizado, como `ComfyUI-DefaultWorkflow`; no toca
ComfyUI) que, al darle a generar, avise a GPU Swap y espere a que haya liberado la VRAM. Así ComfyUI no empezaría nunca
sin sitio.

## Hay alguien delante

Tiempo desde la última entrada (`GetLastInputInfo`). Decide si se enseña el aviso de 10 s.

## API (HTTP local, solo 127.0.0.1)

```
POST /turno            {cliente, necesita: ["bonsai"], prioridad: "interactiva"|"fondo", segundos_estimados, aviso: false}
                       → espera (long-poll) hasta concederlo → {id, caduca_en}
POST /turno/{id}/renovar
DELETE /turno/{id}     (soltar)
GET  /estado           quién tiene la GPU, cola, recursos cargados, bloqueos
GET  /avisos?cliente=  SSE: "suelta <recurso>", "cancela <turno>"
```

Librería cliente en Python (un solo archivo, sin dependencias) para usar con `with`:

```python
with gpuswap.turno("radio-slop", necesita=["bonsai"], prioridad="fondo", segundos=100):
    escribir_dialogo()
```

## Página web

Estado en vivo: quién tiene la GPU, cola, recursos cargados con su VRAM, bloqueos (juego, uso ajeno), historial
reciente. Ajustes: presupuesto de VRAM, umbrales de detección, clientes y sus recursos. Interfaz en español e inglés.

## Tecnología

- Python (uv), servidor HTTP asíncrono, sin base de datos (estado en memoria + ajustes en JSON).
- Arranca con Windows sin ventana (lanzadores `.vbs`, como el resto de programas de `E:\ProjectAI`).
- Puerto por decidir (libres: no 8080, 8082, 8088, 8090, 8091, 8093, 8188, 8190, 8770, 2502, 3000, 7090).

## Fases

### Fase 0 — Medición
1. Estructura del repo, uv, tests.
2. Entrada compartida de Bonsai en Llama-Swap (3 slots, `--kv-unified`); elegir contexto total.
3. Medir VRAM y tiempos de carga/descarga de cada recurso: Bonsai (con cada contexto), Libra, ACE-Step,
   FLUX.2 Klein. Medir lo que gasta Windows de base.
4. Tabla de compatibilidades: qué cabe a la vez en 12 GB.

### Fase 1 — Núcleo de turnos
1. Servicio con la API de turnos: pedir (long-poll), renovar, soltar, caducidad.
2. Prioridades, orden de llegada, envejecimiento.
3. Librería cliente con `with` y modo "sin GPU Swap".
4. Tests con clientes simulados.

### Fase 2 — Recursos
1. Llama-Swap: qué hay cargado, slots ocupados, descargar.
2. ComfyUI para las imágenes de Anyone: `/free` al terminar.
3. Recursos dentro de los clientes: canal SSE de avisos ("suelta X").
4. Presupuesto de VRAM, turnos compartidos y desalojo (lo que lleva más tiempo sin usarse primero).

### Fase 3 — Eventos de fuera
1. Detección: pantalla completa, uso ajeno de la GPU, ComfyUI a mano (cada 1-2 s).
2. Reacción: cancelar piezas en curso, descargar todo lo de los clientes, bloquear hasta que acabe (con margen).
3. Presencia del usuario (para el aviso).
4. Opcional: extensión de ComfyUI que espera a que GPU Swap libere la VRAM antes de generar.

### Fase 4 — Aviso en pantalla
1. Ventanita sin foco, siempre encima, semitransparente, cuenta atrás de 10 s, Cancelar / Posponer.
2. Solo para clientes que lo pidan y tras un rato sin actividad suya.

### Fase 5 — Integración
1. Arranque con Windows, lanzadores, página web completa.
2. Instrucciones para el chat de Echo y el de Radio Slop (usar la entrada compartida de Bonsai y pedir turno).
3. Anyone lo usa desde su fase 2.
4. Opcional: estado en el hub de KobaNet.

## Decisiones tomadas

- Proyecto propio en `E:\ProjectAI\GPU Swap`.
- Para los LLM solo se habla con Llama-Swap (maneja los dos llama.cpp). Ollama casi no se usa: si ocupa la GPU,
  cuenta como uso ajeno.
- Echo no usa la GPU durante un juego.
- GPU Swap no pasa las peticiones de los programas: solo da turnos y carga/descarga. Cada programa sigue hablando con
  Llama-Swap, ComfyUI, etc. directamente.
- Clientes: solo Echo, Radio Slop y Anyone. Juegos y ComfyUI a mano no se modifican: se detectan y se les hace sitio
  descargando todo (Bonsai, Libra, ACE-Step). Bloquean a todos, no solo lo de fondo.
- Libra se suelta con un juego o ComfyUI a mano. Parakeet va por CPU: no cuenta.

## Decisiones pendientes

- ¿Una pieza interactiva puede cancelar una de fondo a medias, o siempre espera a que termine?
