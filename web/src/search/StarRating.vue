<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  modelValue: { type: Number, default: null },
  readonly: { type: Boolean, default: false },
  size: { type: String, default: '1rem' },
})
const emit = defineEmits(['update:modelValue'])

const hover = ref(null)
const display = computed(() => hover.value ?? props.modelValue ?? 0)

function onMove(star, e) {
  if (props.readonly) return
  const rect = e.currentTarget.getBoundingClientRect()
  hover.value = star - ((e.clientX - rect.left) < rect.width / 2 ? 0.5 : 0)
}

function onClick() {
  if (props.readonly) return
  emit('update:modelValue', hover.value === props.modelValue ? null : hover.value)
}

function starFill(i) {
  const v = display.value
  if (v >= i) return 'full'
  if (v >= i - 0.5) return 'half'
  return 'none'
}
</script>

<template>
  <span class="star-rating" :class="{ interactive: !readonly }"
        @mouseleave="hover = null" @click="onClick">
    <svg v-for="i in 5" :key="i" :width="size" :height="size" viewBox="0 0 24 24"
         @mousemove="onMove(i, $event)">
      <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z"
            fill="var(--text2)" opacity="0.3" />
      <path v-if="starFill(i) !== 'none'"
            d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z"
            fill="var(--accent)"
            :style="starFill(i) === 'half' ? 'clip-path: inset(0 50% 0 0)' : ''" />
    </svg>
  </span>
</template>

<style>
.star-rating { display: inline-flex; align-items: center; gap: 1px; vertical-align: middle; }
.star-rating.interactive { cursor: pointer; }
.star-rating svg { display: block; }
</style>
