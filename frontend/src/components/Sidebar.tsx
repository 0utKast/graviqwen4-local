import { useState } from 'react';
import {
  FileCode2,
  FileText,
  Folder,
  FolderTree,
  MessageSquare,
  Plus,
  RefreshCw,
} from 'lucide-react';
import type { Artifact, FileTreeEntry, Session } from '../types';

interface SidebarProps {
  tree: FileTreeEntry[];
  selectedFilePath: string | null;
  onSelectFile: (path: string) => void;
  onRefreshTree: () => void;
  sessions: Session[];
  activeSessionId: string | null;
  onSelectSession: (sessionId: string) => void;
  onCreateSession: () => void;
  artifacts: Artifact[];
  onSelectArtifact: (artifact: Artifact) => void;
  hasProject: boolean;
}

type SidebarTab = 'files' | 'sessions' | 'artifacts';

export function Sidebar({
  tree,
  selectedFilePath,
  onSelectFile,
  onRefreshTree,
  sessions,
  activeSessionId,
  onSelectSession,
  onCreateSession,
  artifacts,
  onSelectArtifact,
  hasProject,
}: SidebarProps) {
  const [tab, setTab] = useState<SidebarTab>('files');

  return (
    <aside className="sidebar" aria-label="Explorador y sesiones">
      <div className="tab-strip" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'files'}
          className={tab === 'files' ? 'active' : ''}
          onClick={() => setTab('files')}
        >
          <FolderTree size={13} />
          <span>Archivos</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'sessions'}
          className={tab === 'sessions' ? 'active' : ''}
          onClick={() => setTab('sessions')}
        >
          <MessageSquare size={13} />
          <span>Sesiones</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'artifacts'}
          className={tab === 'artifacts' ? 'active' : ''}
          onClick={() => setTab('artifacts')}
        >
          <FileText size={13} />
          <span>Planes</span>
        </button>
      </div>

      {tab === 'files' && (
        <>
          <div className="sidebar-toolbar">
            <span>EXPLORADOR</span>
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: '2px 6px' }}
              onClick={onRefreshTree}
              disabled={!hasProject}
              aria-label="Actualizar arbol de archivos"
            >
              <RefreshCw size={12} />
            </button>
          </div>
          <div className="sidebar-scroll">
            {!hasProject ? (
              <p style={{ color: 'var(--text-muted)', padding: '8px', fontSize: '12px' }}>
                Abre una carpeta local para explorar archivos.
              </p>
            ) : tree.length === 0 ? (
              <p style={{ color: 'var(--text-muted)', padding: '8px', fontSize: '12px' }}>
                Carpeta vacia.
              </p>
            ) : (
              tree.map((entry) => (
                <button
                  key={entry.path}
                  type="button"
                  className={`tree-item ${selectedFilePath === entry.path ? 'active' : ''}`}
                  style={{ paddingLeft: `${8 + entry.depth * 14}px` }}
                  onClick={() => {
                    if (!entry.is_dir) onSelectFile(entry.path);
                  }}
                  title={entry.path}
                >
                  {entry.is_dir ? (
                    <Folder size={13} style={{ color: 'var(--amber)', flexShrink: 0 }} />
                  ) : (
                    <FileCode2 size={13} style={{ color: 'var(--text-secondary)', flexShrink: 0 }} />
                  )}
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{entry.name}</span>
                </button>
              ))
            )}
          </div>
        </>
      )}

      {tab === 'sessions' && (
        <>
          <div className="sidebar-toolbar">
            <span>HISTORIAL ({sessions.length})</span>
            <button
              type="button"
              className="btn-primary"
              style={{ padding: '3px 8px', fontSize: '11.5px' }}
              onClick={onCreateSession}
              disabled={!hasProject}
            >
              <Plus size={12} />
              <span>Nueva</span>
            </button>
          </div>
          <div className="sidebar-scroll">
            {sessions.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`session-card ${s.id === activeSessionId ? 'active' : ''}`}
                onClick={() => onSelectSession(s.id)}
              >
                <span className="session-title">{s.title}</span>
                <span className="session-meta">
                  <span>{s.mode.toUpperCase()} · {s.reasoning_effort}</span>
                  <span>{s.total_prompt_tokens.toLocaleString()} tok</span>
                </span>
              </button>
            ))}
          </div>
        </>
      )}

      {tab === 'artifacts' && (
        <>
          <div className="sidebar-toolbar">
            <span>ARTEFACTOS ({artifacts.length})</span>
          </div>
          <div className="sidebar-scroll">
            {artifacts.length === 0 ? (
              <p style={{ color: 'var(--text-muted)', padding: '8px', fontSize: '12px' }}>
                Los planes o informes guardados con save_artifact apareceran aqui.
              </p>
            ) : (
              artifacts.map((art) => (
                <button
                  key={art.id}
                  type="button"
                  className="session-card"
                  onClick={() => onSelectArtifact(art)}
                >
                  <span className="session-title">{art.title}</span>
                  <span className="session-meta">
                    <span>{art.filename}</span>
                  </span>
                </button>
              ))
            )}
          </div>
        </>
      )}
    </aside>
  );
}
