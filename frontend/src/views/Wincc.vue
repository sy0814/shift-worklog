<script setup>
// WinCC 监控：嵌入纯 HTML 页面 public/wincc-app/（也能单独全屏打开），数据走 /api/wincc。
// 切厂重建 iframe，未完成的请求、撤销和重做都留在原来的窗口。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElAlert, ElOption, ElSelect } from 'element-plus'
import api from '../api'
import { translateError } from '../apiErrors'
import { localName } from '../i18n'
import { menuName } from '../branding'
import { confirmBox } from '../confirm'
import { useAuth } from '../stores/auth'

const { t, locale } = useI18n()
const emit = defineEmits(['plant'])
const route = useRoute()
const router = useRouter()
const auth = useAuth()
const frame = ref(null)
const app = () => frame.value?.contentWindow?.winccApp
const choices = computed(() => auth.plants.filter((p) =>
  (auth.multiPlant || p.code === 'concentrator' || p.code === auth.user?.home_plant)
  && (auth.opsOnly || auth.plantOk('wincc.view', p.code) || auth.plantOk('wincc.edit', p.code))))
const selected = ref(Number(route.query.plant_id) || (choices.value.length === 1 ? choices.value[0].id : auth.currentPlant?.id))
const plant = computed(() => choices.value.find((p) => p.id === selected.value))
watch(() => plant.value?.code, (code) => emit('plant', code), { immediate: true })
const lang = locale.value // 之后换语言直接调里面的函数，不重新加载
const src = computed(() => plant.value && `/wincc-app/index.html?lang=${lang}&plant_id=${plant.value.id}`)

// 占满顶栏（手机还有底部标签栏）以外的空间
const box = ref(null)
const height = ref(400)
function fit() {
  if (!box.value) return
  const top = box.value.getBoundingClientRect().top + window.scrollY
  height.value = Math.max(320, window.innerHeight - top - parseFloat(getComputedStyle(box.value.parentElement).paddingBottom || 0))
}
const watcher = new ResizeObserver(fit)

// 里面点了全屏：铺满整个窗口（安卓 App、iPhone 没有真全屏也能用），手机竖着拿时把画面转 90° 当横屏看
const full = ref(false)
const turn = ref(false)
const MARK = `${Date.now()}-${Math.random()}` // 历史里只认这一次打开时压的，以前留下的不动
let back = false // 从列表的「用在哪」跳到了画面，可以返回列表
let popping = null // 正在退一条多余的历史，等 popstate（连着调两次 history.back() 可能只退一条）
const push = (key) => history.pushState({ ...history.state, [key]: MARK }, '')
const at = (key) => history.state?.[key] === MARK
function setFull(on, wide) {
  // 压一条历史：手机按返回先退出全屏，不离开监控页
  if (on && !full.value) push('winccFull')
  full.value = on
  turn.value = on && !!wide
  trim()
}
function setBack(on) {
  // 也压一条：按返回先回到列表原来的位置
  if (on && !back) push('winccBack')
  back = on
  trim()
}
/** 全屏、返回列表已经用不上了，把压的历史一条条退掉 */
function trim() {
  if (popping || !((at('winccFull') && !full.value) || (at('winccBack') && !back))) return
  popping = {}
  popping.done = new Promise((ok) => { popping.ok = ok })
  history.back()
}
function onPop() {
  const own = popping
  popping = null
  // 退掉的是上面弹窗那条历史时，当前这条还带着标记：不动
  if (full.value && !at('winccFull')) {
    full.value = turn.value = false
    app()?.leaveFull()
  } else if (back && !at('winccBack')) {
    // 先补回去再问里面：可能只关一层弹窗，或者还要确认没保存的改动。真的回到列表了，里面会发 wincc-back，再退掉
    push('winccBack')
    app()?.goBack(true)
  }
  trim()
  own?.ok()
}

watch(locale, (l) => app()?.setLang(l))

let asked = false
async function mayLeave() {
  if (asked || !auth.user || !app()?.dirty()) return true
  try {
    await confirmBox(t('wincc.leave'), menuName('wincc'), {
      type: 'warning', confirmButtonText: t('topo.leaveOk'), cancelButtonText: t('topo.stay'), lockScroll: false,
    })
    return true
  } catch {
    return false
  }
}
onBeforeRouteLeave(mayLeave)
async function switchPlant(id) {
  if (id === selected.value) return true
  if (!choices.value.some((p) => p.id === id) || !await mayLeave()) return false
  selected.value = id
  return true
}
onBeforeRouteUpdate((to) => switchPlant(Number(to.query.plant_id) || selected.value))
async function selectPlant(id) {
  if (id === selected.value || !await mayLeave()) return
  // 换厂会改当前这条历史的网址：先把「返回列表」压的那条退掉，不然按返回会回到原来的厂。
  // 确认框自己也压了一条，等它退完再动（backClose.js）
  for (let i = 0; i < 40 && back && history.state?.overlay; i++) await new Promise((ok) => setTimeout(ok, 50))
  if (back) setBack(false)
  while (popping) await popping.done
  asked = true // 上面问过了，路由守卫不再问
  try {
    if (route.name === 'wincc') await router.replace({ query: { plant_id: id } })
    else await switchPlant(id)
  } finally {
    asked = false
  }
}
// 在里面点、按键也算有人在用：共用手机的「30 分钟没操作自动退出」听的是外层窗口
function onLoad() {
  back = false // 换厂重新加载了
  app()?.setLang(locale.value)
  for (const ev of ['pointerdown', 'keydown']) frame.value.contentWindow.addEventListener(ev, () => window.dispatchEvent(new Event(ev)), { passive: true })
}
// 里面的请求遇到登录过期：让系统自己的请求再碰一次，走统一的「回到登录页」
function onMessage(e) {
  if (e.origin !== location.origin) return
  if (e.data?.type === 'topology-auth') api.get('/auth/me').catch(() => {})
  else if (e.data?.type === 'wincc-back' && e.source === frame.value?.contentWindow) setBack(!!e.data.on)
  else if (e.data?.type === 'wincc-full' && e.source === frame.value?.contentWindow) setFull(!!e.data.on, e.data.wide)
}
onMounted(() => {
  window.addEventListener('message', onMessage)
  window.addEventListener('resize', fit)
  window.addEventListener('popstate', onPop)
  // 在单位页面里是顶栏，在 MPP MES 页面里是总顶栏和车间栏
  for (const el of document.querySelectorAll('.topbar, .mica-header, .shop-strip')) watcher.observe(el)
  fit()
})
onBeforeUnmount(() => {
  window.removeEventListener('message', onMessage)
  window.removeEventListener('resize', fit)
  window.removeEventListener('popstate', onPop)
  watcher.disconnect()
})
</script>

<template>
  <div ref="box" class="wincc-page" :class="{ full, turn }" :style="full ? null : { height: height + 'px' }">
    <div v-if="!full && (auth.multiPlant || choices.length > 1)" class="scope">
      <span>{{ t('plant.of') }}</span>
      <el-select v-if="choices.length > 1" :model-value="plant?.id" :aria-label="t('plant.of')" @change="selectPlant">
        <el-option v-for="p in choices" :key="p.id" :value="p.id" :label="localName(p)" />
      </el-select>
      <strong v-else-if="plant">{{ localName(plant) }}</strong>
    </div>
    <el-alert v-if="selected && !plant" type="error" :closable="false" :title="translateError('permission denied', locale, t)" />
    <iframe v-if="src" :key="plant.id" ref="frame" :src="src" :title="menuName('wincc')" allow="fullscreen; clipboard-write" @load="onLoad" />
  </div>
</template>

<style scoped>
.wincc-page { display: flex; flex-direction: column; }
.scope { display: flex; align-items: center; gap: 10px; padding: 6px 12px; font-size: 14px; }
.scope .el-select { flex: 1; min-width: 0; max-width: 300px; }
.wincc-page iframe { flex: 1; min-height: 0; width: 100%; border: 0; background: var(--page-bg); }
.wincc-page.full { position: fixed; inset: 0; z-index: 1999; background: var(--page-bg); box-sizing: border-box;
  padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left); /* 让开手机状态栏 */ }
/* 手机竖着、锁不了横屏时：整个画面转 90°（里面的点按、拖动由浏览器换算好） */
@media (orientation: portrait) and (pointer: coarse) and (max-width: 600px) {
  .wincc-page.full.turn iframe { position: absolute; transform-origin: 0 0; transform: rotate(90deg);
    top: env(safe-area-inset-top); left: calc(100% - env(safe-area-inset-right));
    width: calc(100vh - env(safe-area-inset-top) - env(safe-area-inset-bottom)); width: calc(100dvh - env(safe-area-inset-top) - env(safe-area-inset-bottom));
    height: calc(100vw - env(safe-area-inset-left) - env(safe-area-inset-right)); }
}
</style>

<style>
/* 全屏时外层页面不留滚动条的位置（否则右边一条黑边） */
html:has(.wincc-page.full) { overflow: hidden; scrollbar-gutter: auto; }
</style>
