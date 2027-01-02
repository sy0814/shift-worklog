<script setup>
// 我的接口密钥：给命令行工具 / 本机 AI 工具（MCP）用。明文只在新建后显示一次。
import { computed, nextTick, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElAlert, ElButton, ElCheckbox, ElCheckboxGroup, ElDialog, ElForm, ElFormItem, ElInput, ElMessage, ElRadioButton, ElRadioGroup } from 'element-plus'
import api from '../api'
import ApiKeyList from './ApiKeyList.vue'

const emit = defineEmits(['changed'])
const { t } = useI18n()
const open = ref(false)
const data = ref(null)
const busy = ref(false)
const token = ref('')
const tokenBox = ref(null)
const form = reactive({ name: '', tools: [], days: 90 })
const DAYS = [30, 90, 180, 365]
const hold = computed(() => busy.value || !!token.value)
const full = computed(() => (data.value?.items.length || 0) >= 10)
const blocked = computed(() => !data.value?.enabled || !data.value.can_create || full.value)

async function load() {
  data.value = (await api.get('/api-keys')).data
}
async function show() {
  await load()
  token.value = ''
  Object.assign(form, { name: '', tools: [...data.value.tools], days: 90 })
  open.value = true
}
defineExpose({ show })
async function create() {
  if (busy.value || blocked.value || token.value || !form.name.trim() || !form.tools.length) return
  busy.value = true
  try {
    token.value = (await api.post('/api-keys', { name: form.name.trim(), tools: form.tools, days: form.days })).data.token
    form.name = ''
    await reload()
  } finally {
    busy.value = false
  }
}
async function reload() {
  emit('changed')
  await load()
}
async function copy() {
  try {
    await navigator.clipboard.writeText(token.value)
    ElMessage.success(t('ak.copied'))
  } catch {
    ElMessage.warning(t('ak.copyFail'))
    await nextTick()
    tokenBox.value?.select()
  }
}
</script>

<template>
  <!-- 明文只显示一次：正在新建、显示着的时候不能关掉 -->
  <el-dialog v-model="open" data-enter="save" :title="t('ak.mine')" width="min(600px, 94vw)" append-to-body class="api-keys-dialog"
             :close-on-click-modal="!hold" :close-on-press-escape="!hold" :show-close="!hold" @closed="token = ''">
    <template v-if="data">
      <p class="muted">{{ t('ak.intro') }}</p>
      <el-alert type="warning" :closable="false" show-icon :title="t('ak.warn')" />
      <section v-if="token" class="fresh">
        <b>{{ t('ak.once') }}</b>
        <div class="row">
          <el-input ref="tokenBox" :model-value="token" readonly class="token" :aria-label="t('ak.mine')" />
          <el-button type="primary" @click="copy">{{ t('ak.copy') }}</el-button>
        </div>
        <b>{{ t('ak.how') }}</b>
        <ol>
          <li v-for="(c, k) in { how1: 'mica login', how2: 'mica tasks --status open', how3: 'mcp' }" :key="k">
            <i18n-t :keypath="`ak.${k}`" tag="span"><template #c><code>{{ c }}</code></template></i18n-t>
          </li>
        </ol>
      </section>
      <template v-else>
        <el-alert v-if="blocked" class="gap" type="info" :closable="false" :title="t(!data.enabled ? 'ak.off' : full ? 'ak.limit' : 'ak.noPerm')" />
        <el-form v-else label-position="top" class="gap" @submit.prevent>
          <el-form-item :label="t('ak.name')"><el-input v-model="form.name" :maxlength="80" :placeholder="t('ak.namePh')" /></el-form-item>
          <el-form-item :label="t('ak.tools')">
            <el-checkbox-group v-model="form.tools"><el-checkbox v-for="x in data.tools" :key="x" :value="x">{{ t(`ak.tool.${x}`) }}</el-checkbox></el-checkbox-group>
          </el-form-item>
          <el-form-item :label="t('ak.days')">
            <el-radio-group v-model="form.days"><el-radio-button v-for="n in DAYS" :key="n" :value="n">{{ t('ak.nDays', { n }) }}</el-radio-button></el-radio-group>
          </el-form-item>
        </el-form>
        <ApiKeyList :items="data.items" @removed="reload" />
      </template>
    </template>
    <template #footer>
      <el-button v-if="token" type="primary" @click="token = ''">{{ t('ak.saved') }}</el-button>
      <template v-else>
        <el-button :disabled="busy" @click="open = false">{{ t('common.close') }}</el-button>
        <el-button v-if="!blocked" type="primary" :loading="busy" :disabled="!form.name.trim() || !form.tools.length" @click="create">{{ t('ak.create') }}</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<style scoped>
.muted { color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.6; margin: 0 0 10px; }
.gap { margin-top: 12px; }
.fresh { margin-top: 14px; line-height: 1.7; }
.row { display: flex; gap: 8px; margin: 6px 0 14px; }
.token :deep(input) { font-family: monospace; }
ol { padding-left: 20px; margin: 4px 0 0; }
code { background: var(--el-fill-color-light); border-radius: 3px; padding: 1px 5px; white-space: nowrap; }
</style>
