<script setup>
// 一次识别多张照片：选照片（或部件列表里勾选的已有图片）→ 点「开始识别」才逐张发出去 → 核对 → 保存勾选的。
// 能和现有部件 / 备件对上的只补空白栏目，已有内容不改；对不上的新建。保存用原来的接口，权限和留痕不变。
import { computed, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElCheckbox, ElDialog, ElInput, ElMessage, ElOption, ElSelect } from 'element-plus'
import api from '../api'
import { translateError } from '../apiErrors'
import { localText } from '../i18n'
import { clearUndo } from '../undo'
import { confirmLeave } from '../unsaved'
import { norm, partMatches } from '../spareMatch'
import { spareName } from '../spareUi'
import { AI_FIELDS, compare, FIELD_LABEL, MAX_PHOTOS, readPhoto } from '../partPhoto'

// rows：这台设备现有的部件；selected：打开时勾选的部件（用它们自己的图片）
const props = defineProps({ kind: { type: String, required: true }, equipment: { type: Object, default: null },
  rows: { type: Array, default: () => [] }, selected: { type: Array, default: () => [] } })
const open = defineModel({ type: Boolean })
const emit = defineEmits(['saved'])
const { t, locale } = useI18n()
const photos = ref([]), running = ref(false), saving = ref(false), done = ref(0), total = ref(0), input = ref()
const known = ref([]) // 能归到的现有部件 / 备件
let control = null, key = 0, changed = false
const nameOf = x => (props.kind === 'part' ? localText(x.name).text : `${x.code} · ${spareName(x)}`)
const optionText = x => [nameOf(x), x.model].filter(Boolean).join(' · ')
const waiting = computed(() => photos.value.filter(p => p.state === 'waiting').length)
const failed = computed(() => photos.value.filter(p => p.state === 'error').length)
const results = computed(() => photos.value.flatMap(p => p.parts))
const target = r => known.value.find(x => x.id === r.target) || null
const diff = r => compare(props.kind, target(r) || {}, r)
const label = f => t(FIELD_LABEL[f])
const semi = () => (locale.value === 'zh' ? '；' : '; ')
const fillText = r => Object.entries(diff(r).fill).map(([f, v]) => `${label(f)} ${v}`).join(semi())
const differText = r => diff(r).differs.map(d => t('pai.was', { f: label(d.field), old: d.old, now: d.now })).join(semi())
const canPhoto = (p, r) => !!p.file && (!target(r) || !target(r).photo_url || target(r).photo_from_spare || target(r).photo_from_part)
const withPhoto = (p, r) => r.usePhoto && canPhoto(p, r)
const problem = r => (r.target ? '' : !r.name.trim() ? t('pai.needName') : props.kind === 'spare' && !r.model.trim() ? t('pai.needModel') : '')
const useful = (p, r) => !r.target || Object.keys(diff(r).fill).length > 0 || withPhoto(p, r)
const savable = (p, r) => r.use && !r.saved && !problem(r) && useful(p, r)
const ready = computed(() => photos.value.reduce((n, p) => n + p.parts.filter(r => savable(p, r)).length, 0))

function drop(photo) {
  if (photo.file) URL.revokeObjectURL(photo.url)
  photos.value = photos.value.filter(p => p !== photo)
}
function clear() {
  control?.abort()
  control = null
  photos.value.forEach(p => p.file && URL.revokeObjectURL(p.url))
  photos.value = []
  running.value = false
}
watch(open, shown => {
  clear()
  if (!shown) return
  changed = false
  known.value = [...props.rows]
  const own = props.selected.filter(r => r.photo_url && !r.photo_from_spare)
  if (own.length < props.selected.length) ElMessage.info(t('pai.noOwnPhoto', { n: props.selected.length - own.length }))
  if (own.length > MAX_PHOTOS) ElMessage.warning(t('pai.limit', { n: MAX_PHOTOS }))
  photos.value = own.slice(0, MAX_PHOTOS).map(r => ({ key: ++key, file: null, savedId: r.id, url: r.photo_url, title: nameOf(r), state: 'waiting', note: '', parts: [] }))
})
onUnmounted(clear)

function add(event) {
  const files = [...event.target.files]
  event.target.value = ''
  const room = MAX_PHOTOS - photos.value.length
  if (files.length > room) ElMessage.warning(t('pai.limit', { n: MAX_PHOTOS }))
  for (const file of files.slice(0, room)) {
    photos.value.push({ key: ++key, file, savedId: null, url: URL.createObjectURL(file), title: '', state: 'waiting', note: '', parts: [] })
  }
}

/** 备件在服务器上找型号、厂家一样的；部件直接和这台设备的比 */
async function findMatch(part, signal) {
  if (!norm(part.model)) return null
  if (props.kind === 'part') return known.value.find(x => norm(x.model) === norm(part.model) && (!norm(x.manufacturer) || !norm(part.manufacturer) || norm(x.manufacturer) === norm(part.manufacturer)))
  const { data } = await api.get('/spares', { params: { q: part.model, page_size: 50 }, silent: true, signal })
  for (const s of data.items) if (!known.value.some(x => x.id === s.id)) known.value.push(s)
  return known.value.find(x => partMatches({ model: part.model, manufacturer: part.manufacturer }, x))
}

async function settle(photo, parts, signal) {
  const list = []
  let own = photo.savedId // 已有部件的图片：先找对得上它的那一项，没有就用第一项
  const first = own ? Math.max(0, parts.findIndex(p => partMatches(p, known.value.find(x => x.id === own) || {}))) : -1
  for (const [i, p] of parts.entries()) {
    const r = { name: p.name || '', model: p.model || '', manufacturer: p.manufacturer || '', order_number: p.order_number || '',
      technical_parameters: p.technical_parameters || '', unclear: p.unclear || [], use: true, repeat: false, usePhoto: parts.length === 1,
      target: 0, id: null, saved: false, busy: false, error: '' }
    r.target = i === first ? own : (await findMatch(p, signal))?.id || 0
    r.repeat = [...results.value, ...list].some(x => norm(x.model) && norm(x.model) === norm(r.model) && norm(x.manufacturer) === norm(r.manufacturer) && x.target === r.target)
    r.use = !r.repeat
    list.push(r)
  }
  return list
}

async function start(states) {
  if (running.value) return
  const queue = photos.value.filter(p => states.includes(p.state))
  const mine = control = new AbortController()
  running.value = true
  done.value = 0
  total.value = queue.length
  for (const photo of queue) {
    if (control !== mine || !photos.value.includes(photo)) continue
    photo.state = 'running'
    photo.note = ''
    try {
      const result = await readPhoto({ kind: props.kind, equipmentId: props.equipment?.id, file: photo.file,
        savedId: photo.savedId, lang: locale.value, signal: mine.signal })
      const parts = await settle(photo, result.parts || [], mine.signal)
      if (control !== mine) return
      photo.parts = parts
      photo.unread = result.unread || 0
      photo.state = result.status === 'ok' && !parts.length ? 'none' : result.status
    } catch (err) {
      if (control !== mine) return
      const detail = err.response?.data?.detail
      photo.state = 'error'
      photo.note = typeof detail === 'string' ? translateError(detail, locale.value, t) : t('common.requestFailed')
      // 没配置、没权限、次数用完、模型不支持图片：后面的也一样，不再继续发
      if ([401, 403, 404, 422, 429, 503].includes(err.response?.status) || !err.response) break
    }
    done.value++
  }
  if (control === mine) { control = null; running.value = false }
}
function stop() {
  control?.abort()
  control = null
  running.value = false
  photos.value.forEach(p => { if (p.state === 'running') p.state = 'waiting' })
}

const base = () => (props.kind === 'part' ? `/equipment/${props.equipment.id}/parts` : '/spares')
async function create(r) {
  const fields = Object.fromEntries(AI_FIELDS[props.kind].map(f => [f, r[f].trim()]))
  const name = { [locale.value]: r.name.trim() }
  if (props.kind === 'spare') return (await api.post('/spares', { name, lang: locale.value, ...fields }, { silent: true })).data
  const before = new Set(known.value.map(x => x.id))
  const { data } = await api.post(base(), { name, quantity: 1, ...fields }, { silent: true })
  const added = data.filter(x => !before.has(x.id))
  known.value = data
  return added.at(-1)
}
async function update(r) {
  const row = target(r), { fill } = diff(r)
  if (!Object.keys(fill).length) return
  const expected = Object.fromEntries(Object.keys(fill).map(f => [f, row[f] ?? null]))
  const { data } = await api.patch(`${base()}/${row.id}`, { ...fill, expected }, { silent: true })
  const fresh = props.kind === 'part' ? data.find(x => x.id === row.id) : data
  Object.assign(row, fresh)
}
async function saveOne(photo, r) {
  r.error = ''
  r.busy = true
  try {
    if (r.target) await update(r)
    else {
      const wantPhoto = withPhoto(photo, r)
      const made = await create(r)
      if (!known.value.some(x => x.id === made.id)) known.value.push(made)
      r.target = made.id // 图片没传成功再点保存时，只补传图片，不会再建一个
      r.usePhoto = wantPhoto
    }
    changed = true
    if (withPhoto(photo, r)) {
      const data = new FormData()
      data.append('file', photo.file)
      await api.post(`${base()}/${r.target}/photo`, data, { silent: true })
    }
    r.saved = true
  } catch (err) {
    const detail = err.response?.data?.detail
    r.error = typeof detail === 'string' ? translateError(detail, locale.value, t) : t('common.requestFailed')
  } finally { r.busy = false }
}
async function save() {
  if (saving.value || running.value) return
  saving.value = true
  let ok = 0, bad = 0
  for (const photo of photos.value) for (const r of photo.parts) {
    if (!savable(photo, r)) continue
    await saveOne(photo, r)
    if (r.saved) ok++
    else bad++
  }
  saving.value = false
  if (changed) { clearUndo(); emit('saved') }
  if (bad) ElMessage.warning(t('pai.failed', { n: bad }))
  else {
    ElMessage.success(t('pai.done', { n: ok }))
    if (!photos.value.some(p => p.parts.some(r => !r.saved && r.use && useful(p, r)) || ['waiting', 'error'].includes(p.state))) open.value = false
  }
}
async function close() {
  if (saving.value) return
  if ((running.value || ready.value) && !await confirmLeave(t)) return
  open.value = false
}
</script>

<template>
  <el-dialog v-model="open" data-enter="cancel" :title="t('pai.title')" width="min(860px, 96vw)" top="4vh" append-to-body
             :close-on-click-modal="false" :before-close="close">
    <div class="ppd">
      <p class="ppd-hint">{{ t('pai.steps') }}</p>
      <p class="ppd-hint">{{ t('pai.privacy') }}</p>
      <div class="ppd-bar">
        <input ref="input" type="file" accept="image/*" multiple hidden @change="add" />
        <el-button :disabled="running || saving || photos.length >= MAX_PHOTOS" @click="input.click()">{{ t('pai.choose') }}</el-button>
        <el-button v-if="running" @click="stop">{{ t('pai.stop') }}</el-button>
        <el-button v-else-if="waiting || !failed" type="primary" :disabled="!waiting || saving" @click="start(['waiting'])">{{ t('pai.start', { n: waiting }) }}</el-button>
        <el-button v-else type="primary" :disabled="saving" @click="start(['error'])">{{ t('pai.again', { n: failed }) }}</el-button>
        <span class="ppd-progress" aria-live="polite">{{ running ? t('pai.progress', { i: Math.min(done + 1, total), n: total }) : '' }}</span>
      </div>
      <div class="ppd-list">
        <p v-if="!photos.length" class="ppd-hint">{{ t(kind === 'part' ? 'pai.none' : 'pai.noneSpare') }}</p>
        <section v-for="(p, n) in photos" :key="p.key" class="ppd-photo">
          <a :href="p.url" target="_blank" rel="noopener" class="ppd-pic"><img :src="p.url" :alt="p.title || t('pai.photo', { n: n + 1 })" /></a>
          <div class="ppd-main">
            <div class="ppd-head">
              <b>{{ p.title || t('pai.photo', { n: n + 1 }) }}</b>
              <span :class="'ppd-' + p.state">{{ t('pai.st.' + p.state, { n: p.parts.length }) }}</span>
              <el-button v-if="p.state !== 'running' && !saving" link @click="drop(p)">{{ t('pai.remove') }}</el-button>
            </div>
            <p v-if="p.note" class="ppd-warn">{{ p.note }}</p>
            <p v-if="p.unread" class="ppd-warn">{{ t('pai.unread', { n: p.unread }) }}</p>
            <div v-for="(r, i) in p.parts" :key="i" class="ppd-part">
              <div class="ppd-head">
                <span v-if="r.saved" class="ppd-ok">✓ {{ t('pai.saved') }}</span>
                <el-checkbox v-else v-model="r.use" :disabled="saving">{{ t('pai.use') }}</el-checkbox>
                <span v-if="r.repeat && !r.saved" class="ppd-warn">{{ t('pai.repeat') }}</span>
              </div>
              <div class="ppd-grid">
                <label class="wide"><span>{{ t('pai.target') }}</span>
                  <el-select v-model="r.target" filterable :disabled="r.saved || saving" :aria-label="t('pai.target')">
                    <el-option :value="0" :label="t(kind === 'part' ? 'pai.newPart' : 'pai.newSpare')" />
                    <el-option v-for="x in known" :key="x.id" :value="x.id" :label="optionText(x)" />
                  </el-select></label>
                <label v-if="!r.target" class="wide"><span>{{ t('eq.name') }}</span><el-input v-model="r.name" maxlength="200" :disabled="r.saved || saving" /></label>
                <label v-for="f in AI_FIELDS[kind].filter(x => x !== 'technical_parameters')" :key="f"><span>{{ label(f) }}</span>
                  <el-input v-model="r[f]" maxlength="200" :disabled="r.saved || saving" /></label>
                <label class="wide"><span>{{ t('pai.parameters') }}</span>
                  <el-input v-model="r.technical_parameters" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" maxlength="10000" :disabled="r.saved || saving" /></label>
              </div>
              <template v-if="!r.saved">
                <el-checkbox v-if="canPhoto(p, r)" v-model="r.usePhoto" :disabled="saving">{{ t('pai.usePhoto') }}</el-checkbox>
                <p v-if="r.unclear.length" class="ppd-warn">{{ t('pai.unclear', { x: r.unclear.map(label).join(' · ') }) }}</p>
                <template v-if="r.target">
                  <p class="ppd-hint">{{ fillText(r) ? t('pai.fills', { x: fillText(r) }) : t('pai.same') }}</p>
                  <p v-if="differText(r)" class="ppd-warn">{{ t('pai.differs', { x: differText(r) }) }}</p>
                </template>
                <p v-if="r.use && problem(r)" class="ppd-warn">{{ problem(r) }}</p>
                <p v-if="r.error" class="ppd-error">{{ r.error }}</p>
              </template>
            </div>
          </div>
        </section>
      </div>
    </div>
    <template #footer>
      <el-button :disabled="saving" @click="close">{{ t('common.close') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!ready || running" @click="save">{{ t('pai.save', { n: ready }) }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.ppd p { margin: 0 0 4px; }
.ppd-hint { color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.ppd-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 8px 0; }
.ppd-bar :deep(.el-button) { margin-left: 0; }
.ppd-progress { min-height: 20px; color: var(--el-text-color-secondary); font-size: 13px; }
.ppd-list { height: calc(88dvh - 290px); min-height: 200px; overflow-y: auto; scrollbar-gutter: stable; padding-right: 4px; }
.ppd-photo { display: flex; gap: 12px; padding: 10px 0; border-top: 1px solid var(--el-border-color-light); }
.ppd-pic { flex: none; width: 120px; height: 100px; border: 1px solid var(--el-border-color-light); border-radius: 4px; display: flex; align-items: center; justify-content: center; }
.ppd-pic img { max-width: 100%; max-height: 100%; object-fit: contain; }
.ppd-main { flex: 1; min-width: 0; }
.ppd-head { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 12px; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.ppd-part { margin-top: 8px; padding: 8px 10px; border: 1px solid var(--el-border-color-light); border-radius: 6px; }
.ppd-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; margin: 4px 0; }
.ppd-grid label { min-width: 0; font-size: 12px; color: var(--el-text-color-secondary); }
.ppd-grid .wide { grid-column: 1 / -1; }
.ppd-ok { color: var(--el-color-success); }
.ppd-blurry, .ppd-none, .ppd-warn { color: var(--el-color-warning); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.ppd-error { color: var(--el-color-danger); font-size: 13px; line-height: 1.6; }
.ppd-waiting, .ppd-running { color: var(--el-text-color-secondary); }
@media (max-width: 767px) {
  .ppd-photo { flex-direction: column; }
  .ppd-grid { grid-template-columns: 1fr; }
}
</style>
