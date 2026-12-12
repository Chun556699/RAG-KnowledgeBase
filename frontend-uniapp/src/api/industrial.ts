/**
 * 工业 MACC Demo API 客户端。
 * 使用 uni.request 而不是浏览器 fetch，保持 H5 / App / 小程序多端一致。
 */

export interface Device {
  id: string
  name: string
  type: string
  line: string
  location: string
  status: 'online' | 'warning' | 'critical' | 'offline'
  health: number
  firmware: string
  mqtt_topic: string
  metadata: Record<string, any>
  created_at: number
  updated_at: number
}

export interface WorkOrder {
  id: string
  title: string
  device_id?: string
  type: string
  priority: 'low' | 'medium' | 'high' | 'urgent'
  status: 'open' | 'in_progress' | 'done' | 'cancelled'
  assignee: string
  description: string
  created_at: number
  updated_at: number
}

export interface KnowledgeDoc {
  id: string
  title: string
  category: string
  content: string
  tags: string[]
  indexed: boolean
  vector_backend: string
  created_at: number
  updated_at: number
}

export interface WorkflowNode {
  id: string
  type: string
  name: string
  config: Record<string, any>
}

export interface WorkflowEdge {
  source: string
  target: string
  condition?: string | null
}

export interface Scenario {
  id: string
  name: string
  description: string
  trigger_type: string
  enabled: boolean
  nodes: WorkflowNode[]
  edges: WorkflowEdge[]
  config: Record<string, any>
  created_at: number
  updated_at: number
}

export interface NodeTrace {
  node_id: string
  node_name: string
  node_type: string
  status: string
  input: Record<string, any>
  output: Record<string, any>
  duration_ms: number
}

export interface ScenarioRun {
  id: string
  scenario_id: string
  scenario_name: string
  status: string
  input: Record<string, any>
  output: Record<string, any>
  trace: NodeTrace[]
  started_at: number
  finished_at: number
}

export interface KnowledgeHit {
  doc_id: string
  title: string
  category: string
  content: string
  score: number
  backend: string
}

export interface RagQueryResponse {
  query: string
  answer: string
  prompt: string
  hits: KnowledgeHit[]
  backend: string
  fallback_used: boolean
  llm_mode: 'real_llm' | 'offline_mock' | string
}

export interface BusEvent {
  id: number
  level: string
  source: string
  message: string
  payload: Record<string, any>
  created_at: number
}

export interface CapabilityItem {
  area: string
  requirement: string
  implementation: string
  proof_endpoint: string
}

export interface Overview {
  summary: Record<string, any>
  status_counts: Record<string, number>
  lines: Array<Record<string, any>>
  temperature_series: Array<{ time: string; avg: number; max: number }>
  power_series: Array<{ time: string; avg: number; max: number }>
  devices: Device[]
  latest_metrics: Record<string, any>
  work_orders: WorkOrder[]
  events: BusEvent[]
  vector: Record<string, any>
  mqtt: Record<string, any>
}

const envApiBase = (import.meta as any).env?.VITE_API_BASE
const isH5DevServer = typeof window !== 'undefined' && ['5173', '5174'].includes(window.location.port)
// 开发模式按当前访问主机推导后端地址：本机是 localhost，局域网手机/平板访问 PC IP 时也能联通。
const devApiBase = typeof window !== 'undefined' ? `http://${window.location.hostname}:8000` : 'http://localhost:8000'
const API_BASE = envApiBase || (isH5DevServer
  ? devApiBase
  : typeof window === 'undefined'
    ? 'http://localhost:8000'
    : window.location.origin)

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  data?: any
}

function validationMessage(item: any): string {
  const rawValue = item?.msg || item?.message || JSON.stringify(item)
  const raw = typeof rawValue === 'string' ? rawValue : JSON.stringify(rawValue)
  let msg = raw
  if (raw === 'Field required') msg = '必填'
  if (raw.includes('at least 1 character')) msg = '不能为空'
  const location = Array.isArray(item?.loc) ? item.loc.filter((part: any) => part !== 'body').join('.') : ''
  return location ? `${location}: ${msg}` : msg
}

function errorDetailMessage(detail: any, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map(validationMessage).join('；')
  if (detail && typeof detail === 'object') return validationMessage(detail)
  return fallback
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return new Promise((resolve, reject) => {
    uni.request({
      url: `${API_BASE}${path}`,
      method: options.method || 'GET',
      data: options.data,
      timeout: 15000,
      header: { 'content-type': 'application/json' },
      success: (res) => {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data as T)
        } else {
          const detail = (res.data as any)?.detail || (res.data as any)?.message
          reject(new Error(errorDetailMessage(detail, `HTTP ${res.statusCode}`)))
        }
      },
      fail: (err) => reject(new Error(err.errMsg || '网络请求失败')),
    })
  })
}

export const industrialApi = {
  overview: () => api<Overview>('/api/industrial/overview'),
  capabilities: () => api<CapabilityItem[]>('/api/industrial/capabilities'),
  devices: () => api<Device[]>('/api/industrial/devices'),
  createDevice: (data: Partial<Device>) => api<Device>('/api/industrial/devices', { method: 'POST', data }),
  updateDevice: (id: string, data: Partial<Device>) => api<Device>(`/api/industrial/devices/${id}`, { method: 'PUT', data }),
  deleteDevice: (id: string) => api(`/api/industrial/devices/${id}`, { method: 'DELETE' }),
  addTelemetry: (id: string, data: Record<string, any>) => api(`/api/industrial/devices/${id}/telemetry`, { method: 'POST', data }),
  workOrders: () => api<WorkOrder[]>('/api/industrial/work-orders'),
  createWorkOrder: (data: Partial<WorkOrder>) => api<WorkOrder>('/api/industrial/work-orders', { method: 'POST', data }),
  updateWorkOrder: (id: string, data: Partial<WorkOrder>) => api<WorkOrder>(`/api/industrial/work-orders/${id}`, { method: 'PUT', data }),
  deleteWorkOrder: (id: string) => api(`/api/industrial/work-orders/${id}`, { method: 'DELETE' }),
  knowledgeDocs: () => api<KnowledgeDoc[]>('/api/industrial/knowledge-docs'),
  createKnowledgeDoc: (data: Partial<KnowledgeDoc>) => api<KnowledgeDoc>('/api/industrial/knowledge-docs', { method: 'POST', data }),
  updateKnowledgeDoc: (id: string, data: Partial<KnowledgeDoc>) => api<KnowledgeDoc>(`/api/industrial/knowledge-docs/${id}`, { method: 'PUT', data }),
  deleteKnowledgeDoc: (id: string) => api(`/api/industrial/knowledge-docs/${id}`, { method: 'DELETE' }),
  reindexKnowledge: () => api('/api/industrial/knowledge-docs/reindex', { method: 'POST', data: {} }),
  ragQuery: (data: { query: string; top_k?: number; backend?: string; prompt_template?: string; use_real_llm?: boolean }) =>
    api<RagQueryResponse>('/api/industrial/rag/query', { method: 'POST', data }),
  scenarios: () => api<Scenario[]>('/api/industrial/scenarios'),
  createScenario: (data: Partial<Scenario>) => api<Scenario>('/api/industrial/scenarios', { method: 'POST', data }),
  updateScenario: (id: string, data: Partial<Scenario>) => api<Scenario>(`/api/industrial/scenarios/${id}`, { method: 'PUT', data }),
  deleteScenario: (id: string) => api(`/api/industrial/scenarios/${id}`, { method: 'DELETE' }),
  runScenario: (id: string, input: Record<string, any>) =>
    api<ScenarioRun>(`/api/industrial/scenarios/${id}/run`, { method: 'POST', data: { input } }),
  runs: () => api<ScenarioRun[]>('/api/industrial/runs'),
  simulateMqtt: () => api('/api/industrial/mqtt/simulate', { method: 'POST', data: {} }),
  mqttStatus: () => api('/api/industrial/mqtt/status'),
  vectorStatus: () => api<Record<string, any>>('/api/industrial/vector-status'),
  httpReport: (data: Record<string, any>) => api('/api/industrial/integrations/http-report', { method: 'POST', data }),
}

export function formatTime(ts?: number): string {
  if (!ts) return '--'
  const d = new Date(ts * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

const DEVICE_ICONS: Record<string, string> = {
  cnc: 'CNC',
  robot: 'RBT',
  compressor: 'AIR',
  conveyor: 'CNV',
  energy: 'PWR',
}

export function deviceIcon(type: string): string {
  return DEVICE_ICONS[type] || 'EQ'
}

export function statusText(status: string): string {
  return {
    online: '在线',
    warning: '预警',
    critical: '严重',
    offline: '离线',
    open: '待处理',
    in_progress: '处理中',
    done: '已完成',
    cancelled: '已取消',
    urgent: '紧急',
    high: '高',
    medium: '中',
    low: '低',
  }[status] || status
}
