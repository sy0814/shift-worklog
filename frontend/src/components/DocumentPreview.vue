<script setup>
import { onUnmounted, ref } from 'vue'
import { ElButton, ElDialog } from 'element-plus'
import { useI18n } from 'vue-i18n'
import PdfReader from './PdfReader.vue'
import api, { download } from '../api'

const { t } = useI18n()
const doc = ref(null)
const url = ref('')
const failed = ref(false)
let requestId = 0

function close() {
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
    :title="doc?.title" @update:model-value="value => { if (!value) close() }">
    <template v-if="doc">
      <div class="preview-actions">
        <span>{{ doc.filename }}</span>
        <a v-if="url" :href="url" target="_blank" rel="noopener noreferrer">{{ t('docs.openTab') }} ↗</a>
        <el-button size="small" @click="download('/equipment/docs/' + doc.id + '/file', {}, doc.filename)">{{ t('docs.download') }}</el-button>
      </div>
      <div class="preview-body" v-loading="!url && !failed">
        <el-button v-if="failed" @click="show(doc)">{{ t('docs.retryPreview') }}</el-button>
        <template v-else-if="url">
          <PdfReader v-if="/\.pdf$/i.test(doc.filename)" :key="url" :src="url" @failed="failed = true" />
          <img v-else :src="url" :alt="doc.title" @error="failed = true">
        </template>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.preview-actions { display:flex; align-items:center; gap:12px; margin-bottom:10px; flex-wrap:wrap; }
.preview-actions span { flex:1 1 160px; overflow-wrap:anywhere; }
.preview-actions a { color:var(--el-color-primary); }
.preview-body { display:grid; place-items:center; height:70vh; height:70dvh; background:var(--el-fill-color-light); }
.preview-body { grid-template: minmax(0, 1fr) / minmax(0, 1fr); }
.preview-body img { max-width:100%; max-height:100%; object-fit:contain; }
</style>
