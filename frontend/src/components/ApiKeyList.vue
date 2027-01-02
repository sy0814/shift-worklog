<script setup>
// 接口密钥清单：「我的接口密钥」和「系统设置 → 外部接口」共用
import { ElButton } from 'element-plus'
import { useI18n } from 'vue-i18n'
import api from '../api'
import { confirmBox } from '../confirm'
import { fmtFull } from '../format'

defineProps({ items: { type: Array, required: true } })
const emit = defineEmits(['removed'])
const { t } = useI18n()
const expired = (k) => new Date(k.expires_at) <= new Date()
async function revoke(k) {
  const ok = await confirmBox(t('ak.revokeAsk', { n: k.name }), t('ak.revoke'), { type: 'warning', confirmButtonText: t('ak.revoke'), cancelButtonText: t('common.cancel') }).catch(() => false)
  if (!ok) return
  await api.delete(`/api-keys/${k.id}`)
  emit('removed')
}
</script>

<template>
  <ul v-rove class="api-key-list">
    <li v-for="k in items" :key="k.id">
      <div class="info">
        <b>{{ k.name }}</b> <span class="muted">…{{ k.hint }}<template v-if="k.user_name"> · {{ $pn(k.user_name) }}</template></span>
        <div class="muted">{{ k.tools.map((x) => t(`ak.tool.${x}`)).join(' · ') }}</div>
        <div class="muted">
          <span v-if="expired(k)" class="bad">{{ t('ak.expired') }}</span><template v-else>{{ t('ak.until', { x: fmtFull(k.expires_at) }) }}</template>
          · {{ k.last_used_at ? t('ak.used', { x: fmtFull(k.last_used_at) }) : t('ak.unused') }}<template v-if="k.last_ip"> · {{ k.last_ip }}</template>
          <span v-if="k.active === false && !expired(k)" class="bad"> · {{ t('ak.inactive') }}</span>
        </div>
      </div>
      <el-button link type="danger" @click="revoke(k)">{{ t('ak.revoke') }}</el-button>
    </li>
    <li v-if="!items.length" class="muted">{{ t('ak.none') }}</li>
  </ul>
</template>

<style scoped>
.api-key-list { list-style: none; margin: 0; padding: 0; }
.api-key-list li { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 8px 0; border-top: 1px solid var(--line-soft); }
.info { min-width: 0; overflow-wrap: anywhere; line-height: 1.5; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; }
.bad { color: var(--el-color-danger); }
</style>
