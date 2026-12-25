<script setup>
// 排班「设置」里三个子页面（班组管理 / 班次时间 / 节假日）的页头：返回排班 + 标题
import { useI18n } from 'vue-i18n'

defineProps({ title: { type: String, required: true } })
const { t } = useI18n()
</script>

<template>
  <div class="sched-back">
    <router-link :to="{ name: 'schedule' }">← {{ t('people.back') }}</router-link>
    <h1>{{ title }}</h1>
  </div>
</template>

<style scoped>
.sched-back { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 16px; margin-bottom: 12px; }
.sched-back a { color: var(--el-color-primary); font-size: 14px; text-decoration: none; }
.sched-back h1 { margin: 0; font-size: 18px; font-weight: 600; }
</style>
