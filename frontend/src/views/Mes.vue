<script setup>
// MPP MES：厂部导航跟着正在看的画面。班组菜单里也有（/mes，直接用 Wincc.vue）。
import { onMounted, ref } from 'vue'
import MicaHeader from '../components/MicaHeader.vue'
import ShopRow from '../components/ShopRow.vue'
import { useAuth } from '../stores/auth'
import Wincc from './Wincc.vue'

const auth = useAuth()
const plant = ref()
onMounted(() => { auth.loadTeams().catch(() => {}) })
</script>

<template>
  <div class="mes-page">
    <MicaHeader :plant="plant" />
    <ShopRow v-if="!auth.opsOnly" :plant="plant" active="mes" />
    <div class="body"><Wincc @plant="plant = $event" /></div>
  </div>
</template>

<style scoped>
.mes-page { background: var(--page-bg); }
.mes-page .body { padding: 8px 16px; }
</style>
