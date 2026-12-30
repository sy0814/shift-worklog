<script setup>
// 顶栏上的日间 / 黑暗 / 跟随系统。没开放的账号不显示（theme.js）
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElDropdown, ElDropdownItem, ElDropdownMenu, ElIcon } from 'element-plus'
import { Monitor, Moon, Sunny } from '@element-plus/icons-vue'
import { THEMES, setTheme, theme } from '../theme'

const { t } = useI18n()
const ICONS = { day: Sunny, dark: Moon, auto: Monitor }
const label = computed(() => `${t('theme.title')}: ${t('theme.' + theme.mode)}`)
</script>

<template>
  <el-dropdown v-if="theme.allowed" trigger="click" @command="setTheme">
    <button type="button" class="theme-btn" :title="label" :aria-label="label"><el-icon :size="22"><component :is="ICONS[theme.mode]" /></el-icon></button>
    <template #dropdown>
      <el-dropdown-menu>
        <el-dropdown-item v-for="m in THEMES" :key="m" :command="m" :icon="ICONS[m]" :class="{ on: m === theme.mode }">{{ t('theme.' + m) }}</el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<style scoped>
.theme-btn { background: none; border: 0; color: var(--bar-text); padding: 4px; display: flex; cursor: pointer; }
.theme-btn:focus-visible { outline: 2px solid var(--bar-text); outline-offset: -2px; }
</style>
