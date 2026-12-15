"""Medidor: lo que usa de verdad cada programa (VRAM, RAM, CPU, GPU), sin tamaños escritos a mano.

Cada 2 s, en un hilo aparte:
- La gráfica, con nvidia-smi: VRAM usada y total, uso %, temperatura, consumo, ventilador y reloj.
- Cada proceso, con los contadores de Windows (los del Administrador de tareas): VRAM dedicada y compartida, y uso
  de la GPU. nvidia-smi no sirve aquí: en Windows da «N/A» por proceso. RAM (conjunto de trabajo) y CPU con psutil.

Cada proceso se reparte por su dueño, en este orden:
1. Lo que escucha en el puerto de un modelo (Llama-Swap /running da el puerto de cada modelo; ComfyUI, el suyo), con
   todos sus hijos: Qwen4 en Strata es python strata.py y su hijo strata.exe.
2. Lo que cuelga de un programa cliente (manda su PID al pedir turno): los trabajos de Radio Slop (ACE-Step, Libra…)
   son hijos suyos y cuentan para Radio Slop.
3. El programa de su carpeta: un python, node… cuenta para el proyecto de su .venv o de su carpeta de trabajo (la
   que tiene .git), y sus hijos con él.
4. Si no, su propio nombre (la descripción del ejecutable: «Google Chrome»); lo de C:\\Windows es «Windows».

Tamaños: lo que se mide de cada recurso (un modelo por su puerto; un recurso de un cliente, por lo que ocupa su árbol
de procesos si en ese momento solo tiene ese recurso) da un pico por carga. El árbitro usa el mayor de las últimas
cinco cargas (data/medidas.json); el número de los ajustes solo vale hasta la primera medida.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("gpuswap.medidor")

MIB = 2**20
PERIODO_S = 2.0
HISTORIA_S = 3600  # lo que guarda la gráfica de la página
CLIENTES = ("echo", "radio-slop", "anyone")
PICOS = 5  # cargas que se recuerdan por recurso
MIN_CARGA_MIB = 256  # menos que esto no es un modelo cargado (contexto de CUDA, restos)
INTERPRETES = {"python.exe", "pythonw.exe", "node.exe", "electron.exe", "java.exe", "javaw.exe", "bun.exe",
               "deno.exe"}
MARCAS_ENTORNO = {".venv", "venv", "node_modules", "python_embeded", "env", ".env"}
WINDIR = os.environ.get("WINDIR", r"C:\Windows").lower().rstrip("\\") + "\\"
CARPETAS_NO = {Path.home().as_posix().lower(), WINDIR.rstrip("\\").replace("\\", "/")}


# ---------- de qué programa es cada proceso ----------

def proyecto_de(exe: str | None, cwd: str | None, es_raiz=None) -> str | None:
    """El proyecto de un intérprete: la carpeta de delante del .venv/node_modules del ejecutable o, si no, la de
    trabajo (subiendo hasta la que tenga .git). es_raiz(carpeta) -> bool se puede cambiar en los tests."""
    es_raiz = es_raiz or (lambda c: (c / ".git").exists())
    if exe:
        partes = Path(exe).parts
        for i, p in enumerate(partes):
            if p.lower() in MARCAS_ENTORNO and i > 1:
                return partes[i - 1]
    if not cwd:
        return None
    c = Path(cwd)
    if c.as_posix().lower() in CARPETAS_NO or c.as_posix().lower().startswith(WINDIR.replace("\\", "/")) \
            or c.parent == c:
        return None
    for d in [c, *c.parents]:
        if d.parent == d:
            break
        if es_raiz(d):
            return d.name
    return c.name


@dataclass
class Proc:
    pid: int
    ppid: int
    nombre: str  # el del ejecutable, en minúsculas: python.exe
    creado: float
    ram: int = 0  # bytes
    cpu: float = 0.0  # % de todo el procesador (como el Administrador de tareas)
    vram: int = 0  # bytes, dedicada
    compartida: int = 0  # bytes de RAM que la GPU usa como VRAM (desbordamiento)
    gpu: float = 0.0  # % del motor más usado


@dataclass
class Info:
    exe: str | None = None
    cwd: str | None = None
    descripcion: str | None = None
    cmd: str | None = None


@dataclass
class Grupo:
    id: str
    nombre: str
    tipo: str  # modelo | programa | app | windows | otros
    recurso: str | None = None
    detalle: str | None = None  # el id del modelo de Llama-Swap…
    procesos: list[Proc] = field(default_factory=list)

    def suma(self, campo: str):
        return sum(getattr(p, campo) for p in self.procesos)


def hijos_de(procs: dict[int, Proc]) -> dict[int, list[int]]:
    """Hijos por padre. Un padre creado después que el hijo es otro proceso que heredó el PID: no cuenta."""
    h: dict[int, list[int]] = {}
    for p in procs.values():
        padre = procs.get(p.ppid)
        if padre is not None and padre.pid != p.pid and padre.creado <= p.creado + 1:
            h.setdefault(p.ppid, []).append(p.pid)
    return h


def arbol(pid: int, hijos: dict[int, list[int]]) -> list[int]:
    fuera, pila, vistos = [], [pid], set()
    while pila:
        x = pila.pop()
        if x in vistos:
            continue
        vistos.add(x)
        fuera.append(x)
        pila.extend(hijos.get(x, []))
    return fuera


def repartir(procs: dict[int, Proc], raices: list[tuple[int, dict]], info) -> dict[str, Grupo]:
    """raices: [(pid, {id, nombre, tipo, recurso, detalle})] en orden de preferencia: cada una se lleva su árbol de
    procesos. info(pid) -> Info. El resto va por su programa (intérpretes con proyecto) o por su nombre."""
    hijos = hijos_de(procs)
    grupos: dict[str, Grupo] = {}
    dueño: dict[int, str] = {}

    def grupo(d: dict) -> Grupo:
        g = grupos.get(d["id"])
        if g is None:
            g = grupos[d["id"]] = Grupo(d["id"], d["nombre"], d.get("tipo", "programa"), d.get("recurso"),
                                        d.get("detalle"))
        return g

    for pid, d in raices:
        if pid not in procs:
            continue
        for x in arbol(pid, hijos):
            if x not in dueño:
                dueño[x] = d["id"]
                grupo(d).procesos.append(procs[x])

    def propio(p: Proc) -> dict | None:
        """El programa de un intérprete con proyecto (None si no lo es)."""
        if p.nombre not in INTERPRETES:
            return None
        i = info(p.pid)
        proy = proyecto_de(i.exe, i.cwd)
        return {"id": "prog:" + proy.lower(), "nombre": proy, "tipo": "programa"} if proy else None

    cache: dict[int, dict | None] = {}

    def programa(pid: int, prof: int = 0) -> dict | None:
        """El primer intérprete con proyecto subiendo desde este proceso (él incluido)."""
        if pid in cache:
            return cache[pid]
        p = procs[pid]
        r = propio(p)
        if r is None and prof < 16:
            padre = procs.get(p.ppid)
            if padre is not None and padre.pid != pid and padre.creado <= p.creado + 1:
                r = programa(padre.pid, prof + 1)
        cache[pid] = r
        return r

    for p in procs.values():
        if p.pid in dueño or p.pid in (0, 4):
            continue
        d = programa(p.pid)
        if d is None:
            i = info(p.pid)
            exe = (i.exe or "").lower()
            if p.nombre in ("system", "registry", "memory compression", "memcompression", "secure system", "?") or exe.startswith(WINDIR):
                d = {"id": "windows", "nombre": "Windows", "tipo": "windows"}
            else:
                n = i.descripcion or (Path(i.exe).stem if i.exe else p.nombre.removesuffix(".exe"))
                d = {"id": "app:" + n.lower(), "nombre": n, "tipo": "app"}
        dueño[p.pid] = d["id"]
        grupo(d).procesos.append(p)
    return grupos


def vram_ajena(usada: int | None, grupos: list[dict], clientes) -> dict:
    """Lo que ocupan los programas que no pasan por GPU Swap (juegos, Blender, una IA a mano…), Windows incluido:
    lo que la gráfica dice que hay usado menos los modelos que GPU Swap puede descargar y lo de sus clientes.
    clientes: ids de grupo de los programas cliente. Los nombres, de mayor a menor y solo los que pesan."""
    if usada is None:
        return {"mib": 0, "programas": []}
    propios = [g for g in grupos if g["tipo"] == "modelo" or g["id"] in clientes]
    otros = sorted((g for g in grupos if g not in propios and g["tipo"] != "windows" and g["vram"] >= 512),
                   key=lambda g: -g["vram"])
    return {"mib": max(0, usada - sum(g["vram"] for g in propios)), "programas": [g["nombre"] for g in otros[:3]]}


# ---------- tamaños aprendidos ----------

class Tamaños:
    """El pico de cada carga de cada recurso; el árbitro usa el mayor de las últimas PICOS."""

    def __init__(self, archivo: Path | None):
        self.archivo = archivo
        self.picos: dict[str, list[int]] = {}
        self.actual: dict[str, int] = {}
        self._cerrojo = threading.Lock()
        if archivo is not None and archivo.exists():
            try:
                d = json.loads(archivo.read_text(encoding="utf-8"))
                self.picos = {r: [int(x) for x in v.get("picos", [])][-PICOS:] for r, v in d.items()}
            except (ValueError, AttributeError, TypeError):
                log.warning("medidas.json no se puede leer: empiezo de cero")

    def observar(self, medidas: dict[str, int]):
        """medidas: recurso -> MiB que ocupa ahora (solo los que se pueden medir sin dudas)."""
        cambio = False
        with self._cerrojo:
            for r, mib in medidas.items():
                if mib >= MIN_CARGA_MIB:
                    self.actual[r] = max(self.actual.get(r, 0), mib)
            for r in [r for r in self.actual if medidas.get(r, 0) < MIN_CARGA_MIB]:
                self.picos[r] = (self.picos.get(r, []) + [self.actual.pop(r)])[-PICOS:]
                cambio = True
        if cambio:
            self.guardar()

    def mib(self, recurso: str) -> int | None:
        with self._cerrojo:
            v = self.picos.get(recurso, []) + ([self.actual[recurso]] if recurso in self.actual else [])
        return max(v) if v else None

    def olvidar(self, recurso: str | None = None):
        with self._cerrojo:
            for r in ([recurso] if recurso else list(self.picos) + list(self.actual)):
                self.picos.pop(r, None)
                self.actual.pop(r, None)
        self.guardar()

    def describir(self) -> dict:
        with self._cerrojo:
            return {r: {"picos": list(self.picos.get(r, [])), "ahora": self.actual.get(r)}
                    for r in set(self.picos) | set(self.actual)}

    def guardar(self):
        if self.archivo is None:
            return
        with self._cerrojo:
            d = {r: {"picos": v} for r, v in self.picos.items() if v}
        try:
            self.archivo.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.archivo.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
            tmp.replace(self.archivo)
        except OSError as e:
            log.warning("no he podido guardar las medidas: %s", e)


# ---------- lectura (Windows) ----------

class _Contadores:
    """Los contadores de GPU por proceso de Windows (PDH), en la gráfica de NVIDIA (la de más VRAM dedicada)."""

    def __init__(self):
        import win32pdh
        self.pdh = win32pdh
        self.q = win32pdh.OpenQuery()
        self.c = {n: win32pdh.AddEnglishCounter(self.q, ruta) for n, ruta in {
            "ded": r"\GPU Process Memory(*)\Dedicated Usage",
            "comp": r"\GPU Process Memory(*)\Shared Usage",
            "motor": r"\GPU Engine(*)\Utilization Percentage",
            "tarjeta": r"\GPU Adapter Memory(*)\Dedicated Usage",
        }.items()}
        win32pdh.CollectQueryData(self.q)

    def _leer(self, n) -> dict[str, float]:
        try:
            return self.pdh.GetFormattedCounterArray(self.c[n], self.pdh.PDH_FMT_DOUBLE)
        except self.pdh.error:
            return {}

    def leer(self) -> dict[int, tuple[int, int, float]]:
        """pid -> (VRAM dedicada, compartida, % de GPU)."""
        self.pdh.CollectQueryData(self.q)
        tarjetas = self._leer("tarjeta")
        if not tarjetas:
            return {}
        luid = max(tarjetas, key=tarjetas.get)  # luid_0x..._0x..._phys_0

        def por_pid(datos):
            for inst, v in datos.items():
                if luid in inst and inst.startswith("pid_"):
                    yield int(inst.split("_", 2)[1]), inst, v

        r: dict[int, list] = {}
        for pid, _, v in por_pid(self._leer("ded")):
            r.setdefault(pid, [0, 0, 0.0])[0] += int(v)
        for pid, _, v in por_pid(self._leer("comp")):
            r.setdefault(pid, [0, 0, 0.0])[1] += int(v)
        motores: dict[tuple[int, str], float] = {}
        for pid, inst, v in por_pid(self._leer("motor")):
            tipo = inst.rsplit("engtype_", 1)[-1]
            motores[(pid, tipo)] = motores.get((pid, tipo), 0.0) + v
        for (pid, _), v in motores.items():
            x = r.setdefault(pid, [0, 0, 0.0])
            x[2] = max(x[2], min(100.0, v))
        return {pid: tuple(v) for pid, v in r.items()}


def _descripcion(exe: str) -> str | None:
    import win32api
    try:
        lang, cp = win32api.GetFileVersionInfo(exe, "\\VarFileInfo\\Translation")[0]
        d = win32api.GetFileVersionInfo(exe, f"\\StringFileInfo\\{lang:04X}{cp:04X}\\FileDescription")
        return d.strip() or None
    except Exception:  # sin recursos de versión, sin permiso…
        return None


NVSMI = ["memory.used", "memory.total", "utilization.gpu", "temperature.gpu", "power.draw", "power.limit",
         "fan.speed", "clocks.gr", "name"]


def _nvidia_smi() -> dict | None:
    try:
        r = subprocess.run(["nvidia-smi", f"--query-gpu={','.join(NVSMI)}", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        v = [x.strip() for x in r.stdout.splitlines()[0].split(",")]
    except (OSError, IndexError, subprocess.SubprocessError):
        return None

    def num(x, tipo=float):
        try:
            return tipo(float(x))
        except ValueError:
            return None

    return {"usada": num(v[0], int), "total": num(v[1], int), "uso": num(v[2], int), "temp": num(v[3], int),
            "w": num(v[4]), "w_max": num(v[5]), "ventilador": num(v[6], int), "reloj": num(v[7], int),
            "nombre": v[8]}


class Medidor:
    """contexto() -> {"puertos": {puerto: {id, nombre, tipo, recurso, detalle}},
                      "clientes": {cliente: (pid, creado)}, "recursos_cliente": {cliente: [recursos no compartidos]}}
    Lo llama el hilo del medidor: tiene que devolver copias."""

    def __init__(self, contexto, tamaños: Tamaños, compartidos: set[str]):
        self.contexto, self.tamaños, self.compartidos = contexto, tamaños, compartidos
        self.ultimo: dict | None = None
        self.historia: deque[dict] = deque(maxlen=int(HISTORIA_S / PERIODO_S))
        self.nombres: dict[str, str] = {}  # id de grupo -> nombre, para la historia
        self._info: dict[tuple[int, float], Info] = {}
        self._puertos: dict[int, int] = {}
        self._puertos_t = 0.0
        self._fin = threading.Event()
        self._hilo: threading.Thread | None = None

    def arrancar(self):
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="gpuswap-medidor")
        self._hilo.start()

    def parar(self):
        self._fin.set()

    def _bucle(self):
        try:
            import psutil  # noqa: F401
            cont = _Contadores()
        except Exception:
            log.exception("sin contadores de GPU por proceso: el medidor no arranca")
            return
        while not self._fin.is_set():
            t0 = time.monotonic()
            try:
                self.ultimo = self.muestra(cont)
                self.historia.append(self._punto(self.ultimo))
            except Exception:
                log.exception("fallo midiendo")
            self._fin.wait(max(0.2, PERIODO_S - (time.monotonic() - t0)))

    # ---------- una muestra ----------

    def info(self, p: Proc) -> Info:
        import psutil
        k = (p.pid, p.creado)
        i = self._info.get(k)
        if i is None:
            i = Info()
            try:
                pr = psutil.Process(p.pid)
                i.exe = pr.exe() or None
                if p.nombre in INTERPRETES:
                    i.cwd = pr.cwd()
                    i.cmd = " ".join(pr.cmdline()[1:])[:300]
            except (psutil.Error, OSError):
                pass
            if i.exe and p.nombre not in INTERPRETES:
                i.descripcion = _descripcion(i.exe)
            self._info[k] = i
        return i

    def _escuchan(self, puertos: set[int]) -> dict[int, int]:
        """puerto -> pid que escucha en él (se mira cada 6 s; cambia poco)."""
        import psutil
        if time.monotonic() - self._puertos_t > 6 or not puertos <= self._puertos.keys():
            self._puertos_t = time.monotonic()
            try:
                self._puertos = {c.laddr.port: c.pid for c in psutil.net_connections("tcp")
                                 if c.status == psutil.CONN_LISTEN and c.pid}
            except (psutil.Error, OSError):
                self._puertos = {}
        return {p: self._puertos[p] for p in puertos if p in self._puertos}

    def muestra(self, cont: _Contadores) -> dict:
        import psutil
        gpu_p = cont.leer()
        procs: dict[int, Proc] = {}
        nucleos = psutil.cpu_count() or 1
        for p in psutil.process_iter(["pid", "ppid", "name", "create_time", "memory_info", "cpu_percent"]):
            i = p.info
            if i["memory_info"] is None:
                continue
            g = gpu_p.get(i["pid"], (0, 0, 0.0))
            procs[i["pid"]] = Proc(i["pid"], i["ppid"] or 0, (i["name"] or "?").lower(), i["create_time"] or 0.0,
                                   i["memory_info"].rss, (i["cpu_percent"] or 0.0) / nucleos, g[0], g[1], g[2])
        vivos = {(p.pid, p.creado) for p in procs.values()}
        self._info = {k: v for k, v in self._info.items() if k in vivos}

        ctx = self.contexto()
        raices: list[tuple[int, dict]] = []
        escuchan = self._escuchan(set(ctx.get("puertos", {})))
        for puerto, d in ctx.get("puertos", {}).items():
            if puerto in escuchan:
                raices.append((escuchan[puerto], d))
        clientes: dict[str, int] = {}
        # También por el nombre: recién arrancado, GPU Swap aún no sabe el PID de sus clientes.
        de_clientes = {"prog:" + c.replace("-", " ") for c in CLIENTES}
        for cliente, (pid, creado) in ctx.get("clientes", {}).items():
            p = procs.get(pid)
            if p is not None and abs(p.creado - creado) < 1:
                clientes[cliente] = pid
                i = self.info(p)
                proy = proyecto_de(i.exe, i.cwd) or cliente
                de_clientes.add("prog:" + proy.lower())
                raices.append((pid, {"id": "prog:" + proy.lower(), "nombre": proy, "tipo": "programa"}))
        grupos = repartir(procs, raices, lambda pid: self.info(procs[pid]))

        # Lo que se puede medir de cada recurso, para aprender su tamaño.
        medidas: dict[str, int] = {}
        for g in grupos.values():
            if g.tipo == "modelo" and g.recurso:
                medidas[g.recurso] = medidas.get(g.recurso, 0) + g.suma("vram") // MIB
        hijos = hijos_de(procs)
        for cliente, pid in clientes.items():
            propios = [r for r in ctx.get("recursos_cliente", {}).get(cliente, []) if r not in self.compartidos]
            if len(propios) == 1:
                medidas[propios[0]] = sum(procs[x].vram for x in arbol(pid, hijos)) // MIB
        self.tamaños.observar(medidas)

        nv = _nvidia_smi() or {}
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        total_vram = sum(p.vram for p in procs.values())
        total_ram = sum(p.ram for p in procs.values())
        salida = []
        for g in grupos.values():
            vram, ram = g.suma("vram"), g.suma("ram")
            if vram < 16 * MIB and ram < 64 * MIB:
                continue
            lista = sorted(g.procesos, key=lambda p: (p.vram, p.ram), reverse=True)
            salida.append({
                "id": g.id, "nombre": g.nombre, "tipo": g.tipo, "recurso": g.recurso, "detalle": g.detalle,
                "vram": vram // MIB, "compartida": g.suma("compartida") // MIB, "ram": ram // MIB,
                "cpu": round(g.suma("cpu"), 1), "gpu": round(min(100.0, g.suma("gpu")), 1), "n": len(g.procesos),
                "procesos": [self._proc(p) for p in lista[:12] if p.vram >= 8 * MIB or p.ram >= 32 * MIB],
            })
        if nv.get("usada") is not None:
            # Lo que la gráfica tiene ocupado y no es de ningún proceso: controlador, reservas de Windows.
            resto = nv["usada"] - total_vram // MIB
            if resto > 16:
                salida.append({"id": "driver", "nombre": "driver", "tipo": "windows", "vram": resto, "compartida": 0,
                               "ram": 0, "cpu": 0, "gpu": 0, "n": 0, "procesos": []})
        ram_usada = (vm.total - vm.available) // MIB
        resto_ram = ram_usada - total_ram // MIB
        if resto_ram > 64:
            salida.append({"id": "kernel", "nombre": "kernel", "tipo": "windows", "vram": 0, "compartida": 0,
                           "ram": resto_ram, "cpu": 0, "gpu": 0, "n": 0, "procesos": []})
        salida.sort(key=lambda g: (g["vram"], g["ram"]), reverse=True)
        for g in salida:
            self.nombres[g["id"]] = g["nombre"]
        return {
            "t": time.time(),
            "gpu": {**nv, "compartida": sum(p.compartida for p in procs.values()) // MIB},
            "ram": {"usada": ram_usada, "total": vm.total // MIB, "swap_usada": sw.used // MIB,
                    "swap_total": sw.total // MIB, "cpu": round(psutil.cpu_percent(), 1)},
            "grupos": salida,
            "medidas": medidas,
            "ajena": vram_ajena(nv.get("usada"), salida, de_clientes),
        }

    def _proc(self, p: Proc) -> dict:
        i = self.info(p) if p.nombre in INTERPRETES else (self._info.get((p.pid, p.creado)) or Info())
        return {"pid": p.pid, "nombre": p.nombre, "descripcion": i.descripcion, "cmd": i.cmd,
                "vram": p.vram // MIB, "compartida": p.compartida // MIB, "ram": p.ram // MIB,
                "cpu": round(p.cpu, 1), "gpu": round(p.gpu, 1)}

    @staticmethod
    def _punto(m: dict) -> dict:
        g, r = m["gpu"], m["ram"]
        return {"t": round(m["t"], 1), "v": g.get("usada"), "r": r["usada"], "u": g.get("uso"), "c": g.get("temp"),
                "w": g.get("w"), "s": g.get("compartida"), "k": r.get("cpu"),
                "gv": {x["id"]: x["vram"] for x in m["grupos"] if x["vram"] >= 32},
                "gr": {x["id"]: x["ram"] for x in m["grupos"] if x["ram"] >= 128}}

    def desde(self, t: float) -> list[dict]:
        return [p for p in list(self.historia) if p["t"] > t]
