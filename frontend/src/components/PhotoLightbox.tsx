import React, { useEffect, useState } from 'react'
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Download,
  EyeOff,
  Plus,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Trash2,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { albumClient } from '../bridge'
import { PhotoItem } from '../types'

interface PhotoLightboxProps {
  photo: PhotoItem | null
  hasPrev: boolean
  hasNext: boolean
  onPrev: () => void
  onNext: () => void
  onClose: () => void
  onPromote: (id: number, payload: { description: string; context: string; tags: string }) => Promise<void>
  onRestore: (id: number) => Promise<void>
  onSaveMeta: (id: number, payload: { description: string; context: string; tags: string }) => Promise<void>
  onDelete: (id: number) => Promise<void>
  onRetryEmbed: (id: number) => Promise<void>
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function formatDateTime(iso: string | null): string {
  if (!iso) return '--'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { hour12: false })
}

export const PhotoLightbox: React.FC<PhotoLightboxProps> = ({
  photo,
  hasPrev,
  hasNext,
  onPrev,
  onNext,
  onClose,
  onPromote,
  onRestore,
  onSaveMeta,
  onDelete,
  onRetryEmbed,
}) => {
  const [imageUrl, setImageUrl] = useState<string | null>(null)
  const [loadingImg, setLoadingImg] = useState(false)
  const [zoom, setZoom] = useState(1)

  const [description, setDescription] = useState('')
  const [context, setContext] = useState('')
  const [tagsList, setTagsList] = useState<string[]>([])
  const [tagInput, setTagInput] = useState('')
  const [saving, setSaving] = useState(false)
  const [savedToast, setSavedToast] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [showTech, setShowTech] = useState(false)
  const [retryingEmbed, setRetryingEmbed] = useState(false)

  useEffect(() => {
    if (!photo) return
    setDescription(photo.description || '')
    setContext(photo.context || '')
    setTagsList(
      (photo.tags || '')
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean),
    )
    setTagInput('')
    setZoom(1)
    setConfirmDelete(false)
    setSavedToast(false)

    let cancelled = false
    setLoadingImg(true)
    setImageUrl(null)

    const fallbackThumb = photo.status === 'ignored'
    albumClient.loadOriginalUrl(photo.id, fallbackThumb).then(async (url) => {
      if (cancelled) return
      if (url) {
        setImageUrl(url)
        setLoadingImg(false)
      } else {
        const thumb = await albumClient.loadThumbUrl(photo.id)
        if (!cancelled) {
          setImageUrl(thumb)
          setLoadingImg(false)
        }
      }
    })

    return () => {
      cancelled = true
    }
  }, [photo?.id])

  useEffect(() => {
    if (!photo) return
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const isEditing =
        target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')
      if (e.key === 'Escape') {
        onClose()
      } else if (!isEditing && e.key === 'ArrowLeft' && hasPrev) {
        onPrev()
      } else if (!isEditing && e.key === 'ArrowRight' && hasNext) {
        onNext()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [photo, hasPrev, hasNext, onPrev, onNext, onClose])

  if (!photo) return null

  const tagsJoined = tagsList.join(',')
  const isDirty =
    description !== (photo.description || '') ||
    context !== (photo.context || '') ||
    tagsJoined !== (photo.tags || '')

  const handleAddTag = () => {
    const clean = tagInput.trim().replace(/^#/, '')
    if (!clean) return
    if (!tagsList.includes(clean)) {
      setTagsList((prev) => [...prev, clean])
    }
    setTagInput('')
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      await onSaveMeta(photo.id, { description, context, tags: tagsJoined })
      setSavedToast(true)
      setTimeout(() => setSavedToast(false), 1800)
    } finally {
      setSaving(false)
    }
  }

  const handlePromoteClick = async () => {
    setSaving(true)
    try {
      await onPromote(photo.id, { description, context, tags: tagsJoined })
    } finally {
      setSaving(false)
    }
  }

  const handleRetryEmbedClick = async () => {
    setRetryingEmbed(true)
    try {
      await onRetryEmbed(photo.id)
    } finally {
      setRetryingEmbed(false)
    }
  }

  const statusBanner =
    photo.status === 'saved'
      ? {
          icon: <Sparkles className="w-3.5 h-3.5 text-emerald-500" />,
          text: photo.source === 'manual' ? '用户手动转正收藏' : '模型自主判断收藏',
          tone: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20',
        }
      : photo.status === 'buffered'
        ? {
            icon: <Clock className="w-3.5 h-3.5 text-amber-500" />,
            text: `缓冲暂存中 · 槽位 #${photo.slot_num ?? '-'}`,
            tone: 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20',
          }
        : photo.status === 'deleted'
          ? {
              icon: <Trash2 className="w-3.5 h-3.5 text-red-500" />,
              text: photo.delete_reason
                ? `回收站 · 原因：${photo.delete_reason}`
                : '已移入回收站（可一键恢复至相册）',
              tone: 'bg-red-500/10 text-red-600 dark:text-red-400 border-red-500/20',
            }
          : {
              icon: <EyeOff className="w-3.5 h-3.5 text-album-muted" />,
              text: '模型已忽略（仅保留缩略图供核查）',
              tone: 'bg-album-elevated text-album-muted border-album-border',
            }

  return (
    <div
      className="fixed inset-0 z-50 flex bg-black/80 backdrop-blur-md"
      onClick={onClose}
    >
      <div
        className="flex-1 flex flex-col lg:flex-row h-full w-full overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Left Canvas: High-res Photo Viewer */}
        <div className="relative flex-1 flex items-center justify-center overflow-hidden select-none p-4 sm:p-8">
          {/* Top Viewer Controls */}
          <div className="absolute top-4 left-4 right-4 flex items-center justify-between z-10 pointer-events-none">
            <div className="pointer-events-auto inline-flex items-center gap-1 px-2 py-1 rounded-full bg-black/50 backdrop-blur-md text-white text-xs border border-white/10">
              <button
                type="button"
                onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))))}
                className="p-1 hover:text-white/80"
                title="缩小"
              >
                <ZoomOut className="w-3.5 h-3.5" />
              </button>
              <span className="px-1.5 tabular-nums font-mono text-[11px]">
                {Math.round(zoom * 100)}%
              </span>
              <button
                type="button"
                onClick={() => setZoom((z) => Math.min(4, Number((z + 0.25).toFixed(2))))}
                className="p-1 hover:text-white/80"
                title="放大"
              >
                <ZoomIn className="w-3.5 h-3.5" />
              </button>
              {zoom !== 1 && (
                <button
                  type="button"
                  onClick={() => setZoom(1)}
                  className="p-1 hover:text-white/80"
                  title="重置缩放"
                >
                  <RotateCcw className="w-3 h-3" />
                </button>
              )}
            </div>

            <button
              type="button"
              onClick={onClose}
              className="pointer-events-auto lg:hidden w-8 h-8 rounded-full bg-black/50 text-white flex items-center justify-center border border-white/10"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {hasPrev && (
            <button
              type="button"
              onClick={onPrev}
              className="absolute left-3 sm:left-5 top-1/2 -translate-y-1/2 z-10 w-9 h-9 rounded-full bg-black/45 hover:bg-black/70 text-white flex items-center justify-center border border-white/10 transition-colors"
              title="上一张 (←)"
            >
              <ChevronLeft className="w-5 h-5" />
            </button>
          )}

          {hasNext && (
            <button
              type="button"
              onClick={onNext}
              className="absolute right-3 sm:right-5 top-1/2 -translate-y-1/2 z-10 w-9 h-9 rounded-full bg-black/45 hover:bg-black/70 text-white flex items-center justify-center border border-white/10 transition-colors"
              title="下一张 (→)"
            >
              <ChevronRight className="w-5 h-5" />
            </button>
          )}

          <div
            className="w-full h-full flex items-center justify-center overflow-auto"
            onWheel={(e) => {
              if (e.ctrlKey || Math.abs(e.deltaY) > 0) {
                const delta = e.deltaY < 0 ? 0.15 : -0.15
                setZoom((z) => Math.max(0.5, Math.min(4, Number((z + delta).toFixed(2)))))
              }
            }}
          >
            {loadingImg ? (
              <div className="w-64 h-64 rounded-2xl album-skeleton" />
            ) : imageUrl ? (
              <img
                src={imageUrl}
                alt={photo.description || photo.photo_id}
                style={{ transform: `scale(${zoom})`, transition: 'transform 120ms ease-out' }}
                className="max-w-full max-h-full object-contain rounded-lg shadow-2xl"
              />
            ) : (
              <div className="text-white/60 text-xs">无法加载图片文件</div>
            )}
          </div>
        </div>

        {/* Right Panel: 360px Linear-style Inspector */}
        <aside className="w-full lg:w-[360px] h-[46vh] lg:h-full bg-album-surface border-t lg:border-t-0 lg:border-l border-album-border flex flex-col">
          {/* Inspector Header */}
          <div className="px-4 py-3 border-b border-album-border flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-semibold text-album-text">
                {photo.photo_id}
              </span>
              <span className="text-[11px] text-album-muted tabular-nums">
                {photo.width > 0 ? `${photo.width}×${photo.height}` : ''}
              </span>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="hidden lg:flex w-7 h-7 rounded-lg items-center justify-center text-album-muted hover:text-album-text hover:bg-album-elevated transition-colors"
              title="关闭 (Esc)"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Inspector Scroll Body */}
          <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
            {/* Status Banner */}
            <div
              className={`flex items-center gap-2 px-3 py-2 rounded-lg border ${statusBanner.tone}`}
            >
              {statusBanner.icon}
              <span className="font-medium">{statusBanner.text}</span>
            </div>

            {/* Editable Memory Fields */}
            <div className="space-y-3">
              <div>
                <label className="block text-[11px] font-medium text-album-muted mb-1">
                  画面描述
                </label>
                <textarea
                  rows={2}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="描述照片中的主体与细节..."
                  className="w-full px-2.5 py-2 rounded-lg border border-album-border bg-album-bg text-album-text text-xs focus:outline-none focus:ring-2 focus:ring-album-accent/30 resize-none"
                />
              </div>

              <div>
                <label className="block text-[11px] font-medium text-album-muted mb-1">
                  聊天语境
                </label>
                <textarea
                  rows={2}
                  value={context}
                  onChange={(e) => setContext(e.target.value)}
                  placeholder="发这张照片时正在聊什么或情绪如何..."
                  className="w-full px-2.5 py-2 rounded-lg border border-album-border bg-album-bg text-album-text text-xs focus:outline-none focus:ring-2 focus:ring-album-accent/30 resize-none"
                />
              </div>

              <div>
                <label className="block text-[11px] font-medium text-album-muted mb-1.5">
                  记忆标签
                </label>
                <div className="flex flex-wrap gap-1.5 mb-2">
                  {tagsList.map((tag) => (
                    <span
                      key={tag}
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-album-elevated border border-album-border text-album-text text-[11px]"
                    >
                      #{tag}
                      <button
                        type="button"
                        onClick={() => setTagsList((prev) => prev.filter((t) => t !== tag))}
                        className="text-album-muted hover:text-album-text"
                      >
                        <X className="w-2.5 h-2.5" />
                      </button>
                    </span>
                  ))}
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={tagInput}
                    onChange={(e) => setTagInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault()
                        handleAddTag()
                      }
                    }}
                    placeholder="添加标签后回车"
                    className="flex-1 h-7 px-2.5 rounded-lg border border-album-border bg-album-bg text-xs text-album-text focus:outline-none focus:ring-2 focus:ring-album-accent/30"
                  />
                  <button
                    type="button"
                    onClick={handleAddTag}
                    className="h-7 px-2.5 rounded-lg border border-album-border bg-album-elevated text-album-text hover:opacity-80"
                  >
                    添加
                  </button>
                </div>
              </div>

              {photo.status === 'saved' && (isDirty || savedToast) && (
                <button
                  type="button"
                  disabled={saving || !isDirty}
                  onClick={handleSave}
                  className="w-full h-8 rounded-lg bg-album-accent text-album-onAccent font-medium flex items-center justify-center gap-1.5 hover:opacity-90 disabled:opacity-60 transition-opacity"
                >
                  {savedToast ? (
                    <>
                      <Check className="w-3.5 h-3.5" />
                      已保存并刷新向量索引
                    </>
                  ) : saving ? (
                    '保存中...'
                  ) : (
                    '保存修改并刷新向量'
                  )}
                </button>
              )}
            </div>

            {/* Collapsible Technical Metadata */}
            <div className="border-t border-album-border pt-3">
              <button
                type="button"
                onClick={() => setShowTech((v) => !v)}
                className="w-full flex items-center justify-between text-[11px] font-medium text-album-muted hover:text-album-text"
              >
                <span>技术元数据</span>
                {showTech ? (
                  <ChevronUp className="w-3.5 h-3.5" />
                ) : (
                  <ChevronDown className="w-3.5 h-3.5" />
                )}
              </button>

              {showTech && (
                <div className="mt-2.5 space-y-1.5 text-[11px] rounded-lg bg-album-elevated/60 p-2.5">
                  <div className="flex justify-between gap-2">
                    <span className="text-album-muted">归属会话</span>
                    <span className="font-mono text-album-text truncate max-w-[190px]">
                      {photo.session_id}
                    </span>
                  </div>
                  <div className="flex justify-between gap-2">
                    <span className="text-album-muted">接收时间</span>
                    <span className="tabular-nums text-album-text">
                      {formatDateTime(photo.created_at)}
                    </span>
                  </div>
                  {photo.saved_at && (
                    <div className="flex justify-between gap-2">
                      <span className="text-album-muted">收藏时间</span>
                      <span className="tabular-nums text-album-text">
                        {formatDateTime(photo.saved_at)}
                      </span>
                    </div>
                  )}
                  <div className="flex justify-between gap-2">
                    <span className="text-album-muted">体积 / 尺寸</span>
                    <span className="tabular-nums text-album-text">
                      {formatBytes(photo.file_size)} · {photo.width}×{photo.height}
                    </span>
                  </div>
                  <div className="flex justify-between gap-2">
                    <span className="text-album-muted">SHA256</span>
                    <span className="font-mono text-album-text">{photo.sha256.slice(0, 12)}</span>
                  </div>
                  {photo.status === 'saved' && (
                    <div className="flex items-center justify-between gap-2 pt-1 border-t border-album-border/60">
                      <span className="text-album-muted">向量状态</span>
                      <div className="flex items-center gap-1.5">
                        <span className="text-album-text">{photo.embedding_status}</span>
                        <button
                          type="button"
                          disabled={retryingEmbed}
                          onClick={handleRetryEmbedClick}
                          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-album-surface border border-album-border text-[10px] hover:bg-album-elevated"
                          title="重新生成此照片向量"
                        >
                          <RefreshCw
                            className={`w-2.5 h-2.5 ${retryingEmbed ? 'animate-spin' : ''}`}
                          />
                          重试
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Sticky Inspector Footer */}
          <div className="p-3.5 border-t border-album-border flex items-center gap-2">
            {photo.status === 'buffered' && (
              <button
                type="button"
                disabled={saving}
                onClick={handlePromoteClick}
                className="flex-1 h-8 rounded-lg bg-album-accent text-album-onAccent text-xs font-medium flex items-center justify-center gap-1.5 hover:opacity-90 disabled:opacity-50"
              >
                <Plus className="w-3.5 h-3.5" />
                收入私人相册
              </button>
            )}

            {photo.status === 'deleted' && (
              <button
                type="button"
                disabled={saving}
                onClick={() => onRestore(photo.id)}
                className="flex-1 h-8 rounded-lg bg-emerald-600 text-white text-xs font-medium flex items-center justify-center gap-1.5 hover:opacity-90 disabled:opacity-50"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                恢复至相册
              </button>
            )}

            {photo.status !== 'ignored' && (
              <button
                type="button"
                onClick={() => albumClient.downloadOriginal(photo)}
                className="flex-1 h-8 rounded-lg border border-album-border bg-album-bg hover:bg-album-elevated text-xs font-medium text-album-text flex items-center justify-center gap-1.5"
              >
                <Download className="w-3.5 h-3.5" />
                下载原图
              </button>
            )}

            {confirmDelete ? (
              <button
                type="button"
                onClick={() => onDelete(photo.id)}
                className="px-3 h-8 rounded-lg bg-red-500 text-white text-xs font-medium hover:bg-red-600 transition-colors"
              >
                确认删除
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="px-3 h-8 rounded-lg border border-red-500/30 bg-red-500/10 text-red-500 text-xs font-medium hover:bg-red-500/20 flex items-center gap-1"
                title="永久删除"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>删除</span>
              </button>
            )}
          </div>
        </aside>
      </div>
    </div>
  )
}
