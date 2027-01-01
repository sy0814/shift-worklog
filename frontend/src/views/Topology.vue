<script setup>
// 两张拓扑图共用选厂和离开确认。每换一个厂就重建 iframe，撤销、重做和未完成的请求留在原窗口。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElAlert, ElOption, ElSelect } from 'element-plus'
import api from '../api'
import { menuName } from '../branding'
import { useAuth } from '../stores/auth'
import { confirmBox } from '../confirm'
import { localName } from '../i18n'
import { translateError } from '../apiErrors'

const props = defineProps({ camera: Boolean })
const module = props.camera ? 'camera' : 'topology'
const title = computed(() => menuName(props.camera ? 'camera_topology' : 'topology'))
const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuth()
const frame = ref(null)
const app = () => frame.value?.contentWindow?.TOPOLOGY
const choices = computed(() => {
  const all = ['view', 'edit'].some((k) => auth.scope(`${module}.${k}`) === 'all')
  const home = auth.plants.find((p) => p.code === auth.user?.home_plant)
  if (!all) return home ? [home] : []
  // 直属人员所属的厂可能还没有在用的单位，不能把他们带到另一个厂的图。
  if (auth.multiPlant) return auth.plants
  return home && !auth.activePlants.includes(home) ? [home, ...auth.activePlants] : auth.activePlants
})
const selected = ref(Number(route.query.plant_id) || (choices.value.length === 1 ? choices.value[0].id : auth.currentPlant?.id))
const plant = computed(() => choices.value.find((p) => p.id === selected.value))
const src = ref('')
function openPlant(p, device = '') {
  if (!p) { src.value = ''; return }
  const q = new URLSearchParams({ lang: locale.value, plant_id: p.id })
  if (auth.allowedDept(auth.dept) && p.id === auth.currentPlant?.id && auth.dept) q.set('department', auth.dept)
  if (!props.camera && device) q.set('device', device)
  src.value = `/${module}-app/index.html?${q}`
}
openPlant(plant.value, route.query.device)

// 占满顶栏（手机还有底部标签栏）以外的空间；顶栏折行、出现离线提示时跟着变
const box = ref(null)
const height = ref(400)
function fit() {
  if (!box.value) return
  const top = box.value.getBoundingClientRect().top + window.scrollY
  height.value = Math.max(320, window.innerHeight - top - parseFloat(getComputedStyle(box.value.parentElement).paddingBottom || 0)) // 手机：main 给底部标签栏留的位置
}
const watcher = new ResizeObserver(fit)

watch(locale, (l) => app()?.setLang(l))
async function mayLeave() {
  if (!auth.user || !app()?.dirty() || (props.camera && await app().flush())) return true
  app()?.keepDraft?.()
  try {
    await confirmBox(t(props.camera ? 'topo.leaveCamera' : 'topo.leave'), title.value, {
      type: 'warning', confirmButtonText: t('topo.leaveOk'), cancelButtonText: t('topo.stay'), lockScroll: false,
    })
    return true
  } catch {
    return false
  }
}
async function switchPlant(id, device) {
  if (id === plant.value?.id) {
    if (device) app()?.open?.(String(device))
    return true
  }
  if (!choices.value.some((p) => p.id === id) || !await mayLeave()) return false
  selected.value = id
  openPlant(plant.value, device)
  return true
}
onBeforeRouteLeave(mayLeave)
onBeforeRouteUpdate((to) => switchPlant(Number(to.query.plant_id) || plant.value?.id, to.query.device))
// 问答链接只定位这一次。顶栏换单位重建页面时要跟着新单位，不能再用旧链接里的厂。
function clearLink() {
  if (route.name !== (props.camera ? 'camera-topology' : 'topology')) return
  const { plant_id, device, ...query } = route.query
  if (plant_id || device) router.replace({ query })
}
watch(() => route.query, clearLink)
// 里面的请求遇到登录过期：让系统自己的请求再碰一次，走统一的「回到登录页」
function onMessage(e) {
  if (e.origin === location.origin && e.data?.type === 'topology-auth') api.get('/auth/me').catch(() => {})
}
onMounted(() => {
  clearLink()
  window.addEventListener('message', onMessage)
  window.addEventListener('resize', fit)
  watcher.observe(document.querySelector('.topbar'))
  fit()
})
onBeforeUnmount(() => {
  app()?.keepDraft?.() // 切换车间会直接重建页面，不经过上面的询问
  window.removeEventListener('message', onMessage)
  window.removeEventListener('resize', fit)
  watcher.disconnect()
})
</script>

<template>
  <div ref="box" class="topology-page" :style="{ height: height + 'px' }">
    <div v-if="auth.multiPlant || choices.length > 1" class="scope">
      <span>{{ t('plant.of') }}</span>
      <el-select v-if="choices.length > 1" :model-value="plant?.id" :aria-label="t('plant.of')" @change="switchPlant">
        <el-option v-for="p in choices" :key="p.id" :value="p.id" :label="localName(p)" />
      </el-select>
      <strong v-else-if="plant">{{ localName(plant) }}</strong>
    </div>
    <el-alert v-if="selected && !plant" type="error" :closable="false" :title="translateError('permission denied', locale, t)" />
    <iframe v-if="src" :key="plant?.id" ref="frame" :src="src" :title="title" allow="fullscreen" @load="app()?.setLang(locale)" />
  </div>
</template>

<style scoped>
.topology-page { display: flex; flex-direction: column; }
.scope { display: flex; align-items: center; gap: 10px; padding: 6px 12px; font-size: 14px; }
.scope .el-select { flex: 1; min-width: 0; max-width: 300px; }
.topology-page iframe { flex: 1; min-height: 0; width: 100%; border: 0; background: var(--page-bg); }
</style>
