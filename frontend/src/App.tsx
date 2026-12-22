import React, { useCallback, useEffect, useState } from 'react';
import { api } from './api/client';
import { ChatStudio } from './components/ChatStudio';
import { EvaluationLab } from './components/EvaluationLab';
import { BookIcon, ChatIcon, FlaskIcon, ShieldIcon, SlidersIcon } from './components/Icons';
import { KnowledgeBaseView } from './components/KnowledgeBaseView';
import { SettingsView } from './components/SettingsView';
import type { HealthStatus, KnowledgeBase } from './types';

type ActiveTab = 'chat' | 'kb' | 'eval' | 'settings';

const ROLE_PRESETS: Array<{ id: string; label: string; roles: string[]; privileged?: boolean }> = [
  { id: 'employee', label: '普通员工 (public)', roles: ['public', 'employee'] },
  { id: 'eng', label: '研发 (engineering)', roles: ['public', 'engineering'] },
  { id: 'hr_admin', label: 'HR / 管理员 (hr,admin)', roles: ['public', 'employee', 'engineering', 'hr', 'admin'], privileged: true },
];

export default function App() {
  const [tab, setTab] = useState<ActiveTab>('chat');
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [activeKbId, setActiveKbId] = useState<string>('');
  const [rolePresetId, setRolePresetId] = useState<string>('employee');
  const [toast, setToast] = useState<string | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? null : cur));
    }, 3600);
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const [h, list] = await Promise.all([api.health(), api.listKbs()]);
      setHealth(h);
      setKbs(list);
      setActiveKbId((prev) =>
        prev && list.some((k) => k.kb_id === prev) ? prev : list[0]?.kb_id || '',
      );
    } catch (err) {
      notify(`后端连接失败：${(err as Error).message}`);
    }
  }, [notify]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  const activeKb = kbs.find((k) => k.kb_id === activeKbId) || null;
  const activeRolePreset =
    ROLE_PRESETS.find((r) => r.id === rolePresetId) || ROLE_PRESETS[0];

  return (
    <div className="studio-shell">
      {/* Left Navigation Rail */}
      <nav className="nav-rail" aria-label="主导航">
        <div className="brand-mark" title="VerityRAG Studio">
          V
        </div>
        <button
          id="nav-chat"
          type="button"
          className={`rail-btn ${tab === 'chat' ? 'active' : ''}`}
          title="问答与白盒溯源工作台"
          onClick={() => setTab('chat')}
        >
          <ChatIcon />
        </button>
        <button
          id="nav-kb"
          type="button"
          className={`rail-btn ${tab === 'kb' ? 'active' : ''}`}
          title="知识库与父子分块透视"
          onClick={() => setTab('kb')}
        >
          <BookIcon />
        </button>
        <button
          id="nav-eval"
          type="button"
          className={`rail-btn ${tab === 'eval' ? 'active' : ''}`}
          title="离线评测与五策略消融实验室"
          onClick={() => setTab('eval')}
        >
          <FlaskIcon />
        </button>
        <div className="rail-spacer" />
        <button
          id="nav-settings"
          type="button"
          className={`rail-btn ${tab === 'settings' ? 'active' : ''}`}
          title="模型接入与 BYOK 设置"
          onClick={() => setTab('settings')}
        >
          <SlidersIcon />
        </button>
      </nav>

      {/* Top Precision Bar */}
      <header className="topbar">
        <div className="topbar-left">
          <div className="app-title-block">
            <h1>VerityRAG</h1>
            <span className="app-title-sub">Production RAG Studio · FTS5 + Vector + RBAC</span>
          </div>
          <span className="topbar-divider" />
          <select
            id="kb-selector"
            aria-label="选择知识库"
            className="select-compact"
            value={activeKbId}
            onChange={(e) => setActiveKbId(e.target.value)}
          >
            {kbs.map((kb) => (
              <option key={kb.kb_id} value={kb.kb_id}>
                {kb.name} (Epoch #{kb.index_epoch})
              </option>
            ))}
          </select>
        </div>

        <div className="topbar-controls">
          <div className="role-pill-group" title="模拟当前访客的 RBAC 角色，验证前置权限过滤">
            <span style={{ padding: '0 6px', color: 'var(--ink-muted)', display: 'inline-flex', alignItems: 'center' }}>
              <ShieldIcon size={13} />
            </span>
            {ROLE_PRESETS.map((rp) => (
              <button
                key={rp.id}
                id={`role-${rp.id}`}
                type="button"
                className={`role-pill ${rolePresetId === rp.id ? 'active' : ''} ${
                  rp.privileged ? 'privileged' : ''
                }`}
                onClick={() => {
                  setRolePresetId(rp.id);
                  notify(`已切换当前访问身份为：${rp.label}`);
                }}
              >
                {rp.label}
              </button>
            ))}
          </div>

          {health && (
            <span className="telemetry-chip accent mono" title={`LLM: ${health.llm_active}`}>
              {health.vector_backend} · {health.llm_active.split('/')[0]}
            </span>
          )}
        </div>
      </header>

      {/* Main Content */}
      <main className="main-viewport">
        {tab === 'chat' && (
          <ChatStudio
            activeKb={activeKb}
            userRoles={activeRolePreset.roles}
            onNotify={notify}
          />
        )}
        {tab === 'kb' && (
          <KnowledgeBaseView
            kbs={kbs}
            activeKb={activeKb}
            onSelectKb={setActiveKbId}
            onRefreshKbs={refreshAll}
            onNotify={notify}
          />
        )}
        {tab === 'eval' && <EvaluationLab activeKb={activeKb} onNotify={notify} />}
        {tab === 'settings' && (
          <SettingsView onConfigChanged={refreshAll} onNotify={notify} />
        )}
      </main>

      {toast && <div className="toast-banner">{toast}</div>}
    </div>
  );
}
