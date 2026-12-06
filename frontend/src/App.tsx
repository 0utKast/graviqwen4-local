import { useCallback, useEffect, useRef, useState } from 'react';
import { api, buildSessionWsUrl } from './api';
import { playApprovalChime, playDoneChime, playErrorTone, unlockAudio } from './sound';
import { ChatPane } from './components/ChatPane';
import { ContextPanel, type RightPanelTab } from './components/ContextPanel';
import { OpenProjectModal } from './components/OpenProjectModal';
import { Sidebar } from './components/Sidebar';
import { TelemetryBar } from './components/TelemetryBar';
import { TopBar } from './components/TopBar';
import type {
  AgentMode,
  Artifact,
  Attachment,
  CommandApproval,
  DecisionType,
  DiffPolicy,
  DiffProposal,
  FileTreeEntry,
  LiveToolEvent,
  Message,
  Project,
  ReasoningEffort,
  RunPhase,
  Session,
  StreamingToolDraft,
  Telemetry,
  ViewerTarget,
  WsEvent,
} from './types';

export function App() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [tree, setTree] = useState<FileTreeEntry[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [activeSession, setActiveSession] = useState<Session | null>(null);

  const [messages, setMessages] = useState<Message[]>([]);
  const [diffs, setDiffs] = useState<DiffProposal[]>([]);
  const [commands, setCommands] = useState<CommandApproval[]>([]);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);

  const [mode, setMode] = useState<AgentMode>('execute');
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>('low');
  const [diffPolicy, setDiffPolicy] = useState<DiffPolicy>('ask');
  const [autoApproveReadonly, setAutoApproveReadonly] = useState(true);

  const [isRunning, setIsRunning] = useState(false);
  const [runPhase, setRunPhase] = useState<RunPhase>('prefill');
  const [runStartedAt, setRunStartedAt] = useState<number | null>(null);
  const [streamThinking, setStreamThinking] = useState('');
  const [streamContent, setStreamContent] = useState('');
  const [draftingTools, setDraftingTools] = useState<StreamingToolDraft[]>([]);
  const [liveTools, setLiveTools] = useState<LiveToolEvent[]>([]);

  const [pendingAttachments, setPendingAttachments] = useState<Attachment[]>([]);
  const [uploadingMedia, setUploadingMedia] = useState(false);
  const [keepOriginalImage, setKeepOriginalImage] = useState(false);

  const [panelOpen, setPanelOpen] = useState(true);
  const [rightTab, setRightTab] = useState<RightPanelTab>('actions');
  const [viewer, setViewer] = useState<ViewerTarget>(null);
  const [selectedFilePath, setSelectedFilePath] = useState<string | null>(null);

  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [soundEnabled, setSoundEnabled] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('qwen4_sound_enabled') !== 'false';
    } catch {
      return true;
    }
  });

  const wsRef = useRef<WebSocket | null>(null);
  const soundEnabledRef = useRef(soundEnabled);

  useEffect(() => {
    soundEnabledRef.current = soundEnabled;
    try {
      window.localStorage.setItem('qwen4_sound_enabled', String(soundEnabled));
    } catch {
      // Ignorar si localStorage no esta disponible
    }
  }, [soundEnabled]);

  const refreshTelemetry = useCallback(async () => {
    try {
      const data = await api.getTelemetry();
      setTelemetry(data);
    } catch {
      // Silenciar fallo transitorio si el backend no responde aun
    }
  }, []);

  const loadSessionDetail = useCallback(async (sessionId: string) => {
    const detail = await api.getSessionDetail(sessionId);
    setActiveSession(detail.session);
    setMode(detail.session.mode);
    setReasoningEffort(detail.session.reasoning_effort);
    setMessages(detail.messages);
    setDiffs(detail.diffs);
    setCommands(detail.command_approvals);
    setArtifacts(detail.artifacts);
    setIsRunning(detail.is_running);
  }, []);

  const loadProjectWorkspace = useCallback(
    async (project: Project) => {
      setActiveProject(project);
      setViewer(null);
      setSelectedFilePath(null);
      setPendingAttachments([]);

      const [treeRes, sessList] = await Promise.all([
        api.getProjectTree(project.id),
        api.listSessions(project.id),
      ]);
      setTree(treeRes.entries);

      if (sessList.length > 0) {
        setSessions(sessList);
        await loadSessionDetail(sessList[0].id);
      } else {
        const created = await api.createSession(project.id, {
          title: 'Sesion inicial',
          mode: 'execute',
          reasoning_effort: 'low',
        });
        setSessions([created]);
        await loadSessionDetail(created.id);
      }
    },
    [loadSessionDetail],
  );

  // Carga inicial de proyectos + polling de telemetria cada 2.5s
  useEffect(() => {
    void refreshTelemetry();
    const timer = window.setInterval(() => {
      void refreshTelemetry();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [refreshTelemetry]);

  useEffect(() => {
    let mounted = true;
    async function init() {
      try {
        const list = await api.listProjects();
        if (!mounted) return;
        setProjects(list);
        if (list.length > 0) {
          await loadProjectWorkspace(list[0]);
        } else {
          setProjectModalOpen(true);
        }
      } catch (err) {
        if (mounted) {
          setErrorMsg(err instanceof Error ? err.message : 'No se pudo conectar con el backend');
        }
      }
    }
    void init();
    return () => {
      mounted = false;
    };
  }, [loadProjectWorkspace]);

  // Conexion WebSocket reactiva con reconexion automatica por sesion activa
  useEffect(() => {
    if (!activeSession?.id) {
      setWsConnected(false);
      return;
    }
    const sid = activeSession.id;
    let closedByEffect = false;
    let reconnectTimer: number | null = null;

    function connectWs() {
      if (closedByEffect) return;
      const ws = new WebSocket(buildSessionWsUrl(sid));
      wsRef.current = ws;

      ws.onopen = () => {
        if (closedByEffect) return;
        setWsConnected(true);
        void loadSessionDetail(sid);
      };
      ws.onclose = () => {
        if (closedByEffect) return;
        setWsConnected(false);
        if (wsRef.current === ws) wsRef.current = null;
        reconnectTimer = window.setTimeout(connectWs, 2000);
      };
      ws.onerror = () => {
        if (!closedByEffect) setWsConnected(false);
      };
      ws.onmessage = (rawEvent) => {
        const ev = JSON.parse(rawEvent.data as string) as WsEvent;
        switch (ev.type) {
          case 'user_message_saved':
            if (ev.message) {
              const saved = ev.message;
              setMessages((prev) => (prev.some((m) => m.id === saved.id) ? prev : [...prev, saved]));
            }
            break;
          case 'iteration_started':
            setRunPhase('prefill');
            setStreamThinking('');
            setStreamContent('');
            setDraftingTools([]);
            setLiveTools([]);
            break;
          case 'llm_phase':
            if (ev.phase) setRunPhase(ev.phase);
            break;
          case 'thinking_delta':
            setRunPhase('thinking');
            if (ev.delta) setStreamThinking((prev) => prev + ev.delta);
            break;
          case 'tool_call_progress':
            setRunPhase('tool_draft');
            if (typeof ev.index === 'number') {
              const draft: StreamingToolDraft = {
                index: ev.index,
                name: ev.name || 'tool',
                chars: ev.chars ?? 0,
                preview: ev.preview ?? '',
              };
              setDraftingTools((prev) => {
                const idx = prev.findIndex((x) => x.index === draft.index);
                if (idx === -1) return [...prev, draft];
                const copy = [...prev];
                copy[idx] = draft;
                return copy;
              });
            }
            break;
          case 'content_delta':
            setRunPhase('responding');
            if (ev.delta) setStreamContent((prev) => prev + ev.delta);
            break;
          case 'tool_call_started':
            setRunPhase('tool_exec');
            setDraftingTools([]);
            if (ev.tool_call_id && ev.name) {
              const toolCallId = ev.tool_call_id;
              const name = ev.name;
              setLiveTools((prev) => [
                ...prev,
                {
                  tool_call_id: toolCallId,
                  name,
                  arguments: ev.arguments ?? {},
                  status: 'running',
                },
              ]);
            }
            break;
          case 'tool_call_finished':
            if (ev.tool_call_id) {
              setLiveTools((prev) =>
                prev.map((lt) =>
                  lt.tool_call_id === ev.tool_call_id
                    ? { ...lt, status: 'done', output: ev.output }
                    : lt,
                ),
              );
            }
            break;
          case 'assistant_message':
            if (ev.message) {
              const msg = ev.message;
              setMessages((prev) => [...prev, msg]);
              setStreamThinking('');
              setStreamContent('');
              setDraftingTools([]);
              setLiveTools([]);
            }
            break;
          case 'diff_proposed':
            if (ev.diff) {
              const d = ev.diff;
              setDiffs((prev) => [d, ...prev]);
              setRunPhase('waiting_approval');
              setPanelOpen(true);
              setRightTab('actions');
              if (soundEnabledRef.current) playApprovalChime();
            }
            break;
          case 'diff_applied':
            if (ev.diff) {
              const d = ev.diff;
              setDiffs((prev) => {
                const exists = prev.some((x) => x.id === d.id);
                return exists ? prev.map((x) => (x.id === d.id ? d : x)) : [d, ...prev];
              });
              if (activeProject) {
                void api.getProjectTree(activeProject.id).then((t) => setTree(t.entries));
              }
            }
            break;
          case 'diff_rejected':
            if (ev.diff_id) {
              setDiffs((prev) =>
                prev.map((x) => (x.id === ev.diff_id ? { ...x, status: 'rejected' } : x)),
              );
            }
            break;
          case 'command_approval_required':
            if (ev.approval) {
              const cmd = ev.approval;
              setCommands((prev) => [cmd, ...prev]);
              setRunPhase('waiting_approval');
              setPanelOpen(true);
              setRightTab('actions');
              if (soundEnabledRef.current) playApprovalChime();
            }
            break;
          case 'command_auto_approved':
            if (ev.approval) {
              const cmd = ev.approval;
              setCommands((prev) => [cmd, ...prev]);
            }
            break;
          case 'command_finished':
            if (ev.approval) {
              const cmd = ev.approval;
              setCommands((prev) => prev.map((x) => (x.id === cmd.id ? cmd : x)));
            }
            break;
          case 'command_rejected':
            if (ev.approval_id) {
              setCommands((prev) =>
                prev.map((x) => (x.id === ev.approval_id ? { ...x, status: 'rejected' } : x)),
              );
            }
            break;
          case 'artifact_saved':
            if (ev.artifact) {
              const art = ev.artifact;
              setArtifacts((prev) => [art, ...prev]);
            }
            break;
          case 'run_finished':
            if (ev.reason === 'max_iterations') {
              setErrorMsg(
                'El agente alcanzo el limite de iteraciones del turno y se detuvo automaticamente. Puedes pedirle que continue desde aqui.',
              );
              if (soundEnabledRef.current) playErrorTone();
            } else if (ev.reason === 'loop_detected') {
              setErrorMsg(
                'Se detuvo automaticamente un bucle repetitivo de herramientas para evitar llamadas duplicadas.',
              );
              if (soundEnabledRef.current) playErrorTone();
            } else if (soundEnabledRef.current) {
              playDoneChime();
            }
            setIsRunning(false);
            setRunStartedAt(null);
            setStreamThinking('');
            setStreamContent('');
            setDraftingTools([]);
            setLiveTools([]);
            void loadSessionDetail(sid);
            void refreshTelemetry();
            break;
          case 'run_cancelled':
            setIsRunning(false);
            setRunStartedAt(null);
            setStreamThinking('');
            setStreamContent('');
            setDraftingTools([]);
            setLiveTools([]);
            void loadSessionDetail(sid);
            void refreshTelemetry();
            break;
          case 'error':
            if (soundEnabledRef.current) playErrorTone();
            setIsRunning(false);
            setRunStartedAt(null);
            setDraftingTools([]);
            setErrorMsg(ev.detail ?? 'Error en la ejecucion del agente');
            void loadSessionDetail(sid);
            break;
          default:
            break;
        }
      };
    }

    connectWs();

    return () => {
      closedByEffect = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [activeSession?.id, activeProject, loadSessionDetail, refreshTelemetry]);

  async function handleOpenPath(rootPath: string) {
    const opened = await api.openProject(rootPath);
    const list = await api.listProjects();
    setProjects(list);
    await loadProjectWorkspace(opened);
  }

  async function handleSelectProject(projectId: string) {
    const found = projects.find((p) => p.id === projectId);
    if (found) await loadProjectWorkspace(found);
  }

  async function handleCreateSession() {
    if (!activeProject) return;
    const created = await api.createSession(activeProject.id, {
      title: `Sesion ${sessions.length + 1}`,
      mode,
      reasoning_effort: reasoningEffort,
    });
    setSessions((prev) => [created, ...prev]);
    await loadSessionDetail(created.id);
  }

  async function handleSelectFile(path: string) {
    if (!activeProject) return;
    setSelectedFilePath(path);
    const res = await api.readProjectFile(activeProject.id, path);
    setViewer({ kind: 'file', path: res.path, content: res.content });
    setPanelOpen(true);
    setRightTab('viewer');
  }

  async function handleUploadFiles(files: File[]) {
    if (!activeProject) return;
    setUploadingMedia(true);
    setErrorMsg(null);
    try {
      const uploaded: Attachment[] = [];
      for (const f of files) {
        const att = await api.uploadMedia(activeProject.id, f, {
          keepOriginal: keepOriginalImage,
        });
        uploaded.push(att);
      }
      setPendingAttachments((prev) => [...prev, ...uploaded]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Error subiendo archivo multimedia');
    } finally {
      setUploadingMedia(false);
    }
  }

  function handleSendMessage(content: string) {
    if (!activeSession || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      setErrorMsg('WebSocket no conectado. Verifica que el backend FastAPI este corriendo.');
      return;
    }
    unlockAudio();
    setErrorMsg(null);
    setIsRunning(true);
    setRunPhase('prefill');
    setRunStartedAt(Date.now());
    setStreamThinking('');
    setStreamContent('');
    setDraftingTools([]);
    setLiveTools([]);

    const attachmentIds = pendingAttachments.map((a) => a.id);
    setPendingAttachments([]);

    wsRef.current.send(
      JSON.stringify({
        action: 'start_turn',
        content,
        mode,
        reasoning_effort: reasoningEffort,
        diff_policy: diffPolicy,
        auto_approve_readonly_cmds: autoApproveReadonly,
        attachments: attachmentIds,
      }),
    );
  }

  async function handleStopRun() {
    if (!activeSession) return;
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ action: 'cancel' }));
    } else {
      await api.cancelSession(activeSession.id);
    }
  }

  async function handleDecideDiff(diffId: string, decision: DecisionType) {
    try {
      const res = await api.decideDiff(diffId, decision);
      if (res.diff) {
        const updated = res.diff;
        setDiffs((prev) => prev.map((d) => (d.id === diffId ? updated : d)));
        if (updated.status === 'approved' && activeProject) {
          void api.getProjectTree(activeProject.id).then((t) => setTree(t.entries));
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'No se pudo procesar la decision del diff');
    }
  }

  async function handleRevertDiff(diffId: string) {
    try {
      const res = await api.revertDiff(diffId);
      setDiffs((prev) => prev.map((d) => (d.id === diffId ? res.diff : d)));
      if (activeProject) {
        const t = await api.getProjectTree(activeProject.id);
        setTree(t.entries);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'No se pudo revertir el diff');
    }
  }

  async function handleDecideCommand(approvalId: string, decision: DecisionType) {
    try {
      const res = await api.decideCommand(approvalId, decision);
      if (res.approval) {
        const updated = res.approval;
        setCommands((prev) => prev.map((c) => (c.id === approvalId ? updated : c)));
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'No se pudo ejecutar o rechazar el comando');
    }
  }

  let currentContextTokens = 0;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const pt = messages[i]?.usage?.prompt_tokens;
    if (typeof pt === 'number' && pt > 0) {
      currentContextTokens = pt;
      break;
    }
  }

  const pendingCount =
    diffs.filter((d) => d.status === 'pending').length +
    commands.filter((c) => c.status === 'pending').length;

  useEffect(() => {
    if (pendingCount > 0) {
      document.title = `(${pendingCount}) Aprobacion pendiente · GraviQwen 4`;
    } else if (isRunning) {
      document.title = 'Ejecutando... · GraviQwen 4';
    } else {
      document.title = 'GraviQwen 4: Agente local';
    }
  }, [pendingCount, isRunning]);

  function handleToggleSound() {
    setSoundEnabled((prev) => {
      const next = !prev;
      if (next) {
        unlockAudio();
        playApprovalChime();
      }
      return next;
    });
  }

  return (
    <div className="app-shell">
      <TopBar
        projects={projects}
        activeProject={activeProject}
        onSelectProject={(id) => void handleSelectProject(id)}
        onOpenProjectModal={() => setProjectModalOpen(true)}
        mode={mode}
        onChangeMode={setMode}
        diffPolicy={diffPolicy}
        onChangeDiffPolicy={setDiffPolicy}
        panelOpen={panelOpen}
        onTogglePanel={() => setPanelOpen((v) => !v)}
        pendingCount={pendingCount}
        soundEnabled={soundEnabled}
        onToggleSound={handleToggleSound}
        telemetry={telemetry}
      />

      <div className={`workspace-grid ${panelOpen ? '' : 'panel-collapsed'}`}>
        <Sidebar
          tree={tree}
          selectedFilePath={selectedFilePath}
          onSelectFile={(path) => void handleSelectFile(path)}
          onRefreshTree={() => {
            if (activeProject) {
              void api.getProjectTree(activeProject.id).then((t) => setTree(t.entries));
            }
          }}
          sessions={sessions}
          activeSessionId={activeSession?.id ?? null}
          onSelectSession={(sid) => void loadSessionDetail(sid)}
          onCreateSession={() => void handleCreateSession()}
          artifacts={artifacts}
          onSelectArtifact={(art) => {
            setViewer({ kind: 'artifact', artifact: art });
            setPanelOpen(true);
            setRightTab('viewer');
          }}
          hasProject={Boolean(activeProject)}
        />

        <ChatPane
          hasProject={Boolean(activeProject)}
          hasSession={Boolean(activeSession)}
          mode={mode}
          messages={messages}
          compactedSummary={activeSession?.compacted_summary ?? null}
          isRunning={isRunning}
          runPhase={runPhase}
          runStartedAt={runStartedAt}
          streamThinking={streamThinking}
          streamContent={streamContent}
          draftingTools={draftingTools}
          liveTools={liveTools}
          reasoningEffort={reasoningEffort}
          onChangeReasoningEffort={setReasoningEffort}
          autoApproveReadonly={autoApproveReadonly}
          onChangeAutoApproveReadonly={setAutoApproveReadonly}
          pendingAttachments={pendingAttachments}
          uploadingMedia={uploadingMedia}
          keepOriginalImage={keepOriginalImage}
          onChangeKeepOriginalImage={setKeepOriginalImage}
          onUploadFiles={handleUploadFiles}
          onRemoveAttachment={(id) =>
            setPendingAttachments((prev) => prev.filter((a) => a.id !== id))
          }
          onSendMessage={handleSendMessage}
          onStopRun={() => void handleStopRun()}
          onOpenProjectModal={() => setProjectModalOpen(true)}
          errorMsg={errorMsg}
          onDismissError={() => setErrorMsg(null)}
        />

        {panelOpen && (
          <ContextPanel
            activeTab={rightTab}
            onChangeTab={setRightTab}
            diffs={diffs}
            commands={commands}
            viewer={viewer}
            onDecideDiff={handleDecideDiff}
            onRevertDiff={handleRevertDiff}
            onDecideCommand={handleDecideCommand}
          />
        )}
      </div>

      <TelemetryBar
        telemetry={telemetry}
        session={activeSession}
        currentContextTokens={currentContextTokens}
        wsConnected={wsConnected}
      />

      <OpenProjectModal
        open={projectModalOpen}
        projects={projects}
        onClose={() => setProjectModalOpen(false)}
        onOpenPath={handleOpenPath}
      />
    </div>
  );
}
export default App;
