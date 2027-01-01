<script setup>
// 设备关联 WinCC 测点（用户 2026-12-27，docs/LEARNING_DESIGN.md）：程序给建议（和批量关联同一套匹配），人勾选、保存后才算。
// 分「已选」「可能相关」「全部测点」三页：勾选时行高不变，用途和部件只在「已选」里填。
// 「高把握」能一键勾；「可能是」要逐条看，累计值、状态字、多台共用的点后端也不放进一键勾选（quick）。
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  ElButton, ElCheckbox, ElDialog, ElInput, ElMessage, ElOption, ElRadioButton, ElRadioGroup, ElSelect, ElTag,
} from 'element-plus'
import api from '../api'
import { useAuth } from '../stores/auth'
import { translateError } from '../apiErrors'
import { confirmBox } from '../confirm'
import { localText } from '../i18n'
import StatusBits from './StatusBits.vue'

const props = defineProps({ equipment: { type: Object, default: null } })
const auth = useAuth()
let params
const open = defineModel({ type: Boolean })
const { t, locale } = useI18n()
const MAX = 200 // 一次最多画这么多行，再多就搜索
const LIMIT = 200 // 一台设备最多关联这么多点（和后端一致）
const ROLES = ['run', 'fault', 'other']
const data = ref(null)
const links = ref(new Map()) // 点 id → { part_id, role, run_bit, fault_bit, word }；word = 按状态字用
let drafts = new Map() // 取消勾选时留着填过的用途和部件，再勾回来不用重填
const view = ref('pick')
const q = ref('')
const loading = ref(false)
const saving = ref(false)
let saved = ''
let request = 0

const title = computed(() => (props.equipment
  ? `${t('epts.title')} · ${props.equipment.code} ${localText(props.equipment.name, props.equipment.source_lang).text}` : ''))
const items = computed(() => data.value?.items || [])
const pointName = (p) => p.name[locale.value] || p.alias || p.name.zh || p.name.en || p.name.sr || p.item_id
const partName = (p) => p.name[locale.value] || p.name.zh || p.name.sr || p.name.en
const text = (p) => [p.item_id, p.alias, p.name.zh, p.name.sr, p.name.en].join(' ').toLowerCase()
const found = computed(() => {
  const words = q.value.toLowerCase().split(/\s+/).filter(Boolean)
  const has = (p) => links.value.has(p.id)
  const inView = { chosen: has, hint: (p) => p.match && (p.usable || p.linked || has(p)), pick: (p) => p.usable || p.linked || has(p) }[view.value]
  return items.value.filter((p) => inView(p)
    && words.every((w) => text(p).includes(w)))
})
const shown = computed(() => found.value.slice(0, MAX))
// 只勾眼前列出来的：搜索筛掉的、超过显示行数的、不在「可能相关」里的都不算
const suggestions = computed(() => shown.value.filter((p) => p.quick && p.usable && !links.value.has(p.id)))
const hints = computed(() => items.value.filter((p) => p.match && (p.usable || p.linked || links.value.has(p.id))).length)
const noArea = computed(() => !Object.values(props.equipment?.area || {}).some((v) => typeof v === 'string' && v.trim()))
const state = () => JSON.stringify([...links.value].sort((a, b) => a[0] - b[0]).map(([id, l]) => [id, l.part_id, l.role, l.run_bit, l.fault_bit]))
const dirty = computed(() => state() !== saved)

function fill(body) {
  data.value = body
  drafts = new Map()
  links.value = new Map(body.items.filter((p) => p.linked).map((p) => {
    const word = p.kind !== 'bool' && (p.run_bit != null || p.fault_bit != null) // 采集端把它改成开关量后，原来的位不能用了
    return [p.id, { part_id: p.part_id, role: p.role, run_bit: word ? p.run_bit : null, fault_bit: word ? p.fault_bit : null, word, stale: p.kind === 'bool' && (p.run_bit != null || p.fault_bit != null) }]
  }))
  saved = state()
}
watch(open, async (v) => {
  const mine = ++request
  if (!v) return
  params = { plant_id: auth.currentPlant?.id }
  data.value = null
  links.value = new Map()
  saved = state()
  q.value = ''
  loading.value = true
  try {
    const r = await api.get(`/equipment/${props.equipment.id}/wincc-points`, { params })
    if (mine !== request) return
    fill(r.data)
    view.value = links.value.size ? 'chosen' : 'hint'
  } catch { if (mine === request) open.value = false } finally {
    if (mine === request) loading.value = false
  }
})
function toggle(p, on) {
  if (on) {
    links.value.set(p.id, drafts.get(p.id) || { part_id: p.linked ? p.part_id : null, role: p.role, run_bit: p.bits?.run ?? null, fault_bit: p.bits?.fault ?? null, word: !!p.bits })
  } else {
    drafts.set(p.id, { ...links.value.get(p.id) })
    links.value.delete(p.id)
  }
}
// 「状态字」只在页面上是一种用途：存的是 role = other 加第几位
function setRole(p, v) {
  const l = links.value.get(p.id)
  if (l.word) l.kept = { run: l.run_bit, fault: l.fault_bit } // 切走再切回来，填过的位还在
  l.word = v === 'word'
  l.role = l.word ? 'other' : v
  const bits = l.kept || p.bits || { run: 1, fault: 2 }
  l.run_bit = l.word ? bits.run : null
  l.fault_bit = l.word ? bits.fault : null
}
// 两个位都不选，存下来就成了普通数值点，异常预警会误报
const noBits = computed(() => [...links.value.values()].some((l) => l.word && l.run_bit == null && l.fault_bit == null))
const full = computed(() => links.value.size >= LIMIT)
const addable = computed(() => Math.min(suggestions.value.length, LIMIT - links.value.size))
// 累计值关联后异常预警会误报；状态字要核对位；有冲突、别的设备也关联了的要看清楚：这些只能单独勾
const single = (p) => p.quantity === 'total' || p.quantity === 'status' || p.conflict || p.shared
// 搜到的里面还没选的；超过上限的部分不选
const unpicked = computed(() => (q.value.trim() ? shown.value.filter((p) => !links.value.has(p.id) && !single(p)) : []))
const takable = computed(() => Math.min(unpicked.value.length, LIMIT - links.value.size))
const list = ref(null)
// 勾完按钮变灰、光标会丢，移到列表里，接着能按方向键和 Ctrl + 回车
const search = ref(null)
const toList = () => nextTick(() => (list.value?.querySelector('input:not(:disabled)') || search.value)?.focus({ preventScroll: true }))
function addFound() {
  for (const p of unpicked.value.slice(0, takable.value)) toggle(p, true)
  toList()
}
function addAll() {
  for (const p of suggestions.value.slice(0, addable.value)) toggle(p, true)
  toList()
}
// 光标在下拉框里时 Ctrl + 回车会被它截走，先接住；下拉正开着就不管
function quickSave(e) {
  if (e.target.getAttribute?.('aria-expanded') === 'true') return
  e.stopPropagation()
  e.preventDefault()
  save()
}
// 停用的部件只有已经选着时才列出来
const partsFor = (id) => data.value.parts.filter((x) => x.is_active || x.id === links.value.get(id)?.part_id)

// 原来设的位现在用不上（点变成了开关量）：没动过这个点就不带位，后端原样留着；动过才清掉
function linkOut(point_id, l) {
  const out = { point_id, part_id: l.part_id || null, role: l.role }
  const old = l.stale && items.value.find((p) => p.id === point_id)
  if (old && old.part_id === out.part_id && old.role === out.role) return out
  return { ...out, run_bit: l.run_bit, fault_bit: l.fault_bit }
}
async function save() {
  if (!dirty.value || saving.value || noBits.value) return
  saving.value = true
  try {
    const body = { rev: data.value.rev, items: [...links.value].map(([id, l]) => linkOut(id, l)) }
    fill((await api.put(`/equipment/${props.equipment.id}/wincc-points`, body, { params, silent: true })).data)
    ElMessage.success(t('common.saved'))
    open.value = false
  } catch (err) {
    ElMessage.error(translateError(err.response?.data?.detail || '', locale.value, t) || t('common.requestFailed'))
  } finally {
    saving.value = false
  }
}
async function beforeClose(done) {
  if (saving.value) return
  if (dirty.value) {
    try { await confirmBox(t('epts.leave'), { type: 'warning' }) } catch { return }
  }
  done()
}
const cancel = () => beforeClose(() => { open.value = false })
</script>

<template>
  <el-dialog v-model="open" class="epts-dlg" data-enter="ctrl" :title="title" width="min(760px, 94vw)" top="6vh"
             append-to-body :close-on-click-modal="false" :before-close="beforeClose">
    <p class="epts-muted epts-hint">{{ t('epts.hint') }}</p>
    <div class="epts-bar">
      <el-radio-group v-model="view" size="small">
        <el-radio-button value="chosen"><span class="epts-n"><span>{{ t('epts.chosen', { n: links.size }) }}</span><span aria-hidden="true">{{ t('epts.chosen', { n: LIMIT }) }}</span></span></el-radio-button>
        <el-radio-button value="hint">{{ t('epts.hints', { n: hints }) }}</el-radio-button>
        <el-radio-button value="pick">{{ t('epts.pick') }}</el-radio-button>
      </el-radio-group>
      <el-input ref="search" v-model="q" class="epts-q" size="small" clearable :placeholder="t('epts.search')" />
    </div>
    <div class="epts-line">
      <template v-if="view !== 'chosen'">
        <el-button v-if="view === 'hint'" size="small" :disabled="!suggestions.length || full || saving" @click="addAll">{{ t('epts.addAll', { n: addable }) }}</el-button>
        <el-button v-else size="small" :disabled="!takable || saving" @click="addFound">{{ t('epts.addFound', { n: takable }) }}</el-button>
        <span v-if="full" class="epts-muted epts-full">{{ t('epts.full', { n: LIMIT }) }}</span>
      </template>
      <span v-else class="epts-muted">{{ t('epts.roleHint') }}</span>
    </div>
    <div ref="list" v-rove v-loading="loading" class="epts-list" :key="view" @keydown.ctrl.enter.capture="quickSave">
      <template v-if="data">
        <div v-for="p in shown" :key="p.id" class="epts-row">
          <el-checkbox v-if="view !== 'chosen'" :model-value="links.has(p.id)" :disabled="saving || (full && !links.has(p.id))" class="epts-check" @change="(v) => toggle(p, v)">
            <span class="epts-name">{{ pointName(p) }}</span>
          </el-checkbox>
          <div v-else class="epts-name"><b>{{ pointName(p) }}</b></div>
          <div class="epts-muted epts-sub">
            <el-tag v-if="p.match" size="small" :type="p.match === 'high' ? 'success' : 'warning'">{{ t('epts.' + p.match) }}</el-tag>
            <el-tag v-if="p.quantity === 'total'" size="small" type="info">{{ t('eptb.q_total') }}</el-tag>
            <el-tag v-if="p.quantity === 'status'" size="small" type="info">{{ t('eptb.q_status') }}</el-tag>
            <el-tag v-if="!p.usable" size="small" type="info">{{ t('epts.off') }}</el-tag>
            {{ [`${p.source_name} · ${p.item_id}`, p.unit, p.others.length && t('epts.also', { c: p.others.join(', ') })].filter(Boolean).join(' · ') }}
            <div v-if="p.match">{{ t('epts.why', { s: p.why.map((w) => t('eptb.why_' + w)).join(t('epts.sep')) }) }}<b v-if="p.conflict" class="epts-conflict">{{ t('epts.conflict') }}</b></div>
          </div>
          <div v-if="view === 'chosen' && links.has(p.id)" class="epts-set">
            <el-select :model-value="links.get(p.id).word ? 'word' : links.get(p.id).role" size="small" :disabled="saving" :aria-label="t('epts.role')" class="epts-sel" @change="(v) => setRole(p, v)">
              <el-option v-for="r in ROLES" :key="r" :value="r" :label="t('epts.' + r)" :disabled="r !== 'other' && p.kind !== 'bool'" />
              <el-option value="word" :label="t('ebit.word')" :disabled="p.kind === 'bool'" />
            </el-select>
            <el-select v-model="links.get(p.id).part_id" size="small" :disabled="saving" clearable :placeholder="t('epts.part')" :aria-label="t('epts.part')" class="epts-sel">
              <el-option v-for="x in partsFor(p.id)" :key="x.id" :value="x.id" :label="partName(x)" />
            </el-select>
            <el-button size="small" link type="danger" :disabled="saving" @click="toggle(p, false)">{{ t('epts.remove') }}</el-button>
            <StatusBits v-if="links.get(p.id).word" v-model:run="links.get(p.id).run_bit" v-model:fault="links.get(p.id).fault_bit" class="epts-bits" :value="p.value" :bits="p.bits" :disabled="saving" />
          </div>
        </div>
        <p v-if="!shown.length" class="epts-muted">{{ t(q ? 'epts.empty' : view === 'chosen' ? 'epts.none' : view === 'hint' && items.length ? 'epts.noHints' : 'epts.nopts') }}</p>
        <p v-if="view === 'hint' && items.length && noArea" class="epts-muted">{{ t('epts.noArea') }}</p>
        <p v-if="found.length > MAX" class="epts-muted">{{ t('epts.more', { n: MAX }) }}</p>
      </template>
    </div>
    <template #footer>
      <span class="epts-muted epts-sum">{{ noBits ? t('ebit.need') : '' }}</span>
      <el-button @click="cancel">{{ t('common.cancel') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!data || !dirty || noBits" @click="save">{{ t('common.save') }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.epts-muted { color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.5; }
.epts-hint { margin: 0 0 8px; }
.epts-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.epts-n { display: inline-grid; } /* 按三位数占宽，数字变了标签不换行 */
.epts-n > * { grid-area: 1 / 1; }
.epts-n > [aria-hidden] { visibility: hidden; }
.epts-q { flex: 1; min-width: 180px; }
.epts-line { min-height: 40px; display: flex; align-items: center; }
.epts-full { margin-left: 8px; }
.epts-list { height: min(48vh, 460px); overflow-y: auto; scrollbar-gutter: stable; border: 1px solid var(--el-border-color-lighter); border-radius: 4px; padding: 0 10px; }
.epts-row { padding: 6px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.epts-check { height: auto; min-height: 24px; white-space: normal; margin: 0; max-width: 100%; }
.epts-name { overflow-wrap: anywhere; line-height: 1.4; }
.epts-sub { overflow-wrap: anywhere; }
.epts-conflict { margin-left: 8px; color: var(--el-color-warning); }
.epts-set { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 4px; }
.epts-sel { width: 180px; }
.epts-sum { margin-right: 12px; }
.epts-bits { flex-basis: 100%; }
@media (max-width: 767px) { .epts-line { min-height: 48px; } .epts-sel { width: 100%; } .epts-bar :deep(.el-radio-button__inner) { padding-inline: 8px; } }
</style>
