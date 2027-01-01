<script setup>
import SharedNote from './SharedNote.vue'
import {
  ElAlert, ElButton, ElCheckbox, ElCollapse, ElCollapseItem, ElInput, ElMessage,
  ElOption, ElSelect, ElSwitch, ElTimeSelect,
} from 'element-plus'
// AI 定期报表（日报 / 周报 / 月报）的开关和飞书机器人：只有系统管理员看得到（AI 分析页顶部）
import { onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import api from '../api'
import { LANGS, localName } from '../i18n'
import { useAuth } from '../stores/auth'
import { confirmBox } from '../confirm'

const { t, locale } = useI18n()
const KINDS = ['daily', 'weekly', 'monthly']
const auth = useAuth()
const cfg = reactive({ reports: null, mask_names: false, bots: [], plant_id: null, company: false })
const loading = ref(false)
let saved = ''
let masked = false
const subscribed = (kind) => cfg.bots.filter((b) => b.enabled && b.topics.includes(kind))
function choose(kind, on) {
  if (on) cfg.reports[kind].bot_ids = subscribed(kind).map((b) => b.id)
  else delete cfg.reports[kind].bot_ids
}
const fs = ref({ configured: false, hint: null, has_secret: false })
const hook = reactive({ url: '', secret: '' })
const saving = ref(false)
const savingHook = ref(false)
const testing = ref(false)
const open = ref([])
const others = ref(0) // 除共用机器人外，还有几个机器人也收定期报表

function apply(data) {
  cfg.plant_id = data.plant_id
  cfg.company = data.company
  cfg.bots = data.bots
  cfg.reports = data.reports
  cfg.mask_names = data.mask_names
  saved = JSON.stringify(data.reports)
  masked = data.mask_names
  fs.value = data.feishu
  others.value = data.feishu_others || 0
}
async function load(company = false) {
  if (loading.value || saving.value) return
  if (cfg.reports && (masked !== cfg.mask_names || saved !== JSON.stringify(cfg.reports))) {
    await confirmBox(t('fsb.discard'), t('rs.title'), { type: 'warning' })
  }
  loading.value = true
  try {
    const params = company ? { company: true } : { plant_id: auth.currentPlant?.id }
    apply((await api.get('/analysis/schedule', { params })).data)
  } finally {
    loading.value = false
  }
}
onMounted(() => load())

async function save() {
  saving.value = true
  try {
    const body = { ...cfg.reports, plant_id: cfg.plant_id, company: cfg.company }
    if (masked !== cfg.mask_names) body.mask_names = cfg.mask_names
    apply((await api.put('/analysis/schedule', body)).data)
    ElMessage.success(t('common.saved'))
  } finally {
    saving.value = false
  }
}
async function saveHook(clear = false) {
  savingHook.value = true
  try {
    const body = clear ? { url: '' } : { url: hook.url.trim() || null, secret: hook.secret.trim() || null }
    apply((await api.put('/analysis/feishu', body)).data)
    hook.url = ''
    hook.secret = ''
    ElMessage.success(t('common.saved'))
  } finally {
    savingHook.value = false
  }
}
async function test() {
  testing.value = true
  try {
    await api.post('/analysis/feishu/test', { lang: locale.value })
    ElMessage.success(t('rs.testSent'))
  } finally {
    testing.value = false
  }
}
</script>

<template>
  <div class="rsched-box">
    <el-collapse v-model="open">
      <el-collapse-item name="s">
        <template #title>
          <b>{{ t('rs.title') }}</b>
          <span v-if="cfg.reports" class="rsched-sum">
            <b v-if="auth.multiPlant">{{ cfg.company ? t('fsb.company') : localName(auth.currentPlant) }}</b>
            <span v-for="k in KINDS" :key="k" :class="['rsched-chip', { on: cfg.reports[k].enabled }]">
              {{ t(`rs.kind.${k}`) }} {{ cfg.reports[k].enabled ? t('rs.on') : t('rs.off') }}
            </span>
          </span>
        </template>
        <template v-if="cfg.reports">
          <el-select v-if="auth.multiPlant" :model-value="cfg.company" :aria-label="t('fsb.scope')" :disabled="loading || saving" @change="load">
            <el-option :value="false" :label="localName(auth.currentPlant)" />
            <el-option :value="true" :label="t('fsb.company')" />
          </el-select>
          <p class="rsched-hint">{{ t(!auth.multiPlant ? 'rs.hint' : cfg.company ? 'fsb.companyHint' : 'fsb.plantHint') }}</p>
          <SharedNote v-if="!cfg.company" :plant="auth.multiPlant ? cfg.plant_id : undefined" />
          <div v-for="k in KINDS" :key="k" class="rsched-row">
            <el-switch v-model="cfg.reports[k].enabled" />
            <b class="rsched-name">{{ t(`rs.kind.${k}`) }}</b>
            <span class="rsched-when">{{ t(`rs.when.${k}`) }}</span>
            <el-time-select v-model="cfg.reports[k].time" start="00:00" step="00:15" end="23:45" format="HH:mm" :clearable="false" style="width: 110px" />
            <el-select v-model="cfg.reports[k].lang" style="width: 120px">
              <el-option v-for="l in LANGS" :key="l.code" :label="l.label" :value="l.code" />
            </el-select>
            <el-checkbox v-model="cfg.reports[k].feishu">{{ t('rs.toFeishu') }}</el-checkbox>
            <div v-if="auth.multiPlant" class="rsched-target">
              <el-checkbox :model-value="!!cfg.reports[k].bot_ids" :disabled="!cfg.reports[k].feishu" @change="choose(k, $event)">{{ t('fsb.pick') }}</el-checkbox>
              <el-select v-if="cfg.reports[k].bot_ids" v-model="cfg.reports[k].bot_ids" multiple collapse-tags collapse-tags-tooltip :disabled="!cfg.reports[k].feishu" :placeholder="t('fsb.noTarget')" :aria-label="t('fsb.pick')">
                <el-option v-for="b in cfg.bots.filter(x => x.topics.includes(k))" :key="b.id" :value="b.id" :disabled="!b.enabled" :label="(b.name || t('fsb.shared')) + (b.enabled ? '' : ' · ' + t('fsb.off'))" />
              </el-select>
              <span v-else class="rsched-hint">{{ t('fsb.subscribed', { n: subscribed(k).length }) }}</span>
            </div>
          </div>
          <SharedNote v-if="auth.multiPlant" />
          <div class="rsched-row">
            <el-switch v-model="cfg.mask_names" />
            <span>{{ t('rs.mask') }}</span>
          </div>
          <p class="rsched-hint">{{ t('rs.maskHint') }}</p>
          <el-button type="primary" :loading="saving" :disabled="loading" @click="save">{{ t('common.save') }}</el-button>

          <p v-if="auth.isOps && auth.multiPlant" class="rsched-hint"><router-link to="/settings#feishu">{{ t('fsb.manage') }}</router-link></p>
          <template v-else-if="auth.isOps">
            <h4 class="rsched-h">{{ t('rs.feishu') }}</h4>
            <el-alert :type="fs.configured ? 'success' : 'info'" :closable="false" show-icon
                      :title="fs.configured ? t('rs.fsSet', { hint: fs.hint }) + (fs.has_secret ? ' · ' + t('rs.fsSigned') : '') : t('rs.fsNotSet')" />
            <p class="rsched-hint"><span v-if="others">{{ t('fsb.others', { n: others }) }} · </span><router-link to="/settings#feishu">{{ t('fsb.manage') }}</router-link></p>
            <ol class="rsched-steps">
              <li>{{ t('rs.step1') }}</li>
              <li>{{ t('rs.step2') }}</li>
              <li>{{ t('rs.step3') }}</li>
            </ol>
            <div class="rsched-hook">
              <el-input v-model="hook.url" :placeholder="fs.configured ? t('rs.urlKeep') : 'https://open.feishu.cn/open-apis/bot/v2/hook/…'" clearable />
              <el-input v-model="hook.secret" type="password" show-password :placeholder="t('rs.secretPh')" clearable />
            </div>
            <div class="rsched-btns">
              <el-button type="primary" :loading="savingHook" :disabled="!hook.url.trim() && !hook.secret.trim()" @click="saveHook()">{{ t('rs.saveHook') }}</el-button>
              <el-button :loading="testing" :disabled="!fs.configured" @click="test">{{ t('rs.test') }}</el-button>
              <el-button :disabled="!fs.configured" @click="saveHook(true)">{{ t('rs.clear') }}</el-button>
            </div>
            <p class="rsched-hint">{{ t('rs.fsNote') }}</p>
          </template>
        </template>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<style scoped>
.rsched-box { background: var(--el-bg-color); border-radius: 8px; padding: 0 12px; margin-bottom: 12px; }
.rsched-sum { margin-left: 12px; display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; font-weight: normal; }
.rsched-chip { font-size: 12px; color: var(--el-text-color-secondary); background: var(--el-color-info-light-9); border-radius: 10px; padding: 0 8px; line-height: 20px; }
.rsched-chip.on { color: var(--el-color-success); background: var(--el-color-success-light-9); }
.rsched-row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 6px 0; border-bottom: 1px solid var(--line-soft); }
.rsched-name { min-width: 72px; }
.rsched-target { display: flex; width: 100%; align-items: center; flex-wrap: wrap; gap: 8px; }
.rsched-target .el-select, .rsched-target .rsched-hint { flex: 1 1 240px; min-width: 0; }
.rsched-row + .shared-note { margin: 12px 0 0; }
.rsched-when { color: var(--el-text-color-regular); font-size: 13px; flex: 1 1 200px; }
.rsched-hint { color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.6; margin: 6px 0 10px; }
.rsched-hint a { color: var(--el-color-primary); }
.rsched-h { margin: 18px 0 8px; }
.rsched-steps { font-size: 13px; color: var(--el-text-color-regular); line-height: 1.7; padding-left: 20px; margin: 8px 0; }
.rsched-hook { display: grid; grid-template-columns: 2fr 1fr; gap: 8px; margin: 8px 0; }
@media (max-width: 700px) { .rsched-hook { grid-template-columns: 1fr; } }
.rsched-btns { display: flex; gap: 8px; flex-wrap: wrap; }
.rsched-btns .el-button + .el-button { margin-left: 0; }
</style>
