import {
  Cpu,
  FolderOpen,
  GitBranch,
  PanelRightClose,
  PanelRightOpen,
  Play,
  Compass,
  ShieldCheck,
  ShieldAlert,
  Volume2,
  VolumeX,
} from 'lucide-react';
import type { AgentMode, DiffPolicy, Project, Telemetry } from '../types';

interface TopBarProps {
  projects: Project[];
  activeProject: Project | null;
  onSelectProject: (projectId: string) => void;
  onOpenProjectModal: () => void;
  mode: AgentMode;
  onChangeMode: (mode: AgentMode) => void;
  diffPolicy: DiffPolicy;
  onChangeDiffPolicy: (policy: DiffPolicy) => void;
  panelOpen: boolean;
  onTogglePanel: () => void;
  pendingCount: number;
  soundEnabled: boolean;
  onToggleSound: () => void;
  telemetry: Telemetry | null;
}

export function TopBar({
  projects,
  activeProject,
  onSelectProject,
  onOpenProjectModal,
  mode,
  onChangeMode,
  diffPolicy,
  onChangeDiffPolicy,
  panelOpen,
  onTogglePanel,
  pendingCount,
  soundEnabled,
  onToggleSound,
  telemetry,
}: TopBarProps) {
  const llamaOnline = telemetry?.llama_server_online ?? false;

  return (
    <header className="top-bar">
      <div className="top-bar-group">
        <div className="brand-badge">
          <Cpu size={17} className="brand-icon" />
          <span>GraviQwen 4</span>
        </div>

        <select
          aria-label="Proyecto activo"
          className="select-compact"
          value={activeProject?.id ?? ''}
          onChange={(e) => onSelectProject(e.target.value)}
          disabled={projects.length === 0}
        >
          {projects.length === 0 ? (
            <option value="">Sin proyecto abierto</option>
          ) : (
            projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))
          )}
        </select>

        <button type="button" className="btn-secondary" onClick={onOpenProjectModal}>
          <FolderOpen size={14} />
          <span>Abrir carpeta</span>
        </button>

        {activeProject?.git?.is_git_repo && (
          <span className="pill" title={`Rama Git actual (${activeProject.git.dirty_count ?? 0} cambios)`}>
            <GitBranch size={12} />
            <span>{activeProject.git.branch || 'HEAD'}</span>
            {(activeProject.git.dirty_count ?? 0) > 0 && (
              <span style={{ color: 'var(--amber)' }}>*{activeProject.git.dirty_count}</span>
            )}
          </span>
        )}
      </div>

      <div className="top-bar-group">
        <div className="segmented" role="group" aria-label="Modo del agente">
          <button
            type="button"
            className={mode === 'plan' ? 'active-plan' : ''}
            onClick={() => onChangeMode('plan')}
            title="Solo lectura y generacion de planes Markdown"
          >
            <Compass size={13} />
            <span>Plan</span>
          </button>
          <button
            type="button"
            className={mode === 'execute' ? 'active' : ''}
            onClick={() => onChangeMode('execute')}
            title="Lectura, edicion de codigo y ejecucion de comandos"
          >
            <Play size={13} />
            <span>Ejecutar</span>
          </button>
        </div>

        <div className="segmented" role="group" aria-label="Politica de diffs">
          <button
            type="button"
            className={diffPolicy === 'ask' ? 'active' : ''}
            onClick={() => onChangeDiffPolicy('ask')}
            title="Pedir aprobacion antes de aplicar diffs"
          >
            <ShieldAlert size={13} />
            <span>Revisar</span>
          </button>
          <button
            type="button"
            className={diffPolicy === 'auto' ? 'active' : ''}
            onClick={() => onChangeDiffPolicy('auto')}
            title="Aplicar diffs automaticamente con opcion de revertir"
          >
            <ShieldCheck size={13} />
            <span>Auto</span>
          </button>
        </div>

        <span
          className={`pill ${llamaOnline ? 'online' : 'offline'}`}
          title={telemetry?.llama_base_url ?? 'http://127.0.0.1:8080'}
        >
          <span>{llamaOnline ? 'llama-server ON' : 'llama-server OFF'}</span>
        </span>

        <button
          type="button"
          className="btn-secondary"
          onClick={onToggleSound}
          aria-label={soundEnabled ? 'Silenciar avisos sonoros' : 'Activar avisos sonoros'}
          title={soundEnabled ? 'Avisos sonoros activados (clic para silenciar)' : 'Avisos sonoros silenciados (clic para activar)'}
        >
          {soundEnabled ? (
            <Volume2 size={14} style={{ color: 'var(--emerald)' }} />
          ) : (
            <VolumeX size={14} style={{ color: 'var(--text-muted)' }} />
          )}
        </button>

        <button
          type="button"
          className="btn-secondary"
          onClick={onTogglePanel}
          aria-label={panelOpen ? 'Ocultar panel contextual' : 'Mostrar panel contextual'}
        >
          {panelOpen ? <PanelRightClose size={14} /> : <PanelRightOpen size={14} />}
          <span>Panel</span>
          {pendingCount > 0 && <span className="badge-count">{pendingCount}</span>}
        </button>
      </div>
    </header>
  );
}
