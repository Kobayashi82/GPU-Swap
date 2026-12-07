# GPU Swap — Turnos de GPU para los programas de IA del PC

> Nombre: **GPU Swap** (carpeta `E:\ProjectAI\GPU Swap`, repo `GPU-Swap`, paquete `gpuswap`).

## Idea

Varios programas del PC usan la misma GPU (RTX 4070 Super, 12 GB): Echo (Bonsai + Libra), Radio Slop
(Bonsai + ACE-Step + Libra) y Anyone (Bonsai y, a veces, ComfyUI). Echo y Radio Slop casi nunca se usan a la vez; el
problema es Anyone, que puede generar en cualquier momento. Si coinciden, la VRAM se desborda y el PC va a trompicones.

GPU Swap es un **agente de tráfico**: los programas le piden turno, él decide quién pasa, carga y descarga lo que haga
falta de la VRAM y corta lo que pueda esperar cuando llega algo urgente. Es lo que Llama-Swap hace para los LLM, pero
para todo lo que usan estos programas.

**Clientes: solo Echo, Radio Slop y Anyone.** Los juegos se detectan solos; para ComfyUI, ACE-Step a mano o
cualquier otra cosa hay un **interruptor de pausa** manual.

## Prioridades

| Prioridad | Quién | Comportamiento |
|---|---|---|
| **Inmediata** | Echo (el usuario espera la respuesta) | Nunca espera: si lo que hay en marcha no deja sitio, se corta. |
| **Rápida** | Anyone en una conversación fluida (personaje en el comunicador) | Espera como mucho unos segundos. Corta lo de fondo, nunca a Echo. |
| **Fondo** | Radio Slop, despertares y revisiones del Director de Anyone, resúmenes, imágenes | Espera lo que haga falta. Se le puede cortar y lo repite después. |

Cortar lo de fondo no hace daño: Radio Slop, si se queda sin bloques, pone canciones repetidas hasta tener algo nuevo;
Anyone pospone el despertar o usa su mensaje de respaldo. Dentro de una prioridad, por orden de llegada.

## Qué hace

- **Turnos por pieza.** Un programa pide turno diciendo qué necesita ("Bonsai", "ACE-Step + Libra", "ComfyUI"), con qué
  prioridad y cuánto calcula que tardará. Espera hasta que se lo dan, trabaja y lo suelta. Una pieza = un diálogo, una
  canción, una respuesta; nunca una tanda entera.
- **Turnos compartidos.** Echo, Radio Slop y Anyone usan el mismo Bonsai, cada uno en su slot de Llama-Swap: si los
  dos necesitan solo Bonsai, pasan a la vez (algo más lentos, pero nadie espera). Solo hay que cortar cuando lo que
  pide uno no cabe en la VRAM junto a lo que ya está cargado (por ejemplo, Radio Slop con ACE-Step y llega Echo pidiendo
  Bonsai + Libra).
- **Gestor de VRAM.** Sabe qué hay cargado y cuánto ocupa; antes de dar paso descarga lo que sobre (lo que lleva más
  tiempo sin usarse primero). Descargar modelos deja de ser cosa de cada programa.
- **Cortar.** Para hacer sitio a algo más prioritario, avisa al que tiene el turno ("cancela"), espera un momento a
  que lo suelte y descarga lo suyo.
- **Caducidad.** El turno se renueva mientras se trabaja. Si un programa se cuelga y deja de renovarlo, GPU Swap se lo
  quita y libera lo suyo.
- **Juegos (automático).** Con un juego o algo a pantalla completa: corta todo, descarga todo lo de sus clientes y no
  da turnos a nadie (Echo incluido) hasta que acabe, con un margen de unos segundos para no cargar y descargar si se
  juega a ratos.
- **Pausa (manual).** El mismo efecto que un juego, pero lo activa el usuario cuando va a usar ComfyUI, ACE-Step o lo
  que sea. Puede ser indefinida o con tiempo ("pausar 1 hora"), para que no se quede pausado por olvido.
- **Aviso en pantalla.** Para los programas que lo pidan (Anyone), una ventanita con cuenta atrás de 10 s antes de usar
  la GPU, con Cancelar / Posponer. Solo si hay alguien delante del PC y no ha habido actividad reciente de ese programa.
- **Si GPU Swap no está en marcha**, los programas siguen funcionando como si tuvieran el turno (no rompe nada).

## Qué hace cada cliente cuando no hay turno

- **Echo**: dice que la GPU está en pausa o en uso (por un juego), en vez de quedarse colgado.
- **Radio Slop**: sigue emitiendo con canciones repetidas; produce cuando vuelva a haber turno.
- **Anyone**: el VPS pospone el despertar, usa el mensaje de respaldo o "sin señal".

## Recursos

Cada cosa que ocupa VRAM es un **recurso**, con su consumo medido y la forma de cargarlo y descargarlo:

| Recurso | Quién lo usa | Cargar / descargar |
|---|---|---|
| `bonsai` | Echo, Radio Slop, Anyone | Llama-Swap: entrada compartida `llama-bonsai2.5-27b-ptq1-shared` (un slot por programa, contexto unificado). Se carga con la primera petición; `/unload` para descargar. `/upstream/<modelo>/slots` dice si está trabajando. |
| `comfyui` | Anyone (imágenes) | ComfyUI en :8188: `POST /free` para soltar modelos al terminar. |
| `libra` | Echo | Dentro del proceso de Echo: GPU Swap le pide que lo suelte por su canal de avisos. |
| `acestep`, `libra` | Radio Slop | Dentro de Radio Slop: igual, por su canal de avisos. |

Parakeet (Echo) va por CPU: no es un recurso. Si algún cliente cambia de TTS a uno por CPU, se quita de aquí.

Los recursos que viven dentro de un programa (Libra, ACE-Step…) los carga y descarga ese programa; GPU Swap solo le
dice cuándo. Cada cliente mantiene abierto un canal (SSE) por el que recibe "suelta X" y "cancela".

## Detección

- **Juegos**: `SHQueryUserNotificationState` (`QUNS_RUNNING_D3D_FULL_SCREEN`, modo presentación…), cada 1-2 s.
  Durante el segundo o dos que tarda en reaccionar, si el juego se queda sin VRAM el controlador de NVIDIA usa la
  memoria del sistema (va lento un momento, no falla); con un juego no se nota porque tarda más en cargar.
- **Hay alguien delante**: tiempo desde la última entrada (`GetLastInputInfo`). Decide si se enseña el aviso.
- Nada más es automático: ComfyUI, ACE-Step a mano u Ollama van con la pausa manual. Si algún día se olvida a menudo,
  se puede añadir la detección de la cola de ComfyUI.

## Interruptor de pausa

- En la página de GPU Swap.
- Icono en la bandeja del sistema (clic: pausar / reanudar; menú: pausar 30 min, 1 h, 2 h).
- Por HTTP (`POST /pausa`, `DELETE /pausa`), para un comando de K-Desktop (acción HTTP) en un atajo o un menú.

## API (HTTP local, solo 127.0.0.1)

```
POST   /turno            {cliente, necesita: ["bonsai"], prioridad: "inmediata"|"rapida"|"fondo", segundos_estimados, aviso: false}
                         → espera (long-poll) hasta concederlo → {id, caduca_en}
                         → o {denegado: "pausa"|"juego"} al momento si está bloqueado y la prioridad no puede esperar
POST   /turno/{id}/renovar
DELETE /turno/{id}       (soltar)
GET    /estado           quién tiene la GPU, cola, recursos cargados, pausa/juego
GET    /avisos?cliente=  SSE: "suelta <recurso>", "cancela <turno>"
POST   /pausa            {minutos: null|N}
DELETE /pausa
```

Librería cliente en Python (un solo archivo, sin dependencias) para usar con `with`:

```python
with gpuswap.turno("radio-slop", necesita=["bonsai"], prioridad="fondo", segundos=100) as t:
    escribir_dialogo(cancelado=t.cancelado)
```

## Página web

Estado en vivo: quién tiene la GPU, cola, recursos cargados con su VRAM, pausa/juego, historial reciente (incluidos los
cortes). Botón de pausa. Ajustes: presupuesto de VRAM, clientes y sus recursos. Interfaz en español e inglés.

## Tecnología

- Python (uv), servidor HTTP asíncrono, sin base de datos (estado en memoria + ajustes en JSON).
- Arranca con Windows sin ventana (lanzadores `.vbs`, como el resto de programas de `E:\ProjectAI`).
- Puerto **8095** (ocupados: 8080, 8082, 8088, 8090, 8091, 8093, 8096, 8188, 8190, 8770, 2502, 3000, 7090).

## Fases

### Fase 0 — Medición
1. Estructura del repo, uv, tests.
2. Entrada compartida de Bonsai en Llama-Swap (3 slots, `--kv-unified`); elegir contexto total.
3. Medir VRAM y tiempos de carga/descarga de cada recurso: Bonsai (con cada contexto), Libra, ACE-Step,
   FLUX.2 Klein. Medir lo que gasta Windows de base.
4. Tabla de compatibilidades: qué cabe a la vez en 12 GB.

### Fase 1 — Núcleo de turnos
1. Servicio con la API de turnos: pedir (long-poll), renovar, soltar, caducidad.
2. Las tres prioridades y el corte de lo de fondo (aviso "cancela", espera, desalojo).
3. Librería cliente con `with`, señal de cancelado y modo "sin GPU Swap".
4. Tests con clientes simulados.

### Fase 2 — Recursos
1. Llama-Swap: qué hay cargado, slots ocupados, descargar.
2. ComfyUI para las imágenes de Anyone: `/free` al terminar.
3. Recursos dentro de los clientes: canal SSE de avisos ("suelta X").
4. Presupuesto de VRAM, turnos compartidos y desalojo.

### Fase 3 — Juegos y pausa
1. Detección de pantalla completa; corte, descarga y bloqueo hasta que acabe (con margen).
2. Pausa manual (indefinida o con tiempo): API, icono en la bandeja.
3. Presencia del usuario (para el aviso).

### Fase 4 — Aviso en pantalla
1. Ventanita sin foco, siempre encima, semitransparente, cuenta atrás de 10 s, Cancelar / Posponer.
2. Solo para clientes que lo pidan y tras un rato sin actividad suya.

### Fase 5 — Integración
1. Arranque con Windows, lanzadores, página web completa, comando de pausa en K-Desktop.
2. Instrucciones para el chat de Echo y el de Radio Slop (entrada compartida de Bonsai, pedir turno, soltar Libra y
   ACE-Step cuando se les pida, qué hacer sin turno).
3. Anyone lo usa desde su fase 2.
4. Opcional: estado en el hub de KobaNet.

## Decisiones tomadas

- Proyecto propio en `E:\ProjectAI\GPU Swap`.
- Clientes: solo Echo, Radio Slop y Anyone. Para los LLM solo se habla con Llama-Swap (maneja los dos llama.cpp).
- GPU Swap no pasa las peticiones de los programas: solo da turnos y carga/descarga. Cada programa sigue hablando con
  Llama-Swap, ComfyUI, etc. directamente.
- Tres prioridades: inmediata (Echo), rápida (Anyone en conversación), fondo (el resto). Lo de fondo se puede cortar a
  medias; lo inmediato nunca espera.
- Juegos: detección automática; bloquean a todos, Echo incluido. Se descargan Bonsai, Libra y ACE-Step.
- ComfyUI, ACE-Step a mano, Ollama y cualquier otra cosa: interruptor de pausa manual (página, bandeja, K-Desktop),
  indefinida o con tiempo. Sin detección de uso ajeno.
- Parakeet va por CPU: no cuenta.
