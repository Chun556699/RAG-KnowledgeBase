<script setup lang="ts">
import { computed, ref } from 'vue'
import { onHide, onLoad, onShow } from '@dcloudio/uni-app'
import AppNav from '@/components/AppNav.vue'
import TrendChart from '@/components/TrendChart.vue'
import { deviceIcon, formatTime, industrialApi, statusText, type CapabilityItem, type Overview } from '@/api/industrial'

const overview = ref<Overview | null>(null)
const capabilities = ref<CapabilityItem[]>([])
const loading = ref(true)
const simulating = ref(false)
const error = ref('')
let timer: number | undefined

const summary = computed(() => overview.value?.summary || {})
const devices = computed(() => overview.value?.devices || [])
const workOrders = computed(() => overview.value?.work_orders || [])
const events = computed(() => overview.value?.events || [])
const lines = computed(() => overview.value?.lines || [])
const vector = computed(() => overview.value?.vector || {})
const mqtt = computed(() => overview.value?.mqtt || {})

async function refresh(showLoading = false) {
  if (showLoading) loading.value = true
  error.value = ''
  try {
    const [overviewData, capabilityData] = await Promise.all([
      industrialApi.overview(),
      industrialApi.capabilities(),
    ])
    overview.value = overviewData
    capabilities.value = capabilityData
  } catch (err: any) {
    error.value = err?.message || '后端连接失败，请确认 FastAPI 已启动'
  } finally {
    loading.value = false
  }
}

async function simulate() {
  if (simulating.value) return
  simulating.value = true
  try {
    await industrialApi.simulateMqtt()
    await refresh()
    uni.showToast({ title: '已生成遥测', icon: 'success' })
  } catch (err: any) {
    uni.showToast({ title: err?.message || '模拟失败', icon: 'none' })
  } finally {
    simulating.value = false
  }
}


function statusClass(status: string) {
  return status
}

onLoad(() => refresh(true))
onShow(() => {
  timer = setInterval(() => refresh(false), 12000) as unknown as number
})
onHide(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <view class="app-shell">
    <AppNav active="dashboard" />
    <view class="page-content">
      <view class="hero-header">
        <view>
          <view class="kicker">INDUSTRIAL DATA CONTROL CENTER</view>
          <view class="hero-title">全链路工业数据管控大屏</view>
          <view class="hero-subtitle">
            设备接入、MQTT/REST 数据总线、RAG 知识库、LangGraph Agent 与工单闭环的统一态势视图。
          </view>
        </view>
        <view class="hero-actions">
          <view class="btn" :class="{ disabled: simulating }" @click="simulate">
            {{ simulating ? '生成中…' : '模拟 MQTT 遥测' }}
          </view>
          <view class="btn secondary" @click="refresh(true)">刷新大屏</view>
        </view>
      </view>

      <view v-if="error" class="glass-card card-pad" style="margin-bottom: 16px">
        <view class="item-title">连接异常</view>
        <view class="item-subtitle">{{ error }}</view>
      </view>
      <view v-if="loading && !overview" class="loading-shimmer" />

      <template v-else-if="overview">
        <view class="metric-grid">
          <view class="metric-card cyan">
            <view class="metric-label">接入设备</view>
            <view><text class="metric-value">{{ summary.device_total || 0 }}</text><text class="metric-unit">台</text></view>
            <view class="metric-foot">{{ summary.online || 0 }} 台在线 · {{ lines.length }} 条产线/区域</view>
          </view>
          <view class="metric-card warn">
            <view class="metric-label">预警设备</view>
            <view><text class="metric-value">{{ summary.warning || 0 }}</text><text class="metric-unit">台</text></view>
            <view class="metric-foot">严重 {{ summary.critical || 0 }} 台 · 平均健康 {{ summary.avg_health || 0 }}%</view>
          </view>
          <view class="metric-card bad">
            <view class="metric-label">最高温度</view>
            <view><text class="metric-value">{{ summary.max_temperature || 0 }}</text><text class="metric-unit">°C</text></view>
            <view class="metric-foot">规则引擎实时评估阈值</view>
          </view>
          <view class="metric-card good">
            <view class="metric-label">当前功率</view>
            <view><text class="metric-value">{{ summary.current_power_kw || 0 }}</text><text class="metric-unit">kW</text></view>
            <view class="metric-foot">能源网关 / 产线电表聚合</view>
          </view>
          <view class="metric-card violet">
            <view class="metric-label">知识向量</view>
            <view><text class="metric-value">{{ summary.indexed_vectors || 0 }}</text><text class="metric-unit">条</text></view>
            <view class="metric-foot">{{ vector.active || 'auto' }} 后端 · {{ summary.knowledge_docs || 0 }} 篇知识</view>
          </view>
          <view class="metric-card cyan">
            <view class="metric-label">Agent 成功率</view>
            <view><text class="metric-value">{{ summary.agent_success_rate || 100 }}</text><text class="metric-unit">%</text></view>
            <view class="metric-foot">{{ summary.run_total || 0 }} 次运行 · {{ summary.scenario_total || 0 }} 个场景</view>
          </view>
        </view>

        <view class="dashboard-grid">
          <view class="glass-card card-pad">
            <view class="section-title">
              <view>
                <view class="section-title-text">温度趋势 / 12 小时</view>
                <view class="section-note">uCharts 跨端图表 · 均值与峰值双序列</view>
              </view>
              <view class="legend-row">
                <text><text class="legend-dot" />均值</text>
                <text><text class="legend-dot orange" />峰值</text>
              </view>
            </view>
            <TrendChart :points="overview.temperature_series" type="area" />
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view>
                <view class="section-title-text">桥接与产线状态</view>
                <view class="section-note">MQTT / REST / 向量库运行状态</view>
              </view>
            </view>
            <view class="stack">
              <view class="device-row">
                <view class="device-icon">MQTT</view>
                <view>
                  <view class="item-title">MQTT 数据总线</view>
                  <view class="item-subtitle">{{ mqtt.host }}:{{ mqtt.port }} · {{ mqtt.topic_prefix }}/#</view>
                </view>
                <view class="tag" :class="mqtt.mode === 'real' ? 'green' : 'orange'">{{ mqtt.mode || 'simulated' }}</view>
              </view>
              <view class="device-row">
                <view class="device-icon">RAG</view>
                <view>
                  <view class="item-title">向量知识库</view>
                  <view class="item-subtitle">Chroma / Milvus / numpy 适配层</view>
                </view>
                <view class="tag violet">{{ vector.active || 'numpy' }}</view>
              </view>
              <view v-for="line in lines" :key="line.name" class="device-row">
                <view class="device-icon">LINE</view>
                <view>
                  <view class="item-title">{{ line.name }}</view>
                  <view class="item-subtitle">{{ line.devices }} 台设备 · {{ line.alarms }} 个告警</view>
                  <view class="progress-track" style="margin-top: 8px">
                    <view class="progress-fill" :style="{ width: `${line.avg_health}%` }" />
                  </view>
                </view>
                <view class="item-title">{{ line.avg_health }}%</view>
              </view>
            </view>
          </view>
        </view>

        <view class="dashboard-grid-3">
          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">关键设备</view>
              <view class="section-note">{{ devices.length }} 台</view>
            </view>
            <scroll-view scroll-y style="max-height: 430px">
              <view class="device-list">
                <view v-for="device in devices" :key="device.id" class="device-row">
                  <view class="device-icon">{{ deviceIcon(device.type) }}</view>
                  <view>
                    <view class="item-title">{{ device.name }}</view>
                    <view class="item-subtitle">{{ device.line }} · {{ device.location }}</view>
                    <view class="item-meta">
                      <text class="tag gray">健康 {{ device.health }}%</text>
                      <text class="tag gray">{{ device.firmware }}</text>
                    </view>
                  </view>
                  <view class="status-pill">
                    <view class="status-dot" :class="statusClass(device.status)" />
                    <text>{{ statusText(device.status) }}</text>
                  </view>
                </view>
              </view>
            </scroll-view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view>
                <view class="section-title-text">能耗功率趋势 / 12 小时</view>
                <view class="section-note">数据总线实时入库</view>
              </view>
              <view class="legend-row">
                <text><text class="legend-dot" />均值</text>
                <text><text class="legend-dot orange" />峰值</text>
              </view>
            </view>
            <TrendChart :points="overview.power_series" type="line" />
            <view class="section-title" style="margin-top: 14px">
              <view class="section-title-text">工单闭环</view>
              <view class="section-note">{{ summary.active_work_orders || 0 }} 个活跃</view>
            </view>
            <view class="order-list">
              <view v-for="order in workOrders.slice(0, 3)" :key="order.id" class="order-row">
                <view class="item-title">{{ order.title }}</view>
                <view class="item-meta">
                  <text class="tag" :class="order.priority === 'urgent' ? 'red' : order.priority === 'high' ? 'orange' : 'gray'">{{ statusText(order.priority) }}</text>
                  <text class="tag green">{{ statusText(order.status) }}</text>
                  <text class="tag gray">{{ order.assignee }}</text>
                </view>
              </view>
            </view>
          </view>

          <view class="glass-card card-pad">
            <view class="section-title">
              <view class="section-title-text">实时事件流</view>
              <view class="section-note">MQTT / REST / Agent</view>
            </view>
            <scroll-view scroll-y style="max-height: 430px">
              <view class="event-list">
                <view v-for="event in events" :key="event.id" class="event-row">
                  <view class="item-meta" style="margin-top: 0; margin-bottom: 5px">
                    <text class="tag" :class="event.level === 'critical' || event.level === 'error' ? 'red' : event.level === 'warning' ? 'orange' : 'green'">{{ event.level }}</text>
                    <text class="tag gray">{{ event.source }}</text>
                    <text class="item-subtitle">{{ formatTime(event.created_at) }}</text>
                  </view>
                  <view class="item-title" style="font-size: 12px">{{ event.message }}</view>
                </view>
              </view>
            </scroll-view>
          </view>
        </view>

        <view class="glass-card card-pad" style="margin-top: 16px">
          <view class="section-title">
            <view>
              <view class="section-title-text">岗位技术栈覆盖证明</view>
              <view class="section-note">每一项均有可调用 API / 页面 / 测试佐证</view>
            </view>
          </view>
          <view class="capability-grid">
            <view v-for="item in capabilities.slice(0, 6)" :key="item.area" class="capability-item">
              <view class="capability-area">{{ item.area }}</view>
              <view class="capability-text">{{ item.implementation }}</view>
              <view class="item-meta"><text class="tag violet">{{ item.proof_endpoint }}</text></view>
            </view>
          </view>
        </view>
      </template>
    </view>
  </view>
</template>
