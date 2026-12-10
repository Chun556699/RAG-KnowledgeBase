<script setup lang="ts">
import { computed, ref } from 'vue'
import { onLoad } from '@dcloudio/uni-app'
import AppNav from '@/components/AppNav.vue'
import {
  deviceIcon,
  industrialApi,
  statusText,
  type Device,
  type Scenario,
  type WorkOrder,
} from '@/api/industrial'

const devices = ref<Device[]>([])
const orders = ref<WorkOrder[]>([])
const scenarios = ref<Scenario[]>([])
const selectedDeviceId = ref('')
const metric = ref('temperature')
// 默认给出一个超过高风险阈值的温度，便于一键演示完整「告警→诊断→工单→MQTT/REST」闭环。
const value = ref(86.0)
const note = ref('现场听到轻微异响，温度高于班组经验值。')
const loading = ref(true)
const submitting = ref(false)

const selectedDevice = computed(() => devices.value.find((d) => d.id === selectedDeviceId.value) || devices.value[0])
const openOrders = computed(() => orders.value.filter((o) => o.status !== 'done' && o.status !== 'cancelled'))
const healthColor = computed(() => {
  const health = selectedDevice.value?.health || 0
  return health >= 85 ? '#42f5b3' : health >= 70 ? '#ffd166' : '#ff6b7a'
})

async function refresh() {
  loading.value = true
  try {
    const [deviceData, orderData, scenarioData] = await Promise.all([
      industrialApi.devices(),
      industrialApi.workOrders(),
      industrialApi.scenarios(),
    ])
    devices.value = deviceData
    orders.value = orderData
    scenarios.value = scenarioData
    if (!selectedDeviceId.value && deviceData[0]) selectedDeviceId.value = deviceData[0].id
  } finally {
    loading.value = false
  }
}

function scanDevice() {
  uni.scanCode({
    success: (res) => {
      if (res.result) {
        selectedDeviceId.value = res.result.replace(/.*(dev-[a-z0-9]+).*/, '$1')
        uni.showToast({ title: '已识别设备', icon: 'success' })
      }
    },
    fail: () => {
      uni.showToast({ title: 'H5 环境不支持扫码，可手动选择', icon: 'none' })
    },
  })
}

async function submitInspection() {
  const device = selectedDevice.value
  if (!device || submitting.value) return
  submitting.value = true
  try {
    await industrialApi.addTelemetry(device.id, {
      metric: metric.value,
      value: Number(value.value),
      unit: metric.value === 'temperature' ? '°C' : metric.value === 'vibration' ? 'mm/s' : 'kW',
    })
    const scenario = scenarios.value[0]
    if (scenario) {
      await industrialApi.runScenario(scenario.id, {
        device_id: device.id,
        device_name: device.name,
        metric: metric.value,
        value: Number(value.value),
        alarm: note.value,
        query: `${device.name} ${metric.value} 异常怎么办`,
      })
    }
    uni.showToast({ title: '巡检闭环完成', icon: 'success' })
    await refresh()
  } catch (err: any) {
    uni.showToast({ title: err?.message || '提交失败', icon: 'none' })
  } finally {
    submitting.value = false
  }
}

async function closeOrder(order: WorkOrder) {
  await industrialApi.updateWorkOrder(order.id, { status: 'done' })
  uni.showToast({ title: '工单已完成', icon: 'success' })
  await refresh()
}


onLoad(refresh)
</script>

<template>
  <view class="app-shell">
    <AppNav active="mobile" />
    <view class="page-content">
      <view class="hero-header mobile-frame">
        <view>
          <view class="kicker">UNIAPP MOBILE FIELD APP</view>
          <view class="hero-title">移动巡检与现场闭环</view>
          <view class="hero-subtitle">同一套 Vue3/uni-app 代码适配 H5、App 与小程序；现场上报遥测后自动触发 MACC 场景。</view>
        </view>
      </view>

      <view class="mobile-frame stack">
        <view class="mobile-card-hero">
          <view class="kicker">CURRENT ASSET</view>
          <view class="hero-title" style="font-size: 24px">{{ selectedDevice?.name || '选择设备' }}</view>
          <view class="item-subtitle">{{ selectedDevice?.line || '--' }} · {{ selectedDevice?.location || '--' }}</view>
          <view style="display:flex; align-items:center; gap:18px; margin-top: 20px">
            <view>
              <view class="metric-value" :style="{ color: healthColor, fontSize: '42px' }">{{ selectedDevice?.health || 0 }}%</view>
              <view class="metric-label">设备健康度</view>
            </view>
            <view style="flex: 1">
              <view class="progress-track"><view class="progress-fill" :style="{ width: `${selectedDevice?.health || 0}%` }" /></view>
              <view class="item-meta" style="margin-top: 12px">
                <text class="tag" :class="selectedDevice?.status === 'critical' ? 'red' : selectedDevice?.status === 'warning' ? 'orange' : 'green'">{{ statusText(selectedDevice?.status || 'online') }}</text>
                <text class="tag gray">{{ selectedDevice?.firmware || '--' }}</text>
              </view>
            </view>
          </view>
        </view>

        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">选择 / 扫码设备</view>
            <view class="section-note">多端能力</view>
          </view>
          <view class="btn-row" style="margin-bottom: 12px">
            <wd-button size="small" type="primary" plain @click="scanDevice">扫码绑定</wd-button>
            <wd-button size="small" type="info" plain @click="refresh">刷新</wd-button>
          </view>
          <view class="device-list">
            <view
              v-for="device in devices"
              :key="device.id"
              class="device-row"
              :style="{ borderColor: selectedDevice?.id === device.id ? 'rgba(49,231,255,.55)' : 'rgba(101,180,255,.12)' }"
              @click="selectedDeviceId = device.id"
            >
              <view class="device-icon">{{ deviceIcon(device.type) }}</view>
              <view>
                <view class="item-title">{{ device.name }}</view>
                <view class="item-subtitle">{{ device.id }}</view>
              </view>
              <view class="status-pill"><view class="status-dot" :class="device.status" /><text>{{ statusText(device.status) }}</text></view>
            </view>
          </view>
        </view>

        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">现场异常上报</view>
            <view class="section-note">REST → 数据总线 → Agent</view>
          </view>
          <view class="form-grid" style="grid-template-columns: 1fr">
            <view class="form-field">
              <text class="form-label">指标</text>
              <view class="btn-row">
                <view v-for="item in ['temperature', 'vibration', 'power']" :key="item" class="btn small" :class="metric === item ? '' : 'secondary'" @click="metric = item">{{ item }}</view>
              </view>
            </view>
            <view class="form-field">
              <text class="form-label">测量值</text>
              <input v-model="value" type="digit" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">现场备注</text>
              <textarea v-model="note" class="textarea" />
            </view>
          </view>
          <view style="margin-top: 14px">
            <wd-button type="primary" block :loading="submitting" @click="submitInspection">上报并触发智能体诊断</wd-button>
          </view>
          <view class="item-subtitle" style="margin-top: 10px">
            完成后会自动写入遥测、执行「设备异常诊断与工单闭环」场景，必要时生成工单并下发 MQTT 巡检指令。
          </view>
        </view>

        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">我的现场工单</view>
            <view class="section-note">{{ openOrders.length }} 个待闭环</view>
          </view>
          <view v-if="!openOrders.length" class="empty-state">暂无待处理工单</view>
          <view class="order-list">
            <view v-for="order in openOrders.slice(0, 5)" :key="order.id" class="order-row">
              <view class="item-title">{{ order.title }}</view>
              <view class="item-subtitle">{{ order.description }}</view>
              <view class="item-meta">
                <text class="tag" :class="order.priority === 'urgent' ? 'red' : order.priority === 'high' ? 'orange' : 'gray'">{{ statusText(order.priority) }}</text>
                <text class="tag green">{{ statusText(order.status) }}</text>
                <text class="tag gray">{{ order.assignee }}</text>
              </view>
              <view class="btn-row" style="margin-top: 10px">
                <view class="btn small success" @click="closeOrder(order)">现场确认完成</view>
              </view>
            </view>
          </view>
        </view>
      </view>
    </view>
  </view>
</template>
