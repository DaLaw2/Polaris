<script setup>
import { ref, computed, onMounted } from 'vue'

const props = defineProps({ current: String, profileHref: Function })
const emit = defineEmits(['select'])

const profiles = ref([])
const fallback = ref(null)
onMounted(async () => {
  try {
    const [p, c] = await Promise.all([fetch('/api/model-profiles'), fetch('/api/collections')])
    profiles.value = (await p.json()).profiles.filter(x => x.collections.length)
    const first = (await c.json()).filter(x => x.searchable).sort((a, b) => a.ordinal - b.ordinal)[0]
    fallback.value = first?.profile_id ?? null
  } catch {}
})

const selected = computed(() => props.current ? Number(props.current) : fallback.value)
</script>

<template>
  <nav class="sidenav">
    <h2>Polaris</h2>
    <div class="nav-section">Profile</div>
    <a v-for="p in profiles" :key="p.id" :href="profileHref(p.id)"
       :class="['nav-item', { active: p.id === selected }]"
       @click.prevent="emit('select', p.id)">
      <span class="nav-dot"></span>
      {{ p.name }}
    </a>
    <div class="nav-section nav-bottom">系統</div>
    <RouterLink to="/admin" class="nav-item">管理</RouterLink>
  </nav>
</template>
