import { buildMockStats, MOCK_IMAGES, MOCK_PHOTOS } from './mockData'
import {
  AlbumStats,
  BridgeContext,
  PhotoItem,
  PhotoListResponse,
  PhotoStatus,
  ReindexState,
  SearchDebugResponse,
} from './types'

interface AstrBotBridge {
  ready: () => Promise<BridgeContext>
  getContext?: () => BridgeContext
  onContext?: (cb: (ctx: BridgeContext) => void) => () => void
  apiGet: <T = unknown>(endpoint: string, params?: Record<string, unknown>) => Promise<T>
  apiPost: <T = unknown>(endpoint: string, body?: Record<string, unknown>) => Promise<T>
  upload?: <T = unknown>(endpoint: string, file: File) => Promise<T>
  download?: (endpoint: string, params?: Record<string, unknown>, filename?: string) => Promise<void>
}

declare global {
  interface Window {
    AstrBotPluginView?: AstrBotBridge
    AstrBotPluginPage?: AstrBotBridge
  }
}

function getNativeBridge(): AstrBotBridge | null {
  if (typeof window === 'undefined') return null
  return window.AstrBotPluginView ?? window.AstrBotPluginPage ?? null
}

function unwrapPayload<T>(raw: unknown): T {
  if (raw && typeof raw === 'object' && 'data' in raw && Object.keys(raw as object).length <= 3) {
    const maybeWrapped = raw as { data?: T; status?: number }
    if (maybeWrapped.data !== undefined && (maybeWrapped.status !== undefined || 'code' in raw)) {
      return maybeWrapped.data
    }
  }
  return raw as T
}

function applyThemeFromContext(ctx?: BridgeContext): void {
  if (typeof document === 'undefined') return
  const html = document.documentElement
  const current = html.getAttribute('data-theme')
  if (ctx?.theme === 'dark' || ctx?.theme === 'light') {
    html.setAttribute('data-theme', ctx.theme)
  } else if (!current) {
    const prefersDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches
    html.setAttribute('data-theme', prefersDark ? 'dark' : 'light')
  }
  if (ctx?.locale) {
    html.lang = String(ctx.locale)
  }
}

// Local LRU caches with separate limits for thumbs vs heavy originals
const MAX_THUMB_CACHE = 320
const MAX_ORIGINAL_CACHE = 24
const thumbCache = new Map<number, string>()
const originalCache = new Map<number, string>()
const pendingThumbRequests = new Map<number, Promise<string | null>>()

// Concurrency limiter (max 6 concurrent thumbnail API fetches)
const MAX_CONCURRENT = 6
let activeCount = 0
const waitQueue: Array<() => void> = []

async function withConcurrencyLimit<T>(fn: () => Promise<T>): Promise<T> {
  if (activeCount >= MAX_CONCURRENT) {
    await new Promise<void>((resolve) => waitQueue.push(resolve))
  }
  activeCount += 1
  try {
    return await fn()
  } finally {
    activeCount -= 1
    const next = waitQueue.shift()
    if (next) next()
  }
}

function setLru(cache: Map<number, string>, key: number, value: string, maxItems: number): void {
  if (cache.has(key)) {
    cache.delete(key)
  }
  cache.set(key, value)
  if (cache.size > maxItems) {
    const oldest = cache.keys().next().value
    if (oldest !== undefined) {
      const oldUrl = cache.get(oldest)
      cache.delete(oldest)
      if (oldUrl && oldUrl.startsWith('blob:')) {
        URL.revokeObjectURL(oldUrl)
      }
    }
  }
}

function evictFromCaches(ids: number[]): void {
  for (const id of ids) {
    for (const cache of [thumbCache, originalCache]) {
      const url = cache.get(id)
      if (url) {
        cache.delete(id)
        if (url.startsWith('blob:')) {
          URL.revokeObjectURL(url)
        }
      }
    }
  }
}

function extractFileExt(filePath: string | null | undefined, fallback = '.jpg'): string {
  if (!filePath) return fallback
  const match = /\.[a-zA-Z0-9]{2,5}$/.exec(filePath.trim())
  return match ? match[0].toLowerCase() : fallback
}

function dataUrlToDisplayUrl(dataUrl: string): string {
  if (!dataUrl.startsWith('data:') || !dataUrl.includes(';base64,')) {
    return dataUrl
  }
  try {
    const [header, b64] = dataUrl.split(',', 2)
    const mime = header.slice(5).split(';')[0] || 'image/webp'
    const binary = atob(b64)
    const len = binary.length
    const bytes = new Uint8Array(len)
    for (let i = 0; i < len; i += 1) {
      bytes[i] = binary.charCodeAt(i)
    }
    const blob = new Blob([bytes], { type: mime })
    return URL.createObjectURL(blob)
  } catch {
    return dataUrl
  }
}

// Mutable mock store when running standalone via `npm run dev`
let mockPhotos: PhotoItem[] = MOCK_PHOTOS.map((p) => ({ ...p }))
let mockMode = false

class AlbumClient {
  private bridge: AstrBotBridge | null = null
  private readyPromise: Promise<BridgeContext> | null = null

  isMockMode(): boolean {
    return mockMode
  }

  async init(onContextChange?: (ctx: BridgeContext) => void): Promise<BridgeContext> {
    if (!this.readyPromise) {
      this.bridge = getNativeBridge()
      if (!this.bridge) {
        mockMode = true
        applyThemeFromContext()
        this.readyPromise = Promise.resolve({ theme: 'light', locale: 'zh-CN' })
      } else {
        mockMode = false
        this.readyPromise = this.bridge.ready().then((ctx) => {
          applyThemeFromContext(ctx)
          return ctx || {}
        })
      }
    }
    const ctx = await this.readyPromise
    if (this.bridge?.onContext && onContextChange) {
      this.bridge.onContext((nextCtx) => {
        applyThemeFromContext(nextCtx)
        onContextChange(nextCtx)
      })
    }
    return ctx
  }

  toggleMockTheme(): 'light' | 'dark' {
    const html = document.documentElement
    const next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark'
    html.setAttribute('data-theme', next)
    return next
  }

  async getStats(): Promise<AlbumStats> {
    if (mockMode || !this.bridge) {
      return buildMockStats(mockPhotos)
    }
    const res = await this.bridge.apiGet<AlbumStats>('stats')
    return unwrapPayload<AlbumStats>(res)
  }

  async listPhotos(params: {
    status: PhotoStatus | 'all'
    session_id?: string
    tag?: string
    date_from?: string
    date_to?: string
    q?: string
    page?: number
    page_size?: number
  }): Promise<PhotoListResponse> {
    if (mockMode || !this.bridge) {
      let filtered = mockPhotos.filter((p) => params.status === 'all' || p.status === params.status)
      if (params.session_id) {
        filtered = filtered.filter((p) => p.session_id === params.session_id)
      }
      if (params.tag) {
        filtered = filtered.filter((p) =>
          p.tags
            .split(',')
            .map((t) => t.trim())
            .includes(params.tag!),
        )
      }
      if (params.date_from) {
        filtered = filtered.filter((p) => (p.saved_at || p.created_at) >= params.date_from!)
      }
      if (params.date_to) {
        const end = params.date_to.length === 10 ? `${params.date_to}T23:59:59Z` : params.date_to
        filtered = filtered.filter((p) => (p.saved_at || p.created_at) <= end)
      }
      if (params.q && params.q.trim()) {
        const needle = params.q.trim().toLowerCase()
        filtered = filtered.filter(
          (p) =>
            p.photo_id.toLowerCase().includes(needle) ||
            p.description.toLowerCase().includes(needle) ||
            p.context.toLowerCase().includes(needle) ||
            p.tags.toLowerCase().includes(needle),
        )
      }
      const page = params.page ?? 1
      const pageSize = params.page_size ?? 60
      return {
        items: filtered.slice((page - 1) * pageSize, page * pageSize),
        total: filtered.length,
        page,
        page_size: pageSize,
        has_more: page * pageSize < filtered.length,
      }
    }

    const cleanParams: Record<string, unknown> = {
      status: params.status,
      page: params.page ?? 1,
      page_size: params.page_size ?? 60,
    }
    if (params.session_id) cleanParams.session_id = params.session_id
    if (params.tag) cleanParams.tag = params.tag
    if (params.date_from) cleanParams.date_from = params.date_from
    if (params.date_to) cleanParams.date_to = params.date_to
    if (params.q) cleanParams.q = params.q

    const res = await this.bridge.apiGet<PhotoListResponse>('photos', cleanParams)
    return unwrapPayload<PhotoListResponse>(res)
  }

  async searchDebug(payload: {
    query: string
    session_id?: string
    limit?: number
    enable_rerank?: boolean
  }): Promise<SearchDebugResponse> {
    if (mockMode || !this.bridge) {
      const q = payload.query.trim().toLowerCase()
      const saved = mockPhotos.filter(
        (p) => p.status === 'saved' && (!payload.session_id || p.session_id === payload.session_id),
      )
      const scored = saved
        .map((p) => {
          const text = `${p.description} ${p.context} ${p.tags}`.toLowerCase()
          const hit = q ? (text.includes(q) ? 0.88 : q.split('').some((c) => text.includes(c)) ? 0.56 : 0.14) : 1.0
          return {
            ...p,
            scores: {
              keyword_score: Number(hit.toFixed(4)),
              vector_score: Number(Math.min(0.96, hit + 0.06).toFixed(4)),
              coarse_score: Number(Math.min(0.95, hit + 0.04).toFixed(4)),
              rerank_score: payload.enable_rerank !== false ? Number(Math.min(0.99, hit + 0.07).toFixed(4)) : null,
              final_score: Number(Math.min(0.99, hit + 0.07).toFixed(4)),
            },
          }
        })
        .sort((a, b) => (b.scores?.final_score ?? 0) - (a.scores?.final_score ?? 0))

      return {
        items: scored.slice(0, payload.limit ?? 12),
        query: payload.query,
        embedding_used: true,
        rerank_used: payload.enable_rerank !== false,
        degraded_reason: '',
        coarse_ms: 14.2,
        rerank_ms: payload.enable_rerank !== false ? 128.4 : 0,
        total_ms: payload.enable_rerank !== false ? 142.6 : 14.2,
      }
    }

    const res = await this.bridge.apiPost<SearchDebugResponse>('photos/search_debug', payload)
    return unwrapPayload<SearchDebugResponse>(res)
  }

  async promotePhoto(
    id: number,
    payload?: { description?: string; context?: string; tags?: string },
  ): Promise<{ item: PhotoItem; deduplicated: boolean }> {
    if (mockMode || !this.bridge) {
      const target = mockPhotos.find((p) => p.id === id)
      if (!target) throw new Error('Photo not found')
      target.status = 'saved'
      target.source = 'manual'
      target.saved_at = new Date().toISOString()
      target.expires_at = null
      target.description = payload?.description || target.description || '手动收入私人相册的照片'
      target.context = payload?.context || target.context || '由用户在相册面板手动转正收藏'
      target.tags = payload?.tags ?? target.tags
      target.embedding_status = 'ready'
      return { item: { ...target }, deduplicated: false }
    }

    const res = await this.bridge.apiPost<{ item: PhotoItem; deduplicated: boolean }>(
      `photos/${id}/promote`,
      payload ?? {},
    )
    return unwrapPayload(res)
  }

  async restorePhoto(id: number): Promise<{ item: PhotoItem }> {
    if (mockMode || !this.bridge) {
      const target = mockPhotos.find((p) => p.id === id)
      if (!target) throw new Error('Photo not found')
      target.status = 'saved'
      target.deleted_at = null
      target.delete_reason = ''
      return { item: { ...target } }
    }

    const res = await this.bridge.apiPost<{ item: PhotoItem }>(`photos/${id}/restore`, {})
    return unwrapPayload(res)
  }

  async updatePhoto(
    id: number,
    payload: { description: string; context: string; tags: string },
  ): Promise<{ item: PhotoItem }> {
    if (mockMode || !this.bridge) {
      const target = mockPhotos.find((p) => p.id === id)
      if (!target) throw new Error('Photo not found')
      target.description = payload.description
      target.context = payload.context
      target.tags = payload.tags
      target.embedding_status = 'ready'
      return { item: { ...target } }
    }

    const res = await this.bridge.apiPost<{ item: PhotoItem }>(`photos/${id}/update`, payload)
    return unwrapPayload(res)
  }

  async batchDelete(ids: number[]): Promise<{ deleted_count: number; deleted_ids: string[] }> {
    if (mockMode || !this.bridge) {
      const idSet = new Set(ids)
      mockPhotos = mockPhotos.filter((p) => !idSet.has(p.id))
      evictFromCaches(ids)
      return { deleted_count: ids.length, deleted_ids: ids.map((i) => `p_${i}`) }
    }

    const res = await this.bridge.apiPost<{ deleted_count: number; deleted_ids: string[] }>(
      'photos/batch_delete',
      { ids },
    )
    evictFromCaches(ids)
    return unwrapPayload(res)
  }

  async uploadPhoto(file: File): Promise<{ item: PhotoItem; deduplicated: boolean }> {
    if (mockMode || !this.bridge) {
      const newId = Math.max(100, ...mockPhotos.map((p) => p.id)) + 1
      const url = URL.createObjectURL(file)
      MOCK_IMAGES[newId] = url
      const nowIso = new Date().toISOString()
      const item: PhotoItem = {
        id: newId,
        photo_id: `p_${newId}`,
        session_id: 'manual:webui',
        user_id: 'webui',
        status: 'saved',
        slot_num: null,
        sha256: `mock_${newId}_${Date.now()}`,
        file_path: `photos/2026-12/${file.name}`,
        thumb_path: `thumbs/${newId}.webp`,
        width: 1200,
        height: 900,
        file_size: file.size,
        description: '手动上传至私人相册的照片',
        context: '通过控制面板手动上传',
        tags: '',
        source: 'manual',
        embedding_model: 'text-embedding-3-small',
        embedding_status: 'ready',
        created_at: nowIso,
        saved_at: nowIso,
        expires_at: null,
      }
      mockPhotos = [item, ...mockPhotos]
      return { item, deduplicated: false }
    }
    if (!this.bridge.upload) {
      throw new Error('Current AstrBot WebUI bridge does not support file upload')
    }
    const res = await this.bridge.upload<{ item: PhotoItem; deduplicated: boolean }>(
      'photos/upload',
      file,
    )
    return unwrapPayload(res)
  }

  async triggerCleanup(): Promise<{ ignored: number; purged: number }> {
    if (mockMode || !this.bridge) {
      return { ignored: 0, purged: 0 }
    }
    const res = await this.bridge.apiPost<{ ignored: number; purged: number }>('cleanup', {})
    return unwrapPayload(res)
  }

  async startReindex(payload?: { force?: boolean; photo_id?: number }): Promise<{
    started?: boolean
    ok?: boolean
    reason?: string
    state?: ReindexState
  }> {
    if (mockMode || !this.bridge) {
      if (payload?.photo_id) {
        const target = mockPhotos.find((p) => p.id === payload.photo_id)
        if (target) target.embedding_status = 'ready'
        return { ok: true }
      }
      for (const p of mockPhotos) {
        if (p.status === 'saved') p.embedding_status = 'ready'
      }
      return {
        started: true,
        state: {
          running: false,
          total: 2,
          processed: 2,
          succeeded: 2,
          failed: 0,
          started_at: new Date().toISOString(),
          finished_at: new Date().toISOString(),
          last_error: '',
        },
      }
    }

    const res = await this.bridge.apiPost<{
      started?: boolean
      ok?: boolean
      reason?: string
      state?: ReindexState
    }>('reindex', payload ?? {})
    return unwrapPayload(res)
  }

  async getReindexState(): Promise<ReindexState> {
    if (mockMode || !this.bridge) {
      return buildMockStats(mockPhotos).reindex
    }
    const res = await this.bridge.apiGet<{ state: ReindexState }>('reindex')
    const data = unwrapPayload<{ state: ReindexState }>(res)
    return data.state
  }

  async loadThumbUrl(id: number): Promise<string | null> {
    const cached = thumbCache.get(id)
    if (cached) {
      thumbCache.delete(id)
      thumbCache.set(id, cached)
      return cached
    }

    const inflight = pendingThumbRequests.get(id)
    if (inflight) return inflight

    const task = withConcurrencyLimit(async () => {
      if (mockMode || !this.bridge) {
        const mockUrl = MOCK_IMAGES[id] ?? null
        if (mockUrl) setLru(thumbCache, id, mockUrl, MAX_THUMB_CACHE)
        return mockUrl
      }
      try {
        const res = await this.bridge.apiGet<{ data_url?: string }>(`media/thumb/${id}`, {
          encoding: 'data_url',
        })
        const data = unwrapPayload<{ data_url?: string }>(res)
        if (!data?.data_url) return null
        const objUrl = dataUrlToDisplayUrl(data.data_url)
        setLru(thumbCache, id, objUrl, MAX_THUMB_CACHE)
        return objUrl
      } catch {
        return null
      }
    }).finally(() => {
      pendingThumbRequests.delete(id)
    })

    pendingThumbRequests.set(id, task)
    return task
  }

  async loadOriginalUrl(id: number, fallbackThumb = false): Promise<string | null> {
    const cached = originalCache.get(id)
    if (cached) {
      originalCache.delete(id)
      originalCache.set(id, cached)
      return cached
    }

    if (mockMode || !this.bridge) {
      const mockUrl = MOCK_IMAGES[id] ?? null
      if (mockUrl) setLru(originalCache, id, mockUrl, MAX_ORIGINAL_CACHE)
      return mockUrl
    }

    try {
      const params: Record<string, unknown> = { encoding: 'data_url' }
      if (fallbackThumb) params.fallback_thumb = '1'
      const res = await this.bridge.apiGet<{ data_url?: string }>(`media/original/${id}`, params)
      const data = unwrapPayload<{ data_url?: string }>(res)
      if (!data?.data_url) return null
      const objUrl = dataUrlToDisplayUrl(data.data_url)
      setLru(originalCache, id, objUrl, MAX_ORIGINAL_CACHE)
      return objUrl
    } catch {
      return null
    }
  }

  async downloadOriginal(photo: PhotoItem): Promise<void> {
    const ext = extractFileExt(photo.file_path, '.jpg')
    const filename = `${photo.photo_id}${ext}`
    if (mockMode || !this.bridge) {
      const url = MOCK_IMAGES[photo.id]
      if (!url) return
      const a = document.createElement('a')
      a.href = url
      a.download = `${photo.photo_id}${url.startsWith('data:image/svg') ? '.svg' : ext}`
      a.click()
      return
    }
    if (this.bridge.download) {
      await this.bridge.download(`media/original/${photo.id}`, {}, filename)
      return
    }
    const url = await this.loadOriginalUrl(photo.id, false)
    if (url) {
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
    }
  }
}

export const albumClient = new AlbumClient()
