import React, { useEffect, useRef, useState } from 'react';
import { api, streamChat } from '../api/client';
import type {
  ChatMessage,
  CitationItem,
  KnowledgeBase,
  RetrievalStrategyConfig,
  RetrievalTrace,
  SessionSummary,
} from '../types';
import {
  ActivityIcon,
  AlertIcon,
  LayersIcon,
  PlusIcon,
  SendIcon,
  ThumbDownIcon,
  ThumbUpIcon,
  TrashIcon,
} from './Icons';

interface ChatStudioProps {
  activeKb: KnowledgeBase | null;
  userRoles: string[];
  onNotify: (msg: string) => void;
}

const DEFAULT_STRATEGY: RetrievalStrategyConfig = {
  use_dense: true,
  use_sparse: true,
  use_rerank: true,
  use_parent_child: true,
  use_query_rewrite: true,
  use_semantic_cache: true,
  top_k: 5,
  min_score: 0.25,
  simulate_rerank_failure: false,
};

const SHOWCASE_PROMPTS = [
  {
    tag: '精确错误码 · BM25 + RRF',
    tone: 'teal',
    q: '线上接口返回错误码 ERR-5032 是什么原因，系统会执行什么降级策略？',
  },
  {
    tag: '表格数值 · 父子上下文',
    tone: 'teal',
    q: '一线城市出差的住宿费上限和每日餐饮补贴分别是多少？广交会涨价能上浮吗？',
  },
  {
    tag: '跨段多跳对比',
    tone: 'teal',
    q: '对比 SLA-P0 和 SLA-P1 故障的首次响应时间与目标恢复时间有什么区别？',
  },
  {
    tag: 'RBAC 权限隔离测试',
    tone: 'amber',
    q: 'S 级绩效和 A 级绩效员工的年终奖发放系数分别是几个月月薪？',
  },
  {
    tag: '低置信度拒答防幻觉',
    tone: 'amber',
    q: '星云科技深圳总部食堂每周三午餐提供哪些川菜菜品？',
  },
  {
    tag: '架构参数检索',
    tone: 'teal',
    q: 'VerityRAG 的父子分块 token 上限、重叠窗口以及语义缓存失效机制是怎么设计的？',
  },
];

function renderInlineMarkdown(
  text: string,
  citations: CitationItem[],
  activeCiteIndex: number | null,
  onSelectCite: (idx: number) => void,
): React.ReactNode[] {
  // Tokenize bold (**...**), inline code (`...`), and clickable citations ([1])
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[\d{1,2}\])/g;
  const parts = text.split(pattern);
  return parts.map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**')) {
      return <strong key={i}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return (
        <code
          key={i}
          className="mono"
          style={{
            background: '#f1efe9',
            padding: '1px 5px',
            borderRadius: 4,
            fontSize: '0.9em',
          }}
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    const citeMatch = part.match(/^\[(\d{1,2})\]$/);
    if (citeMatch) {
      const idx = Number(citeMatch[1]);
      const exists = citations.some((c) => c.index === idx);
      if (exists) {
        return (
          <button
            key={i}
            type="button"
            className={`cite-badge ${activeCiteIndex === idx ? 'active' : ''}`}
            title={`查看来源 [${idx}]`}
            onClick={() => onSelectCite(idx)}
          >
            {idx}
          </button>
        );
      }
    }
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}

function FormattedAnswer({
  text,
  citations,
  activeCiteIndex,
  onSelectCite,
}: {
  text: string;
  citations: CitationItem[];
  activeCiteIndex: number | null;
  onSelectCite: (idx: number) => void;
}) {
  const blocks = text.split(/\n{2,}/);
  return (
    <div className="answer-prose">
      {blocks.map((block, bIdx) => {
        const lines = block.split('\n').filter((l) => l.trim().length > 0);
        if (!lines.length) return null;

        if (lines.every((l) => l.trim().startsWith('> '))) {
          return (
            <blockquote key={bIdx}>
              {lines.map((l, i) => (
                <div key={i}>
                  {renderInlineMarkdown(l.replace(/^>\s?/, ''), citations, activeCiteIndex, onSelectCite)}
                </div>
              ))}
            </blockquote>
          );
        }

        if (lines.every((l) => /^[-*+]\s+/.test(l.trim()))) {
          return (
            <ul key={bIdx}>
              {lines.map((l, i) => (
                <li key={i}>
                  {renderInlineMarkdown(
                    l.trim().replace(/^[-*+]\s+/, ''),
                    citations,
                    activeCiteIndex,
                    onSelectCite,
                  )}
                </li>
              ))}
            </ul>
          );
        }

        return (
          <p key={bIdx}>
            {lines.map((l, i) => (
              <React.Fragment key={i}>
                {i > 0 && <br />}
                {renderInlineMarkdown(l, citations, activeCiteIndex, onSelectCite)}
              </React.Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}

export const ChatStudio: React.FC<ChatStudioProps> = ({ activeKb, userRoles, onNotify }) => {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [liveStages, setLiveStages] = useState<Array<Record<string, unknown>>>([]);
  const [strategy, setStrategy] = useState<RetrievalStrategyConfig>(DEFAULT_STRATEGY);

  const [inspectorTab, setInspectorTab] = useState<'evidence' | 'trace'>('evidence');
  const [activeTrace, setActiveTrace] = useState<RetrievalTrace | null>(null);
  const [activeCitations, setActiveCitations] = useState<CitationItem[]>([]);
  const [highlightedCite, setHighlightedCite] = useState<number | null>(null);
  const [expandedParents, setExpandedParents] = useState<Record<string, boolean>>({});

  // Badcase feedback modal state
  const [feedbackTargetTrace, setFeedbackTargetTrace] = useState<string | null>(null);
  const [fbReason, setFbReason] = useState('missed_retrieval');
  const [fbComment, setFbComment] = useState('');
  const [fbExpected, setFbExpected] = useState('');
  const [fbPromote, setFbPromote] = useState(true);

  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!activeKb) return;
    setActiveSessionId(null);
    setMessages([]);
    setActiveTrace(null);
    setActiveCitations([]);
    api
      .listSessions(activeKb.kb_id)
      .then(setSessions)
      .catch(() => setSessions([]));
  }, [activeKb?.kb_id]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages, liveStages]);

  const loadSession = async (sessionId: string) => {
    setActiveSessionId(sessionId);
    try {
      const msgs = await api.getMessages(sessionId);
      setMessages(msgs);
      const lastAssistant = [...msgs].reverse().find((m) => m.role === 'assistant' && m.trace_id);
      if (lastAssistant?.trace_id) {
        const tr = await api.getTrace(lastAssistant.trace_id);
        setActiveTrace(tr);
        setActiveCitations(lastAssistant.citations || tr.citations || []);
      } else {
        setActiveTrace(null);
        setActiveCitations([]);
      }
    } catch (err) {
      onNotify(`加载会话失败：${(err as Error).message}`);
    }
  };

  const inspectMessageTrace = async (msg: ChatMessage, citeIdx?: number) => {
    setActiveCitations(msg.citations || []);
    if (citeIdx !== undefined) {
      setHighlightedCite(citeIdx);
      setInspectorTab('evidence');
    } else {
      setInspectorTab('trace');
    }
    if (msg.trace) {
      setActiveTrace(msg.trace);
      return;
    }
    if (msg.trace_id) {
      try {
        const tr = await api.getTrace(msg.trace_id);
        setActiveTrace(tr);
      } catch {
        // ignore
      }
    }
  };

  const sendQuery = async (overrideQuery?: string) => {
    if (!activeKb || streaming) return;
    const q = (overrideQuery ?? input).trim();
    if (!q) return;

    setInput('');
    setStreaming(true);
    setLiveStages([]);
    setHighlightedCite(null);

    const tempUserId = `u_${Date.now()}`;
    const tempAssistantId = `a_${Date.now()}`;
    const nowIso = new Date().toISOString();

    setMessages((prev) => [
      ...prev,
      { message_id: tempUserId, role: 'user', content: q, citations: [], created_at: nowIso },
      { message_id: tempAssistantId, role: 'assistant', content: '', citations: [], created_at: nowIso },
    ]);

    let resolvedSessionId = activeSessionId;
    let streamedText = '';

    await streamChat(
      {
        kb_id: activeKb.kb_id,
        session_id: activeSessionId,
        query: q,
        user_roles: userRoles,
        strategy,
      },
      {
        onSession: (meta) => {
          resolvedSessionId = meta.session_id;
          setActiveSessionId(meta.session_id);
        },
        onStage: (stage) => {
          setLiveStages((prev) => [...prev, stage]);
        },
        onToken: (delta) => {
          streamedText += delta;
          setMessages((prev) =>
            prev.map((m) => (m.message_id === tempAssistantId ? { ...m, content: streamedText } : m)),
          );
        },
        onFinal: (data) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.message_id === tempAssistantId
                ? {
                    ...m,
                    content: data.rendered_text,
                    citations: data.citations,
                    trace_id: data.trace.trace_id,
                    trace: data.trace,
                  }
                : m,
            ),
          );
          setActiveTrace(data.trace);
          setActiveCitations(data.citations);
          if (data.citations.length > 0) {
            setInspectorTab('evidence');
          } else {
            setInspectorTab('trace');
          }
        },
        onError: (errMsg) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.message_id === tempAssistantId ? { ...m, content: `请求异常：${errMsg}` } : m,
            ),
          );
          onNotify(errMsg);
        },
      },
    );

    setStreaming(false);
    if (resolvedSessionId && activeKb) {
      api
        .listSessions(activeKb.kb_id)
        .then(setSessions)
        .catch(() => {});
    }
  };

  const handleThumbUp = async (traceId: string) => {
    try {
      await api.submitFeedback({
        trace_id: traceId,
        rating: 'up',
        reason_tag: 'none',
        comment: '',
        promote_to_eval: false,
        expected_answer: '',
      });
      onNotify('已记录正向反馈 👍');
    } catch (err) {
      onNotify(`反馈提交失败：${(err as Error).message}`);
    }
  };

  const handleSubmitBadcase = async () => {
    if (!feedbackTargetTrace) return;
    try {
      const res = await api.submitFeedback({
        trace_id: feedbackTargetTrace,
        rating: 'down',
        reason_tag: fbReason,
        comment: fbComment,
        promote_to_eval: fbPromote,
        expected_answer: fbExpected,
      });
      setFeedbackTargetTrace(null);
      setFbComment('');
      setFbExpected('');
      onNotify(
        res.promoted_case_id
          ? `Badcase 已入库并回流评测集（${res.promoted_case_id}），可在「评测实验室」复测！`
          : '已记录负向反馈',
      );
    } catch (err) {
      onNotify(`提交失败：${(err as Error).message}`);
    }
  };

  const maxStageMs = activeTrace
    ? Math.max(1, ...Object.values(activeTrace.stage_timings_ms || {}))
    : 1;

  return (
    <div className="chat-workbench">
      {/* Left Sidebar: Sessions & Strategy Controls */}
      <aside className="chat-sidebar">
        <div className="sidebar-section">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <span className="section-heading">历史会话</span>
            <button
              id="btn-new-session"
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => {
                setActiveSessionId(null);
                setMessages([]);
                setLiveStages([]);
                setActiveTrace(null);
                setActiveCitations([]);
              }}
            >
              <PlusIcon size={13} /> 新对话
            </button>
          </div>
          <div style={{ maxHeight: 190, overflowY: 'auto' }}>
            {sessions.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ink-muted)', padding: '6px 2px' }}>
                暂无会话记录，点击右侧示例直接开始测试。
              </div>
            ) : (
              sessions.map((s) => (
                <div
                  key={s.session_id}
                  className={`session-item ${activeSessionId === s.session_id ? 'active' : ''}`}
                  onClick={() => loadSession(s.session_id)}
                >
                  <span className="session-title">{s.title}</span>
                  <button
                    type="button"
                    className="btn-ghost"
                    style={{ border: 'none', padding: 3, color: 'var(--ink-muted)' }}
                    title="删除会话"
                    onClick={(e) => {
                      e.stopPropagation();
                      api.deleteSession(s.session_id).then(() => {
                        setSessions((prev) => prev.filter((item) => item.session_id !== s.session_id));
                        if (activeSessionId === s.session_id) {
                          setActiveSessionId(null);
                          setMessages([]);
                        }
                      });
                    }}
                  >
                    <TrashIcon size={13} />
                  </button>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="sidebar-scroll">
          <span className="section-heading">检索策略实时开关</span>
          <div className="strategy-grid">
            <label className="toggle-row">
              <span>Dense 向量召回</span>
              <input
                type="checkbox"
                checked={strategy.use_dense}
                onChange={(e) => setStrategy({ ...strategy, use_dense: e.target.checked })}
              />
            </label>
            <label className="toggle-row">
              <span>SQLite FTS5 BM25</span>
              <input
                type="checkbox"
                checked={strategy.use_sparse}
                onChange={(e) => setStrategy({ ...strategy, use_sparse: e.target.checked })}
              />
            </label>
            <label className="toggle-row">
              <span>Cross-Encoder 精排</span>
              <input
                type="checkbox"
                checked={strategy.use_rerank}
                onChange={(e) => setStrategy({ ...strategy, use_rerank: e.target.checked })}
              />
            </label>
            <label className="toggle-row">
              <span>父子分块 (Small-to-Big)</span>
              <input
                type="checkbox"
                checked={strategy.use_parent_child}
                onChange={(e) => setStrategy({ ...strategy, use_parent_child: e.target.checked })}
              />
            </label>
            <label className="toggle-row">
              <span>多轮指代消解 & 拆解</span>
              <input
                type="checkbox"
                checked={strategy.use_query_rewrite}
                onChange={(e) => setStrategy({ ...strategy, use_query_rewrite: e.target.checked })}
              />
            </label>
            <label className="toggle-row">
              <span>Epoch 语义缓存</span>
              <input
                type="checkbox"
                checked={strategy.use_semantic_cache}
                onChange={(e) => setStrategy({ ...strategy, use_semantic_cache: e.target.checked })}
              />
            </label>
            <div style={{ borderTop: '1px solid var(--border-hairline)', margin: '4px 0' }} />
            <label className="toggle-row" title="模拟精排 API 超时，验证自动熔断回退至 RRF">
              <span style={{ color: strategy.simulate_rerank_failure ? 'var(--amber)' : undefined }}>
                模拟精排超时（熔断演练）
              </span>
              <input
                type="checkbox"
                checked={strategy.simulate_rerank_failure}
                onChange={(e) =>
                  setStrategy({ ...strategy, simulate_rerank_failure: e.target.checked })
                }
              />
            </label>
          </div>

          <div style={{ marginTop: 16 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: 'var(--ink-secondary)' }}>
              <span>相关性拒答阈值</span>
              <span className="mono">{strategy.min_score.toFixed(2)}</span>
            </div>
            <input
              type="range"
              min={0.05}
              max={0.6}
              step={0.05}
              value={strategy.min_score}
              onChange={(e) => setStrategy({ ...strategy, min_score: Number(e.target.value) })}
              style={{ width: '100%', accentColor: 'var(--accent)', marginTop: 4 }}
            />
          </div>
        </div>
      </aside>

      {/* Center Conversation Canvas */}
      <section className="chat-center">
        <div className="chat-scroll" ref={scrollRef}>
          {messages.length === 0 ? (
            <div className="empty-stage">
              <h2>循证式企业知识库问答</h2>
              <p>
                所有回答均经过 <strong>RBAC 前置过滤 → Dense + FTS5 BM25 → 动态 RRF → 精排漏斗 → 父块扩展 → 后置引用校验</strong>。
                尝试点击下方典型场景，或切换顶部角色权限验证机密文档隔离：
              </p>
              <div className="prompt-cards">
                {SHOWCASE_PROMPTS.map((item, idx) => (
                  <button
                    key={idx}
                    type="button"
                    className="prompt-card"
                    onClick={() => sendQuery(item.q)}
                  >
                    <span className={`prompt-card-tag ${item.tone === 'amber' ? 'amber' : ''}`}>
                      {item.tag}
                    </span>
                    <span className="prompt-card-q">{item.q}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg, idx) => {
              const isLast = idx === messages.length - 1;
              if (msg.role === 'user') {
                return (
                  <div key={msg.message_id} className="msg-row user">
                    <div className="msg-bubble-user">{msg.content}</div>
                  </div>
                );
              }
              return (
                <div key={msg.message_id} className="msg-row assistant">
                  <div className="msg-card-assistant">
                    {isLast && streaming && liveStages.length > 0 && (
                      <div className="stage-ribbon">
                        {liveStages.map((st, sIdx) => {
                          const step = String(st.step || '');
                          if (step === 'rewrite') {
                            return (
                              <span key={sIdx} className="stage-step">
                                改写: {String(st.intent)} {st.rewritten ? '✓' : ''} ({String(st.ms)}ms)
                              </span>
                            );
                          }
                          if (step === 'cache') {
                            return (
                              <span key={sIdx} className="stage-step hit">
                                Epoch 语义缓存命中 (sim={String(st.similarity)})
                              </span>
                            );
                          }
                          if (step === 'retrieval') {
                            return (
                              <span key={sIdx} className="stage-step">
                                召回 Dense:{String(st.dense_hits)} / BM25:{String(st.sparse_hits)} ({String(st.ms)}ms)
                              </span>
                            );
                          }
                          if (step === 'rerank') {
                            return (
                              <span key={sIdx} className={`stage-step ${st.degraded ? 'warn' : ''}`}>
                                {st.degraded ? '精排超时·已降级 RRF' : `精排保留 ${String(st.kept)} 段`} ({String(st.ms)}ms)
                              </span>
                            );
                          }
                          return null;
                        })}
                      </div>
                    )}

                    {msg.content ? (
                      <FormattedAnswer
                        text={msg.content}
                        citations={msg.citations}
                        activeCiteIndex={
                          activeTrace?.trace_id === msg.trace_id ? highlightedCite : null
                        }
                        onSelectCite={(cIdx) => inspectMessageTrace(msg, cIdx)}
                      />
                    ) : (
                      <span style={{ color: 'var(--ink-muted)', fontSize: 13 }}>正在检索与生成...</span>
                    )}

                    {msg.trace_id && (
                      <div className="msg-footer">
                        <div className="msg-footer-left">
                          {msg.trace?.cache_hit && (
                            <span className="telemetry-chip accent">Epoch 语义缓存命中</span>
                          )}
                          {msg.trace?.rerank_degraded && (
                            <span className="telemetry-chip amber">
                              <AlertIcon size={12} /> 精排熔断降级至 RRF
                            </span>
                          )}
                          {msg.trace?.refused && (
                            <span className="telemetry-chip crimson">低置信度 / 权限拒答</span>
                          )}
                          {msg.trace && (
                            <span className="mono" style={{ fontSize: 11.5 }}>
                              TTFT {msg.trace.ttft_ms}ms · Total {msg.trace.total_ms}ms · Epoch #{msg.trace.kb_index_epoch}
                            </span>
                          )}
                        </div>
                        <div className="msg-footer-right">
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => inspectMessageTrace(msg)}
                          >
                            <ActivityIcon size={13} /> 检索透视
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            title="回答准确"
                            onClick={() => handleThumbUp(msg.trace_id!)}
                          >
                            <ThumbUpIcon size={13} />
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            title="反馈 Badcase 并回流评测集"
                            onClick={() => setFeedbackTargetTrace(msg.trace_id!)}
                          >
                            <ThumbDownIcon size={13} />
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div className="chat-composer-wrap">
          <div className="chat-composer">
            <textarea
              id="chat-input"
              rows={1}
              value={input}
              placeholder={
                activeKb
                  ? `向「${activeKb.name}」提问（支持多轮指代追问，如「那它触发熔断后怎么降级？」）...`
                  : '请先选择知识库'
              }
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  sendQuery();
                }
              }}
            />
            <button
              id="btn-send-chat"
              type="button"
              className="btn btn-primary"
              disabled={streaming || !input.trim() || !activeKb}
              onClick={() => sendQuery()}
            >
              <SendIcon size={14} /> 发送
            </button>
          </div>
        </div>
      </section>

      {/* Right White-Box Inspector Drawer */}
      <aside className="inspector-pane">
        <div className="inspector-tabs">
          <button
            type="button"
            className={`tab-btn ${inspectorTab === 'evidence' ? 'active' : ''}`}
            onClick={() => setInspectorTab('evidence')}
          >
            <LayersIcon size={14} /> 原文溯源 ({activeCitations.length})
          </button>
          <button
            type="button"
            className={`tab-btn ${inspectorTab === 'trace' ? 'active' : ''}`}
            onClick={() => setInspectorTab('trace')}
          >
            <ActivityIcon size={14} /> 白盒 Trace
          </button>
        </div>

        <div className="inspector-body">
          {inspectorTab === 'evidence' ? (
            activeCitations.length === 0 ? (
              <div style={{ color: 'var(--ink-muted)', fontSize: 13, padding: '18px 4px' }}>
                发送提问后，此处将展示回答中每个 `[1]`、`[2]` 角标对应的权威文档片段、章节路径、命中子块及展开后的完整父块上下文。
              </div>
            ) : (
              activeCitations.map((c) => {
                const isExpanded = !!expandedParents[c.parent_id];
                return (
                  <div
                    key={`${c.index}_${c.parent_id}`}
                    className={`evidence-card ${highlightedCite === c.index ? 'highlighted' : ''}`}
                    onClick={() => setHighlightedCite(c.index)}
                  >
                    <div className="evidence-header">
                      <div>
                        <span className="cite-badge active" style={{ marginRight: 6 }}>
                          {c.index}
                        </span>
                        <span className="evidence-title">{c.doc_title}</span>
                      </div>
                      <span className="telemetry-chip accent mono">{c.score.toFixed(3)}</span>
                    </div>
                    <div className="evidence-section">
                      章节：{c.section_path} · 页码 {c.page_range}
                    </div>
                    <div className="evidence-excerpt">
                      {isExpanded ? c.full_parent_text : c.quote_text}
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 8 }}>
                      <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                        Parent: {c.parent_id}
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          setExpandedParents((prev) => ({
                            ...prev,
                            [c.parent_id]: !prev[c.parent_id],
                          }));
                        }}
                      >
                        {isExpanded ? '收起至命中子块' : '展开完整父块上下文 (Small-to-Big)'}
                      </button>
                    </div>
                  </div>
                );
              })
            )
          ) : !activeTrace ? (
            <div style={{ color: 'var(--ink-muted)', fontSize: 13, padding: '18px 4px' }}>
              暂无 Trace 数据。点击任意助手回答底部的「检索透视」即可查看全链路检索分数与排名跃迁。
            </div>
          ) : (
            <>
              <div className="trace-block">
                <div className="section-heading" style={{ marginBottom: 8 }}>
                  查询理解与权限上下文
                </div>
                <div className="trace-kv">
                  <span className="trace-k">Trace ID</span>
                  <span className="mono">{activeTrace.trace_id}</span>
                  <span className="trace-k">路由意图</span>
                  <span className="mono">{activeTrace.intent}</span>
                  <span className="trace-k">原始问句</span>
                  <span>{activeTrace.original_query}</span>
                  <span className="trace-k">改写独立问句</span>
                  <span style={{ color: 'var(--accent-ink)', fontWeight: 500 }}>
                    {activeTrace.standalone_query}
                  </span>
                  {activeTrace.sub_queries.length > 1 && (
                    <>
                      <span className="trace-k">多跳子查询</span>
                      <span>{activeTrace.sub_queries.join('  |  ')}</span>
                    </>
                  )}
                  <span className="trace-k">RBAC 角色</span>
                  <span className="mono">[{activeTrace.user_roles.join(', ')}]</span>
                  <span className="trace-k">动态 RRF 权重</span>
                  <span className="mono">
                    Dense {activeTrace.dynamic_weights.dense ?? 0} / BM25{' '}
                    {activeTrace.dynamic_weights.sparse ?? 0}
                  </span>
                  <span className="trace-k">上下文预算</span>
                  <span className="mono">
                    {activeTrace.context_tokens} tokens · Epoch #{activeTrace.kb_index_epoch}
                  </span>
                </div>
                {activeTrace.dropped_invalid_citations.length > 0 && (
                  <div className="telemetry-chip amber" style={{ marginTop: 8 }}>
                    引用校验器已拦截幻觉角标：{activeTrace.dropped_invalid_citations.join(', ')}
                  </div>
                )}
              </div>

              <div className="trace-block">
                <div className="section-heading" style={{ marginBottom: 4 }}>
                  各阶段耗时瀑布（总耗时 {activeTrace.total_ms}ms）
                </div>
                {Object.entries(activeTrace.stage_timings_ms || {}).map(([stage, ms]) => {
                  const stageNames: Record<string, string> = {
                    query_understanding_ms: '查询改写/路由',
                    query_embed_ms: 'Query 向量化',
                    cache_lookup_ms: 'Epoch 缓存查询',
                    hybrid_recall_ms: '混合双路召回',
                    rerank_ms: 'Cross-Encoder 精排',
                    parent_aggregate_ms: '父块归并预算',
                    generation_ms: '循证流式生成',
                  };
                  return (
                    <div key={stage} className="waterfall-row">
                      <span style={{ color: 'var(--ink-secondary)', fontSize: 11.5, whiteSpace: 'nowrap' }}>
                        {stageNames[stage] || stage.replace('_ms', '')}
                      </span>
                      <div className="waterfall-bar-bg">
                        <div
                          className="waterfall-bar-fill"
                          style={{ width: `${Math.max(4, Math.min(100, (ms / maxStageMs) * 100))}%` }}
                        />
                      </div>
                      <span className="mono" style={{ textAlign: 'right', fontSize: 11 }}>
                        {ms.toFixed(1)}ms
                      </span>
                    </div>
                  );
                })}
              </div>

              <div className="trace-block" style={{ padding: 0, overflow: 'hidden' }}>
                <div style={{ padding: '10px 12px', borderBottom: '1px solid var(--border-hairline)' }}>
                  <span className="section-heading">候选分数与精排跃迁（Top {activeTrace.candidates.length}）</span>
                </div>
                <div style={{ overflowX: 'auto' }}>
                  <table className="candidate-table">
                    <thead>
                      <tr>
                        <th>文档 / 片段</th>
                        <th>Dense</th>
                        <th>BM25</th>
                        <th>RRF</th>
                        <th>精排</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeTrace.candidates.map((c) => {
                        const jump =
                          c.rrf_rank && c.rerank_rank ? c.rrf_rank - c.rerank_rank : 0;
                        return (
                          <tr
                            key={c.child_id}
                            style={{ background: c.selected ? '#f2fbf9' : undefined }}
                          >
                            <td style={{ maxWidth: 155 }}>
                              <div style={{ fontWeight: 600, fontSize: 11.5 }}>{c.doc_title.replace('.md', '')}</div>
                              <div style={{ color: 'var(--ink-muted)', fontSize: 10.5 }}>
                                {c.snippet.slice(0, 46)}…
                              </div>
                            </td>
                            <td className="mono">
                              {c.dense_rank ? `#${c.dense_rank}` : '—'}
                              <div style={{ color: 'var(--ink-muted)', fontSize: 10 }}>
                                {c.dense_score?.toFixed(2) ?? ''}
                              </div>
                            </td>
                            <td className="mono">
                              {c.sparse_rank ? `#${c.sparse_rank}` : '—'}
                              <div style={{ color: 'var(--ink-muted)', fontSize: 10 }}>
                                {c.sparse_score?.toFixed(2) ?? ''}
                              </div>
                            </td>
                            <td className="mono">
                              {c.rrf_rank ? `#${c.rrf_rank}` : '—'}
                            </td>
                            <td className="mono">
                              {c.rerank_rank ? (
                                <>
                                  #{c.rerank_rank}{' '}
                                  {jump > 0 && <span className="rank-up">↑{jump}</span>}
                                  {jump < 0 && <span className="rank-down">↓{Math.abs(jump)}</span>}
                                  <div style={{ color: 'var(--ink-muted)', fontSize: 10 }}>
                                    {c.rerank_score?.toFixed(2)}
                                  </div>
                                </>
                              ) : (
                                '—'
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}
        </div>
      </aside>

      {/* Badcase Feedback -> Evaluation Flywheel Modal */}
      {feedbackTargetTrace && (
        <div className="modal-backdrop" onClick={() => setFeedbackTargetTrace(null)}>
          <div className="modal-panel" style={{ maxWidth: 520 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>Badcase 标注与评测集回流闭环</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setFeedbackTargetTrace(null)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label className="field-label">问题根因归类</label>
                <select
                  className="field-select"
                  value={fbReason}
                  onChange={(e) => setFbReason(e.target.value)}
                >
                  <option value="missed_retrieval">未召回相关文档 (Recall 不足)</option>
                  <option value="bad_ranking">排序不准 (Rerank / RRF 问题)</option>
                  <option value="chunk_context_lost">分块切断上下文或丢失表头</option>
                  <option value="hallucination">模型幻觉 / 脱离证据编造</option>
                  <option value="citation_mismatch">引用角标与结论不匹配</option>
                  <option value="wrong_refusal">误拒答或漏拒答</option>
                </select>
              </div>
              <div>
                <label className="field-label">期望标准答案（可选，用于回归评测）</label>
                <textarea
                  className="field-textarea"
                  rows={3}
                  value={fbExpected}
                  onChange={(e) => setFbExpected(e.target.value)}
                  placeholder="填写正确结论或关键数值..."
                />
              </div>
              <div>
                <label className="field-label">补充备注</label>
                <input
                  className="field-input"
                  value={fbComment}
                  onChange={(e) => setFbComment(e.target.value)}
                  placeholder="记录排查线索..."
                />
              </div>
              <label className="toggle-row" style={{ marginTop: 4 }}>
                <span>一键沉淀至「离线评测实验室」作为回归测试集样本</span>
                <input
                  type="checkbox"
                  checked={fbPromote}
                  onChange={(e) => setFbPromote(e.target.checked)}
                />
              </label>
            </div>
            <div className="modal-footer">
              <button type="button" className="btn" onClick={() => setFeedbackTargetTrace(null)}>
                取消
              </button>
              <button type="button" className="btn btn-primary" onClick={handleSubmitBadcase}>
                提交反馈
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
