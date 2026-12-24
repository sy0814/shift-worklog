<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { ElButton, ElDialog } from 'element-plus'
import { useI18n } from 'vue-i18n'
import PdfReader from './PdfReader.vue'
import CadReader from './CadReader.vue'
import { isCad, isPdf } from '../docPreview'
import { inApp } from '../nativeApp'
import api, { download } from '../api'

const { t } = useI18n()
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
  doc.value = null
  url.value = ''
  failed.value = false
}
onUnmounted(close)

async function show(row) {
  close()
  const current = requestId
  doc.value = row
  try {
    const { data } = await api.post('/equipment/docs/' + row.id + '/preview')
    if (current !== requestId) return
    url.value = data.url + (Number.isInteger(row.page) && row.page > 0 ? '#page=' + row.page : '')
  } catch {
    if (current === requestId) failed.value = true
  }
}
defineExpose({ show, close })
</script>

<template>
  <el-dialog :model-value="!!doc" width="min(1160px, 96vw)" top="4vh" append-to-body
    :title="doc?.title" :before-close="beforeClose" @update:model-value="value => { if (!value) close() }">
    <div v-if="doc" ref="box" class="preview-box" :class="{ full }">
      <div class="preview-actions">
        <span>{{ doc.filename }}</span>
        <a v-if="url && !isCad(doc.filename)" :href="url" target="_blank" rel="noopener noreferrer">{{ t('docs.openTab') }} ↗</a>
        <el-button size="small" @click="download('/equipment/docs/' + doc.id + '/file', {}, doc.filename)">{{ t('docs.download') }}</el-button>
        <el-button size="small" type="primary" plain class="preview-full" @click="toggleFull">{{ t(full ? 'docs.exitFull' : 'docs.full') }}</el-button>
      </div>
      <div class="preview-body" v-loading="!url && !failed">
        <el-button v-if="failed" @click="show(doc)">{{ t('docs.retryPreview') }}</el-button>
        <template v-else-if="url">
          <PdfReader v-if="isPdf(doc.filename)" :key="url" :src="url" @failed="failed = true" />
          <CadReader v-else-if="isCad(doc.filename)" :key="'cad' + url" :src="url" :name="doc.filename" />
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
