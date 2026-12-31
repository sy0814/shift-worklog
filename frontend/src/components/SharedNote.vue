<script setup>
// 多个车间共用的设置：提醒「改了所有车间都会变」；只有一个车间时不显示。
// plant = 每个厂各一份的设置（班次时间、节假日、未闭环警示），写明改的是哪个厂
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { localName } from '../i18n'
import { useAuth } from '../stores/auth'

const props = defineProps({ plant: { type: Boolean, default: false } })
const { t } = useI18n()
const auth = useAuth()
const text = computed(() => {
  const p = props.plant && auth.plants.find((x) => x.code === auth.plantOfDept(auth.dept))
  return p ? t('dept.plantNote', { p: localName(p) }) : t('dept.sharedNote')
})
</script>

<template>
  <p v-if="auth.departments.length > 1" class="shared-note">{{ text }}</p>
</template>

<style scoped>
.shared-note { margin: 0 0 12px; font-size: 13px; line-height: 1.5; color: var(--el-color-warning-dark-2); }
</style>
