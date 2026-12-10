<script setup lang="ts">
defineProps<{ active: string }>()

const items = [
  { key: 'dashboard', label: '数据大屏', path: '/pages/dashboard/index' },
  { key: 'admin', label: '管理后台', path: '/pages/admin/index' },
  { key: 'agent', label: 'Agent 编排', path: '/pages/agent/index' },
  { key: 'knowledge', label: 'RAG 知识库', path: '/pages/knowledge/index' },
  { key: 'mobile', label: '移动巡检', path: '/pages/mobile/index' },
]

function go(path: string) {
  uni.reLaunch({ url: path })
}
</script>

<template>
  <view class="app-nav">
    <view class="nav-inner">
      <view class="nav-logo">
        <view class="logo-mark">M</view>
        <view>
          <text class="logo-title">MACC 工业智能体</text>
          <text class="logo-subtitle">Multi-Agent Control Center</text>
        </view>
      </view>
      <view class="nav-links">
        <view
          v-for="item in items"
          :key="item.key"
          class="nav-link"
          :class="{ active: active === item.key }"
          @click="go(item.path)"
        >
          {{ item.label }}
        </view>
      </view>
      <view class="nav-status">
        <view class="pulse-dot" />
        <text>实时数据总线</text>
      </view>
    </view>
  </view>
</template>
