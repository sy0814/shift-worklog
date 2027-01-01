<script setup>
// 编辑一个部件 / 备件时的「AI 识别」：点了才把照片发出去；只补空白的栏目，不一样的列出来由人点。保存仍用原来的「保存」。
import { computed, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton } from 'element-plus'
import { translateError } from '../apiErrors'
import { compare, FIELD_LABEL, readPhoto } from '../partPhoto'

// now：表单里现在的内容 { name, model, … }；savedId：已保存的、自己的图片（没有就不传）
const props = defineProps({ kind: { type: String, required: true }, equipmentId: { type: Number, default: null },
  savedId: { type: Number, default: null }, file: { type: Object, default: null }, now: { type: Object, required: true } })
const emit = defineEmits(['apply'])
const busy = defineModel('busy', { type: Boolean, default: false }) // 识别中：外面的「保存」要等它，免得确认后内容又变
const { t, locale } = useI18n()
let auto = {} // 上次自动填进去的 { 栏目: [原来的, 填进去的] }；换选另一个部件时，没被人改过的先撤回，不能两个部件混在一起
const message = ref(''), bad = ref(false), found = ref([]), chosen = ref(null), unread = ref(0)
let request = null
const ready = computed(() => !!props.file || !!props.savedId)
const differs = computed(() => (chosen.value ? compare(props.kind, props.now, chosen.value).differs : []))
const unclear = computed(() => (chosen.value?.unclear || []).map(f => t(FIELD_LABEL[f])).join(' · '))

function reset() {
  request?.abort()
  request = null
  busy.value = bad.value = false
  message.value = ''
  found.value = []
  chosen.value = null
  unread.value = 0
}
watch(() => [props.file, props.savedId, props.equipmentId], reset)
// 换了照片：上一张自动填的撤回，免得 A 的资料配上 B 的图片
watch(() => props.file, () => { emit('apply', restored()); auto = {} })
onUnmounted(reset)

async function read() {
  if (!ready.value || busy.value) return
  reset()
  emit('apply', restored()) // 重新识别：上一张自动填的先撤回，不和这一张混在一起
  auto = {}
  const mine = request = new AbortController()
  busy.value = true
  try {
    const result = await readPhoto({ kind: props.kind, equipmentId: props.equipmentId, file: props.file,
      savedId: props.savedId, lang: locale.value, signal: mine.signal })
    if (request !== mine) return
    found.value = result.parts || []
    unread.value = result.unread || 0
    if (result.status !== 'ok' || !found.value.length) {
      bad.value = true
      message.value = t(result.status === 'blurry' ? 'pai.st.blurry' : 'pai.st.none')
    } else if (found.value.length === 1) choose(found.value[0])
  } catch (err) {
    if (request !== mine) return
    const detail = err.response?.data?.detail
    bad.value = true
    message.value = typeof detail === 'string' ? translateError(detail, locale.value, t) : t('common.requestFailed')
  } finally { if (request === mine) busy.value = false }
}

/** 自动填的、没被人改过的，换回原来的内容 */
const restored = () => Object.fromEntries(Object.entries(auto).filter(([f, [, v]]) => props.now[f] === v).map(([f, [old]]) => [f, old]))

function choose(part) {
  chosen.value = part
  const undo = restored()
  const now = { ...props.now, ...undo }
  const { fill, differs: other } = compare(props.kind, now, part)
  if (!now.name?.trim() && part.name) fill.name = part.name
  auto = Object.fromEntries(Object.entries(fill).map(([f, v]) => [f, [now[f] || '', v]]))
  const values = Object.keys(fill).filter(f => f !== 'name')
  bad.value = false
  message.value = values.length || fill.name ? t('pai.filled') : other.length ? '' : t('pai.allSame')
  if (!values.length && !other.length && !['model', 'manufacturer', 'technical_parameters'].some(f => part[f])) message.value = t('pai.nothing', { x: part.name })
  if (Object.keys({ ...undo, ...fill }).length) emit('apply', { ...undo, ...fill })
}
</script>

<template>
  <div class="ppr">
    <div class="ppr-row">
      <el-button :disabled="!ready" :loading="busy" @click="read">{{ t('pai.read') }}</el-button>
      <small>{{ t('pai.privacy') }}</small>
    </div>
    <div class="ppr-result" aria-live="polite">
      <p v-if="message" :class="{ bad }">{{ message }}</p>
      <template v-if="found.length > 1">
        <p>{{ t('pai.pick', { n: found.length }) }}</p>
        <div v-rove class="ppr-pick">
          <el-button v-for="(p, i) in found" :key="i" size="small" :type="chosen === p ? 'primary' : ''" :aria-pressed="chosen === p" @click="choose(p)">{{ [p.name, p.model].filter(Boolean).join(' · ') }}</el-button>
        </div>
      </template>
      <div v-for="d in differs" :key="d.field" class="ppr-differs">
        <span>{{ t('pai.onPhoto', { f: t(FIELD_LABEL[d.field]) }) }}{{ locale === 'zh' ? '：' : ': ' }}<b>{{ d.now }}</b></span>
        <el-button size="small" @click="emit('apply', { [d.field]: d.now })">{{ t('pai.fill') }}</el-button>
      </div>
      <p v-if="unread" class="bad">{{ t('pai.unread', { n: unread }) }}</p>
      <p v-if="unclear" class="bad">{{ t('pai.unclear', { x: unclear }) }}</p>
    </div>
  </div>
</template>

<style scoped>
.ppr { width: 100%; }
.ppr-row { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; }
.ppr-row small { flex: 1; min-width: 180px; color: var(--el-text-color-secondary); line-height: 1.5; }
.ppr-result { min-height: 24px; margin-top: 4px; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.ppr-result p { margin: 0; }
.ppr-result .bad { color: var(--el-color-warning); }
.ppr-pick { display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0; }
.ppr-pick :deep(.el-button) { margin-left: 0; max-width: 100%; height: auto; min-height: 24px; white-space: normal; }
.ppr-differs { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 2px 0; }
.ppr-differs span { min-width: 0; white-space: pre-wrap; }
</style>
