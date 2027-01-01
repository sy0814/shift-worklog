<script setup>
// 只在线办理。列表不带对方名单，出人单位核对借调时才取本单位可选的人。
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import dayjs from 'dayjs'
import {
  ElButton, ElCheckbox, ElDatePicker, ElDialog, ElForm, ElFormItem, ElInput,
  ElInputNumber, ElMessage, ElOption, ElSelect, ElTag,
} from 'element-plus'
import api from '../api'
import { confirmBox } from '../confirm'
import { fmtFull } from '../format'
import { localName, localText, personName } from '../i18n'
import { net } from '../net'
import { uuid } from '../offline'
import { useAuth } from '../stores/auth'
import EquipmentDocs from './EquipmentDocs.vue'

const visible = defineModel({ type: Boolean })
const props = defineProps({ plantId: { type: Number, required: true } })
const emit = defineEmits(['changed'])
const { t, locale } = useI18n()
const auth = useAuth()
const url = '/collaborations'
const config = () => ({ params: { plant_id: props.plantId } })
const list = ref(null)
const side = ref('received')
const loading = ref(false)
const busy = ref(false)
const editing = ref(false)
const current = ref(null)
const form = reactive({})
const workers = ref([])
const selected = ref([])
const preview = ref(null)
const checked = ref(false)
const reply = ref('')
const docs = ref(false)
const equipment = ref(null)
const target = computed(() => list.value?.targets.find((d) => d.id === form.to_department_id))
const canSend = computed(() => form.from_team_id && target.value && form.day && form.count && form.note.trim())
const review = computed(() => current.value?.status === 'pending' && side.value === 'received')
const loan = computed(() => current.value?.kind === 'loan')
const needsCheck = computed(() => preview.value?.changed || preview.value?.conflicts?.length)
const blocked = computed(() => preview.value?.conflicts?.some((x) => x.blocked))
const canApprove = computed(() => preview.value && !blocked.value && (!needsCheck.value || checked.value)
  && (!loan.value || selected.value.length === current.value.count))
function unit(plantId, deptId, teamId) {
  return [localName(auth.plants.find((p) => p.id === plantId)), auth.deptName(deptId),
    localName(list.value?.team_names[teamId])].filter(Boolean).join(' · ')
}
const route = (r) => [unit(r.from_plant_id, r.from_department_id, r.from_team_id),
  unit(r.to_plant_id, r.to_department_id, r.to_team_id)].join(' → ')
const shift = (r) => [r.day, t('shift.' + r.shift_kind), t('co.nPeople', { n: r.count })].join(' · ')
const title = (r) => '#' + r.id + ' · ' + t(r.kind === 'loan' ? 'co.loan' : 'ho.handover')
const worker = (id) => personName(workers.value.find((w) => w.id === id)?.name)
const ask = (message) => confirmBox(message, t('co.title'), { type: 'warning' }).catch(() => false)

let version = 0
async function load() {
  const key = ++version
  loading.value = true
  try {
    const { data } = await api.get(url, config())
    if (key === version) list.value = data
  } catch {
    if (key === version) list.value = null
  } finally {
    if (key === version) loading.value = false
  }
}
watch([visible, () => props.plantId, () => auth.dept], ([open], old) => {
  ++version
  list.value = null
  docs.value = editing.value = false
  if (open && old[0]) visible.value = false
  else if (open) {
    side.value = 'received'
    load()
  }
})

function newLoan() {
  current.value = null
  const ids = list.value.teams
  const here = ids.filter((id) => auth.teamById(id)?.department_id === auth.dept)
  Object.assign(form, { client_id: uuid(), from_team_id: here.includes(auth.user.team_id) ? auth.user.team_id : here[0],
    to_department_id: null, day: dayjs().format('YYYY-MM-DD'), shift_kind: 'day', count: 1, note: '' })
  editing.value = true
}
function open(r) {
  current.value = r
  selected.value = workers.value = []
  reply.value = ''
  preview.value = null
  editing.value = true
  if (review.value) check([])
}
function refresh() {
  docs.value = editing.value = false
  emit('changed')
  load()
}
async function check(ids) {
  // 连续改选时只接受最后一份冲突清单，旧确认同时作废。
  const key = ++version
  selected.value = ids
  preview.value = null
  checked.value = false
  try {
    const { data } = await api.post(url + '/' + current.value.id + '/preview', { worker_ids: ids }, config())
    if (key !== version || !editing.value) return
    preview.value = data
    workers.value = data.workers || []
  } catch (err) {
    if (key === version && editing.value) {
      if (ids.length && err.response?.status === 400) check([])
      else refresh()
    }
  }
}
function showDocs(e) {
  equipment.value = e
  docs.value = true
}
async function submit(action) {
  if (busy.value || !net.online) return
  busy.value = true
  const key = version
  const r = current.value
  try {
    if (!r) {
      const to = target.value
      const body = { ...form, to_plant_id: to.plant_id, lang: locale.value }
      if (!await ask(t('co.requestAsk', { to: unit(to.plant_id, to.id), shift: shift(body) })) || key !== version) return
      await api.post(url + '/loan', body, config())
      side.value = 'sent'
      ElMessage.success(t('co.sentOk'))
    } else {
      let question = t(r.status === 'approved' ? 'co.restoreAsk' : 'co.withdrawAsk', { id: r.id })
      if (action === 'reject') question = t('co.rejectAsk', { id: r.id })
      if (action === 'approve') question = loan.value
        ? t('co.approveLoan', { names: selected.value.map(worker).join(', ') }) : t('co.approveTask')
      if (!await ask(question) || key !== version) return
      await api.post(url + '/' + r.id + '/decide', { action, status: r.status, worker_ids: selected.value,
        revision: preview.value?.revision, confirmed: checked.value, reply: reply.value.trim() }, config())
      ElMessage.success(t('common.saved'))
    }
    if (key === version) refresh()
  } catch (err) {
    if (key !== version || !r) return
    if (err.response?.data?.detail === 'review the latest collaboration details') await check(selected.value)
    else if ([404, 409].includes(err.response?.status)) refresh()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog v-model="visible" :title="t('co.title')" data-enter="cancel" width="min(680px, 96vw)" append-to-body destroy-on-close>
    <div class="co-actions" v-rove>
      <el-button v-for="s in ['received', 'sent']" :key="s" :type="side === s ? 'primary' : 'default'"
                 :aria-pressed="side === s" @click="side = s">{{ t('co.' + s) }}</el-button>
      <el-button :disabled="!net.online || loading" @click="load">{{ t('co.refresh') }}</el-button>
      <el-button v-if="list?.teams.length && list.targets.length" type="primary" plain
                 :disabled="!net.online || loading" @click="newLoan">{{ t('co.request') }}</el-button>
    </div>
    <div class="co-list" v-loading="loading" v-rove="'.co-row button:not(:disabled)'">
      <p v-if="!net.online">{{ t('co.online') }}</p>
      <p v-else-if="list && !list[side].length">{{ t('co.empty') }}</p>
      <article v-for="r in list?.[side]" :key="r.id" class="co-row">
        <div class="co-actions">
          <strong>{{ title(r) }}</strong>
          <el-tag :type="r.status === 'pending' ? 'warning' : 'info'">{{ t('co.' + r.status) }}</el-tag>
          <small>{{ t('co.created', { name: $pn(r.created_by_name) }) }} · {{ fmtFull(r.created_at) }}</small>
          <small v-if="r.handled_at">{{ t('co.handled', { name: $pn(r.handled_by_name) }) }} · {{ fmtFull(r.handled_at) }}</small>
        </div>
        <p>{{ route(r) }}</p>
        <p v-if="r.kind === 'loan'">{{ shift(r) }}</p>
        <p v-else class="co-text">{{ localText(r.content).text }}</p>
        <p v-if="r.note" class="co-text">{{ r.note }}</p>
        <p v-if="r.reply" class="co-text">{{ r.reply }}</p>
        <el-button v-if="r.status === 'pending' && side === 'received'" type="primary"
                   :disabled="!net.online || loading" @click="open(r)">{{ t('co.review') }}</el-button>
        <el-button v-else-if="r.can_withdraw" :disabled="!net.online || loading" @click="open(r)">{{ t('co.withdraw') }}</el-button>
      </article>
    </div>
    <template #footer><el-button @click="visible = false">{{ t('common.close') }}</el-button></template>

    <el-dialog v-model="editing" :title="current ? title(current) : t('co.request')" data-enter="cancel"
               width="min(600px, 96vw)" append-to-body destroy-on-close :close-on-click-modal="false">
      <el-form v-if="!current && list" label-position="top" :disabled="busy">
        <el-form-item :label="t('co.host')">
          <el-select v-model="form.from_team_id" filterable>
            <el-option v-for="id in list.teams" :key="id" :value="id" :label="auth.teamLabel(id)" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('co.lender')">
          <el-select v-model="form.to_department_id" filterable>
            <el-option v-for="d in list.targets" :key="d.id" :value="d.id" :label="unit(d.plant_id, d.id)" />
          </el-select>
          <span class="muted">{{ t('co.peopleHint') }}</span>
        </el-form-item>
        <div class="co-fields">
          <el-form-item :label="t('co.date')">
            <el-date-picker v-model="form.day" value-format="YYYY-MM-DD" :clearable="false" style="width: 100%" />
          </el-form-item>
          <el-form-item :label="t('co.shift')">
            <el-select v-model="form.shift_kind">
              <el-option v-for="s in ['day', 'middle', 'night']" :key="s" :value="s" :label="t('shift.' + s)" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('co.count')">
            <el-input-number v-model="form.count" :min="1" :max="100" :precision="0" style="width: 100%" />
          </el-form-item>
        </div>
        <p class="muted">{{ t('co.night') }}</p>
        <el-form-item :label="t('co.needs')" required>
          <el-input v-model="form.note" type="textarea" :rows="3" maxlength="5000" />
        </el-form-item>
      </el-form>
      <div v-else-if="current" class="co-review" :class="{ 'co-inspect': review }">
        <b>{{ route(current) }}</b>
        <p v-if="loan">{{ shift(current) }}</p>
        <p v-else-if="!review" class="co-text">{{ localText(current.content).text }}</p>
        <p v-if="current.note" class="co-text">{{ current.note }}</p>
        <div v-if="review" v-loading="!preview" class="co-preview">
          <template v-if="loan">
            <p>{{ t('co.select') }}</p>
            <el-select :model-value="selected" :aria-label="t('co.select')" multiple filterable
                       :multiple-limit="current.count" :disabled="busy" @update:model-value="check">
              <el-option v-for="w in workers" :key="w.id" :value="w.id" :label="[$pn(w.name), auth.teamLabel(w.team_id)].filter(Boolean).join(' · ')" />
            </el-select>
            <template v-if="preview && selected.length">
              <p>{{ t(preview.conflicts.length ? 'co.conflicts' : 'co.noConflicts') }}</p>
              <p v-for="x in preview.conflicts" :key="x.id" class="co-warning">
                {{ [worker(x.id), t('att.st.' + x.status), x.shift_kind && t('shift.' + x.shift_kind),
                  x.hours, auth.teamLabel(x.team_id), x.source === 'manual' && t('att.edited'),
                  x.source === 'import' && t('att.importedSrc'), x.code, x.note !== x.code && x.note,
                  x.blocked && t('co.blocked')].filter(Boolean).join(' · ') }}
              </p>
            </template>
          </template>
          <template v-else-if="preview">
            <p v-if="preview.changed" class="co-warning">{{ t('co.changed') }}</p>
            <p>{{ preview.day }} · {{ t('shift.' + preview.shift_kind) }} · {{ t('task.kinds.' + preview.kind) }} · {{ t('status.' + preview.status) }}</p>
            <p class="co-text">{{ localText(preview.content).text }}</p>
            <p v-if="localText(preview.leftover).text" class="co-text">{{ t('task.leftover') }} · {{ localText(preview.leftover).text }}</p>
            <p v-if="preview.attachments">{{ t('co.photos', { n: preview.attachments }) }}</p>
            <p v-if="preview.devices.length">{{ t('co.readOnly') }}</p>
            <div class="co-actions" v-rove>
              <el-button v-for="e in preview.devices" :key="e.id" @click="showDocs(e)">
                {{ [e.code, localText(e.name).text, e.result && t('devres.' + e.result),
                  e.fault_category && t('parts.categories.' + e.fault_category)].filter(Boolean).join(' · ') }}
              </el-button>
            </div>
          </template>
          <el-checkbox v-if="needsCheck && !blocked" v-model="checked" :disabled="busy">
            {{ t(loan ? 'co.conflictOk' : 'co.latest') }}
          </el-checkbox>
        </div>
        <p>{{ t('co.reply') }}</p>
        <el-input v-model="reply" :aria-label="t('co.reply')" type="textarea" :rows="2" maxlength="5000" :disabled="busy" />
      </div>
      <p v-if="!net.online">{{ t('co.online') }}</p>
      <template #footer>
        <div class="co-actions co-end">
          <el-button @click="editing = false">{{ t('common.cancel') }}</el-button>
          <el-button v-if="!current" type="primary" :disabled="!net.online || !canSend || busy" @click="submit('send')">{{ t('co.send') }}</el-button>
          <template v-else-if="review">
            <el-button type="danger" plain :disabled="!net.online || busy" @click="submit('reject')">{{ t('co.reject') }}</el-button>
            <el-button type="primary" :disabled="!net.online || busy || !canApprove" @click="submit('approve')">{{ t('co.approve') }}</el-button>
          </template>
          <el-button v-else type="danger" :disabled="!net.online || busy" @click="submit('withdraw')">{{ t('co.withdraw') }}</el-button>
        </div>
      </template>
      <EquipmentDocs v-model="docs" :equipment="equipment" read-only />
    </el-dialog>
  </el-dialog>
</template>

<style scoped>
.co-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.co-actions .el-button { margin: 0; max-width: 100%; height: auto; min-height: 32px; white-space: normal; overflow-wrap: anywhere; }
.co-end { justify-content: flex-end; }
.co-list { margin-top: 14px; height: min(52vh, 520px); overflow: auto; }
.co-row { padding: 12px 0; border-top: 1px solid var(--el-border-color-lighter); }
.co-row, .co-review { line-height: 1.55; overflow-wrap: anywhere; }
.co-inspect { height: min(54vh, 520px); overflow: auto; }
.co-text { white-space: pre-wrap; }
.co-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr)); gap: 0 12px; }
.co-fields + p { margin-top: 0; }
.co-preview { min-height: 124px; }
.co-warning { color: var(--warn-text); }
.co-preview .el-checkbox { height: auto; max-width: 100%; white-space: normal; }
.co-preview :deep(.el-checkbox__label) { white-space: normal; }
p { margin: 8px 0; }
</style>
