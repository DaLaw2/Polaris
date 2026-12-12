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
