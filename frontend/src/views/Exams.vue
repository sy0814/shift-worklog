<script setup>
// 培训考核：我的考试（被安排考试的人）/ 考试管理（exam.assign / exam.grade）/ 题库（exam.manage）
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { ElTabPane, ElTabs } from 'element-plus'
import { useAuth } from '../stores/auth'
import ExamBank from '../components/ExamBank.vue'
import ExamMine from '../components/ExamMine.vue'
import ExamPapers from '../components/ExamPapers.vue'

const { t } = useI18n(), auth = useAuth(), route = useRoute(), router = useRouter()
const tabs = computed(() => [...(auth.can('exam.assign') || auth.can('exam.grade') ? ['papers'] : []), ...(auth.can('exam.manage') ? ['bank'] : []), ...(auth.isCompanyAdmin ? [] : ['mine'])])
const pick = (v) => (tabs.value.includes(v) ? v : tabs.value[0])
const tab = ref(pick(route.query.tab))
watch(() => route.query.tab, (v) => { tab.value = pick(v) })
watch(tab, (v) => router.replace({ query: { ...route.query, tab: v } }))
</script>

<template>
  <div class="page exam-page">
    <h1 class="page-title">{{ t('exam.title') }}</h1>
    <el-tabs v-if="tabs.length > 1" v-model="tab"><el-tab-pane v-for="k in tabs" :key="k" :name="k" :label="t('exam.' + k)" /></el-tabs>
    <exam-papers v-if="tab === 'papers'" />
    <exam-bank v-else-if="tab === 'bank'" />
    <exam-mine v-else />
  </div>
</template>
