import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import api from './api'
import { onNetworkRecovery } from './net'
import { useAuth } from './stores/auth'

// 备份失败、磁盘快满等报警。仅运维没有班组首页，在设置页看同一份报警。
export function useSystemAlerts() {
  const auth = useAuth()
  const { t } = useI18n()
  const alerts = ref([])
  async function loadAlerts() {
    if (!auth.isOps) return
    try { alerts.value = (await api.get('/alerts', { silent: true })).data } catch { /* 离线时不显示 */ }
  }
  function alertText(a) {
    if (a.code === 'disk_low') return t('alert.disk', { path: a.path, gb: a.free_gb, pct: a.free_pct })
    if (a.code === 'backup_failed') return t('alert.backupFailed', { at: a.at || '' }) + (a.message ? ' · ' + a.message : '')
    if (a.code === 'backup_old') return t('alert.backupOld', { at: a.at || '?' })
    return t('alert.backupNever')
  }
  let timer
  onNetworkRecovery(loadAlerts)
  onMounted(() => {
    if (!auth.isOps) return
    loadAlerts()
    timer = setInterval(loadAlerts, 60_000)
  })
  onUnmounted(() => clearInterval(timer))
  return { alerts, alertText }
}
