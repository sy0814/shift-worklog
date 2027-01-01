<script setup>
// 状态字：第几位是运行、第几位是故障（位从 0 数，用户 2026-12-31：默认第 1 位运行、第 2 位故障）。
// 能看 WinCC 的人另外看到这两位现在是 0 还是 1，好对照现场。
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElOption, ElSelect } from 'element-plus'

const props = defineProps({ value: { type: Number, default: null }, bits: { type: Object, default: null }, disabled: Boolean })
const run = defineModel('run', { type: Number, default: null })
const fault = defineModel('fault', { type: Number, default: null })
const emit = defineEmits(['change'])
const { t } = useI18n()
const BITS = Array.from({ length: 32 }, (_, i) => i)
// 和画面的 bitOf 一样：负数按补码
const bit = (n) => (props.value == null || n == null ? null : Math.floor((((Math.trunc(props.value) % 2 ** 32) + 2 ** 32) % 2 ** 32) / 2 ** n) % 2)
const now = (n) => { const b = bit(n); return b == null ? '' : t('ebit.now', { v: b }) }
const rows = computed(() => [
  { key: 'run', label: t('epts.run'), model: run.value, other: fault.value, set: (v) => { run.value = v } },
  { key: 'fault', label: t('epts.fault'), model: fault.value, other: run.value, set: (v) => { fault.value = v } },
])
// 改过就不再说是画面上的设置
const asScreen = computed(() => props.bits?.source === 'screen' && props.bits.run === run.value && props.bits.fault === fault.value)
function change(r, v) {
  r.set(v === '' || v == null || v < 0 ? null : v)
  emit('change')
}
</script>

<template>
  <div class="ebit">
    <span v-for="r in rows" :key="r.key" class="ebit-one">
      <span class="ebit-l">{{ r.label }}</span>
      <el-select :model-value="r.model" size="small" clearable :disabled="disabled" :placeholder="t('ebit.none')" :aria-label="`${r.label} · ${t('ebit.pick')}`"
                 :value-on-clear="null" class="ebit-sel" @update:model-value="(v) => change(r, v)">
        <!-- 「不用」也是一个选项：清空图标键盘停不到 -->
        <el-option :value="-1" :label="t('ebit.none')" />
        <el-option v-for="n in BITS" :key="n" :value="n" :label="t('ebit.bit', { n })" :disabled="n === r.other" />
      </el-select>
      <span class="ebit-now">{{ now(r.model) }}</span>
    </span>
    <span class="ebit-note">{{ [value != null && t('ebit.value', { v: value }), asScreen && t('ebit.screen')].filter(Boolean).join(' · ') }}</span>
  </div>
</template>

<style scoped>
.ebit { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: center; font-size: 12px; line-height: 1.5; }
.ebit-one { display: inline-flex; align-items: center; gap: 6px; }
.ebit-sel { width: 112px; }
.ebit-now { min-width: 52px; }
.ebit-l, .ebit-note { color: var(--el-text-color-secondary); }
</style>
