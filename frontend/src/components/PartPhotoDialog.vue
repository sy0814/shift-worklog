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
import { useAuth } from '../stores/auth'
import { norm } from '../spareMatch'
import { spareName } from '../spareUi'
import { AI_FIELDS, compare, FIELD_LABEL, MAX_PHOTOS, pickMatch, readPhoto } from '../partPhoto'

// rows：这台设备现有的部件；selected：打开时勾选的部件（用它们自己的图片）
const props = defineProps({ kind: { type: String, required: true }, equipment: { type: Object, default: null },
  rows: { type: Array, default: () => [] }, selected: { type: Array, default: () => [] } })
const open = defineModel({ type: Boolean })
const emit = defineEmits(['saved'])
const { t, locale } = useI18n()
const photos = ref([]), running = ref(false), saving = ref(false), done = ref(0), total = ref(0), input = ref()
const known = ref([]) // 能归到的现有部件 / 备件
const auth = useAuth()
let control = null, key = 0, changed = false, session = 0 // session：关窗、离开页面后加一，没做完的保存就停下
const nameOf = x => (props.kind === 'part' ? localText(x.name).text : `${x.code} · ${spareName(x)}`)
const optionText = x => [nameOf(x), x.model, x.manufacturer].filter(Boolean).join(' · ')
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
// 同一个部件只存一张图片：前面已经有一项要给它存了，这一项就不存
const taken = r => {
  const before = results.value.slice(0, results.value.indexOf(r))
  return !!r.target && before.some(x => x.target === r.target && x.use && x.usePhoto && x.picture)
}
const withPhoto = (p, r) => r.usePhoto && canPhoto(p, r) && !taken(r)
// 型号或厂家和要归到的那个不一样：多半归错了，不让存，改好或换一个
const conflict = r => ['model', 'manufacturer'].some(f => norm(target(r)?.[f]) && norm(r[f]) && norm(target(r)[f]) !== norm(r[f]))
const problem = r => (r.target ? (conflict(r) ? t('pai.mismatch') : '') : !r.name.trim() ? t('pai.needName') : props.kind === 'spare' && !r.model.trim() ? t('pai.needModel') : '')
const useful = (p, r) => !r.target || Object.keys(diff(r).fill).length > 0 || withPhoto(p, r)
const savable = (p, r) => r.use && !r.saved && !problem(r) && useful(p, r)
const ready = computed(() => photos.value.reduce((n, p) => n + p.parts.filter(r => savable(p, r)).length, 0))

function drop(photo) {
  if (photo.file) URL.revokeObjectURL(photo.url)
  photos.value = photos.value.filter(p => p !== photo)
}
function clear() {
  session++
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
  known.value = props.rows.map(x => ({ ...x }))
  const own = props.selected.filter(r => r.photo_url && !r.photo_from_spare)
  if (own.length < props.selected.length) ElMessage.info(t('pai.noOwnPhoto', { n: props.selected.length - own.length }))
  if (own.length > MAX_PHOTOS) ElMessage.warning(t('pai.limit', { n: MAX_PHOTOS }))
  photos.value = own.slice(0, MAX_PHOTOS).map(r => ({ key: ++key, file: null, savedId: r.id, url: r.photo_url, title: nameOf(r), state: 'waiting', note: '', parts: [] }))
})
onUnmounted(clear)
watch(() => [auth.dept, props.equipment?.id], () => { if (open.value) open.value = false })

function add(event) {
  const files = [...event.target.files]
  event.target.value = ''
  const room = MAX_PHOTOS - photos.value.length
  if (files.length > room) ElMessage.warning(t('pai.limit', { n: MAX_PHOTOS }))
  for (const file of files.slice(0, room)) {
    photos.value.push({ key: ++key, file, savedId: null, url: URL.createObjectURL(file), title: '', state: 'waiting', note: '', parts: [] })
  }
}

/** 找现有的同一种：部件在这台设备里找，备件在服务器上按型号找。查找失败会抛出，由 start 记成可以重试 */
async function findMatch(part, signal) {
  if (!norm(part.model)) return { match: null, unsure: false }
  if (props.kind === 'part') return pickMatch(known.value, part)
  const { data } = await api.get('/spares', { params: { same_model: part.model, page_size: 200 }, silent: true, signal })
  for (const s of data.items) if (!known.value.some(x => x.id === s.id)) known.value.push(s)
  return data.total > data.items.length ? { match: null, unsure: true } : pickMatch(data.items, part) // 没查全就不替人决定
}

/** 已有部件自己的图片里，哪一项是它：型号厂家都一样的优先；说不准时返回第一项，由人核对 */
function ownIndex(own, parts) {
  const exact = parts.filter(p => norm(own.manufacturer) && norm(p.manufacturer) === norm(own.manufacturer) && pickMatch([own], p).match)
  const fits = exact.length ? exact : parts.filter(p => pickMatch([own], p).match)
  const sure = fits.length === 1 || (parts.length === 1 && !norm(own.model))
  return { first: fits.length ? parts.indexOf(fits[0]) : 0, sure }
}

/** 人改了型号或厂家：原来自动归的可能不对了，取消勾选，请人重新确认归到哪个 */
function recheck(r) {
  r.edited = true
  if (r.target || (norm(r.model) && known.value.some(x => norm(x.model) === norm(r.model)))) {
    r.use = false
    r.tip = 'pai.recheck'
  } else if (r.tip === 'pai.recheck') {
    r.tip = ''
    r.use = true
  }
}

async function settle(photo, parts, signal) {
  const list = []
  const own = known.value.find(x => x.id === photo.savedId)
  const { first, sure } = own ? ownIndex(own, parts) : { first: -1 }
  for (const [i, p] of parts.entries()) {
    const r = { name: p.name || '', model: p.model || '', manufacturer: p.manufacturer || '', order_number: p.order_number || '',
      technical_parameters: p.technical_parameters || '', unclear: p.unclear || [], use: true, repeat: false, usePhoto: parts.length === 1,
      picture: !!photo.file, target: 0, tip: '', saved: false, error: '', edited: false }
    if (i === first) {
      r.target = own.id
      if (!sure) r.tip = 'pai.unsure'
    } else {
      const { match, unsure } = await findMatch(p, signal)
      const mine = own && match?.id === own.id // 这张图里已经有一项归给它了
      r.target = mine ? 0 : match?.id || 0
      if (unsure || mine || (own && !sure)) r.tip = 'pai.unsure' // 说不准哪一项是原来那个：全部请人核对
    }
    r.repeat = [...results.value, ...list].some(x => norm(x.model) && norm(x.model) === norm(r.model) && norm(x.manufacturer) === norm(r.manufacturer) && x.target === r.target)
    r.use = !r.repeat && !r.tip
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
      // 已经识别好、只是没查到现有备件（或中途点了停止）的：用留着的结果，不再外发一次
      const result = photo.result || await readPhoto({ kind: props.kind, equipmentId: props.equipment?.id, file: photo.file,
        savedId: photo.savedId, lang: locale.value, signal: mine.signal })
      photo.result = result
      const parts = await settle(photo, result.parts || [], mine.signal)
      if (control !== mine) return
      photo.parts = parts
      photo.unread = result.unread || 0
      photo.state = result.status === 'ok' && !parts.length ? 'none' : result.status
    } catch (err) {
      if (control !== mine) return
      const detail = err.response?.data?.detail
      photo.state = 'error'
      photo.note = photo.result ? t('pai.matchFailed') : typeof detail === 'string' ? translateError(detail, locale.value, t) : t('common.requestFailed')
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

// ---------- 保存 ----------
const base = computed(() => (props.kind === 'part' ? `/equipment/${props.equipment?.id}/parts` : '/spares'))
// 点「保存」时就定下每一项写什么：之后列表刷新了也不变，只写页面上核对过的内容
function planOf() {
  const plan = []
  for (const photo of photos.value) for (const r of photo.parts) {
    if (!savable(photo, r)) continue
    const row = target(r), fill = row ? diff(r).fill : null
    plan.push({ r, file: withPhoto(photo, r) ? photo.file : null, id: row?.id || null, fill,
      expected: row && Object.fromEntries(Object.keys(fill).map(f => [f, row[f] ?? null])),
      fields: row ? null : { name: { [locale.value]: r.name.trim() }, ...(props.kind === 'spare' ? { lang: locale.value } : { quantity: 1 }),
        ...Object.fromEntries(AI_FIELDS[props.kind].map(f => [f, r[f].trim()])) } })
  }
  return plan
}
/** 重新读一遍现有的（部件读这台设备的，备件按型号或编号读），更新下拉列表 */
async function refresh(url, { id, model }) {
  const { data } = props.kind === 'part' ? await api.get(url, { silent: true })
    : id ? { data: [(await api.get(`${url}/${id}`, { silent: true })).data] }
      : { data: (await api.get(url, { params: { same_model: model, page_size: 200 }, silent: true })).data.items }
  for (const x of data) {
    const old = known.value.find(k => k.id === x.id)
    if (old) Object.assign(old, x)
    else known.value.push(x)
  }
  return known.value.find(x => x.id === id)
}
async function saveOne({ r, file, id, fill, expected, fields }, url, check) {
  r.error = ''
  try {
    if (!id) {
      let made
      try { made = await api.post(url, fields, { silent: true }) } catch (err) {
        if (err.response && err.response.status < 500) throw err
        // 断网或网关超时：不知道建没建成。不猜、不自动重建，取消勾选，请人看一眼列表再决定
        r.use = false
        r.tip = 'pai.maybe'
        changed = true
        await refresh(url, { model: fields.model }).catch(() => {})
        r.error = t('common.requestFailed')
        return
      }
      const row = props.kind === 'part' ? made.data.find(x => x.id === Number(made.headers['x-created-id'])) : made.data
      known.value.push(row)
      r.target = id = row.id // 图片没传成功再点保存时，只补传图片，不会再建一个
      r.tip = ''
      changed = true
      check()
    } else {
      if (Object.keys(fill).length) {
        const { data } = await api.patch(`${url}/${id}`, { ...fill, expected }, { silent: true })
        // 马上记下保存后的内容：后面断网再重试时不会拿旧的原值去比
        Object.assign(known.value.find(x => x.id === id), props.kind === 'part' ? data.find(x => x.id === id) : data)
        changed = true
        check()
      }
      const row = await refresh(url, { id })
      check()
      if (file && conflict(r)) { r.error = t('pai.mismatch'); return } // 核对期间别人改了它的型号或厂家
      // 核对期间别人已经给它传了图片：不覆盖
      if (file && row?.photo_url && !row.photo_from_spare && !row.photo_from_part) file = null
    }
    if (file) {
      const data = new FormData()
      data.append('file', file)
      await api.post(`${url}/${id}/photo`, data, { silent: true })
      changed = true
      await refresh(url, { id }).catch(() => {})
    }
    r.saved = true
  } catch (err) {
    if (err === STOP) throw err
    const detail = err.response?.data?.detail
    r.error = typeof detail === 'string' ? translateError(detail, locale.value, t) : t('common.requestFailed')
  }
}
const STOP = new Error('left')
async function save() {
  if (saving.value || running.value) return
  const mine = session, dept = auth.dept, url = base.value, plan = planOf()
  // 离开页面、关窗或换了车间：剩下的不再写，免得写到别的车间
  const check = () => { if (mine !== session || dept !== auth.dept || url !== base.value) throw STOP }
  saving.value = true
  let ok = 0, bad = 0
  try {
    for (const item of plan) {
      check()
      await saveOne(item, url, check)
      if (item.r.saved) ok++
      else bad++
    }
    check()
  } catch (err) {
    if (err !== STOP) throw err
    return
  } finally { saving.value = false }
  if (changed) { clearUndo(); emit('saved') }
  if (bad) ElMessage.warning(t('pai.failed', { n: bad }))
  else {
    ElMessage.success(t('pai.done', { n: ok }))
    if (!unsaved.value && !photos.value.some(p => ['waiting', 'error'].includes(p.state))) open.value = false
  }
}
// 还有勾着没保存的（包括缺型号、存不了的），或人改过内容的：关窗前先问
const unsaved = computed(() => photos.value.some(p => p.parts.some(r => !r.saved && (r.edited || (r.use && useful(p, r))))))
async function close() {
  if (saving.value) return
  if ((running.value || unsaved.value) && !await confirmLeave(t)) return
  open.value = false
}
</script>

<template>
  <el-dialog v-model="open" data-enter="cancel" :title="t('pai.title')" width="min(860px, 96vw)" top="4vh" append-to-body
             :close-on-click-modal="false" :before-close="close">
    <div class="ppd">
      <p class="ppd-hint">{{ t('pai.steps') }}</p>
      <p class="ppd-hint">{{ t('pai.privacy') }}</p>
      <div v-rove class="ppd-bar">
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
                <span v-if="r.repeat && !r.saved && !r.tip" class="ppd-warn">{{ t('pai.repeat') }}</span>
                <span v-else-if="r.tip && !r.saved" class="ppd-warn">{{ t(r.tip) }}</span>
              </div>
              <div class="ppd-grid">
                <label class="wide"><span>{{ t('pai.target') }}</span>
                  <el-select v-model="r.target" filterable :disabled="r.saved || saving" :aria-label="t('pai.target')" @change="r.tip = ''">
                    <el-option :value="0" :label="t(kind === 'part' ? 'pai.newPart' : 'pai.newSpare')" />
                    <el-option v-for="x in known" :key="x.id" :value="x.id" :label="optionText(x)" />
                  </el-select></label>
                <label v-if="!r.target" class="wide"><span>{{ t('eq.name') }}</span><el-input v-model="r.name" maxlength="200" :disabled="r.saved || saving" @input="r.edited = true" /></label>
                <label v-for="f in AI_FIELDS[kind].filter(x => x !== 'technical_parameters')" :key="f"><span>{{ label(f) }}</span>
                  <el-input v-model="r[f]" maxlength="200" :disabled="r.saved || saving" @input="f === 'order_number' ? (r.edited = true) : recheck(r)" /></label>
                <label class="wide"><span>{{ t('pai.parameters') }}</span>
                  <el-input v-model="r.technical_parameters" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" maxlength="10000" :disabled="r.saved || saving" @input="r.edited = true" /></label>
              </div>
              <template v-if="!r.saved">
                <el-checkbox v-if="canPhoto(p, r)" v-model="r.usePhoto" :disabled="saving">{{ t('pai.usePhoto') }}</el-checkbox>
                <p v-if="r.usePhoto && canPhoto(p, r) && taken(r)" class="ppd-hint">{{ t('pai.taken') }}</p>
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
