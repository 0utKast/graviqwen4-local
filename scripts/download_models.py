"""Descargador paralelo HTTP Range con reanudacion para Qwen4-35B-A3B-GGUF en Windows."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

MODELS_DIR = Path(r"C:\models\qwen4")
CHUNK_SIZE = 32 * 1024 * 1024  # 32 MiB
MAX_WORKERS = 4
MAX_RETRIES = 12

FILES = [
    (
        "mmproj-F16.gguf",
        "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/mmproj-F16.gguf",
        899_283_200,
    ),
    (
        r"UD-IQ3_XXS\Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf",
        "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf",
        17_214_963_808,
    ),
    (
        r"UD-IQ3_XXS\Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf",
        "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf",
        11_520_258_240,
    ),
]


class SignedUrlResolver:
    """Mantiene la URL firmada del CDN de HF y la refresca de forma thread-safe."""

    def __init__(self, hf_url: str) -> None:
        self.hf_url = hf_url
        self._lock = threading.Lock()
        self._resolved_url: str | None = None
        self._resolved_at = 0.0

    def get(self, force_refresh: bool = False) -> str:
        with self._lock:
            now = time.monotonic()
            if not force_refresh and self._resolved_url and (now - self._resolved_at) < 1800:
                return self._resolved_url
            with httpx.Client(http2=False, follow_redirects=False, timeout=20.0) as client:
                resp = client.head(self.hf_url)
                if resp.status_code in (301, 302, 303, 307, 308) and "location" in resp.headers:
                    self._resolved_url = resp.headers["location"]
                else:
                    self._resolved_url = str(resp.url)
                self._resolved_at = now
                return self._resolved_url


def download_file(rel_path: str, hf_url: str, expected_bytes: int) -> None:
    dest = MODELS_DIR / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.exists() and dest.stat().st_size == expected_bytes:
        print(f"SKIP (tamano exacto verificado, {expected_bytes / (1024**3):.2f} GB): {dest}", flush=True)
        return

    part_path = Path(f"{dest}.part")
    chunks_path = Path(f"{dest}.chunks.json")
    total_chunks = (expected_bytes + CHUNK_SIZE - 1) // CHUNK_SIZE

    completed: set[int] = set()
    if chunks_path.exists() and part_path.exists():
        try:
            state = json.loads(chunks_path.read_text(encoding="utf-8"))
            if state.get("expected_bytes") == expected_bytes and state.get("chunk_size") == CHUNK_SIZE:
                completed = set(int(i) for i in state.get("completed", []))
        except (OSError, ValueError):
            completed = set()
    elif part_path.exists() and not chunks_path.exists():
        # Aprovechar bloques enteros de 32 MiB ya bajados por curl en intentos previos
        existing_size = part_path.stat().st_size
        full_chunks = min(total_chunks - 1, existing_size // CHUNK_SIZE)
        if full_chunks > 0:
            completed = set(range(full_chunks))
            print(f"SEED: Reutilizando {full_chunks} chunks enteros ({full_chunks * 32} MiB) de {part_path.name}", flush=True)

    # Preasignar archivo destino .part
    mode = "r+b" if part_path.exists() else "wb"
    with part_path.open(mode) as f:
        f.truncate(expected_bytes)

    pending = [i for i in range(total_chunks) if i not in completed]
    if not pending:
        if chunks_path.exists():
            chunks_path.unlink()
        if dest.exists():
            dest.unlink()
        part_path.rename(dest)
        print(f"DONE: {dest}", flush=True)
        return

    print(
        f"DOWNLOADING: {rel_path} ({expected_bytes / (1024**3):.2f} GB, "
        f"{len(pending)}/{total_chunks} chunks pendientes, {MAX_WORKERS} hilos)...",
        flush=True,
    )

    resolver = SignedUrlResolver(hf_url)
    file_lock = threading.Lock()
    state_lock = threading.Lock()
    bytes_downloaded_now = 0
    t_start = time.monotonic()

    def save_state() -> None:
        chunks_path.write_text(
            json.dumps(
                {
                    "expected_bytes": expected_bytes,
                    "chunk_size": CHUNK_SIZE,
                    "completed": sorted(completed),
                }
            ),
            encoding="utf-8",
        )

    save_state()

    def fetch_chunk(idx: int) -> int:
        start = idx * CHUNK_SIZE
        end = min(expected_bytes - 1, start + CHUNK_SIZE - 1)
        expected_len = end - start + 1
        force_refresh = False

        for attempt in range(1, MAX_RETRIES + 1):
            url = resolver.get(force_refresh=force_refresh)
            force_refresh = False
            try:
                with httpx.Client(
                    http2=False,
                    follow_redirects=True,
                    timeout=httpx.Timeout(20.0, read=35.0),
                ) as client:
                    with client.stream(
                        "GET",
                        url,
                        headers={"Range": f"bytes={start}-{end}"},
                    ) as resp:
                        if resp.status_code in (403, 410):
                            force_refresh = True
                            raise RuntimeError(f"HTTP {resp.status_code} (URL caducada)")
                        if resp.status_code == 429:
                            force_refresh = True
                            raise RuntimeError("HTTP 429 Too Many Requests")
                        if resp.status_code not in (200, 206):
                            raise RuntimeError(f"HTTP inesperado {resp.status_code}")

                        buf = bytearray()
                        for piece in resp.iter_bytes(chunk_size=1024 * 1024):
                            buf.extend(piece)

                        if resp.status_code == 200 and len(buf) != expected_len:
                            raise RuntimeError(f"Servidor ignoro Range (len={len(buf)})")
                        if len(buf) != expected_len:
                            raise RuntimeError(f"Chunk {idx} incompleto: {len(buf)} != {expected_len}")

                with file_lock:
                    with part_path.open("r+b") as f:
                        f.seek(start)
                        f.write(buf)

                return idx
            except Exception as exc:
                if attempt == MAX_RETRIES:
                    raise RuntimeError(f"Fallo definitivo chunk {idx} tras {MAX_RETRIES} intentos: {exc}") from exc
                wait_s = min(20.0, 1.2 * (1.5 ** min(attempt, 6)))
                if "429" in str(exc):
                    wait_s = min(30.0, 3.0 * attempt)
                time.sleep(wait_s)
        raise RuntimeError(f"Fallo chunk {idx}")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(fetch_chunk, idx): idx for idx in pending}
        done_now = 0
        for fut in as_completed(futures):
            idx = fut.result()
            start = idx * CHUNK_SIZE
            end = min(expected_bytes - 1, start + CHUNK_SIZE - 1)
            chunk_len = end - start + 1
            with state_lock:
                completed.add(idx)
                done_now += 1
                bytes_downloaded_now += chunk_len
                if done_now % 5 == 0 or len(completed) == total_chunks:
                    save_state()
                    elapsed = max(0.1, time.monotonic() - t_start)
                    speed_mbs = (bytes_downloaded_now / (1024**2)) / elapsed
                    pct = (len(completed) / total_chunks) * 100.0
                    print(
                        f"  [{rel_path}] {len(completed)}/{total_chunks} chunks ({pct:.1f} %) - {speed_mbs:.1f} MB/s",
                        flush=True,
                    )

    actual_size = part_path.stat().st_size
    if actual_size != expected_bytes or len(completed) != total_chunks:
        raise RuntimeError(f"Verificacion fallida para {part_path}: size={actual_size}, chunks={len(completed)}/{total_chunks}")

    if chunks_path.exists():
        chunks_path.unlink()
    if dest.exists():
        dest.unlink()
    part_path.rename(dest)
    total_s = time.monotonic() - t_start
    print(f"DONE: {dest} ({actual_size} bytes en {total_s:.1f} s)", flush=True)


def main() -> int:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for rel_path, hf_url, expected_bytes in FILES:
        download_file(rel_path, hf_url, expected_bytes)
    print("=== Todos los archivos GGUF descargados y verificados ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
