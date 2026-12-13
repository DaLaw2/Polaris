function trigrams(s) {
  const out = new Set()
  for (const w of s.toLowerCase().replace(/[^a-z0-9一-鿿]+/g, ' ').split(' ')) {
    if (!w) continue
    const p = `  ${w} `
    for (let i = 0; i + 3 <= p.length; i++) out.add(p.slice(i, i + 3))
  }
  return out
}

let queryGrams = { key: null, set: new Set() }

function trigramSim(a, b) {
  if (queryGrams.key !== a) queryGrams = { key: a, set: trigrams(a) }
  const ga = queryGrams.set, gb = trigrams(b)
  if (!ga.size || !gb.size) return 0
  let shared = 0
  for (const g of ga) if (gb.has(g)) shared++
  return shared / (ga.size + gb.size - shared)
}

/** Match tier of a vocabulary entry for the lowercased query, or null; 8 is a fuzzy guess. */
export function rank(raw, tag, clean, zh) {
  tag = tag.toLowerCase()
  clean = clean.toLowerCase()
  if (tag === raw || clean === raw) return 0
  if (zh === raw) return 1
  if (tag.startsWith(raw)) return 2
  const words = clean.split(' ')
  if (words.includes(raw)) return 3
  if (words.some(w => w.startsWith(raw))) return 4
  if (zh && zh.startsWith(raw)) return 5
  if (zh && zh.includes(raw)) return 6
  if (clean.includes(raw)) return 7
  if (raw.length >= 4) {
    const near = Math.max(trigramSim(raw, clean), zh ? trigramSim(raw, zh) : 0)
    if (near >= 0.4) return 8
  }
  return null
}

export const CATEGORY_LABEL = {
  artist: '作者', series: '系列', copyright: '作品', character: '角色', general: '標籤',
  language: '語言', color_mode: '色彩', rating: '評級', work_type: '類型', collection: '收藏庫',
  title: '名稱',
}
const ORDER = ['artist', 'series', 'copyright', 'character', 'general',
               'language', 'color_mode', 'rating', 'work_type', 'collection']
const TAG_LIKE = new Set(['copyright', 'character', 'general'])
const LEVEL = [0, 0, 1, 2, 2, 1, 3, 3, 4]
export const LIMIT = 30

export const spaced = value => value.replace(/_/g, ' ')

/** Best match tier of a vocabulary row over its value and aliases, or null. */
function match(raw, row) {
  const zh = row.zh ? row.zh.toLowerCase() : null
  let best = null
  for (const name of [row.value, ...(row.aliases || [])]) {
    const tier = rank(raw, name, spaced(name), zh)
    if (tier !== null && (best === null || tier < best)) best = tier
    if (best === 0) break
  }
  return best
}

/** Dropdown rows for the box text: the best LIMIT vocabulary rows, then the name row. */
export function suggest(vocabulary, text) {
  const trimmed = text.trim()
  const negate = trimmed.startsWith('-')
  const term = (negate ? trimmed.slice(1) : trimmed).trim()
  if (!term) return []
  const raw = term.toLowerCase()
  const scored = []
  for (const row of vocabulary) {
    if (negate && !TAG_LIKE.has(row.category)) continue
    const order = ORDER.indexOf(row.category)
    if (order < 0) continue
    const tier = match(raw, row)
    if (tier === null) continue
    scored.push({ row, tier, level: LEVEL[tier], order })
  }
  scored.sort((a, b) => a.level - b.level || a.order - b.order
    || b.row.works - a.row.works || (a.row.value < b.row.value ? -1 : a.row.value > b.row.value ? 1 : 0))
  const seen = new Set()
  const out = []
  for (const { row, tier } of scored) {
    const key = row.category + '\u0000' + row.value
    if (seen.has(key)) continue
    seen.add(key)
    out.push({ category: row.category, value: row.value, zh: row.zh || null,
               works: row.works, negate, guess: tier === 8 })
    if (out.length >= LIMIT) break
  }
  if (!negate) out.push({ category: 'title', value: term, zh: null, works: null, negate: false, guess: false })
  return out
}
