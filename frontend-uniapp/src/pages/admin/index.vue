<script setup lang="ts">
import { computed, ref } from 'vue'
import { onLoad } from '@dcloudio/uni-app'
import AppNav from '@/components/AppNav.vue'
import {
  deviceIcon,
  industrialApi,
  statusText,
  type Device,
  type WorkOrder,
} from '@/api/industrial'

const activeTab = ref<'devices' | 'orders' | 'integration'>('devices')
const devices = ref<Device[]>([])
const orders = ref<WorkOrder[]>([])
const loading = ref(true)
const saving = ref(false)
const error = ref('')

const deviceForm = ref({
  name: 'AGV-06 智能搬运机器人',
  type: 'robot',
  line: 'B线',
  location: '物流缓存区 B-06',
  status: 'online',
  health: 92,
  firmware: 'AGV-OS 1.4.0',
})

const orderForm = ref({
  title: '夜班巡检：输送线异响复核',
  device_id: '',
  type: 'inspection',
  priority: 'medium',
  assignee: '巡检一组',
  description: '根据移动巡检反馈复核输送线驱动电机与链条张紧状态。',
})

const reportForm = ref({
  source: 'MES-DEMO',
  device_id: '',
  temperature: 71.5,
  vibration: 2.8,
  power: 16.4,
})

const deviceOptions = computed(() => devices.value.map((d) => ({ label: d.name, value: d.id })))

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const [deviceData, orderData] = await Promise.all([
      industrialApi.devices(),
      industrialApi.workOrders(),
    ])
    devices.value = deviceData
    orders.value = orderData
    if (!orderForm.value.device_id && deviceData[0]) orderForm.value.device_id = deviceData[0].id
    if (!reportForm.value.device_id && deviceData[0]) reportForm.value.device_id = deviceData[0].id
  } catch (err: any) {
    error.value = err?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

async function submitDevice() {
  saving.value = true
  try {
    await industrialApi.createDevice({ ...deviceForm.value, metadata: { source: 'uniapp-admin' } } as any)
    uni.showToast({ title: '设备已创建', icon: 'success' })
    await refresh()
  } catch (err: any) {
    uni.showToast({ title: err?.message || '创建失败', icon: 'none' })
  } finally {
    saving.value = false
  }
}

async function cycleDeviceStatus(device: Device) {
  const order = ['online', 'warning', 'critical', 'offline']
  const next = order[(order.indexOf(device.status) + 1) % order.length]
  await industrialApi.updateDevice(device.id, { status: next as any })
  await refresh()
}

async function improveHealth(device: Device) {
  await industrialApi.updateDevice(device.id, { health: Math.min(100, device.health + 5) })
  await refresh()
}

async function removeDevice(device: Device) {
  await industrialApi.deleteDevice(device.id)
  uni.showToast({ title: '设备已删除', icon: 'success' })
  await refresh()
}

async function submitOrder() {
  saving.value = true
  try {
    await industrialApi.createWorkOrder({ ...orderForm.value, status: 'open' } as any)
    uni.showToast({ title: '工单已创建', icon: 'success' })
    await refresh()
  } catch (err: any) {
    uni.showToast({ title: err?.message || '创建失败', icon: 'none' })
  } finally {
    saving.value = false
  }
}

async function advanceOrder(order: WorkOrder) {
  const next = order.status === 'open' ? 'in_progress' : order.status === 'in_progress' ? 'done' : 'open'
  await industrialApi.updateWorkOrder(order.id, { status: next as any })
  await refresh()
}

async function removeOrder(order: WorkOrder) {
  await industrialApi.deleteWorkOrder(order.id)
  await refresh()
}

async function submitReport() {
  try {
    const result: any = await industrialApi.httpReport({
      source: reportForm.value.source,
      payload: {
        device_id: reportForm.value.device_id,
        metrics: {
          temperature: Number(reportForm.value.temperature),
          vibration: Number(reportForm.value.vibration),
          power: Number(reportForm.value.power),
        },
        units: { temperature: '°C', vibration: 'mm/s', power: 'kW' },
      },
    })
    uni.showToast({ title: `入库 ${result.ingested_metrics || 0} 项`, icon: 'success' })
  } catch (err: any) {
    uni.showToast({ title: err?.message || '上报失败', icon: 'none' })
  }
}

function priorityClass(priority: string) {
  return priority === 'urgent' ? 'red' : priority === 'high' ? 'orange' : priority === 'medium' ? 'violet' : 'gray'
}


onLoad(refresh)
</script>

<template>
  <view class="app-shell">
    <AppNav active="admin" />
    <view class="page-content">
      <view class="hero-header">
        <view>
          <view class="kicker">ADMIN CONSOLE</view>
          <view class="hero-title">工业资源管理后台</view>
          <view class="hero-subtitle">真实 CRUD、REST 联调、数据上报与业务状态维护，覆盖岗位要求的应用层开发全流程。</view>
        </view>
        <view class="hero-actions">
          <view class="btn secondary" @click="refresh">重新加载</view>
        </view>
      </view>

      <view class="btn-row" style="margin-bottom: 16px">
        <view class="btn small" :class="activeTab === 'devices' ? '' : 'secondary'" @click="activeTab = 'devices'">设备台账</view>
        <view class="btn small" :class="activeTab === 'orders' ? '' : 'secondary'" @click="activeTab = 'orders'">工单管理</view>
        <view class="btn small" :class="activeTab === 'integration' ? '' : 'secondary'" @click="activeTab = 'integration'">REST 对接</view>
      </view>

      <view v-if="error" class="glass-card card-pad" style="margin-bottom: 16px">{{ error }}</view>
      <view v-if="loading" class="loading-shimmer" />

      <view v-else-if="activeTab === 'devices'" class="split-layout">
        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">新增设备</view>
            <view class="section-note">FastAPI CRUD</view>
          </view>
          <view class="form-grid">
            <view class="form-field full">
              <text class="form-label">设备名称</text>
              <input v-model="deviceForm.name" class="input" placeholder="设备名称" />
            </view>
            <view class="form-field">
              <text class="form-label">类型</text>
              <input v-model="deviceForm.type" class="input" placeholder="cnc/robot/compressor" />
            </view>
            <view class="form-field">
              <text class="form-label">产线</text>
              <input v-model="deviceForm.line" class="input" placeholder="A线" />
            </view>
            <view class="form-field full">
              <text class="form-label">位置</text>
              <input v-model="deviceForm.location" class="input" placeholder="车间 / 工位" />
            </view>
            <view class="form-field">
              <text class="form-label">健康度</text>
              <input v-model="deviceForm.health" type="number" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">固件</text>
              <input v-model="deviceForm.firmware" class="input" />
            </view>
          </view>
          <view style="margin-top: 14px">
            <wd-button type="primary" block :loading="saving" @click="submitDevice">创建设备</wd-button>
          </view>
        </view>

        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">设备台账</view>
            <view class="section-note">{{ devices.length }} 台设备</view>
          </view>
          <view class="device-list">
            <view v-for="device in devices" :key="device.id" class="device-row">
              <view class="device-icon">{{ deviceIcon(device.type) }}</view>
              <view>
                <view class="item-title">{{ device.name }}</view>
                <view class="item-subtitle">{{ device.id }} · {{ device.mqtt_topic }}</view>
                <view class="item-meta">
                  <text class="tag gray">{{ device.type }}</text>
                  <text class="tag gray">{{ device.line }}</text>
                  <text class="tag" :class="device.status === 'critical' ? 'red' : device.status === 'warning' ? 'orange' : 'green'">{{ statusText(device.status) }}</text>
                  <text class="tag violet">健康 {{ device.health }}%</text>
                </view>
              </view>
              <view class="btn-row" style="justify-content: flex-end">
                <view class="btn small secondary" @click="cycleDeviceStatus(device)">切换状态</view>
                <view class="btn small success" @click="improveHealth(device)">健康 +5</view>
                <view class="btn small danger" @click="removeDevice(device)">删除</view>
              </view>
            </view>
          </view>
        </view>
      </view>

      <view v-else-if="activeTab === 'orders'" class="split-layout">
        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">创建工单</view>
            <view class="section-note">业务闭环</view>
          </view>
          <view class="form-grid">
            <view class="form-field full">
              <text class="form-label">标题</text>
              <input v-model="orderForm.title" class="input" />
            </view>
            <view class="form-field full">
              <text class="form-label">设备（可输入设备 ID）</text>
              <input v-model="orderForm.device_id" class="input" placeholder="选择或粘贴设备 ID" />
              <view class="item-meta">
                <text v-for="item in deviceOptions.slice(0, 3)" :key="item.value" class="tag gray" @click="orderForm.device_id = item.value">{{ item.label }}</text>
              </view>
            </view>
            <view class="form-field">
              <text class="form-label">类型</text>
              <input v-model="orderForm.type" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">优先级</text>
              <input v-model="orderForm.priority" class="input" placeholder="low/medium/high/urgent" />
            </view>
            <view class="form-field full">
              <text class="form-label">责任人</text>
              <input v-model="orderForm.assignee" class="input" />
            </view>
            <view class="form-field full">
              <text class="form-label">描述</text>
              <textarea v-model="orderForm.description" class="textarea" />
            </view>
          </view>
          <view style="margin-top: 14px">
            <wd-button type="primary" block :loading="saving" @click="submitOrder">创建工单</wd-button>
          </view>
        </view>

        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">工单流转</view>
            <view class="section-note">{{ orders.length }} 个工单</view>
          </view>
          <view class="order-list">
            <view v-for="order in orders" :key="order.id" class="order-row">
              <view class="item-title">{{ order.title }}</view>
              <view class="item-subtitle">{{ order.description }}</view>
              <view class="item-meta">
                <text class="tag" :class="priorityClass(order.priority)">{{ statusText(order.priority) }}</text>
                <text class="tag green">{{ statusText(order.status) }}</text>
                <text class="tag gray">{{ order.assignee }}</text>
                <text class="tag gray">{{ order.device_id || '未关联设备' }}</text>
              </view>
              <view class="btn-row" style="margin-top: 10px">
                <view class="btn small secondary" @click="advanceOrder(order)">推进状态</view>
                <view class="btn small danger" @click="removeOrder(order)">删除</view>
              </view>
            </view>
          </view>
        </view>
      </view>

      <view v-else class="two-col">
        <view class="glass-card card-pad">
          <view class="section-title">
            <view>
              <view class="section-title-text">标准 REST 数据上报</view>
              <view class="section-note">POST /api/industrial/integrations/http-report</view>
            </view>
          </view>
          <view class="form-grid">
            <view class="form-field">
              <text class="form-label">来源系统</text>
              <input v-model="reportForm.source" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">设备 ID</text>
              <input v-model="reportForm.device_id" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">温度 °C</text>
              <input v-model="reportForm.temperature" type="digit" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">振动 mm/s</text>
              <input v-model="reportForm.vibration" type="digit" class="input" />
            </view>
            <view class="form-field">
              <text class="form-label">功率 kW</text>
              <input v-model="reportForm.power" type="digit" class="input" />
            </view>
          </view>
          <view style="margin-top: 14px">
            <wd-button type="success" block @click="submitReport">上报到数据总线</wd-button>
          </view>
        </view>
        <view class="glass-card card-pad">
          <view class="section-title">
            <view class="section-title-text">接口契约示例</view>
            <view class="section-note">可直接用于联调</view>
          </view>
          <view class="code-box">POST /api/industrial/integrations/http-report
{
  "source": "MES-DEMO",
  "payload": {
    "device_id": "{{ reportForm.device_id || 'dev-xxx' }}",
    "metrics": {
      "temperature": {{ reportForm.temperature }},
      "vibration": {{ reportForm.vibration }},
      "power": {{ reportForm.power }}
    },
    "units": {
      "temperature": "°C",
      "vibration": "mm/s",
      "power": "kW"
    }
  }
}</view>
          <view class="item-subtitle" style="margin-top: 12px">
            服务端会将 REST 报文统一写入数据总线事件，并拆解 metrics 入库为遥测点；大屏下一次轮询即可看到趋势变化。
          </view>
        </view>
      </view>
    </view>
  </view>
</template>
