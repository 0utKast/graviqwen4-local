"""Suite completa de benchmarks y criterios de aceptacion de Fase 0 para Qwen4-35B-A3B."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import psutil
from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = Path(__file__).resolve().parent.parent
PROFILE_PATH = ROOT_DIR / "config" / "llama_profile.json"
BENCH_DIR = ROOT_DIR / "benchmarks"
LOGS_DIR = ROOT_DIR / "logs"

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "Lista archivos y subdirectorios de una ruta relativa del proyecto.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa dentro del proyecto, ej. '.' o 'backend/app'."}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Busca rutas de archivos que coincidan con un patron glob.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Patron glob, ej. '**/*.py'."}
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep_search",
            "description": "Busca texto o expresion regular en el codigo del proyecto usando ripgrep.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Texto o regex a buscar."},
                    "path": {"type": "string", "description": "Subcarpeta o archivo donde buscar."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Lee un rango acotado de lineas de un archivo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa del archivo."},
                    "start_line": {"type": "integer", "description": "Linea inicial (1-based)."},
                    "end_line": {"type": "integer", "description": "Linea final (inclusiva)."},
                },
                "required": ["path", "start_line", "end_line"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Reemplaza un bloque exacto de texto en un archivo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa del archivo."},
                    "target": {"type": "string", "description": "Fragmento exacto actual."},
                    "replacement": {"type": "string", "description": "Nuevo fragmento que lo sustituye."},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
]


def query_gpu_memory() -> dict[str, int]:
    out = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=memory.used,memory.free,memory.total",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=10,
    ).strip()
    used, free, total = [int(x.strip()) for x in out.splitlines()[0].split(",")]
    return {"used_mib": used, "free_mib": free, "total_mib": total}


def query_system_ram() -> dict[str, float]:
    vm = psutil.virtual_memory()
    gb = 1024**3
    return {
        "total_gb": round(vm.total / gb, 2),
        "used_gb": round(vm.used / gb, 2),
        "available_gb": round(vm.available / gb, 2),
    }


def stop_process(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def start_llama(profile: dict[str, Any], ctx_size: int, mtp: bool, log_name: str) -> subprocess.Popen[bytes]:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / log_name
    cmd = [
        profile["llama_server_exe"],
        "-m",
        profile["model_path"],
        "--mmproj",
        profile["mmproj_path"],
        "-c",
        str(ctx_size),
        "-np",
        str(profile.get("parallel", 1)),
        "-ngl",
        str(profile.get("n_gpu_layers", 99)),
        "--n-cpu-moe",
        str(profile["n_cpu_moe"]),
        "--load-mode",
        profile.get("load_mode", "mmap"),
        "--lazy-mode",
        profile.get("lazy_mode", "on"),
        "-ot",
        profile.get("override_tensor", "per_layer_token_embd=CPU"),
        "--flash-attn",
        profile.get("flash_attn", "on"),
        "--jinja",
        "--reasoning-format",
        profile.get("reasoning_format", "deepseek"),
        "--metrics",
        "--host",
        profile["host"],
        "--port",
        str(profile["port"]),
    ]
    if mtp:
        cmd.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", str(profile.get("spec_draft_n_max", 3))])

    log_file = log_path.open("wb")
    proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT)
    proc._bench_log_file = log_file  # type: ignore[attr-defined]
    url = f"http://{profile['host']}:{profile['port']}/health"
    deadline = time.monotonic() + 180.0
    with httpx.Client(timeout=10.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                log_file.close()
                raise RuntimeError(f"llama-server fallo al arrancar ({log_name}), codigo {proc.returncode}")
            try:
                r = client.get(url)
                if r.status_code == 200:
                    return proc
            except httpx.HTTPError:
                pass
            time.sleep(1.0)
    stop_process(proc)
    log_file.close()
    raise TimeoutError(f"Timeout esperando /health en {log_name}")


def close_llama(proc: subprocess.Popen[bytes] | None) -> None:
    stop_process(proc)
    log_file = getattr(proc, "_bench_log_file", None)
    if log_file is not None:
        log_file.close()
    time.sleep(2.0)


def run_speed_test(client: httpx.Client, base_url: str, label: str) -> dict[str, Any]:
    # Construir un prompt largo realista (~2000 tokens de codigo Python)
    code_chunk = (
        "class OrderProcessor:\n"
        "    def __init__(self, repo, notifier, tax_rate=0.21):\n"
        "        self.repo = repo\n"
        "        self.notifier = notifier\n"
        "        self.tax_rate = tax_rate\n\n"
        "    def process(self, order_id: str, items: list[dict]) -> dict:\n"
        "        subtotal = sum(i['price'] * i['qty'] for i in items)\n"
        "        total = round(subtotal * (1 + self.tax_rate), 2)\n"
        "        self.repo.save(order_id, total)\n"
        "        self.notifier.send(order_id, total)\n"
        "        return {'order_id': order_id, 'total': total}\n\n"
    )
    long_code = "\n".join(f"# Modulo {idx}\n" + code_chunk for idx in range(22))
    prompt = (
        "Analiza el siguiente bloque de codigo Python y redacta una lista tecnica detallada de "
        "5 mejoras de arquitectura, manejo de errores, tipado y concurrencia con ejemplos concretos.\n\n"
        f"```python\n{long_code}\n```"
    )
    t0 = time.monotonic()
    resp = client.post(
        f"{base_url}/v1/chat/completions",
        json={
            "model": "qwen4",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 420,
            "temperature": 0.2,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=180.0,
    )
    elapsed = time.monotonic() - t0
    resp.raise_for_status()
    data = resp.json()
    timings = data.get("timings", {})
    usage = data.get("usage", {})
    prompt_tps = timings.get("prompt_per_second")
    gen_tps = timings.get("predicted_per_second")
    if gen_tps is None and usage.get("completion_tokens"):
        gen_tps = usage["completion_tokens"] / max(elapsed, 0.01)
    return {
        "label": label,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "elapsed_s": round(elapsed, 2),
        "prompt_tps": round(float(prompt_tps), 2) if prompt_tps else None,
        "gen_tps": round(float(gen_tps), 2) if gen_tps else None,
        "gpu_after": query_gpu_memory(),
        "ram_after": query_system_ram(),
    }


def run_reasoning_test(client: httpx.Client, base_url: str) -> list[dict[str, Any]]:
    cases = [
        {"name": "off_enable_thinking_false", "kwargs": {"enable_thinking": False}},
        {"name": "low_effort", "kwargs": {"enable_thinking": True, "reasoning_effort": "low"}},
        {"name": "high_effort", "kwargs": {"enable_thinking": True, "reasoning_effort": "high"}},
    ]
    results = []
    for c in cases:
        t0 = time.monotonic()
        resp = client.post(
            f"{base_url}/v1/chat/completions",
            json={
                "model": "qwen4",
                "messages": [
                    {
                        "role": "user",
                        "content": "Un servidor tiene 3 workers y cada peticion tarda 40ms en CPU y 60ms en IO. Cuantas RPS teoricas soporta si es sincrono? Responde breve.",
                    }
                ],
                "max_tokens": 1024,
                "temperature": 0.2,
                "chat_template_kwargs": c["kwargs"],
            },
            timeout=120.0,
        )
        elapsed = time.monotonic() - t0
        resp.raise_for_status()
        data = resp.json()
        msg = data["choices"][0]["message"]
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or ""
        has_inline_think = "<think>" in content
        results.append(
            {
                "mode": c["name"],
                "elapsed_s": round(elapsed, 2),
                "completion_tokens": data.get("usage", {}).get("completion_tokens"),
                "reasoning_chars": len(reasoning),
                "content_chars": len(content),
                "has_inline_think_tag": has_inline_think,
                "content_preview": content[:140].replace("\n", " "),
            }
        )
    return results


def validate_tool_call(tool_calls: list[dict[str, Any]], expected_names: set[str]) -> tuple[bool, str]:
    if not tool_calls:
        return False, "No devolvio tool_calls"
    tc = tool_calls[0]
    fn = tc.get("function", {})
    name = fn.get("name")
    if name not in expected_names:
        return False, f"Herramienta inesperada: {name} (esperada {expected_names})"
    raw_args = fn.get("arguments", "{}")
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
    except json.JSONDecodeError as exc:
        return False, f"JSON invalido en arguments: {exc}"
    if not isinstance(args, dict):
        return False, "arguments no es un objeto JSON"

    schema_map = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS_SCHEMA}
    req = schema_map[name].get("required", [])
    props = schema_map[name].get("properties", {})
    for key in req:
        if key not in args:
            return False, f"Falta parametro requerido '{key}'"
        expected_type = props[key]["type"]
        if expected_type == "string" and not isinstance(args[key], str):
            return False, f"Parametro '{key}' debe ser string"
        if expected_type == "integer" and not isinstance(args[key], int):
            return False, f"Parametro '{key}' debe ser integer"
    return True, f"{name}({args})"


def run_tool_calling_suite(client: httpx.Client, base_url: str) -> dict[str, Any]:
    sys_msg = (
        "Eres un agente de ingenieria de software en Windows. Usa siempre las herramientas "
        "disponibles cuando necesites inspeccionar o modificar el proyecto."
    )
    single_cases: list[tuple[str, set[str]]] = [
        ("Lista el contenido de la carpeta raiz del proyecto.", {"list_dir"}),
        ("Explora que hay dentro del subdirectorio 'backend/app'.", {"list_dir"}),
        ("Encuentra todos los archivos Python (*.py) en el repositorio.", {"find_files"}),
        ("Busca todos los archivos TypeScript (.tsx) en el proyecto.", {"find_files"}),
        ("Busca donde aparece la funcion 'verify_jwt' en el codigo.", {"grep_search"}),
        ("Localiza todas las referencias a 'llama_profile.json' dentro de 'scripts'.", {"grep_search"}),
        ("Lee las lineas 1 a 80 del archivo 'backend/app/main.py'.", {"read_file"}),
        ("Muestra las lineas 120 a 160 de 'backend/app/auth.py'.", {"read_file"}),
        ("Reemplaza 'TIMEOUT = 10' por 'TIMEOUT = 30' en 'backend/app/config.py'.", {"edit_file"}),
        ("En 'frontend/src/App.tsx', cambia el texto 'Connect' por 'Conectar'.", {"edit_file"}),
        ("Necesito saber que carpetas hay en 'frontend/src/components'.", {"list_dir"}),
        ("Busca archivos con extension '.json' en todo el proyecto.", {"find_files"}),
        ("Busca la cadena 'CUDA_VISIBLE_DEVICES' en el repositorio.", {"grep_search"}),
        ("Abre las lineas 1 a 50 de 'README.md'.", {"read_file"}),
        ("En 'scripts/start.ps1', sustituye '8080' por '8081'.", {"edit_file"}),
        ("Busca donde se define la clase 'AgentLoop' dentro de 'backend'.", {"grep_search"}),
    ]

    details: list[dict[str, Any]] = []
    passed = 0

    for idx, (prompt, expected) in enumerate(single_cases, start=1):
        resp = client.post(
            f"{base_url}/v1/chat/completions",
            json={
                "model": "qwen4",
                "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": prompt}],
                "tools": TOOLS_SCHEMA,
                "tool_choice": "auto",
                "max_tokens": 1024,
                "temperature": 0.0,
                "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"},
            },
            timeout=120.0,
        )
        resp.raise_for_status()
        msg = resp.json()["choices"][0]["message"]
        ok, info = validate_tool_call(msg.get("tool_calls", []), expected)
        if ok:
            passed += 1
        details.append({"id": idx, "type": "single", "ok": ok, "detail": info})

    # 2 flujos encadenados de 2 pasos cada uno = 4 casos adicionales (total 20)
    chained_scenarios = [
        {
            "user": "Encuentra el error en 'backend/app/auth.py' alrededor de la linea 140 leyendo las lineas 130 a 155 y luego corrige 'if token is None:' a 'if not token:'.",
            "step1_expected": {"read_file"},
            "tool_output": "138: def verify_jwt(token: str | None):\n139:     if token is None:\n140:         raise ValueError('Invalid JWT signature')\n",
            "step2_expected": {"edit_file"},
        },
        {
            "user": "Primero busca donde se usa 'DEFAULT_PORT' en 'backend' y despues lee las lineas 1 a 30 de 'backend/app/settings.py'.",
            "step1_expected": {"grep_search"},
            "tool_output": "backend/app/settings.py:12: DEFAULT_PORT = 8080\n",
            "step2_expected": {"read_file"},
        },
    ]

    case_id = 17
    for scen in chained_scenarios:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": scen["user"]},
        ]
        r1 = client.post(
            f"{base_url}/v1/chat/completions",
            json={
                "model": "qwen4",
                "messages": messages,
                "tools": TOOLS_SCHEMA,
                "tool_choice": "auto",
                "max_tokens": 1024,
                "temperature": 0.0,
                "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"},
            },
            timeout=120.0,
        )
        r1.raise_for_status()
        msg1 = r1.json()["choices"][0]["message"]
        tcs1 = msg1.get("tool_calls", [])
        ok1, info1 = validate_tool_call(tcs1, scen["step1_expected"])
        if ok1:
            passed += 1
        details.append({"id": case_id, "type": "chained_1", "ok": ok1, "detail": info1})
        case_id += 1

        if tcs1:
            messages.append(msg1)
            messages.append({"role": "tool", "tool_call_id": tcs1[0]["id"], "content": scen["tool_output"]})
            r2 = client.post(
                f"{base_url}/v1/chat/completions",
                json={
                    "model": "qwen4",
                    "messages": messages,
                    "tools": TOOLS_SCHEMA,
                    "tool_choice": "auto",
                    "max_tokens": 1024,
                    "temperature": 0.0,
                    "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"},
                },
                timeout=120.0,
            )
            r2.raise_for_status()
            msg2 = r2.json()["choices"][0]["message"]
            ok2, info2 = validate_tool_call(msg2.get("tool_calls", []), scen["step2_expected"])
        else:
            ok2, info2 = False, "Paso 1 no emitio tool_call para encadenar"
        if ok2:
            passed += 1
        details.append({"id": case_id, "type": "chained_2", "ok": ok2, "detail": info2})
        case_id += 1

    total = len(details)
    return {
        "passed": passed,
        "total": total,
        "rate_pct": round((passed / total) * 100.0, 1),
        "details": details,
    }


def create_synthetic_4k_screenshot(out_path: Path) -> None:
    """Genera una captura 4K (3840x2160) simulando IDE + traceback + boton UI."""
    img = Image.new("RGB", (3840, 2160), (24, 26, 32))
    draw = ImageDraw.Draw(img)

    try:
        font_lg = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 54)
        font_md = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 40)
    except OSError:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    # Barra superior
    draw.rectangle([0, 0, 3840, 140], fill=(36, 40, 50))
    draw.text((80, 42), "Qwen4 Local IDE - Workspace: demo-api", fill=(230, 236, 245), font=font_lg)

    # Panel de codigo/terminal con traceback claro
    draw.rectangle([120, 240, 3720, 1480], fill=(16, 18, 22), outline=(80, 90, 110), width=4)
    lines = [
        "$ pytest tests/test_auth.py",
        "Traceback (most recent call last):",
        '  File "backend/app/auth.py", line 142, in verify_jwt',
        "    raise ValueError('Invalid JWT signature')",
        "ValueError: Invalid JWT signature",
        "FAILED tests/test_auth.py::test_refresh_token - 1 failed in 0.42s",
    ]
    y = 320
    for idx, line in enumerate(lines):
        color = (255, 110, 110) if "ValueError" in line or "FAILED" in line else (220, 230, 240)
        if idx == 0:
            color = (120, 230, 160)
        draw.text((180, y), line, fill=color, font=font_lg)
        y += 120

    # Boton naranja "Retry Sync"
    draw.rounded_rectangle([180, 1620, 760, 1800], radius=24, fill=(235, 115, 25))
    draw.text((285, 1675), "Retry Sync", fill=(255, 255, 255), font=font_lg)
    draw.text((840, 1685), "Status: Waiting for user confirmation", fill=(180, 190, 205), font=font_md)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")


def run_vision_test(client: httpx.Client, base_url: str) -> dict[str, Any]:
    img_path = BENCH_DIR / "test_4k_ui.png"
    create_synthetic_4k_screenshot(img_path)

    with Image.open(img_path) as im:
        im_resized = im.copy()
        im_resized.thumbnail((1280, 1280))
        buf = io.BytesIO()
        im_resized.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    t0 = time.monotonic()
    resp = client.post(
        f"{base_url}/v1/chat/completions",
        json={
            "model": "qwen4",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Lee esta captura de pantalla y responde exactamente con estos 4 datos: "
                                "1) ruta del archivo del traceback, 2) numero de linea exacto, "
                                "3) mensaje de excepcion completo, 4) texto del boton naranja."
                            ),
                        },
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    ],
                }
            ],
            "max_tokens": 512,
            "temperature": 0.1,
            "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"},
        },
        timeout=120.0,
    )
    elapsed = time.monotonic() - t0
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"].get("content") or ""
    lower = content.lower()
    checks = {
        "file_path": "backend/app/auth.py" in lower,
        "line_142": "142" in lower,
        "value_error": "invalid jwt signature" in lower,
        "button_retry_sync": "retry sync" in lower,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "elapsed_s": round(elapsed, 2),
        "gpu_after": query_gpu_memory(),
        "ram_after": query_system_ram(),
        "response": content,
    }


def run_context_64k_test(profile: dict[str, Any]) -> dict[str, Any]:
    proc: subprocess.Popen[bytes] | None = None
    base_url = f"http://{profile['host']}:{profile['port']}"
    try:
        proc = start_llama(profile, ctx_size=65536, mtp=True, log_name="bench_64k.log")
        gpu_loaded = query_gpu_memory()
        ram_loaded = query_system_ram()

        filler_block = (
            "def compute_metric(values: list[float], scale: float = 1.0) -> float:\n"
            "    total = sum(v * scale for v in values)\n"
            "    return round(total / max(len(values), 1), 4)\n\n"
        )
        parts = [f"# Archivo dummy_{i}.py\n{filler_block}" for i in range(180)]
        parts.insert(90, '# NEEDLE_SECRET: el codigo de autorizacion de despliegue local es "QWEN4-BLACKWELL-7742".\n')
        big_context = "\n".join(parts)

        with httpx.Client(timeout=180.0) as client:
            t0 = time.monotonic()
            resp = client.post(
                f"{base_url}/v1/chat/completions",
                json={
                    "model": "qwen4",
                    "messages": [
                        {
                            "role": "user",
                            "content": f"{big_context}\n\nPregunta: Cual es exactamente el codigo de autorizacion NEEDLE_SECRET en los archivos anteriores?",
                        }
                    ],
                    "max_tokens": 128,
                    "temperature": 0.0,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )
            elapsed = time.monotonic() - t0
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"].get("content") or ""
            usage = data.get("usage", {})
            timings = data.get("timings", {})
            return {
                "ok": "QWEN4-BLACKWELL-7742" in content,
                "prompt_tokens": usage.get("prompt_tokens"),
                "elapsed_s": round(elapsed, 2),
                "prompt_tps": round(float(timings.get("prompt_per_second", 0)), 2) if timings.get("prompt_per_second") else None,
                "gpu_loaded": gpu_loaded,
                "gpu_after": query_gpu_memory(),
                "ram_loaded": ram_loaded,
                "ram_after": query_system_ram(),
                "response_preview": content[:180],
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        close_llama(proc)


def write_markdown_report(report: dict[str, Any], out_md: Path) -> None:
    mtp_on = report["speed_mtp_on"]
    mtp_off = report["speed_mtp_off"]
    tools = report["tool_calling"]
    vision = report["vision"]
    ctx64 = report["context_64k"]

    vram_total = report["baseline_gpu"]["total_mib"] / 1024.0
    vram_load_gb = report["after_load_32k"]["gpu"]["used_mib"] / 1024.0
    vram_peak_vision_gb = vision["gpu_after"]["used_mib"] / 1024.0
    ram_min_free = min(
        report["after_load_32k"]["ram"]["available_gb"],
        mtp_on["ram_after"]["available_gb"],
        vision["ram_after"]["available_gb"],
    )

    lines = [
        "# Resultados Fase 0 — Qwen4-35B-A3B (`UD-IQ3_XXS`) en RTX 5070 Ti",
        "",
        f"- **Perfil calibrado:** `--n-cpu-moe {report['profile_n_cpu_moe']}` · `-c 32768` · `-np 1` · `--lazy-mode on` · `-ot per_layer_token_embd=CPU`",
        f"- **Baseline escritorio antes de cargar modelo:** VRAM usada `{report['baseline_gpu']['used_mib']} MiB` / `{report['baseline_gpu']['total_mib']} MiB` (`{report['baseline_gpu']['free_mib']} MiB` libres) · RAM libre `{report['baseline_ram']['available_gb']} GB` / `{report['baseline_ram']['total_gb']} GB`",
        "",
        "## 1. Criterios de Aceptacion (Seccion 7.1 del Informe)",
        "",
        "| Criterio | Objetivo | Resultado medido | Estado |",
        "| :--- | :--- | :--- | :---: |",
        f"| **VRAM estable bajo carga (`-c 32768` + multimodal)** | ≤ 14.5 GB (de ~{vram_total:.1f} GB) | Carga: `{vram_load_gb:.2f} GB` · Pico vision: `{vram_peak_vision_gb:.2f} GB` | {'PASS' if vram_peak_vision_gb <= 14.5 else 'WARN'} |",
        f"| **RAM libre del sistema** | ≥ 4.0 GB | Minima libre: `{ram_min_free:.2f} GB` | {'PASS' if ram_min_free >= 4.0 else 'FAIL'} |",
        f"| **Velocidad de generacion (MTP ON)** | ≥ 15–20 tok/s | `{mtp_on['gen_tps']} tok/s` (prefill `{mtp_on['prompt_tps']} tok/s`) | {'PASS' if (mtp_on['gen_tps'] or 0) >= 15 else 'FAIL'} |",
        f"| **Fiabilidad tool calling (`--jinja`)** | ≥ 95 % (≥ 19/20) | `{tools['passed']}/{tools['total']} ({tools['rate_pct']} %)` | {'PASS' if tools['rate_pct'] >= 95.0 else 'FAIL'} |",
        f"| **Vision multimodal (4K → 1280 px)** | Lectura exacta UI + traceback | `{vision['passed']}` (`{vision['checks']}`) | {'PASS' if vision['passed'] else 'FAIL'} |",
        "",
        "## 2. Comparativa MTP ON vs MTP OFF (`-c 32768`)",
        "",
        "| Modo | Prompt tok/s | Generacion tok/s | Tiempo (s) |",
        "| :--- | :---: | :---: | :---: |",
        f"| **MTP ON (`draft-mtp`, max 3)** | `{mtp_on['prompt_tps']}` | `{mtp_on['gen_tps']}` | `{mtp_on['elapsed_s']}` |",
        f"| **MTP OFF** | `{mtp_off['prompt_tps']}` | `{mtp_off['gen_tps']}` | `{mtp_off['elapsed_s']}` |",
        "",
        "## 3. Control de `reasoning_effort`",
        "",
        "| Modo | Tiempo (s) | Tokens salida | `reasoning_content` (chars) | `content` (chars) | Tag `<think>` en content |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in report["reasoning"]:
        lines.append(
            f"| `{r['mode']}` | `{r['elapsed_s']}` | `{r['completion_tokens']}` | `{r['reasoning_chars']}` | `{r['content_chars']}` | `{r['has_inline_think_tag']}` |"
        )

    lines.extend(
        [
            "",
            "## 4. Escalado de Contexto (`-c 65536`)",
            "",
            f"- **Resultado:** `{ctx64.get('ok')}` · `prompt_tokens={ctx64.get('prompt_tokens')}` · `prompt_tps={ctx64.get('prompt_tps')}`",
            f"- **VRAM usada:** `{ctx64.get('gpu_after', {}).get('used_mib')} MiB` · **RAM libre:** `{ctx64.get('ram_after', {}).get('available_gb')} GB`",
            "",
        ]
    )
    if not ctx64.get("ok") and ctx64.get("error"):
        lines.append(f"- **Error 64K:** `{ctx64['error']}`")

    out_md.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    if not PROFILE_PATH.exists():
        print(f"ERROR: Falta {PROFILE_PATH}. Ejecuta primero calibrate_vram.py", file=sys.stderr)
        return 1

    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    base_url = f"http://{profile['host']}:{profile['port']}"
    BENCH_DIR.mkdir(parents=True, exist_ok=True)

    baseline_gpu = query_gpu_memory()
    baseline_ram = query_system_ram()

    report: dict[str, Any] = {
        "profile_n_cpu_moe": profile["n_cpu_moe"],
        "baseline_gpu": baseline_gpu,
        "baseline_ram": baseline_ram,
    }

    # Ronda 1: MTP ON (-c 32768) -> memoria, speed MTP ON, reasoning, tool calling (20 casos), vision
    proc: subprocess.Popen[bytes] | None = None
    try:
        print("[1/5] Arrancando llama-server con MTP ON (-c 32768)...", flush=True)
        proc = start_llama(profile, ctx_size=32768, mtp=True, log_name="bench_mtp_on.log")
        report["after_load_32k"] = {"gpu": query_gpu_memory(), "ram": query_system_ram()}

        with httpx.Client(timeout=180.0) as client:
            print("[2/5] Midiendo velocidad MTP ON...", flush=True)
            report["speed_mtp_on"] = run_speed_test(client, base_url, "MTP ON")

            print("[3/5] Probando reasoning_effort (off/low/high)...", flush=True)
            report["reasoning"] = run_reasoning_test(client, base_url)

            print("[4/5] Ejecutando suite de 20 tool calls...", flush=True)
            report["tool_calling"] = run_tool_calling_suite(client, base_url)

            print("[5/5] Ejecutando prueba multimodal 4K -> 1280 px...", flush=True)
            report["vision"] = run_vision_test(client, base_url)
    finally:
        close_llama(proc)

    # Ronda 2: MTP OFF (-c 32768) para comparativa directa
    proc = None
    try:
        print("[EXTRA 1/2] Midiendo velocidad MTP OFF (-c 32768)...", flush=True)
        proc = start_llama(profile, ctx_size=32768, mtp=False, log_name="bench_mtp_off.log")
        with httpx.Client(timeout=180.0) as client:
            report["speed_mtp_off"] = run_speed_test(client, base_url, "MTP OFF")
    finally:
        close_llama(proc)

    # Ronda 3: Escalado a -c 65536
    print("[EXTRA 2/2] Probando escalado a -c 65536...", flush=True)
    report["context_64k"] = run_context_64k_test(profile)

    json_path = BENCH_DIR / "fase0_report.json"
    md_path = BENCH_DIR / "FASE0_RESULTADOS.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    write_markdown_report(report, md_path)

    print(f"\nBenchmark completado. Reportes en:\n- {json_path}\n- {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
