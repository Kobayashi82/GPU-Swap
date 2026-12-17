# GPU Swap — Turnos de GPU para los programas de IA del PC

> Nombre: **GPU Swap** (carpeta `E:\ProjectAI\GPU Swap`, repo `GPU-Swap`, paquete `gpuswap`).

## Idea

Varios programas del PC usan la misma GPU (RTX 4070 Super, 12 GB): Echo (Bonsai + Libra), Radio Slop
(Bonsai + ACE-Step + Libra) y Anyone (Bonsai y, a veces, ComfyUI). Echo y Radio Slop casi nunca se usan a la vez; el
problema es Anyone, que puede generar en cualquier momento. Si coinciden, la VRAM se desborda y el PC va a trompicones.

GPU Swap es un **agente de tráfico**: los programas le piden turno, él decide quién pasa, carga y descarga lo que haga
falta de la VRAM y corta lo que pueda esperar cuando llega algo urgente. Es lo que Llama-Swap hace para los LLM, pero
para todo lo que usan estos programas.

**Clientes: Echo, Radio Slop, K-Fitness y Anyone (aparcado).** Los juegos se detectan solos; para ComfyUI, ACE-Step a mano o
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
- **Sin uso.** Un modelo (Llama-Swap, ComfyUI) que haya usado algún turno y lleve `sin_uso_s` (10 min por defecto,
  ajustable en la página) sin turnos ni nadie en la cola que lo pida se descarga. Lo que el usuario cargue por su cuenta
  no se toca. Un programa puede avisar de que ha acabado por un rato (`POST /suelto`; Anyone cuando el personaje deja
  el comunicador y no hay nada pendiente): se descarga al momento si ningún otro programa lo ha usado en ese rato.
- **Cortar.** Para hacer sitio a algo más prioritario, avisa al que tiene el turno ("cancela"), espera un momento a
  que lo suelte y descarga lo suyo.
- **Caducidad.** El turno se renueva mientras se trabaja. Si un programa se cuelga y deja de renovarlo, GPU Swap se lo
  quita y libera lo suyo.
- **Juegos (automático).** Con un juego o algo a pantalla completa: corta todo, descarga todo lo de sus clientes y no
  da turnos a nadie (Echo incluido) hasta que se cierre, aunque se pase al escritorio con el juego abierto.
- **VRAM ocupada por otros.** Si programas que no pasan por GPU Swap (Blender, una IA a mano…) ocupan tanta VRAM que lo
  de fondo no cabría, lo de fondo espera y la página dice por quién. Echo y Anyone en conversación entran igual. Lo que
  ya está en marcha no se corta.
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
| `qwen4` | Echo, Radio Slop, Anyone (desde el 9-dic) | Llama-Swap: entrada compartida `strata-qwen4-35b-a3b-shared`. Es Qwen4 35B A3B en Strata, con el perfil `E:\ProjectAI\LLM\Strata\qwen4-shared.json`: 24k de contexto y 2,5 GB de VRAM reservados para que quepa Libra, en total 8,9 GB medidos. Atiende una petición cada vez. Se carga con la primera petición (unos 20 s en frío) y se descarga con `/api/models/unload/<m>`. Llama-Swap arranca el Python de Strata directamente: al matarlo cae también el motor. Las entradas de Llama-Swap con «qwen4» en el nombre cuentan como este recurso. |
| `bonsai` | Ninguno por defecto desde el 9-dic (antes Echo, Radio Slop, Anyone) | Llama-Swap: entrada compartida `llama-bonsai2.5-27b-ptq1-shared` (un slot por programa, contexto unificado) y el resto de modelos de Llama-Swap. Se carga con la primera petición y se descarga con `/unload`. `/upstream/<modelo>/slots` dice si está trabajando. |
| `comfyui` | Anyone (imágenes) | ComfyUI en :8188: `POST /free` para soltar modelos al terminar. |
| `libra` | Echo | Dentro del proceso de Echo: GPU Swap le pide que lo suelte por su canal de avisos. |
| `acemusic` (o `acestep`), `libra` | Radio Slop | Dentro de Radio Slop: igual, por su canal de avisos. |
| `letras` | Radio Slop | Letra sincronizada de canciones reales (separador de voz + Whisper large-v3-turbo + MMS_FA), en su propio proceso. |

Parakeet (Echo) va por CPU: no es un recurso. Si algún cliente cambia de TTS a uno por CPU, se quita de aquí.

Los recursos que viven dentro de un programa (Libra, ACE-Step…) los carga y descarga ese programa; GPU Swap solo le
dice cuándo. Cada cliente mantiene abierto un canal (SSE) por el que recibe "suelta X" y "cancela".

## Mediciones (fase 0, 8-12-2026)

RTX 4070 Super: 12 282 MiB. Windows con VS Code y Chrome abiertos: unos 480 MiB. Scripts en `medicion/`.

| Recurso | VRAM cargado | Pico trabajando | Carga | Descarga | Trabajo |
|---|---|---|---|---|---|
| Bonsai, 3 slots, 16k | 8,5 GB | 8,6 GB | 3 s | 0,5 s | 80-88 tokens/s con una petición |
| **Bonsai, 3 slots, 24k** (elegido) | 8,9 GB | 8,9 GB | 3 s | 0,5 s | |
| Bonsai, 3 slots, 32k | 9,2 GB | 9,3 GB | 3 s | 0,5 s | 3 peticiones a la vez: ~47 tokens/s cada una |
| Bonsai, 3 slots, 48k | 9,8 GB | 9,9 GB | 3 s | 0,5 s | |
| Bonsai, 3 slots, 64k | 10,4 GB | 10,5 GB | 3 s | 0,5 s | |
| Libra (proceso de Radio Slop) | 1,3 GB | 2,0 GB | 2 s (5 s con el arranque de Python) | al salir | 2,5 s por un diálogo de dos frases |
| ACE-Step (DiT + LM 1,7B con vLLM) | 9,4 GB | 10,7 GB | 41 s | al salir | 9 s por canción de 30 s |
| Letras de Radio Slop (BS-RoFormer + Whisper + MMS_FA) | | 6,5 GB | | al salir | 54 s por canción de 4 min, con la carga |
| ComfyUI vacío | 0,2 GB | | 11 s en arrancar | | |
| FLUX.2 Klein 9B fp8 + Qwen3 8B (ComfyUI, 1024², 4 pasos) | 10,0 GB | 10,8 GB | +7 s en la primera imagen | `/free`: 0,2 s | 3 s por imagen en caliente, 10 s en frío |

Bonsai gasta unos 8,1 GB fijos más ~40 MiB por cada 1k de contexto (caché q8_0). La carga es de 3 s con el archivo
en la caché de Windows; desde disco frío será algo más.

**Contexto de la entrada compartida: 24 576** en total para los 3 slots (`--kv-unified`: cada programa usa lo que
necesita del total). Primero se eligió 32 768 (con Libra, pico de 11,7 GB y 580 MiB libres esta noche, con Windows
gastando 480 MiB), pero de día Windows (dwm) llega a ~1,1 GB y el 6-dic la entrada de Echo con 32k ya desbordó la
gráfica: se queda en 24 576 (pico de 11,4 GB con Libra), lo mismo que eligió el usuario para Echo. GPU Swap reparte
11 000 MiB.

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

| | Bonsai 24k | Libra | ACE-Step | Klein 9B |
|---|---|---|---|---|
| **Bonsai 24k** | — | ✅ justo (11,4 GB) | ❌ | ❌ |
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

- **Juegos** (`deteccion.py`, cada segundo): es juego si la ventana de delante ocupa su monitor entero (o Windows dice
  que hay una aplicación D3D a pantalla completa, `SHQueryUserNotificationState`) y su programa no está en la lista de
  excluidos (navegadores, reproductores, Echo, VS Code, el explorador…). Los de `juegos_siempre` cuentan aunque vayan
  en ventana. Bloquea tras 3 s seguidos y sigue bloqueado mientras el proceso del juego esté abierto, aunque no esté
  delante; desbloquea 20 s después de cerrarlo. Los de `juegos_solo_delante` (Telegram, K-Fitness), que suelen quedarse
  abiertos, solo bloquean mientras están delante (y 20 s más). Si GPU Swap se reinicia con un juego en segundo plano,
  no lo sabe hasta que vuelve a estar delante. Las tres listas y los márgenes se cambian en la página. Durante el segundo o tres que tarda en
  reaccionar, si el juego se queda sin VRAM el controlador de NVIDIA usa la memoria del sistema (va lento un momento,
  no falla); con un juego no se nota porque tarda más en cargar.
- **VRAM ajena** (`medidor.vram_ajena`, `Arbitro._falta_por_ajena`): lo usado según nvidia-smi menos los modelos de
  Llama-Swap y ComfyUI y lo de los tres clientes; se toma el menor de las tres últimas muestras (unos 6 s). Lo que pase
  de lo normal (total − presupuesto) se resta del sitio si supera `ajena_margen_mib` (1 GB, solo en el archivo).
- **Hay alguien delante**: tiempo desde la última entrada (`GetLastInputInfo`). Decide si se enseña el aviso.
- Lo demás no es automático: ComfyUI, ACE-Step a mano u Ollama van con la pausa manual. Si algún día se olvida a menudo,
  se puede añadir la detección de la cola de ComfyUI.

## Interruptor de pausa

- En la página de GPU Swap (http://127.0.0.1:8095/).
- Icono en la bandeja del sistema, un semáforo (verde libre, azul en uso, naranja pausa, rojo juego). Clic: pausar /
  reanudar; menú: abrir la página, pausar 30 min, 1 h, 2 h, cerrar GPU Swap. Windows 11 lo esconde al principio en
  el desplegable de la bandeja: arrastrarlo a la barra para tenerlo siempre a la vista.
- `GPU Swap - Pausa.vbs` (alterna; `GPU Swap - Pausa.vbs 60` pausa una hora), para un comando de K-Desktop (acción
  `runApp`) en un atajo o un menú.
- Por HTTP (`POST /pausa {minutos}`, `DELETE /pausa`).

## API (HTTP en 0.0.0.0:8095: el PC, la red local y el VPS por WireGuard en 10.0.0.2)

```
POST   /turno              {cliente, necesita: ["bonsai"], prioridad: "inmediata"|"rapida"|"fondo",
                            segundos_estimados, aviso: false, espera: 20}
                           → 200 {id, estado: "activo", caduca_en, renovar_cada}
                           → 200 {id, estado: "esperando", posicion} si pasan `espera` s sin concederlo
                           → 409 {denegado: "pausa"|"juego"}   (lo de fondo no se deniega: espera; por tamaño, a nadie)
POST   /turno/{id}/esperar {espera}  → sigue esperando en la cola, igual que arriba
POST   /turno/{id}/renovar {espera}  → renueva y escucha (long-poll) hasta que cambie el estado:
                           → 200 {estado: "activo"} | 200 {estado: "cancelando", cancelar: true, motivo, plazo_en}
                           → 410 si ya acabó (terminado, caducado, cortado) | 404 si no existe
DELETE /turno/{id}         soltar (también para dejar la cola)
GET    /turno/{id}
GET    /estado             activos, cola, VRAM en uso según los turnos, bloqueo, historial
POST   /pausa              {minutos: null|N}
DELETE /pausa
GET    /avisos?cliente=    SSE: {"tipo": "suelta", "recurso"} | {"tipo": "cancela", "turno"}
POST   /cargado            {cliente, recurso, cargado}: lo que el programa tiene cargado por su cuenta (Libra…)
POST   /liberar            {recursos: [..] | null}: descarga lo que no use ningún turno activo
POST   /suelto             {cliente, recursos: [..] | null}: ese programa no lo necesitará pronto (ver «Sin uso»)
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

**Medición real (2026-12-09, `medidor.py`).** Antes la barra de VRAM restaba tamaños escritos a mano y lo que no
cuadraba salía como «Windows» (Qwen4 en Strata, por ejemplo). Ahora, cada 2 s y en un hilo aparte:
- nvidia-smi para la gráfica; los contadores de Windows `GPU Process Memory` y `GPU Engine` para la VRAM y el uso de
  cada proceso (nvidia-smi da «N/A» por proceso en Windows); psutil para RAM y CPU.
- Cada proceso va a su dueño: lo que escucha en el puerto de un modelo (`/running` de Llama-Swap, ComfyUI) con sus
  hijos; lo que cuelga del PID de un cliente (el cliente lo manda al pedir turno, al avisar de lo cargado y en
  `/avisos`); un intérprete por la carpeta de su .venv o de trabajo (la que tiene .git), con sus hijos; el resto por
  la descripción de su ejecutable, y lo de `C:\Windows` como Windows.
- Tamaños aprendidos: pico de cada carga de un recurso (un modelo por su puerto; un recurso de un cliente si en ese
  momento es el único no compartido que tiene). El árbitro usa el mayor de las últimas 5 (`data/medidas.json`); el de
  los ajustes es solo el inicial. Se pueden olvidar desde la página.
- La página guarda la última hora (`/historia`) y el historial va a `data/historial.jsonl` (`/historial`), 2 000
  eventos, con una fila por turno.

## Tecnología

- Python (uv), servidor HTTP asíncrono, sin base de datos (estado en memoria + ajustes en JSON).
- Arranca con Windows sin ventana (lanzadores `.vbs`, como el resto de programas de `E:\ProjectAI`).
- Arranque: `GPU Swap.vbs` (sin ventana, log en `data/gpuswap.log`); cerrar con `GPU Swap - Close.vbs`.
- Puerto **8095** (ocupados: 8080, 8082, 8088, 8090, 8091, 8093, 8096, 8188, 8190, 8770, 2502, 3000, 7090).

## Fases

### Fase 0 — Medición
1. ✅ Estructura del repo, uv, tests.
2. ✅ Entrada compartida de Bonsai en Llama-Swap (3 slots, `--kv-unified`, 24k en total).
3. ✅ Medir VRAM y tiempos de carga/descarga de cada recurso: Bonsai (con cada contexto), Libra, ACE-Step,
   FLUX.2 Klein. Medir lo que gasta Windows de base. `letras` de Radio Slop, medido en la fase 2.
4. ✅ Tabla de compatibilidades: qué cabe a la vez en 12 GB.

### Fase 1 — Núcleo de turnos
1. ✅ Servicio con la API de turnos: pedir (long-poll), renovar, soltar, caducidad.
2. ✅ Las tres prioridades y el corte de lo de fondo (aviso "cancela", espera, desalojo).
3. ✅ Librería cliente con `with`, señal de cancelado y modo "sin GPU Swap".
4. ✅ Tests con clientes simulados.

### Fase 2 — Recursos
1. ✅ Llama-Swap: qué hay cargado (`/running`) y descargar (`/api/models/unload/<m>`).
2. ✅ ComfyUI para las imágenes de Anyone: si tiene modelos en la GPU (`/system_stats`) y `/free`.
3. ✅ Recursos dentro de los clientes: `POST /cargado` y canal SSE de avisos ("suelta X").
4. ✅ Presupuesto de VRAM, turnos compartidos y desalojo (lo que lleva más tiempo sin usarse, primero).
5. ✅ Medido `letras` de Radio Slop: pico de 6,5 GB (no cabe con Bonsai; sí con Libra).

### Fase 3 — Juegos y pausa ✅
1. ✅ Detección de juegos (`deteccion.py`): corte, descarga y bloqueo hasta que acabe, con márgenes (3 s para
   bloquear, 20 s para desbloquear; desde el 15-dic, contados tras cerrar el juego). Probado con una ventana a pantalla completa de verdad.
2. ✅ Pausa manual (indefinida o con tiempo): API, página, icono en la bandeja (`bandeja.py`) y
   `GPU Swap - Pausa.vbs` (alterna; con un número, pausa esos minutos).
3. ✅ Presencia del usuario (`GetLastInputInfo`), para el aviso.

### Fase 4 — Aviso en pantalla ✅
1. ✅ Ventanita sin foco (`aviso.py`, proceso aparte con tkinter), siempre encima, semitransparente, abajo a la derecha,
   cuenta atrás de 10 s con barra, Cancelar / Posponer 30 min → el cliente recibe `Denegado("cancelado"|"pospuesto")`.
2. ✅ Solo para clientes que lo pidan (`aviso: true`), con alguien delante (algo tocado en los últimos 2 min) y si ese
   programa no ha usado la GPU en los últimos 10 min.

### Fase 5 — Integración
1. ✅ Arranque con Windows (HKCU\...\Run «GPU Swap» → `wscript.exe "E:\ProjectAI\GPU Swap\GPU Swap.vbs"`),
   lanzadores `GPU Swap.vbs` / `GPU Swap - Close.vbs`, página web completa en http://127.0.0.1:8095/ (estado en
   vivo, VRAM, turnos, historial, pausa, ajustes; español e inglés). Pendiente con el usuario: el comando de
   K-Desktop (una acción `runApp` a `GPU Swap - Pausa.vbs`); hay que añadirlo con K-Desktop cerrado y volver a abrirlo
   como administrador, así que no se hizo de noche.
2. ✅ Echo y Radio Slop integrados (8-12-2026, el usuario dio permiso para hacerlo desde aquí): los dos usan la
   entrada compartida, piden turno y sueltan lo suyo cuando se les pide. Cada uno lleva una copia de
   `src/gpuswap/cliente.py` (`gpuswap_cliente.py`): si cambia, copiarla.
   - Radio Slop (`radio/gpu.py`): turno de fondo por fase (escribir: bonsai, letras, música: acemusic o acestep, voz: libra); si
     se le corta, mata el trabajo y repite la fase cuando vuelve a tener turno. Sin Llama-Swap, su llama-server propio.
   - Echo (`core/echo/gpu.py`): turno inmediato mientras escucha, piensa o habla; avisa de Libra y lo suelta si se le
     pide; descargar su modelo pasa por `/liberar`; con juego o pausa lo dice en pantalla.
   - Probado de verdad: un bloque forzado de Radio Slop cortado por Echo en mitad de ACE-Step (Echo con turno en
     0,6 s, la música se repitió sola), Echo soltando Libra para ACE-Step, y Echo en pausa.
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
  indefinida o con tiempo. Desde el 15-dic también se mira la VRAM ajena, que frena solo lo de fondo.
- Parakeet va por CPU: no cuenta.
