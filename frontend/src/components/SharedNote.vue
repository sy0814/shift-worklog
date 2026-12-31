<script setup>
// 多个车间共用的设置：提醒「改了所有车间都会变」；只有一个车间时不显示。
// 每个厂各一份的设置（班次时间、节假日、未闭环警示）传 plant = 接口返回的 plant_id，写明改的是哪个厂；没读到时先空着占位
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { localName } from '../i18n'
import { useAuth } from '../stores/auth'

const props = defineProps({ plant: { type: Number, default: undefined } })
const { t } = useI18n()
const auth = useAuth()
const text = computed(() => {
  if (props.plant === undefined) return t('dept.sharedNote')
  const p = auth.plants.find((x) => x.id === props.plant)
  return p ? t('dept.plantNote', { p: localName(p) }) : '\u00a0'
})
</script>

<template>
  <p v-if="auth.departments.length > 1" class="shared-note">{{ text }}</p>
</template>

<style scoped>
.shared-note { margin: 0 0 12px; font-size: 13px; line-height: 1.5; color: var(--el-color-warning-dark-2); }
</style>
