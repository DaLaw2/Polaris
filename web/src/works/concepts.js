import { api, withProfile } from '../api'

const cache = new Map()

const url = (kind, profile) => withProfile(`/api/concepts?kind=${kind}`, profile)

export function concepts(kind, profile) {
  const key = url(kind, profile)
  if (!cache.has(key)) {
    const p = api(key)
    p.catch(() => cache.delete(key))
    cache.set(key, p)
  }
  return cache.get(key)
}

export const forget = (kind, profile) => (kind ? cache.delete(url(kind, profile)) : cache.clear())

export const FIELD = {
  artist: '作者', character: '角色', series: '系列', tag: '標籤',
  rating: '分級', color_mode: '色彩', work_type: '類型', language: '語言',
}

export const ENUM = new Set(['rating', 'color_mode', 'work_type'])

export const label = v => v?.display_zh || v?.slug || ''
