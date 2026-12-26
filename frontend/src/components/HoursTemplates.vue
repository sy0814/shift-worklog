<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElMessage, ElMessageBox, ElOption, ElSelect } from 'element-plus'
import api from '../api'
import { fullHours } from '../cycle'
import { confirmBox } from '../confirm'

const props = defineProps({ hours: { type: String, required: true } })
const emit = defineEmits(['apply'])
const { t } = useI18n()
const items = ref([])
const selected = ref('')
const busy = ref(true)
const url = '/hours-templates'

onMounted(async () => {
  try {
    items.value = (await api.get(url)).data
  } finally {
    busy.value = false
  }
})

function apply(name) {
  const item = items.value.find(x => x.name === name)
  if (item) emit('apply', item.hours)
}

function confirmChange(key, name) {
  return confirmBox(t(key, { name }), t('ht.title'), {
    confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'), type: 'warning',
  }).then(() => true, () => false)
}

async function save() {
  const hours = props.hours
  const answer = await ElMessageBox.prompt(fullHours(hours), t('ht.save'), {
    inputPlaceholder: t('ht.name'), inputValue: selected.value,
    inputValidator: value => (!!value?.trim() && value.trim().length <= 40) || t('ht.name'),
    confirmButtonText: t('common.save'), cancelButtonText: t('common.cancel'),
  }).catch(() => null)
  if (!answer) return
  const name = answer.value.trim()
  const exists = items.value.some(x => x.name === name)
  if (!exists && items.value.length >= 50) return ElMessage.warning(t('ht.limit'))
  if (exists && !await confirmChange('ht.replace', name)) return
  busy.value = true
  try {
    items.value = (await api.put(url, { name, hours })).data
    selected.value = name
    ElMessage.success(t('common.saved'))
  } finally {
    busy.value = false
  }
}

async function remove() {
  const name = selected.value
  if (!await confirmChange('ht.remove', name)) return
  busy.value = true
  try {
    items.value = (await api.delete(url, { params: { name } })).data
    selected.value = ''
    ElMessage.success(t('common.deleted'))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="templates">
    <el-select v-if="items.length" v-model="selected" clearable filterable size="small"
      :placeholder="t('ht.title')" :disabled="busy" @change="apply">
      <el-option v-for="item in items" :key="item.name" :label="item.name" :value="item.name">
        {{ item.name }} · {{ fullHours(item.hours) }}
      </el-option>
    </el-select>
    <el-button size="small" plain type="primary" :disabled="busy || !hours" @click="save">{{ t('ht.save') }}</el-button>
    <el-button v-if="selected" size="small" link type="danger" :disabled="busy" @click="remove">{{ t('ht.delete') }}</el-button>
  </div>
</template>

<style scoped>
.templates { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 8px 0; }
.templates .el-select { flex: 1 1 140px; min-width: 0; }
.templates .el-button { margin: 0; }
</style>
