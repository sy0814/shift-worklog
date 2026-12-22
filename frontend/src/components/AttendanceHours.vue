<script setup>
import { computed } from 'vue'
import HoursTemplates from './HoursTemplates.vue'
import { splitHours } from '../cycle'
import { ElButton, ElInput } from 'element-plus'
import { useI18n } from 'vue-i18n'

const ranges = defineModel({ type: Array, required: true })
const { t } = useI18n()
const hours = computed(() => ranges.value.every(([a, b]) => a && b)
  ? ranges.value.map(pair => pair.join('-')).join(',') : '')
function apply(hours) {
  ranges.value = splitHours(hours).map(([a, b]) => [a, b === '24:00' ? '00:00' : b])
}
</script>

<template>
  <div style="width: 100%">
    <HoursTemplates :hours="hours" @apply="apply" />
    <div v-for="(pair, i) in ranges" :key="i" class="range">
      <el-input v-model="pair[0]" type="time" />
      <span>–</span>
      <el-input v-model="pair[1]" type="time" />
      <el-button v-if="ranges.length > 1" link type="danger" @click="ranges.splice(i, 1)">✕</el-button>
    </div>
    <el-button v-if="ranges.length < 4" size="small" @click="ranges.push(['', ''])">+ {{ t('cyc.addRange') }}</el-button>
    <div class="muted small">{{ t('cyc.hoursHint') }}</div>
  </div>
</template>

<style scoped>
.range { display: flex; align-items: center; gap: 6px; margin: 6px 0; max-width: 310px; }
.range .el-input { min-width: 0; }
</style>
