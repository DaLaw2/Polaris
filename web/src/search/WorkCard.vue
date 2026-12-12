<script setup>
import { VALUE_LABELS, tr, coverUrl, displaySeries, displayArtist, colorClass, ratingClass, topTags, formatDuration } from './labels'

defineProps({ r: Object, relevance: Boolean, links: Object })
const emit = defineEmits(['detail', 'read', 'find-similar', 'use-as-base', 'filter'])
</script>

<template>
  <a class="card"
     :href="links.workHref(r.work)" @click.prevent="emit('detail', r.work)">
    <div class="cover">
      <img :src="coverUrl(r.work)" loading="lazy" />
      <div class="hover">
        <a class="lead" :href="links.readHref(r.work)" @click.prevent.stop="emit('read', r.work)">觀看</a>
        <a :href="links.similarHref(r.work)" @click.prevent.stop="emit('find-similar', r.work)">類似</a>
        <button @click.prevent.stop="emit('use-as-base', r.work)">基準</button>
      </div>
      <span class="pages" v-if="r.work.has_video && r.work.duration_s">{{ formatDuration(r.work.duration_s) }}</span>
      <span class="pages" v-else-if="r.work.total_images">{{ r.work.total_images }}P</span>
      <span class="score" v-if="relevance && r.score">
        {{ (r.score * 100).toFixed(0) }}
      </span>
    </div>
    <div class="body">
      <div class="title" :title="r.work.title || r.work.folder_name">
        {{ r.work.title || r.work.folder_name }}
      </div>
      <div class="meta">
        <a v-if="r.work.artist" class="link"
           :href="links.filterHref('artist', r.work.artist)"
           @click.prevent.stop="emit('filter', 'artist', r.work.artist)">{{ displayArtist(r.work) }}</a>
        <a v-if="r.work.series" class="link dim"
           :href="links.filterHref('series', r.work.series)"
           @click.prevent.stop="emit('filter', 'series', r.work.series)">{{ displaySeries(r.work) }}</a>
      </div>
      <div class="badges">
        <span v-if="r.work.color_mode"
              :class="['badge', colorClass(r.work.color_mode)]">
          {{ VALUE_LABELS[r.work.color_mode] || r.work.color_mode }}
        </span>
        <span v-if="r.work.rating"
              :class="['badge', ratingClass(r.work.rating)]">
          {{ VALUE_LABELS[r.work.rating] || r.work.rating }}
        </span>
        <span class="badge badge-lang" v-if="r.work.language">{{ r.work.language }}</span>
      </div>
      <div class="tags">
        <span v-for="tag in topTags(r.work.general_tags)" :key="tag" class="tag"
              :title="tag">{{ tr(tag) }}</span>
      </div>
    </div>
  </a>
</template>
