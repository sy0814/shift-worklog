<script setup>
// 我的考试：能考的放最前，点「开始」要确认（一开始就计时）
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { ElButton, ElMessageBox, ElTag } from 'element-plus'
import api from '../api'
import { onNetworkRecovery } from '../net'
import { range, triText } from '../examTime'

const { t, locale } = useI18n(), router = useRouter()
const rows = ref([]), loaded = ref(false)
const ready = (r) => (r.status === 'in_progress' || (r.status === 'assigned' && r.exam_status === 'open'))
const state = (r) => (r.status === 'assigned' ? 'exam.mineState.' + r.exam_status : 'exam.person.' + r.status)
const tag = (r) => (ready(r) ? 'warning' : r.status === 'submitted' ? 'success' : r.status === 'absent' ? 'danger' : 'info')
const sorted = computed(() => [...rows.value].sort((a, b) => ready(b) - ready(a)))
async function load() {
  rows.value = (await api.get('/exams/mine')).data
  loaded.value = true
}
async function start(r) {
  if (r.status === 'assigned') {
    try {
      await ElMessageBox.confirm(t('exam.startConfirm', { n: r.item_count, m: r.duration_min }), triText(r.title, locale.value),
        { confirmButtonText: t('exam.start'), cancelButtonText: t('common.cancel'), lockScroll: false })
    } catch { return }
  }
  router.push({ name: 'exam-take', params: { id: r.id } })
}
let timer
onMounted(() => { load(); timer = setInterval(() => { if (!document.hidden) load() }, 60_000) })
onUnmounted(() => clearInterval(timer))
onNetworkRecovery(load)
</script>

<template>
  <div class="exam-mine">
    <p v-if="loaded && !rows.length" class="xm-muted">{{ t('exam.mineNone') }}</p>
    <article v-for="r in sorted" :key="r.id" class="xm-card">
      <div class="xm-head"><b>{{ triText(r.title, locale) }}</b><el-tag size="small" :type="tag(r)">{{ t(state(r)) }}</el-tag></div>
      <div class="xm-muted">{{ range(r.opens_at, r.closes_at) }}</div>
      <div class="xm-muted">{{ t('exam.paperFacts', { n: r.item_count, m: r.duration_min, p: r.pass_percent }) }}</div>
      <div v-if="r.status === 'submitted'" class="xm-muted">{{ t('exam.answeredOf', { a: r.answered, n: r.item_count }) }} · {{ t('exam.resultLater') }}</div>
      <el-button v-if="ready(r)" type="primary" size="large" class="xm-go" @click="start(r)">{{ t(r.status === 'in_progress' ? 'exam.resume' : 'exam.start') }}</el-button>
    </article>
  </div>
</template>

<style scoped>
.exam-mine { display: grid; gap: 10px; max-width: 720px; }
.xm-card { border: 1px solid var(--el-border-color); border-radius: 8px; padding: 12px 14px; background: var(--el-bg-color); display: grid; gap: 6px; }
.xm-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.xm-head b { font-size: 16px; overflow-wrap: anywhere; }
.xm-muted { color: var(--el-text-color-regular); font-size: 14px; }
.xm-go { width: 100%; margin-top: 6px; }
</style>
