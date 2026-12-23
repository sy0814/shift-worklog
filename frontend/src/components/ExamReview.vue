<script setup>
// 填空复核：没匹配上的写法逐条判对错。不显示姓名；同样的写法只判一次，对全场生效
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElImage, ElTag } from 'element-plus'
import api from '../api'
import { triText } from '../examTime'

const props = defineProps({ paperId: { type: Number, required: true } })
const emit = defineEmits(['changed'])
const { t, locale } = useI18n()
const rows = ref([]), loaded = ref(false), busy = ref('')
const tri = (v) => triText(v, locale.value)
async function load() { rows.value = (await api.get(`/exams/papers/${props.paperId}/review`)).data; loaded.value = true }
async function rule(r, a, correct) {
  if (a.state === (correct ? 'correct' : 'wrong')) return
  busy.value = r.item_id + JSON.stringify(a.value)
  try {
    rows.value = (await api.post(`/exams/papers/${props.paperId}/review`, { item_id: r.item_id, value: a.value, correct })).data
    emit('changed')
  } catch { /* 已提示 */ } finally { busy.value = '' }
}
watch(() => props.paperId, load, { immediate: true })
defineExpose({ load })
</script>

<template>
  <div class="exam-review">
    <p class="xv-muted">{{ t(loaded && !rows.length ? 'exam.reviewNone' : 'exam.reviewHint') }}</p>
    <article v-for="r in rows" :key="r.item_id" class="xv-item">
      <div><b>{{ r.no }}. {{ r.code }}</b> {{ tri(r.stem) }}</div>
      <el-image v-if="r.image_url" :src="r.image_url" :preview-src-list="[r.image_url]" fit="contain" class="xv-img" preview-teleported />
      <div class="xv-ok">{{ t('exam.rightAnswer') }}: {{ r.answer.map((g) => g.join(' / ')).join(' | ') }}</div>
      <div v-for="a in r.answers" :key="JSON.stringify(a.value)" class="xv-row">
        <span class="xv-text"><b>{{ a.value.join(' | ') }}</b><small>{{ t('exam.writtenBy', { n: a.count }) }}</small></span>
        <el-tag size="small" class="xv-tag" :type="{ pending: 'warning', correct: 'success', wrong: 'danger' }[a.state]">{{ t('exam.itemState.' + a.state) }}</el-tag>
        <el-button size="small" type="success" :plain="a.state !== 'correct'" :disabled="!!busy" @click="rule(r, a, true)">{{ t('exam.ruleRight') }}</el-button>
        <el-button size="small" type="danger" :plain="a.state !== 'wrong'" :disabled="!!busy" @click="rule(r, a, false)">{{ t('exam.ruleWrong') }}</el-button>
      </div>
    </article>
  </div>
</template>

<style scoped>
.exam-review { display: grid; gap: 14px; }
.xv-muted { color: var(--el-text-color-regular); font-size: 14px; margin: 0; }
.xv-item { border: 1px solid var(--el-border-color); border-radius: 8px; padding: 12px 14px; display: grid; gap: 8px; line-height: 1.5; overflow-wrap: anywhere; }
.xv-img { height: 180px; background: #fff; }
.xv-ok { color: var(--el-color-success-dark-2); }
.xv-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding-top: 8px; border-top: 1px solid var(--el-border-color-lighter); }
.xv-row .el-button { margin: 0; }
.xv-text { flex: 1 1 160px; min-width: 0; }
.xv-text small { display: block; color: var(--el-text-color-secondary); }
.xv-tag { min-width: 96px; } /* 判完后标签变短，按钮不能挪位 */
@media (max-width: 600px) { .xv-text { flex-basis: 100%; } }
</style>
