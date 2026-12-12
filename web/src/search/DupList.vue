<script setup>
import { VALUE_LABELS, VERDICT_LABEL, tr, coverUrl, displaySeries, displayArtist, colorClass, ratingClass, topTags, formatDuration, formatBytes } from './labels'

const props = defineProps({
  results: Array, view: String, similar: Boolean,
  batch: Boolean, picked: Set, discarding: String, pickedCount: Number, pickedBytes: Number,
})
const emit = defineEmits([
  'detail', 'read', 'find-similar', 'use-as-base', 'filter',
  'pick', 'remove', 'reveal', 'start-batch', 'remove-picked', 'end-batch',
])

const alive = r => (r.places || []).filter(p => p.exists).length

const removable = (r, p) => p.exists && (props.view !== 'check'
  || !p.copy || (r.verdict === 'near' && r.places[0].exists))

const pickedIn = r => (r.places || []).filter(p => props.picked.has(p.path)).length
const canPick = (r, p) => props.picked.has(p.path) || (removable(r, p) && (props.view === 'check'
  ? pickedIn(r) === 0
  : alive(r) - pickedIn(r) > 1))

function togglePick(r, p) {
  if (props.picked.has(p.path) || canPick(r, p)) emit('pick', p)
}
</script>

<template>
  <div class="batchbar">
    <button class="mini" v-if="!batch" @click="emit('start-batch')">批次選擇</button>
    <template v-else>
      <span>已選 {{ pickedCount }} 份（{{ formatBytes(pickedBytes) }}），每件至少保留一份</span>
      <button class="btn del" :disabled="!pickedCount || !!discarding"
              @click="emit('remove-picked')">
        {{ discarding ? `刪除中 ${discarding}` : '刪除' }}
      </button>
      <button class="btn" :disabled="!!discarding" @click="emit('end-batch')">取消</button>
    </template>
  </div>

  <div class="duprows">
    <article v-for="r in results" :key="r.work.folder_path" class="duprow">
      <div class="dupinfo" @click="view === 'check' ? emit('read', r.work) : emit('detail', r.work)">
        <div class="title" :title="r.work.title || r.work.folder_name">
          {{ r.work.title || r.work.folder_name }}
        </div>
        <div class="meta">
          <button v-if="r.work.artist" class="link"
                  @click.stop="emit('filter', 'artist', r.work.artist)">{{ displayArtist(r.work) }}</button>
          <button v-if="r.work.series" class="link dim"
                  @click.stop="emit('filter', 'series', r.work.series)">{{ displaySeries(r.work) }}</button>
        </div>
        <div class="badges">
          <span class="badge" v-if="r.verdict">
            {{ VERDICT_LABEL[r.verdict] }}<template v-if="r.score"> {{ (r.score * 100).toFixed(0) }}</template>
          </span>
          <span class="badge" v-if="similar && r.score">相似 {{ (r.score * 100).toFixed(0) }}</span>
          <span class="badge" v-if="r.work.has_video && r.work.duration_s">{{ formatDuration(r.work.duration_s) }}</span>
          <span class="badge" v-else-if="r.work.total_images">{{ r.work.total_images }}P</span>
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
        <div class="dupacts">
          <button class="mini" @click.stop="emit('read', r.work)">觀看</button>
          <button class="mini" @click.stop="emit('find-similar', r.work)">類似</button>
          <button class="mini" @click.stop="emit('use-as-base', r.work)">基準</button>
        </div>
      </div>

      <div class="dupplaces">
        <div v-for="p in r.places" :key="p.path"
             :class="['dupplace', { copy: p.copy, gone: !p.exists, picked: picked.has(p.path) }]">
          <div class="dupcover"
               @click="batch ? togglePick(r, p) : (p.exists && emit('read', { ...r.work, folder_path: p.path }))">
            <img v-if="p.exists" :src="coverUrl({ folder_path: p.path }, 360)" loading="lazy" alt="" />
            <span v-else>已不在磁碟上</span>
          </div>
          <div class="dupmeta">
            <label v-if="batch" class="duppick">
              <input type="checkbox" :checked="picked.has(p.path)"
                     :disabled="!canPick(r, p) || !!discarding" @change="togglePick(r, p)" />
              選取
            </label>
            <span :class="['duptag', p.copy ? 'copy' : 'main']">
              {{ view === 'check' ? (p.copy ? '庫裡已有' : '這一份') : p.score != null ? '相似作品' : (p.copy ? '複本' : '主要') }}
            </span>
            <span>{{ p.collection }}</span>
            <span v-if="p.score">相似 {{ (p.score * 100).toFixed(0) }}</span>
            <span>{{ formatBytes(p.bytes) }}</span>
          </div>
          <div class="loc">{{ p.path }}</div>
          <div class="dupacts">
            <button class="mini" :disabled="!p.exists" @click="emit('reveal', p)">在檔案總管中顯示</button>
            <button class="mini del" v-if="!batch && (view !== 'check' || !p.copy || r.verdict === 'near')"
                    :disabled="!removable(r, p) || (view === 'copies' && alive(r) < 2) || !!discarding"
                    @click="emit('remove', r, p)">
              {{ discarding === p.path ? '刪除中…' : '刪除這份' }}
            </button>
          </div>
        </div>
      </div>
    </article>
  </div>
</template>
