<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElButton, ElDatePicker, ElOption, ElRadioButton, ElRadioGroup, ElSelect } from 'element-plus'
import api from '../api'
import { translateError, translateValidation } from '../apiErrors'
import { localText } from '../i18n'
import { useAuth } from '../stores/auth'
import HandoverReportTask from '../components/HandoverReportTask.vue'
import ShiftNoteEntry from '../components/ShiftNoteEntry.vue'
import TaskDetail from '../components/TaskDetail.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuth()
const report = ref(null)
const limits = ref(null)
const loading = ref(false)
const error = ref(null)
const detailOpen = ref(false)
const detailId = ref(null)
const kinds = ['night', 'day', 'middle']
const sections = ['done', 'handed_over', 'still_open', 'discarded']
const teams = computed(() => auth.teams.filter((team) => auth.teamOk('task.view', team.id)))
const params = computed(() => ({
  team_id: route.query.team_id || undefined,
  shift_date: route.query.shift_date || undefined,
  shift_kind: route.query.shift_kind || undefined,
}))
const teamId = computed(() => Number(params.value.team_id || report.value?.team_id) || null)
const date = computed(() => params.value.shift_date || report.value?.shift_date || '')
const kind = computed(() => params.value.shift_kind || report.value?.shift_kind || '')
const errorText = computed(() => {
  const detail = error.value
  if (typeof detail === 'string') return translateError(detail, locale.value, t)
  if (Array.isArray(detail)) return translateValidation(detail, locale.value)
  return detail === null ? '' : t('common.requestFailed')
})
let request = 0

function matchesReport(query, data) {
  return Number(query.team_id) === data.team_id && query.shift_date === data.shift_date && query.shift_kind === data.shift_kind
}

async function load(query = params.value) {
  const id = ++request
  loading.value = true
  error.value = null
  try {
    const { data } = await api.get('/handover-report', { params: query, silent: true })
    if (id !== request) return
    report.value = data
    limits.value = { first_day: data.first_day, current_shift: data.current_shift }
    if (!matchesReport(query, data)) {
      choose({ team_id: data.team_id, shift_date: data.shift_date, shift_kind: data.shift_kind })
    }
  } catch (err) {
    if (id !== request) return
    report.value = null
    error.value = err.response?.data?.detail ?? false
  } finally {
    if (id === request) loading.value = false
  }
}
watch(params, (query) => {
  if (route.name === 'handover-report' && (loading.value || !report.value || !matchesReport(query, report.value))) load(query)
}, { immediate: true })
onUnmounted(() => { request++ })

function choose(query) {
  router.replace({ name: 'handover-report', query })
}

function selectTeam(id) {
  choose({ ...params.value, team_id: id })
}

function selectDate(day) {
  const selectedKind = kind.value || 'day'
  const current = limits.value?.current_shift
  const future = current && day === current.shift_date && kinds.indexOf(selectedKind) > kinds.indexOf(current.shift_kind)
  choose({ team_id: teamId.value || undefined, shift_date: day, shift_kind: future ? current.shift_kind : selectedKind })
}

function selectKind(shift) {
  choose({ team_id: teamId.value || undefined, shift_date: date.value || undefined, shift_kind: shift })
}

function move(slot) {
  if (slot) choose({ team_id: teamId.value, ...slot })
}

function dateDisabled(value) {
  const day = [value.getFullYear(), String(value.getMonth() + 1).padStart(2, '0'), String(value.getDate()).padStart(2, '0')].join('-')
  return limits.value && (day < limits.value.first_day || day > limits.value.current_shift.shift_date)
}

function kindDisabled(shift) {
  const current = limits.value?.current_shift
  return current && date.value === current.shift_date && kinds.indexOf(shift) > kinds.indexOf(current.shift_kind)
}

const timeFormat = computed(() => new Intl.DateTimeFormat('sv-SE', {
  timeZone: report.value?.timezone, year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}))
const time = (value) => value ? timeFormat.value.format(new Date(value)) : ''
const hours = (value) => new Intl.NumberFormat(locale.value, { maximumFractionDigits: 2 }).format(value)
const teamTitle = computed(() => {
  const [main, ...merged] = (report.value?.team_ids || []).map((id) => auth.teamLabel(id))
  return merged.length ? `${main} (+ ${merged.join(' + ')})` : main
})
const summary = computed(() => {
  const s = report.value?.summary
  if (!s) return ''
  return [
    t('report.doneCount', { n: s.done }), t('report.handoverCount', { n: s.handed_over }),
    t('report.openCount', { n: s.still_open }), t('report.discardCount', { n: s.discarded }),
    t('report.receivedCount', { n: s.received }), t('duty.onDuty', { n: s.people }), t('duty.absent', { n: s.absent }),
    t('report.workHours', { hours: t('ot.hours', { n: hours(s.hours) }) }),
  ].join(' · ')
})
function openTask(id) {
  detailId.value = id
  detailOpen.value = true
}
function printReport() {
  window.print()
}
</script>

<template>
  <div class="page handover-report-page">
    <div class="toolbar report-toolbar">
      <el-select :model-value="teamId" :placeholder="t('report.chooseTeam')" :aria-label="t('task.team')"
                 style="width: 190px" @change="selectTeam">
        <el-option v-for="team in teams" :key="team.id" :value="team.id" :label="auth.teamLabel(team.id)" />
      </el-select>
      <el-date-picker :model-value="date" type="date" value-format="YYYY-MM-DD" :clearable="false" :editable="false"
                      :aria-label="t('schedule.date')" :disabled-date="dateDisabled" @update:model-value="selectDate" />
      <el-radio-group :model-value="kind" :aria-label="t('task.shift')" @change="selectKind">
        <el-radio-button v-for="shift in ['day', 'middle', 'night']" :key="shift" :value="shift" :disabled="kindDisabled(shift)">
          {{ t(`shift.${shift}`) }}
        </el-radio-button>
      </el-radio-group>
      <el-button size="small" :disabled="loading || !report?.previous_shift" @click="move(report.previous_shift)">{{ t('report.previous') }}</el-button>
      <el-button size="small" :disabled="loading || !report?.next_shift" @click="move(report.next_shift)">{{ t('report.next') }}</el-button>
      <el-button type="primary" :disabled="loading || !report" @click="printReport">{{ t('report.print') }}</el-button>
    </div>
    <div class="report-status" role="status">{{ loading ? t('report.loading') : errorText }}</div>

    <article v-if="report" class="report-body" :aria-busy="loading">
      <header>
        <h1>{{ t('report.title') }} · {{ report.shift_date }} {{ t(`shift.${report.shift_kind}`) }} · {{ teamTitle }}</h1>
        <p class="report-dates">{{ time(report.window_start) }} – {{ time(report.window_end) }} · {{ t('report.generated', { time: time(report.generated_at) }) }}</p>
        <p class="report-summary">{{ summary }}</p>
      </header>

      <section>
        <h2>{{ t('shiftNote.title') }}</h2>
        <p v-if="!report.notes?.length" class="report-empty">{{ t('report.none') }}</p>
        <ShiftNoteEntry v-for="note in report.notes" :key="note.id" :note="note" :format-time="time" />
      </section>

      <section v-for="section in sections" :key="section">
        <h2>{{ t(`report.${section}`) }}</h2>
        <p v-if="!report[section].length" class="report-empty">{{ t('report.none') }}</p>
        <ul v-else>
          <HandoverReportTask v-for="task in report[section]" :key="task.id" :task="task" :format-time="time" @open="openTask" />
        </ul>
      </section>

      <section>
        <h2>{{ t('tlog.title') }}</h2>
        <p v-if="!report.logs.length" class="report-empty">{{ t('report.none') }}</p>
        <ul v-else>
          <li v-for="log in report.logs" :key="log.id">
            {{ time(log.recorded_at) }} · {{ $pn(log.author) }} ·
            <button class="report-log-task" type="button" @click="openTask(log.task_id)">{{ localText(log.task_content, log.task_source_lang).text }}</button>
            · {{ localText(log.content, log.source_lang).text }}
          </li>
        </ul>
      </section>

      <section>
        <h2>{{ t('report.people') }}</h2>
        <p v-if="!report.people.length" class="report-empty">{{ t('report.none') }}</p>
        <div v-else class="report-table-scroll">
          <table>
            <thead><tr><th>{{ t('report.name') }}</th><th>{{ t('task.team') }}</th><th>{{ t('report.count') }}</th><th>{{ t('report.lead') }}</th><th>{{ t('report.hours') }}</th></tr></thead>
            <tbody>
              <tr v-for="person in report.people" :key="person.worker_id">
                <td>{{ $pn(person.name) }}</td>
                <td>{{ auth.teamLabel(person.team_id) }}<template v-if="person.support"> · {{ t('duty.support') }}</template></td>
                <td>{{ person.task_count }}</td><td>{{ person.lead_count }}</td><td>{{ hours(person.hours) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h2>{{ t('report.absent') }}</h2>
        <p v-if="!report.absent.length" class="report-empty">{{ t('report.none') }}</p>
        <ul v-else>
          <li v-for="person in report.absent" :key="person.worker_id">
            {{ $pn(person.name) }} · {{ auth.teamLabel(person.team_id) }} · {{ t(`att.st.${person.status}`) }}<template v-if="person.note"> · {{ person.note }}</template>
          </li>
        </ul>
      </section>

      <section>
        <h2>{{ t('ot.title') }}</h2>
        <p v-if="!report.overtime.length" class="report-empty">{{ t('report.none') }}</p>
        <ul v-else>
          <li v-for="person in report.overtime" :key="person.worker_id">
            {{ $pn(person.name) }}<template v-if="person.team_id"> · {{ auth.teamLabel(person.team_id) }}</template>
            · {{ time(person.end_at) }} – {{ time(person.until) }} · {{ t('ot.hours', { n: hours(person.hours) }) }}<template v-if="person.note"> · {{ person.note }}</template>
          </li>
        </ul>
      </section>
    </article>
    <TaskDetail v-model="detailOpen" :task-id="detailId" @changed="load()" />
  </div>
</template>

<style scoped>
.handover-report-page { min-width: 0; overflow-wrap: anywhere; }
.report-status { min-height: 1.5em; color: #5c6470; }
.report-body { font-size: 1rem; line-height: 1.45; }
.report-body h1 { margin: 0 0 0.3rem; font-size: clamp(1.25rem, 3vw, 1.8rem); }
.report-dates { color: #5c6470; margin: 0; }
.report-summary { font-weight: 600; padding: 0.6rem 0; margin: 0.45rem 0; border-block: 1px solid #d4d9e0; }
.report-body section { margin-block: 0.8rem; }
.report-body h2 { font-size: 1.12em; margin: 0 0 0.25rem; }
.report-empty { color: #5c6470; margin: 0; }
.report-body ul { list-style: none; padding: 0; margin: 0; }
.report-body li + li { border-top: 1px solid #e4e7ed; }
.report-log-task { background: none; border: none; color: var(--el-color-primary-dark-2); cursor: pointer; font: inherit; font-weight: 600; text-align: start; padding: 0; max-width: 100%; overflow-wrap: anywhere; }
.report-log-task:hover, .report-log-task:focus-visible { text-decoration: underline; }
.report-table-scroll { overflow-x: auto; }
.report-body table { width: 100%; border-collapse: collapse; }
.report-body th, .report-body td { border-bottom: 1px solid #d4d9e0; padding: 0.24rem 0.5rem; text-align: start; }
@media screen and (max-width: 640px) {
  .report-body table { min-width: 30rem; }
}
@media print {
  .handover-report-page { padding: 0; max-width: none; }
  .report-toolbar, .report-status { display: none !important; }
  .report-body { font-size: 10pt; line-height: 1.3; }
  .report-body h1 { font-size: 16pt; }
  .report-body h2 { break-after: avoid; }
  .report-body li, .report-body tr { break-inside: avoid; }
  .report-body section { margin-block: 0.45rem; }
  .report-table-scroll { overflow: visible; }
  .report-log-task { color: inherit; }
}
</style>
