<script setup>
// 页面顶部的标签：每个标签是一个链接（子地址），所以离开前的拦截、后退、刷新都和普通页面一样。
// 高度固定，选中只变颜色和下划线，不改变宽度；手机上放不下时左右滑。
defineProps({ items: { type: Array, required: true }, current: { type: String, default: '' }, label: { type: String, default: '' } })
</script>

<template>
  <nav class="page-tabs" :aria-label="label">
    <router-link v-for="x in items" :key="x.name" :to="{ name: x.name }" :class="['page-tab', { on: x.name === current }]"
                 :aria-current="x.name === current ? 'page' : undefined">{{ x.label }}</router-link>
  </nav>
</template>

<style scoped>
.page-tabs { display: flex; gap: 28px; height: 44px; max-width: 1168px; margin: 0 auto; box-sizing: border-box;
  overflow-x: auto; overflow-y: hidden; scrollbar-width: none; box-shadow: inset 0 -1px 0 var(--el-border-color-light); }
.page-tabs::-webkit-scrollbar { display: none; }
.page-tab { flex: none; display: flex; align-items: center; height: 44px; box-sizing: border-box; border-bottom: 2px solid transparent;
  color: var(--el-text-color-primary); font-size: 14px; text-decoration: none; white-space: nowrap; }
.page-tab:hover, .page-tab.on { color: var(--el-color-primary); }
.page-tab.on { border-bottom-color: var(--el-color-primary); }
.page-tab:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
@media (max-width: 767px) { .page-tabs { gap: 22px; } }
</style>
