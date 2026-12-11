"""Bucle mono-agente local con Prefix Caching, modo Plan/Ejecutar, compactacion y streaming."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Awaitable, Callable

from .approvals import ApprovalManager
from .config import Settings
from .llm_client import LlamaClient, StreamResult, repair_json_args
from .models import ChatTurnRequest
from .storage import Storage
from .tools import PLAN_TOOLS_SCHEMA, TOOLS_SCHEMA, ToolExecutor
from .workspace import read_project_rules


def build_system_prefix(project_root: Path) -> str:
    """Construye un system prompt determinista e inmutable para maximizar Prefix Caching."""
    rules_text = read_project_rules(project_root)
    base = (
        "Eres un agente local de ingenieria de software estilo Antigravity ejecutandose en Windows 11.\n"
        f"Proyecto activo (raiz confinada): {project_root}\n\n"
        "Reglas operativas obligatorias:\n"
        "1. Todas las rutas de archivos son relativas a la raiz del proyecto; nunca salgas de ella.\n"
        "2. Inspecciona siempre el codigo real con `list_dir`, `find_files`, `grep_search` o `read_file` antes de proponer cambios con `edit_file`.\n"
        "3. Al usar `run_command`, recuerda que se ejecuta en Windows PowerShell 5.1: NO uses `&&` ni `||`. "
        "Lanza un unico comando por llamada: el resultado ya incluye `exit_code`, `stdout` y `stderr`, asi que no anadas "
        "`; echo $LASTEXITCODE`. Encadena con `;` solo si es imprescindible (siempre requiere aprobacion manual).\n"
        "4. Usa `save_artifact` para guardar planes o informes en Markdown cuando el usuario pida planificar o documentar.\n"
        "5. En tus respuestas finales, cita unicamente archivos, simbolos y resultados que hayas verificado con tus herramientas.\n"
        "6. Al crear codigo nuevo, divide modulos grandes (>250 lineas) en archivos mas pequenos y modulares en lugar de una sola llamada enorme a `write_file`."
    )
    if rules_text:
        base += f"\n\nReglas del proyecto (AGENTS.md):\n{rules_text}"
    return base


class AgentOrchestrator:
    """Orquesta turnos del agente sobre sesiones persistidas en SQLite."""

    def __init__(
        self,
        *,
        settings: Settings,
        storage: Storage,
        llama_client: LlamaClient,
        approvals: ApprovalManager,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.llama = llama_client
        self.approvals = approvals
        self._inference_lock = asyncio.Lock()
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._running_sessions: set[str] = set()

    def is_running(self, session_id: str) -> bool:
        return session_id in self._running_sessions

    def cancel_session(self, session_id: str) -> bool:
        ev = self._cancel_events.get(session_id)
        if ev:
            ev.set()
            self.approvals.cancel_all()
            return True
        return False

    def _hydrate_user_content(self, text: str, attachment_ids: list[str]) -> str | list[dict[str, Any]]:
        if not attachment_ids:
            return text
        blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for aid in attachment_ids:
            att = self.storage.get_attachment(aid)
            if not att:
                continue
            frames = att.get("frames", [])
            if att["kind"] == "video":
                blocks.append(
                    {
                        "type": "text",
                        "text": f"[Video adjunto '{att['original_filename']}' - {len(frames)} fotogramas extraidos]",
                    }
                )
            for frame in frames:
                if att["kind"] == "video" and frame.get("label"):
                    blocks.append({"type": "text", "text": f"[Fotograma {frame['label']}]"})
                blocks.append({"type": "image_url", "image_url": {"url": frame["data_url"]}})
        return blocks

    def _build_llm_messages(
        self,
        *,
        project_root: Path,
        session: dict[str, Any],
        history: list[dict[str, Any]],
        mode: str,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": build_system_prefix(project_root)}]

        if session.get("compacted_summary"):
            messages.append(
                {
                    "role": "assistant",
                    "content": f"[Resumen de contexto previo compactado]\n{session['compacted_summary']}",
                }
            )
            cutoff_rowid = int(session.get("compacted_before_rowid") or 0)
            last_user_idx = max((i for i, m in enumerate(history) if m["role"] == "user"), default=-1)
            if cutoff_rowid > 0:
                start_idx = next(
                    (i for i, m in enumerate(history) if int(m.get("_rowid") or 0) >= cutoff_rowid),
                    max(0, len(history) - 6),
                )
                if last_user_idx >= 0 and last_user_idx < start_idx:
                    start_idx = last_user_idx
            else:
                start_idx = last_user_idx if last_user_idx >= 0 else max(0, len(history) - 12)

            while start_idx > 0 and history[start_idx]["role"] == "tool":
                start_idx -= 1
            recent = history[start_idx:]
        else:
            recent = history

        for idx, msg in enumerate(recent):
            role = msg["role"]
            if role == "user":
                content = self._hydrate_user_content(msg.get("content") or "", msg.get("attachments") or [])
                # Anadir nota ligera de modo solo al ultimo turno de usuario para no romper Prefix Caching
                if idx == len(recent) - 1 and mode == "plan":
                    mode_note = "\n\n[MODO PLANIFICACION: solo lectura + save_artifact. No intentes editar archivos ni ejecutar comandos.]"
                    if isinstance(content, str):
                        content = content + mode_note
                    else:
                        content.append({"type": "text", "text": mode_note})
                messages.append({"role": "user", "content": content})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
                if msg.get("tool_calls"):
                    sanitized_tcs = []
                    for tc in msg["tool_calls"]:
                        tc_copy = {
                            "id": tc.get("id"),
                            "type": tc.get("type", "function"),
                            "function": dict(tc.get("function") or {}),
                        }
                        raw_args = tc_copy["function"].get("arguments", "{}")
                        if isinstance(raw_args, str):
                            try:
                                json.loads(raw_args)
                            except json.JSONDecodeError:
                                tc_copy["function"]["arguments"] = json.dumps(
                                    {"_truncated_invalid_json": True}
                                )
                        sanitized_tcs.append(tc_copy)
                    entry["tool_calls"] = sanitized_tcs
                messages.append(entry)
            elif role == "tool":
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.get("tool_call_id") or "",
                        "content": msg.get("content") or "",
                    }
                )
        return messages

    async def _maybe_compact(
        self,
        *,
        session: dict[str, Any],
        last_prompt_tokens: int,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        threshold = int(self.settings.compaction_threshold * self.settings.ctx_size)
        if last_prompt_tokens < threshold:
            return session

        history = self.storage.list_messages(session["id"])
        if len(history) <= 8:
            return session

        last_user_idx = max((i for i, m in enumerate(history) if m["role"] == "user"), default=len(history) - 6)
        cutoff_idx = min(last_user_idx, len(history) - 6)
        while cutoff_idx > 0 and history[cutoff_idx]["role"] == "tool":
            cutoff_idx -= 1
        if cutoff_idx <= 0:
            return session

        older = history[:cutoff_idx]
        cutoff_rowid = int(history[cutoff_idx].get("_rowid") or 0)
        transcript_lines = []
        for m in older:
            txt = (m.get("content") or "")[:800]
            if m.get("tool_calls"):
                txt += f" [tool_calls: {[t['function']['name'] for t in m['tool_calls']]}]"
            transcript_lines.append(f"{m['role'].upper()}: {txt}")

        summary_prompt = (
            "Resume de forma tecnica y concisa el progreso previo de esta sesion de ingenieria "
            "(archivos inspeccionados/editados, decisiones tomadas, errores observados y tareas pendientes):\n\n"
            + "\n".join(transcript_lines)
        )
        summary_text = ""
        async for ev in self.llama.stream_chat(
            messages=[{"role": "user", "content": summary_prompt}],
            tools=None,
            reasoning_effort="off",
            temperature=0.1,
            max_tokens=700,
        ):
            if ev["type"] == "done":
                summary_text = ev["result"].content.strip()

        if summary_text:
            self.storage.update_session_settings(
                session["id"],
                compacted_summary=summary_text,
                compacted_before_rowid=cutoff_rowid,
            )
            session = self.storage.get_session(session["id"]) or session
            await emit_event({"type": "context_compacted", "summary": summary_text, "prompt_tokens_before": last_prompt_tokens})
        return session

    async def _finalize_interrupted_turn(
        self,
        *,
        session_id: str,
        project_root: Path,
        session: dict[str, Any],
        mode: str,
        reason: str,
        iterations: int,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        """Genera y persiste un resumen final cuando el turno alcanza max_iterations o loop_detected."""
        history = self.storage.list_messages(session_id)
        llm_messages = self._build_llm_messages(
            project_root=project_root,
            session=session,
            history=history,
            mode=mode,
        )
        reason_desc = (
            f"el limite de {iterations} iteraciones"
            if reason == "max_iterations"
            else "un bucle repetitivo de herramientas"
        )
        llm_messages.append(
            {
                "role": "user",
                "content": (
                    f"[AVISO DEL SISTEMA: Se alcanzo {reason_desc}. NO llames a ninguna herramienta. "
                    "Redacta un resumen claro y breve en espanol indicando que se ha completado hasta ahora, "
                    "que quedo pendiente y como puede continuar el usuario.]"
                ),
            }
        )

        summary_text = ""
        usage: dict[str, Any] = {}
        try:
            async for ev in self.llama.stream_chat(
                messages=llm_messages,
                tools=None,
                reasoning_effort="off",
                temperature=0.1,
                max_tokens=1024,
            ):
                if ev["type"] == "content_delta":
                    await emit_event(ev)
                elif ev["type"] == "done":
                    summary_text = ev["result"].content.strip()
                    usage = dict(ev["result"].usage or {})
        except Exception:
            summary_text = ""

        if not summary_text:
            summary_text = (
                f"El turno se detuvo automaticamente al alcanzar {reason_desc}. "
                "Puedes pedirme que continue exactamente desde este punto."
            )

        wrap_msg = self.storage.add_message(
            session_id,
            "assistant",
            summary_text,
            usage=usage or None,
        )
        await emit_event({"type": "assistant_message", "message": wrap_msg})
        await emit_event(
            {
                "type": "run_finished",
                "reason": reason,
                "iterations": iterations,
                "usage": usage,
            }
        )
        return {"status": reason, "message": wrap_msg, "iterations": iterations}

    async def run_turn(
        self,
        *,
        session_id: str,
        req: ChatTurnRequest,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        if session_id in self._running_sessions:
            raise RuntimeError("Ya hay una ejecucion activa en esta sesion.")

        session = self.storage.get_session(session_id)
        if not session:
            raise KeyError(f"Sesion no encontrada: {session_id}")
        project = self.storage.get_project(session["project_id"])
        if not project:
            raise KeyError(f"Proyecto no encontrado: {session['project_id']}")

        project_root = Path(project["root_path"])
        cancel_ev = asyncio.Event()
        self._cancel_events[session_id] = cancel_ev
        self._running_sessions.add(session_id)

        try:
            self.storage.update_session_settings(
                session_id,
                mode=req.mode,
                reasoning_effort=req.reasoning_effort,
            )
            user_msg = self.storage.add_message(
                session_id,
                "user",
                req.content,
                attachments=req.attachments,
            )
            await emit_event({"type": "user_message_saved", "message": user_msg})

            executor = ToolExecutor(
                project_id=project["id"],
                project_root=project_root,
                session_id=session_id,
                storage=self.storage,
                approvals=self.approvals,
                emit_event=emit_event,
                mode=req.mode,
                diff_policy=req.diff_policy,
                auto_approve_readonly_cmds=req.auto_approve_readonly_cmds,
                command_timeout_s=self.settings.command_timeout_s,
            )
            active_tools = PLAN_TOOLS_SCHEMA if req.mode == "plan" else TOOLS_SCHEMA

            final_assistant: dict[str, Any] | None = None
            last_prompt_tokens = 0
            last_tool_sig: tuple[str, str] | None = None
            repeat_count = 0

            async with self._inference_lock:
                for iteration in range(1, self.settings.max_iterations + 1):
                    if cancel_ev.is_set():
                        await emit_event({"type": "run_cancelled", "iteration": iteration})
                        break

                    session = self.storage.get_session(session_id) or session
                    if last_prompt_tokens > 0:
                        session = await self._maybe_compact(
                            session=session,
                            last_prompt_tokens=last_prompt_tokens,
                            emit_event=emit_event,
                        )

                    history = self.storage.list_messages(session_id)
                    llm_messages = self._build_llm_messages(
                        project_root=project_root,
                        session=session,
                        history=history,
                        mode=req.mode,
                    )

                    await emit_event({"type": "iteration_started", "iteration": iteration})

                    stream_res: StreamResult | None = None
                    async for ev in self.llama.stream_chat(
                        messages=llm_messages,
                        tools=active_tools,
                        reasoning_effort=req.reasoning_effort,
                        max_tokens=self.settings.max_output_tokens,
                    ):
                        if cancel_ev.is_set():
                            break
                        if ev["type"] in ("llm_phase", "thinking_delta", "content_delta", "tool_call_progress"):
                            await emit_event(ev)
                        elif ev["type"] == "done":
                            stream_res = ev["result"]

                    if cancel_ev.is_set():
                        await emit_event({"type": "run_cancelled", "iteration": iteration})
                        break
                    if stream_res is None:
                        raise RuntimeError("No se recibio respuesta final del servidor de inferencia.")

                    usage = dict(stream_res.usage or {})
                    if stream_res.timings:
                        usage["timings"] = stream_res.timings
                    prompt_toks = int(usage.get("prompt_tokens") or 0)
                    comp_toks = int(usage.get("completion_tokens") or 0)
                    last_prompt_tokens = prompt_toks
                    self.storage.update_session_settings(
                        session_id,
                        add_prompt_tokens=prompt_toks,
                        add_completion_tokens=comp_toks,
                    )
                    if prompt_toks >= int(self.settings.compaction_threshold * self.settings.ctx_size):
                        session = await self._maybe_compact(
                            session=session,
                            last_prompt_tokens=prompt_toks,
                            emit_event=emit_event,
                        )

                    assistant_msg = self.storage.add_message(
                        session_id,
                        "assistant",
                        stream_res.content,
                        reasoning_content=stream_res.reasoning_content or None,
                        tool_calls=stream_res.tool_calls or None,
                        usage=usage or None,
                    )
                    final_assistant = assistant_msg
                    await emit_event({"type": "assistant_message", "message": assistant_msg})

                    if not stream_res.tool_calls:
                        await emit_event(
                            {
                                "type": "run_finished",
                                "reason": "completed",
                                "iterations": iteration,
                                "usage": usage,
                            }
                        )
                        return {"status": "completed", "message": final_assistant, "iterations": iteration}

                    for tc in stream_res.tool_calls:
                        if cancel_ev.is_set():
                            break
                        fn_name = tc["function"]["name"]
                        raw_args = tc["function"].get("arguments", "{}")
                        parsed_args = repair_json_args(raw_args)

                        await emit_event(
                            {
                                "type": "tool_call_started",
                                "tool_call_id": tc["id"],
                                "name": fn_name,
                                "arguments": parsed_args,
                            }
                        )
                        if "_raw_invalid_json" in parsed_args:
                            if stream_res.finish_reason == "length":
                                err_msg = (
                                    f"La llamada a '{fn_name}' se trunco al alcanzar el limite de tokens "
                                    f"({self.settings.max_output_tokens}). Divide el codigo en modulos mas "
                                    "pequenos o escribe secciones mas cortas por archivo."
                                )
                            else:
                                err_msg = "Argumentos JSON invalidos en tool call."
                            tool_output = json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False)
                        else:
                            sig = (fn_name, json.dumps(parsed_args, sort_keys=True, ensure_ascii=False))
                            if sig == last_tool_sig:
                                repeat_count += 1
                            else:
                                last_tool_sig = sig
                                repeat_count = 0

                            if repeat_count >= 1:
                                tool_output = json.dumps(
                                    {
                                        "ok": False,
                                        "error": (
                                            "Bucle repetitivo detectado: ya ejecutaste exactamente esta misma llamada "
                                            "y obtuviste su resultado. No la repitas; pasa al siguiente paso o entrega tu respuesta final."
                                        ),
                                    },
                                    ensure_ascii=False,
                                )
                            else:
                                tool_output = await executor.execute(fn_name, parsed_args)

                        tool_msg = self.storage.add_message(
                            session_id,
                            "tool",
                            tool_output,
                            tool_call_id=tc["id"],
                        )
                        await emit_event(
                            {
                                "type": "tool_call_finished",
                                "tool_call_id": tc["id"],
                                "name": fn_name,
                                "output": tool_output,
                                "message": tool_msg,
                            }
                        )
                        if repeat_count >= 2:
                            return await self._finalize_interrupted_turn(
                                session_id=session_id,
                                project_root=project_root,
                                session=session,
                                mode=req.mode,
                                reason="loop_detected",
                                iterations=iteration,
                                emit_event=emit_event,
                            )
                else:
                    return await self._finalize_interrupted_turn(
                        session_id=session_id,
                        project_root=project_root,
                        session=session,
                        mode=req.mode,
                        reason="max_iterations",
                        iterations=self.settings.max_iterations,
                        emit_event=emit_event,
                    )

            return {"status": "cancelled", "message": final_assistant}
        finally:
            self._running_sessions.discard(session_id)
            self._cancel_events.pop(session_id, None)
