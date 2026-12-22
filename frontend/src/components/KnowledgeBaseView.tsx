import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type {
  DocumentItem,
  DocumentVersionSummary,
  IngestionJob,
  KnowledgeBase,
  ParentChunkView,
} from '../types';
import { HistoryIcon, LayersIcon, PlusIcon, ShieldIcon, TrashIcon, UploadIcon } from './Icons';

interface KnowledgeBaseViewProps {
  kbs: KnowledgeBase[];
  activeKb: KnowledgeBase | null;
  onSelectKb: (kbId: string) => void;
  onRefreshKbs: () => Promise<void>;
  onNotify: (msg: string) => void;
}

const ROLE_OPTIONS = ['public', 'employee', 'engineering', 'hr', 'admin'];

export const KnowledgeBaseView: React.FC<KnowledgeBaseViewProps> = ({
  kbs,
  activeKb,
  onSelectKb,
  onRefreshKbs,
  onNotify,
}) => {
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [jobs, setJobs] = useState<IngestionJob[]>([]);
  const [dragging, setDragging] = useState(false);
  const [ingesting, setIngesting] = useState(false);

  // Text / Shadow Version form
  const [pasteTitle, setPasteTitle] = useState('');
  const [pasteContent, setPasteContent] = useState('');
  const [pasteRoles, setPasteRoles] = useState<string[]>(['public', 'employee']);
  const [targetDocId, setTargetDocId] = useState<string>('');
  const [chunkStrategy, setChunkStrategy] = useState<'parent_child' | 'fixed'>('parent_child');

  // Create KB modal
  const [showCreateKb, setShowCreateKb] = useState(false);
  const [newKbName, setNewKbName] = useState('');
  const [newKbDesc, setNewKbDesc] = useState('');
  const [newKbGlossary, setNewKbGlossary] = useState('RAG, 混合检索, 影子索引');

  // Chunk Inspector modal
  const [inspectDoc, setInspectDoc] = useState<DocumentItem | null>(null);
  const [chunks, setChunks] = useState<ParentChunkView[]>([]);
  const [chunkTextMode, setChunkTextMode] = useState<'raw' | 'contextual'>('contextual');

  // Version History / Rollback modal
  const [versionDoc, setVersionDoc] = useState<DocumentItem | null>(null);
  const [versions, setVersions] = useState<DocumentVersionSummary[]>([]);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadKbData = async (kbId: string) => {
    try {
      const [d, j] = await Promise.all([api.listDocs(kbId), api.listJobs(kbId)]);
      setDocs(d);
      setJobs(j);
    } catch (err) {
      onNotify(`加载文档失败：${(err as Error).message}`);
    }
  };

  useEffect(() => {
    if (activeKb) {
      loadKbData(activeKb.kb_id);
    }
  }, [activeKb?.kb_id]);

  // Poll pending async jobs (in persistent local/Docker mode)
  useEffect(() => {
    const running = jobs.some((j) =>
      ['PENDING', 'PARSING', 'CHUNKING', 'EMBEDDING', 'INDEXING'].includes(j.status),
    );
    if (!running || !activeKb) return;
    const timer = window.setInterval(() => {
      loadKbData(activeKb.kb_id);
      onRefreshKbs();
    }, 800);
    return () => window.clearInterval(timer);
  }, [jobs, activeKb?.kb_id]);

  const handleFileUpload = async (file: File) => {
    if (!activeKb) return;
    setIngesting(true);
    try {
      const job = await api.uploadDoc(activeKb.kb_id, file, {
        title: file.name,
        acl_roles: pasteRoles,
        doc_id: targetDocId || undefined,
        chunking_strategy: chunkStrategy,
      });
      await loadKbData(activeKb.kb_id);
      await onRefreshKbs();
      onNotify(
        job.deduplicated
          ? `SHA-256 哈希命中，已自动去重跳过《${file.name}》`
          : `已提交摄取任务 ${job.job_id}（v${job.version} · 状态 ${job.status}）`,
      );
    } catch (err) {
      onNotify(`上传失败：${(err as Error).message}`);
    } finally {
      setIngesting(false);
    }
  };

  const handleTextIngest = async () => {
    if (!activeKb || !pasteTitle.trim() || !pasteContent.trim()) return;
    setIngesting(true);
    try {
      const job = await api.ingestText(activeKb.kb_id, {
        title: pasteTitle.trim(),
        content: pasteContent,
        file_ext: '.md',
        acl_roles: pasteRoles,
        doc_id: targetDocId || null,
        chunking_strategy: chunkStrategy,
      });
      setPasteTitle('');
      setPasteContent('');
      setTargetDocId('');
      await loadKbData(activeKb.kb_id);
      await onRefreshKbs();
      onNotify(
        job.deduplicated
          ? '内容 SHA-256 与现有版本完全一致，已去重跳过。'
          : `影子版本 v${job.version} 已完成原子切换（KB Epoch 已递增，旧语义缓存已失效）`,
      );
    } catch (err) {
      onNotify(`入库失败：${(err as Error).message}`);
    } finally {
      setIngesting(false);
    }
  };

  const openChunkInspector = async (doc: DocumentItem) => {
    setInspectDoc(doc);
    setChunks([]);
    try {
      const data = await api.inspectChunks(doc.doc_id);
      setChunks(data);
    } catch (err) {
      onNotify(`加载分块失败：${(err as Error).message}`);
    }
  };

  const openVersions = async (doc: DocumentItem) => {
    setVersionDoc(doc);
    setVersions([]);
    try {
      const v = await api.listVersions(doc.doc_id);
      setVersions(v);
    } catch (err) {
      onNotify(`加载版本历史失败：${(err as Error).message}`);
    }
  };

  const handleRollback = async (docId: string, version: number) => {
    try {
      await api.rollbackVersion(docId, version);
      if (activeKb) {
        await loadKbData(activeKb.kb_id);
        await onRefreshKbs();
      }
      const v = await api.listVersions(docId);
      setVersions(v);
      onNotify(`已原子回滚至 v${version}，知识库 index_epoch 已递增。`);
    } catch (err) {
      onNotify(`回滚失败：${(err as Error).message}`);
    }
  };

  const toggleRoleInPaste = (role: string) => {
    setPasteRoles((prev) =>
      prev.includes(role)
        ? prev.length > 1
          ? prev.filter((r) => r !== role)
          : prev
        : [...prev, role],
    );
  };

  const handleToggleDocRole = async (doc: DocumentItem, role: string) => {
    const next = doc.acl_roles.includes(role)
      ? doc.acl_roles.length > 1
        ? doc.acl_roles.filter((r) => r !== role)
        : doc.acl_roles
      : [...doc.acl_roles, role];
    try {
      await api.updateDocAcl(doc.doc_id, next);
      if (activeKb) {
        await loadKbData(activeKb.kb_id);
        await onRefreshKbs();
      }
      onNotify(`已更新《${doc.title}》权限角色，并递增 Epoch 清除旧权限缓存。`);
    } catch (err) {
      onNotify(`更新权限失败：${(err as Error).message}`);
    }
  };

  const handleCreateKb = async () => {
    if (!newKbName.trim()) return;
    try {
      const created = await api.createKb({
        name: newKbName.trim(),
        description: newKbDesc.trim(),
        default_acl_roles: ['public'],
        custom_glossary: newKbGlossary
          .split(/[,，\n]/)
          .map((s) => s.trim())
          .filter(Boolean),
      });
      await onRefreshKbs();
      onSelectKb(created.kb_id);
      setShowCreateKb(false);
      setNewKbName('');
      setNewKbDesc('');
      onNotify(`已创建知识库「${created.name}」`);
    } catch (err) {
      onNotify(`创建失败：${(err as Error).message}`);
    }
  };

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h2>知识库与摄取流水线</h2>
            <p>
              支持 PDF / DOCX / Markdown / TXT 版面解析、父子分块、SHA-256 去重、影子版本原子切换与文档级 RBAC 权限控制。
            </p>
          </div>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            {activeKb && (
              <span className="telemetry-chip accent mono">
                Epoch #{activeKb.index_epoch} · {activeKb.parent_chunk_count} Parent /{' '}
                {activeKb.child_chunk_count} Child
              </span>
            )}
            <button
              id="btn-create-kb"
              type="button"
              className="btn btn-primary"
              onClick={() => setShowCreateKb(true)}
            >
              <PlusIcon size={14} /> 新建知识库
            </button>
          </div>
        </div>

        {/* Dual Ingestion Deck */}
        <div className="grid-2">
          <div className="surface-card" style={{ padding: 18 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
              <span className="section-heading">文档上传（自动版面感知解析）</span>
              <select
                className="select-compact"
                value={chunkStrategy}
                onChange={(e) => setChunkStrategy(e.target.value as 'parent_child' | 'fixed')}
              >
                <option value="parent_child">父子分块 (Small-to-Big)</option>
                <option value="fixed">固定窗口分块 (Baseline)</option>
              </select>
            </div>

            <div
              className={`dropzone ${dragging ? 'dragging' : ''}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                const f = e.dataTransfer.files?.[0];
                if (f) handleFileUpload(f);
              }}
              onClick={() => fileInputRef.current?.click()}
            >
              <UploadIcon size={24} />
              <div style={{ fontWeight: 600, marginTop: 8 }}>
                拖拽或点击选择 PDF / DOCX / MD / TXT 文档
              </div>
              <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 4 }}>
                支持跨页表格续表拼接、表头重复保全、扫描页 OCR 显式告警与 SHA-256 秒级去重
              </div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.docx,.md,.markdown,.txt"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) handleFileUpload(f);
                  e.target.value = '';
                }}
              />
            </div>

            <div style={{ marginTop: 14 }}>
              <label className="field-label">授权查阅角色（写入 RBAC Pre-filter 索引）</label>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {ROLE_OPTIONS.map((r) => (
                  <button
                    key={r}
                    type="button"
                    className={`btn btn-sm ${pasteRoles.includes(r) ? 'btn-primary' : ''}`}
                    onClick={() => toggleRoleInPaste(r)}
                  >
                    {r}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="surface-card" style={{ padding: 18 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
              <span className="section-heading">在线 Markdown 录入 / 影子版本更新</span>
              <select
                className="select-compact"
                value={targetDocId}
                onChange={(e) => {
                  const id = e.target.value;
                  setTargetDocId(id);
                  const found = docs.find((d) => d.doc_id === id);
                  if (found) setPasteTitle(found.title);
                }}
              >
                <option value="">新建文档</option>
                {docs.map((d) => (
                  <option key={d.doc_id} value={d.doc_id}>
                    覆盖更新：{d.title} (当前 v{d.active_version})
                  </option>
                ))}
              </select>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <input
                id="ingest-title"
                className="field-input"
                placeholder="文档标题（如：2026差旅补充条款.md）"
                value={pasteTitle}
                onChange={(e) => setPasteTitle(e.target.value)}
              />
              <textarea
                id="ingest-content"
                className="field-textarea mono"
                rows={4}
                placeholder="# 章节标题&#10;支持粘贴 Markdown 表格与多级标题，更新已有文档将触发 Shadow Version 原子切换..."
                value={pasteContent}
                onChange={(e) => setPasteContent(e.target.value)}
              />
              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <button
                  id="btn-ingest-text"
                  type="button"
                  className="btn btn-primary"
                  disabled={ingesting || !pasteTitle.trim() || !pasteContent.trim()}
                  onClick={handleTextIngest}
                >
                  {ingesting ? '正在解析与建索引...' : targetDocId ? '发布新影子版本并原子切换' : '解析并入库'}
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Documents Inventory */}
        <div className="surface-card">
          <div style={{ padding: '14px 18px', borderBottom: '1px solid var(--border-hairline)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span className="section-heading">文档列表与文档级 RBAC 权限（共 {docs.length} 篇）</span>
            <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
              点击角色标签可实时调整前置过滤权限并自动失效旧缓存
            </span>
          </div>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>文档名称 / SHA-256</th>
                  <th>活跃版本</th>
                  <th>父块 / 子块</th>
                  <th>RBAC 授权角色</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((doc) => (
                  <tr key={doc.doc_id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{doc.title}</div>
                      <div className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                        {doc.doc_id} · sha256:{doc.file_hash.slice(0, 12)}
                      </div>
                      {doc.warnings.length > 0 && (
                        <div style={{ fontSize: 11.5, color: 'var(--amber)', marginTop: 3 }}>
                          ⚠ {doc.warnings[0]}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className="telemetry-chip accent mono">
                        v{doc.active_version} / {doc.latest_version}
                      </span>
                    </td>
                    <td className="mono">
                      {doc.parent_chunk_count} P / {doc.child_chunk_count} C
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                        {ROLE_OPTIONS.map((r) => {
                          const has = doc.acl_roles.includes(r);
                          return (
                            <button
                              key={r}
                              type="button"
                              onClick={() => handleToggleDocRole(doc, r)}
                              style={{
                                border: '1px solid var(--border-hairline)',
                                borderRadius: 4,
                                padding: '2px 7px',
                                fontSize: 11,
                                fontWeight: has ? 600 : 400,
                                background: has
                                  ? r === 'hr' || r === 'admin'
                                    ? 'var(--amber-soft)'
                                    : 'var(--accent-soft)'
                                  : 'transparent',
                                color: has
                                  ? r === 'hr' || r === 'admin'
                                    ? 'var(--amber)'
                                    : 'var(--accent-ink)'
                                  : 'var(--ink-muted)',
                              }}
                              title={`点击${has ? '移除' : '授予'} ${r} 角色访问权限`}
                            >
                              {r}
                            </button>
                          );
                        })}
                      </div>
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => openChunkInspector(doc)}
                        >
                          <LayersIcon size={13} /> 分块透视
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => openVersions(doc)}
                        >
                          <HistoryIcon size={13} /> 版本/回滚
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={async () => {
                            await api.deleteDoc(doc.doc_id);
                            if (activeKb) {
                              await loadKbData(activeKb.kb_id);
                              await onRefreshKbs();
                            }
                            onNotify(`已删除《${doc.title}》并清理向量与 FTS5 索引`);
                          }}
                        >
                          <TrashIcon size={13} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Recent Ingestion Jobs Telemetry */}
        {jobs.length > 0 && (
          <div className="surface-card">
            <div style={{ padding: '14px 18px', borderBottom: '1px solid var(--border-hairline)' }}>
              <span className="section-heading">摄取流水线任务审计（最近 {jobs.length} 次）</span>
            </div>
            <div className="data-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>任务 ID</th>
                    <th>文档 / 版本</th>
                    <th>状态</th>
                    <th>分块产出</th>
                    <th>阶段耗时 (ms)</th>
                  </tr>
                </thead>
                <tbody>
                  {jobs.slice(0, 8).map((j) => (
                    <tr key={j.job_id}>
                      <td className="mono" style={{ fontSize: 12 }}>{j.job_id}</td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {j.doc_id} · v{j.version}
                      </td>
                      <td>
                        <span
                          className={`telemetry-chip ${
                            j.status === 'READY'
                              ? 'accent'
                              : j.status === 'DEDUP_SKIPPED'
                                ? 'blue'
                                : j.status === 'FAILED'
                                  ? 'crimson'
                                  : 'amber'
                          }`}
                        >
                          {j.status} ({j.progress_pct}%)
                        </span>
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {j.parent_chunks} P / {j.child_chunks} C
                      </td>
                      <td className="mono" style={{ fontSize: 11.5, color: 'var(--ink-secondary)' }}>
                        {Object.entries(j.stage_timings_ms)
                          .map(([k, v]) => `${k.replace('_ms', '')}:${v}`)
                          .join(' · ') || (j.deduplicated ? 'SHA-256 去重命中' : j.error_message || '—')}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Parent/Child Chunk Inspector Modal */}
      {inspectDoc && (
        <div className="modal-backdrop" onClick={() => setInspectDoc(null)}>
          <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <strong>父子分块透视 · {inspectDoc.title}</strong>
                <div style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
                  验证双文本分离（raw_text 原文 vs contextual_text 上下文索引头）与表格表头重复保全
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <div className="role-pill-group">
                  <button
                    type="button"
                    className={`role-pill ${chunkTextMode === 'contextual' ? 'active' : ''}`}
                    onClick={() => setChunkTextMode('contextual')}
                  >
                    索引文本 (Contextual)
                  </button>
                  <button
                    type="button"
                    className={`role-pill ${chunkTextMode === 'raw' ? 'active' : ''}`}
                    onClick={() => setChunkTextMode('raw')}
                  >
                    展示原文 (Raw)
                  </button>
                </div>
                <button type="button" className="btn btn-sm" onClick={() => setInspectDoc(null)}>
                  关闭
                </button>
              </div>
            </div>
            <div className="modal-body">
              {chunks.map((p) => (
                <div key={p.parent_id} className="chunk-parent-box">
                  <div className="chunk-parent-head">
                    <div>
                      <strong>Parent #{p.chunk_index + 1}</strong> · {p.section_path} ({p.page_range})
                    </div>
                    <span className="mono" style={{ color: 'var(--ink-muted)' }}>
                      {p.token_count} tokens · {p.children.length} 子块
                    </span>
                  </div>
                  <div className="chunk-children-list">
                    {p.children.map((c) => (
                      <div key={c.child_id} className="chunk-child-box">
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5 }}>
                          <span className="mono" style={{ color: 'var(--accent-ink)', fontWeight: 600 }}>
                            Child #{c.chunk_index + 1} · {c.block_type} · P{c.page_num}
                          </span>
                          <span className="mono" style={{ color: 'var(--ink-muted)' }}>
                            {c.token_count} tokens
                          </span>
                        </div>
                        <pre className="chunk-pre">
                          {chunkTextMode === 'contextual' ? c.contextual_text : c.raw_text}
                        </pre>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Shadow Version History & Atomic Rollback Modal */}
      {versionDoc && (
        <div className="modal-backdrop" onClick={() => setVersionDoc(null)}>
          <div className="modal-panel" style={{ maxWidth: 680 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>影子版本历史与原子回滚 · {versionDoc.title}</strong>
              <button type="button" className="btn btn-sm" onClick={() => setVersionDoc(null)}>
                关闭
              </button>
            </div>
            <div className="modal-body">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>版本</th>
                    <th>状态</th>
                    <th>解析引擎</th>
                    <th>分块数</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {versions.map((v) => (
                    <tr key={v.version}>
                      <td className="mono">
                        v{v.version} {v.is_active && <span className="telemetry-chip accent">当前活跃</span>}
                      </td>
                      <td>{v.status}</td>
                      <td className="mono" style={{ fontSize: 12 }}>{v.parser_engine || '—'}</td>
                      <td className="mono">
                        {v.parent_count} P / {v.child_count} C
                      </td>
                      <td>
                        {!v.is_active && v.status === 'READY' ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() => handleRollback(versionDoc.doc_id, v.version)}
                          >
                            原子回滚至此版本
                          </button>
                        ) : (
                          <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* Create Knowledge Base Modal */}
      {showCreateKb && (
        <div className="modal-backdrop" onClick={() => setShowCreateKb(false)}>
          <div className="modal-panel" style={{ maxWidth: 500 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>新建隔离知识库</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setShowCreateKb(false)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label className="field-label">知识库名称</label>
                <input
                  className="field-input"
                  value={newKbName}
                  onChange={(e) => setNewKbName(e.target.value)}
                  placeholder="例如：研发架构与故障演练库"
                />
              </div>
              <div>
                <label className="field-label">描述</label>
                <input
                  className="field-input"
                  value={newKbDesc}
                  onChange={(e) => setNewKbDesc(e.target.value)}
                  placeholder="简要说明业务范围..."
                />
              </div>
              <div>
                <label className="field-label">自定义领域词典（逗号分隔，防止 FTS5 分词切碎专有名词）</label>
                <input
                  className="field-input"
                  value={newKbGlossary}
                  onChange={(e) => setNewKbGlossary(e.target.value)}
                />
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" className="btn" onClick={() => setShowCreateKb(false)}>
                取消
              </button>
              <button type="button" className="btn btn-primary" onClick={handleCreateKb}>
                <ShieldIcon size={14} /> 创建知识库
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
