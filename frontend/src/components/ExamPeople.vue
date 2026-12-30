<script setup>
// 选考试的人：整个班组或单个人。班组选中后单人不用再选；不能考的灰掉并说明原因
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElCheckbox } from 'element-plus'
import { triText } from '../examTime'

const teamIds = defineModel('teams', { type: Array, default: () => [] })
const workerIds = defineModel('workers', { type: Array, default: () => [] })
const props = defineProps({ groups: { type: Array, required: true }, exclude: { type: Array, default: () => [] }, onlyPeople: { type: Boolean, default: false } })
const { t, locale } = useI18n()
const free = (w) => !w.blocked && !props.exclude.includes(w.id)
const shown = computed(() => props.groups.map((g) => ({ ...g, free: g.workers.filter(free) })).filter((g) => g.workers.length))
const allOn = (g) => (props.onlyPeople ? g.free.length > 0 && g.free.every((w) => workerIds.value.includes(w.id)) : teamIds.value.includes(g.id))
const on = (g, w) => free(w) && (teamIds.value.includes(g.id) || workerIds.value.includes(w.id))
function toggleTeam(g) {
  const ids = g.free.map((w) => w.id), was = allOn(g)
  if (props.onlyPeople || g.id == null) { workerIds.value = was ? workerIds.value.filter((x) => !ids.includes(x)) : [...new Set([...workerIds.value, ...ids])]; return }
  teamIds.value = was ? teamIds.value.filter((x) => x !== g.id) : [...teamIds.value, g.id]
  workerIds.value = workerIds.value.filter((x) => !ids.includes(x))
}
function toggle(g, w) {
  if (teamIds.value.includes(g.id)) { // 从整个班组里去掉一个人：改成逐个选
    teamIds.value = teamIds.value.filter((x) => x !== g.id)
    workerIds.value = [...workerIds.value, ...g.free.map((x) => x.id).filter((x) => x !== w.id)]
  } else workerIds.value = workerIds.value.includes(w.id) ? workerIds.value.filter((x) => x !== w.id) : [...workerIds.value, w.id]
}
</script>

<template>
  <div class="xpe">
    <section v-for="g in shown" :key="g.id ?? 'none'">
      <el-checkbox :model-value="allOn(g)" :disabled="!g.free.length" @change="toggleTeam(g)"><b>{{ triText(g.name, locale) || '—' }}</b> · {{ t('exam.wholeTeam') }}</el-checkbox>
      <div class="xpe-list"><el-checkbox v-for="w in g.workers" :key="w.id" :model-value="on(g, w)" :disabled="!free(w)" @change="toggle(g, w)">{{ $pn(w.name) }}<small v-if="w.blocked"> ({{ t('exam.blocked.' + w.blocked) }})</small></el-checkbox></div>
    </section>
  </div>
</template>

<style scoped>
.xpe { display: grid; gap: 10px; }
.xpe section { border: 1px solid var(--el-border-color); border-radius: var(--radius-lg); padding: 6px 12px; }
.xpe-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 0 12px; padding-left: 22px; }
.xpe :deep(.el-checkbox) { height: auto; min-height: 32px; white-space: normal; margin-right: 0; }
</style>
