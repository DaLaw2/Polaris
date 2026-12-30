<script setup>
import { ref, reactive, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Reader from '../Reader.vue'
import WorkDrawer from '../search/WorkDrawer.vue'
import Pager from '../search/Pager.vue'
import ProfileSidebar from '../search/ProfileSidebar.vue'
import TagSearchBox from '../search/TagSearchBox.vue'
import FacetPanel from '../search/FacetPanel.vue'
import WorkCard from '../search/WorkCard.vue'
import DupList from '../search/DupList.vue'
import { api, withProfile } from '../api'
import '../search/search.css'
import { SECTIONS, VERDICT_LABEL, enums, VALUE_LABELS, NAMES, tagTranslations, enumLabel, loadEnums, loadNames, resetLabels, tr, formatBytes } from '../search/labels'
import { useSearchUrl, readNear, same } from '../search/useSearchUrl'

const route = useRoute()
const router = useRouter()
resetLabels()

const PAGE_SIZES = [50, 100, 150, 200]
const SIZE_KEY = 'polaris:pagesize'
const stored = Number(localStorage.getItem(SIZE_KEY))
const pageSize = ref(PAGE_SIZES.includes(stored) ? stored : 50)
watch(pageSize, v => {
  try { localStorage.setItem(SIZE_KEY, String(v)) } catch {}
  search(true)
})
const page = ref(0)
const results = ref([])
const total = ref(0)
const facets = ref({})
const loading = ref(false)
const error = ref('')
const stats = ref(null)
const vocabulary = ref([])

const similarRef = ref('')
const similarMode = ref('similar')

const view = ref('works')
const NEAR_KEY = 'polaris:near'
let savedNear = null
try { savedNear = readNear(localStorage.getItem(NEAR_KEY)) } catch {}
const near = ref(savedNear ?? 0.97)
function setNear(v) {
  const x = readNear(v)
  if (x === null || x === near.value) return
  near.value = x
  try { localStorage.setItem(NEAR_KEY, String(x)) } catch {}
  search(true)
}
const copiesFlag = () => view.value === 'copies' ? `&copies=true&near=${near.value}` : ''

const checkJob = ref(null)
const checkJobs = ref([])
const checkRun = ref(null)
const checkCounts = ref({})
const checkFilter = ref('')
const discarding = ref('')
const batch = ref(false)
const picked = reactive(new Set())

const selectedWork = ref(null)
const drawer = ref(null)

const reading = ref(null)
const openError = ref('')

const { f, buildParams, toQuery, fromQuery, workHref, readHref, similarHref, filterHref, profileHref } = useSearchUrl({
  page, pageSize, similarRef, similarMode, view, checkJob, near, selectedWork, reading,
})

const links = { workHref, readHref, similarHref, filterHref }

async function loadInto(target, path) {
  const profile = f.profile
  const data = await (await fetch(withProfile(path, profile))).json()
  if (profile === f.profile) target.value = data
}
const loadVocabulary = () => Promise.all([
  loadInto(vocabulary, '/api/vocabulary'),
  loadInto(stats, '/api/stats'),
  loadNames(f.profile),
])

function selectProfile(id) {
  f.profile = String(id)
  f.collection = []
  search(true)
  loadVocabulary().catch(e => console.error('Failed to load vocabulary:', e))
}

const SIDEBAR_KEY = 'polaris:sidebar'
const sidebarOpen = ref(localStorage.getItem(SIDEBAR_KEY) === '1')
function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
  try { localStorage.setItem(SIDEBAR_KEY, sidebarOpen.value ? '1' : '0') } catch {}
}

function onGlobalKey(e) {
  if (e.target.closest('input, textarea, select')) return
  if (e.key === 'r' || e.key === 'R') {
    e.preventDefault()
    if (view.value === 'works' && !similarRef.value && total.value) pickRandom()
  }
}
onMounted(() => window.addEventListener('keydown', onGlobalKey))
onUnmounted(() => window.removeEventListener('keydown', onGlobalKey))

function read(work) {
  reading.value = { path: work.folder_path, title: work.title || work.folder_name }
  syncUrl()
}
function closeReader() {
  reading.value = null
  syncUrl()
}
async function openOnDesktop(work) {
  openError.value = ''
  try { await api('/api/open', { method: 'POST', body: { path: work.folder_path } }) }
  catch (e) { openError.value = e.message }
}

const searchBox = ref(null)

const QUICK_ENUMS = computed(() =>
  enums.color_mode.map(c => ({ label: enumLabel(c), dim: 'color_mode', value: c.slug })))

const QUICK = computed(() => [
  ...QUICK_ENUMS.value,
  ...Object.keys(stats.value?.top_tags || {})
    .slice(0, 8)
    .map(t => ({ label: tr(t), dim: 'tag', value: t })),
])

function quickActive(q) {
  return q.dim === 'tag' ? f.tags.includes(q.value) : f[q.dim].includes(q.value)
}
function toggleQuick(q) {
  if (q.dim === 'tag') toggleIn(f.tags, q.value)
  else toggleIn(f[q.dim], q.value)
  search(true)
}

function toggleIn(arr, value) {
  const i = arr.indexOf(value)
  if (i >= 0) arr.splice(i, 1)
  else arr.push(value)
}

const hasTagTerms = computed(() =>
  f.tags.length > 0 || f.character.length > 0 || f.copyright.length > 0)

function syncSort() {
  if (hasTagTerms.value && f.sort === 'newest') f.sort = 'relevance'
  else if (!hasTagTerms.value && f.sort === 'relevance') f.sort = 'newest'
}

function toggleFacet(key, value) {
  if (key === 'general') toggleIn(f.tags, value)
  else if (SECTIONS.find(s => s.key === key)?.kind === 'text') {
    f[key] = f[key] === value ? '' : value
  } else toggleIn(f[key], value)
  search(true)
}

function excludeFacet(key, value) {
  const src = key === 'general' ? f.tags : f[key]
  const i = src.indexOf(value)
  if (i >= 0) src.splice(i, 1)
  if (!f.notTags.includes(value)) f.notTags.push(value)
  search(true)
}

function setText(key, value) {
  f[key] = value
  search(true)
}

const activeChips = computed(() => {
  const out = []
  for (const t of f.tags) out.push({ label: tr(t), raw: t, dim: 'tags', kind: 'tag' })
  for (const t of f.notTags) out.push({ label: '− ' + tr(t), raw: t, dim: 'notTags', kind: 'not' })
  if (f.title) out.push({ label: `名稱: ${f.title}`, raw: f.title, dim: 'title', kind: 'text' })
  for (const s of SECTIONS) {
    if (s.kind === 'text') {
      if (f[s.key]) out.push({ label: `${s.label}: ${NAMES[s.key]?.[f[s.key]] || f[s.key]}`, raw: f[s.key], dim: s.key, kind: 'text' })
    } else if (s.key !== 'general') {
      for (const v of f[s.key]) {
        out.push({ label: `${s.label}: ${VALUE_LABELS[v] || tr(v)}`, raw: v, dim: s.key, kind: 'multi' })
      }
    }
  }
  return out
})

function removeChip(chip) {
  if (chip.kind === 'text') f[chip.dim] = ''
  else toggleIn(f[chip.dim], chip.raw)
  search(true)
}

function clearAll() {
  f.tags = []; f.notTags = []
  f.artist = ''; f.series = ''; f.title = ''
  f.character = []; f.copyright = []
  f.language = []; f.color_mode = []; f.rating = []; f.work_type = []
  f.collection = []
  similarRef.value = ''
  search(true)
}

const hasFilters = computed(() => activeChips.value.length > 0)

let applying = false
let firstSearch = true

function syncUrl() {
  if (applying) return
  const q = toQuery()
  if (same(q, route.query)) return
  router[firstSearch ? 'replace' : 'push']({ query: q })
}

watch(() => route.query, async q => {
  if (same(q, toQuery())) return
  const prevProfile = f.profile
  applying = true
  fromQuery(q)
  applying = false
  if (f.profile !== prevProfile) loadVocabulary().catch(e => console.error('Failed to load vocabulary:', e))
  await search()
})

watch(selectedWork, () => syncUrl())

async function pickRandom() {
  const p = buildParams()
  p.set('limit', '1')
  p.set('offset', String(Math.floor(Math.random() * total.value)))
  try {
    const d = await api(`/api/search/faceted?${p}&facets=false`)
    const w = d.results[0]?.work
    if (w && selectedWork.value?.folder_path !== w.folder_path) showDetail(w)
  } catch (e) { error.value = `查詢失敗: ${e.message}` }
}

let seq = 0
let inflight = null
function freshSignal() {
  inflight?.abort()
  inflight = new AbortController()
  return inflight.signal
}
async function search(resetPage = false, withFacets = true) {
  if (resetPage) page.value = 0
  picked.clear()
  syncSort()
  syncUrl()
  firstSearch = false
  if (view.value === 'check') return searchCheck()
  if (similarRef.value) return searchSimilar()

  const mine = ++seq
  loading.value = true
  error.value = ''
  try {
    const res = await fetch(
      `/api/search/faceted?${buildParams()}${copiesFlag()}${withFacets ? '' : '&facets=false'}`,
      { signal: freshSignal() })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    if (mine !== seq) return
    results.value = data.results
    total.value = data.total
    if (withFacets) facets.value = data.facets || {}
    if (resetPage) {
      const terms = [...f.tags, ...f.notTags.map(t => '-' + t),
        f.artist ? `artist:${f.artist}` : '', f.series ? `series:${f.series}` : '',
        f.title ? `title:${f.title}` : ''].filter(Boolean).join(' ')
      if (terms) api('/api/search/record', { method: 'POST', body: { terms } }).catch(() => {})
    }
  } catch (e) {
    if (mine === seq && e.name !== 'AbortError') error.value = `查詢失敗: ${e.message}`
  } finally {
    if (mine === seq) loading.value = false
  }
}

async function searchSimilar() {
  const mine = ++seq
  loading.value = true
  error.value = ''
  try {
    const p = buildParams()
    p.delete('q')
    p.delete('exclude')
    p.delete('sort')
    p.delete('mode')
    const base = similarMode.value === 'hybrid' && f.tags.length
      ? `/api/hybrid?q=${encodeURIComponent(f.tags.join(' '))}&similar_to=${encodeURIComponent(similarRef.value)}`
      : `/api/similar?path=${encodeURIComponent(similarRef.value)}`
    const res = await fetch(`${base}&${p}${copiesFlag()}`, { signal: freshSignal() })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    if (mine !== seq) return
    results.value = data.results || data
    total.value = data.total ?? results.value.length
    facets.value = {}
  } catch (e) {
    if (mine === seq && e.name !== 'AbortError') error.value = `查詢失敗: ${e.message}`
  } finally {
    if (mine === seq) loading.value = false
  }
}

function checkLabel(j) {
  const ps = j.paths || (j.path ? [j.path] : [])
  const leaf = p => p.split(/[\\/]/).filter(Boolean).pop() || p
  const up = p => p.replace(/[\\/][^\\/]*[\\/]?$/, '')
  const at = j.requested_at ? new Date(j.requested_at).toLocaleString('zh-TW', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) : ''
  const what = ps.length <= 1 ? leaf(ps[0] || '')
    : new Set(ps.map(up)).size === 1 ? `${leaf(up(ps[0]))} 內 ${ps.length} 項`
    : `${leaf(ps[0])} 等 ${ps.length} 項`
  return [`#${j.id}`, at, what].filter(Boolean).join(' · ')
}

async function loadCheckJobs() {
  const d = await api('/api/scan/jobs?kind=check&limit=20')
  checkJobs.value = d.jobs
  if (!checkJobs.value.some(j => j.id === checkJob.value)) {
    checkJob.value = checkJobs.value.length ? checkJobs.value[0].id : null
  }
}

let checkTimer = null
function armCheckPoll() {
  clearInterval(checkTimer)
  checkTimer = null
  const state = checkRun.value && checkRun.value.state
  if (view.value === 'check' && (state === 'queued' || state === 'running')) {
    checkTimer = setInterval(() => searchCheck(), 2000)
  }
}
onUnmounted(() => clearInterval(checkTimer))

async function searchCheck() {
  const mine = ++seq
  loading.value = true
  error.value = ''
  try {
    await loadCheckJobs()
    if (!checkJob.value) {
      results.value = []
      total.value = 0
      checkRun.value = null
      checkCounts.value = {}
      return
    }
    const q = new URLSearchParams()
    if (checkFilter.value) q.set('verdict', checkFilter.value)
    q.set('near', String(near.value))
    q.set('limit', String(pageSize.value))
    q.set('offset', String(page.value * pageSize.value))
    const d = await api(`/api/check/jobs/${checkJob.value}/items?${q}`)
    if (mine !== seq) return
    checkRun.value = d.job
    checkCounts.value = d.counts
    total.value = d.total
    facets.value = {}
    results.value = d.items.map(it => ({
      verdict: it.verdict,
      score: it.matches.length ? it.matches[0].score : null,
      work: { folder_path: it.path, folder_name: it.path.split('\\').pop() },
      places: [
        {
          path: it.path, collection: '待檢查', copy: false,
          exists: !it.discarded, bytes: it.bytes, item_id: it.id,
        },
        ...it.matches.map(m => ({
          path: m.work.folder_path, collection: m.work.collection,
          copy: true, exists: m.bytes != null, bytes: m.bytes,
          score: m.score,
        })),
      ],
    }))
  } catch (e) {
    if (mine === seq) error.value = `查詢失敗: ${e.message}`
  } finally {
    if (mine === seq) loading.value = false
    armCheckPoll()
  }
}

function setCheckJob(id) {
  checkJob.value = Number(id) || null
  search(true)
}

function filterVerdict(v) {
  checkFilter.value = checkFilter.value === v ? '' : v
  search(true)
}

function findSimilar(work) {
  similarRef.value = work.folder_path
  similarMode.value = 'similar'
  search(true)
}

function useAsBase(work) {
  similarRef.value = work.folder_path
  similarMode.value = 'hybrid'
  search(true)
}

function clearSimilar() {
  similarRef.value = ''
  search(true)
}

function setView(v) {
  if (view.value === v) return
  view.value = v
  endBatch()
  search(true)
}

async function revealPlace(p) {
  try { await api('/api/open', { method: 'POST', body: { path: p.path, reveal: true } }) }
  catch (e) { error.value = e.message }
}

const replaces = p => view.value === 'check' && p.copy

const removeOne = (r, p) => replaces(p)
  ? api(`/api/check/items/${r.places[0].item_id}/replace`, { method: 'POST', body: { path: p.path, near: near.value } })
  : p.item_id
    ? api(`/api/check/items/${p.item_id}/discard?near=${near.value}`, { method: 'POST' })
    : api('/api/copies/discard', { method: 'POST', body: { path: p.path, kept: keptPlace(r, p) } })

const keptPlace = (r, p) =>
  r.places.find(q => q !== p && q.exists && !picked.has(q.path))?.path
  ?? r.places.find(q => q !== p && q.exists)?.path

function keptText(r, p) {
  if (replaces(p)) return `保留：${r.places[0].path}\n（搬到刪除的這份原本的位置，重新掃描）`
  return r.places.filter(q => q !== p && q.exists).map(q => `保留：${q.path}`).join('\n')
}

async function removePlace(r, p) {
  if (!confirm(`刪除這份？\n\n刪除：${p.path}（${formatBytes(p.bytes)}）\n${keptText(r, p)}\n\n刪除的會進資源回收筒。`)) return
  discarding.value = p.path
  error.value = ''
  try {
    await removeOne(r, p)
    await search(false)
  } catch (e) { error.value = e.message }
  discarding.value = ''
}

function togglePick(p) {
  if (picked.has(p.path)) picked.delete(p.path)
  else picked.add(p.path)
}

function endBatch() {
  batch.value = false
  picked.clear()
}

const pickedPairs = computed(() =>
  results.value.flatMap(r => (r.places || []).filter(p => picked.has(p.path)).map(p => ({ r, p }))))
const pickedBytes = computed(() =>
  pickedPairs.value.reduce((n, { p }) => n + (p.bytes || 0), 0))

async function removePicked() {
  const todo = [...pickedPairs.value].sort((a, b) => b.p.copy - a.p.copy)
  if (!confirm(`刪除 ${todo.length} 份？共 ${formatBytes(pickedBytes.value)}\n\n每件都會保留一份，刪除的會進資源回收筒。`)) return
  error.value = ''
  const failed = []
  for (const [i, { r, p }] of todo.entries()) {
    discarding.value = `${i + 1}/${todo.length}`
    try { await removeOne(r, p) }
    catch (e) { failed.push(`${p.path}：${e.message}`) }
  }
  discarding.value = ''
  endBatch()
  if (failed.length) error.value = `${failed.length} 份沒有刪成：${failed.join('；')}`
  await search(false)
}

const totalPages = computed(() => Math.ceil(total.value / pageSize.value))

function goPage(n) {
  if (n < 0 || n >= totalPages.value) return
  page.value = n
  search(false, false)
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function applyPick(row) {
  if (row.category === 'title') return setText('title', row.value)
  if (row.negate) return excludeFacet(row.category, row.value)
  const cur = row.category === 'general' ? f.tags : f[row.category]
  if (Array.isArray(cur) ? cur.includes(row.value) : cur === row.value) return
  toggleFacet(row.category, row.value)
}

let detailSeq = 0
async function showDetail(work) {
  const mine = ++detailSeq
  if (selectedWork.value?.folder_path === work.folder_path) {
    selectedWork.value = null
    return
  }
  drawer.value.reset()
  const w = await fetch(`/api/work?path=${encodeURIComponent(work.folder_path)}`)
    .then(res => res.json()).catch(() => null)
  if (mine !== detailSeq) return
  selectedWork.value = w || work
  await drawer.value.loadOverrides(work.folder_path)
}

function applyReloaded(path, w) {
  if (w && selectedWork.value?.folder_path === path) selectedWork.value = w
  const card = w && results.value.find(r => r.work?.folder_path === path)
  if (card) for (const k of CARD_FIELDS) card.work[k] = w[k]
}
const CARD_FIELDS = ['artist', 'artist_display', 'series', 'series_display', 'rating', 'color_mode', 'language']

function filterBy(dim, value) {
  if (!value) return
  if (dim === 'artist' || dim === 'series') f[dim] = value
  else toggleIn(f[dim], value)
  selectedWork.value = null
  search(true)
}

onMounted(async () => {
  await loadEnums()
  const entry = { ...route.query }
  fromQuery(entry)
  try {
    const [t] = await Promise.all([
      fetch('/api/translations'),
      loadVocabulary(),
    ])
    tagTranslations.value = await t.json()
  } catch (e) {
    console.error('Failed to load metadata:', e)
  }
  if (entry.read) reading.value = { path: entry.read, title: '' }
  await search()
  if (entry.work) await showDetail({ folder_path: entry.work })
})
</script>

<template>
  <div :class="['shell', 'search', { collapsed: !sidebarOpen }]">
    <ProfileSidebar :current="f.profile" :profile-href="profileHref" @select="selectProfile" />

    <div class="app" @click="searchBox.close()" @contextmenu="e => e.target.closest('input, textarea, a') || e.preventDefault()">
    <header>
      <button class="sidebar-toggle" @click.stop="toggleSidebar" title="Profile 選單">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="3" width="18" height="18" rx="2"/>
          <line x1="9" y1="3" x2="9" y2="21"/>
        </svg>
      </button>
      <div class="brand">
        <h1>Polaris</h1>
        <span class="sub" v-if="stats">{{ stats.total_works }} 作品</span>
      </div>

      <TagSearchBox ref="searchBox" :vocabulary="vocabulary" :loading="loading" @pick="applyPick" />

      <label class="mode-toggle viewswitch">
        <span :class="{ on: view === 'works' }" @click="setView('works')">作品</span>
        <span :class="{ on: view === 'copies' }" @click="setView('copies')">重複</span>
        <span :class="{ on: view === 'check' }" @click="setView('check')">檢查</span>
      </label>
      <label class="nearbox" v-if="view !== 'works'" title="相似度達到這個值才算重複">
        相似度
        <input type="number" class="select" min="0.5" max="1" step="0.01"
               :value="near" @change="setNear($event.target.value)" />
      </label>

      <div class="head-actions">
        <select v-model="pageSize" class="select" title="一頁顯示幾筆">
          <option v-for="n in PAGE_SIZES" :key="n" :value="n">{{ n }} 筆</option>
        </select>
        <select v-model="f.sort" @change="search(true)" class="select">
          <option value="relevance" v-if="hasTagTerms">相關度</option>
          <option value="newest">最新索引</option>
          <option value="oldest">最早索引</option>
          <option value="title">標題</option>
          <option value="pages">頁數</option>
          <option value="user_rating">評分</option>
        </select>
        <button v-if="view === 'works' && !similarRef" class="btn primary" :disabled="!total"
                title="從目前的結果中隨機挑一部" @click="pickRandom">隨機</button>
      </div>
    </header>

    <div class="quickbar">
      <button v-for="q in QUICK" :key="q.label"
              :class="['chip', 'quick', { on: quickActive(q) }]"
              @click="toggleQuick(q)">{{ q.label }}</button>
      <span class="spacer"></span>
      <label class="mode-toggle" v-if="f.tags.length > 1">
        <span :class="{ on: f.mode === 'AND' }" @click="f.mode = 'AND'; search(true)">全部符合</span>
        <span :class="{ on: f.mode === 'OR' }" @click="f.mode = 'OR'; search(true)">任一符合</span>
      </label>
    </div>

    <div class="chipbar" v-if="hasFilters || similarRef">
      <span class="chipbar-label">篩選中</span>
      <button v-for="c in activeChips" :key="c.dim + c.raw"
              :class="['chip', 'active', c.kind]" @click="removeChip(c)">
        {{ c.label }} <em>✕</em>
      </button>
      <button v-if="similarRef" class="chip active sim" @click="clearSimilar">
        {{ similarMode === 'hybrid' ? '混合' : '相似' }}：{{ similarRef.split('\\').pop().slice(0, 28) }} <em>✕</em>
      </button>
      <button class="chip clear" @click="clearAll">清除全部</button>
    </div>

    <div class="error" v-if="error">{{ error }}</div>

    <div class="layout">
      <FacetPanel :facets="facets" :f="f" :similar="!!similarRef" :links="links"
                  @toggle="toggleFacet" @exclude="excludeFacet" @set-text="setText" />

      <main>
        <div class="resbar">
          <span v-if="loading">搜尋中…</span>
          <span v-else-if="similarRef && total">相似結果 {{ total }} 筆</span>
          <span v-else>{{ total }} {{ view === 'copies' ? '組重複' : view === 'check' ? '項檢查結果' : '筆結果' }}<template v-if="totalPages > 1">，第 {{ page + 1 }} / {{ totalPages }} 頁</template></span>
        </div>

        <div class="batchbar checkbar" v-if="view === 'check'">
          <select class="select" :value="checkJob || ''"
                  @change="setCheckJob($event.target.value)">
            <option v-if="!checkJobs.length" value="">還沒有檢查過任何資料夾</option>
            <option v-for="j in checkJobs" :key="j.id" :value="j.id">{{ checkLabel(j) }}</option>
          </select>
          <span v-if="checkRun && (checkRun.state === 'queued' || checkRun.state === 'running')">
            檢查中 {{ checkRun.done }} / {{ checkRun.total || '?' }}
          </span>
          <button v-for="v in ['same', 'near', 'new', 'error']" :key="v"
                  v-show="checkCounts[v]"
                  :class="['chip', { on: checkFilter === v }]"
                  @click="filterVerdict(v)">
            {{ VERDICT_LABEL[v] }} {{ checkCounts[v] }}
          </button>
        </div>

        <div class="grid" v-if="results.length && view === 'works'">
          <WorkCard v-for="r in results" :key="r.work.folder_path" :r="r"
                    :relevance="f.sort === 'relevance'" :links="links"
                    @detail="showDetail" @read="read" @find-similar="findSimilar"
                    @use-as-base="useAsBase" @filter="filterBy" />
        </div>

        <DupList v-else-if="results.length" :results="results" :view="view" :similar="!!similarRef"
                 :batch="batch" :picked="picked" :discarding="discarding"
                 :picked-count="pickedPairs.length" :picked-bytes="pickedBytes"
                 @detail="showDetail" @read="read" @find-similar="findSimilar"
                 @use-as-base="useAsBase" @filter="filterBy"
                 @pick="togglePick" @remove="removePlace" @reveal="revealPlace"
                 @start-batch="batch = true" @remove-picked="removePicked" @end-batch="endBatch" />

        <div class="empty" v-else-if="!loading">
          <p>沒有符合的作品。</p>
          <button v-if="hasFilters" class="chip clear" @click="clearAll">清除篩選</button>
        </div>

        <Pager :page="page" :total-pages="totalPages" @go="goPage" />
      </main>
    </div>

    <WorkDrawer ref="drawer" :work="selectedWork" :open-error="openError"
                @close="selectedWork = null" @filter="filterBy" @read="read"
                @find-similar="findSimilar($event); selectedWork = null"
                @open-desktop="openOnDesktop" @reloaded="applyReloaded" />

    <Reader v-if="reading" :path="reading.path" :title="reading.title"
            @close="closeReader" />
  </div>
  </div>
</template>

