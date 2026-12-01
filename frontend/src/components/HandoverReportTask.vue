<script setup>
import { useI18n } from 'vue-i18n'
import { localText } from '../i18n'
import { useAuth } from '../stores/auth'

defineProps({
  task: { type: Object, required: true },
  formatTime: { type: Function, required: true },
})
defineEmits(['open'])

const { t } = useI18n()
const auth = useAuth()
</script>

<template>
  <li class="report-task-row">
    <button type="button" class="report-task-link" @click="$emit('open', task.id)">
      {{ localText(task.content, task.source_lang).text }}
    </button>
    <span v-if="task.equipment">{{ task.equipment.code }}</span>
    <span v-if="task.lead">★ {{ $pn(task.lead.name) }}</span>
    <span v-if="task.workers.length">{{ task.workers.map((worker) => $pn(worker.name)).join(', ') }}</span>
    <span v-if="task.start_at || task.end_at">{{ formatTime(task.start_at) || '—' }} – {{ formatTime(task.end_at) || '—' }}</span>
    <span>{{ t('report.photos', { n: task.attachments.length }) }}</span>
    <span v-if="task.received" class="report-task-received">{{ t('report.received') }}</span>
    <span v-if="task.received && task.handover_in">
      {{ t('report.from', { team: auth.teamLabel(task.handover_in.team_id) }) }}<template v-if="task.handover_in.note"> · {{ task.handover_in.note }}</template>
    </span>
    <span v-if="task.handover_out">
      {{ t('report.to', { team: auth.teamLabel(task.handover_out.team_id) }) }}<template v-if="task.handover_out.note"> · {{ task.handover_out.note }}</template>
    </span>
    <span v-if="task.auto">{{ t('report.auto') }}</span>
    <strong v-if="localText(task.leftover, task.leftover_source_lang).text" class="report-task-warning">
      {{ t('task.leftover') }} · {{ localText(task.leftover, task.leftover_source_lang).text }}
    </strong>
    <strong v-if="task.status === 'discarded'" class="report-task-warning">
      {{ t('report.reason') }} · {{ localText(task.discard_reason, task.discard_reason_lang).text }}
    </strong>
  </li>
</template>

<style scoped>
.report-task-row { display: flex; align-items: baseline; flex-wrap: wrap; gap: 0.15rem 0.7rem; padding: 0.3rem 0; }
.report-task-link { background: none; border: none; color: var(--el-color-primary-dark-2); cursor: pointer; font: inherit; font-weight: 600; padding: 0; text-align: start; max-width: 100%; overflow-wrap: anywhere; }
.report-task-link:hover, .report-task-link:focus-visible { text-decoration: underline; }
.report-task-received { border: 1px solid currentColor; border-radius: 0.25rem; padding: 0 0.35rem; color: #236047; }
.report-task-warning { color: #a32926; }
@media print { .report-task-link { color: inherit; } }
</style>
