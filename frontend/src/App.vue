<script setup>
import { computed, watch, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { elementLocales } from './i18n'
import { appTitle, loadBranding, windowTitle } from './branding'
import { ElConfigProvider } from 'element-plus'
import { useAuth } from './stores/auth'
import { allowTheme } from './theme'

const { locale } = useI18n()
const elLocale = computed(() => elementLocales[locale.value])
loadBranding()
// 黑暗模式先只给系统管理员试用。登录页一律日间（退出、登录过期、断网没恢复成功都会到这里）；
// 刷新时账号还没读到（有 token、没有 user）先不动，免得闪一下
const auth = useAuth()
const route = useRoute()
watch(() => [auth.user, route.name], ([user, name]) => {
  if (name === 'login' || !localStorage.getItem('token')) allowTheme(false)
  else if (user) allowTheme(auth.isAdmin)
}, { immediate: true })
watchEffect(() => {
  document.title = windowTitle(locale.value) // 浏览器标签页 / 桌面应用窗口上的名称
  // 苹果「添加到主屏幕」时用的名称
  document.querySelector('meta[name="apple-mobile-web-app-title"]')?.setAttribute('content', appTitle(locale.value))
})
</script>

<template>
  <el-config-provider :locale="elLocale">
    <router-view />
  </el-config-provider>
</template>
