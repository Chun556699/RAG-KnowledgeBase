import React, { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { AblationRun, EvalCase, KnowledgeBase } from '../types';
import { CopyIcon, FlaskIcon, PlusIcon, TrashIcon } from './Icons';

interface EvaluationLabProps {
  activeKb: KnowledgeBase | null;
  onNotify: (msg: string) => void;
}

const CATEGORY_LABELS: Record<string, string> = {
  single_hop: '单跳事实',
  multi_hop: '多跳/多轮指代',
  table_numeric: '表格数值',
  unanswerable: '无答案/RBAC拒答',
};

export const EvaluationLab: React.FC<EvaluationLabProps> = ({ activeKb, onNotify }) => {
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [runs, setRuns] = useState<AblationRun[]>([]);
  const [activeRun, setActiveRun] = useState<AblationRun | null>(null);
  const [running, setRunning] = useState(false);
  const [useLlmJudge, setUseLlmJudge] = useState(false);
  const [selectedMetric, setSelectedMetric] = useState<'recall_at_5' | 'mrr_at_5' | 'faithfulness' | 'refusal_accuracy'>('recall_at_5');
  const [showMarkdown, setShowMarkdown] = useState(false);

  // Add case modal
  const [showAddCase, setShowAddCase] = useState(false);
  const [qText, setQText] = useState('');
  const [qCat, setQCat] = useState<EvalCase['category']>('single_hop');
  const [qKeywords, setQKeywords] = useState('');
  const [qDocs, setQDocs] = useState('');
  const [qRefuse, setQRefuse] = useState(false);
  const [qRoles, setQRoles] = useState('public');

  const loadData = async (kbId: string) => {
    try {
      const [c, r] = await Promise.all([api.listEvalCases(kbId), api.listAblationRuns(kbId)]);
      setCases(c);
      setRuns(r);
      if (r.length > 0) setActiveRun(r[0]);
      else setActiveRun(null);
    } catch (err) {
      onNotify(`加载评测集失败：${(err as Error).message}`);
    }
  };

  useEffect(() => {
    if (activeKb) loadData(activeKb.kb_id);
  }, [activeKb?.kb_id]);

  const handleRunAblation = async () => {
    if (!activeKb || running) return;
    setRunning(true);
    try {
      const result = await api.runAblation({ kb_id: activeKb.kb_id, use_llm_judge: useLlmJudge });
      setActiveRun(result);
      setRuns((prev) => [result, ...prev]);
      onNotify(`消融实验完成：已评估 ${result.case_count} 条样本 × ${result.profiles.length} 组策略`);
    } catch (err) {
      onNotify(`消融运行失败：${(err as Error).message}`);
    } finally {
      setRunning(false);
    }
  };

  const handleCopyReport = async () => {
    if (!activeRun) return;
    await navigator.clipboard.writeText(activeRun.markdown_report);
    onNotify('已复制 Markdown 消融报告，可直接粘贴至 README 或简历！');
  };

  const handleCreateCase = async () => {
    if (!activeKb || !qText.trim()) return;
    try {
      await api.createEvalCase(activeKb.kb_id, {
        kb_id: activeKb.kb_id,
        question: qText.trim(),
        category: qCat,
        expected_keywords: qKeywords
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        expected_doc_titles: qDocs
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        reference_answer: '',
        should_refuse: qRefuse,
        user_roles: qRoles
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        conversation_history: [],
      });
      setShowAddCase(false);
      setQText('');
      setQKeywords('');
      setQDocs('');
      await loadData(activeKb.kb_id);
      onNotify('已新增评测用例');
    } catch (err) {
      onNotify(`添加失败：${(err as Error).message}`);
    }
  };

  const baseProf = activeRun?.profiles[0];
  const fullProf = activeRun?.profiles[activeRun.profiles.length - 1];

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h2>离线评测与五策略消融实验室</h2>
            <p>
              用客观检索指标（Hit@5 / Recall@5 / MRR@5 / NDCG@5）+ 循证生成指标（忠实度 / 相关性 / 引用准确率 / 拒答率）量化验证每一层优化的真实收益。
            </p>
          </div>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <label className="toggle-row" style={{ gap: 6 }}>
              <input
                type="checkbox"
                checked={useLlmJudge}
                onChange={(e) => setUseLlmJudge(e.target.checked)}
              />
              <span>启用 LLM-as-a-Judge（需已配置远程密钥）</span>
            </label>
            <button
              id="btn-add-eval-case"
              type="button"
              className="btn"
              onClick={() => setShowAddCase(true)}
            >
              <PlusIcon size={14} /> 新增样本
            </button>
            <button
              id="btn-run-ablation"
              type="button"
              className="btn btn-primary"
              disabled={running || cases.length === 0}
              onClick={handleRunAblation}
            >
              <FlaskIcon size={15} /> {running ? '正在执行 5 策略消融...' : `一键运行 5 策略消融 (${cases.length} 题)`}
            </button>
          </div>
        </div>

        {/* KPI Delta Strip */}
        {baseProf && fullProf && (
          <div className="kpi-strip">
            <div className="kpi-card">
              <div className="kpi-label">Recall@5 (Full VerityRAG)</div>
              <div className="kpi-value">{(fullProf.recall_at_5 * 100).toFixed(1)}%</div>
              <div className="kpi-delta">
                vs Baseline {((fullProf.recall_at_5 - baseProf.recall_at_5) * 100 >= 0 ? '+' : '')}
                {((fullProf.recall_at_5 - baseProf.recall_at_5) * 100).toFixed(1)} pp
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">MRR@5 排序质量</div>
              <div className="kpi-value">{fullProf.mrr_at_5.toFixed(3)}</div>
              <div className="kpi-delta">
                vs Baseline {fullProf.mrr_at_5 - baseProf.mrr_at_5 >= 0 ? '+' : ''}
                {(fullProf.mrr_at_5 - baseProf.mrr_at_5).toFixed(3)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">忠实度 / 引用准确率</div>
              <div className="kpi-value">
                {(fullProf.faithfulness * 100).toFixed(1)}% / {(fullProf.citation_precision * 100).toFixed(0)}%
              </div>
              <div className="kpi-delta">
                答案相关性 {(fullProf.answer_relevancy * 100).toFixed(1)}%
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">拒答准确率 (OOS + RBAC)</div>
              <div className="kpi-value">{(fullProf.refusal_accuracy * 100).toFixed(1)}%</div>
              <div className="kpi-delta" style={{ color: 'var(--ink-secondary)' }}>
                P95 延迟 {fullProf.p95_latency_ms.toFixed(1)}ms
              </div>
            </div>
          </div>
        )}

        {/* Visual Metric Comparison + Matrix */}
        {activeRun ? (
          <div className="surface-card" style={{ padding: 18 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 14 }}>
              <div>
                <span className="section-heading">消融实验对比看板 · Run {activeRun.run_id}</span>
                <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 2 }}>
                  共 {activeRun.case_count} 条样本 · 裁判模式：{activeRun.judge_mode}
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <div className="role-pill-group">
                  {(
                    [
                      ['recall_at_5', 'Recall@5'],
                      ['mrr_at_5', 'MRR@5'],
                      ['faithfulness', '忠实度'],
                      ['refusal_accuracy', '拒答率'],
                    ] as const
                  ).map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      className={`role-pill ${selectedMetric === k ? 'active' : ''}`}
                      onClick={() => setSelectedMetric(k)}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                <button type="button" className="btn btn-sm" onClick={() => setShowMarkdown((v) => !v)}>
                  {showMarkdown ? '隐藏 Markdown' : '预览报告'}
                </button>
                <button type="button" className="btn btn-sm btn-primary" onClick={handleCopyReport}>
                  <CopyIcon size={13} /> 复制简历/README 报告
                </button>
              </div>
            </div>

            {/* Bar Visual */}
            <div style={{ marginBottom: 18 }}>
              {activeRun.profiles.map((p, idx) => {
                const val = p[selectedMetric];
                return (
                  <div key={p.profile_id} className="metric-bar-row">
                    <div>
                      <div style={{ fontWeight: idx === activeRun.profiles.length - 1 ? 700 : 500, fontSize: 13 }}>
                        {p.label}
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{p.description}</div>
                    </div>
                    <div className="metric-bar-track">
                      <div
                        className={`metric-bar-fill ${idx === 0 ? 'baseline' : ''}`}
                        style={{ width: `${Math.max(4, val * 100)}%` }}
                      />
                    </div>
                    <div className="mono" style={{ textAlign: 'right', fontWeight: 600 }}>
                      {selectedMetric === 'mrr_at_5' ? val.toFixed(3) : `${(val * 100).toFixed(1)}%`}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Full Matrix */}
            <div className="data-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>实验策略</th>
                    <th>Hit@5</th>
                    <th>Recall@5</th>
                    <th>MRR@5</th>
                    <th>NDCG@5</th>
                    <th>忠实度</th>
                    <th>相关性</th>
                    <th>引用准确率</th>
                    <th>拒答率</th>
                    <th>Avg / P95</th>
                  </tr>
                </thead>
                <tbody>
                  {activeRun.profiles.map((p, i) => (
                    <tr
                      key={p.profile_id}
                      style={{
                        background:
                          i === activeRun.profiles.length - 1 ? '#f2fbf9' : undefined,
                      }}
                    >
                      <td style={{ fontWeight: 600 }}>{p.label}</td>
                      <td className="mono">{(p.hit_rate_at_5 * 100).toFixed(1)}%</td>
                      <td className="mono">{(p.recall_at_5 * 100).toFixed(1)}%</td>
                      <td className="mono">{p.mrr_at_5.toFixed(3)}</td>
                      <td className="mono">{p.ndcg_at_5.toFixed(3)}</td>
                      <td className="mono">{(p.faithfulness * 100).toFixed(1)}%</td>
                      <td className="mono">{(p.answer_relevancy * 100).toFixed(1)}%</td>
                      <td className="mono">{(p.citation_precision * 100).toFixed(1)}%</td>
                      <td className="mono">{(p.refusal_accuracy * 100).toFixed(1)}%</td>
                      <td className="mono">
                        {p.avg_latency_ms.toFixed(1)} / {p.p95_latency_ms.toFixed(1)}ms
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {showMarkdown && (
              <div style={{ marginTop: 16 }}>
                <pre className="code-preview">{activeRun.markdown_report}</pre>
              </div>
            )}
          </div>
        ) : (
          <div className="surface-card" style={{ padding: 28, textAlign: 'center', color: 'var(--ink-secondary)' }}>
            点击右上角 <strong>「一键运行 5 策略消融」</strong>，系统将在当前 {cases.length} 条标准评测样本上自动跑完 Baseline → Hybrid RRF → Rerank → Parent-Child → Full VerityRAG 全套实验并生成可导出报告。
          </div>
        )}

        {/* Evaluation Dataset Table */}
        <div className="surface-card">
          <div style={{ padding: '14px 18px', borderBottom: '1px solid var(--border-hairline)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span className="section-heading">评测数据集（共 {cases.length} 条 · 含聊天 👎 回流样本）</span>
            {runs.length > 1 && (
              <select
                className="select-compact"
                value={activeRun?.run_id || ''}
                onChange={(e) => {
                  const found = runs.find((r) => r.run_id === e.target.value);
                  if (found) setActiveRun(found);
                }}
              >
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    历史记录：{r.run_id} ({r.case_count} 题)
                  </option>
                ))}
              </select>
            )}
          </div>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>评测问题</th>
                  <th>题型 / 来源</th>
                  <th>角色权限</th>
                  <th>期望关键词 / 拒答</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => (
                  <tr key={c.case_id}>
                    <td style={{ maxWidth: 380 }}>
                      <div style={{ fontWeight: 500 }}>{c.question}</div>
                      {c.conversation_history.length > 0 && (
                        <div style={{ fontSize: 11.5, color: 'var(--accent-ink)', marginTop: 2 }}>
                          附带多轮历史：{c.conversation_history[0]?.content}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className={`telemetry-chip ${c.should_refuse ? 'amber' : 'accent'}`}>
                        {CATEGORY_LABELS[c.category] || c.category}
                      </span>
                      {c.source.startsWith('badcase:') && (
                        <div style={{ fontSize: 11, color: 'var(--crimson)', marginTop: 3 }}>
                          来自回流：{c.source}
                        </div>
                      )}
                    </td>
                    <td className="mono" style={{ fontSize: 12 }}>
                      [{c.user_roles.join(', ')}]
                    </td>
                    <td style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                      {c.should_refuse ? (
                        <span style={{ color: 'var(--amber)', fontWeight: 600 }}>预期拒答</span>
                      ) : (
                        c.expected_keywords.join(' · ') || c.reference_answer.slice(0, 48) || '—'
                      )}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={async () => {
                          await api.deleteEvalCase(c.case_id);
                          if (activeKb) await loadData(activeKb.kb_id);
                        }}
                      >
                        <TrashIcon size={13} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Add Eval Case Modal */}
      {showAddCase && (
        <div className="modal-backdrop" onClick={() => setShowAddCase(false)}>
          <div className="modal-panel" style={{ maxWidth: 540 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <strong>新增离线评测样本</strong>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setShowAddCase(false)}>
                关闭
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label className="field-label">评测问题</label>
                <input
                  className="field-input"
                  value={qText}
                  onChange={(e) => setQText(e.target.value)}
                  placeholder="输入测试问题..."
                />
              </div>
              <div className="grid-2">
                <div>
                  <label className="field-label">题型分类</label>
                  <select
                    className="field-select"
                    value={qCat}
                    onChange={(e) => setQCat(e.target.value as EvalCase['category'])}
                  >
                    <option value="single_hop">单跳事实</option>
                    <option value="multi_hop">多跳/多轮指代</option>
                    <option value="table_numeric">表格数值</option>
                    <option value="unanswerable">无答案/拒答</option>
                  </select>
                </div>
                <div>
                  <label className="field-label">模拟角色权限（逗号分隔）</label>
                  <input
                    className="field-input"
                    value={qRoles}
                    onChange={(e) => setQRoles(e.target.value)}
                  />
                </div>
              </div>
              <div>
                <label className="field-label">期望命中关键词（逗号分隔）</label>
                <input
                  className="field-input"
                  value={qKeywords}
                  onChange={(e) => setQKeywords(e.target.value)}
                  placeholder="例如：650, 120, 一线城市"
                />
              </div>
              <div>
                <label className="field-label">期望命中文档名片段（逗号分隔）</label>
                <input
                  className="field-input"
                  value={qDocs}
                  onChange={(e) => setQDocs(e.target.value)}
                  placeholder="例如：差旅与费用报销规范"
                />
              </div>
              <label className="toggle-row">
                <span>该问题预期应触发拒答（无答案或无权限）</span>
                <input
                  type="checkbox"
                  checked={qRefuse}
                  onChange={(e) => setQRefuse(e.target.checked)}
                />
              </label>
            </div>
            <div className="modal-footer">
              <button type="button" className="btn" onClick={() => setShowAddCase(false)}>
                取消
              </button>
              <button type="button" className="btn btn-primary" onClick={handleCreateCase}>
                保存样本
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
