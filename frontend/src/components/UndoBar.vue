<script setup>
// 页面底部的「撤销本次修改」（用户 2026-12-28）：保存备件 / 设备部件后出现，30 秒后自动消失（用户 2026-12-31），离开页面、换车间或刷新后也消失
import { computed, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { ElButton, ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'
import { translateError } from '../apiErrors'
import { requireStockOnline } from '../spareUi'
import { useAuth } from '../stores/auth'
import { clearUndo, undo } from '../undo'
import ChangesDialog from './ChangesDialog.vue'

const { t, locale } = useI18n()
const route = useRoute(), auth = useAuth()
const busy = ref(false), dialog = ref()
let asking = false // 正在等用户确认：按钮不转，但不能重复点开
const shown = computed(() => !!undo.current)
watch(shown, on => document.body.classList.toggle('has-undo', on), { immediate: true })
watch([() => route.path, () => auth.dept, () => auth.user?.id], clearUndo) // 只换标签页（地址里的参数）不清
// 倒计时：鼠标或键盘焦点在提示条上、正在确认撤销时暂停；又改了别的内容（current 换了）重新计时
const SECONDS = 30
const left = ref(SECONDS), hover = ref(false), focused = ref(false)
let timer
watch(() => undo.current, (item, old) => {
  clearInterval(timer)
  left.value = SECONDS
  if (!item || !old) hover.value = focused.value = false // 换成另一次修改时提示条还在原处，鼠标停着就继续暂停
  if (item) timer = setInterval(() => { if (!hover.value && !focused.value && !asking && --left.value <= 0) clearUndo() }, 1000)
}, { immediate: true })
onUnmounted(() => { clearInterval(timer); clearUndo(); document.body.classList.remove('has-undo') })

async function run() {
  const item = undo.current
  if (!item || asking || busy.value || !requireStockOnline(t)) return
  const url = `/undo/${item.kind}/${item.id}/${item.change}`
  asking = true
  try {
    const { data } = await api.get(url, { silent: true })
    if (undo.current !== item) return // 等结果时已经关掉、换了页面或车间：不再弹确认框
    const ok = await dialog.value.ask({
      kind: item.kind, changes: data.changes, title: `${t('guard.undo')} · ${item.label}`, intro: t('guard.undoIntro'),
      notes: [...(data.missing ? [t('guard.undoMissing', { n: data.missing })] : []), ...(item.photo ? [t('guard.undoPhoto')] : [])],
      ok: t('guard.undoConfirm'), back: t('common.cancel'),
    })
    if (!ok || undo.current !== item) return
    busy.value = true
    await api.post(url, null, { silent: true })
    if (undo.current === item) clearUndo()
    undo.done++
    ElMessage.success(t('guard.undone'))
  } catch (err) {
    if (undo.current !== item && !busy.value) return // 预览没回来就关掉了：失败也不提示
    const detail = err.response?.data?.detail
    if (err.response?.status === 401) return
    const text = typeof detail === 'string' ? translateError(detail, locale.value, t) : t('common.requestFailed')
    // 已被别人改过、已经撤销过：这次修改不能再撤销；网络不通时保留，可以再点
    if ([403, 404, 409].includes(err.response?.status) && undo.current === item) { clearUndo(); undo.done++ }
    ElMessageBox.alert(text, t('guard.undoFailed'), { type: 'warning', confirmButtonText: t('common.confirm') }).catch(() => {})
  } finally { asking = busy.value = false }
}
</script>

<template>
  <teleport to="body">
    <div v-if="undo.current" class="undo-bar" :style="{ zIndex: undo.zIndex || 30 }" role="status"
         @pointerenter="e => { hover = e.pointerType === 'mouse' }" @pointerleave="hover = false"
         @focusin="e => { focused = e.target.matches(':focus-visible') }" @focusout="focused = false">
      <span class="undo-text">{{ t('guard.saved', { name: undo.current.label }) }}</span>
      <el-button type="warning" :loading="busy" @click="run">{{ t('guard.undo') }} <span class="undo-left" aria-hidden="true">{{ left }}</span></el-button>
      <button type="button" class="undo-x" :disabled="busy" :aria-label="t('common.close')" :title="t('common.close')" @click="clearUndo">×</button>
    </div>
  </teleport>
  <ChangesDialog ref="dialog" />
</template>

<style scoped>
.undo-bar {
  position: fixed; left: 50%; bottom: 16px; transform: translateX(-50%); box-sizing: border-box; max-width: min(720px, calc(100vw - 24px));
  display: flex; align-items: center; gap: 12px; padding: 8px 8px 8px 16px; border-radius: 8px; background: var(--bar-bg); color: var(--bar-text); border: 1px solid var(--bar-line);
  box-shadow: 0 4px 16px rgba(0, 0, 0, .25); font-size: 14px; line-height: 1.4;
}
.undo-text { min-width: 0; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.undo-bar .el-button { flex: none; }
.undo-left { display: inline-block; min-width: 2.6em; text-align: right; font-variant-numeric: tabular-nums; }
.undo-left::before { content: '('; }
.undo-left::after { content: ')'; }
.undo-x { flex: none; width: 32px; height: 32px; padding: 0; border: 0; border-radius: 4px; background: none; color: inherit; font-size: 20px; line-height: 1; cursor: pointer; }
.undo-x:hover { background: var(--bar-line); }
.undo-x:focus-visible { outline: 2px solid currentColor; outline-offset: -2px; }
@media (max-width: 767px) {
  /* 手机：放在底部导航上面 */
  .undo-bar { left: 12px; right: 12px; max-width: none; transform: none; bottom: calc(64px + env(safe-area-inset-bottom)); }
}
</style>
