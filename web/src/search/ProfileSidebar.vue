<script setup>
import { ref, onMounted } from 'vue'

const profiles = ref([])
onMounted(async () => {
  try { profiles.value = await (await fetch('/api/model-profiles')).json() } catch {}
})
</script>

<template>
  <nav class="sidenav">
    <h2>Polaris</h2>
    <div class="nav-section">Profile</div>
    <button v-for="p in profiles" :key="p.id"
            :class="['nav-item', { active: p.active }]">
      <span class="nav-dot"></span>
      {{ p.name }}
    </button>
    <div class="nav-section nav-bottom">系統</div>
    <RouterLink to="/" class="nav-item">管理</RouterLink>
  </nav>
</template>
