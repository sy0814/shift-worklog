<script setup>
// 总览、各厂看板、MPP MES 共用的顶栏：总览 / 采矿厂 / 选矿厂 / 市场处固定在最上面。
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElButton } from 'element-plus'
import { appTitle } from '../branding'
import { localName } from '../i18n'
import { useLogout } from '../logout'
import { fixedName, navRow } from '../navRow'
import { useAuth } from '../stores/auth'
import LangSwitch from './LangSwitch.vue'
import ThemeSwitch from './ThemeSwitch.vue'

const { t, locale } = useI18n()
const auth = useAuth()
const route = useRoute()

const tabs = computed(() => navRow(
  auth.plants.map((p) => ({ key: p.code, label: localName(p), to: { name: 'plant', params: { plant: p.code } } })),
  ['overview', 'ask', 'admin'], auth.fixed,
).flatMap((x) => {
  if (!x.fixed) return [x]
  const show = x.key === 'overview' ? auth.can('overview.view') : !!auth.user && auth.isAdmin
  if (!show || auth.fixed[x.key]?.hidden) return []
  const name = { overview: 'overview', ask: 'company-ask', admin: 'org' }[x.key]
  return [{ ...x, label: fixedName(auth.fixed, x.key, locale.value), to: { name } }]
}))
const current = computed(() => {
  if (route.meta.system) return 'admin'
  if (route.name === 'overview') return 'overview'
  if (route.name === 'company-ask') return 'ask'
  if (route.name === 'plant') return route.params.plant
  return 'concentrator' // /portal、MPP MES
})

const logout = useLogout()
onMounted(() => { auth.loadNav() })
</script>

<template>
  <header class="mica-header">
    <span class="name">{{ appTitle(locale) }}</span>
    <nav>
      <router-link v-for="x in tabs" :key="x.key" :to="x.to" :class="['nav-link', { on: x.key === current }]">{{ x.label || t('plant.' + x.key) }}</router-link>
    </nav>
    <span class="right">
      <ThemeSwitch />
      <LangSwitch />
      <template v-if="auth.user">
        <span class="user">{{ $pn(auth.user.display_name) }}</span>
        <el-button size="small" @click="logout">{{ t('plant.logout') }}</el-button>
      </template>
    </span>
  </header>
</template>

<style scoped>
/* 尺寸和单位页面的顶栏（Layout.vue）一样，两边来回切换时不变大变小 */
.mica-header {
  display: flex; flex-wrap: wrap; align-items: center; gap: 4px 16px; background: var(--bar-bg); color: var(--bar-text);
  min-height: var(--bar-height); box-sizing: border-box; padding: 8px 16px; padding-top: calc(8px + env(safe-area-inset-top));
  position: sticky; top: 0; z-index: 20;
}
.name { font-size: 16px; font-weight: 600; }
nav { display: flex; flex-wrap: wrap; gap: 4px; }
.nav-link { color: var(--bar-link); text-decoration: none; padding: 6px 10px; border-radius: var(--radius); font-size: 14px; }
.nav-link.on { background: var(--bar-on); color: var(--bar-text); }
.right { display: flex; align-items: center; gap: 12px; margin-left: auto; }
.user { font-size: 14px; }
.right > .el-button { --el-button-bg-color: transparent; --el-button-text-color: var(--bar-text); --el-button-border-color: var(--bar-muted);
  --el-button-hover-bg-color: var(--bar-on); --el-button-hover-text-color: var(--bar-text); --el-button-hover-border-color: var(--bar-muted); }
/* 手机：名称和语言一行，标签另起一行，放不下就换行（不横着滑，免得有的标签看不见） */
@media (max-width: 767px) {
  .mica-header { position: static; }
  .mica-header { gap: 4px 8px; }
  .right { gap: 8px; }
  nav { order: 3; width: 100%; }
  .nav-link { white-space: nowrap; }
  .user { display: none; }
}
</style>
