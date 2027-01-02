<script setup>
// 系统设置 → 外部接口：总开关（系统运维）、全部密钥（系统运维 / 公司业务管理）
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElCard, ElSwitch } from 'element-plus'
import api from '../api'
import { useAuth } from '../stores/auth'
import ApiKeyList from './ApiKeyList.vue'
import ApiKeysDialog from './ApiKeysDialog.vue'

const { t } = useI18n()
const auth = useAuth()
const data = ref(null)
const busy = ref(false)
const mine = ref(null)
async function load() {
  const [own, all] = await Promise.all([api.get('/api-keys'), api.get('/api-keys/all')])
  data.value = { enabled: own.data.enabled, items: all.data }
}
onMounted(load)
async function toggle(enabled) {
  busy.value = true
  try {
    data.value.enabled = (await api.put('/api-keys/settings', { enabled })).data.enabled
    await load()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-card v-if="data" shadow="never" class="api-access-card">
    <template #header><b>{{ t('ak.title') }}</b></template>
    <p class="muted">{{ t('ak.intro') }}</p>
    <label class="toggle">
      <el-switch :model-value="data.enabled" :disabled="busy || !auth.isOps" :aria-label="t('ak.enable')" @change="toggle" />
      {{ t('ak.enable') }}
    </label>
    <p class="muted">{{ t('ak.enableHint') }}</p>
    <p class="muted">{{ t('ak.warn') }}</p>
    <div class="head">
      <b>{{ t('ak.all', { n: data.items.length }) }}</b>
      <el-button v-if="auth.isCompanyAdmin" @click="mine.show()">{{ t('ak.mine') }}</el-button>
    </div>
    <ApiKeyList :items="data.items" @removed="load" />
    <ApiKeysDialog v-if="auth.isCompanyAdmin" ref="mine" @changed="load" />
  </el-card>
</template>

<style scoped>
.api-access-card { margin-bottom: 12px; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.6; }
.toggle { display: inline-flex; align-items: center; gap: 10px; cursor: pointer; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin: 14px 0 8px; }
</style>
