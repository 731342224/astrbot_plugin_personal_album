import React, { useCallback, useEffect, useRef, useState } from 'react'
import { albumClient } from './bridge'
import { FloatingActionBar } from './components/FloatingActionBar'
import { HeaderBar } from './components/HeaderBar'
import { PhotoGrid } from './components/PhotoGrid'
import { PhotoLightbox } from './components/PhotoLightbox'
import { AlbumStats, PhotoItem, PhotoStatus, ReindexState, SearchDebugResponse } from './types'

export const App: React.FC = () => {
  const [ready, setReady] = useState(false)
  const [activeStatus, setActiveStatus] = useState<PhotoStatus>('saved')
  const [stats, setStats] = useState<AlbumStats | null>(null)
  const [photos, setPhotos] = useState<PhotoItem[]>([])
  const [loading, setLoading] = useState(true)
  const [page, setPage] = useState(1)
  const [hasMore, setHasMore] = useState(false)

  const [searchQuery, setSearchQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [searchMode, setSearchMode] = useState<'local' | 'semantic'>('local')
  const [semanticResult, setSemanticResult] = useState<SearchDebugResponse | null>(null)

  const [selectedSession, setSelectedSession] = useState('')
  const [selectedTag, setSelectedTag] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [uploading, setUploading] = useState(false)

  const [selectionMode, setSelectionMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [batchBusy, setBatchBusy] = useState(false)

  const [lightboxPhoto, setLightboxPhoto] = useState<PhotoItem | null>(null)
  const [reindexState, setReindexState] = useState<ReindexState | null>(null)
  const [toast, setToast] = useState<string | null>(null)

  const pollTimerRef = useRef<number | null>(null)

  const showToast = useCallback((msg: string) => {
    setToast(msg)
    window.setTimeout(() => {
      setToast((prev) => (prev === msg ? null : prev))
    }, 2600)
  }, [])

  useEffect(() => {
    albumClient
      .init((ctx) => {
        if (ctx.sessionId && typeof ctx.sessionId === 'string') {
          setSelectedSession((prev) => prev || ctx.sessionId || '')
        }
      })
      .then(() => setReady(true))
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchQuery)
    }, 220)
    return () => window.clearTimeout(timer)
  }, [searchQuery])

  const fetchStats = useCallback(async () => {
    try {
      const s = await albumClient.getStats()
      setStats(s)
      setReindexState(s.reindex)
    } catch (err) {
      console.error('Failed to load stats:', err)
    }
  }, [])

  const fetchPhotos = useCallback(
    async (targetPage = 1, append = false) => {
      setLoading(true)
      try {
        const res = await albumClient.listPhotos({
          status: activeStatus,
          session_id: selectedSession || undefined,
          tag: selectedTag || undefined,
          date_from: dateFrom || undefined,
          date_to: dateTo || undefined,
          q: searchMode === 'local' && debouncedQuery ? debouncedQuery : undefined,
          page: targetPage,
          page_size: 60,
        })
        setPhotos((prev) => (append ? [...prev, ...res.items] : res.items))
        setPage(res.page)
        setHasMore(res.has_more)
      } catch (err) {
        console.error('Failed to list photos:', err)
        showToast('加载照片失败，请检查后端连接')
      } finally {
        setLoading(false)
      }
    },
    [activeStatus, selectedSession, selectedTag, dateFrom, dateTo, searchMode, debouncedQuery, showToast],
  )

  useEffect(() => {
    if (!ready) return
    fetchStats()
  }, [ready, fetchStats])

  useEffect(() => {
    if (!ready) return
    if (searchMode === 'semantic' && semanticResult !== null) {
      return
    }
    fetchPhotos(1, false)
  }, [ready, searchMode, semanticResult, fetchPhotos])

  const handleSearchModeChange = (mode: 'local' | 'semantic') => {
    setSearchMode(mode)
    if (mode === 'local') {
      setSemanticResult(null)
    }
  }

  const handleSubmitSemanticSearch = async () => {
    setLoading(true)
    try {
      const res = await albumClient.searchDebug({
        query: searchQuery,
        session_id: selectedSession || undefined,
        limit: 18,
      })
      setSemanticResult(res)
      setPhotos(res.items)
      setHasMore(false)
    } catch (err) {
      console.error('Semantic search failed:', err)
      showToast('语义检索失败')
    } finally {
      setLoading(false)
    }
  }

  const stopReindexPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  useEffect(() => () => stopReindexPolling(), [stopReindexPolling])

  const handleStartReindex = async (force = false) => {
    try {
      const res = await albumClient.startReindex({ force })
      if (res.reason === 'no_embedding_provider') {
        showToast('未检测到可用的 Embedding 提供商')
        return
      }
      if (res.state) setReindexState(res.state)
      if (res.started) {
        showToast('已启动后台向量补建')
        stopReindexPolling()
        pollTimerRef.current = window.setInterval(async () => {
          try {
            const st = await albumClient.getReindexState()
            setReindexState(st)
            if (!st.running) {
              stopReindexPolling()
              await fetchStats()
              if (searchMode === 'local') {
                await fetchPhotos(1, false)
              }
              showToast(`向量索引完成：成功 ${st.succeeded}，失败 ${st.failed}`)
            }
          } catch {
            stopReindexPolling()
          }
        }, 1200)
      } else {
        await fetchStats()
      }
    } catch {
      showToast('启动向量索引失败')
    }
  }

  const handleStatusChange = (status: PhotoStatus) => {
    setActiveStatus(status)
    setSelectedIds(new Set())
    setSelectionMode(false)
    setSemanticResult(null)
    if (searchMode === 'semantic') {
      setSearchMode('local')
    }
  }

  const handleToggleSelect = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      if (next.size > 0 && !selectionMode) setSelectionMode(true)
      return next
    })
  }

  const handleQuickPromote = async (id: number) => {
    try {
      const res = await albumClient.promotePhoto(id)
      showToast(res.deduplicated ? '相册已有同图，已自动去重合并' : '已收入私人相册')
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
    } catch {
      showToast('转正失败')
    }
  }

  const handleQuickRestore = async (id: number) => {
    try {
      await albumClient.restorePhoto(id)
      showToast('已恢复至私人相册')
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
    } catch {
      showToast('恢复失败')
    }
  }

  const handleBatchRestore = async () => {
    if (selectedIds.size === 0) return
    setBatchBusy(true)
    try {
      for (const id of selectedIds) {
        await albumClient.restorePhoto(id)
      }
      showToast(`已恢复 ${selectedIds.size} 张照片至相册`)
      setSelectedIds(new Set())
      setSelectionMode(false)
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
    } catch {
      showToast('部分照片恢复失败')
    } finally {
      setBatchBusy(false)
    }
  }

  const handleBatchPromote = async () => {
    if (selectedIds.size === 0) return
    setBatchBusy(true)
    try {
      for (const id of selectedIds) {
        await albumClient.promotePhoto(id)
      }
      showToast(`已将 ${selectedIds.size} 张照片收入相册`)
      setSelectedIds(new Set())
      setSelectionMode(false)
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
    } catch {
      showToast('部分照片转正失败')
    } finally {
      setBatchBusy(false)
    }
  }

  const handleBatchDelete = async () => {
    if (selectedIds.size === 0) return
    setBatchBusy(true)
    try {
      const res = await albumClient.batchDelete(Array.from(selectedIds))
      showToast(`已删除 ${res.deleted_count} 张照片`)
      setSelectedIds(new Set())
      setSelectionMode(false)
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
    } catch {
      showToast('批量删除失败')
    } finally {
      setBatchBusy(false)
    }
  }

  const handleLightboxPromote = async (
    id: number,
    payload: { description: string; context: string; tags: string },
  ) => {
    const res = await albumClient.promotePhoto(id, payload)
    showToast(res.deduplicated ? '相册已有同图，已合并' : '已收入私人相册')
    setLightboxPhoto(null)
    await Promise.all([fetchStats(), fetchPhotos(1, false)])
  }

  const handleLightboxRestore = async (id: number) => {
    await albumClient.restorePhoto(id)
    showToast('已恢复至私人相册')
    setLightboxPhoto(null)
    await Promise.all([fetchStats(), fetchPhotos(1, false)])
  }

  const handleLightboxSaveMeta = async (
    id: number,
    payload: { description: string; context: string; tags: string },
  ) => {
    const res = await albumClient.updatePhoto(id, payload)
    setPhotos((prev) => prev.map((p) => (p.id === id ? res.item : p)))
    setLightboxPhoto(res.item)
    await fetchStats()
  }

  const handleLightboxDelete = async (id: number) => {
    await albumClient.batchDelete([id])
    setLightboxPhoto(null)
    showToast('已永久删除')
    await Promise.all([fetchStats(), fetchPhotos(1, false)])
  }

  const handleRetryEmbed = async (id: number) => {
    const res = await albumClient.startReindex({ photo_id: id })
    showToast(res.ok ? '向量索引已更新' : '向量更新失败，请检查模型配置')
    await fetchStats()
    if (searchMode === 'local') {
      const list = await albumClient.listPhotos({
        status: activeStatus,
        session_id: selectedSession || undefined,
        tag: selectedTag || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        q: debouncedQuery || undefined,
        page: 1,
        page_size: 60,
      })
      setPhotos(list.items)
      const updated = list.items.find((p) => p.id === id)
      if (updated) setLightboxPhoto(updated)
    }
  }

  const handleTriggerCleanup = async () => {
    try {
      const res = await albumClient.triggerCleanup()
      showToast(`清理完成：忽略 ${res.ignored} 条，彻底清除 ${res.purged} 条`)
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
    } catch {
      showToast('清理过期记录失败')
    }
  }

  const handleUploadFile = async (file: File) => {
    setUploading(true)
    try {
      const res = await albumClient.uploadPhoto(file)
      showToast(res.deduplicated ? '相册已有同图，已打开已有记录' : '已上传至私人相册，可补充描述')
      if (activeStatus !== 'saved') {
        setActiveStatus('saved')
      }
      await Promise.all([fetchStats(), fetchPhotos(1, false)])
      setLightboxPhoto(res.item)
    } catch {
      showToast('上传失败，请检查文件格式与体积限制')
    } finally {
      setUploading(false)
    }
  }

  const currentIdx = lightboxPhoto
    ? photos.findIndex((p) => p.id === lightboxPhoto.id)
    : -1

  return (
    <div className="min-h-screen bg-album-bg text-album-text">
      <HeaderBar
        activeStatus={activeStatus}
        onStatusChange={handleStatusChange}
        stats={stats}
        searchQuery={searchQuery}
        onSearchQueryChange={(val) => {
          setSearchQuery(val)
          if (!val && semanticResult !== null) {
            setSemanticResult(null)
          }
        }}
        searchMode={searchMode}
        onSearchModeChange={handleSearchModeChange}
        onSubmitSemanticSearch={handleSubmitSemanticSearch}
        selectedSession={selectedSession}
        onSessionChange={setSelectedSession}
        selectedTag={selectedTag}
        onClearTag={() => setSelectedTag('')}
        dateFrom={dateFrom}
        dateTo={dateTo}
        onDateChange={(from, to) => {
          setDateFrom(from)
          setDateTo(to)
        }}
        selectionMode={selectionMode}
        onToggleSelectionMode={() => {
          setSelectionMode((prev) => {
            if (prev) setSelectedIds(new Set())
            return !prev
          })
        }}
        reindexState={reindexState}
        onStartReindex={handleStartReindex}
        onTriggerCleanup={handleTriggerCleanup}
        onUploadFile={handleUploadFile}
        uploading={uploading}
        isMockMode={albumClient.isMockMode()}
        onToggleMockTheme={() => albumClient.toggleMockTheme()}
      />

      <PhotoGrid
        photos={photos}
        loading={loading}
        activeStatus={activeStatus}
        hasFilter={Boolean(searchQuery || selectedSession || selectedTag || dateFrom || dateTo)}
        selectionMode={selectionMode}
        selectedIds={selectedIds}
        onToggleSelect={handleToggleSelect}
        onOpenPhoto={setLightboxPhoto}
        onQuickPromote={handleQuickPromote}
        onQuickRestore={handleQuickRestore}
        onResetFilters={() => {
          setSearchQuery('')
          setDebouncedQuery('')
          setSelectedSession('')
          setSelectedTag('')
          setDateFrom('')
          setDateTo('')
          setSemanticResult(null)
          setSearchMode('local')
        }}
        hasMore={hasMore}
        onLoadMore={() => fetchPhotos(page + 1, true)}
        semanticResult={semanticResult}
        onSelectTag={setSelectedTag}
        topTags={stats?.top_tags ?? []}
        selectedTag={selectedTag}
      />

      <FloatingActionBar
        selectedCount={selectedIds.size}
        activeStatus={activeStatus}
        busy={batchBusy}
        onBatchPromote={handleBatchPromote}
        onBatchRestore={handleBatchRestore}
        onBatchDelete={handleBatchDelete}
        onCancel={() => {
          setSelectedIds(new Set())
          setSelectionMode(false)
        }}
      />

      <PhotoLightbox
        photo={lightboxPhoto}
        hasPrev={currentIdx > 0}
        hasNext={currentIdx >= 0 && currentIdx < photos.length - 1}
        onPrev={() => {
          if (currentIdx > 0) setLightboxPhoto(photos[currentIdx - 1])
        }}
        onNext={() => {
          if (currentIdx >= 0 && currentIdx < photos.length - 1) {
            setLightboxPhoto(photos[currentIdx + 1])
          }
        }}
        onClose={() => setLightboxPhoto(null)}
        onPromote={handleLightboxPromote}
        onRestore={handleLightboxRestore}
        onSaveMeta={handleLightboxSaveMeta}
        onDelete={handleLightboxDelete}
        onRetryEmbed={handleRetryEmbed}
      />

      {toast && (
        <div className="fixed top-16 right-4 z-50 px-3.5 py-2 rounded-xl border border-album-border bg-album-surface/95 backdrop-blur-md shadow-lg text-xs font-medium text-album-text">
          {toast}
        </div>
      )}
    </div>
  )
}

export default App
