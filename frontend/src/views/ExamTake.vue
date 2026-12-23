<script setup>
// 答题页（全屏，不带菜单）。计时以服务器为准；每改一题就保存，断网时先记在本机，连上后补传。
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { ElButton, ElDialog, ElImage, ElInput, ElRadioButton, ElRadioGroup, ElTag } from 'element-plus'
import api from '../api'
import { translateError } from '../apiErrors'
import { useAuth } from '../stores/auth'
import { clock, triText, SCORE_TAG, scoreKey } from '../examTime'

const { t, locale } = useI18n(), route = useRoute(), router = useRouter(), auth = useAuth()
const id = route.params.id
const STORE = `exam:${auth.user?.id}:${id}`
const paper = ref(null), at = ref(0), lang = ref('en'), left = ref(0), failed = ref(''), done = ref(null), confirming = ref(false), submitting = ref(false)
const values = reactive({}), pending = reactive({}) // pending：还没存到服务器的 {题: {seq, value}}
const seqs = {}
let offset = 0, tick, retry, idle, sending = null, stopped = false
const item = computed(() => paper.value?.items[at.value])
const text = (v) => triText(v, lang.value)
const filled = (it) => { const v = values[it.id]; return Array.isArray(v) ? v.some((x) => String(x || '').trim()) : v !== null && v !== undefined }
const answered = computed(() => paper.value?.items.filter(filled).length || 0)
const blanksLeft = computed(() => (paper.value?.items.length || 0) - answered.value)
const unsaved = computed(() => Object.keys(pending).length)
const offline = ref(false)

const keep = () => { try { unsaved.value ? localStorage.setItem(STORE, JSON.stringify(pending)) : localStorage.removeItem(STORE) } catch { /* 存不了就只在内存里 */ } }
const drop = () => { for (const k of Object.keys(pending)) delete pending[k]; try { localStorage.removeItem(STORE) } catch { /* 同上 */ } }
function stop() { stopped = true; clearInterval(tick); clearTimeout(retry) }
function fail(e) {
  stop()
  failed.value = translateError(String(e.response?.data?.detail || ''), locale.value, t) || t('common.requestFailed')
}
async function open() {
  failed.value = ''
  try {
    const p = (await api.post(`/exams/mine/${id}/start`, {}, { silent: true })).data
    offset = new Date(p.server_now) - Date.now()
    let saved = {}
    try { saved = JSON.parse(localStorage.getItem(STORE) || '{}') } catch { /* 坏了就不用 */ }
    for (const it of p.items) {
      seqs[it.id] = it.seq || 0
      const shape = (v) => (it.type === 'multi' ? v || [] : it.type === 'blank' ? v || Array(it.blanks).fill('') : v ?? null)
      values[it.id] = shape(it.value)
      const s = saved[it.id]
      if (s && s.seq > seqs[it.id]) { values[it.id] = shape(s.value); seqs[it.id] = s.seq; pending[it.id] = s }
    }
    paper.value = p
    lang.value = p.langs.includes(locale.value) ? locale.value : p.langs[0]
    at.value = Math.max(0, p.items.findIndex((it) => !filled(it)))
    stopped = false
    tick = setInterval(count, 500)
    count()
    flush()
  } catch (e) {
    if (e.response) fail(e)
    else failed.value = t('exam.noNet')
  }
}
function count() {
  left.value = (new Date(paper.value.deadline_at) - Date.now() - offset) / 1000
  if (left.value < 3 && unsaved.value && !stopped) flush() // 正在打字的也赶在截止前存上
  if (left.value <= 0 && !stopped) timeUp()
}
let typing
function change(it, value, slow = false) {
  if (stopped) return
  values[it.id] = value
  const empty = Array.isArray(value) && !value.some((x) => String(x || '').trim())
  pending[it.id] = { seq: ++seqs[it.id], value: empty ? null : JSON.parse(JSON.stringify(value)) }
  keep()
  clearTimeout(typing)
  if (slow) typing = setTimeout(flush, 700)
  else flush()
}
function toggle(it, key) {
  if (it.type === 'multi') { const v = values[it.id]; change(it, v.includes(key) ? v.filter((k) => k !== key) : [...v, key].sort()) } else change(it, values[it.id] === key ? null : key)
}
/** 一题一题存；同时只跑一个。返回是否全部存好 */
function flush() {
  if (!sending) sending = run().finally(() => { sending = null })
  return sending
}
async function run() {
  clearTimeout(retry)
  while (!stopped && unsaved.value) {
    const key = Object.keys(pending)[0], one = pending[key]
    try {
      await api.put(`/exams/mine/${id}/answers/${key}`, { session: paper.value.session, ...one }, { silent: true, timeout: 8000 })
      offline.value = false
      if (pending[key]?.seq === one.seq) delete pending[key]
      keep()
    } catch (e) {
      const d = String(e.response?.data?.detail || '')
      if (e.response?.status === 409) { if (/time over|finished/.test(d)) finish(); else fail(e); return false }
      if (e.response && e.response.status < 500) { if (e.response.status !== 401) fail(e); return false }
      offline.value = true
      retry = setTimeout(flush, 3000)
      return false
    }
  }
  return !unsaved.value
}
async function finish() { // 服务器说已经结束：用列表里的结果
  stop()
  drop()
  confirming.value = false
  const r = await api.get('/exams/mine', { silent: true }).then((x) => x.data.find((y) => String(y.id) === String(id))).catch(() => null)
  done.value = { answered: r?.answered ?? answered.value, total: paper.value?.items.length || r?.item_count || 0, auto: r?.submit_kind === 'auto', score: r?.score }
}
async function timeUp() { stop(); await new Promise((r) => setTimeout(r, 1200)); finish() }
async function submit() {
  submitting.value = true
  try {
    clearTimeout(typing)
    if (!(await flush())) return // 没存完不能交：提示行会显示「还有没保存的」
    const r = (await api.post(`/exams/mine/${id}/submit`, { session: paper.value.session }, { silent: true })).data
    stop(); drop(); confirming.value = false
    done.value = { answered: r.answered, total: r.total, auto: false, score: null }
    api.get(`/exams/mine/${id}/result`, { silent: true }).then((x) => { done.value.score = x.data.score }).catch(() => { /* 回到列表也能看 */ })
  } catch (e) {
    if (e.response?.status === 409 && /time over|finished/.test(String(e.response.data?.detail))) finish()
    else if (e.response) { confirming.value = false; fail(e) } else offline.value = true
  } finally { submitting.value = false }
}
// 共用手机：交卷后没人管就回到带菜单的页面，那里 30 分钟没操作会自动退出
watch(done, (v) => { if (v) idle = setTimeout(back, 120_000) })
function back() { router.replace({ name: 'exams', query: { tab: 'mine' } }) }
const wake = () => { if (!document.hidden && paper.value && !stopped) { count(); flush() } }
const leave = (e) => { if (paper.value && !stopped && unsaved.value) e.preventDefault() }
onMounted(() => { open(); document.addEventListener('visibilitychange', wake); window.addEventListener('online', wake); window.addEventListener('beforeunload', leave) })
onUnmounted(() => { stop(); clearTimeout(idle); clearTimeout(typing); document.removeEventListener('visibilitychange', wake); window.removeEventListener('online', wake); window.removeEventListener('beforeunload', leave) })
</script>

<template>
  <div class="exam-take">
    <div v-if="failed || done" class="xt-end">
      <template v-if="done"><h1>{{ t(done.auto ? 'exam.doneAuto' : 'exam.doneOk') }}</h1><p>{{ t('exam.answeredOf', { a: done.answered, n: done.total }) }}</p><div class="xt-score"><template v-if="done.score"><b>{{ done.score.percent }}%</b><el-tag :type="SCORE_TAG[scoreKey(done.score)]">{{ t('exam.scoreState.' + scoreKey(done.score)) }}</el-tag></template></div><p>{{ t('exam.answersLater') }}</p></template>
      <h1 v-else>{{ failed }}</h1>
      <el-button v-if="failed && !paper" size="large" @click="open">{{ t('exam.retry') }}</el-button>
      <el-button type="primary" size="large" @click="back">{{ t('exam.backMine') }}</el-button>
    </div>
    <template v-else-if="paper">
      <header class="xt-top">
        <div class="xt-line"><b class="xt-title">{{ triText(paper.title, lang) }}</b><span :class="['xt-clock', { low: left < 300 }]" role="timer">{{ clock(left) }}</span></div>
        <div class="xt-line">
          <span :class="['xt-save', { bad: offline }]" aria-live="polite">{{ t(offline ? 'exam.saveOffline' : unsaved ? 'exam.saving' : 'exam.savedAll') }}</span>
          <el-radio-group v-if="paper.langs.length > 1" v-model="lang" size="small"><el-radio-button v-for="l in paper.langs" :key="l" :value="l">{{ { zh: '中文', sr: 'Srpski', en: 'English' }[l] }}</el-radio-button></el-radio-group>
        </div>
      </header>
      <main :key="item.id" class="xt-main">
        <p class="xt-no">{{ at + 1 }} / {{ paper.items.length }} · {{ t('exam.type.' + item.type) }}{{ item.type === 'multi' ? ' · ' + t('exam.multiHint') : '' }}</p>
        <p class="xt-stem">{{ text(item.stem) }}</p>
        <el-image v-if="item.image_url" :src="item.image_url" :preview-src-list="[item.image_url]" fit="contain" class="xt-img" preview-teleported />
        <div v-if="item.options.length" class="xt-opts" :role="item.type === 'multi' ? 'group' : 'radiogroup'">
          <button v-for="o in item.options" :key="o.key" type="button" :role="item.type === 'multi' ? 'checkbox' : 'radio'" :aria-checked="item.type === 'multi' ? values[item.id].includes(o.key) : values[item.id] === o.key"
                  :class="{ on: item.type === 'multi' ? values[item.id].includes(o.key) : values[item.id] === o.key, sq: item.type === 'multi' }" @click="toggle(item, o.key)"><b>{{ o.key }}</b><span>{{ text(o) }}</span></button>
        </div>
        <div v-else-if="item.type === 'tf'" class="xt-opts" role="radiogroup">
          <button v-for="v in [true, false]" :key="String(v)" type="button" role="radio" :aria-checked="values[item.id] === v" :class="{ on: values[item.id] === v }" @click="toggle(item, v)"><b>{{ v ? '✓' : '✗' }}</b><span>{{ t(v ? 'exam.yes' : 'exam.no') }}</span></button>
        </div>
        <div v-else class="xt-blanks">
          <label v-for="(_, i) in values[item.id]" :key="i"><span>{{ t('exam.accepted', { n: i + 1 }) }}</span><el-input :model-value="values[item.id][i]" size="large" maxlength="200" autocomplete="off" @update:model-value="(v) => change(item, values[item.id].map((x, j) => (j === i ? v : x)), true)" /></label>
        </div>
        <div class="xt-map" :aria-label="t('exam.question')">
          <button v-for="(it, i) in paper.items" :key="it.id" type="button" :class="{ on: filled(it), here: i === at }" :aria-current="i === at" @click="at = i">{{ i + 1 }}</button>
        </div>
      </main>
      <footer class="xt-foot">
        <el-button size="large" :disabled="at === 0" @click="at--">{{ t('exam.prev') }}</el-button>
        <el-button size="large" type="primary" plain :disabled="at === paper.items.length - 1" @click="at++">{{ t('exam.next') }}</el-button>
        <el-button size="large" :type="at === paper.items.length - 1 ? 'primary' : ''" @click="confirming = true">{{ t('exam.submit') }}</el-button>
      </footer>
    </template>
    <el-dialog v-model="confirming" :title="t('exam.submitTitle')" width="min(420px,92vw)" append-to-body align-center :lock-scroll="false">
      <p>{{ blanksLeft ? t('exam.submitLeft', { n: blanksLeft }) : t('exam.submitAll') }}</p>
      <p class="xt-warn">{{ unsaved ? t(offline ? 'exam.saveOffline' : 'exam.saving') : '' }}</p>
      <template #footer><el-button :disabled="submitting" @click="confirming = false">{{ t('exam.keepGoing') }}</el-button><el-button type="primary" :loading="submitting" @click="submit">{{ t('exam.submit') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.exam-take { min-height: 100vh; min-height: 100dvh; display: flex; flex-direction: column; background: var(--el-bg-color); }
.xt-top { position: sticky; top: 0; z-index: 5; background: #1f2d3d; color: #fff; padding: calc(8px + env(safe-area-inset-top)) 16px 8px; display: grid; gap: 6px; }
.xt-line { display: flex; justify-content: space-between; align-items: center; gap: 12px; min-height: 26px; }
.xt-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.xt-clock { font-size: 22px; font-weight: 700; font-variant-numeric: tabular-nums; }
.xt-clock.low { color: #ffb4a8; }
.xt-save { font-size: 13px; line-height: 17px; height: 34px; display: flex; align-items: center; min-width: 0; color: #cfd8e3; } /* 固定两行高：断网提示出现时页面不跳 */
.xt-top .el-radio-group { flex-shrink: 0; flex-wrap: nowrap; }
.xt-save.bad { color: #ffd27a; }
.xt-main { flex: 1; width: 100%; max-width: 760px; margin: 0 auto; box-sizing: border-box; padding: 14px 16px 24px; }
.xt-no { color: var(--el-text-color-secondary); font-size: 14px; margin: 0 0 8px; }
.xt-stem { font-size: 18px; line-height: 1.55; margin: 0 0 14px; white-space: pre-wrap; overflow-wrap: anywhere; }
.xt-img { display: block; height: min(360px, 40vh); margin-bottom: 14px; border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; }
.xt-opts { display: grid; gap: 10px; }
.xt-opts button { display: flex; align-items: center; gap: 12px; min-height: 52px; padding: 10px 12px; border: 1px solid var(--el-border-color); border-radius: 8px; background: none; color: inherit; font: inherit; font-size: 16px; text-align: left; cursor: pointer; }
.xt-opts button span { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.45; }
.xt-opts button b { flex: 0 0 30px; height: 30px; line-height: 30px; text-align: center; border-radius: 50%; background: var(--el-fill-color); }
.xt-opts button.sq b { border-radius: 6px; }
.xt-opts button.on { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); box-shadow: inset 0 0 0 1px var(--el-color-primary); }
.xt-opts button.on b { background: var(--el-color-primary); color: #fff; }
.xt-blanks { display: grid; gap: 12px; }
.xt-blanks label { display: grid; gap: 4px; }
.xt-map { display: grid; grid-template-columns: repeat(auto-fill, minmax(42px, 1fr)); gap: 6px; margin-top: 28px; }
.xt-map button { height: 40px; border: 1px solid var(--el-border-color); border-radius: 6px; background: none; color: inherit; font: inherit; cursor: pointer; }
.xt-map button.on { background: var(--el-color-primary-light-8); border-color: var(--el-color-primary-light-5); }
.xt-map button.here { box-shadow: 0 0 0 2px var(--el-color-primary); }
.xt-foot { position: sticky; bottom: 0; display: flex; gap: 8px; padding: 10px 16px calc(10px + env(safe-area-inset-bottom)); background: var(--el-bg-color); border-top: 1px solid var(--el-border-color); }
.xt-foot .el-button { flex: 1; margin: 0; min-width: 0; white-space: normal; }
@media (min-width: 760px) { .xt-foot { justify-content: center; } .xt-foot .el-button { flex: 0 1 220px; } }
.xt-end { margin: auto; padding: 24px; text-align: center; display: grid; gap: 12px; max-width: 460px; }
.xt-end h1 { font-size: 22px; margin: 0; }
.xt-score { display: flex; justify-content: center; align-items: center; gap: 12px; height: 48px; } .xt-score b { font-size: 38px; }
.xt-end p { margin: 0; color: var(--el-text-color-regular); }
.xt-end .el-button { margin: 0; }
.xt-warn { min-height: 1.5em; color: var(--el-color-warning-dark-2); }
</style>
