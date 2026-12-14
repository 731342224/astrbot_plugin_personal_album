import React, { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Database, Eraser, HardDrive, RefreshCw, Sparkles } from 'lucide-react'
import { AlbumStats, ReindexState } from '../types'

interface StatusPopoverProps {
  stats: AlbumStats | null
  reindexState: ReindexState | null
  onStartReindex: (force?: boolean) => void
  onTriggerCleanup: () => void
}

export const StatusPopover: React.FC<StatusPopoverProps> = ({
  stats,
  reindexState,
  onStartReindex,
  onTriggerCleanup,
}) => {
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [])

  const emb = stats?.embedding
  const disk = stats?.disk
  const isRunning = Boolean(reindexState?.running)
  const missingCount = (emb?.pending ?? 0) + (emb?.failed ?? 0)
  const mismatchedCount = emb?.mismatched ?? 0
  const coverage = emb?.coverage_pct ?? 100

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-2 h-8 px-2.5 rounded-lg border border-album-border bg-album-surface hover:bg-album-elevated transition-colors text-xs text-album-text"
        title="存储与向量索引状态"
      >
        <span
          className={`w-1.5 h-1.5 rounded-full ${
            isRunning
              ? 'bg-blue-500 animate-pulse'
              : missingCount > 0 || mismatchedCount > 0
                ? 'bg-amber-500'
                : 'bg-emerald-500'
          }`}
        />
        <span className="tabular-nums font-medium">
          {isRunning && reindexState
            ? `索引 ${reindexState.processed}/${reindexState.total}`
            : `向量 ${coverage}%`}
        </span>
        <span className="text-album-muted hidden sm:inline tabular-nums">
          {disk ? `${disk.total_mb} MB` : '--'}
        </span>
      </button>

      {open && (
        <div className="absolute right-0 mt-2 w-72 rounded-xl border border-album-border bg-album-surface shadow-xl p-3.5 z-50 text-xs">
          <div className="flex items-center justify-between mb-2.5">
            <span className="font-semibold text-album-text flex items-center gap-1.5">
              <Database className="w-3.5 h-3.5 text-album-muted" />
              索引与存储状态
            </span>
            {stats?.config.rerank_enabled && (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-500 font-medium text-[11px]">
                <Sparkles className="w-3 h-3" />
                Rerank 已启用
              </span>
            )}
          </div>

          {/* Embedding coverage bar */}
          <div className="mb-3">
            <div className="flex items-center justify-between text-album-muted mb-1">
              <span>文本向量覆盖率</span>
              <span className="tabular-nums text-album-text font-medium">
                {emb?.ready ?? 0} / {emb?.total_saved ?? 0} ({coverage}%)
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-album-elevated overflow-hidden">
              <div
                className="h-full bg-album-accent transition-all duration-300"
                style={{ width: `${Math.min(100, Math.max(0, coverage))}%` }}
              />
            </div>
            {missingCount > 0 && (
              <p className="mt-1 text-[11px] text-amber-500 tabular-nums">
                有 {missingCount} 张已收藏照片待建立或重试向量索引
              </p>
            )}
            {mismatchedCount > 0 && (
              <p className="mt-1.5 flex items-start gap-1 text-[11px] text-amber-500 leading-snug">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span>
                  检测到 {mismatchedCount} 张照片使用旧模型索引，建议点右侧「全量」重建向量。
                </span>
              </p>
            )}
          </div>

          {/* Disk breakdown */}
          <div className="rounded-lg bg-album-elevated/60 p-2.5 mb-3 space-y-1">
            <div className="flex items-center justify-between text-album-muted">
              <span className="flex items-center gap-1">
                <HardDrive className="w-3 h-3" />
                原图占用
              </span>
              <span className="tabular-nums text-album-text">{disk?.photos_mb ?? 0} MB</span>
            </div>
            <div className="flex items-center justify-between text-album-muted">
              <span>暂存区 / 缩略图</span>
              <span className="tabular-nums text-album-text">
                {disk?.temp_mb ?? 0} / {disk?.thumbs_mb ?? 0} MB
              </span>
            </div>
          </div>

          {isRunning && reindexState && (
            <div className="mb-2.5 text-[11px] text-album-accent tabular-nums">
              正在后台补建：{reindexState.processed} / {reindexState.total}（成功{' '}
              {reindexState.succeeded}，失败 {reindexState.failed}）
            </div>
          )}

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={isRunning}
              onClick={() => onStartReindex(false)}
              className="flex-1 flex items-center justify-center gap-1.5 h-8 rounded-lg bg-album-accent text-album-onAccent font-medium hover:opacity-90 disabled:opacity-50 transition-opacity"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isRunning ? 'animate-spin' : ''}`} />
              {isRunning ? '索引构建中...' : '补建缺失索引'}
            </button>
            <button
              type="button"
              disabled={isRunning}
              onClick={() => onStartReindex(true)}
              className="px-2.5 h-8 rounded-lg border border-album-border text-album-muted hover:text-album-text hover:bg-album-elevated disabled:opacity-50 transition-colors"
              title="强制重建全部已收藏照片的向量（同时刷新时区卡片）"
            >
              全量
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              onTriggerCleanup()
              setOpen(false)
            }}
            className="mt-2 w-full h-7 rounded-lg border border-album-border text-album-muted hover:text-album-text hover:bg-album-elevated flex items-center justify-center gap-1.5 transition-colors"
          >
            <Eraser className="w-3 h-3" />
            立即清理过期暂存/忽略记录
          </button>
        </div>
      )}
    </div>
  )
}
