export type AgentMode = 'plan' | 'execute';
export type ReasoningEffort = 'off' | 'low' | 'high' | 'xhigh';
export type DiffPolicy = 'ask' | 'auto';
export type DecisionType = 'approve' | 'reject';

export interface GitSummary {
  is_git_repo: boolean;
  branch?: string | null;
  dirty_count?: number;
}

export interface Project {
  id: string;
  name: string;
  root_path: string;
  git: GitSummary;
  created_at: string;
  updated_at: string;
}

export interface FileTreeEntry {
  path: string;
  name: string;
  is_dir: boolean;
  depth: number;
  size: number | null;
}

export interface Session {
  id: string;
  project_id: string;
  title: string;
  mode: AgentMode;
  reasoning_effort: ReasoningEffort;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  compacted_summary: string | null;
  created_at: string;
  updated_at: string;
}

export interface ToolCallItem {
  id: string;
  type: 'function';
  function: {
    name: string;
    arguments: string;
  };
}

export interface Message {
  id: string;
  session_id: string;
  role: 'user' | 'assistant' | 'tool' | 'system';
  content: string | null;
  reasoning_content: string | null;
  tool_calls: ToolCallItem[] | null;
  tool_call_id: string | null;
  attachments: string[];
  usage: {
    prompt_tokens?: number;
    completion_tokens?: number;
    timings?: {
      prompt_per_second?: number;
      predicted_per_second?: number;
    };
  } | null;
  created_at: string;
}

export interface DiffProposal {
  id: string;
  session_id: string;
  project_id: string;
  rel_path: string;
  diff_text: string;
  existed_before: boolean;
  status: 'pending' | 'approved' | 'rejected' | 'reverted';
  created_at: string;
  resolved_at: string | null;
}

export interface CommandApproval {
  id: string;
  session_id: string;
  project_id: string;
  command: string;
  cwd_rel: string;
  status: 'pending' | 'approved' | 'rejected' | 'executed';
  exit_code: number | null;
  stdout: string | null;
  stderr: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface Artifact {
  id: string;
  session_id: string;
  project_id: string;
  filename: string;
  title: string;
  content: string;
  created_at: string;
}

export interface Attachment {
  id: string;
  project_id: string;
  kind: 'image' | 'video';
  original_filename: string;
  frame_count: number;
  metadata: {
    original_width?: number;
    original_height?: number;
    width?: number;
    height?: number;
    resized?: boolean;
    fps?: number;
    max_frames?: number;
  };
  created_at: string;
}

export interface SessionDetail {
  session: Session;
  messages: Message[];
  diffs: DiffProposal[];
  command_approvals: CommandApproval[];
  artifacts: Artifact[];
  is_running: boolean;
}

export interface Telemetry {
  llama_server_online: boolean;
  llama_is_processing?: boolean;
  llama_base_url: string;
  vram_used_mib: number | null;
  vram_free_mib: number | null;
  vram_total_mib: number | null;
  ram_used_gb: number;
  ram_available_gb: number;
  ram_total_gb: number;
  ctx_size: number;
  last_gen_tps: number | null;
  last_prompt_tps: number | null;
  active_model: string | null;
  n_cpu_moe: number | null;
  mtp_enabled: boolean | null;
}

export type ViewerTarget =
  | { kind: 'file'; path: string; content: string }
  | { kind: 'artifact'; artifact: Artifact }
  | null;

export type RunPhase =
  | 'prefill'
  | 'thinking'
  | 'tool_draft'
  | 'responding'
  | 'tool_exec'
  | 'waiting_approval';

export interface StreamingToolDraft {
  index: number;
  name: string;
  chars: number;
  preview: string;
}

export interface LiveToolEvent {
  tool_call_id: string;
  name: string;
  arguments: Record<string, unknown>;
  status: 'running' | 'done';
  output?: string;
}

export interface WsEvent {
  type: string;
  delta?: string;
  phase?: RunPhase;
  index?: number;
  chars?: number;
  preview?: string;
  iteration?: number;
  message?: Message;
  diff?: DiffProposal;
  diff_id?: string;
  rel_path?: string;
  approval?: CommandApproval;
  approval_id?: string;
  artifact?: Artifact;
  tool_call_id?: string;
  name?: string;
  arguments?: Record<string, unknown>;
  output?: string;
  summary?: string;
  reason?: string;
  detail?: string;
}
