import { reactive, computed } from 'vue'

const LIST_KEYS = ['collection', 'character', 'copyright', 'language',
                   'color_mode', 'rating', 'work_type']

export const readNear = v => {
  const x = Number(v)
  return x >= 0.5 && x <= 1 ? x : null
}

export const same = (a, b) => JSON.stringify(Object.entries(a).sort())
                           === JSON.stringify(Object.entries(b).sort())

const hrefFor = query => '/search?' + new URLSearchParams(query).toString()

/** Filter state plus its mapping to API params, the URL query and card/facet links. */
export function useSearchUrl({ page, pageSize, similarRef, similarMode, view, checkJob, near, selectedWork, reading }) {
  const f = reactive({
    tags: [],
    notTags: [],
    artist: '',
    series: '',
    title: '',
    character: [],
    copyright: [],
    language: [],
    color_mode: [],
    rating: [],
    work_type: [],
    mode: 'AND',
    sort: 'newest',
    collection: [],
    profile: '',
  })

  function buildParams() {
    const p = new URLSearchParams()
    if (f.tags.length) p.set('q', f.tags.join(','))
    if (f.notTags.length) p.set('exclude', f.notTags.join(','))
    for (const key of ['artist', 'series', 'title']) {
      if (f[key]) p.set(key, f[key])
    }
    for (const key of ['character', 'copyright', 'language', 'color_mode', 'rating', 'work_type']) {
      if (f[key].length) p.set(key, f[key].join(','))
    }
    p.set('mode', f.mode)
    p.set('sort', f.sort)
    if (f.collection.length) p.set('collection', f.collection.join(','))
    if (f.profile) p.set('profile', f.profile)
    p.set('limit', String(pageSize.value))
    p.set('offset', String(page.value * pageSize.value))
    return p
  }

  function toQuery() {
    const p = buildParams()
    p.delete('limit')
    p.delete('offset')
    if (page.value) p.set('page', String(page.value + 1))
    if (similarRef.value) {
      p.set('similar', similarRef.value)
      p.set('simMode', similarMode.value)
    }
    if (view.value !== 'works') p.set('view', view.value)
    if (view.value === 'check' && checkJob.value) p.set('job', String(checkJob.value))
    if (view.value !== 'works') p.set('near', String(near.value))
    if (selectedWork.value) p.set('work', selectedWork.value.folder_path)
    if (reading.value) p.set('read', reading.value.path)
    return Object.fromEntries(p)
  }

  function fromQuery(q) {
    f.tags = q.q ? q.q.split(',') : []
    f.notTags = q.exclude ? q.exclude.split(',') : []
    for (const k of ['artist', 'series', 'title']) f[k] = q[k] || ''
    for (const k of LIST_KEYS) f[k] = q[k] ? q[k].split(',') : []
    f.mode = q.mode || 'AND'
    f.sort = q.sort || 'newest'
    f.profile = q.profile || ''
    page.value = Math.max(0, (Number(q.page) || 1) - 1)
    similarRef.value = q.similar || ''
    similarMode.value = q.simMode || 'similar'
    view.value = ['copies', 'check'].includes(q.view) ? q.view : 'works'
    near.value = readNear(q.near) ?? near.value
    checkJob.value = q.job ? Number(q.job) : checkJob.value
  }

  const baseQuery = computed(toQuery)

  function workHref(work) {
    const q = { ...baseQuery.value, work: work.folder_path }
    delete q.read
    return hrefFor(q)
  }
  function readHref(work) {
    return hrefFor({ ...baseQuery.value, read: work.folder_path })
  }
  function similarHref(work) {
    return hrefFor({ ...baseQuery.value, similar: work.folder_path, simMode: 'similar' })
  }
  function filterHref(dim, value) {
    const q = { ...baseQuery.value }
    if (dim === 'artist' || dim === 'series') q[dim] = value
    else {
      const cur = q[dim] ? q[dim].split(',') : []
      if (!cur.includes(value)) cur.push(value)
      q[dim] = cur.join(',')
    }
    delete q.page
    return hrefFor(q)
  }
  function profileHref(id) {
    const q = { ...baseQuery.value, profile: String(id) }
    delete q.collection
    delete q.page
    return hrefFor(q)
  }

  return { f, buildParams, toQuery, fromQuery, workHref, readHref, similarHref, filterHref, profileHref }
}
