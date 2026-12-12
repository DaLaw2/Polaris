<script setup>
import { ref, nextTick } from 'vue'
import { rank } from './autocomplete'

const props = defineProps({ vocabulary: Array, loading: Boolean })
const emit = defineEmits(['add'])

const term = ref('')
const showAC = ref(false)
const acResults = ref([])
const acIndex = ref(-1)
const searchInputRef = ref(null)

defineExpose({ close: () => { showAC.value = false } })

function onInput() {
  const raw = term.value.trim().replace(/^-/, '').toLowerCase()
  if (raw.length < 2) { showAC.value = false; return }
  const scored = []
  for (const item of props.vocabulary) {
    const clean = item.tag.replace(/_/g, ' ')
    const tier = rank(raw, item.tag, clean, item.zh)
    if (tier === null) continue
    scored.push({ tier, item, clean })
  }
  scored.sort((a, b) => a.tier - b.tier || b.item.works - a.item.works)
  const seen = new Set()
  const out = []
  for (const { tier, item, clean } of scored) {
    const key = item.key || item.tag
    if (seen.has(key)) continue
    seen.add(key)
    out.push({ en: item.tag, zh: item.zh, clean, guess: tier === 8,
               works: item.works, category: item.category })
    if (out.length >= 12) break
  }
  acResults.value = out
  acIndex.value = -1
  showAC.value = acResults.value.length > 0
}

function commitTerm(value) {
  const raw = (value ?? term.value).trim()
  if (!raw) return
  const negate = raw.startsWith('-')
  const tag = negate ? raw.slice(1) : raw
  if (!tag) return
  term.value = ''
  showAC.value = false
  emit('add', tag, negate)
  nextTick(() => searchInputRef.value?.focus())
}

function onKeydown(e) {
  if (e.key === 'Escape') { showAC.value = false; return }
  if (!showAC.value) return
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    acIndex.value = Math.min(acIndex.value + 1, acResults.value.length - 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    acIndex.value = Math.max(acIndex.value - 1, -1)
  } else if (e.key === 'Tab') {
    e.preventDefault()
    if (acIndex.value >= 0) term.value = acResults.value[acIndex.value].en
  }
}

function onEnter(e) {
  const negate = term.value.trim().startsWith('-')
  if (showAC.value && acIndex.value >= 0) {
    e.preventDefault()
    commitTerm((negate ? '-' : '') + acResults.value[acIndex.value].en)
    return
  }
  commitTerm()
}
</script>

<template>
  <div class="searchbox" @click.stop>
    <input
      ref="searchInputRef"
      v-model="term"
      type="text"
      placeholder="加入標籤篩選…（打 -tag 排除，Enter 送出）"
      @input="onInput"
      @keydown="onKeydown"
      @keydown.enter="onEnter"
      @focus="onInput"
    />
    <button class="go" @click="commitTerm()" :disabled="loading">
      {{ loading ? '…' : '加入' }}
    </button>
    <div class="ac" v-if="showAC">
      <div
        v-for="(item, i) in acResults"
        :key="item.en"
        :class="['ac-row', { on: i === acIndex }]"
        @click="commitTerm((term.trim().startsWith('-') ? '-' : '') + item.en)"
        @mouseenter="acIndex = i"
      >
        <span class="ac-zh">{{ item.zh || item.clean }}</span>
        <span class="ac-en">{{ item.clean }}</span>
        <span class="ac-cat" v-if="item.guess">相近</span>
        <span class="ac-cat" v-if="item.category !== 'general'">
          {{ item.category === 'character' ? '角色' : item.category }}
        </span>
        <span class="ac-n">{{ item.works }}</span>
      </div>
    </div>
  </div>
</template>
