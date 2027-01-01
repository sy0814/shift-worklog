<script setup>
// 「管理 → 账号与权限」（系统管理员）：账号 / 角色权限两个标签（router.js 的子页面）
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import PageTabs from '../components/PageTabs.vue'
import { useAuth } from '../stores/auth'

const { t } = useI18n()
const auth = useAuth()
const route = useRoute()
const tabs = computed(() => [{ name: 'users', label: t('nav.users') }, { name: 'roles', label: t('rp.title') }])
</script>

<template>
  <div class="accounts-wrap">
    <div v-if="auth.isCompanyAdmin" class="tabs-pad"><PageTabs :items="tabs" :current="route.meta.tab" :label="t('people.accounts')" /></div>
    <router-view />
  </div>
</template>

<style scoped>
.tabs-pad { padding: 4px 16px 0; }
</style>
