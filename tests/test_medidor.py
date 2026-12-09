"""Medidor: de quién es cada proceso y tamaños aprendidos (sin leer Windows: tablas de procesos inventadas)."""

from pathlib import Path

from gpuswap.ajustes import Ajustes
from gpuswap.medidor import MIB, Info, Proc, Tamaños, proyecto_de, repartir
from gpuswap.nucleo import Arbitro


def test_proyecto_por_venv_y_por_carpeta():
    raiz = lambda c: c.name in ("Radio Slop", "Echo")  # noqa: E731
    assert proyecto_de(r"E:\ProjectAI\Radio Slop\.venv\Scripts\python.exe", None, raiz) == "Radio Slop"
    assert proyecto_de(r"E:\ProjectAI\Echo\node_modules\electron\dist\electron.exe", None, raiz) == "Echo"
    # Python de uv: el ejecutable no dice nada; la carpeta de trabajo sí (subiendo hasta la que tiene .git)
    uv = r"C:\Users\Kobay\AppData\Roaming\uv\python\cpython-3.12\python.exe"
    assert proyecto_de(uv, r"E:\ProjectAI\Echo\core", raiz) == "Echo"
    assert proyecto_de(uv, r"E:\ProjectAI\Otra", raiz) == "Otra"
    assert proyecto_de(uv, "C:\\Windows\\System32", raiz) is None
    assert proyecto_de(uv, "E:\\", raiz) is None


def _procs(*filas):
    return {pid: Proc(pid, ppid, nombre, creado, ram * MIB, 0.0, vram * MIB)
            for pid, ppid, nombre, creado, vram, ram in filas}


def test_repartir_modelo_cliente_programa_y_apps():
    procs = _procs(
        (10, 1, "llama-swap.exe", 1, 0, 60),
        (11, 10, "python.exe", 2, 0, 170),       # strata.py: escucha en el puerto del modelo
        (12, 11, "strata.exe", 3, 8694, 34000),  # el motor, hijo suyo
        (20, 1, "python.exe", 1, 0, 50),         # Radio Slop producir (cliente)
        (21, 20, "python.exe", 5, 9800, 3000),   # ACE-Step, hijo: cuenta para Radio Slop
        (30, 1, "python.exe", 1, 0, 250),        # Radio Slop emitir: no es cliente, va por su carpeta
        (40, 1, "chrome.exe", 1, 50, 400),
        (41, 40, "chrome.exe", 2, 0, 300),
        (50, 1, "dwm.exe", 1, 300, 100),
        (60, 999, "node.exe", 1, 0, 80),         # su padre ya no existe
    )
    infos = {
        11: Info(r"E:\LLM\Strata\python\python.exe", r"E:\LLM\Llama-Swap"),
        20: Info(r"C:\uv\python.exe", r"E:\ProjectAI\Radio Slop"),
        21: Info(r"E:\ProjectAI\ACE Step\.venv\Scripts\python.exe", r"E:\ProjectAI\ACE Step"),
        30: Info(r"C:\uv\python.exe", r"E:\ProjectAI\Radio Slop"),
        40: Info(r"C:\Program Files\Google\Chrome\chrome.exe", descripcion="Google Chrome"),
        41: Info(r"C:\Program Files\Google\Chrome\chrome.exe", descripcion="Google Chrome"),
        50: Info(r"C:\Windows\System32\dwm.exe", descripcion="Administrador de ventanas"),
        60: Info(r"C:\node\node.exe", None),
        10: Info(r"E:\LLM\Llama-Swap\llama-swap.exe"),
    }
    raices = [
        (11, {"id": "modelo:qwen4", "nombre": "qwen4", "tipo": "modelo", "recurso": "qwen4"}),
        (20, {"id": "prog:radio slop", "nombre": "Radio Slop", "tipo": "programa"}),
    ]
    g = repartir(procs, raices, lambda pid: infos.get(pid, Info()))
    assert {p.pid for p in g["modelo:qwen4"].procesos} == {11, 12}
    assert g["modelo:qwen4"].suma("vram") == 8694 * MIB
    assert {p.pid for p in g["prog:radio slop"].procesos} == {20, 21, 30}
    assert {p.pid for p in g["app:google chrome"].procesos} == {40, 41}
    assert [p.pid for p in g["windows"].procesos] == [50]
    assert "app:llama-swap" in g and "app:node" in g


def test_un_pid_reutilizado_no_es_hijo():
    # El 5 se creó después que el 6: el 6 no puede ser hijo suyo (Windows reutiliza PIDs).
    procs = _procs((5, 1, "python.exe", 100, 0, 10), (6, 5, "game.exe", 50, 4000, 10))
    raices = [(5, {"id": "modelo:x", "nombre": "x", "tipo": "modelo", "recurso": "qwen4"})]
    g = repartir(procs, raices, lambda pid: Info(r"C:\Games\game.exe"))
    assert [p.pid for p in g["modelo:x"].procesos] == [5]
    assert "app:game" in g


def test_tamaños_pico_por_carga_y_maximo_de_las_ultimas(tmp_path: Path):
    archivo = tmp_path / "medidas.json"
    t = Tamaños(archivo)
    assert t.mib("qwen4") is None
    t.observar({"qwen4": 300})
    t.observar({"qwen4": 8694})
    t.observar({"qwen4": 8500})
    assert t.mib("qwen4") == 8694  # durante la carga, ya cuenta
    t.observar({})  # descargado: se cierra la carga
    assert t.picos["qwen4"] == [8694] and not t.actual
    t.observar({"qwen4": 100})  # restos: no es una carga
    t.observar({})
    assert t.picos["qwen4"] == [8694]
    for v in (8000, 8100, 8200, 8300, 8400):
        t.observar({"qwen4": v})
        t.observar({})
    assert t.picos["qwen4"] == [8000, 8100, 8200, 8300, 8400] and t.mib("qwen4") == 8400
    assert Tamaños(archivo).mib("qwen4") == 8400  # se guarda
    t.olvidar("qwen4")
    assert t.mib("qwen4") is None and Tamaños(archivo).mib("qwen4") is None


def test_el_arbitro_usa_lo_medido():
    aj = Ajustes()
    arb = Arbitro(aj)
    assert arb.mib("qwen4") == aj.recursos["qwen4"].mib
    t = Tamaños(None)
    arb.medido = t.mib
    t.observar({"qwen4": 8694})
    assert arb.mib("qwen4") == 8694 and arb.mib("libra") == aj.recursos["libra"].mib


def test_historial_en_disco(tmp_path: Path):
    from gpuswap.nucleo import Historial
    a = tmp_path / "historial.jsonl"
    h = Historial(maxlen=5)
    h.abrir(a)
    for i in range(12):
        h.append({"t": 100 + i, "evento": "pide", "turno": f"t{i}"})
    assert len(h) == 5 and h[-1]["turno"] == "t11"
    assert len(a.read_text(encoding="utf-8").splitlines()) <= 10  # se compacta
    h2 = Historial(maxlen=5)
    h2.abrir(a)  # tras reiniciar: lo de antes y «arranque»
    assert [e["evento"] for e in h2][-1] == "arranque" and h2[-2]["turno"] == "t11"
    assert [e["turno"] for e in h2.desde(110) if "turno" in e] == ["t11"]
