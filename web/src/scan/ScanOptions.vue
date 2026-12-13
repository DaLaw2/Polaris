<script setup>
import Switch from '../admin/Switch.vue'

defineProps({ open: { type: Boolean, default: false } })
const force = defineModel('force', { type: Boolean, default: false })
</script>

<template>
  <details class="sopt" :open="open">
    <summary>進階</summary>
    <div class="sopt-b">
      <label title="所有模型重新抽樣與評分，包括已有分數的作品">
        <span>強制重新掃描</span>
        <Switch v-model="force" />
      </label>
    </div>
  </details>
</template>

<style>
.admin .sopt { padding: 8px 16px; border-top: 1px solid var(--border-soft); font-size: var(--fs-sm); }
.admin .sopt summary { cursor: pointer; color: var(--text2); width: max-content; }
.admin .sopt summary:hover { color: var(--text); }
.admin .sopt-b { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-5); padding-top: var(--s-2); }
.admin .sopt label { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--text2); }
</style>
