<script setup>
// 批量更换备件编码：选表 → 检查 → 确认更换。只改编码（/api/spares/recode）
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElAlert, ElButton, ElDialog, ElMessage, ElPagination, ElRadioButton, ElRadioGroup, ElTable, ElTableColumn } from 'element-plus'
import api, { download } from '../api'
import { confirmBox } from '../confirm'
import { requireStockOnline } from '../spareUi'
import { useNarrow } from '../rowActions'

const PAGE = 50
const visible = defineModel({ type: Boolean })
const emit = defineEmits(['saved'])
const { t, locale } = useI18n()
const narrow = useNarrow() // 手机上备件并到编码那一列，问题原因不用横着滑就能看到
const file = ref(null), fileInput = ref(), preview = ref(null), busy = ref(false), page = ref(1), show = ref('all')
const counts = computed(() => preview.value?.counts || {})
const rows = computed(() => (preview.value?.rows || []).filter(r => show.value === 'all' || r.action === 'error'))
const shown = computed(() => rows.value.slice((page.value - 1) * PAGE, page.value * PAGE))
const state = computed(() => counts.value.error ? 'fix' : counts.value.change ? 'ready' : 'nothing')

function reset() {
  preview.value = null
  page.value = 1
  show.value = 'all'
}
function pick(e) {
  file.value = e.target.files[0] || null
  e.target.value = '' // 改好后再选同名文件也要能触发
  reset()
  inspect()
}
async function inspect() {
  if (!file.value || busy.value || !requireStockOnline(t)) return
  busy.value = true
  reset()
  try {
    const fd = new FormData()
    fd.append('file', file.value)
    fd.append('lang', locale.value)
    preview.value = (await api.post('/spares/recode/preview', fd, { timeout: 120000 })).data
    if (counts.value.error) show.value = 'error'
  } catch { /* api.js 已提示 */ } finally { busy.value = false }
}
async function commit() {
  const n = counts.value.change
  if (!preview.value?.can_commit || busy.value || !requireStockOnline(t)) return
  try {
    await confirmBox(t('recode.confirm', { n }), t('recode.title'), { type: 'warning', confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel') })
  } catch { return }
  busy.value = true
  try {
    const { data } = await api.post('/spares/recode/commit', { token: preview.value.token }, { timeout: 120000 })
    ElMessage.success(t('recode.done', { n: data.changed }))
    visible.value = false
    emit('saved')
  } catch (e) {
    if (e.response?.status === 409) reset() // 检查之后资料变了：要重新检查
  } finally { busy.value = false }
}
function closed() {
  reset()
  file.value = null
}
const nameOf = r => r.name?.[locale.value] || Object.values(r.name || {}).find(Boolean) || ''
</script>

<template>
  <!-- kb-ok: 要先选文件、检查，再点更换；按钮都能用 Tab 到，不给快捷提交 -->
  <el-dialog v-model="visible" :title="t('recode.title')" width="min(920px,96vw)" append-to-body :close-on-click-modal="false"
             :show-close="!busy" :close-on-press-escape="!busy" @closed="closed">
    <p class="srd-hint">{{ t('recode.hint') }}</p>
    <div class="srd-tools">
      <el-button @click="download('/spares/recode/template', { lang: locale }, 'spare-codes.xlsx')">{{ t('recode.template') }}</el-button>
      <el-button type="primary" plain :loading="busy" @click="fileInput.click()">{{ t('spare.chooseExcel') }}</el-button>
      <span class="srd-file">{{ file?.name || '' }}</span>
      <el-button v-if="file && !preview" :disabled="busy" @click="inspect">{{ t('spare.preview') }}</el-button>
      <input ref="fileInput" type="file" accept=".xlsx" hidden @change="pick" />
    </div>
    <div class="srd-body">
      <template v-if="preview">
        <el-alert :type="{ fix: 'error', ready: 'success', nothing: 'warning' }[state]" :closable="false"
                  :title="t('recode.' + state, { n: state === 'fix' ? counts.error : counts.change })" />
        <div class="srd-tools">
          <el-radio-group v-model="show" size="small" @change="page = 1">
            <el-radio-button value="all">{{ t('recode.all') }}</el-radio-button>
            <el-radio-button value="error" :disabled="!counts.error">{{ t('recode.onlyErrors') }}</el-radio-button>
          </el-radio-group>
          <span>{{ t('recode.counts', counts) }}</span>
        </div>
        <el-table :data="shown" size="small" border max-height="380" row-key="row">
          <el-table-column prop="row" :label="t('spare.row')" :width="narrow ? 46 : 62" />
          <el-table-column :label="t('recode.oldCode') + ' → ' + t('recode.newCode')" :min-width="narrow ? 120 : 190">
            <template #default="{ row }">{{ row.old_code || '—' }}<div v-if="row.action !== 'skip'"><b>→ {{ row.new_code || '—' }}</b></div>
              <div v-if="narrow" class="srd-hint">{{ nameOf(row) }} {{ row.model }}</div></template>
          </el-table-column>
          <el-table-column v-if="!narrow" :label="t('recode.part')" min-width="170">
            <template #default="{ row }">{{ nameOf(row) }}<div class="srd-hint">{{ row.model }}</div></template>
          </el-table-column>
          <el-table-column :label="t('recode.result')" :min-width="narrow ? 130 : 190">
            <template #default="{ row }">
              <span :class="'srd-' + row.action">{{ row.errors.length ? row.errors.join(' · ') : t('recode.' + row.action) }}</span>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination v-if="rows.length > PAGE" v-model:current-page="page" :page-size="PAGE" :total="rows.length" layout="prev,pager,next" size="small" />
      </template>
    </div>
    <template #footer>
      <el-button :disabled="busy" @click="visible = false">{{ t('common.close') }}</el-button>
      <el-button type="primary" :disabled="!preview?.can_commit" :loading="busy" @click="commit">{{ t('recode.commit', { n: counts.change || 0 }) }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.srd-hint { color: var(--el-text-color-regular); line-height: 1.6; margin: 0 }
.srd-tools { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 12px 0 }
.srd-tools .el-button + .el-button { margin-left: 0 }
.srd-file { overflow-wrap: anywhere; min-width: 0; font-size: 13px }
.srd-body { min-height: 300px }
.srd-change { color: var(--el-color-success-dark-2) }
.srd-error { color: var(--el-color-danger-dark-2) }
.srd-same, .srd-skip { color: var(--el-text-color-secondary) }
</style>
