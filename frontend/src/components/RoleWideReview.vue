<script setup>
// 全公司权限清单（系统管理员）：哪些角色能管到所有厂，逐个确认「保留全公司」或「改成本厂」。
// 只列出来给人看，不自动缩小（docs/COMPANY_DESIGN.md 4.3）。
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElButton, ElDialog, ElMessage, ElTag } from 'element-plus'
import api from '../api'
import { confirmBox } from '../confirm'
import { fmtFull } from '../format'
import { localName } from '../i18n'
import { useAuth } from '../stores/auth'

const open = defineModel({ type: Boolean })
const emit = defineEmits(['changed'])
const { t } = useI18n()
const auth = useAuth()
const rows = ref([])
const busy = ref(null)
const pending = computed(() => rows.value.filter((r) => !r.reviewed).length)
const permName = (key) => t('rp.perms.' + key.replace('.', '_'))

// 读不到就清空并关掉：不能拿旧清单去确认，也不能显示成「没有」
async function load() {
  try {
    rows.value = (await api.get('/roles/wide-review', { silent: true })).data
    return true
  } catch {
    rows.value = []
    return false
  }
}
defineExpose({ load, pending })

async function run(r, fn) {
  if (busy.value) return
  busy.value = r.role_id
  try {
    await fn()
    ElMessage.success(t('common.saved'))
  } finally {
    busy.value = null
    if (!(await load())) { open.value = false; ElMessage.error(t('common.requestFailed')) }
  }
}
const keep = (r) => run(r, () => api.post(`/roles/${r.role_id}/wide-review`, { revision: r.revision }))
async function shrink(r) {
  const left = r.keys.filter((k) => !r.can_plant.includes(k))
  try {
    await confirmBox(t('rp.wide.shrinkConfirm', { n: localName(r), p: r.people })
      + (left.length ? ' ' + t('rp.wide.left', { k: left.map(permName).join('、') }) : ''), t('rp.wide.shrink'), { type: 'warning', danger: true })
  } catch { return }
  await run(r, async () => {
    await api.patch(`/roles/${r.role_id}`, { revision: r.revision, permissions: Object.fromEntries(r.can_plant.map((k) => [k, 'plant'])) })
    emit('changed')
  })
}
</script>

<template>
  <el-dialog v-model="open" data-enter="cancel" :title="t('rp.wide.title')" width="min(720px, 94vw)" append-to-body>
    <div class="role-wide-review">
      <p class="rw-hint">{{ t('rp.wide.hint') }}</p>
      <p v-if="!rows.length" class="rw-hint">{{ t('rp.wide.empty') }}</p>
      <section v-for="r in rows" :key="r.role_id" class="rw-item">
        <div class="rw-head">
          <b>{{ localName(r) }}</b>
          <span class="rw-meta">
            <template v-if="r.plant_id">{{ t('rp.plantRole', { p: localName(auth.plants.find(p => p.id === r.plant_id)) }) }} · </template>
            <template v-if="r.department_id">{{ localName(auth.deptById(r.department_id)) }} · </template>
            {{ t('rp.people', { n: r.people }) }}
          </span>
          <el-tag size="small" :type="r.reviewed ? 'success' : 'warning'">{{ t(r.reviewed ? 'rp.wide.done' : 'rp.wide.todo') }}</el-tag>
        </div>
        <div class="rw-keys"><el-tag v-for="k in r.keys" :key="k" size="small" type="info" effect="plain">{{ permName(k) }}</el-tag></div>
        <div class="rw-foot">
          <span class="rw-meta">{{ r.reviewed ? t('rp.wide.by', { n: r.reviewed_by || '-', t: fmtFull(r.reviewed_at) }) : '' }}</span>
          <el-button v-if="r.can_plant.length" size="small" :disabled="!!busy" @click="shrink(r)">{{ t('rp.wide.shrink') }}</el-button>
          <el-button size="small" type="primary" plain :disabled="r.reviewed || !!busy" @click="keep(r)">{{ t('rp.wide.keep') }}</el-button>
        </div>
      </section>
    </div>
    <template #footer><el-button @click="open = false">{{ t('common.close') }}</el-button></template>
  </el-dialog>
</template>

<style scoped>
.role-wide-review { max-height: 65vh; overflow: auto; }
.rw-hint { margin: 0 0 10px; color: var(--el-text-color-secondary); line-height: 1.6; }
.rw-item { padding: 12px 0; border-top: 1px solid var(--el-border-color-lighter); }
.rw-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.rw-meta { color: var(--el-text-color-secondary); font-size: 12px; }
.rw-keys { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.rw-keys :deep(.el-tag) { height: auto; white-space: normal; padding: 3px 8px; }
.rw-foot { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 8px; }
.rw-foot .rw-meta { flex: 1; min-width: 120px; }
.rw-foot .el-button + .el-button { margin-left: 0; }
</style>
