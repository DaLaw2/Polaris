<script setup>
import { ref, watch } from 'vue'
import { api } from '../api'
import { enums, VALUE_LABELS, enumLabel, tr, coverUrl, displaySeries, colorClass, ratingClass } from './labels'
import StarRating from './StarRating.vue'

const props = defineProps({ work: Object, openError: String })
const emit = defineEmits(['close', 'filter', 'read', 'find-similar', 'open-desktop', 'reloaded'])

const selectedOverrides = ref([])
const overrideError = ref('')
const addingTag = ref(false)
const newTagInput = ref('')
const editingField = ref(null)
const editFieldValue = ref('')

function reset() {
  addingTag.value = false
  editingField.value = null
}

async function loadOverrides(path) {
  const out = await fetch(`/api/work/overrides?path=${encodeURIComponent(path)}`)
    .then(res => res.json()).catch(() => [])
  if (props.work?.folder_path === path) selectedOverrides.value = out
}

defineExpose({ reset, loadOverrides })

async function postOverride(path, body) {
  const res = await fetch(`/api/work/overrides?path=${encodeURIComponent(path)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const out = await res.json().catch(() => ({ error: 'no response' }))
  if (!res.ok || out.error) {
    overrideError.value = out.error || `HTTP ${res.status}`
    return false
  }
  overrideError.value = ''
  await reloadDrawer(path)
  return true
}

async function reloadDrawer(path) {
  await loadOverrides(path)
  try {
    const res = await fetch(`/api/work?path=${encodeURIComponent(path)}`)
    emit('reloaded', path, await res.json())
  } catch {}
}

const FIELD_OF = { general: 'tag', character: 'character', copyright: 'series', artist: 'artist' }
const FIELD_LABEL = {
  tag: '標籤', character: '角色', series: '系列', artist: '作者',
  language: '語言', rating: '分級', color_mode: '色彩', work_type: '類型',
}

function negation(tag, category) {
  return selectedOverrides.value.find(o =>
    o.negated && o.field === FIELD_OF[category] && o.value === tag)
}

function withRemoved(tags, category) {
  const out = { ...(tags || {}) }
  for (const o of selectedOverrides.value)
    if (o.negated && o.field === FIELD_OF[category] && !(o.value in out)) out[o.value] = 0
  return out
}

async function dropOverride(o) {
  if (!props.work) return
  const path = props.work.folder_path
  const res = await fetch(`/api/overrides/${o.id}`, { method: 'DELETE' })
  if (!res.ok) { overrideError.value = `HTTP ${res.status}`; return }
  overrideError.value = ''
  await reloadDrawer(path)
}

async function removeTag(tag, category = 'general') {
  if (!props.work) return
  const done = negation(tag, category)
  if (done) return dropOverride(done)
  await postOverride(props.work.folder_path,
                     { action: 'remove', tag_category: category, original_tag: tag })
}

async function addTag() {
  const tag = newTagInput.value.trim()
  if (!tag || !props.work) return
  const path = props.work.folder_path
  await postOverride(path, { action: 'add', tag_category: 'general', new_tag: tag })
  newTagInput.value = ''
  addingTag.value = false
}

async function saveField(name) {
  if (!props.work) return
  const value = editFieldValue.value.trim()
  if (!value) return
  const path = props.work.folder_path
  await postOverride(path, { action: 'set_field', field_name: name, field_value: value })
  editingField.value = null
}

function startEdit(name, current) {
  editingField.value = name
  editFieldValue.value = current || ''
}

function isTagRemoved(tag, category = 'general') {
  return !!negation(tag, category)
}

const userRating = ref(null)
watch(() => props.work?.user_rating, v => { userRating.value = v ?? null })

async function setUserRating(v) {
  if (!props.work) return
  userRating.value = v
  try {
    await api(`/api/work/rating?path=${encodeURIComponent(props.work.folder_path)}`, { method: 'PUT', body: { rating: v } })
    if (props.work) props.work.user_rating = v
  } catch {}
}
</script>

<template>
  <div class="drawer-scrim" v-if="work" @click="emit('close')"></div>
  <aside class="drawer" v-if="work">
    <div class="drawer-head">
      <h2>{{ work.folder_name }}</h2>
      <button class="icon" @click="emit('close')">✕</button>
    </div>
    <div class="drawer-body">
      <img class="drawer-cover" :src="coverUrl(work, 960)" />

      <div class="row">
        <b>評分</b>
        <StarRating :model-value="userRating" @update:model-value="setUserRating" size="1.1rem" />
      </div>

      <div class="row" v-if="work.artist">
        <b>作者</b>
        <template v-if="editingField !== 'artist'">
          <button class="link" @click="emit('filter', 'artist', work.artist)">{{ work.artist }}</button>
          <button class="mini" @click="startEdit('artist', work.artist)">✏️</button>
        </template>
        <template v-else>
          <input v-model="editFieldValue" class="edit" @keydown.enter="saveField('artist')" @keydown.esc="editingField = null" />
          <button class="mini ok" @click="saveField('artist')">✓</button>
          <button class="mini" @click="editingField = null">✕</button>
        </template>
      </div>


      <div class="row">
        <b>系列</b>
        <template v-if="editingField !== 'series'">
          <button class="link" v-if="work.series" @click="emit('filter', 'series', work.series)">
            {{ displaySeries(work) }}
          </button>
          <span v-else class="muted">(無)</span>
          <button class="mini" @click="startEdit('series', work.series)">✏️</button>
        </template>
        <template v-else>
          <input v-model="editFieldValue" class="edit" @keydown.enter="saveField('series')" @keydown.esc="editingField = null" />
          <button class="mini ok" @click="saveField('series')">✓</button>
          <button class="mini" @click="editingField = null">✕</button>
        </template>
      </div>

      <div class="row" v-if="work.language">
        <b>語言</b>
        <button class="link" @click="emit('filter', 'language', work.language)">{{ work.language }}</button>
      </div>

      <div class="row">
        <b>評級</b>
        <template v-if="editingField !== 'rating'">
          <span v-if="work.rating"
                :class="['badge', ratingClass(work.rating)]">
            {{ VALUE_LABELS[work.rating] || work.rating }}
          </span>
          <span v-else class="badge dim">未判定</span>
          <button class="mini" @click="startEdit('rating', work.rating)">✏️</button>
        </template>
        <template v-else>
          <select v-model="editFieldValue" class="edit" @change="saveField('rating')">
            <option value="" disabled>未判定</option>
            <option v-for="c in enums.rating" :key="c.slug" :value="c.slug">
              {{ enumLabel(c) }}
            </option>
          </select>
          <button class="mini" @click="editingField = null">✕</button>
        </template>
      </div>

      <div class="row">
        <b>色彩</b>
        <template v-if="editingField !== 'color_mode'">
          <span v-if="work.color_mode"
                :class="['badge', colorClass(work.color_mode)]">
            {{ VALUE_LABELS[work.color_mode] || work.color_mode }}
          </span>
          <span v-else class="badge dim">未判定</span>
          <button class="mini" @click="startEdit('color_mode', work.color_mode)">✏️</button>
        </template>
        <template v-else>
          <select v-model="editFieldValue" class="edit" @change="saveField('color_mode')">
            <option value="" disabled>未判定</option>
            <option v-for="c in enums.color_mode" :key="c.slug" :value="c.slug">
              {{ enumLabel(c) }}
            </option>
          </select>
          <button class="mini" @click="editingField = null">✕</button>
        </template>
      </div>

      <div class="row"><b>類型</b> <span>{{ VALUE_LABELS[work.work_type] || work.work_type || '未判定' }}</span></div>

      <div class="block" v-if="Object.keys(withRemoved(work.copyright_tags, 'copyright')).length">
        <b>作品</b>
        <div class="cloud">
          <span v-for="(c, tag) in withRemoved(work.copyright_tags, 'copyright')" :key="tag"
                :class="['tag', 'tag-copy', 'tag-edit', { removed: isTagRemoved(tag, 'copyright') }]"
                :title="tag">
            <button class="tag-main" @click="emit('filter', 'copyright', tag)">{{ tr(tag) }}</button>
            <button class="tag-x" @click.stop="removeTag(tag, 'copyright')"
                    :title="isTagRemoved(tag, 'copyright') ? '取消移除' : '這部不是這個系列'">
              {{ isTagRemoved(tag, 'copyright') ? '↺' : '✕' }}
            </button>
          </span>
        </div>
      </div>

      <div class="block" v-if="Object.keys(withRemoved(work.character_tags, 'character')).length">
        <b>角色</b>
        <div class="cloud">
          <span v-for="(c, tag) in withRemoved(work.character_tags, 'character')" :key="tag"
                :class="['tag', 'tag-char', 'tag-edit', { removed: isTagRemoved(tag, 'character') }]"
                :title="tag">
            <button class="tag-main" @click="emit('filter', 'character', tag)">{{ tr(tag) }}</button>
            <button class="tag-x" @click.stop="removeTag(tag, 'character')"
                    :title="isTagRemoved(tag, 'character') ? '取消移除' : '這部沒有這個角色'">
              {{ isTagRemoved(tag, 'character') ? '↺' : '✕' }}
            </button>
          </span>
        </div>
      </div>

      <div class="block">
        <b>標籤</b>
        <button class="mini" @click="addingTag = !addingTag">＋</button>
        <div v-if="addingTag" class="addrow">
          <input v-model="newTagInput" class="edit" placeholder="新增標籤 (英文)"
                 @keydown.enter="addTag" @keydown.esc="addingTag = false" />
          <button class="mini ok" @click="addTag">✓</button>
        </div>
        <div class="cloud">
          <span v-for="(conf, tag) in withRemoved(work.general_tags, 'general')" :key="tag"
                :class="['tag', 'tag-edit', { removed: isTagRemoved(tag) }]"
                :title="`${tag} (${Number(conf).toFixed(3)})`">
            <button class="tag-main" @click="emit('filter', 'tags', tag)">{{ tr(tag) }}</button>
            <button class="tag-x" @click.stop="removeTag(tag)"
                    :title="isTagRemoved(tag) ? '取消移除' : '移除'">
              {{ isTagRemoved(tag) ? '↺' : '✕' }}
            </button>
          </span>
        </div>
      </div>

      <div class="block err" v-if="overrideError">
        <div class="label">未能儲存</div>
        <div>{{ overrideError }}</div>
      </div>
      <div class="block" v-if="selectedOverrides.length">
        <b>修正紀錄</b>
        <div class="overrides">
          <div v-for="o in selectedOverrides" :key="o.id" class="ov">
            <span v-if="o.negated" class="ov-rm">移除{{ FIELD_LABEL[o.field] || o.field }} {{ tr(o.value) }}</span>
            <span v-else class="ov-add">{{ FIELD_LABEL[o.field] || o.field }} → {{ tr(o.value) }}</span>
            <button class="mini" @click="dropOverride(o)" title="收回這筆修正">✕</button>
          </div>
        </div>
      </div>

      <div class="drawer-foot">
        <button class="wide ok" @click="emit('read', work)">觀看</button>
        <div class="addrow">
          <button class="wide" @click="emit('find-similar', work)">
            找類似作品
          </button>
          <button class="wide" @click="emit('open-desktop', work)">在桌面開啟</button>
        </div>
        <div class="block err" v-if="openError">{{ openError }}</div>
        <code class="path">{{ work.folder_path }}</code>
      </div>
    </div>
  </aside>
</template>
