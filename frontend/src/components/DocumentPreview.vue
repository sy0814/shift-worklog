<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElButton, ElDialog } from 'element-plus'
import { useI18n } from 'vue-i18n'
import PdfReader from './PdfReader.vue'
import CadReader from './CadReader.vue'
import { isCad, isPdf } from '../docPreview'
import { inApp } from '../nativeApp'
import api, { download } from '../api'
import { cadTexts } from '../docTranslate'

const { t, locale } = useI18n()
const doc = ref(null)
const url = ref('')
const failed = ref(false)
let requestId = 0

// 全屏：浏览器支持就用真正的全屏；iPhone 网页和安卓 App 外壳不支持，改成铺满整个页面
const box = ref(null)
const full = ref(false)
let native = false
async function toggleFull() {
  if (full.value) return leaveFull()
  if (!inApp && box.value.requestFullscreen) {
    try {
      await box.value.requestFullscreen()
      native = true
    } catch { /* 被浏览器拒绝：用铺满页面的方式 */ }
  }
  full.value = true
}
function leaveFull() {
  full.value = false
  if (native && document.fullscreenElement) document.exitFullscreen().catch(() => {})
  native = false
}
function onFullChange() {
  if (native && !document.fullscreenElement) leaveFull() // 按 Esc 或手机返回退出的
}
// 先退出全屏，再按一次才关预览
function beforeClose(done) {
  if (full.value) leaveFull()
  else done()
}
onMounted(() => document.addEventListener('fullscreenchange', onFullChange))
onUnmounted(() => document.removeEventListener('fullscreenchange', onFullChange))

function close() {
  leaveFull()
  requestId++
  turn++
  lang.value = shown.value = progress.value = ''
  state.value = null
  options.value = {}
  doc.value = null
  url.value = ''
  failed.value = false
}
onUnmounted(close)

async function show(row) {
  close()
  doc.value = row
  await load()
}

// ---- 看原文还是译文（用户 2026-12-24）：PDF 看服务器做好的译文文件；CAD 在浏览器里换字 ----
const LANGS = [['', 'docs.tr.original'], ['en', 'English'], ['sr', 'Srpski']]
const lang = ref('') // 选中的语言；shown 是正在显示的（PDF 翻译的时候先接着看原图）
const shown = ref('')
const round = ref(0)
const state = ref(null) // {status, reason, info, twin}，和后端 translation 接口一致
const progress = ref('')
const options = ref({})
const translatable = computed(() => !!doc.value && (isPdf(doc.value.filename) || isCad(doc.value.filename)))
const count = computed(() => state.value?.info?.kept || 0)
const message = computed(() => {
  const s = state.value
  if (!lang.value) return t('docs.tr.hint')
  const language = t('docs.tr.' + lang.value)
  if (!s || ['new', 'pending', 'running'].includes(s.status)) return t('docs.tr.working', { progress: progress.value })
  if (s.twin) return t('docs.tr.twin', { lang: language, name: s.twin['title_' + locale.value] || s.twin.title, page: s.twin.page })
  if (s.status === 'done' && s.info?.redo_failed) return t('docs.tr.redoFail') + ' ' + t('docs.tr.fail.' + (['config', 'ai'].includes(s.info.redo_failed) ? s.info.redo_failed : 'error'))
  if (s.status === 'done') return t('docs.tr.done') + (count.value ? ' ' + t('docs.tr.kept', { n: count.value }) : '')
  if (s.status === 'skipped') return t('docs.tr.already', { lang: language })
  if (s.status === 'none') return t('docs.tr.none')
  return t('docs.tr.fail.' + (['config', 'ai', 'locked', 'tooManyPages'].includes(s.reason) ? s.reason : 'error'))
})

async function load() {
  const current = requestId, row = doc.value, showing = shown.value
  failed.value = false
  try {
    const query = showing && isPdf(row.filename) ? '?lang=' + showing : ''
    const { data } = await api.post('/equipment/docs/' + row.id + '/preview' + query)
    if (current !== requestId || showing !== shown.value) return
    url.value = data.url + (query && '&v=' + turn) + (Number.isInteger(row.page) && row.page > 0 ? '#page=' + row.page : '')
  } catch {
    if (current === requestId && showing === shown.value) failed.value = true
  }
}

let turn = 0 // 换语言、关掉以后，前一次的结果作废
function pick(value, more = {}) {
  if (value === lang.value && !more.anyway && !more.redo && state.value?.status !== 'failed') return
  const current = ++turn
  lang.value = value
  state.value = null
  progress.value = ''
  options.value = { ...more } // 每次都是新的：「重试」时 cadAsk 才会重新算，不会还用已经作废的那次
  if (isCad(doc.value.filename) || !value) {
    if (!value && !shown.value && url.value && !failed.value) return // 译文还没做好或不用做：眼前一直就是原文
    shown.value = value
    round.value++ // 同一种语言重新来时，CAD 图也要重新打开
    return load()
  }
  translatePdf(value, more, current)
}
async function translatePdf(value, more, current) {
  const path = '/equipment/docs/' + doc.value.id + '/translation'
  const mine = () => current === turn && doc.value
  try {
    let { data } = await api.post(path, { lang: value, ...more })
    while (mine() && ['pending', 'running'].includes(data.status)) {
      state.value = data
      await new Promise(done => setTimeout(done, 3000))
      if (!mine()) return
      data = (await api.get(path, { params: { lang: value } })).data
    }
    if (!mine()) return
    state.value = data
    shown.value = data.status === 'done' ? value : ''
    await load()
  } catch {
    if (mine()) state.value = { status: 'failed', reason: 'error' }
  }
}
// CadReader 读完图来要译文；要不到就按原文显示，上面一行说明原因
function asker() {
  const current = turn, id = doc.value.id, value = lang.value, more = options.value
  const mine = () => current === turn && doc.value
  return async items => {
    let result
    try {
      result = await cadTexts(id, { lang: value, ...more }, items, mine, (done, all) => { if (mine()) progress.value = `${done}/${all}` })
    } catch {
      result = { error: 'error' }
    }
    if (mine() && !result.answers) state.value = result.twin ? { status: 'skipped', twin: result.twin } : { status: 'failed', reason: result.error }
    return result.answers || []
  }
}
function onTranslated(info) {
  if (state.value) return
  const status = !info.found ? 'none' : info.replaced ? 'done' : info.kept ? 'failed' : 'skipped'
  state.value = { status, info }
}
const cadAsk = computed(() => (shown.value ? asker() : null))
const fileQuery = computed(() => (shown.value && isPdf(doc.value.filename) ? { lang: shown.value } : {}))
const fileName = computed(() => (fileQuery.value.lang ? doc.value.filename.replace(/\.pdf$/i, '') + `.${shown.value}.pdf` : doc.value.filename))
defineExpose({ show, close })
</script>

<template>
  <el-dialog :model-value="!!doc" width="min(1160px, 96vw)" top="4vh" append-to-body
    :title="doc?.title" :before-close="beforeClose" @update:model-value="value => { if (!value) close() }">
    <div v-if="doc" ref="box" class="preview-box" :class="{ full }">
      <div class="preview-actions">
        <span>{{ doc.filename }}</span>
        <a v-if="url && !isCad(doc.filename)" :href="url" target="_blank" rel="noopener noreferrer">{{ t('docs.openTab') }} ↗</a>
        <el-button size="small" @click="download('/equipment/docs/' + doc.id + '/file', fileQuery, fileName)">{{ t('docs.download') }}</el-button>
        <el-button size="small" type="primary" plain class="preview-full" @click="toggleFull">{{ t(full ? 'docs.exitFull' : 'docs.full') }}</el-button>
      </div>
      <div v-if="translatable" class="preview-tr">
        <div class="preview-langs" role="group" :aria-label="t('docs.tr.label')">
          <button v-for="[value, label] in LANGS" :key="value" type="button" :aria-pressed="lang === value"
            :class="{ on: lang === value }" @click="pick(value)">{{ value ? label : t(label) }}</button>
        </div>
        <div class="preview-state" role="status">
          <span>{{ message }}</span>
          <template v-if="lang && state">
            <button v-if="state.twin" type="button" @click="show({ ...state.twin, title: state.twin['title_' + locale] || state.twin.title, can_manage: doc.can_manage })">{{ t('docs.tr.openTwin') }}</button>
            <button v-if="state.twin" type="button" @click="pick(lang, { anyway: true })">{{ t('docs.tr.anyway') }}</button>
            <button v-if="state.status === 'failed'" type="button" @click="pick(lang, options)">{{ t('docs.tr.retry') }}</button>
            <button v-if="state.status === 'done' && doc.can_manage" type="button" @click="pick(lang, { ...options, redo: true })">{{ t('docs.tr.redo') }}</button>
          </template>
        </div>
      </div>
      <div class="preview-body" v-loading="!url && !failed">
        <el-button v-if="failed" @click="load">{{ t('docs.retryPreview') }}</el-button>
        <template v-else-if="url">
          <PdfReader v-if="isPdf(doc.filename)" :key="url" :src="url" @failed="failed = true" />
          <CadReader v-else-if="isCad(doc.filename)" :key="'cad' + url + round" :src="url" :name="doc.filename" :ask="cadAsk" @translated="onTranslated" />
          <img v-else :src="url" :alt="doc.title" @error="failed = true">
        </template>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.preview-actions { display:flex; align-items:center; gap:12px; margin-bottom:10px; flex-wrap:wrap; }
.preview-actions span { flex:1 1 160px; overflow-wrap:anywhere; }
.preview-actions a { color:var(--el-color-primary); }
.preview-tr { display:flex; align-items:center; gap:6px 12px; flex-wrap:wrap; margin-bottom:10px; }
.preview-langs { display:flex; flex:none; border:1px solid var(--el-border-color); border-radius:6px; overflow:hidden; }
.preview-langs button { border:0; padding:0 12px; height:34px; background:var(--el-bg-color); color:inherit; font-size:14px; cursor:pointer; }
.preview-langs button + button { border-left:1px solid var(--el-border-color); }
.preview-langs button.on { background:var(--el-color-primary); color:#fff; }
/* 说明文字长短不一：留够位置，换语言时下面的图纸不跳 */
.preview-state { flex:1 1 320px; min-width:0; min-height:38px; display:flex; flex-wrap:wrap; align-items:center; align-content:center; gap:0 12px; font-size:13px; line-height:19px; color:var(--el-text-color-secondary); }
.preview-state span { overflow-wrap:anywhere; }
.preview-state button { border:0; padding:0; background:none; color:var(--el-color-primary); font-size:13px; line-height:19px; cursor:pointer; }
@media (max-width:700px) { .preview-state { flex-basis:100%; height:76px; overflow:auto; } }
.preview-box.full .preview-tr { display:none; }
.preview-body { display:grid; place-items:center; height:70vh; height:70dvh; background:var(--el-fill-color-light); }
.preview-body { grid-template: minmax(0, 1fr) / minmax(0, 1fr); }
.preview-body img { max-width:100%; max-height:100%; object-fit:contain; }
.preview-actions .el-button { margin-left:0; }
.preview-box.full { position:fixed; inset:0; z-index:3000; display:flex; flex-direction:column; background:var(--el-bg-color);
  padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left); }
.preview-box.full .preview-actions { flex-wrap:nowrap; margin:0; padding:6px 10px; }
.preview-box.full .preview-actions span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.preview-box.full .preview-actions > :not(span):not(.preview-full) { display:none; }
.preview-box.full .preview-body { flex:1; height:auto; min-height:0; }
</style>

<style>
/* 真正全屏时不留页面滚动条的位置，否则右边一条黑边 */
html:has(.preview-box:fullscreen) { scrollbar-gutter:auto; overflow:hidden; }
</style>
