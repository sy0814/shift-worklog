<script setup>
// AI 提出的改动：列出改之前 / 改之后，提问的人点「确认修改」才保存（后端 ai_changes.py）。
// 现在只有网络拓扑；以后的监控视频拓扑图也用这个卡片。
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElMessage, ElTag } from 'element-plus'
import api from '../api'
import { localName } from '../i18n'
import { useAuth } from '../stores/auth'

const props = defineProps({ modelValue: { type: Object, required: true }, questionId: { type: Number, required: true } })
const emit = defineEmits(['update:modelValue', 'open'])
const { t, tm } = useI18n()
const auth = useAuth()
const busy = ref('')
const TYPE = { create: 'success', update: 'warning', delete: 'danger' }

// 台账里存的是中文：列名和固定选项翻成界面语言，设备名、端口照原样（和现场标签一致）
const label = (f) => tm('log.field')[f] || f
const value = (v) => (v === '' ? '—' : tm('topo.values')[v] || v)

// 新增时上面那行已经写了两端，不再重复列
const IN_LINE = new Set(['线缆编号', 'A端设备', 'A端端口', 'B端设备', 'B端端口', '起点', '终点'])
const fieldsOf = (c) => (c.line && c.action === 'create' ? c.fields.filter((f) => !IN_LINE.has(f.field)) : c.fields)

async function decide(accept) {
  busy.value = accept ? 'yes' : 'no'
  try {
    const { data } = await api.post(`/assistant/${props.questionId}/proposal`, { accept, plant_id: props.modelValue.plant_id })
    emit('update:modelValue', data)
    if (accept) ElMessage.success(t('prop.done'))
  } catch {
    // api.js 已经提示了原因
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <div class="ai-proposal">
    <div class="ap-head">
      <template v-if="auth.multiPlant">{{ localName(auth.plants.find(p => p.id === modelValue.plant_id)) }} · </template>
      {{ t('prop.title', { n: modelValue.changes.length }) }}
    </div>
    <div v-for="(c, i) in modelValue.changes" :key="i" class="ap-item">
      <div class="ap-name">
        <el-tag :type="TYPE[c.action]" size="small" disable-transitions>{{ t('prop.' + c.action) }}</el-tag>
        <b>{{ t('prop.sheet.' + c.sheet) }} · {{ c.name }}</b>
      </div>
      <div v-if="c.line && c.line !== c.name" class="ap-line">{{ c.line }}</div>
      <div v-for="f in fieldsOf(c)" :key="f.field" class="ap-field">
        <span class="ap-label">{{ label(f.field) }}</span>
        <span><template v-if="c.action === 'update'"><s>{{ value(f.old) }}</s> → </template>{{ value(f.new) }}</span>
      </div>
      <div v-if="c.warn" class="ap-warn">{{ t('prop.warn.' + c.warn) }}</div>
    </div>
    <div class="ap-foot">
      <template v-if="modelValue.status === 'pending'">
        <span class="ap-note">{{ t('prop.note') }}</span>
        <el-button :disabled="!!busy" :loading="busy === 'no'" @click="decide(false)">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :disabled="!!busy" :loading="busy === 'yes'" @click="decide(true)">{{ t('prop.confirm') }}</el-button>
      </template>
      <template v-else>
        <span class="ap-note">{{ modelValue.status === 'applied' ? t('prop.applied', { v: modelValue.version }) : t('prop.cancelled') }}</span>
        <el-button v-if="modelValue.status === 'applied' && modelValue.changes.some((c) => c.device)"
          @click="emit('open', modelValue.changes.find((c) => c.device).device, modelValue.plant_id)">{{ t('prop.view') }}</el-button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.ai-proposal { margin-top: 12px; border: 1px solid var(--el-color-warning-light-5); border-radius: 8px; background: var(--el-bg-color); font-size: 13px; }
.ap-head { padding: 8px 12px; font-weight: 600; background: var(--el-color-warning-light-9); border-radius: 8px 8px 0 0; }
.ap-item { padding: 8px 12px; border-top: 1px solid var(--el-border-color-lighter); overflow-wrap: anywhere; }
.ap-name { display: flex; gap: 8px; align-items: baseline; }
.ap-line { margin-top: 4px; }
.ap-field { display: grid; grid-template-columns: minmax(80px, 120px) 1fr; gap: 8px; margin-top: 4px; }
.ap-label, .ap-note { color: var(--el-text-color-secondary); }
.ap-field s { color: var(--el-text-color-secondary); }
.ap-warn { margin-top: 4px; color: var(--el-color-warning-dark-2); }
/* 按钮行高度固定：确认前后切换时下面的内容不跳 */
.ap-foot { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; min-height: 32px; padding: 8px 12px; border-top: 1px solid var(--el-border-color-lighter); }
.ap-note { flex: 1 1 160px; }
.ap-foot .el-button + .el-button { margin-left: 0; }
@media (max-width: 760px) { .ap-note { flex-basis: 100%; } .ap-foot .el-button { flex: 1; } }
</style>
