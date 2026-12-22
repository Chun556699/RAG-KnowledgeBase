import React, { useEffect, useState } from 'react';
import { api, DEFAULT_BYOK_CONFIG, loadByokConfig, saveByokConfig } from '../api/client';
import type { MaskedProviderConfig, ProviderTestResponse, RuntimeProviderConfig } from '../types';
import { CheckIcon, ShieldIcon } from './Icons';

interface SettingsViewProps {
  onConfigChanged: () => Promise<void>;
  onNotify: (msg: string) => void;
}

const PRESETS: Array<{ label: string; desc: string; patch: Partial<RuntimeProviderConfig> }> = [
  {
    label: '内置零密钥引擎（推荐快速演示）',
    desc: '完全离线可运行：384d 混合哈希嵌入 + 本地交互重排 + 循证合成器',
    patch: { ...DEFAULT_BYOK_CONFIG },
  },
  {
    label: 'DeepSeek + 硅基流动（生产推荐）',
    desc: 'DeepSeek-V3 生成 + 硅基流动 BAAI/bge-m3 嵌入 + bge-reranker-v2-m3 精排',
    patch: {
      llm_provider: 'openai_compatible',
      llm_base_url: 'https://api.deepseek.com/v1',
      llm_model: 'deepseek-chat',
      embedding_provider: 'openai_compatible',
      embedding_base_url: 'https://api.siliconflow.cn/v1',
      embedding_model: 'BAAI/bge-m3',
      reranker_provider: 'openai_compatible',
      reranker_base_url: 'https://api.siliconflow.cn/v1',
      reranker_model: 'BAAI/bge-reranker-v2-m3',
    },
  },
  {
    label: '通义千问 DashScope',
    desc: 'Qwen-Plus + text-embedding-v3（OpenAI 兼容协议）',
    patch: {
      llm_provider: 'openai_compatible',
      llm_base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      llm_model: 'qwen-plus',
      embedding_provider: 'openai_compatible',
      embedding_base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      embedding_model: 'text-embedding-v3',
      reranker_provider: 'local',
    },
  },
];

export const SettingsView: React.FC<SettingsViewProps> = ({ onConfigChanged, onNotify }) => {
  const [cfg, setCfg] = useState<RuntimeProviderConfig>(() => loadByokConfig());
  const [serverInfo, setServerInfo] = useState<MaskedProviderConfig | null>(null);
  const [testResults, setTestResults] = useState<Record<string, ProviderTestResponse>>({});
  const [testing, setTesting] = useState<string | null>(null);

  useEffect(() => {
    api
      .getSettings()
      .then(setServerInfo)
      .catch(() => {});
  }, []);

  const handleSave = async () => {
    saveByokConfig(cfg);
    if (serverInfo && !serverInfo.is_vercel) {
      try {
        const updated = await api.saveServerSettings(cfg);
        setServerInfo(updated);
      } catch {
        // still saved locally for BYOK header forwarding
      }
    }
    await onConfigChanged();
    onNotify(
      serverInfo?.is_vercel
        ? '已保存至浏览器 BYOK 隔离区（仅随您的请求头加密传输，绝不泄露给其他访客）。'
        : '配置已热更新并立即生效（无需重启服务）。',
    );
  };

  const handleTest = async (target: 'llm' | 'embedding' | 'reranker') => {
    setTesting(target);
    try {
      const res = await api.testProvider(target, cfg);
      setTestResults((prev) => ({ ...prev, [target]: res }));
    } catch (err) {
      onNotify(`测试失败：${(err as Error).message}`);
    } finally {
      setTesting(null);
    }
  };

  return (
    <div className="page-scroll">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h2>模型接入与安全隔离设置</h2>
            <p>
              支持 OpenAI 兼容协议热切换 LLM / Embedding / Cross-Encoder Reranker。在 Vercel 线上多访客环境下采用
              <strong> BYOK 浏览器端隔离透传</strong>，避免密钥跨访客泄露或冷启动丢失。
            </p>
          </div>
          {serverInfo && (
            <div style={{ display: 'flex', gap: 8 }}>
              <span className="telemetry-chip blue">
                运行模式：{serverInfo.is_vercel ? 'Vercel Serverless (BYOK 隔离)' : 'Persistent Server'}
              </span>
              <span className="telemetry-chip accent">向量库：{serverInfo.vector_backend}</span>
            </div>
          )}
        </div>

        {/* Presets */}
        <div className="surface-card" style={{ padding: 18 }}>
          <span className="section-heading">一键场景预设</span>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 12, marginTop: 12 }}>
            {PRESETS.map((p, idx) => (
              <button
                key={idx}
                type="button"
                className="prompt-card"
                onClick={() => setCfg((prev) => ({ ...prev, ...p.patch }))}
              >
                <div style={{ fontWeight: 600, fontSize: 13.5, marginBottom: 4 }}>{p.label}</div>
                <div style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>{p.desc}</div>
              </button>
            ))}
          </div>
        </div>

        {/* Three Provider Cards */}
        <div className="grid-2">
          {/* LLM */}
          <div className="surface-card" style={{ padding: 18, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="section-heading">1. 生成大模型 (LLM)</span>
              <button
                type="button"
                className="btn btn-sm"
                disabled={testing === 'llm'}
                onClick={() => handleTest('llm')}
              >
                {testing === 'llm' ? '检测中...' : '测试连通性'}
              </button>
            </div>
            <div>
              <label className="field-label">驱动模式</label>
              <select
                className="field-select"
                value={cfg.llm_provider}
                onChange={(e) =>
                  setCfg({ ...cfg, llm_provider: e.target.value as 'local' | 'openai_compatible' })
                }
              >
                <option value="local">内置零密钥循证引擎 (Local)</option>
                <option value="openai_compatible">OpenAI 兼容 API（DeepSeek / Qwen / OpenAI）</option>
              </select>
            </div>
            {cfg.llm_provider === 'openai_compatible' && (
              <>
                <div>
                  <label className="field-label">Base URL</label>
                  <input
                    className="field-input mono"
                    value={cfg.llm_base_url}
                    onChange={(e) => setCfg({ ...cfg, llm_base_url: e.target.value })}
                  />
                </div>
                <div className="grid-2">
                  <div>
                    <label className="field-label">Model 名称</label>
                    <input
                      className="field-input mono"
                      value={cfg.llm_model}
                      onChange={(e) => setCfg({ ...cfg, llm_model: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="field-label">API Key（脱敏保护）</label>
                    <input
                      type="password"
                      className="field-input mono"
                      value={cfg.llm_api_key}
                      onChange={(e) => setCfg({ ...cfg, llm_api_key: e.target.value })}
                      placeholder={serverInfo?.llm_api_key_masked || 'sk-...'}
                    />
                  </div>
                </div>
              </>
            )}
            {testResults.llm && (
              <div className={`telemetry-chip ${testResults.llm.ok ? 'accent' : 'crimson'}`}>
                {testResults.llm.ok ? '✓' : '✕'} {testResults.llm.latency_ms}ms · {testResults.llm.detail}
              </div>
            )}
          </div>

          {/* Embedding */}
          <div className="surface-card" style={{ padding: 18, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="section-heading">2. 稠密语义嵌入 (Embedding)</span>
              <button
                type="button"
                className="btn btn-sm"
                disabled={testing === 'embedding'}
                onClick={() => handleTest('embedding')}
              >
                {testing === 'embedding' ? '检测中...' : '测试连通性'}
              </button>
            </div>
            <div>
              <label className="field-label">驱动模式</label>
              <select
                className="field-select"
                value={cfg.embedding_provider}
                onChange={(e) =>
                  setCfg({
                    ...cfg,
                    embedding_provider: e.target.value as 'local' | 'openai_compatible',
                  })
                }
              >
                <option value="local">内置 384 维混合语义哈希 (Local)</option>
                <option value="openai_compatible">OpenAI 兼容 Embedding（如硅基流动 bge-m3）</option>
              </select>
            </div>
            {cfg.embedding_provider === 'openai_compatible' && (
              <>
                <div>
                  <label className="field-label">Base URL</label>
                  <input
                    className="field-input mono"
                    value={cfg.embedding_base_url}
                    onChange={(e) => setCfg({ ...cfg, embedding_base_url: e.target.value })}
                  />
                </div>
                <div className="grid-2">
                  <div>
                    <label className="field-label">Model 名称</label>
                    <input
                      className="field-input mono"
                      value={cfg.embedding_model}
                      onChange={(e) => setCfg({ ...cfg, embedding_model: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="field-label">API Key</label>
                    <input
                      type="password"
                      className="field-input mono"
                      value={cfg.embedding_api_key}
                      onChange={(e) => setCfg({ ...cfg, embedding_api_key: e.target.value })}
                      placeholder={serverInfo?.embedding_api_key_masked || 'sk-...'}
                    />
                  </div>
                </div>
              </>
            )}
            {testResults.embedding && (
              <div className={`telemetry-chip ${testResults.embedding.ok ? 'accent' : 'crimson'}`}>
                {testResults.embedding.ok ? '✓' : '✕'} {testResults.embedding.latency_ms}ms ·{' '}
                {testResults.embedding.detail}
              </div>
            )}
          </div>
        </div>

        {/* Reranker */}
        <div className="surface-card" style={{ padding: 18, display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span className="section-heading">3. Cross-Encoder 精排与超时熔断阈值</span>
            <button
              type="button"
              className="btn btn-sm"
              disabled={testing === 'reranker'}
              onClick={() => handleTest('reranker')}
            >
              {testing === 'reranker' ? '检测中...' : '测试连通性'}
            </button>
          </div>
          <div className="grid-2">
            <div>
              <label className="field-label">驱动模式</label>
              <select
                className="field-select"
                value={cfg.reranker_provider}
                onChange={(e) =>
                  setCfg({
                    ...cfg,
                    reranker_provider: e.target.value as 'local' | 'openai_compatible',
                  })
                }
              >
                <option value="local">内置交互精排器 (Local)</option>
                <option value="openai_compatible">硅基流动 / Jina / Cohere 兼容 /rerank</option>
              </select>
            </div>
            <div>
              <label className="field-label">熔断超时阈值 (ms，超时自动降级回 RRF)</label>
              <input
                type="number"
                className="field-input mono"
                value={cfg.reranker_timeout_ms}
                onChange={(e) => setCfg({ ...cfg, reranker_timeout_ms: Number(e.target.value) || 1800 })}
              />
            </div>
          </div>
          {cfg.reranker_provider === 'openai_compatible' && (
            <div className="grid-2">
              <div>
                <label className="field-label">Base URL</label>
                <input
                  className="field-input mono"
                  value={cfg.reranker_base_url}
                  onChange={(e) => setCfg({ ...cfg, reranker_base_url: e.target.value })}
                />
              </div>
              <div className="grid-2">
                <div>
                  <label className="field-label">Model 名称</label>
                  <input
                    className="field-input mono"
                    value={cfg.reranker_model}
                    onChange={(e) => setCfg({ ...cfg, reranker_model: e.target.value })}
                  />
                </div>
                <div>
                  <label className="field-label">API Key</label>
                  <input
                    type="password"
                    className="field-input mono"
                    value={cfg.reranker_api_key}
                    onChange={(e) => setCfg({ ...cfg, reranker_api_key: e.target.value })}
                    placeholder={serverInfo?.reranker_api_key_masked || 'sk-...'}
                  />
                </div>
              </div>
            </div>
          )}
          {testResults.reranker && (
            <div className={`telemetry-chip ${testResults.reranker.ok ? 'accent' : 'crimson'}`}>
              {testResults.reranker.ok ? '✓' : '✕'} {testResults.reranker.latency_ms}ms ·{' '}
              {testResults.reranker.detail}
            </div>
          )}
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span style={{ fontSize: 12.5, color: 'var(--ink-secondary)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <ShieldIcon size={14} /> 切换 Embedding 模型后，新上传文档将按新维度建库；演示知识库默认已就绪。
          </span>
          <button id="btn-save-settings" type="button" className="btn btn-primary" onClick={handleSave}>
            <CheckIcon size={14} /> 保存并热重载配置
          </button>
        </div>
      </div>
    </div>
  );
};
