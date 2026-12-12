<script setup lang="ts">
import { computed, ref } from 'vue'
import { onLoad } from '@dcloudio/uni-app'
import AppNav from '@/components/AppNav.vue'
import {
  industrialApi,
  type KnowledgeDoc,
  type RagQueryResponse,
} from '@/api/industrial'

const docs = ref<KnowledgeDoc[]>([])
const vectorStatus = ref<Record<string, any>>({})
const loading = ref(true)
const saving = ref(false)
const querying = ref(false)
const editingId = ref('')
const backend = ref<'auto' | 'numpy' | 'chroma' | 'milvus'>('auto')
const ragResult = ref<RagQueryResponse | null>(null)

const docForm = ref({
  title: '机器人节拍异常排查 SOP',
  category: 'sop',
  tags: '机器人,节拍,排查',
  content: '当机器人节拍低于标准值 15% 时，先确认程序是否被降速，再检查气源压力、夹具到位信号、伺服报警与工件重量变化。若伴随振动或温度异常，应联动设备健康规则并创建工单。',
})

const ragForm = ref({
  query: '空压机排气温度高应该怎么排查？',
  top_k: 3,
  prompt_template: '你是工业数字化智能体。请严格依据知识库上下文回答，不得编造。\n问题：{{query}}\n\n知识库上下文：\n{{context}}\n\n输出格式：结论 / 依据 / 处置步骤 / 需要人工确认的风险。',
})

const backendOptions = [
  { label: '自动', value: 'auto' },
  { label: 'numpy', value: 'numpy' },
  { label: 'Chroma', value: 'chroma' },
  { label: 'Milvus', value: 'milvus' },
] as const

const indexedCount = computed(() => docs.value.filter((d) => d.indexed).length)

async function refresh() {
  loading.value = true
  try {
    const [docData, vectorData] = await Promise.all([
      industrialApi.knowledgeDocs(),
      industrialApi.vectorStatus(),
    ])
    docs.value = docData
    vectorStatus.value = vectorData
  } catch (err: any) {
    uni.showToast({ title: err?.message || '加载失败', icon: 'none' })
  } finally {
    loading.value = false
  }
}

function editDoc(doc: KnowledgeDoc) {
  editingId.value = doc.id
  docForm.value = {
    title: doc.title,
    category: doc.category,
    tags: doc.tags.join(','),
    content: doc.content,
  }
}

function resetForm() {
  editingId.value = ''
  docForm.value = {
    title: '机器人节拍异常排查 SOP',
    category: 'sop',
    tags: '机器人,节拍,排查',
    content: '当机器人节拍低于标准值 15% 时，先确认程序是否被降速，再检查气源压力、夹具到位信号、伺服报警与工件重量变化。若伴随振动或温度异常，应联动设备健康规则并创建工单。',
  }
}

async function saveDoc() {
  saving.value = true
  try {
    const payload = {
      title: docForm.value.title,
      category: docForm.value.category,
      content: docForm.value.content,
      tags: docForm.value.tags.split(/[,，]/).map((x) => x.trim()).filter(Boolean),
    }
    if (editingId.value) {
      await industrialApi.updateKnowledgeDoc(editingId.value, payload)
    } else {
      await industrialApi.createKnowledgeDoc(payload)
    }
    uni.showToast({ title: '知识已保存并索引', icon: 'success' })
    resetForm()
    await refresh()
  } catch (err: any) {
    uni.showToast({ title: err?.message || '保存失败', icon: 'none' })
  } finally {
    saving.value = false
  }
}

async function removeDoc(doc: KnowledgeDoc) {
  await industrialApi.deleteKnowledgeDoc(doc.id)
  uni.showToast({ title: '知识已删除', icon: 'success' })
  await refresh()
}

async function reindex() {
  const result: any = await industrialApi.reindexKnowledge()
  uni.showToast({ title: `已索引 ${result.indexed || 0} 条`, icon: 'success' })
  await refresh()
}

async function queryRag() {
  querying.value = true
  try {
    ragResult.value = await industrialApi.ragQuery({
      query: ragForm.value.query,
      top_k: ragForm.value.top_k,
      backend: backend.value,
      prompt_template: ragForm.value.prompt_template,
    })
  } catch (err: any) {
    uni.showToast({ title: err?.message || '查询失败', icon: 'none' })
  } finally {
    querying.value = false
  }
}

onLoad(refresh)
</script>

<template>
  <view class="app-shell">
    <AppNav active="knowledge" />
    <view class="page-content">
      <view class="hero-header">
        <view>
          <view class="kicker">RAG / VECTOR KNOWLEDGE LAB</view>
          <view class="hero-title">工业知识库与 Prompt 调试台</view>
          <view class="hero-subtitle">
            知识 CRUD、向量索引重建、Chroma/Milvus 适配、命中片段与最终注入 Prompt 全链路可视化。
          </view>
        </view>
        <view class="hero-actions">
          <view class="btn secondary" @click="reindex">重建向量索引</view>
        </view>
      </view>

      <view class="metric-grid" style="grid-template-columns: repeat(4, minmax(0, 1fr))">
        <view class="metric-card cyan">
          <view class="metric-label">知识条目</view>
          <view><text class="metric-value">{{ docs.length }}</text><text class="metric-unit">篇</text></view>
          <view class="metric-foot">SOP / 案例 / 规范 / 告警规则</view>
        </view>
        <view class="metric-card good">
          <view class="metric-label">已索引</view>
          <view><text class="metric-value">{{ indexedCount }}</text><text class="metric-unit">条</text></view>
          <view class="metric-foot">创建 / 更新后自动写入向量库</view>
        </view>
        <view class="metric-card violet">
          <view class="metric-label">当前向量后端</view>
          <view><text class="metric-value" style="font-size: 22px">{{ vectorStatus.active || '--' }}</text></view>
          <view class="metric-foot">索引 {{ vectorStatus.indexed_count || 0 }} 条</view>
        </view>
        <view class="metric-card warn">
          <view class="metric-label">可选后端</view>
          <view class="item-meta" style="margin-top: 12px">
            <text class="tag green">numpy</text>
            <text class="tag" :class="vectorStatus.available?.chroma ? 'green' : 'gray'">Chroma</text>
            <text class="tag" :class="vectorStatus.available?.milvus ? 'green' : 'gray'">Milvus</text>
          </view>
          <view class="metric-foot">未安装可选依赖时自动降级</view>
        </view>
      </view>

      <view class="split-layout">
        <view class="stack">
          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">{{ editingId ? '编辑知识' : '新增知识' }}</view>
              <view class="section-note">保存即写入向量库</view>
            </view>
            <view class="form-grid">
              <view class="form-field full">
                <text class="form-label">标题</text>
                <input v-model="docForm.title" class="input" />
              </view>
              <view class="form-field">
                <text class="form-label">分类</text>
                <input v-model="docForm.category" class="input" />
              </view>
              <view class="form-field">
                <text class="form-label">标签（逗号分隔）</text>
                <input v-model="docForm.tags" class="input" />
              </view>
              <view class="form-field full">
                <text class="form-label">内容</text>
                <textarea v-model="docForm.content" class="textarea" />
              </view>
            </view>
            <view class="btn-row" style="margin-top: 14px">
              <wd-button type="primary" :loading="saving" @click="saveDoc">{{ editingId ? '保存更新' : '创建知识' }}</wd-button>
              <wd-button type="info" plain @click="resetForm">重置</wd-button>
            </view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">知识库内容</view>
              <view class="section-note">{{ docs.length }} 篇</view>
            </view>
            <scroll-view scroll-y style="max-height: 620px">
              <view class="doc-list">
                <view v-for="doc in docs" :key="doc.id" class="doc-row">
                  <view class="item-title">{{ doc.title }}</view>
                  <view class="item-subtitle">{{ doc.content.slice(0, 120) }}...</view>
                  <view class="item-meta">
                    <text class="tag violet">{{ doc.category }}</text>
                    <text v-for="tag in doc.tags" :key="tag" class="tag gray">{{ tag }}</text>
                    <text class="tag" :class="doc.indexed ? 'green' : 'orange'">{{ doc.indexed ? '已索引' : '待索引' }}</text>
                  </view>
                  <view class="btn-row" style="margin-top: 10px">
                    <view class="btn small secondary" @click="editDoc(doc)">编辑</view>
                    <view class="btn small" @click="ragForm.query = `${doc.title} 的关键处置步骤是什么？`; queryRag()">验证检索</view>
                    <view class="btn small danger" @click="removeDoc(doc)">删除</view>
                  </view>
                </view>
              </view>
            </scroll-view>
          </view>
        </view>

        <view class="stack">
          <view class="glass-card card-pad">
            <view class="section-title">
              <view>
                <view class="section-title-text">RAG 查询工作台</view>
                <view class="section-note">向量后端 / top_k / Prompt 模板均可调</view>
              </view>
            </view>
            <view class="form-grid">
              <view class="form-field full">
                <text class="form-label">查询问题</text>
                <textarea v-model="ragForm.query" class="textarea" style="min-height: 72px" />
              </view>
              <view class="form-field">
                <text class="form-label">向量后端</text>
                <view class="btn-row">
                  <view
                    v-for="item in backendOptions"
                    :key="item.value"
                    class="btn small"
                    :class="backend === item.value ? '' : 'secondary'"
                    @click="backend = item.value"
                  >{{ item.label }}</view>
                </view>
              </view>
              <view class="form-field">
                <text class="form-label">Top K</text>
                <input v-model="ragForm.top_k" type="number" class="input" />
              </view>
              <view class="form-field full">
                <text class="form-label">Prompt 模板（支持 query / context 占位符）</text>
                <textarea v-model="ragForm.prompt_template" class="textarea" style="min-height: 150px" />
              </view>
            </view>
            <view style="margin-top: 14px">
              <wd-button type="primary" block :loading="querying" @click="queryRag">执行 RAG 检索与注入</wd-button>
            </view>
          </view>

          <view v-if="ragResult" class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">生成结果</view>
              <view class="item-meta" style="margin-top: 0">
                <text class="tag violet">{{ ragResult.backend }}</text>
                <text class="tag" :class="ragResult.llm_mode === 'real_llm' ? 'green' : 'orange'">
                  {{ ragResult.llm_mode === 'real_llm' ? '真实 LLM' : '离线 Mock' }}
                </text>
                <text v-if="ragResult.fallback_used" class="tag orange">fallback</text>
                <text class="tag green">{{ ragResult.hits.length }} hits</text>
              </view>
            </view>
            <view class="answer-box">{{ ragResult.answer }}</view>
          </view>

          <view v-if="ragResult" class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">命中片段与相似度</view>
              <view class="section-note">检索质量直接可审计</view>
            </view>
            <view class="doc-list">
              <view v-for="hit in ragResult.hits" :key="hit.doc_id" class="doc-row">
                <view class="item-title">{{ hit.title }}</view>
                <view class="item-subtitle">{{ hit.content }}</view>
                <view class="item-meta">
                  <text class="tag violet">{{ hit.category }}</text>
                  <text class="tag green">score {{ hit.score.toFixed(3) }}</text>
                  <text class="tag gray">{{ hit.backend }}</text>
                </view>
              </view>
            </view>
          </view>

          <view v-if="ragResult" class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">最终注入 Prompt</view>
              <view class="section-note">面试时可逐行讲解 RAG 内容注入</view>
            </view>
            <scroll-view scroll-y style="max-height: 420px">
              <view class="prompt-box">{{ ragResult.prompt }}</view>
            </scroll-view>
          </view>
        </view>
      </view>
    </view>
  </view>
</template>
