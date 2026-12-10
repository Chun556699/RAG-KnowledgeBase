<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  title?: string
  points: Array<{ time: string; avg: number; max: number }>
  type?: 'line' | 'area' | 'column'
}>()

const chartData = computed(() => ({
  categories: props.points.map((p) => p.time),
  series: [
    { name: 'Avg', data: props.points.map((p) => p.avg) },
    { name: 'Peak', data: props.points.map((p) => p.max) },
  ],
}))

const opts = {
  color: ['#31E7FF', '#FFD166'],
  padding: [12, 12, 8, 8],
  enableScroll: false,
  legend: { show: true, position: 'top', fontColor: '#7f9cc2' },
  xAxis: {
    fontColor: '#6687ae',
    fontSize: 10,
    itemCount: 5,
    scrollShow: false,
  },
  yAxis: {
    fontColor: '#6687ae',
    fontSize: 10,
    splitLine: { show: true, lineColor: 'rgba(101,180,255,.12)' },
  },
  extra: {
    line: { type: 'curve', width: 2 },
    area: { type: 'curve', width: 2, opacity: 0.22 },
    column: { width: 8 },
  },
}
</script>

<template>
  <view v-if="points.length" class="chart-box">
    <qiun-data-charts
      :type="type || 'area'"
      :chartData="chartData"
      :opts="opts"
      background="none"
      canvas2d
      :ontouch="true"
    />
  </view>
  <view v-else class="empty-state">暂无趋势数据</view>
</template>
