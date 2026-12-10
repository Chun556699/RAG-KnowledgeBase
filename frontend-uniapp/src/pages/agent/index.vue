<script setup lang="ts">
import { computed, ref } from 'vue'
import { onHide, onLoad } from '@dcloudio/uni-app'
import AppNav from '@/components/AppNav.vue'
import {
  formatTime,
  industrialApi,
  type Device,
  type Scenario,
  type ScenarioRun,
} from '@/api/industrial'

const scenarios = ref<Scenario[]>([])
const devices = ref<Device[]>([])
const runs = ref<ScenarioRun[]>([])
const selectedId = ref('')
const selectedRun = ref<ScenarioRun | null>(null)
const visibleTraceCount = ref(0)
const loading = ref(true)
const running = ref(false)
const savingScenario = ref(false)
const editorOpen = ref(false)
const error = ref('')
let traceTimer: number | undefined

const scenarioForm = ref({
  name: '',
  description: '',
  trigger_type: 'manual',
  enabled: true,
  nodesText: '[]',
  edgesText: '[]',
  configText: '{}',
})

const runForm = ref({
  device_id: '',
  metric: 'temperature',
  value: 82,
  alarm: '主轴温度连续越限',
  query: 'CNC 主轴温度异常怎么办',
})

const selectedScenario = computed(() => scenarios.value.find((s) => s.id === selectedId.value) || scenarios.value[0])
const visibleTrace = computed(() => selectedRun.value?.trace.slice(0, visibleTraceCount.value) || [])
const inputPreview = computed(() => ({
  device_id: runForm.value.device_id,
  device_name: devices.value.find((d) => d.id === runForm.value.device_id)?.name,
  metric: runForm.value.metric,
  value: Number(runForm.value.value),
  alarm: runForm.value.alarm,
  query: runForm.value.query,
}))

function loadScenarioEditor() {
  const scenario = selectedScenario.value
  if (!scenario) return
  scenarioForm.value = {
    name: scenario.name,
    description: scenario.description,
    trigger_type: scenario.trigger_type,
    enabled: scenario.enabled,
    nodesText: JSON.stringify(scenario.nodes, null, 2),
    edgesText: JSON.stringify(scenario.edges, null, 2),
    configText: JSON.stringify(scenario.config || {}, null, 2),
  }
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const [scenarioData, deviceData, runData] = await Promise.all([
      industrialApi.scenarios(),
      industrialApi.devices(),
      industrialApi.runs(),
    ])
    scenarios.value = scenarioData
    devices.value = deviceData
    runs.value = runData
    if (!selectedId.value && scenarioData[0]) selectedId.value = scenarioData[0].id
    if (!runForm.value.device_id && deviceData[0]) runForm.value.device_id = deviceData[0].id
    loadScenarioEditor()
  } catch (err: any) {
    error.value = err?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

function selectScenario(id: string) {
  selectedId.value = id
  selectedRun.value = null
  visibleTraceCount.value = 0
  loadScenarioEditor()
}

function animateTrace(run: ScenarioRun) {
  if (traceTimer) clearInterval(traceTimer)
  visibleTraceCount.value = 0
  traceTimer = setInterval(() => {
    visibleTraceCount.value += 1
    if (visibleTraceCount.value >= run.trace.length && traceTimer) {
      clearInterval(traceTimer)
      traceTimer = undefined
    }
  }, 260) as unknown as number
}

async function runScenario() {
  const scenario = selectedScenario.value
  if (!scenario || running.value) return
  running.value = true
  try {
    const run = await industrialApi.runScenario(scenario.id, inputPreview.value)
    selectedRun.value = run
    animateTrace(run)
    const latest = await industrialApi.runs()
    runs.value = latest
    uni.showToast({ title: '场景运行完成', icon: 'success' })
  } catch (err: any) {
    uni.showToast({ title: err?.message || '运行失败', icon: 'none' })
  } finally {
    running.value = false
  }
}

function openRun(run: ScenarioRun) {
  selectedRun.value = run
  selectedId.value = run.scenario_id
  loadScenarioEditor()
  animateTrace(run)
}

function parseJsonField(text: string, label: string, fallback: any) {
  if (!text.trim()) return fallback
  try {
    return JSON.parse(text)
  } catch (err) {
    throw new Error(`${label} 不是合法 JSON`)
  }
}

function scenarioPayload() {
  const nodes = parseJsonField(scenarioForm.value.nodesText, '节点定义', [])
  const edges = parseJsonField(scenarioForm.value.edgesText, '边定义', [])
  const config = parseJsonField(scenarioForm.value.configText, '扩展配置', {})
  if (!Array.isArray(nodes)) throw new Error('节点定义必须是数组')
  if (!Array.isArray(edges)) throw new Error('边定义必须是数组')
  return {
    name: scenarioForm.value.name,
    description: scenarioForm.value.description,
    trigger_type: scenarioForm.value.trigger_type,
    enabled: scenarioForm.value.enabled,
    nodes,
    edges,
    config,
  }
}

async function saveScenario(copy = false) {
  const scenario = selectedScenario.value
  if (!scenario || savingScenario.value) return
  savingScenario.value = true
  try {
    const payload = scenarioPayload()
    const saved = copy
      ? await industrialApi.createScenario({ ...payload, name: `${payload.name} 副本` })
      : await industrialApi.updateScenario(scenario.id, payload)
    uni.showToast({ title: copy ? '已复制场景' : '场景已保存', icon: 'success' })
    selectedId.value = saved.id
    await refresh()
  } catch (err: any) {
    uni.showToast({ title: err?.message || '保存失败', icon: 'none' })
  } finally {
    savingScenario.value = false
  }
}

async function toggleScenarioEnabled() {
  const scenario = selectedScenario.value
  if (!scenario) return
  scenarioForm.value.enabled = !scenarioForm.value.enabled
  await industrialApi.updateScenario(scenario.id, { enabled: scenarioForm.value.enabled })
  uni.showToast({ title: scenarioForm.value.enabled ? '场景已启用' : '场景已停用', icon: 'success' })
  await refresh()
}

function nodeState(nodeId: string) {
  const trace = visibleTrace.value.find((t) => t.node_id === nodeId)
  if (!trace) return ''
  return trace.status === 'success' ? 'done' : 'failed'
}

function edgeLabel(edge: { condition?: string | null }) {
  return edge.condition ? `条件：${edge.condition}` : '顺序'
}

function pretty(value: Record<string, any>) {
  return JSON.stringify(value, null, 2)
}

onLoad(refresh)
onHide(() => {
  if (traceTimer) clearInterval(traceTimer)
})
</script>

<template>
  <view class="app-shell">
    <AppNav active="agent" />
    <view class="page-content">
      <view class="hero-header">
        <view>
          <view class="kicker">MACC / LANGGRAPH ORCHESTRATION</view>
          <view class="hero-title">智能体场景编排与执行</view>
          <view class="hero-subtitle">
            数据库配置的节点与边，由真实 LangGraph StateGraph 编译执行；每次运行保留节点输入、输出、耗时与条件分支。
          </view>
        </view>
        <view class="hero-actions">
          <view class="btn secondary" @click="refresh">刷新场景</view>
        </view>
      </view>

      <view v-if="error" class="glass-card card-pad" style="margin-bottom: 16px">{{ error }}</view>
      <view v-if="loading" class="loading-shimmer" />

      <view v-else class="split-layout">
        <view class="stack">
          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">场景库</view>
              <view class="section-note">{{ scenarios.length }} 个业务场景</view>
            </view>
            <view class="run-list">
              <view
                v-for="scenario in scenarios"
                :key="scenario.id"
                class="run-row"
                :style="{ borderColor: selectedScenario?.id === scenario.id ? 'rgba(49,231,255,.5)' : 'rgba(101,180,255,.12)' }"
                @click="selectScenario(scenario.id)"
              >
                <view class="item-title">{{ scenario.name }}</view>
                <view class="item-subtitle">{{ scenario.description }}</view>
                <view class="item-meta">
                  <text class="tag violet">{{ scenario.trigger_type }}</text>
                  <text class="tag gray">{{ scenario.nodes.length }} 节点</text>
                  <text class="tag" :class="scenario.enabled ? 'green' : 'red'">{{ scenario.enabled ? '启用' : '停用' }}</text>
                </view>
              </view>
            </view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">业务输入配置</view>
              <view class="section-note">低代码调用参数</view>
            </view>
            <view class="form-grid">
              <view class="form-field full">
                <text class="form-label">目标设备</text>
                <input v-model="runForm.device_id" class="input" placeholder="设备 ID" />
                <view class="item-meta">
                  <text
                    v-for="device in devices.slice(0, 3)"
                    :key="device.id"
                    class="tag gray"
                    @click="runForm.device_id = device.id"
                  >{{ device.name }}</text>
                </view>
              </view>
              <view class="form-field">
                <text class="form-label">指标</text>
                <input v-model="runForm.metric" class="input" />
              </view>
              <view class="form-field">
                <text class="form-label">当前值</text>
                <input v-model="runForm.value" type="digit" class="input" />
              </view>
              <view class="form-field full">
                <text class="form-label">告警描述</text>
                <input v-model="runForm.alarm" class="input" />
              </view>
              <view class="form-field full">
                <text class="form-label">检索问题</text>
                <input v-model="runForm.query" class="input" />
              </view>
            </view>
            <view style="margin-top: 14px">
              <wd-button type="primary" block :loading="running" @click="runScenario">运行 LangGraph 场景</wd-button>
            </view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">运行历史</view>
              <view class="section-note">{{ runs.length }} 次</view>
            </view>
            <view class="run-list">
              <view v-for="run in runs.slice(0, 6)" :key="run.id" class="run-row" @click="openRun(run)">
                <view class="item-title">{{ run.scenario_name }}</view>
                <view class="item-subtitle">{{ run.id }} · {{ formatTime(run.started_at) }}</view>
                <view class="item-meta">
                  <text class="tag" :class="run.status === 'success' ? 'green' : 'red'">{{ run.status }}</text>
                  <text class="tag gray">{{ run.trace.length }} 节点</text>
                </view>
              </view>
            </view>
          </view>
        </view>

        <view class="stack">
          <view class="glass-card card-pad" v-if="selectedScenario">
            <view class="section-title">
              <view>
                <view class="section-title-text">{{ selectedScenario.name }}</view>
                <view class="section-note">StateGraph 节点拓扑 / 条件路由</view>
              </view>
              <view class="tag violet">{{ selectedScenario.trigger_type }}</view>
            </view>
            <scroll-view scroll-x enhanced :show-scrollbar="false">
              <view class="flow-canvas">
                <view
                  v-for="node in selectedScenario.nodes"
                  :key="node.id"
                  class="flow-node"
                  :class="nodeState(node.id)"
                >
                  <view class="flow-type">{{ node.type }}</view>
                  <view class="flow-name">{{ node.name }}</view>
                  <view class="flow-meta">{{ node.id }}</view>
                </view>
              </view>
            </scroll-view>
            <view class="item-meta">
              <text v-for="edge in selectedScenario.edges" :key="`${edge.source}-${edge.target}-${edge.condition || 'default'}`" class="tag gray">
                {{ edge.source }} → {{ edge.target }} · {{ edgeLabel(edge) }}
              </text>
              <text v-if="!selectedScenario.edges.length" class="tag gray">未显式配置边：按节点顺序串联</text>
            </view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view>
                <view class="section-title-text">场景业务配置</view>
                <view class="section-note">节点 / 边 / 触发方式可持久化，保存后立即参与真实编译</view>
              </view>
              <view class="btn small secondary" @click="editorOpen = !editorOpen">{{ editorOpen ? '收起编辑器' : '打开编辑器' }}</view>
            </view>
            <template v-if="editorOpen">
              <view class="form-grid">
                <view class="form-field">
                  <text class="form-label">场景名称</text>
                  <input v-model="scenarioForm.name" class="input" />
                </view>
                <view class="form-field">
                  <text class="form-label">触发方式</text>
                  <view class="btn-row">
                    <view
                      v-for="item in ['manual', 'mqtt', 'schedule', 'http']"
                      :key="item"
                      class="btn small"
                      :class="scenarioForm.trigger_type === item ? '' : 'secondary'"
                      @click="scenarioForm.trigger_type = item"
                    >{{ item }}</view>
                  </view>
                </view>
                <view class="form-field full">
                  <text class="form-label">业务说明</text>
                  <textarea v-model="scenarioForm.description" class="textarea" style="min-height: 70px" />
                </view>
                <view class="form-field full">
                  <text class="form-label">节点定义 JSON（type/config 会映射为 LangGraph Node）</text>
                  <textarea v-model="scenarioForm.nodesText" class="textarea code-textarea" />
                </view>
                <view class="form-field full">
                  <text class="form-label">边定义 JSON（condition 会映射为条件路由）</text>
                  <textarea v-model="scenarioForm.edgesText" class="textarea code-textarea" style="min-height: 110px" />
                </view>
                <view class="form-field full">
                  <text class="form-label">扩展配置 JSON</text>
                  <textarea v-model="scenarioForm.configText" class="textarea code-textarea" style="min-height: 76px" />
                </view>
              </view>
              <view class="btn-row" style="margin-top: 14px">
                <wd-button size="small" type="primary" :loading="savingScenario" @click="saveScenario(false)">保存场景配置</wd-button>
                <wd-button size="small" type="info" plain @click="saveScenario(true)">复制为新场景</wd-button>
                <wd-button size="small" type="warning" plain @click="toggleScenarioEnabled">{{ scenarioForm.enabled ? '停用场景' : '启用场景' }}</wd-button>
                <wd-button size="small" type="info" plain @click="loadScenarioEditor">还原当前配置</wd-button>
              </view>
            </template>
            <view v-else class="item-subtitle">
              当前场景 {{ selectedScenario?.nodes.length || 0 }} 个节点、{{ selectedScenario?.edges.length || 0 }} 条边；打开编辑器可调整条件阈值、Prompt、MQTT Topic、REST 回调与动作链。
            </view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view>
                <view class="section-title-text">节点级执行轨迹</view>
                <view class="section-note">输入 / 输出 / 分支 / 耗时全量可观测</view>
              </view>
              <view v-if="selectedRun" class="tag" :class="selectedRun.status === 'success' ? 'green' : 'red'">{{ selectedRun.status }}</view>
            </view>
            <view v-if="!selectedRun" class="empty-state">运行一个场景后，这里会逐步展示 LangGraph 节点轨迹</view>
            <template v-else>
              <view class="item-subtitle" style="margin-bottom: 12px">
                {{ selectedRun.id }} · {{ formatTime(selectedRun.started_at) }} · {{ selectedRun.trace.length }} 个节点
              </view>
              <view>
                <view v-for="trace in visibleTrace" :key="trace.node_id" class="trace-item">
                  <view class="item-title">{{ trace.node_name }}</view>
                  <view class="item-meta">
                    <text class="tag violet">{{ trace.node_type }}</text>
                    <text class="tag" :class="trace.status === 'success' ? 'green' : 'red'">{{ trace.status }}</text>
                    <text class="tag gray">{{ trace.duration_ms }}ms</text>
                  </view>
                  <view class="trace-output">{{ pretty(trace.output) }}</view>
                </view>
              </view>
            </template>
          </view>

          <view v-if="selectedRun" class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">业务闭环输出</view>
              <view class="section-note">诊断 / 风险 / 工单 / MQTT / REST</view>
            </view>
            <view class="answer-box">{{ selectedRun.output.answer || '本次分支未生成诊断文本' }}</view>
            <view class="three-col" style="margin-top: 12px">
              <view class="capability-item">
                <view class="capability-area">风险评估</view>
                <view class="capability-text">等级 {{ selectedRun.output.risk?.level || '--' }} · 分数 {{ selectedRun.output.risk?.score || '--' }}</view>
              </view>
              <view class="capability-item">
                <view class="capability-area">工单闭环</view>
                <view class="capability-text">{{ selectedRun.output.work_order?.id || '普通告警，未创建工单' }}</view>
              </view>
              <view class="capability-item">
                <view class="capability-area">MQTT / REST</view>
                <view class="capability-text">
                  {{ selectedRun.output.mqtt_result?.topic || '未下发控制' }} · {{ selectedRun.output.http_callback?.mocked ? 'REST 回调已模拟' : 'REST 回调已调用' }}
                </view>
              </view>
            </view>
          </view>
        </view>
      </view>
    </view>
  </view>
</template>
