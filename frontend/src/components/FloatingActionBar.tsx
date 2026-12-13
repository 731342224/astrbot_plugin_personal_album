import React from 'react'
import { CheckCircle2, Trash2, X } from 'lucide-react'
import { PhotoStatus } from '../types'

interface FloatingActionBarProps {
  selectedCount: number
  activeStatus: PhotoStatus
  busy: boolean
  onBatchPromote: () => void
  onBatchDelete: () => void
  onCancel: () => void
}

export const FloatingActionBar: React.FC<FloatingActionBarProps> = ({
  selectedCount,
  activeStatus,
  busy,
  onBatchPromote,
  onBatchDelete,
  onCancel,
}) => {
  if (selectedCount <= 0) return null

  return (
    <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-40">
      <div className="flex items-center gap-2 px-4 py-2 rounded-full border border-album-border bg-album-surface/95 backdrop-blur-md shadow-2xl text-xs">
        <span className="font-medium text-album-text tabular-nums px-1">
          已选 {selectedCount} 项
        </span>
        <div className="w-px h-4 bg-album-border mx-1" />

        {activeStatus === 'buffered' && (
          <button
            type="button"
            disabled={busy}
            onClick={onBatchPromote}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-album-accent text-album-onAccent font-medium hover:opacity-90 disabled:opacity-50 transition-opacity"
          >
            <CheckCircle2 className="w-3.5 h-3.5" />
            批量转正
          </button>
        )}

        <button
          type="button"
          disabled={busy}
          onClick={onBatchDelete}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-red-500/10 text-red-500 font-medium hover:bg-red-500/20 disabled:opacity-50 transition-colors"
        >
          <Trash2 className="w-3.5 h-3.5" />
          批量删除
        </button>

        <button
          type="button"
          disabled={busy}
          onClick={onCancel}
          className="flex items-center gap-1 px-2.5 py-1.5 rounded-full text-album-muted hover:text-album-text hover:bg-album-elevated transition-colors"
        >
          <X className="w-3.5 h-3.5" />
          取消
        </button>
      </div>
    </div>
  )
}
