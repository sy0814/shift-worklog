<script setup>
// 「AI 问答」页：把本人的飞书账号绑到自己的 MICA 账号。没启用飞书问答时什么都不显示。
import { ElButton, ElDialog } from 'element-plus'
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import api from '../api'
import { confirmBox } from '../confirm'

const { t } = useI18n()
const state = ref(null)
const code = ref(null)
const open = ref(false)
const load = async () => { state.value = (await api.get('/assistant/feishu', { silent: true })).data }
onMounted(() => load().catch(() => {}))
async function link() {
  code.value = (await api.post('/assistant/feishu/code')).data
  open.value = true
}
async function unlink() {
  await confirmBox(t('fsc.unlinkAsk'), t('fsc.unlink'), { type: 'warning' })
  state.value = (await api.delete('/assistant/feishu')).data
}
const done = () => { open.value = false; load().catch(() => {}) }
</script>

<template>
  <div v-if="state?.enabled" class="feishu-link">
    <template v-if="state.bound">
      <span class="muted">{{ t(state.approved ? 'fsc.linked' : 'fsc.waiting') }}</span>
      <el-button link type="primary" @click="unlink">{{ t('fsc.unlink') }}</el-button>
    </template>
    <el-button v-else link type="primary" @click="link">{{ t('fsc.link') }}</el-button>
    <el-dialog v-model="open" data-enter="cancel" :title="t('fsc.codeTitle')" width="min(420px, 94vw)" append-to-body @closed="load().catch(() => {})">
      <template v-if="code">
        <p>{{ t('fsc.codeText', { n: code.minutes }) }}</p>
        <p class="code">{{ t('fsc.cmd', { code: code.code }) }}</p>
      </template>
      <template #footer><el-button type="primary" @click="done">{{ t('fsc.done') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.feishu-link { display: flex; align-items: center; gap: 8px; justify-content: flex-end; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; }
.code { font-size: 20px; font-weight: 600; text-align: center; user-select: all; }
</style>
