import type {
  AblationRun,
  ChatMessage,
  CitationItem,
  DocumentItem,
  DocumentVersionSummary,
  EvalCase,
  HealthStatus,
  IngestionJob,
  KnowledgeBase,
  MaskedProviderConfig,
  ParentChunkView,
  ProviderTestResponse,
  RetrievalStrategyConfig,
  RetrievalTrace,
  RuntimeProviderConfig,
  SessionSummary,
} from '../types';

const BYOK_STORAGE_KEY = 'verity_rag_byok_config_v2';

export const DEFAULT_BYOK_CONFIG: RuntimeProviderConfig = {
  llm_provider: 'local',
  llm_base_url: 'https://api.deepseek.com/v1',
  llm_api_key: '',
  llm_model: 'deepseek-chat',
  embedding_provider: 'local',
  embedding_base_url: 'https://api.siliconflow.cn/v1',
  embedding_api_key: '',
  embedding_model: 'BAAI/bge-m3',
  reranker_provider: 'local',
  reranker_base_url: 'https://api.siliconflow.cn/v1',
  reranker_api_key: '',
  reranker_model: 'BAAI/bge-reranker-v2-m3',
  reranker_timeout_ms: 1800,
};

export function loadByokConfig(): RuntimeProviderConfig {
  try {
    const raw = localStorage.getItem(BYOK_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_BYOK_CONFIG };
    return { ...DEFAULT_BYOK_CONFIG, ...JSON.parse(raw) };
  } catch {
    return { ...DEFAULT_BYOK_CONFIG };
  }
}

export function saveByokConfig(cfg: RuntimeProviderConfig): void {
  localStorage.setItem(BYOK_STORAGE_KEY, JSON.stringify(cfg));
}

function encodeByokHeader(cfg: RuntimeProviderConfig): string | null {
  const hasRemote =
    cfg.llm_provider === 'openai_compatible' ||
    cfg.embedding_provider === 'openai_compatible' ||
    cfg.reranker_provider === 'openai_compatible';
  if (!hasRemote) return null;
  const jsonStr = JSON.stringify(cfg);
  const bytes = new TextEncoder().encode(jsonStr);
  let bin = '';
  bytes.forEach((b) => {
    bin += String.fromCharCode(b);
  });
  return btoa(bin);
}

function buildHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  const encoded = encodeByokHeader(loadByokConfig());
  if (encoded) {
    headers['X-Verity-Provider-Config'] = encoded;
  }
  return headers;
}

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const isForm = init?.body instanceof FormData;
  const hasBody = init?.body !== undefined && init?.body !== null;
  const baseHeaders: Record<string, string> = {
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (hasBody && !isForm && !baseHeaders['Content-Type']) {
    baseHeaders['Content-Type'] = 'application/json';
  }
  const headers = buildHeaders(baseHeaders);
  const resp = await fetch(url, { ...init, headers });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      msg = data.detail || data.message || msg;
    } catch {
      // ignore non-json error body
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  health: () => apiFetch<HealthStatus>('/api/health'),

  // Knowledge Bases
  listKbs: () => apiFetch<KnowledgeBase[]>('/api/kbs'),
  createKb: (body: {
    name: string;
    description: string;
    default_acl_roles: string[];
    custom_glossary: string[];
  }) => apiFetch<KnowledgeBase>('/api/kbs', { method: 'POST', body: JSON.stringify(body) }),
  deleteKb: (kbId: string) => apiFetch<{ deleted: boolean }>(`/api/kbs/${kbId}`, { method: 'DELETE' }),

  // Documents & Ingestion
  listDocs: (kbId: string) => apiFetch<DocumentItem[]>(`/api/kbs/${kbId}/documents`),
  listJobs: (kbId: string) => apiFetch<IngestionJob[]>(`/api/kbs/${kbId}/jobs`),
  getJob: (jobId: string) => apiFetch<IngestionJob>(`/api/jobs/${jobId}`),
  uploadDoc: (
    kbId: string,
    file: File,
    opts: { title?: string; acl_roles: string[]; doc_id?: string; chunking_strategy?: string },
  ) => {
    const form = new FormData();
    form.append('file', file);
    if (opts.title) form.append('title', opts.title);
    form.append('acl_roles', JSON.stringify(opts.acl_roles));
    if (opts.doc_id) form.append('doc_id', opts.doc_id);
    if (opts.chunking_strategy) form.append('chunking_strategy', opts.chunking_strategy);
    return apiFetch<IngestionJob>(`/api/kbs/${kbId}/documents/upload`, { method: 'POST', body: form });
  },
  ingestText: (
    kbId: string,
    body: {
      title: string;
      content: string;
      file_ext: '.md' | '.txt';
      acl_roles: string[];
      doc_id?: string | null;
      chunking_strategy?: 'parent_child' | 'fixed';
    },
  ) => apiFetch<IngestionJob>(`/api/kbs/${kbId}/documents/text`, { method: 'POST', body: JSON.stringify(body) }),
  listVersions: (docId: string) => apiFetch<DocumentVersionSummary[]>(`/api/documents/${docId}/versions`),
  rollbackVersion: (docId: string, version: number) =>
    apiFetch<DocumentItem>(`/api/documents/${docId}/rollback/${version}`, { method: 'POST' }),
  updateDocAcl: (docId: string, aclRoles: string[]) =>
    apiFetch<DocumentItem>(`/api/documents/${docId}/acl`, {
      method: 'PATCH',
      body: JSON.stringify({ acl_roles: aclRoles }),
    }),
  inspectChunks: (docId: string, version?: number) =>
    apiFetch<ParentChunkView[]>(
      `/api/documents/${docId}/chunks${version !== undefined ? `?version=${version}` : ''}`,
    ),
  deleteDoc: (docId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/documents/${docId}`, { method: 'DELETE' }),

  // Sessions, Traces & Feedback
  listSessions: (kbId: string) => apiFetch<SessionSummary[]>(`/api/kbs/${kbId}/sessions`),
  getMessages: (sessionId: string) => apiFetch<ChatMessage[]>(`/api/sessions/${sessionId}/messages`),
  deleteSession: (sessionId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/sessions/${sessionId}`, { method: 'DELETE' }),
  getTrace: (traceId: string) => apiFetch<RetrievalTrace>(`/api/traces/${traceId}`),
  submitFeedback: (body: {
    trace_id: string;
    rating: 'up' | 'down';
    reason_tag: string;
    comment: string;
    promote_to_eval: boolean;
    expected_answer: string;
  }) =>
    apiFetch<{ feedback_id: string; promoted_case_id: string | null }>('/api/chat/feedback', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Evaluation & Ablation Lab
  listEvalCases: (kbId: string) => apiFetch<EvalCase[]>(`/api/kbs/${kbId}/eval/cases`),
  createEvalCase: (
    kbId: string,
    body: Omit<EvalCase, 'case_id' | 'source' | 'created_at'>,
  ) => apiFetch<EvalCase>(`/api/kbs/${kbId}/eval/cases`, { method: 'POST', body: JSON.stringify(body) }),
  deleteEvalCase: (caseId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/eval/cases/${caseId}`, { method: 'DELETE' }),
  runAblation: (body: { kb_id: string; use_llm_judge?: boolean }) =>
    apiFetch<AblationRun>('/api/eval/ablation', { method: 'POST', body: JSON.stringify(body) }),
  listAblationRuns: (kbId: string) => apiFetch<AblationRun[]>(`/api/kbs/${kbId}/eval/runs`),

  // Settings
  getSettings: () => apiFetch<MaskedProviderConfig>('/api/settings'),
  saveServerSettings: (cfg: RuntimeProviderConfig) =>
    apiFetch<MaskedProviderConfig>('/api/settings', { method: 'PUT', body: JSON.stringify(cfg) }),
  testProvider: (target: 'llm' | 'embedding' | 'reranker', config: RuntimeProviderConfig) =>
    apiFetch<ProviderTestResponse>('/api/settings/test', {
      method: 'POST',
      body: JSON.stringify({ target, config }),
    }),
};

export interface StreamCallbacks {
  onSession?: (data: { session_id: string; trace_id: string; kb_index_epoch: number; llm_model: string }) => void;
  onStage?: (stage: Record<string, unknown>) => void;
  onToken?: (delta: string) => void;
  onFinal?: (data: { rendered_text: string; citations: CitationItem[]; trace: RetrievalTrace }) => void;
  onError?: (msg: string) => void;
}

export async function streamChat(
  req: {
    kb_id: string;
    session_id?: string | null;
    query: string;
    user_roles: string[];
    strategy: RetrievalStrategyConfig;
  },
  callbacks: StreamCallbacks,
): Promise<void> {
  const resp = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: buildHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(req),
  });

  if (!resp.ok || !resp.body) {
    let msg = `请求失败 (${resp.status})`;
    try {
      const err = await resp.json();
      msg = err.detail || msg;
    } catch {
      // ignore
    }
    callbacks.onError?.(msg);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split('\n\n');
    buffer = frames.pop() || '';

    for (const frame of frames) {
      if (!frame.trim()) continue;
      let eventName = 'message';
      const dataLines: string[] = [];
      for (const line of frame.split('\n')) {
        if (line.startsWith('event:')) eventName = line.slice(6).trim();
        else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) continue;
      try {
        const parsed = JSON.parse(dataLines.join('\n'));
        if (eventName === 'session') callbacks.onSession?.(parsed);
        else if (eventName === 'stage') callbacks.onStage?.(parsed);
        else if (eventName === 'token') callbacks.onToken?.(parsed.delta || '');
        else if (eventName === 'final') callbacks.onFinal?.(parsed);
        else if (eventName === 'error') callbacks.onError?.(parsed.message || '流式输出异常');
      } catch {
        // ignore malformed frame
      }
    }
  }
}
