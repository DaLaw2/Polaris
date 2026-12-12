<script setup>
import { computed } from 'vue'

const props = defineProps({ page: Number, totalPages: Number })
const emit = defineEmits(['go'])

const pageWindow = computed(() => {
  const n = props.totalPages, c = props.page
  if (n <= 9) return [...Array(n).keys()]
  const out = new Set([0, n - 1])
  for (let i = c - 2; i <= c + 2; i++) if (i >= 0 && i < n) out.add(i)
  const sorted = [...out].sort((a, b) => a - b)
  const withGaps = []
  for (let i = 0; i < sorted.length; i++) {
    if (i && sorted[i] - sorted[i - 1] > 1) withGaps.push('…')
    withGaps.push(sorted[i])
  }
  return withGaps
})
</script>

<template>
  <nav class="pager" v-if="totalPages > 1">
    <button :disabled="page === 0" @click="emit('go', page - 1)">‹</button>
    <template v-for="(p, i) in pageWindow" :key="i">
      <span v-if="p === '…'" class="gap">…</span>
      <button v-else :class="{ on: p === page }" @click="emit('go', p)">{{ p + 1 }}</button>
    </template>
    <button :disabled="page >= totalPages - 1" @click="emit('go', page + 1)">›</button>
  </nav>
</template>
