<script setup>
// WinCC 测点批量关联：点按位号前缀分组，一组认一次设备。程序只给建议，人勾选、保存后才算。
// 只新增关联，不改、不删已有的；要改到单台的「WinCC 测点」（EquipmentPoints.vue）里改。
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  ElButton, ElCheckbox, ElDialog, ElInput, ElMessage, ElOption, ElPagination, ElRadioButton, ElRadioGroup, ElSelect, ElTag,
} from 'element-plus'
import api from '../api'
import StatusBits from './StatusBits.vue'
import SharedNote from './SharedNote.vue'
import { useAuth } from '../stores/auth'
import { translateError } from '../apiErrors'
import { confirmBox } from '../confirm'

const auth = useAuth()
let params
const open = defineModel({ type: Boolean })
const { t, locale } = useI18n()
const PAGE = 50
const MAX_DEVICES = 200 // 一次最多保存这么多台（和后端一致）
const MAX_POINTS = 5000
const PER_DEVICE = 200
const MAX_ABBR = 500
const ROLES = ['run', 'fault', 'other']
// 累计值一直涨，不能按「正常范围」判断；没有定下第几位的状态字也不行。关联了只会误报，默认不勾
const skip = (p) => p.quantity === 'total' || (p.quantity === 'status' && p.run_bit == null && p.fault_bit == null)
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
// 只剩默认不勾的点也算做完，不然会一直留在「有建议」里；一个都没关联过的不算
const isDone = (g) => !g.points.some((p) => isFree(p) && !(skip(p) && g.points.some((x) => !isFree(x))))
const kind = (g) => (isDone(g) ? 'done' : g.best ? 'best' : 'unknown')
const counts = computed(() => {
  const n = { best: 0, unknown: 0, done: 0 }
  for (const g of rows.value) n[g.view]++
  return n
})
const found = computed(() => {
  const words = q.value.toLowerCase().split(/\s+/).filter(Boolean)
  return rows.value.filter((g) => g.view === view.value && words.every((w) => g.text.includes(w) || (g.device && devices.value.get(g.device)?.text.includes(w))))
})
const shown = computed(() => found.value.slice((page.value - 1) * PAGE, page.value * PAGE))
watch([view, q], () => { page.value = 1 })

const chosenPoints = (g) => g.points.filter((p) => p.on && !p.linked.includes(g.device))
const ready = computed(() => rows.value.filter((g) => g.on && g.device && chosenPoints(g).length))
const total = computed(() => ready.value.reduce((n, g) => n + chosenPoints(g).length, 0))
// 几组可以是同一台设备，合起来算
const perDevice = computed(() => {
  const n = new Map()
  for (const g of ready.value) n.set(g.device, (n.get(g.device) || 0) + chosenPoints(g).length)
  return n
})
const deviceCount = computed(() => perDevice.value.size)
const overfull = computed(() => [...perDevice.value].find(([id, n]) => n + (devices.value.get(id)?.linked_count || 0) > PER_DEVICE)?.[0])
// 状态字两个位都不选，存下来就成了普通数值点，异常预警会误报
const noBits = computed(() => ready.value.find((g) => chosenPoints(g).some((p) => p.quantity === 'status' && p.kind !== 'bool' && p.run_bit == null && p.fault_bit == null)))
const problem = computed(() => {
  if (noBits.value) return `${noBits.value.prefix}：${t('ebit.need')}`
  if (deviceCount.value > MAX_DEVICES || total.value > MAX_POINTS) return t('eptb.tooMany', { d: MAX_DEVICES, p: MAX_POINTS })
  return overfull.value ? t('eptb.overfull', { c: devices.value.get(overfull.value)?.code, n: PER_DEVICE }) : ''
})

// 外厂设备后端不让关联，公司共用的除外
const fits = (d, g) => !!d && (d.company_shared || d.plant_id === g.plant_id)
// 重新读取后，把没保存的改动放回去（saved = 刚存好的组：没存的点也留着改动，只是整组不再勾）
function restore(old, saved) {
  for (const g of rows.value) {
    const was = old.get(g.key)
    if (!was) continue
    if (!was.touched && !was.on) continue
    if (was.touched) {
      g.touched = true
      g.device = fits(devices.value.get(was.device), g) ? was.device : null
    }
    g.on = was.on && !saved.has(g.key) && !!g.device && g.device === was.device
    const pts = new Map(was.points.map((p) => [p.id, p]))
    for (const p of g.points) {
      const x = pts.get(p.id)
      if (!x) p.on = false // 刚冒出来的点没人核对过，不能跟着整组存进去
      else if (!p.linked.includes(g.device)) {
        // 只放回人亲手改过的，默认值按最新数据算；期间被别人关联走的不再勾
        const taken = p.linked.some((id) => !x.linked.includes(id)) || p.hidden_links > x.hidden_links
        p.onSet = x.onSet
        p.on = !taken && (x.onSet ? x.on : p.on && x.on)
        if (x.roleSet && p.kind === x.kind) { p.role = x.role; p.roleSet = true }
        // 类型变了，旧用途不能用；手选过位、现在却认不出是状态字的，不勾，等人再看
        if (x.bitsSet && p.kind === x.kind && p.quantity === 'status') { p.run_bit = x.run_bit; p.fault_bit = x.fault_bit; p.bitsSet = true }
        else if (x.bitsSet) { p.on = false; p.onSet = true }
      }
    }
  }
}
// exact = 刚才提交的都是新增的；有跳过的说明别人先存了，用途和位以他的为准，不能拿本页的当结果
async function load(saved = new Set(), exact = true) {
  const mine = ++request
  const old = new Map(rows.value.map((g) => [g.key, g]))
  loading.value = true
  try {
    const { data } = await api.get('/equipment-points/groups', { params })
    if (mine !== request) return
    devices.value = new Map(data.equipment.map((d) => [d.id, { ...d, text: [d.code, ...Object.values(d.name), ...Object.values(d.area)].join(' ').toLowerCase() }]))
    for (const g of data.groups) for (const p of g.points) { p.run_bit = p.bits?.run ?? null; p.fault_bit = p.bits?.fault ?? null }
    rows.value = data.groups.map((g) => ({
      ...g, view: kind(g), device: g.best, on: false, touched: false,
      points: g.points.map((p) => ({ ...p, on: isFree(p) && !skip(p) })),
      text: [g.prefix, g.source_name, ...g.points.flatMap((p) => [p.item_id, p.alias, ...Object.values(p.name)]), ...g.candidates.map((c) => deviceName(c.equipment_id))].join(' ').toLowerCase(),
    })).sort((a, b) => b.points.length - a.points.length || a.prefix.localeCompare(b.prefix))
    restore(old, saved)
    page.value = Math.max(1, Math.min(page.value, Math.ceil(found.value.length / PAGE)))
  } catch {
    if (mine !== request) return
    // 第一次就读不到才关窗；重新读取失败时留着没保存的选择，只去掉刚存好的
    if (!old.size) open.value = false
    else for (const g of rows.value) if (saved.has(g.key)) {
      // 已经存进去了，先在本页记上，免得再选同一台时算错上限
      const pts = chosenPoints(g)
      devices.value.get(g.device).linked_count += pts.length
      for (const p of pts) {
        p.linked.push(g.device)
        p.on = false // 换一台设备时不能跟着再存一次
        if (exact) { p.linked_roles[g.device] = p.role; p.linked_bits[g.device] = { run: p.run_bit, fault: p.fault_bit } }
      }
      g.on = false
      g.view = kind(g)
    }
  } finally {
    if (mine === request) loading.value = false
  }
}
watch(open, (v) => {
  if (!v) { request++; return }
  params = { plant_id: auth.currentPlant?.id }
  rows.value = []
  expanded.value = new Set()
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
    if (fits(d, g) && words.every((w) => d.text.includes(w))) hit.push(d.id)
    if (hit.length >= 50) break
  }
  return hit
}
function search(g, text) { pickKey.value = g.key; pickQ.value = text }
// 关上时才清。打开时不能清：键盘直接输字会先搜索、再触发打开，清了就变回候选，容易选错设备
function closed(g, shownNow) { if (!shownNow && pickKey.value === g.key) search(g, '') }
function pick(g, id) {
  g.device = id || null
  g.on = !!id
  g.touched = true
}
const bitText = (b) => [b?.run != null && `${t('epts.run')} = ${t('ebit.bit', { n: b.run })}`, b?.fault != null && `${t('epts.fault')} = ${t('ebit.bit', { n: b.fault })}`].filter(Boolean).join(' · ')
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
  if (saving.value || !total.value || problem.value) return
  try {
    // 没展开的组看不到位，这里再提醒一次
    const words = ready.value.flatMap(chosenPoints).filter((p) => p.run_bit != null || p.fault_bit != null).length
    await confirmBox([t('eptb.confirm', { d: deviceCount.value, p: total.value }), words && t('ebit.confirm', { n: words })].filter(Boolean).join(' '), { type: 'warning' })
  } catch { return }
  const items = new Map()
  const saved = new Set(ready.value.map((g) => g.key))
  for (const g of ready.value) {
    const list = items.get(g.device) || items.set(g.device, []).get(g.device)
    for (const p of chosenPoints(g)) list.push({ point_id: p.id, role: p.role, run_bit: p.run_bit, fault_bit: p.fault_bit })
  }
  saving.value = true
  try {
    const { data } = await api.post('/equipment-points/bulk',
      { items: [...items].map(([equipment_id, points]) => ({ equipment_id, points })) }, { params, silent: true })
    ElMessage.success(t('eptb.saved', { n: data.added }))
    await load(saved, !data.skipped)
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
let abbrOld = []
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
const abbrError = computed(() => (abbrItems.value.length > MAX_ABBR ? t('eptb.abbrMany', { n: MAX_ABBR })
  : abbrBad.value ? t('eptb.abbrBad', { s: abbrBad.value }) : ''))
function fillAbbr(data) {
  abbrRev = data.rev
  abbrOld = data.items
  abbrText.value = data.items.map((i) => `${i.abbr} ${i.name}`).join('\n')
  abbrSaved = abbrText.value
}
async function openAbbr() {
  abbrBusy.value = true
  try {
    const { data } = await api.get('/equipment-points/abbr', { params })
    if (!open.value) return
    fillAbbr(data)
    abbrOpen.value = true
  } catch { /* api 已提示 */ } finally { abbrBusy.value = false }
}
async function saveAbbr() {
  if (abbrBusy.value || abbrError.value) return
  // 全公司共用，删掉的先问一声
  const now = new Set(abbrItems.value.map((i) => i.abbr))
  const gone = abbrOld.filter((i) => !now.has(i.abbr.toUpperCase()))
  if (gone.length) {
    try { await confirmBox(t('eptb.abbrDel', { n: gone.length, s: gone.slice(0, 5).map((i) => i.abbr).join(', ') }), { type: 'warning' }) } catch { return }
  }
  abbrBusy.value = true
  try {
    await api.put('/equipment-points/abbr', { rev: abbrRev, items: abbrItems.value }, { params, silent: true })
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
    <div v-rove v-loading="loading" class="eptb-list" :key="view + page">
      <div v-for="g in shown" :key="g.key" class="eptb-row">
        <div class="eptb-main">
          <el-checkbox v-model="g.on" class="eptb-check" :disabled="saving || !g.device || !chosenPoints(g).length" :aria-label="g.prefix" />
          <div class="eptb-id">
            <b>{{ g.prefix }}</b>
            <div class="eptb-muted">{{ g.source_name }}（{{ g.source }}）· {{ t('eptb.points', { a: g.device ? chosenPoints(g).length : g.points.filter((p) => p.on).length, n: g.points.length }) }}</div>
          </div>
          <div class="eptb-dev">
            <el-select :model-value="g.device" size="small" filterable clearable :disabled="saving" :placeholder="t('eptb.device')" :aria-label="t('eptb.device')"
                       :filter-method="(s) => search(g, s)" :no-data-text="t('eptb.typeToFind')" class="eptb-sel" @change="(v) => pick(g, v)" @visible-change="(v) => closed(g, v)">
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
            <el-checkbox v-model="p.on" class="eptb-pc" :disabled="saving || p.linked.includes(g.device)" @change="g.touched = p.onSet = true">
              <span>{{ p.item_id }}</span>
              <span v-if="pointName(p)" class="eptb-muted"> {{ pointName(p) }}</span>
              <span v-if="p.unit" class="eptb-muted"> [{{ p.unit }}]</span>
            </el-checkbox>
            <el-tag v-if="p.linked.includes(g.device)" size="small" type="success">{{ [p.kind === 'bool' && p.linked_roles[g.device] ? t('epts.' + p.linked_roles[g.device]) : t('eptb.q_' + p.quantity), bitText(p.linked_bits[g.device])].filter(Boolean).join(' · ') }}</el-tag>
            <el-select v-else-if="p.kind === 'bool'" v-model="p.role" size="small" :disabled="saving" :aria-label="t('epts.role')" class="eptb-role" @change="g.touched = p.roleSet = true">
              <el-option v-for="r in ROLES" :key="r" :value="r" :label="t('epts.' + r)" />
            </el-select>
            <el-tag v-else size="small" type="info">{{ t('eptb.q_' + p.quantity) }}</el-tag>
            <span v-if="p.linked.length || p.hidden_links" class="eptb-muted eptb-linked">{{ t('eptb.linked', { c: p.linked.map((id) => devices.get(id)?.code || '#' + id).join(', ') || p.hidden_links }) }}</span>
            <StatusBits v-if="p.quantity === 'status' && p.kind !== 'bool' && !p.linked.includes(g.device)" v-model:run="p.run_bit" v-model:fault="p.fault_bit" class="eptb-bits"
                        :value="p.value" :bits="p.bits" :disabled="saving" @change="g.touched = p.bitsSet = true" />
          </div>
        </div>
      </div>
      <p v-if="!loading && !shown.length" class="eptb-muted">{{ t(q ? 'eptb.empty' : 'eptb.none') }}</p>
    </div>
    <div class="eptb-page">
      <el-pagination v-if="found.length > PAGE" v-model:current-page="page" size="small" layout="prev, pager, next" :pager-count="5" :page-size="PAGE" :total="found.length" />
    </div>
    <template #footer>
      <span class="eptb-muted eptb-sum">{{ problem || t('eptb.sum', { d: deviceCount, p: total }) }}</span>
      <el-button @click="cancel">{{ t('common.close') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="loading || !total || !!problem" @click="save">{{ t('eptb.save') }}</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="abbrOpen" data-enter="ctrl" :title="t('eptb.abbr')" width="min(520px, 94vw)" append-to-body :close-on-click-modal="false" :before-close="closeAbbr">
    <SharedNote v-if="auth.multiPlant" />
    <p class="eptb-muted eptb-hint">{{ t('eptb.abbrHint') }}</p>
    <el-input v-model="abbrText" type="textarea" :rows="12" :disabled="abbrBusy" :placeholder="t('eptb.abbrPh')" :aria-label="t('eptb.abbr')" />
    <p class="eptb-bad">{{ abbrError }}</p>
    <template #footer>
      <el-button @click="closeAbbr(() => { abbrOpen = false })">{{ t('common.cancel') }}</el-button>
      <el-button type="primary" :loading="abbrBusy" :disabled="!!abbrError" @click="saveAbbr">{{ t('common.save') }}</el-button>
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
.eptb-more { height: 24px; min-width: 72px; }
.eptb-pts { margin: 4px 0 4px 34px; }
.eptb-pt { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; padding: 2px 0; }
.eptb-pc { height: auto; min-height: 24px; white-space: normal; margin: 0; flex: 1; min-width: 200px; overflow-wrap: anywhere; }
.eptb-role { width: 150px; }
.eptb-bits { flex-basis: 100%; padding-left: 22px; }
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
