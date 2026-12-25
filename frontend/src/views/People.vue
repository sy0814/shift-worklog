<script setup>
// 「人员与排班」：出勤 / 排班 / 员工名册三个标签（router.js 的子页面）。只是把入口放到一起，权限、数据都没有合并。
import { computed, provide, reactive } from 'vue'
import { useRoute } from 'vue-router'
import PageTabs from '../components/PageTabs.vue'
import { menuName } from '../branding'
import { peopleTabs } from '../people'
import { useAuth } from '../stores/auth'

const auth = useAuth()
const route = useRoute()
// 换标签再回来时还是刚才的月份和班组（换车间时整页重建，自然清空）
provide('peopleState', reactive({ month: null, team: null, calMonth: null }))
const tabs = computed(() => peopleTabs(auth, route.meta.tab))
</script>

<template>
  <div class="people-wrap">
    <div class="tabs-pad"><PageTabs :items="tabs" :current="route.meta.tab" :label="menuName('people')" /></div>
    <router-view />
  </div>
</template>

<style scoped>
.tabs-pad { padding: 4px 16px 0; }
</style>
