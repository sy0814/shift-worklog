<script setup>
// 系统设置 → 飞书问答（系统运维人员）：应用凭证、开关、连接状态、已绑定账号
import { ElButton, ElCard, ElForm, ElFormItem, ElInput, ElOption, ElSelect, ElSwitch } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import api from '../api'
import { confirmBox } from '../confirm'
import { fmtFull } from '../format'

const { t, locale } = useI18n()
const data = ref(null)
const busy = ref(false)
const form = reactive({ app_id: '', secret: '', enabled: false, external: true })
const picked = reactive({}) // 每个待批准的群选的厂

function take(d) {
  data.value = d
  Object.assign(form, { app_id: d.app_id, secret: '', enabled: d.enabled, external: d.external })
}
const load = async () => take((await api.get('/feishu/chat')).data)
onMounted(load)
const plantName = (p) => p[`name_${locale.value.slice(0, 2)}`] || p.name
async function approveGroup(g) {
  const plant = picked[g.rid] ?? (data.value.plants.length === 1 ? data.value.plants[0].id : null)
  if (!plant) return
  await confirmBox(t('fsc.groupAsk', { a: g.chat, p: plantName(data.value.plants.find((p) => p.id === plant)) }), t('fsc.approve'), { type: 'warning' })
  take((await api.post(`/feishu/chat/groups/${g.rid}/approve`, { plant_id: plant })).data)
}
async function removeGroup(g) {
  await confirmBox(t('fsc.groupRemoveAsk', { a: g.chat }), t('fsc.groupRemove'), { type: 'warning' })
  take((await api.delete(`/feishu/chat/groups/${g.rid}`)).data)
}
async function save() {
  busy.value = true
  try {
    take((await api.put('/feishu/chat', { app_id: form.app_id.trim(), secret: form.secret || null, enabled: form.enabled, external: form.external })).data)
    // 连接在后台建立，过几秒再看一次状态
    setTimeout(() => api.get('/feishu/chat', { silent: true }).then((r) => { data.value = r.data }).catch(() => {}), 12000)
  } finally {
    busy.value = false
  }
}
async function approve(b) {
  await confirmBox(t('fsc.approveAsk', { n: b.name }), t('fsc.approve'), { type: 'warning' })
  try {
    take((await api.post(`/feishu/chat/binds/${b.user_id}/approve`, { rid: b.rid })).data)
  } catch {
    await load() // 对方重新申请过：刷新后再看
  }
}
async function remove(b) {
  await confirmBox(t('fsc.removeAsk', { n: b.name }), t('fsc.remove'), { type: 'warning' })
  take((await api.delete(`/feishu/chat/binds/${b.user_id}`)).data)
}
</script>

<template>
  <el-card class="feishu-chat-card">
    <template #header><b>{{ t('fsc.title') }}</b></template>
    <p class="muted">{{ t('fsc.intro') }} {{ t('fsc.note') }}</p>
    <details>
      <summary>{{ t('fsc.how') }}</summary>
      <ol><li v-for="n in 6" :key="n">{{ t(`fsc.s${n}`) }}</li></ol>
    </details>
    <template v-if="data">
      <el-form label-position="top" class="chat-form" @submit.prevent="save">
        <el-form-item label="App ID"><el-input v-model="form.app_id" :maxlength="100" autocomplete="off" /></el-form-item>
        <el-form-item :label="t('fsc.secret')">
          <el-input v-model="form.secret" type="password" :maxlength="200" autocomplete="new-password" :placeholder="data.has_secret ? t('fsc.keep') : ''" />
        </el-form-item>
        <el-form-item :label="t('fsc.enable')"><el-switch v-model="form.enabled" /></el-form-item>
        <el-form-item :label="t('fsc.external')"><el-switch v-model="form.external" /></el-form-item>
        <el-button type="primary" native-type="submit" :loading="busy">{{ t('common.save') }}</el-button>
      </el-form>
      <p class="state" :class="{ good: data.connected, bad: data.enabled && data.error }">
        {{ !data.enabled ? t('fsc.disabled') : data.connected ? t('fsc.on') : data.error ? t('fsc.error', { x: data.error }) : t('fsc.off') }}
        <span v-if="data.last_message" class="muted">· {{ t('fsc.last', { x: fmtFull(new Date(data.last_message * 1000).toISOString()) }) }}</span>
      </p>
      <template v-if="data.binds.length">
        <b>{{ t('fsc.binds', { n: data.binds.length }) }}</b>
        <div v-for="b in data.binds" :key="b.user_id" class="bind">
          <span>{{ $pn(b.name) }}
            <span class="muted">· {{ t('fsc.who', { a: b.account, x: fmtFull(new Date(b.at).toISOString()) }) }}</span>
            <span v-if="!b.approved" class="muted">· {{ t('fsc.pending') }}</span></span>
          <span class="acts">
            <el-button v-if="!b.approved" link type="primary" @click="approve(b)">{{ t('fsc.approve') }}</el-button>
            <el-button link type="danger" @click="remove(b)">{{ t('fsc.remove') }}</el-button>
          </span>
        </div>
      </template>
      <template v-if="data.groups.length">
        <b class="head">{{ t('fsc.groups', { n: data.groups.length }) }}</b>
        <div v-for="g in data.groups" :key="g.rid" class="bind">
          <span>{{ t('fsc.group', { a: g.chat, x: fmtFull(new Date(g.at).toISOString()) }) }}
            <span class="muted">· {{ g.approved ? plantName(data.plants.find((p) => p.id === g.plant_id) || { name: '?' }) : t('fsc.pending') }}</span></span>
          <span class="acts">
            <template v-if="!g.approved">
              <el-select v-if="data.plants.length > 1" v-model="picked[g.rid]" class="plant" size="small" :placeholder="t('fsc.plant')">
                <el-option v-for="p in data.plants" :key="p.id" :label="plantName(p)" :value="p.id" />
              </el-select>
              <el-button link type="primary" @click="approveGroup(g)">{{ t('fsc.approve') }}</el-button>
            </template>
            <el-button link type="danger" @click="removeGroup(g)">{{ t('fsc.groupRemove') }}</el-button>
          </span>
        </div>
      </template>
    </template>
  </el-card>
</template>

<style scoped>
.feishu-chat-card { margin-bottom: 12px; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; }
ol { padding-left: 20px; line-height: 1.7; font-size: 13px; }
.chat-form { max-width: 420px; margin-top: 10px; }
.state { min-height: 22px; font-size: 13px; }
.good { color: var(--el-color-success); }
.bad { color: var(--el-color-danger); }
.bind { flex-wrap: wrap; display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 6px 0; border-top: 1px solid var(--line-soft); }
.acts { white-space: nowrap; flex: none; display: flex; align-items: center; gap: 8px; }
.acts .el-button + .el-button { margin-left: 0; }
.plant { width: 130px; }
.head { display: block; margin-top: 12px; }
</style>
