<script setup>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import Reader from '../Reader.vue'
import Pager from '../search/Pager.vue'
import ProfileSidebar from '../search/ProfileSidebar.vue'
import StarRating from '../search/StarRating.vue'
import WorkCard from '../search/WorkCard.vue'
import { coverUrl, displayArtist } from '../search/labels'
import '../search/search.css'

const results = ref([])
const total = ref(0)
const page = ref(0)
const PAGE_SIZE = 50
const loading = ref(false)
const reading = ref(null)

const SIDEBAR_KEY = 'polaris:sidebar'
const sidebarOpen = ref(localStorage.getItem(SIDEBAR_KEY) === '1')
function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
  try { localStorage.setItem(SIDEBAR_KEY, sidebarOpen.value ? '1' : '0') } catch {}
}

const totalPages = computed(() => Math.ceil(total.value / PAGE_SIZE))

function timeLabel(iso) {
  try { return new Date(iso).toLocaleString('zh-TW', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) }
  catch { return iso }
}

async function load() {
  loading.value = true
  try {
    const data = await api(`/api/history?limit=${PAGE_SIZE}&offset=${page.value * PAGE_SIZE}`)
    results.value = data.results
    total.value = data.total
  } catch {}
  loading.value = false
}

function goPage(n) {
  page.value = n
  load()
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function read(work) {
  reading.value = { path: work.folder_path, title: work.title || work.folder_name }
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
        <div class="brand"><h1>瀏覽紀錄</h1></div>
        <span class="spacer"></span>
      </header>

      <div class="resbar">
        <span v-if="loading">載入中…</span>
        <span v-else>{{ total }} 筆紀錄<template v-if="totalPages > 1">，第 {{ page + 1 }} / {{ totalPages }} 頁</template></span>
      </div>

      <div class="grid" v-if="results.length">
        <a v-for="r in results" :key="r.work.folder_path" class="card"
           href="#" @click.prevent="read(r.work)">
          <div class="cover">
            <img :src="coverUrl(r.work)" loading="lazy" />
            <span class="pages">{{ r.view_count }} 次</span>
          </div>
          <div class="body">
            <div class="title" :title="r.work.title || r.work.folder_name">{{ r.work.title || r.work.folder_name }}</div>
            <div class="meta">
              <span v-if="r.work.artist">{{ displayArtist(r.work) }}</span>
              <span class="dim">{{ timeLabel(r.viewed_at) }}</span>
            </div>
            <StarRating v-if="r.work.user_rating" :model-value="r.work.user_rating" readonly size="0.75rem" />
          </div>
        </a>
      </div>

      <div class="empty" v-else-if="!loading"><p>還沒有瀏覽紀錄。</p></div>

      <Pager :page="page" :total-pages="totalPages" @go="goPage" />
    </div>

    <Reader v-if="reading" :path="reading.path" :title="reading.title" @close="reading = null" />
  </div>
</template>
