<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import ProfileSidebar from '../search/ProfileSidebar.vue'
import '../search/search.css'

const router = useRouter()
const popular = ref([])
const recent = ref([])
const loading = ref(false)
const tab = ref('popular')

const SIDEBAR_KEY = 'polaris:sidebar'
const sidebarOpen = ref(localStorage.getItem(SIDEBAR_KEY) === '1')
function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
  try { localStorage.setItem(SIDEBAR_KEY, sidebarOpen.value ? '1' : '0') } catch {}
}

function timeLabel(iso) {
  try { return new Date(iso).toLocaleString('zh-TW', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) }
  catch { return iso }
}

async function load() {
  loading.value = true
  try {
    const [p, r] = await Promise.all([
      api('/api/searches?mode=popular&limit=30'),
      api('/api/searches?mode=recent&limit=30'),
    ])
    popular.value = p
    recent.value = r
  } catch {}
  loading.value = false
}

function go(terms) {
  router.push({ path: '/', query: { q: terms } })
}

onMounted(load)
</script>

<template>
  <div :class="['shell', 'search', { collapsed: !sidebarOpen }]">
    <ProfileSidebar :current="null" :profile-href="() => '#'" />

    <div class="app">
      <header>
        <button class="sidebar-toggle" @click.stop="toggleSidebar" title="側欄">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="3" width="18" height="18" rx="2"/>
            <line x1="9" y1="3" x2="9" y2="21"/>
          </svg>
        </button>
        <div class="brand"><h1>常見搜尋</h1></div>
        <span class="spacer"></span>
        <div class="head-actions">
          <label class="mode-toggle">
            <span :class="{ on: tab === 'popular' }" @click="tab = 'popular'">熱門</span>
            <span :class="{ on: tab === 'recent' }" @click="tab = 'recent'">最近</span>
          </label>
        </div>
      </header>

      <div class="resbar">
        <span v-if="loading">載入中…</span>
        <span v-else>{{ tab === 'popular' ? popular.length : recent.length }} 筆</span>
      </div>

      <div class="search-list" v-if="(tab === 'popular' ? popular : recent).length">
        <a v-for="s in (tab === 'popular' ? popular : recent)" :key="s.terms"
           class="search-entry" href="#" @click.prevent="go(s.terms)">
          <span class="search-terms">{{ s.terms }}</span>
          <span class="search-meta">
            <span v-if="tab === 'popular'" class="search-count">{{ s.count }} 次</span>
            <span class="dim">{{ timeLabel(s.last_searched) }}</span>
          </span>
        </a>
      </div>

      <div class="empty" v-else-if="!loading"><p>還沒有搜尋紀錄。</p></div>
    </div>
  </div>
</template>

<style>
.search-list { padding: 0 1.2rem; }
.search-entry {
  display: flex; justify-content: space-between; align-items: center;
  padding: 0.7rem 0.8rem; border-bottom: 1px solid var(--border);
  text-decoration: none; color: var(--text); transition: background .15s;
}
.search-entry:hover { background: var(--surface2); }
.search-terms { font-weight: 500; }
.search-meta { display: flex; gap: 1rem; font-size: 0.85rem; color: var(--text2); }
.search-count { color: var(--accent); font-weight: 600; }
</style>
