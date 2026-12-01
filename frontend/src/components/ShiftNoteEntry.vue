<script setup>
import { useI18n } from 'vue-i18n'
import { localText } from '../i18n'
import { fmtFull } from '../format'
import { useAuth } from '../stores/auth'

defineProps({
  note: { type: Object, required: true },
  formatTime: { type: Function, default: fmtFull },
})
const { t } = useI18n()
const auth = useAuth()
</script>

<template>
  <div class="shift-note-entry">
    <div class="shift-note-meta">
      <strong>{{ auth.teamLabel(note.team_id) }}</strong>
      <span>{{ $pn(note.updated_by_name) }} · {{ formatTime(note.updated_at) }}</span>
      <span v-if="note.translation_status === 'pending'">{{ t('tr.translating') }}</span>
      <span v-else-if="note.translation_status === 'failed'">{{ t('tr.failed') }}</span>
      <slot />
    </div>
    <p>{{ localText(note.content, note.source_lang).text }}</p>
  </div>
</template>

<style scoped>
.shift-note-entry { min-width: 0; overflow-wrap: anywhere; }
.shift-note-entry + .shift-note-entry { margin-block-start: 0.5rem; }
.shift-note-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 0.25rem 0.65rem; font-size: 0.875rem; }
.shift-note-meta span { color: #5c6470; }
.shift-note-entry p { white-space: pre-wrap; margin: 0.25rem 0 0; }
@media print {
  .shift-note-meta { break-after: avoid; }
}
</style>
