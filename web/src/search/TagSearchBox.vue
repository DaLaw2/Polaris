<script setup>
import { ref, computed, nextTick } from 'vue'
import { suggest, spaced, CATEGORY_LABEL } from './autocomplete'

const props = defineProps({ vocabulary: Array, loading: Boolean })
const emit = defineEmits(['pick'])

const term = ref('')
const showAC = ref(false)
const rows = ref([])
const acIndex = ref(0)
const searchInputRef = ref(null)
const listRef = ref(null)

const candidates = computed(() => rows.value.filter(r => r.category !== 'title'))
const nameRow = computed(() => rows.value.find(r => r.category === 'title'))

defineExpose({ close: () => { showAC.value = false } })

function onInput() {
  rows.value = suggest(props.vocabulary, term.value)
  acIndex.value = 0
  showAC.value = rows.value.length > 0
  nextTick(() => { if (listRef.value) listRef.value.scrollTop = 0 })
}

function commit() {
  const list = showAC.value ? rows.value : suggest(props.vocabulary, term.value)
  const row = list[showAC.value ? acIndex.value : 0]
  if (!row) return
  term.value = ''
  showAC.value = false
  emit('pick', row)
  nextTick(() => searchInputRef.value?.focus())
}

function pick(i) {
  acIndex.value = i
  commit()
}

function move(step) {
  acIndex.value = Math.max(0, Math.min(acIndex.value + step, rows.value.length - 1))
  nextTick(() => listRef.value?.querySelector('.ac-row.on')?.scrollIntoView({ block: 'nearest' }))
}

function onKeydown(e) {
  if (e.isComposing) return
  if (e.key === 'Enter') { e.preventDefault(); commit(); return }
  if (e.key === 'Escape') { showAC.value = false; return }
  if (!showAC.value) return
  if (e.key === 'ArrowDown') { e.preventDefault(); move(1) }
  else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1) }
  else if (e.key === 'Tab') {
    e.preventDefault()
    const row = rows.value[acIndex.value]
    term.value = (row.negate ? '-' : '') + (row.category === 'title' ? row.value : spaced(row.value))
    onInput()
  }
}

const main = row => row.zh || spaced(row.value)
const original = row => (row.zh && row.zh !== spaced(row.value) ? spaced(row.value) : '')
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
      @focus="onInput"
    />
    <button class="go" @click="commit" :disabled="loading">
      {{ loading ? '…' : '加入' }}
    </button>
    <div class="ac" v-if="showAC">
      <div class="ac-list" ref="listRef" v-if="candidates.length">
        <div
          v-for="(row, i) in candidates"
          :key="row.category + '\u0000' + row.value"
          :class="['ac-row', { on: i === acIndex }]"
          @click="pick(i)"
          @mouseenter="acIndex = i"
        >
          <span class="ac-label" :title="original(row) ? `${main(row)} ${original(row)}` : main(row)">
            <span class="ac-neg" v-if="row.negate">排除</span>{{ main(row) }}<span class="ac-en" v-if="original(row)">{{ original(row) }}</span>
          </span>
          <span class="ac-cat" v-if="row.guess">相近</span>
          <span :class="['ac-cat', 'ac-' + row.category]">{{ CATEGORY_LABEL[row.category] }}</span>
          <span class="ac-n">{{ row.works }}</span>
        </div>
      </div>
      <div
        v-if="nameRow"
        :class="['ac-row', 'ac-name', { on: acIndex === candidates.length, alone: !candidates.length }]"
        @click="pick(candidates.length)"
        @mouseenter="acIndex = candidates.length"
      >
        <span class="ac-label" :title="nameRow.value">
          <svg class="ac-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>
          </svg>以「<b>{{ nameRow.value }}</b>」搜尋名稱
        </span>
        <span class="ac-cat ac-title">名稱</span>
        <span class="ac-n"></span>
      </div>
    </div>
  </div>
</template>
