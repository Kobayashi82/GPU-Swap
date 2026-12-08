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
| `letras` | Radio Slop | Letra sincronizada de canciones reales (separador de voz + Whisper large-v3-turbo + MMS_FA), en su propio proceso. Sin medir todavía. |

Parakeet (Echo) va por CPU: no es un recurso. Si algún cliente cambia de TTS a uno por CPU, se quita de aquí.

Los recursos que viven dentro de un programa (Libra, ACE-Step…) los carga y descarga ese programa; GPU Swap solo le
dice cuándo. Cada cliente mantiene abierto un canal (SSE) por el que recibe "suelta X" y "cancela".

## Mediciones (fase 0, 8-12-2026)

RTX 4070 Super: 12 282 MiB. Windows con VS Code y Chrome abiertos: unos 480 MiB. Scripts en `medicion/`.

| Recurso | VRAM cargado | Pico trabajando | Carga | Descarga | Trabajo |
|---|---|---|---|---|---|
| Bonsai, 3 slots, 16k | 8,5 GB | 8,6 GB | 3 s | 0,5 s | 80-88 tokens/s con una petición |
| Bonsai, 3 slots, 24k | 8,9 GB | 8,9 GB | 3 s | 0,5 s | |
| **Bonsai, 3 slots, 32k** (elegido) | 9,2 GB | 9,3 GB | 3 s | 0,5 s | 3 peticiones a la vez: ~47 tokens/s cada una |
| Bonsai, 3 slots, 48k | 9,8 GB | 9,9 GB | 3 s | 0,5 s | |
| Bonsai, 3 slots, 64k | 10,4 GB | 10,5 GB | 3 s | 0,5 s | |
| Libra (proceso de Radio Slop) | 1,3 GB | 2,0 GB | 2 s (5 s con el arranque de Python) | al salir | 2,5 s por un diálogo de dos frases |
| ACE-Step (DiT + LM 1,7B con vLLM) | 9,4 GB | 10,7 GB | 41 s | al salir | 9 s por canción de 30 s |
| ComfyUI vacío | 0,2 GB | | 11 s en arrancar | | |
| FLUX.2 Klein 9B fp8 + Qwen3 8B (ComfyUI, 1024², 4 pasos) | 10,0 GB | 10,8 GB | +7 s en la primera imagen | `/free`: 0,2 s | 3 s por imagen en caliente, 10 s en frío |

Bonsai gasta unos 8,1 GB fijos más ~40 MiB por cada 1k de contexto (caché q8_0). La carga es de 3 s con el archivo
en la caché de Windows; desde disco frío será algo más.

**Contexto de la entrada compartida: 32 768** en total para los 3 slots (`--kv-unified`: cada programa usa lo que
necesita del total). Con Libra a la vez (el caso de Echo) el pico es 11,7 GB y quedan 580 MiB libres; Libra no va
más lento. Si se viera que se desborda (Chrome con muchas pestañas, etc.), se baja a 24 576 (quedan 925 MiB).

### Modos de ACE-Step

Mismas dos canciones (30 s y 90 s, misma semilla) con los dos DiT y los dos motores del LM:

| Modo | VRAM (cargado / pico) | Carga | 30 s | 90 s |
|---|---|---|---|---|
| **turbo + vLLM** (el de Radio Slop) | 9,5 / 10,8 GB | 40 s | 8,8 s | 12,4 s |
| turbo + PyTorch (`RADIO_LM=pt`) | 5,5 / 8,8 GB | 27 s | 15,0 s | 25,0 s |
| xl-turbo + vLLM | 10,6 / 11,4 GB | 44 s | 30,6 s | 70,4 s |
| xl-turbo + PyTorch | 10,6 / 11,4 GB | 29 s | 30,5 s | 69,8 s |

Decisión: Radio Slop sigue con **turbo + vLLM** (lo más rápido). turbo + PyTorch cabría con Libra, pero no con
Bonsai, así que no evita los cortes; queda como opción. xl-turbo es 3-6 veces más lento.

### Qué cabe a la vez en 12 GB

| | Bonsai 32k | Libra | ACE-Step | Klein 9B |
|---|---|---|---|---|
| **Bonsai 32k** | — | ✅ justo (11,7 GB) | ❌ | ❌ |
| **Libra** | ✅ justo | ✅ (dos Libra, 4 GB) | ❌ (12,7 GB) | ❌ |
| **ACE-Step** | ❌ | ❌ | — | ❌ |
| **Klein 9B** | ❌ | ❌ | ❌ | — |

En la práctica hay tres grupos que se excluyen: **Bonsai (+ Libra)**, **ACE-Step** y **ComfyUI**. Consecuencias:

- Echo (Bonsai + Libra) y Anyone (Bonsai) caben juntos y con Radio Slop escribiendo o locutando.
- Cuando Radio Slop está con ACE-Step, cualquier petición de Bonsai obliga a cortarlo. Volver a cargar ACE-Step cuesta
  41 s, así que para lo de fondo (Anyone despertando) conviene esperar al final de la canción (~10 s) en vez de
  cortar; para Echo y Anyone en conversación se corta.
- Las imágenes de Anyone van siempre en un turno aparte, sin Bonsai: se descarga Bonsai (0,5 s), se hace la
  imagen, `/free` (0,2 s), y Bonsai vuelve a cargarse con la siguiente petición (3 s).
- Si algún día ACE-Step ocupa menos (el LM con otro motor que no sea vLLM, que reserva memoria de más), podría caber
  con Libra.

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

## API (HTTP local, solo 127.0.0.1:8095)

```
POST   /turno              {cliente, necesita: ["bonsai"], prioridad: "inmediata"|"rapida"|"fondo",
                            segundos_estimados, aviso: false, espera: 20}
                           → 200 {id, estado: "activo", caduca_en, renovar_cada}
                           → 200 {id, estado: "esperando", posicion} si pasan `espera` s sin concederlo
                           → 409 {denegado: "pausa"|"juego"|"no_cabe"}   (lo de fondo no se deniega: espera)
POST   /turno/{id}/esperar {espera}  → sigue esperando en la cola, igual que arriba
POST   /turno/{id}/renovar {espera}  → renueva y escucha (long-poll) hasta que cambie el estado:
                           → 200 {estado: "activo"} | 200 {estado: "cancelando", cancelar: true, motivo, plazo_en}
                           → 410 si ya acabó (terminado, caducado, cortado) | 404 si no existe
DELETE /turno/{id}         soltar (también para dejar la cola)
GET    /turno/{id}
GET    /estado             activos, cola, VRAM en uso según los turnos, bloqueo, historial
POST   /pausa              {minutos: null|N}
DELETE /pausa
GET    /avisos?cliente=    (fase 2) SSE: "suelta <recurso>"
```

Al cortar un turno, su dueño se entera al momento por la renovación que tiene escuchando, y tiene **3 s** para soltar;
después se le quita (en la fase 2, GPU Swap descargará lo suyo). Un turno que no se renueva en 30 s caduca; uno en
cola que nadie espera en 30 s se quita.

Librería cliente: `src/gpuswap/cliente.py`, un solo archivo sin dependencias que se copia tal cual a cada programa:

```python
from gpuswap_cliente import turno, Denegado

with turno("radio-slop", ["bonsai"], prioridad="fondo", segundos=100) as t:
    for trozo in escribir_dialogo():
        if t.cancelado():
            break               # GPU Swap pide la GPU: se repite más tarde
```

Si GPU Swap no está en marcha, el bloque se ejecuta igual (`t.sin_gpuswap`). Con juego o pausa, lo inmediato y lo
rápido reciben `Denegado`; lo de fondo espera (o `espera_max=N` para no esperar más de N s).

## Página web

Estado en vivo: quién tiene la GPU, cola, recursos cargados con su VRAM, pausa/juego, historial reciente (incluidos los
cortes). Botón de pausa. Ajustes: presupuesto de VRAM, clientes y sus recursos. Interfaz en español e inglés.

## Tecnología

- Python (uv), servidor HTTP asíncrono, sin base de datos (estado en memoria + ajustes en JSON).
- Arranca con Windows sin ventana (lanzadores `.vbs`, como el resto de programas de `E:\ProjectAI`).
- Puerto **8095** (ocupados: 8080, 8082, 8088, 8090, 8091, 8093, 8096, 8188, 8190, 8770, 2502, 3000, 7090).

## Fases

### Fase 0 — Medición
1. ✅ Estructura del repo, uv, tests.
2. ✅ Entrada compartida de Bonsai en Llama-Swap (3 slots, `--kv-unified`, 32k en total).
3. ✅ Medir VRAM y tiempos de carga/descarga de cada recurso: Bonsai (con cada contexto), Libra, ACE-Step,
   FLUX.2 Klein. Medir lo que gasta Windows de base. Falta `letras` de Radio Slop (se mide en la fase 2).
4. ✅ Tabla de compatibilidades: qué cabe a la vez en 12 GB.

### Fase 1 — Núcleo de turnos
1. ✅ Servicio con la API de turnos: pedir (long-poll), renovar, soltar, caducidad.
2. ✅ Las tres prioridades y el corte de lo de fondo (aviso "cancela", espera, desalojo).
3. ✅ Librería cliente con `with`, señal de cancelado y modo "sin GPU Swap".
4. ✅ Tests con clientes simulados.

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
