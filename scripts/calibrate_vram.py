"""Calibra el valor optimo de --n-cpu-moe para Qwen4-35B-A3B en RTX 5070 Ti (16 GB VRAM)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT_DIR / "config"
LOGS_DIR = ROOT_DIR / "logs"

LLAMA_SERVER_EXE = Path(r"C:\tools\llama.cpp\llama-server.exe")
MODEL_PATH = Path(r"C:\models\qwen4\UD-IQ3_XXS\Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf")
MMPROJ_PATH = Path(r"C:\models\qwen4\mmproj-F16.gguf")

HOST = "127.0.0.1"
PORT = 8080
CTX_SIZE = 32768
PREFERRED_FREE_VRAM_MIB = 1400
MIN_FREE_VRAM_MIB = 1200
MIN_FREE_RAM_GB = 4.0


def query_gpu_memory() -> dict[str, int]:
    """Consulta nvidia-smi y devuelve memory.used, memory.free y memory.total en MiB."""
    out = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=memory.used,memory.free,memory.total",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=10,
    ).strip()
    first_line = out.splitlines()[0]
    used, free, total = [int(x.strip()) for x in first_line.split(",")]
    return {"used_mib": used, "free_mib": free, "total_mib": total}


def query_system_ram() -> dict[str, float]:
    """Devuelve RAM total, usada y disponible en GB."""
    vm = psutil.virtual_memory()
    gb = 1024**3
    return {
        "total_gb": round(vm.total / gb, 2),
        "used_gb": round(vm.used / gb, 2),
        "available_gb": round(vm.available / gb, 2),
    }


def build_llama_cmd(n_cpu_moe: int, ctx_size: int = CTX_SIZE, mtp: bool = True) -> list[str]:
    """Construye la linea de comandos verificada para llama-server.exe b12977."""
    cmd = [
        str(LLAMA_SERVER_EXE),
        "-m",
        str(MODEL_PATH),
        "--mmproj",
        str(MMPROJ_PATH),
        "-c",
        str(ctx_size),
        "-np",
        "1",
        "-ngl",
        "99",
        "--n-cpu-moe",
        str(n_cpu_moe),
        "--load-mode",
        "mmap",
        "--lazy-mode",
        "on",
        "-ot",
        "per_layer_token_embd=CPU",
        "--flash-attn",
        "on",
        "--jinja",
        "--reasoning-format",
        "deepseek",
        "--metrics",
        "--host",
        HOST,
        "--port",
        str(PORT),
    ]
    if mtp:
        cmd.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", "3"])
    return cmd


def stop_process(proc: subprocess.Popen[bytes] | None) -> None:
    """Termina de forma limpia cualquier proceso llama-server lanzado por el script."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def test_candidate(n_cpu_moe: int) -> dict[str, object]:
    """Arranca llama-server con un valor concreto de --n-cpu-moe y mide memoria y velocidad."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"calibrate_ncmoe_{n_cpu_moe}.log"
    cmd = build_llama_cmd(n_cpu_moe=n_cpu_moe)
    url_base = f"http://{HOST}:{PORT}"

    print(f"\n[TEST] Probando --n-cpu-moe {n_cpu_moe}...", flush=True)
    proc: subprocess.Popen[bytes] | None = None
    peak_vram_used = 0
    min_vram_free = 999999
    min_ram_avail = 999.0

    with log_path.open("wb") as log_file:
        try:
            proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 180.0
            healthy = False

            with httpx.Client(timeout=10.0) as client:
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        return {
                            "n_cpu_moe": n_cpu_moe,
                            "ok": False,
                            "error": f"llama-server salio prematuramente con codigo {proc.returncode}",
                            "log": str(log_path),
                        }
                    gpu = query_gpu_memory()
                    ram = query_system_ram()
                    peak_vram_used = max(peak_vram_used, gpu["used_mib"])
                    min_vram_free = min(min_vram_free, gpu["free_mib"])
                    min_ram_avail = min(min_ram_avail, ram["available_gb"])

                    try:
                        resp = client.get(f"{url_base}/health")
                        if resp.status_code == 200:
                            healthy = True
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(1.0)

                if not healthy:
                    return {
                        "n_cpu_moe": n_cpu_moe,
                        "ok": False,
                        "error": "Timeout esperando /health (180s)",
                        "log": str(log_path),
                    }

                # Peticion ligera para forzar asignacion de buffers CUDA y KV-cache
                t0 = time.monotonic()
                comp_resp = client.post(
                    f"{url_base}/v1/chat/completions",
                    json={
                        "model": "qwen4",
                        "messages": [
                            {
                                "role": "user",
                                "content": "Responde exactamente con una funcion Python de 4 lineas que sume dos numeros.",
                            }
                        ],
                        "max_tokens": 64,
                        "temperature": 0.1,
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                    timeout=120.0,
                )
                elapsed = time.monotonic() - t0
                gpu = query_gpu_memory()
                ram = query_system_ram()
                peak_vram_used = max(peak_vram_used, gpu["used_mib"])
                min_vram_free = min(min_vram_free, gpu["free_mib"])
                min_ram_avail = min(min_ram_avail, ram["available_gb"])

                if comp_resp.status_code != 200:
                    return {
                        "n_cpu_moe": n_cpu_moe,
                        "ok": False,
                        "error": f"HTTP {comp_resp.status_code}: {comp_resp.text[:300]}",
                        "log": str(log_path),
                    }

                data = comp_resp.json()
                timings = data.get("timings", {})
                pred_tps = timings.get("predicted_per_second")
                prompt_tps = timings.get("prompt_per_second")
                if pred_tps is None:
                    comp_tokens = data.get("usage", {}).get("completion_tokens", 0)
                    pred_tps = round(comp_tokens / max(elapsed, 0.01), 2)

                return {
                    "n_cpu_moe": n_cpu_moe,
                    "ok": True,
                    "peak_vram_used_mib": peak_vram_used,
                    "min_vram_free_mib": min_vram_free,
                    "min_ram_avail_gb": round(min_ram_avail, 2),
                    "prompt_tps": round(float(prompt_tps), 2) if prompt_tps else None,
                    "gen_tps": round(float(pred_tps), 2) if pred_tps else None,
                    "log": str(log_path),
                }
        finally:
            stop_process(proc)
            time.sleep(2.0)


def main() -> int:
    if not LLAMA_SERVER_EXE.exists():
        print(f"ERROR: No existe {LLAMA_SERVER_EXE}", file=sys.stderr)
        return 1
    if not MODEL_PATH.exists() or not MMPROJ_PATH.exists():
        print("ERROR: Faltan los archivos GGUF o mmproj.", file=sys.stderr)
        return 1

    baseline_gpu = query_gpu_memory()
    baseline_ram = query_system_ram()
    print(f"Baseline GPU: {baseline_gpu}")
    print(f"Baseline RAM: {baseline_ram}")

    results: list[dict[str, object]] = []
    # Empezar en 24 (punto medio-alto seguro). Si falla, subir hacia 28..40; si pasa, bajar hacia 10.
    first = test_candidate(24)
    results.append(first)
    print("Resultado:", first)

    if first["ok"] and int(first["min_vram_free_mib"]) >= MIN_FREE_VRAM_MIB:
        for cand in [20, 16, 14, 12, 10, 8]:
            res = test_candidate(cand)
            results.append(res)
            print("Resultado:", res)
            if not res["ok"] or int(res["min_vram_free_mib"]) < MIN_FREE_VRAM_MIB:
                break
    else:
        for cand in [28, 32, 36, 40]:
            res = test_candidate(cand)
            results.append(res)
            print("Resultado:", res)
            if res["ok"] and int(res["min_vram_free_mib"]) >= PREFERRED_FREE_VRAM_MIB:
                break

    valid = [
        r
        for r in results
        if r.get("ok")
        and int(r["min_vram_free_mib"]) >= MIN_FREE_VRAM_MIB
        and float(r["min_ram_avail_gb"]) >= MIN_FREE_RAM_GB
    ]

    if not valid:
        print("ERROR: Ningun candidato cumplio los umbrales de VRAM/RAM.", file=sys.stderr)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        (CONFIG_DIR / "calibration_attempts.json").write_text(
            json.dumps({"baseline_gpu": baseline_gpu, "baseline_ram": baseline_ram, "results": results}, indent=2),
            encoding="utf-8",
        )
        return 2

    preferred = [r for r in valid if int(r["min_vram_free_mib"]) >= PREFERRED_FREE_VRAM_MIB]
    pool = preferred if preferred else valid
    chosen = min(pool, key=lambda r: int(r["n_cpu_moe"]))

    profile = {
        "llama_server_exe": str(LLAMA_SERVER_EXE),
        "model_path": str(MODEL_PATH),
        "mmproj_path": str(MMPROJ_PATH),
        "host": HOST,
        "port": PORT,
        "ctx_size": CTX_SIZE,
        "parallel": 1,
        "n_gpu_layers": 99,
        "n_cpu_moe": int(chosen["n_cpu_moe"]),
        "load_mode": "mmap",
        "lazy_mode": "on",
        "override_tensor": "per_layer_token_embd=CPU",
        "flash_attn": "on",
        "spec_type": "draft-mtp",
        "spec_draft_n_max": 3,
        "reasoning_format": "deepseek",
        "jinja": True,
        "baseline_gpu": baseline_gpu,
        "baseline_ram": baseline_ram,
        "calibration_selected": chosen,
        "calibration_all": results,
    }

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CONFIG_DIR / "llama_profile.json"
    out_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    print(f"\nPerfil calibrado guardado en: {out_path}")
    print(f"Seleccionado --n-cpu-moe {chosen['n_cpu_moe']} (free VRAM min: {chosen['min_vram_free_mib']} MiB, gen: {chosen['gen_tps']} tok/s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
