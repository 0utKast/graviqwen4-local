"""Catalogo e implementacion de herramientas confinadas al proyecto activo."""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Awaitable, Callable

from .approvals import ApprovalManager
from .config import resolve_rg_binary
from .storage import Storage
from .workspace import IGNORED_DIRS, WorkspaceSecurityError, resolve_safe_path


MAX_TOOL_OUTPUT_CHARS = 12_000
MAX_READ_CHARS = 24_000

SHELL_META_RE = re.compile(r"[;|&><`\r\n]|\$\(")
READONLY_COMMAND_PREFIXES = (
    ("git", "status"),
    ("git", "diff"),
    ("git", "log"),
    ("git", "branch"),
    ("git", "show"),
    ("pytest",),
    ("python", "--version"),
    ("rg",),
    ("get-childitem",),
    ("get-content",),
    ("select-string",),
    ("get-location",),
    ("dir",),
    ("ls",),
    ("pwd",),
)

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "Lista archivos y subcarpetas dentro de una ruta relativa del proyecto.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa (por defecto '.')."}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Busca archivos que coincidan con un patron glob dentro del proyecto.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Patron glob, ej. '**/*.py'."},
                    "path": {"type": "string", "description": "Subdirectorio base (por defecto '.')."},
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
                    "path": {"type": "string", "description": "Ruta relativa o archivo donde buscar (por defecto '.')."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Lee un rango acotado de lineas de un archivo del proyecto.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa del archivo."},
                    "start_line": {"type": "integer", "description": "Linea inicial 1-based (por defecto 1)."},
                    "end_line": {"type": "integer", "description": "Linea final inclusiva (por defecto 200)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Reemplaza un bloque exacto y unico de texto en un archivo existente generando un diff.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa del archivo."},
                    "target": {"type": "string", "description": "Texto exacto actual (debe aparecer una unica vez)."},
                    "replacement": {"type": "string", "description": "Texto nuevo que lo sustituye."},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Crea o sobrescribe un archivo dentro del proyecto generando un diff revisable.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa del archivo."},
                    "content": {"type": "string", "description": "Contenido completo del archivo."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Ejecuta un comando en PowerShell dentro del directorio del proyecto (sujeto a aprobacion si modifica estado).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Comando de PowerShell a ejecutar."},
                    "cwd": {"type": "string", "description": "Subcarpeta relativa donde ejecutar (por defecto '.')."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_artifact",
            "description": "Guarda un plan, analisis o documento Markdown en los artefactos de la sesion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Nombre del archivo .md, ej. 'plan.md'."},
                    "title": {"type": "string", "description": "Titulo legible del artefacto."},
                    "content": {"type": "string", "description": "Contenido en formato Markdown."},
                },
                "required": ["filename", "title", "content"],
            },
        },
    },
]

READONLY_TOOL_NAMES = {"list_dir", "find_files", "grep_search", "read_file", "save_artifact"}
PLAN_TOOLS_SCHEMA = [t for t in TOOLS_SCHEMA if t["function"]["name"] in READONLY_TOOL_NAMES]


def is_readonly_command(command: str) -> bool:
    """Determina de forma estricta si un comando PowerShell es de solo lectura sin encadenamientos."""
    stripped = (command or "").strip()
    if not stripped or SHELL_META_RE.search(stripped):
        return False
    try:
        tokens = shlex.split(stripped, posix=False)
    except ValueError:
        return False
    if not tokens:
        return False

    norm = tuple(tok.strip("\"'").lower() for tok in tokens)
    if norm[0] == "python" and len(norm) >= 3 and norm[1] == "-m" and norm[2] == "pytest":
        return True
    for prefix in READONLY_COMMAND_PREFIXES:
        if len(norm) >= len(prefix) and norm[: len(prefix)] == prefix:
            return True
    return False


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[salida truncada a {limit} caracteres]"


def _unified_diff(rel_path: str, old: str, new: str) -> str:
    diff_lines = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
    )
    text = "".join(diff_lines)
    return text if text else "(sin cambios)"


def apply_diff_on_disk(storage: Storage, project_root: Path, diff_id: str) -> dict[str, Any]:
    """Aplica en disco un diff pendiente y actualiza su estado en SQLite."""
    diff = storage.get_diff(diff_id)
    if not diff:
        raise KeyError(f"Diff no encontrado: {diff_id}")
    if diff["status"] != "pending":
        raise ValueError(f"Solo se pueden aplicar diffs en estado 'pending' (actual: {diff['status']})")

    target_path = resolve_safe_path(project_root, diff["rel_path"])
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(diff["new_content"], encoding="utf-8")

    updated = storage.update_diff_status(diff_id, "approved")
    assert updated is not None
    return updated


BACKEND_VENV_DIR = (Path(__file__).resolve().parents[1] / ".venv").resolve()


def _clean_child_env() -> dict[str, str]:
    """Elimina el .venv interno de Qwen4 de PATH y VIRTUAL_ENV para no contaminar proyectos del usuario."""
    env = os.environ.copy()
    venv_str = str(BACKEND_VENV_DIR).lower()

    cur_venv = env.get("VIRTUAL_ENV", "")
    if cur_venv and Path(cur_venv).resolve() == BACKEND_VENV_DIR:
        env.pop("VIRTUAL_ENV", None)
    if env.get("UV_PROJECT_ENVIRONMENT"):
        env.pop("UV_PROJECT_ENVIRONMENT", None)

    raw_path = env.get("PATH", "")
    if raw_path:
        cleaned_parts = [
            part
            for part in raw_path.split(os.pathsep)
            if part and venv_str not in part.lower()
        ]
        env["PATH"] = os.pathsep.join(cleaned_parts)
    return env


def execute_powershell_command(
    project_root: Path,
    cwd_rel: str,
    command: str,
    timeout_s: int = 60,
) -> tuple[int, str, str]:
    """Ejecuta PowerShell de forma sincrona (compatible con cualquier event loop en Windows)."""
    cwd_path = resolve_safe_path(project_root, cwd_rel)
    if not cwd_path.exists() or not cwd_path.is_dir():
        return -1, "", f"Directorio de trabajo invalido: {cwd_rel}"

    wrapped_cmd = f"[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; {command}"
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", wrapped_cmd],
            cwd=str(cwd_path),
            env=_clean_child_env(),
            capture_output=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return -1, "", f"Timeout ejecutando comando tras {timeout_s}s."

    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    return int(proc.returncode), stdout, stderr


def revert_diff_on_disk(storage: Storage, project_root: Path, diff_id: str) -> dict[str, Any]:
    """Revierte en disco un diff previamente aplicado."""
    diff = storage.get_diff(diff_id)
    if not diff:
        raise KeyError(f"Diff no encontrado: {diff_id}")
    if diff["status"] != "approved":
        raise ValueError(f"Solo se pueden revertir diffs en estado 'approved' (actual: {diff['status']})")

    target_path = resolve_safe_path(project_root, diff["rel_path"])
    if diff["existed_before"]:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(diff["original_content"], encoding="utf-8")
    else:
        if target_path.exists():
            target_path.unlink()

    updated = storage.update_diff_status(diff_id, "reverted")
    assert updated is not None
    return updated


class ToolExecutor:
    """Ejecuta herramientas del agente garantizando confinamiento, diffs y aprobaciones."""

    def __init__(
        self,
        *,
        project_id: str,
        project_root: Path,
        session_id: str,
        storage: Storage,
        approvals: ApprovalManager,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]],
        mode: str = "execute",
        diff_policy: str = "ask",
        auto_approve_readonly_cmds: bool = True,
        command_timeout_s: int = 60,
    ) -> None:
        self.project_id = project_id
        self.project_root = project_root.resolve()
        self.session_id = session_id
        self.storage = storage
        self.approvals = approvals
        self.emit_event = emit_event
        self.mode = mode
        self.diff_policy = diff_policy
        self.auto_approve_readonly_cmds = auto_approve_readonly_cmds
        self.command_timeout_s = command_timeout_s

    async def execute(self, name: str, args: dict[str, Any]) -> str:
        if self.mode == "plan" and name not in READONLY_TOOL_NAMES:
            return json.dumps(
                {
                    "ok": False,
                    "error": f"La herramienta '{name}' esta bloqueada en modo 'plan'. Solo se permiten herramientas de lectura y save_artifact.",
                },
                ensure_ascii=False,
            )

        handlers = {
            "list_dir": self._list_dir,
            "find_files": self._find_files,
            "grep_search": self._grep_search,
            "read_file": self._read_file,
            "edit_file": self._edit_file,
            "write_file": self._write_file,
            "run_command": self._run_command,
            "save_artifact": self._save_artifact,
        }
        handler = handlers.get(name)
        if not handler:
            return json.dumps({"ok": False, "error": f"Herramienta desconocida: {name}"}, ensure_ascii=False)

        try:
            result = await handler(args)
            return json.dumps(result, ensure_ascii=False)
        except WorkspaceSecurityError as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)

    async def _list_dir(self, args: dict[str, Any]) -> dict[str, Any]:
        target = resolve_safe_path(self.project_root, str(args.get("path", ".")))
        if not target.exists() or not target.is_dir():
            return {"ok": False, "error": f"No es un directorio valido: {args.get('path', '.')}"}
        items = []
        for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if entry.name in IGNORED_DIRS:
                continue
            items.append(
                {
                    "name": entry.name,
                    "type": "dir" if entry.is_dir() else "file",
                    "size": None if entry.is_dir() else entry.stat().st_size,
                }
            )
            if len(items) >= 200:
                break
        rel = target.relative_to(self.project_root).as_posix() if target != self.project_root else "."
        return {"ok": True, "path": rel, "entries": items}

    async def _find_files(self, args: dict[str, Any]) -> dict[str, Any]:
        pattern = str(args.get("pattern", "*")).strip() or "*"
        base = resolve_safe_path(self.project_root, str(args.get("path", ".")))
        if not base.exists() or not base.is_dir():
            return {"ok": False, "error": f"Directorio base invalido: {args.get('path', '.')}"}

        matches: list[str] = []
        for candidate in base.rglob(pattern):
            rel_parts = candidate.relative_to(self.project_root).parts
            if any(part in IGNORED_DIRS for part in rel_parts):
                continue
            if candidate.is_file():
                matches.append(candidate.relative_to(self.project_root).as_posix())
                if len(matches) >= 200:
                    break
        return {"ok": True, "pattern": pattern, "count": len(matches), "files": sorted(matches)}

    async def _grep_search(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", ""))
        if not query:
            return {"ok": False, "error": "El parametro 'query' no puede estar vacio."}
        target = resolve_safe_path(self.project_root, str(args.get("path", ".")))
        if not target.exists():
            return {"ok": False, "error": f"Ruta no encontrada: {args.get('path', '.')}"}

        rg_bin = resolve_rg_binary()
        if rg_bin:
            cmd = [
                rg_bin,
                "--line-number",
                "--no-heading",
                "--color",
                "never",
                "--max-count",
                "100",
            ]
            for ig in sorted(IGNORED_DIRS):
                cmd.extend(["--glob", f"!{ig}"])
            cmd.extend([query, str(target)])
            proc = await asyncio.to_thread(
                subprocess.run,
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            if proc.returncode not in (0, 1):
                return {"ok": False, "error": proc.stderr.strip() or "Error ejecutando ripgrep"}
            lines = proc.stdout.splitlines()[:100]
            rel_lines = []
            root_prefix = str(self.project_root) + "\\"
            root_prefix_posix = self.project_root.as_posix() + "/"
            for ln in lines:
                cleaned = ln.replace(root_prefix, "").replace(root_prefix_posix, "").replace("\\", "/")
                rel_lines.append(cleaned)
            return {"ok": True, "engine": "ripgrep", "matches": len(rel_lines), "output": _truncate("\n".join(rel_lines))}

        # Fallback puro Python si rg no estuviera disponible
        regex = re.compile(query)
        hits: list[str] = []
        files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
        for fpath in files:
            if any(part in IGNORED_DIRS for part in fpath.relative_to(self.project_root).parts):
                continue
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for idx, line in enumerate(content.splitlines(), start=1):
                if regex.search(line):
                    rel = fpath.relative_to(self.project_root).as_posix()
                    hits.append(f"{rel}:{idx}:{line}")
                    if len(hits) >= 100:
                        break
            if len(hits) >= 100:
                break
        return {"ok": True, "engine": "python", "matches": len(hits), "output": _truncate("\n".join(hits))}

    async def _read_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target = resolve_safe_path(self.project_root, str(args.get("path", "")))
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"Archivo no encontrado: {args.get('path', '')}"}
        start_line = max(1, int(args.get("start_line") or 1))
        end_line = max(start_line, int(args.get("end_line") or (start_line + 199)))
        if (end_line - start_line + 1) > 400:
            end_line = start_line + 399

        raw_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total_lines = len(raw_lines)
        slice_lines = raw_lines[start_line - 1 : end_line]
        numbered = "\n".join(f"L{start_line + i}: {ln}" for i, ln in enumerate(slice_lines))
        rel = target.relative_to(self.project_root).as_posix()
        return {
            "ok": True,
            "path": rel,
            "total_lines": total_lines,
            "start_line": start_line,
            "end_line": min(end_line, total_lines),
            "content": _truncate(numbered, MAX_READ_CHARS),
        }

    async def _apply_or_ask_diff(
        self,
        *,
        target_path: Path,
        rel_path: str,
        original_content: str,
        new_content: str,
        existed_before: bool,
    ) -> dict[str, Any]:
        diff_text = _unified_diff(rel_path, original_content, new_content)
        if self.diff_policy == "auto":
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(new_content, encoding="utf-8")
            diff_row = self.storage.create_diff(
                session_id=self.session_id,
                project_id=self.project_id,
                rel_path=rel_path,
                diff_text=diff_text,
                original_content=original_content,
                new_content=new_content,
                existed_before=existed_before,
                status="approved",
            )
            await self.emit_event({"type": "diff_applied", "diff": diff_row})
            return {"ok": True, "applied": True, "diff_id": diff_row["id"], "rel_path": rel_path, "diff": _truncate(diff_text, 4000)}

        diff_row = self.storage.create_diff(
            session_id=self.session_id,
            project_id=self.project_id,
            rel_path=rel_path,
            diff_text=diff_text,
            original_content=original_content,
            new_content=new_content,
            existed_before=existed_before,
            status="pending",
        )
        await self.emit_event({"type": "diff_proposed", "diff": diff_row})
        approved = await self.approvals.wait_for_diff(diff_row["id"])
        if not approved:
            self.storage.update_diff_status(diff_row["id"], "rejected")
            await self.emit_event({"type": "diff_rejected", "diff_id": diff_row["id"], "rel_path": rel_path})
            return {"ok": False, "applied": False, "diff_id": diff_row["id"], "error": "Cambio rechazado por el usuario."}

        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(new_content, encoding="utf-8")
        updated = self.storage.update_diff_status(diff_row["id"], "approved")
        await self.emit_event({"type": "diff_applied", "diff": updated})
        return {"ok": True, "applied": True, "diff_id": diff_row["id"], "rel_path": rel_path, "diff": _truncate(diff_text, 4000)}

    async def _edit_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target_path = resolve_safe_path(self.project_root, str(args.get("path", "")))
        if not target_path.exists() or not target_path.is_file():
            return {"ok": False, "error": f"Archivo no encontrado: {args.get('path', '')}"}
        target_str = str(args.get("target", ""))
        replacement = str(args.get("replacement", ""))
        if not target_str:
            return {"ok": False, "error": "'target' no puede estar vacio."}

        original = target_path.read_text(encoding="utf-8", errors="replace")
        occurrences = original.count(target_str)
        if occurrences == 0:
            return {"ok": False, "error": "No se encontro el bloque 'target' exacto en el archivo. Usa read_file primero."}
        if occurrences > 1:
            return {"ok": False, "error": f"El bloque 'target' aparece {occurrences} veces; incluye mas contexto para que sea unico."}

        updated = original.replace(target_str, replacement, 1)
        rel_path = target_path.relative_to(self.project_root).as_posix()
        return await self._apply_or_ask_diff(
            target_path=target_path,
            rel_path=rel_path,
            original_content=original,
            new_content=updated,
            existed_before=True,
        )

    async def _write_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target_path = resolve_safe_path(self.project_root, str(args.get("path", "")))
        content = str(args.get("content", ""))
        existed = target_path.exists()
        original = target_path.read_text(encoding="utf-8", errors="replace") if existed else ""
        rel_path = target_path.relative_to(self.project_root).as_posix()
        return await self._apply_or_ask_diff(
            target_path=target_path,
            rel_path=rel_path,
            original_content=original,
            new_content=content,
            existed_before=existed,
        )

    async def _run_command(self, args: dict[str, Any]) -> dict[str, Any]:
        command = str(args.get("command", "")).strip()
        if not command:
            return {"ok": False, "error": "El comando no puede estar vacio."}
        cwd_path = resolve_safe_path(self.project_root, str(args.get("cwd", ".")))
        if not cwd_path.exists() or not cwd_path.is_dir():
            return {"ok": False, "error": f"Directorio de trabajo invalido: {args.get('cwd', '.')}"}
        cwd_rel = cwd_path.relative_to(self.project_root).as_posix() if cwd_path != self.project_root else "."

        readonly = is_readonly_command(command)
        if readonly and self.auto_approve_readonly_cmds:
            approval_row = self.storage.create_command_approval(
                session_id=self.session_id,
                project_id=self.project_id,
                command=command,
                cwd_rel=cwd_rel,
                status="approved",
            )
            await self.emit_event({"type": "command_auto_approved", "approval": approval_row})
        else:
            approval_row = self.storage.create_command_approval(
                session_id=self.session_id,
                project_id=self.project_id,
                command=command,
                cwd_rel=cwd_rel,
                status="pending",
            )
            await self.emit_event({"type": "command_approval_required", "approval": approval_row})
            approved = await self.approvals.wait_for_command(approval_row["id"])
            if not approved:
                self.storage.update_command_approval(approval_row["id"], status="rejected")
                await self.emit_event({"type": "command_rejected", "approval_id": approval_row["id"]})
                return {"ok": False, "error": "Ejecucion de comando rechazada por el usuario."}
            self.storage.update_command_approval(approval_row["id"], status="approved")

        try:
            exit_code, stdout, stderr = await asyncio.to_thread(
                execute_powershell_command,
                self.project_root,
                cwd_rel,
                command,
                self.command_timeout_s,
            )
        except Exception as exc:
            exit_code, stdout, stderr = -1, "", f"{type(exc).__name__}: {exc}"

        updated = self.storage.update_command_approval(
            approval_row["id"],
            status="executed",
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
        )
        await self.emit_event({"type": "command_finished", "approval": updated})
        return {
            "ok": exit_code == 0,
            "exit_code": exit_code,
            "stdout": _truncate(stdout),
            "stderr": _truncate(stderr, 4000),
        }

    async def _save_artifact(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_name = Path(str(args.get("filename", "artifact.md"))).name
        if not raw_name.endswith(".md"):
            raw_name += ".md"
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", raw_name)
        title = str(args.get("title", safe_name))
        content = str(args.get("content", ""))

        artifacts_dir = self.project_root / ".qwen4" / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        (artifacts_dir / safe_name).write_text(content, encoding="utf-8")

        row = self.storage.save_artifact(
            session_id=self.session_id,
            project_id=self.project_id,
            filename=safe_name,
            title=title,
            content=content,
        )
        await self.emit_event({"type": "artifact_saved", "artifact": row})
        return {"ok": True, "artifact_id": row["id"], "filename": safe_name}
