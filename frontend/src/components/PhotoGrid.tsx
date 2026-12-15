import React, { useMemo } from 'react'
import { AlertTriangle, Sparkles } from 'lucide-react'
import { PhotoItem, PhotoStatus, SearchDebugResponse } from '../types'
import { EmptyState } from './EmptyState'
import { PhotoCard } from './PhotoCard'

interface PhotoGridProps {
  photos: PhotoItem[]
  loading: boolean
  activeStatus: PhotoStatus
  hasFilter: boolean
  selectionMode: boolean
  selectedIds: Set<number>
  onToggleSelect: (id: number) => void
  onOpenPhoto: (photo: PhotoItem) => void
  onQuickPromote: (id: number) => void
  onQuickRestore: (id: number) => void
  onResetFilters: () => void
  hasMore: boolean
  onLoadMore: () => void
  semanticResult: SearchDebugResponse | null
  onSelectTag?: (tag: string) => void
  topTags?: Array<{ tag: string; count: number }>
  selectedTag?: string
}

function getMonthKey(iso: string | null): string {
  if (!iso) return '未知时间'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '未知时间'
  return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月`
}

export const PhotoGrid: React.FC<PhotoGridProps> = ({
  photos,
  loading,
  activeStatus,
  hasFilter,
  selectionMode,
  selectedIds,
  onToggleSelect,
  onOpenPhoto,
  onQuickPromote,
  onQuickRestore,
  onResetFilters,
  hasMore,
  onLoadMore,
  semanticResult,
  onSelectTag,
  topTags = [],
  selectedTag = '',
}) => {
  const isSemantic = semanticResult !== null

  const grouped = useMemo(() => {
    if (isSemantic) return []
    const buckets = new Map<string, PhotoItem[]>()
    for (const p of photos) {
      const label = getMonthKey(p.saved_at || p.created_at)
      const arr = buckets.get(label)
      if (arr) arr.push(p)
      else buckets.set(label, [p])
    }
    return Array.from(buckets.entries())
  }, [photos, isSemantic])

  if (loading && photos.length === 0) {
    return (
      <div className="max-w-[1600px] mx-auto px-4 sm:px-6 py-6 grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3">
        {Array.from({ length: 12 }).map((_, idx) => (
          <div
            key={idx}
            className="aspect-square rounded-xl border border-album-border album-skeleton"
          />
        ))}
      </div>
    )
  }

  return (
    <div className="max-w-[1600px] mx-auto px-4 sm:px-6 py-5 pb-24">
      {/* Quick Tag Ribbon (only on saved tab when not in semantic mode) */}
      {!isSemantic && activeStatus === 'saved' && topTags.length > 0 && onSelectTag && (
        <div className="flex items-center gap-1.5 overflow-x-auto pb-4 no-scrollbar">
          {topTags.slice(0, 14).map((t) => {
            const active = selectedTag === t.tag
            return (
              <button
                key={t.tag}
                type="button"
                onClick={() => onSelectTag(active ? '' : t.tag)}
                className={`px-2.5 py-1 rounded-full text-[11px] whitespace-nowrap border transition-colors ${
                  active
                    ? 'border-album-accent bg-album-accent/10 text-album-accent font-medium'
                    : 'border-album-border bg-album-surface text-album-muted hover:text-album-text'
                }`}
              >
                #{t.tag}
                <span className="ml-1 opacity-65 tabular-nums">{t.count}</span>
              </button>
            )
          })}
        </div>
      )}

      {/* Semantic Retrieval Telemetry Banner */}
      {isSemantic && semanticResult && (
        <div className="mb-5 rounded-xl border border-album-border bg-album-surface px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2.5 flex-wrap">
            <span className="inline-flex items-center gap-1.5 font-medium text-album-accent">
              <Sparkles className="w-3.5 h-3.5" />
              检索调试结果（{semanticResult.items.length} 条）
            </span>
            <span className="px-2 py-0.5 rounded bg-album-elevated text-album-muted">
              Embedding: {semanticResult.embedding_used ? '已启用' : '未启用/纯关键词'}
            </span>
            <span className="px-2 py-0.5 rounded bg-album-elevated text-album-muted">
              Rerank: {semanticResult.rerank_used ? '精排生效' : '未启用'}
            </span>
            {semanticResult.degraded_reason && (
              <span className="inline-flex items-center gap-1 text-amber-500">
                <AlertTriangle className="w-3.5 h-3.5" />
                降级：{semanticResult.degraded_reason}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 text-album-muted tabular-nums font-mono">
            <span>粗排 {semanticResult.coarse_ms}ms</span>
            <span>精排 {semanticResult.rerank_ms}ms</span>
            <span className="text-album-text font-medium">总耗时 {semanticResult.total_ms}ms</span>
          </div>
        </div>
      )}

      {photos.length === 0 ? (
        <EmptyState
          status={activeStatus}
          hasFilter={hasFilter}
          isSemanticMode={isSemantic}
          onResetFilters={onResetFilters}
        />
      ) : isSemantic ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3">
          {photos.map((photo) => (
            <PhotoCard
              key={photo.id}
              photo={photo}
              selectionMode={selectionMode}
              selected={selectedIds.has(photo.id)}
              onToggleSelect={onToggleSelect}
              onOpen={onOpenPhoto}
              showScores
            />
          ))}
        </div>
      ) : (
        <div className="space-y-8">
          {grouped.map(([monthLabel, items]) => (
            <section key={monthLabel}>
              <div
                className="sticky top-[57px] z-20 py-2 mb-2.5 flex items-baseline justify-between backdrop-blur-sm"
                style={{ backgroundColor: 'var(--album-glass)' }}
              >
                <h2 className="text-sm font-semibold tracking-tight text-album-text">
                  {monthLabel}
                </h2>
                <span className="text-xs text-album-muted tabular-nums">{items.length} 张</span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3">
                {items.map((photo) => (
                  <PhotoCard
                    key={photo.id}
                    photo={photo}
                    selectionMode={selectionMode}
                    selected={selectedIds.has(photo.id)}
                    onToggleSelect={onToggleSelect}
                    onOpen={onOpenPhoto}
                    onQuickPromote={onQuickPromote}
                    onQuickRestore={onQuickRestore}
                  />
                ))}
              </div>
            </section>
          ))}

          {hasMore && (
            <div className="pt-4 flex justify-center">
              <button
                type="button"
                onClick={onLoadMore}
                disabled={loading}
                className="px-5 py-2 rounded-full border border-album-border bg-album-surface hover:bg-album-elevated text-xs font-medium text-album-text disabled:opacity-50 transition-colors"
              >
                {loading ? '加载中...' : '加载更多照片'}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
