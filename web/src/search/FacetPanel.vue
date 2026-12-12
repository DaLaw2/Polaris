<script setup>
import { reactive } from 'vue'
import { SECTIONS, label } from './labels'

const props = defineProps({ facets: Object, f: Object, similar: Boolean, links: Object })
const emit = defineEmits(['toggle', 'exclude', 'set-text'])

const collapsed = reactive({
  artist: true, series: true,
  copyright: true, character: true, general: true,
})

function isFacetActive(key, value) {
  if (key === 'general') return props.f.tags.includes(value)
  const v = props.f[key]
  return Array.isArray(v) ? v.includes(value) : v === value
}

function facetList(key) {
  const rows = props.facets[key] || []
  return collapsed[key] ? rows.slice(0, 8) : rows.slice(0, 40)
}
</script>

<template>
  <aside class="facets">
    <div class="facet-note" v-if="similar">
      相似度搜尋依向量距離排序，沒有分面統計。
    </div>
    <template v-else>
      <section v-for="s in SECTIONS" :key="s.key" class="facet"
               v-show="s.kind === 'text' || (facets[s.key] || []).length">
        <h3>
          {{ s.label }}
          <button v-if="(facets[s.key] || []).length > 8"
                  class="more" @click="collapsed[s.key] = !collapsed[s.key]">
            {{ collapsed[s.key] ? '更多' : '收合' }}
          </button>
        </h3>

        <input v-if="s.kind === 'text'" class="facet-input"
               :placeholder="s.placeholder" :value="f[s.key]"
               @change="emit('set-text', s.key, $event.target.value)" />

        <ul class="facet-values">
          <li v-for="v in facetList(s.key)" :key="v.value"
              :class="{ on: isFacetActive(s.key, v.value) }">
            <a class="fv" :href="links.filterHref(s.key === 'general' ? 'q' : s.key, v.value)"
               @click.prevent="emit('toggle', s.key, v.value)"
               @contextmenu.prevent="s.tagLike && emit('exclude', s.key, v.value)"
               :title="v.value">
              <span class="fv-label">{{ label(s.key, v.value) }}</span>
              <span class="fv-count">{{ v.count }}</span>
            </a>
          </li>
        </ul>
      </section>
    </template>
  </aside>
</template>
