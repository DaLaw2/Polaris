<script setup>
import { computed, provide, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, withProfile } from '../api'
import './admin.css'
import { KIND, STATE, gb, n } from './format'
import { providePoll, scannerState } from './poll'
import Toasts from './Toasts.vue'
import { useToast } from './toast'

const route = useRoute()
const router = useRouter()
const toast = useToast()

const NAV = [
  { name: 'overview', to: '/admin', label: '總覽', due: o => o.failed_jobs },
  { name: 'scan', to: '/admin/scan', label: '掃描' },
  { name: 'vocab', to: '/admin/vocab', label: '詞彙', due: o => o.conflicts + o.unplaced },
  { name: 'works', to: '/admin/works', label: '作品', due: o => o.untyped_works },
  { name: 'models', to: '/admin/models', label: '模型' },
]

const stats = ref(null)
const collections = ref([])
const profiles = ref([])
async function loadProfiles() { profiles.value = (await api('/api/model-profiles')).profiles }
async function loadCollections() {
  [collections.value] = await Promise.all([api('/api/collections'), loadProfiles()])
}

const PROFILED = ['overview', 'vocab', 'works']
const PROFILE_KEY = 'polaris:admin-profile'
const picked = ref(Number(localStorage.getItem(PROFILE_KEY)) || null)
const choices = computed(() =>
  profiles.value.filter(p => collections.value.some(c => c.profile_id === p.id)))
const profile = computed(() => {
  if (choices.value.some(p => p.id === picked.value)) return picked.value
  const first = collections.value.find(c => c.searchable) || collections.value[0]
  return first?.profile_id ?? null
})
const profiled = computed(() => PROFILED.includes(route.name))

async function loadStats() {
  const mine = profile.value
  const s = await api(withProfile('/api/stats', mine)).catch(() => null)
  if (mine === profile.value) stats.value = s
}
provide('library', { collections, loadCollections, stats, loadStats, profile })

/** Start in the profile that holds the work or concept the address names. */
async function followLink() {
  const { id, concept } = route.query
  if (route.name !== 'works') return
  if (concept) {
    for (const p of new Set([profile.value, ...choices.value.map(x => x.id)])) {
      const url = `/api/works?concept=${encodeURIComponent(concept)}&limit=1`
      if (!(await api(withProfile(url, p))).total) continue
      picked.value = p
      return
    }
  } else if (id) {
    const work = await api(`/api/works/${encodeURIComponent(id)}/claims`)
    picked.value = collections.value.find(c => c.name === work.collection)?.profile_id ?? picked.value
  }
}

const ready = ref(false)
const started = loadCollections().then(followLink).catch(() => {}).then(() => {
  ready.value = true
  loadStats()
})

async function pick(id) {
  try { localStorage.setItem(PROFILE_KEY, String(id)) } catch {}
  const { id: work, concept, ...query } = route.query
  if (work || concept) await router.replace({ query })
  picked.value = id
}

async function finished(id) {
  loadStats()
  loadCollections().catch(() => {})
  try {
    const j = await api(`/api/scan/jobs/${id}`)
    const text = `${KIND[j.kind] || j.kind} #${id} ${STATE[j.state] || j.state}`
    if (j.state === 'failed') toast.bad(j.error ? `${text}：${j.error}` : text)
    else if (j.state === 'done') toast.ok(text)
    else toast.show(text)
  } catch (e) { toast.bad(e) }
}

const poll = providePoll({
  overview: () => started.then(() => api(withProfile('/api/overview', profile.value))),
  gpu: () => route.name === 'scan',
  onFinish: finished,
})
watch(() => route.name, (name, from) => {
  if (name === 'scan') poll.refresh()
  if (from === 'models') loadProfiles().catch(() => {})
})
watch(profile, () => {
  if (!ready.value) return
  loadStats()
  poll.refresh()
})

const due = t => (t.due && poll.overview ? t.due(poll.overview) : 0)
const title = computed(() => NAV.find(t => t.name === route.name)?.label || '')

const scanner = computed(() => scannerState(poll))
const queued = computed(() =>
  Object.values(poll.worker?.by_kind || {}).reduce((s, k) => s + k.queued, 0))
const card = computed(() => (route.name === 'scan' && poll.gpu?.present ? poll.gpu : null))
</script>

<template>
  <div class="admin">
    <aside class="side">
      <div class="mark"><b>Polaris</b></div>
      <nav>
        <RouterLink v-for="t in NAV" :key="t.name" :to="t.to"
                    :class="['nav-i', { on: route.name === t.name }]">
          {{ t.label }}
          <span v-if="due(t)" class="badge orange">{{ n(due(t)) }}</span>
        </RouterLink>
        <RouterLink to="/" class="nav-i find">搜尋</RouterLink>
      </nav>
    </aside>

    <main>
      <header class="topbar">
        <h2>{{ title }}</h2>
        <select v-if="profiled && ready && choices.length" :value="profile" aria-label="設定檔" title="設定檔"
                @change="pick(Number($event.target.value))">
          <option v-for="p in choices" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
        <div class="pills">
          <span class="pill"><i :class="['dot', scanner.tone]"></i>掃描程序 <b>{{ scanner.text }}</b></span>
          <span class="pill">排隊中 <b>{{ queued }}</b></span>
          <span class="pill" v-if="card">
            {{ card.name.replace(/^NVIDIA (GeForce )?/, '') }}
            <b>{{ gb(card.used_mb) }} / {{ gb(card.total_mb) }} GB</b>
          </span>
        </div>
      </header>
      <div class="work"><RouterView v-if="ready || !profiled" :key="profiled ? profile : 0" /></div>
    </main>
    <Toasts />
  </div>
</template>
