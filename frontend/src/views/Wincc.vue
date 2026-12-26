<script setup>
// WinCC 监控：嵌入纯 HTML 页面 public/wincc-app/（也能单独全屏打开），数据走 /api/wincc。
// 这一层只管：跟着系统切语言、离开前问一下没保存的画面、登录过期。
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { useI18n } from 'vue-i18n'
import api from '../api'
import { menuName } from '../branding'
import { confirmBox } from '../confirm'
import { useAuth } from '../stores/auth'

const { t, locale } = useI18n()
const auth = useAuth()
const frame = ref(null)
const app = () => frame.value?.contentWindow?.winccApp
const src = `/wincc-app/index.html?${new URLSearchParams({ lang: locale.value })}` // 之后换语言直接调里面的函数，不重新加载

// 占满顶栏（手机还有底部标签栏）以外的空间
const box = ref(null)
const height = ref(400)
function fit() {
  if (!box.value) return
  const top = box.value.getBoundingClientRect().top + window.scrollY
  height.value = Math.max(320, window.innerHeight - top - parseFloat(getComputedStyle(box.value.parentElement).paddingBottom || 0))
}
const watcher = new ResizeObserver(fit)

watch(locale, (l) => app()?.setLang(l))

onBeforeRouteLeave(async () => {
  if (!auth.user || !app()?.dirty()) return true
  try {
    await confirmBox(t('wincc.leave'), menuName('wincc'), {
      type: 'warning', confirmButtonText: t('topo.leaveOk'), cancelButtonText: t('topo.stay'), lockScroll: false,
    })
    return true
  } catch {
    return false
  }
})
// 在里面点、按键也算有人在用：共用手机的「30 分钟没操作自动退出」听的是外层窗口
function onLoad() {
  app()?.setLang(locale.value)
  for (const ev of ['pointerdown', 'keydown']) frame.value.contentWindow.addEventListener(ev, () => window.dispatchEvent(new Event(ev)), { passive: true })
}
// 里面的请求遇到登录过期：让系统自己的请求再碰一次，走统一的「回到登录页」
function onMessage(e) {
  if (e.origin === location.origin && e.data?.type === 'topology-auth') api.get('/auth/me').catch(() => {})
}
onMounted(() => {
  window.addEventListener('message', onMessage)
  window.addEventListener('resize', fit)
  watcher.observe(document.querySelector('.topbar'))
  fit()
})
onBeforeUnmount(() => {
  window.removeEventListener('message', onMessage)
  window.removeEventListener('resize', fit)
  watcher.disconnect()
})
</script>

<template>
  <div ref="box" class="wincc-page" :style="{ height: height + 'px' }">
    <iframe ref="frame" :src="src" :title="menuName('wincc')" allow="fullscreen; clipboard-write" @load="onLoad" />
  </div>
</template>

<style scoped>
.wincc-page iframe { display: block; width: 100%; height: 100%; border: 0; background: #f3f5f7; }
</style>
