<script setup>
// 考试管理：列表；点开看进度、名单、试卷
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElDialog, ElDrawer, ElMessage, ElMessageBox, ElTabPane, ElTabs, ElTag } from 'element-plus'
import dayjs from 'dayjs'
import api from '../api'
import { onNetworkRecovery } from '../net'
import { useAuth } from '../stores/auth'
import { PAPER_TAG, PERSON_TAG, range, triText } from '../examTime'
import ExamPaperEditor from './ExamPaperEditor.vue'
import ExamPeople from './ExamPeople.vue'

const { t, locale } = useI18n(), auth = useAuth()
const rows = ref([]), loaded = ref(false), editor = ref(false), editing = ref(null), open = ref(false), d = ref(null), tab = ref('progress'), busy = ref(false)
const adding = ref(false), groups = ref([]), more = ref([])
const tri = (v) => triText(v, locale.value)
const at = (v) => (v ? dayjs(v).format('MM-DD HH:mm') : '—')
const live = (p) => ['scheduled', 'open'].includes(p.status)
async function load() { rows.value = (await api.get('/exams/papers')).data; loaded.value = true }
// 列表里的人数跟着一起更新
function sync(x) { d.value = x; const i = rows.value.findIndex((r) => r.id === x.id); if (i >= 0) rows.value[i] = { ...rows.value[i], status: x.status, people: x.people, revision: x.revision } }
async function detail(id) { sync((await api.get(`/exams/papers/${id}`)).data) }
function create() { editing.value = null; editor.value = true }
async function view(p) {
  if (p.status === 'draft') { editing.value = (await api.get(`/exams/papers/${p.id}`)).data; editor.value = true; return }
  await detail(p.id)
  tab.value = 'progress'
  open.value = true
}
async function remove(p) {
  try { await ElMessageBox.confirm(t('exam.deletePaper', { n: tri(p.title) }), t('common.confirm'), { type: 'warning', lockScroll: false }) } catch { return }
  await api.delete(`/exams/papers/${p.id}`, { params: { revision: p.revision } })
  load()
}
async function close() {
  try { await ElMessageBox.confirm(t('exam.closeConfirm'), t('exam.closeEarly'), { type: 'warning', lockScroll: false }) } catch { return }
  d.value = (await api.post(`/exams/papers/${d.value.id}/close`, { revision: d.value.revision })).data
  load()
}
async function openAdd() { groups.value = (await api.get('/exams/papers/people')).data.teams; more.value = []; adding.value = true }
async function add() {
  busy.value = true
  try {
    const r = (await api.post(`/exams/papers/${d.value.id}/people`, { worker_ids: more.value })).data
    d.value = r
    if (r.skipped?.length) ElMessage.warning(t('exam.skipped', { n: r.skipped.map((s) => s.name).join(', ') }))
    adding.value = false
    load()
  } catch { /* 已提示 */ } finally { busy.value = false }
}
async function withdraw(w) {
  let reason
  try { reason = (await ElMessageBox.prompt(t('exam.withdrawReason', { n: w.name }), t('exam.withdraw'), { inputValidator: (v) => !!v?.trim(), inputErrorMessage: ' ', lockScroll: false })).value } catch { return }
  await api.delete(`/exams/papers/${d.value.id}/people/${w.worker_id}`, { params: { reason } })
  await detail(d.value.id)
  load()
}
let timer
onMounted(() => { load(); timer = setInterval(() => { if (!document.hidden && open.value && live(d.value)) detail(d.value.id) }, 30_000) }) // 只有开着进度时才刷新
onUnmounted(() => clearInterval(timer))
watch(() => auth.dept, () => { open.value = false; load() })
onNetworkRecovery(load)
</script>

<template>
  <div class="exam-papers">
    <div class="toolbar"><el-button type="primary" @click="create">+ {{ t('exam.newPaper') }}</el-button><el-button @click="load">{{ t('exam.refresh') }}</el-button></div>
    <p v-if="loaded && !rows.length" class="xl-muted">{{ t('exam.papersNone') }}</p>
    <article v-for="p in rows" :key="p.id" class="xl-card">
      <div class="xl-main"><div class="xl-head"><b>{{ tri(p.title) }}</b><el-tag size="small" :type="PAPER_TAG[p.status]">{{ t('exam.paperStatus.' + p.status) }}</el-tag></div>
        <div class="xl-muted">{{ range(p.opens_at, p.closes_at) }} · {{ t('exam.paperFacts', { n: p.item_count, m: p.duration_min, p: p.pass_percent }) }}</div>
        <div v-if="p.status !== 'draft'" class="xl-muted">{{ t('exam.peopleN', { n: p.people.total }) }} · {{ ['submitted', 'in_progress', 'assigned', 'absent'].filter((k) => p.people[k]).map((k) => t('exam.person.' + k) + ' ' + p.people[k]).join(' · ') }}</div></div>
      <div class="xl-btns"><el-button type="primary" plain @click="view(p)">{{ t(p.status === 'draft' ? 'common.edit' : 'exam.opened') }}</el-button><el-button v-if="p.status === 'draft'" @click="remove(p)">{{ t('common.delete') }}</el-button></div>
    </article>

    <el-drawer v-model="open" :title="tri(d?.title)" size="min(760px,100vw)" append-to-body>
      <template v-if="d">
        <div class="xl-head"><el-tag :type="PAPER_TAG[d.status]">{{ t('exam.paperStatus.' + d.status) }}</el-tag><span class="xl-muted">{{ range(d.opens_at, d.closes_at) }}</span></div>
        <p class="xl-muted">{{ t('exam.paperFacts', { n: d.item_count, m: d.duration_min, p: d.pass_percent }) }} · {{ t('exam.langsAll', { l: d.langs.map((l) => t('exam.langs.' + l)).join(', ') }) }}</p>
        <div class="toolbar"><el-button @click="detail(d.id)">{{ t('exam.refresh') }}</el-button><template v-if="live(d)"><el-button @click="openAdd">{{ t('exam.addPeople') }}</el-button><el-button type="danger" plain @click="close">{{ t('exam.closeEarly') }}</el-button></template></div>
        <el-tabs v-model="tab"><el-tab-pane name="progress" :label="`${t('exam.progress')} (${d.people.submitted}/${d.people.total})`" /><el-tab-pane name="paper" :label="`${t('exam.paper')} (${d.items.length})`" /></el-tabs>
        <template v-if="tab === 'progress'">
          <div v-for="w in d.people_list" :key="w.worker_id" class="xl-person">
            <div class="xl-main"><b>{{ $pn(w.name) }}</b> <span class="xl-muted">{{ tri(w.team) }}</span>
              <div class="xl-muted">{{ w.status === 'withdrawn' ? w.withdraw_reason : w.started_at ? `${t('exam.startedAt')} ${at(w.started_at)} · ${t('exam.answeredCol')} ${w.answered}/${d.item_count}` + (w.submitted_at ? ` · ${t('exam.submittedAt')} ${at(w.submitted_at)}${w.submit_kind === 'auto' ? ' (' + t('exam.autoSubmit') + ')' : ''}` : '') : '—' }}</div></div>
            <el-tag size="small" :type="PERSON_TAG[w.status]">{{ t('exam.person.' + w.status) }}</el-tag>
            <el-button v-if="live(d) && w.status === 'assigned'" link type="danger" @click="withdraw(w)">{{ t('exam.withdraw') }}</el-button>
          </div>
        </template>
        <ol v-else class="xl-paper">
          <li v-for="it in d.items" :key="it.question_id"><b>{{ it.code }}</b> {{ tri(it.stem) }}<img v-if="it.image_url" :src="it.image_url" alt="" loading="lazy" />
            <div v-for="o in it.options" :key="o.key" class="xl-muted">{{ o.key }}. {{ tri(o) }}</div></li>
        </ol>
      </template>
    </el-drawer>
    <el-dialog v-model="adding" :title="t('exam.addPeople')" width="min(640px,96vw)" append-to-body>
      <div class="xl-add"><exam-people v-model:workers="more" :groups="groups" only-people :exclude="d?.people_list.filter((w) => w.status !== 'withdrawn').map((w) => w.worker_id)" /></div>
      <template #footer><el-button @click="adding = false">{{ t('common.cancel') }}</el-button><el-button type="primary" :disabled="!more.length" :loading="busy" @click="add">{{ t('exam.addPeople') }} ({{ more.length }})</el-button></template>
    </el-dialog>
    <exam-paper-editor v-model="editor" :paper="editing" @saved="load" />
  </div>
</template>

<style scoped>
.exam-papers { display: grid; gap: 10px; }
.xl-card { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; border: 1px solid var(--el-border-color); border-radius: 8px; padding: 12px 14px; background: var(--el-bg-color); }
.xl-main { flex: 1 1 260px; min-width: 0; overflow-wrap: anywhere; }
.xl-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.xl-muted { color: var(--el-text-color-regular); font-size: 13px; line-height: 1.6; }
.xl-btns { display: flex; gap: 8px; } .xl-btns .el-button { margin: 0; }
.xl-person { display: flex; align-items: center; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.xl-person .xl-main { flex-basis: 0; }
.xl-paper { padding-left: 22px; } .xl-paper li { margin-bottom: 14px; line-height: 1.5; }
.xl-paper img { display: block; max-width: 100%; max-height: 220px; margin: 6px 0; background: #fff; }
.xl-add { height: min(460px, calc(100dvh - 240px)); overflow-y: auto; }
</style>
