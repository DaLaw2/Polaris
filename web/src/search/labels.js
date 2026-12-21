import { ref, reactive } from 'vue'
import { withProfile } from '../api'

export const SECTIONS = [
  { key: 'collection', label: '收藏庫', kind: 'multi' },
  { key: 'artist', label: '作者', kind: 'text', placeholder: '作者名（可部分）' },
  { key: 'series', label: '系列', kind: 'text', placeholder: '系列名（可部分）' },
  { key: 'copyright', label: '作品', kind: 'multi', tagLike: true },
  { key: 'character', label: '角色', kind: 'multi', tagLike: true },
  { key: 'language', label: '語言', kind: 'multi' },
  { key: 'color_mode', label: '色彩', kind: 'multi' },
  { key: 'rating', label: '評級', kind: 'multi' },
  { key: 'work_type', label: '類型', kind: 'multi' },
  { key: 'general', label: '常見標籤', kind: 'tag', tagLike: true },
]

const FALLBACK_ENUMS = {
  rating: [
    { slug: 'general' }, { slug: 'sensitive' },
    { slug: 'questionable' }, { slug: 'explicit' },
  ],
  color_mode: [
    { slug: 'full_color', display_zh: '全彩' },
    { slug: 'grayscale', display_zh: '黑白' },
    { slug: 'partial_color', display_zh: '部分彩色' },
  ],
  work_type: [
    { slug: 'comic', display_zh: '漫畫' },
    { slug: 'illustration', display_zh: '插圖' },
    { slug: 'cg_set', display_zh: 'CG 集' },
  ],
}

export const VERDICT_LABEL = { same: '相同', near: '相似', new: '新的', error: '出錯' }

export const enums = reactive({ rating: [], color_mode: [], work_type: [] })

export const VALUE_LABELS = reactive({})

export const NAMES = reactive({ artist: {}, series: {} })

export const tagTranslations = ref({})

export function enumLabel(c) {
  return c.display_zh || c.slug
}

function setEnum(kind, rows) {
  enums[kind] = rows
  for (const c of rows) if (c.display_zh) VALUE_LABELS[c.slug] = c.display_zh
}

/** Restore the state a fresh search page starts from. */
export function resetLabels() {
  for (const k of Object.keys(VALUE_LABELS)) delete VALUE_LABELS[k]
  for (const [kind, rows] of Object.entries(FALLBACK_ENUMS)) setEnum(kind, rows)
  NAMES.artist = {}
  NAMES.series = {}
  tagTranslations.value = {}
}

let namesOf = ''
export async function loadNames(profile) {
  namesOf = profile
  await Promise.all(Object.keys(NAMES).map(async kind => {
    try {
      const rows = await (await fetch(withProfile(`/api/concepts?kind=${kind}`, profile))).json()
      if (Array.isArray(rows) && namesOf === profile) NAMES[kind] = Object.fromEntries(rows.filter(c => c.display).map(c => [c.slug, c.display]))
    } catch {}
  }))
}

export async function loadEnums() {
  await Promise.all(Object.keys(FALLBACK_ENUMS).map(async kind => {
    try {
      const res = await fetch(`/api/concepts?kind=${kind}`)
      const rows = await res.json()
      if (Array.isArray(rows) && rows.length) setEnum(kind, rows)
    } catch {}
  }))
}

export function tr(tag) {
  if (!tag) return ''
  const v = tagTranslations.value[tag]
  if (v && v !== tag && v !== tag.replace(/_/g, ' ')) return v
  return tag.replace(/_/g, ' ')
}

export function label(key, value) {
  return NAMES[key]?.[value] || VALUE_LABELS[value] || (SECTIONS.find(s => s.key === key)?.tagLike ? tr(value) : value)
}

export function coverUrl(work, w = 480) {
  return `/api/cover?path=${encodeURIComponent(work.folder_path)}&w=${w}`
}

export function displaySeries(work) {
  return work?.series_display || work?.series || ''
}

export function displayArtist(work) {
  return work?.artist_display || work?.artist || ''
}

export function colorClass(m) {
  return m === 'full_color' ? 'badge-color' : m === 'grayscale' ? 'badge-gray' : 'badge-partial'
}

export function ratingClass(r) {
  return `rating-${r}`
}

export function topTags(tags, n = 6) {
  const seen = new Set()
  const out = []
  for (const tag of Object.keys(tags || {})) {
    const label = tr(tag)
    if (seen.has(label)) continue
    seen.add(label)
    out.push(tag)
    if (out.length >= n) break
  }
  return out
}

export function formatDuration(seconds) {
  const total = Math.round(seconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = total % 60
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
    : `${m}:${String(sec).padStart(2, '0')}`
}

export function formatBytes(b) {
  if (b == null) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  while (b >= 1024 && i < units.length - 1) { b /= 1024; i++ }
  return `${b.toFixed(i ? 1 : 0)} ${units[i]}`
}
