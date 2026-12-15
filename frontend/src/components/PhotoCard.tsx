import React, { useEffect, useRef, useState } from 'react'
import { Check, Clock, Plus, RotateCcw, Sparkles } from 'lucide-react'
import { albumClient } from '../bridge'
import { PhotoItem } from '../types'

interface PhotoCardProps {
  photo: PhotoItem
  selectionMode: boolean
  selected: boolean
  onToggleSelect: (id: number) => void
  onOpen: (photo: PhotoItem) => void
  onQuickPromote?: (id: number) => void
  onQuickRestore?: (id: number) => void
  showScores?: boolean
}

function formatRemainingMinutes(expiresAt: string | null): string {
  if (!expiresAt) return '暂存中'
  const diffMs = new Date(expiresAt).getTime() - Date.now()
  if (Number.isNaN(diffMs) || diffMs <= 0) return '即将过期'
  const mins = Math.ceil(diffMs / 60000)
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60)
    return `暂存 ${hrs}h${mins % 60}m`
  }
  return `暂存 ${mins}m`
}

function formatShortDate(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
}

export const PhotoCard: React.FC<PhotoCardProps> = ({
  photo,
  selectionMode,
  selected,
  onToggleSelect,
  onOpen,
  onQuickPromote,
  onQuickRestore,
  showScores = false,
}) => {
  const cardRef = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(false)
  const [thumbUrl, setThumbUrl] = useState<string | null>(null)
  const [imgLoaded, setImgLoaded] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)
  const [, setTick] = useState(0)

  useEffect(() => {
    if (photo.status !== 'buffered') return
    const timer = window.setInterval(() => setTick((n) => n + 1), 30000)
    return () => window.clearInterval(timer)
  }, [photo.status])

  useEffect(() => {
    const el = cardRef.current
    if (!el) return
    if (typeof IntersectionObserver === 'undefined') {
      setVisible(true)
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true)
          observer.disconnect()
        }
      },
      { rootMargin: '220px' },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!visible) return
    let cancelled = false
    albumClient.loadThumbUrl(photo.id).then((url) => {
      if (cancelled) return
      if (url) {
        setThumbUrl(url)
      } else {
        setLoadFailed(true)
      }
    })
    return () => {
      cancelled = true
    }
  }, [visible, photo.id])

  const handleClick = () => {
    if (selectionMode) {
      onToggleSelect(photo.id)
    } else {
      onOpen(photo)
    }
  }

  const displayDate = formatShortDate(photo.saved_at || photo.created_at)
  const needsEmbeddingBadge =
    photo.status === 'saved' &&
    (photo.embedding_status === 'pending' || photo.embedding_status === 'failed')

  return (
    <div
      ref={cardRef}
      onClick={handleClick}
      className={`group relative aspect-square rounded-xl overflow-hidden border bg-album-surface cursor-pointer transition-all duration-200 select-none ${
        selected
          ? 'border-album-accent ring-2 ring-album-accent/40'
          : 'border-album-border hover:border-album-text/20'
      }`}
    >
      {/* Skeleton Shimmer */}
      {!imgLoaded && !loadFailed && <div className="absolute inset-0 album-skeleton" />}

      {loadFailed && (
        <div className="absolute inset-0 flex flex-col items-center justify-center text-album-muted text-[11px] px-2 text-center">
          <span>缩略图不可用</span>
          <span className="font-mono mt-0.5 opacity-70">{photo.photo_id}</span>
        </div>
      )}

      {thumbUrl && (
        <img
          src={thumbUrl}
          alt={photo.description || photo.photo_id}
          onLoad={() => setImgLoaded(true)}
          onError={() => setLoadFailed(true)}
          className={`w-full h-full object-cover transition-all duration-300 group-hover:scale-[1.03] ${
            imgLoaded ? 'opacity-100' : 'opacity-0'
          }`}
          loading="lazy"
          decoding="async"
        />
      )}

      {/* Top Left Badge: Buffered TTL / Slot / Embedding Status */}
      <div className="absolute top-2 left-2 flex items-center gap-1.5 pointer-events-none">
        {photo.status === 'buffered' && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/90 text-white text-[10px] font-medium shadow-sm tabular-nums backdrop-blur-sm">
            <Clock className="w-2.5 h-2.5" />
            {formatRemainingMinutes(photo.expires_at)}
          </span>
        )}
        {photo.status === 'ignored' && (
          <span className="inline-flex items-center px-2 py-0.5 rounded-full bg-black/55 text-white/90 text-[10px] font-medium backdrop-blur-sm">
            已忽略
          </span>
        )}
        {photo.status === 'deleted' && (
          <span className="inline-flex items-center px-2 py-0.5 rounded-full bg-red-500/85 text-white text-[10px] font-medium backdrop-blur-sm">
            回收站
          </span>
        )}
        {needsEmbeddingBadge && (
          <span
            className={`w-2 h-2 rounded-full ring-2 ring-white/80 ${
              photo.embedding_status === 'failed' ? 'bg-red-500' : 'bg-amber-400'
            }`}
            title={
              photo.embedding_status === 'failed'
                ? '向量索引失败，可在详情中重试'
                : '等待建立向量索引'
            }
          />
        )}
      </div>

      {/* Top Right: Multi-select Checkbox or Quick Promote */}
      <div className="absolute top-2 right-2 flex items-center gap-1.5">
        {selectionMode ? (
          <span
            className={`w-5 h-5 rounded-full flex items-center justify-center border transition-colors ${
              selected
                ? 'bg-album-accent border-album-accent text-album-onAccent'
                : 'bg-black/35 border-white/70 text-transparent group-hover:border-white'
            }`}
          >
            <Check className="w-3 h-3" />
          </span>
        ) : (
          <>
            {photo.status === 'buffered' && onQuickPromote && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  onQuickPromote(photo.id)
                }}
                className="opacity-0 group-hover:opacity-100 transition-opacity inline-flex items-center gap-1 px-2 py-1 rounded-full bg-black/65 hover:bg-album-accent text-white text-[11px] font-medium backdrop-blur-sm"
                title="一键收入私人相册"
              >
                <Plus className="w-3 h-3" />
                <span>收入相册</span>
              </button>
            )}
            {photo.status === 'deleted' && onQuickRestore && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  onQuickRestore(photo.id)
                }}
                className="opacity-0 group-hover:opacity-100 transition-opacity inline-flex items-center gap-1 px-2 py-1 rounded-full bg-black/65 hover:bg-emerald-600 text-white text-[11px] font-medium backdrop-blur-sm"
                title="恢复至私人相册"
              >
                <RotateCcw className="w-3 h-3" />
                <span>恢复</span>
              </button>
            )}
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                onToggleSelect(photo.id)
              }}
              className="opacity-0 group-hover:opacity-100 transition-opacity w-5 h-5 rounded-full bg-black/35 hover:bg-black/60 border border-white/60 text-white flex items-center justify-center"
              title="选中"
            >
              <Check className="w-3 h-3 opacity-80" />
            </button>
          </>
        )}
      </div>

      {/* Score Pill in Semantic Search Debug Mode */}
      {showScores && photo.scores && (
        <div className="absolute bottom-2 left-2 right-2 flex items-center justify-between gap-1 px-2 py-1 rounded-lg bg-black/70 backdrop-blur-sm text-white text-[10px] tabular-nums pointer-events-none">
          <span className="inline-flex items-center gap-1 font-semibold text-emerald-300">
            <Sparkles className="w-2.5 h-2.5" />
            {photo.scores.final_score.toFixed(3)}
          </span>
          <span className="text-white/75 truncate">
            {photo.scores.rerank_score !== null
              ? `RR ${photo.scores.rerank_score.toFixed(2)}`
              : photo.scores.vector_score !== null
                ? `Vec ${photo.scores.vector_score.toFixed(2)}`
                : `KW ${photo.scores.keyword_score.toFixed(2)}`}
          </span>
        </div>
      )}

      {/* Hover Gradient Caption */}
      {!showScores && (
        <div className="pointer-events-none absolute inset-x-0 bottom-0 p-2.5 pt-8 bg-gradient-to-t from-black/75 via-black/35 to-transparent opacity-0 group-hover:opacity-100 transition-opacity duration-200">
          <p className="text-[11px] leading-snug text-white line-clamp-2 font-medium">
            {photo.description || (photo.status === 'buffered' ? `槽位 #${photo.slot_num ?? '-'}` : '暂无描述')}
          </p>
          <div className="mt-1 flex items-center justify-between text-[10px] text-white/75 tabular-nums">
            <span>{displayDate}</span>
            <span className="font-mono">{photo.photo_id}</span>
          </div>
        </div>
      )}
    </div>
  )
}
