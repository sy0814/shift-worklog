<script setup>
// 「键盘操作」说明（顶栏「意见反馈」旁边的键盘图标，只在电脑上）。规则在 keyboard.js，这里只是列出来
import { ElDialog } from 'element-plus'
import { useI18n } from 'vue-i18n'

const visible = defineModel({ type: Boolean, default: false })
const { t } = useI18n()
const ROWS = [['↑ ↓ ← →', 'move'], ['Enter', 'enter'], ['Ctrl + Enter', 'save'], ['Esc', 'esc'], ['Tab', 'tab'], ['Space', 'space']]
</script>

<template>
  <el-dialog v-model="visible" :title="t('kb.title')" width="min(560px, 94vw)" append-to-body class="kb-help">
    <dl class="kb-list">
      <template v-for="[k, key] in ROWS" :key="key"><dt><kbd>{{ k }}</kbd></dt><dd>{{ t('kb.' + key) }}</dd></template>
    </dl>
    <p class="kb-note">{{ t('kb.danger') }}</p>
  </el-dialog>
</template>

<style scoped>
.kb-list { display: grid; grid-template-columns: max-content 1fr; gap: 12px 16px; margin: 0; line-height: 1.6; }
.kb-list dd { margin: 0; }
kbd { display: inline-block; padding: 1px 8px; font: inherit; font-size: 14px; white-space: nowrap; background: var(--el-fill-color-light);
  border: 1px solid var(--el-border-color); border-radius: var(--radius); }
.kb-note { margin: 16px 0 0; color: var(--el-color-warning-dark-2); line-height: 1.6; }
</style>
