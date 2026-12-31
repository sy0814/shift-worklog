<script setup>
// WinCC 测点批量关联：点按位号前缀分组，一组认一次设备。程序只给建议，人勾选、保存后才算。
// 只新增关联，不改、不删已有的；要改到单台的「WinCC 测点」（EquipmentPoints.vue）里改。
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  ElButton, ElCheckbox, ElDialog, ElInput, ElMessage, ElOption, ElPagination, ElRadioButton, ElRadioGroup, ElSelect, ElTag,
} from 'element-plus'
import api from '../api'
import { translateError } from '../apiErrors'
import { confirmBox } from '../confirm'

const open = defineModel({ type: Boolean })
const { t, locale } = useI18n()
const PAGE = 50
const MAX_DEVICES = 200 // 一次最多保存这么多台（和后端一致）
const MAX_POINTS = 5000
const ROLES = ['run', 'fault', 'other']
// 累计值一直涨、状态字是一串位，都不能按「正常范围」判断，关联了只会误报，默认不勾
const SKIP = ['total', 'status']
const rows = ref([])
const devices = ref(new Map())
const view = ref('best')
const q = ref('')
const page = ref(1)
const loading = ref(false)
const saving = ref(false)
const expanded = ref(new Set())
let request = 0

const tri = (n) => n[locale.value] || n.zh || n.sr || n.en || ''
const deviceName = (id) => {
  const d = devices.value.get(id)
  return d ? [d.code, tri(d.name), tri(d.area)].filter(Boolean).join(' · ') : `#${id}`
}
const pointName = (p) => tri(p.name) || p.alias
const isFree = (p) => !p.linked.length && !p.hidden_links
const isDone = (g) => !g.points.some(isFree)
const kind = (g) => (isDone(g) ? 'done' : g.best ? 'best' : 'unknown')
const counts = computed(() => {
  const n = { best: 0, unknown: 0, done: 0 }
  for (const g of rows.value) n[g.view]++
  return n
})
const found = computed(() => {
  const words = q.value.toLowerCase().split(/\s+/).filter(Boolean)
  return rows.value.filter((g) => g.view === view.value && words.every((w) => g.text.includes(w)))
})
const shown = computed(() => found.value.slice((page.value - 1) * PAGE, page.value * PAGE))
watch([view, q], () => { page.value = 1 })

const chosenPoints = (g) => g.points.filter((p) => p.on && !p.linked.includes(g.device))
const ready = computed(() => rows.value.filter((g) => g.on && g.device && chosenPoints(g).length))
const total = computed(() => ready.value.reduce((n, g) => n + chosenPoints(g).length, 0))
const deviceCount = computed(() => new Set(ready.value.map((g) => g.device)).size)
const tooMany = computed(() => deviceCount.value > MAX_DEVICES || total.value > MAX_POINTS)

async function load() {
  const mine = ++request
  loading.value = true
  try {
    const { data } = await api.get('/equipment-points/groups')
    if (mine !== request) return
    devices.value = new Map(data.equipment.map((d) => [d.id, { ...d, text: [d.code, ...Object.values(d.name), ...Object.values(d.area)].join(' ').toLowerCase() }]))
    expanded.value = new Set()
    rows.value = data.groups.map((g) => ({
      ...g, view: kind(g), device: g.best, on: false,
      points: g.points.map((p) => ({ ...p, on: isFree(p) && !SKIP.includes(p.quantity) })),
      text: [g.prefix, g.source_name, ...g.points.flatMap((p) => [p.item_id, p.alias, ...Object.values(p.name)]), ...g.candidates.map((c) => deviceName(c.equipment_id))].join(' ').toLowerCase(),
    })).sort((a, b) => b.points.length - a.points.length || a.prefix.localeCompare(b.prefix))
  } catch { if (mine === request) open.value = false } finally {
    if (mine === request) loading.value = false
  }
}
watch(open, (v) => {
  if (!v) { request++; return }
  rows.value = []
  q.value = ''
  view.value = 'best'
  load()
})

// 下拉框：没输字时只列候选，输了字在全部设备里找；一千多台不全画出来
const pickKey = ref('')
const pickQ = ref('')
function optionsFor(g) {
  const ids = new Set(g.candidates.map((c) => c.equipment_id))
  if (g.device) ids.add(g.device)
  const words = pickKey.value === g.key ? pickQ.value.toLowerCase().split(/\s+/).filter(Boolean) : []
  if (!words.length) return [...ids]
  const hit = []
  for (const d of devices.value.values()) {
    if (words.every((w) => d.text.includes(w))) hit.push(d.id)
    if (hit.length >= 50) break
  }
  return hit
}
function search(g, text) { pickKey.value = g.key; pickQ.value = text }
function pick(g, id) {
  g.device = id || null
  g.on = !!id
}
const whyOf = (g) => g.candidates.find((c) => c.equipment_id === g.device)?.why || []
function toggleOpen(g) {
  const s = new Set(expanded.value)
  if (!s.delete(g.key)) s.add(g.key)
  expanded.value = s
}
const pageReady = computed(() => shown.value.filter((g) => g.device && chosenPoints(g).length))
const allOn = computed(() => pageReady.value.length > 0 && pageReady.value.every((g) => g.on))
function togglePage() {
  const on = !allOn.value
  for (const g of pageReady.value) g.on = on
}

async function save() {
  if (saving.value || !total.value || tooMany.value) return
  try {
    await confirmBox(t('eptb.confirm', { d: deviceCount.value, p: total.value }), { type: 'warning' })
  } catch { return }
  const items = new Map()
  for (const g of ready.value) {
    const list = items.get(g.device) || items.set(g.device, []).get(g.device)
    for (const p of chosenPoints(g)) list.push({ point_id: p.id, role: p.role })
  }
  saving.value = true
  try {
    const { data } = await api.post('/equipment-points/bulk',
      { items: [...items].map(([equipment_id, points]) => ({ equipment_id, points })) }, { silent: true })
    ElMessage.success(t('eptb.saved', { n: data.added }))
    await load()
  } catch (err) {
    ElMessage.error(translateError(err.response?.data?.detail || '', locale.value, t) || t('common.requestFailed'))
  } finally { saving.value = false }
}
async function beforeClose(done) {
  if (saving.value) return
  if (ready.value.length) {
    try { await confirmBox(t('eptb.leave'), { type: 'warning' }) } catch { return }
  }
  done()
}
const cancel = () => beforeClose(() => { open.value = false })

// 缩写表：一行一个「缩写 名称」，可以从 Excel 直接粘贴
const abbrOpen = ref(false)
const abbrText = ref('')
const abbrBusy = ref(false)
let abbrRev = 0
let abbrSaved = ''
const abbrItems = computed(() => abbrText.value.split('\n').map((s) => s.trim()).filter(Boolean).map((line) => {
  const m = line.match(/^([A-Za-z0-9]{1,12})[\s=＝:：,，;；]+(.{1,40})$/)
  return m ? { abbr: m[1].toUpperCase(), name: m[2].trim() } : { bad: line }
}))
const abbrBad = computed(() => {
  const seen = new Set()
  for (const i of abbrItems.value) {
    if (i.bad) return i.bad
    if (seen.has(i.abbr)) return i.abbr
    seen.add(i.abbr)
  }
  return ''
})
function fillAbbr(data) {
  abbrRev = data.rev
  abbrText.value = data.items.map((i) => `${i.abbr} ${i.name}`).join('\n')
  abbrSaved = abbrText.value
}
async function openAbbr() {
  abbrBusy.value = true
  try {
    fillAbbr((await api.get('/equipment-points/abbr')).data)
    abbrOpen.value = true
  } catch { /* api 已提示 */ } finally { abbrBusy.value = false }
}
async function saveAbbr() {
  if (abbrBusy.value || abbrBad.value) return
  // 重新分组会清掉还没保存的勾选，先问
  if (ready.value.length) {
    try { await confirmBox(t('eptb.leave'), { type: 'warning' }) } catch { return }
  }
  abbrBusy.value = true
  try {
    await api.put('/equipment-points/abbr', { rev: abbrRev, items: abbrItems.value }, { silent: true })
    abbrOpen.value = false
    ElMessage.success(t('common.saved'))
    await load()
  } catch (err) {
    ElMessage.error(translateError(err.response?.data?.detail || '', locale.value, t) || t('common.requestFailed'))
  } finally { abbrBusy.value = false }
}
async function closeAbbr(done) {
  if (abbrBusy.value) return
  if (abbrText.value !== abbrSaved) {
    try { await confirmBox(t('eptb.abbrLeave'), { type: 'warning' }) } catch { return }
  }
  done()
}
</script>

<template>
  <el-dialog v-model="open" class="eptb-dlg" data-enter="cancel" :title="t('eptb.title')" width="min(1080px, 96vw)" top="4vh"
             append-to-body :close-on-click-modal="false" :before-close="beforeClose">
    <p class="eptb-muted eptb-hint">{{ t('eptb.hint') }}</p>
    <div class="eptb-bar">
      <el-radio-group v-model="view" size="small">
        <el-radio-button v-for="v in ['best', 'unknown', 'done']" :key="v" :value="v">{{ t('eptb.' + v, { n: counts[v] }) }}</el-radio-button>
      </el-radio-group>
      <el-input v-model="q" class="eptb-q" size="small" clearable :placeholder="t('eptb.search')" />
      <el-button size="small" :disabled="view === 'done' || !pageReady.length || saving" @click="togglePage">{{ t(allOn ? 'eptb.unpickPage' : 'eptb.pickPage') }}</el-button>
      <el-button size="small" :loading="abbrBusy" :disabled="saving || loading" @click="openAbbr">{{ t('eptb.abbr') }}</el-button>
    </div>
    <div v-loading="loading" class="eptb-list" :key="view + page">
      <div v-for="g in shown" :key="g.key" class="eptb-row">
        <div class="eptb-main">
          <el-checkbox v-model="g.on" class="eptb-check" :disabled="saving || !g.device || !chosenPoints(g).length" :aria-label="g.prefix" />
          <div class="eptb-id">
            <b>{{ g.prefix }}</b>
            <div class="eptb-muted">{{ g.source_name }} · {{ t('eptb.points', { a: g.device ? chosenPoints(g).length : g.points.filter((p) => p.on).length, n: g.points.length }) }}</div>
          </div>
          <div class="eptb-dev">
            <el-select :model-value="g.device" size="small" filterable clearable :disabled="saving" :placeholder="t('eptb.device')" :aria-label="t('eptb.device')"
                       :filter-method="(s) => search(g, s)" :no-data-text="t('eptb.typeToFind')" class="eptb-sel" @change="(v) => pick(g, v)" @visible-change="(v) => v && search(g, '')">
              <el-option v-for="id in optionsFor(g)" :key="id" :value="id" :label="deviceName(id)" />
            </el-select>
            <div class="eptb-why">
              <el-tag v-for="w in whyOf(g)" :key="w" size="small" :type="w === 'linked' || w === 'screen' ? 'success' : 'info'">{{ t('eptb.why_' + w) }}</el-tag>
              <span v-if="!g.best && g.candidates.length && !g.device" class="eptb-muted">{{ t('eptb.maybe', { n: g.candidates.length }) }}</span>
            </div>
          </div>
          <el-button size="small" link type="primary" class="eptb-more" :aria-expanded="expanded.has(g.key)" @click="toggleOpen(g)">{{ t(expanded.has(g.key) ? 'eptb.fold' : 'eptb.unfold') }}</el-button>
        </div>
        <div v-if="expanded.has(g.key)" class="eptb-pts">
          <div v-for="p in g.points" :key="p.id" class="eptb-pt">
            <el-checkbox v-model="p.on" class="eptb-pc" :disabled="saving || p.linked.includes(g.device)">
              <span>{{ p.item_id }}</span>
              <span v-if="pointName(p)" class="eptb-muted"> {{ pointName(p) }}</span>
              <span v-if="p.unit" class="eptb-muted"> [{{ p.unit }}]</span>
            </el-checkbox>
            <el-select v-if="p.kind === 'bool'" v-model="p.role" size="small" :disabled="saving" :aria-label="t('epts.role')" class="eptb-role">
              <el-option v-for="r in ROLES" :key="r" :value="r" :label="t('epts.' + r)" />
            </el-select>
            <el-tag v-else size="small" type="info">{{ t('eptb.q_' + p.quantity) }}</el-tag>
            <span v-if="p.linked.length || p.hidden_links" class="eptb-muted eptb-linked">{{ t('eptb.linked', { c: p.linked.map((id) => devices.get(id)?.code || '#' + id).join(', ') || p.hidden_links }) }}</span>
          </div>
        </div>
      </div>
      <p v-if="!loading && !shown.length" class="eptb-muted">{{ t(q ? 'eptb.empty' : 'eptb.none') }}</p>
    </div>
    <div class="eptb-page">
      <el-pagination v-if="found.length > PAGE" v-model:current-page="page" size="small" layout="prev, pager, next" :pager-count="5" :page-size="PAGE" :total="found.length" />
    </div>
    <template #footer>
      <span class="eptb-muted eptb-sum">{{ tooMany ? t('eptb.tooMany', { d: MAX_DEVICES, p: MAX_POINTS }) : t('eptb.sum', { d: deviceCount, p: total }) }}</span>
      <el-button @click="cancel">{{ t('common.close') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="loading || !total || tooMany" @click="save">{{ t('eptb.save') }}</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="abbrOpen" data-enter="ctrl" :title="t('eptb.abbr')" width="min(520px, 94vw)" append-to-body :close-on-click-modal="false" :before-close="closeAbbr">
    <p class="eptb-muted eptb-hint">{{ t('eptb.abbrHint') }}</p>
    <el-input v-model="abbrText" type="textarea" :rows="12" :placeholder="t('eptb.abbrPh')" :aria-label="t('eptb.abbr')" />
    <p class="eptb-bad">{{ abbrBad ? t('eptb.abbrBad', { s: abbrBad }) : '' }}</p>
    <template #footer>
      <el-button @click="closeAbbr(() => { abbrOpen = false })">{{ t('common.cancel') }}</el-button>
      <el-button type="primary" :loading="abbrBusy" :disabled="!!abbrBad" @click="saveAbbr">{{ t('common.save') }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.eptb-muted { color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.5; }
.eptb-hint { margin: 0 0 8px; }
.eptb-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 8px; }
.eptb-bar .el-button + .el-button { margin-left: 0; }
.eptb-q { flex: 1; min-width: 180px; }
.eptb-list { height: min(56vh, 560px); overflow-y: auto; scrollbar-gutter: stable; border: 1px solid var(--el-border-color-lighter); border-radius: 4px; padding: 0 10px; }
.eptb-row { padding: 6px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.eptb-main { display: grid; grid-template-columns: 24px minmax(150px, 1fr) minmax(260px, 1.6fr) auto; gap: 4px 10px; align-items: start; }
.eptb-check { height: 24px; }
.eptb-id { overflow-wrap: anywhere; line-height: 1.5; min-width: 0; }
.eptb-sel { width: 100%; }
.eptb-why { display: flex; flex-wrap: wrap; gap: 4px; min-height: 24px; margin-top: 4px; align-items: center; }
.eptb-more { height: 24px; }
.eptb-pts { margin: 4px 0 4px 34px; }
.eptb-pt { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; padding: 2px 0; }
.eptb-pc { height: auto; min-height: 24px; white-space: normal; margin: 0; flex: 1; min-width: 200px; overflow-wrap: anywhere; }
.eptb-role { width: 150px; }
.eptb-page { height: 32px; display: flex; align-items: center; justify-content: center; }
.eptb-sum { margin-right: 12px; }
.eptb-bad { min-height: 20px; margin: 4px 0 0; font-size: 12px; color: var(--el-color-danger); overflow-wrap: anywhere; }
@media (max-width: 767px) {
  .eptb-main { grid-template-columns: 24px minmax(0, 1fr) auto; }
  .eptb-dev { grid-column: 2 / -1; grid-row: 2; }
  .eptb-pts { margin-left: 0; }
  .eptb-sum { display: block; margin: 0 0 8px; }
}
</style>
