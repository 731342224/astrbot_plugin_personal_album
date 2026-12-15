import React from 'react'
import { Clock, EyeOff, Image as ImageIcon, Sparkles, Trash2 } from 'lucide-react'
import { PhotoStatus } from '../types'

interface EmptyStateProps {
  status: PhotoStatus
  hasFilter: boolean
  isSemanticMode: boolean
  onResetFilters: () => void
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  status,
  hasFilter,
  isSemanticMode,
  onResetFilters,
}) => {
  if (isSemanticMode) {
    return (
      <div className="flex flex-col items-center justify-center py-24 px-4 text-center">
        <div className="w-12 h-12 rounded-2xl border border-album-border bg-album-surface flex items-center justify-center mb-4">
          <Sparkles className="w-5 h-5 text-album-muted" />
        </div>
        <p className="text-sm font-medium text-album-text">没有检索到匹配的照片</p>
        <p className="text-xs text-album-muted mt-1 max-w-sm">
          试试换个更自然的描述词（例如「猫咪」「晚饭」「风景」），或先为已有照片补建文本向量索引。
        </p>
      </div>
    )
  }

  if (hasFilter) {
    return (
      <div className="flex flex-col items-center justify-center py-24 px-4 text-center">
        <div className="w-12 h-12 rounded-2xl border border-album-border bg-album-surface flex items-center justify-center mb-4">
          <ImageIcon className="w-5 h-5 text-album-muted" />
        </div>
        <p className="text-sm font-medium text-album-text">当前筛选条件下暂无照片</p>
        <button
          type="button"
          onClick={onResetFilters}
          className="mt-3 px-3 py-1.5 rounded-lg border border-album-border bg-album-surface text-xs text-album-text hover:bg-album-elevated transition-colors"
        >
          重置筛选条件
        </button>
      </div>
    )
  }

  const meta: Record<PhotoStatus, { icon: React.ReactNode; title: string; subtitle: string }> = {
    saved: {
      icon: <ImageIcon className="w-5 h-5 text-album-muted" />,
      title: '私人相册还是空的',
      subtitle: '私聊发送生活照给机器人，它会根据语境自行判断是否悄悄收进这里。',
    },
    buffered: {
      icon: <Clock className="w-5 h-5 text-album-muted" />,
      title: '暂无暂存中的照片',
      subtitle: '刚收到的静态照片会在此短暂停留等待模型决策，也可手动一键收入相册。',
    },
    ignored: {
      icon: <EyeOff className="w-5 h-5 text-album-muted" />,
      title: '暂无已忽略记录',
      subtitle: '超过暂存期未被收藏的图片（如截图、二维码）会在此保留极小缩略图供核查。',
    },
    deleted: {
      icon: <Trash2 className="w-5 h-5 text-album-muted" />,
      title: '回收站是空的',
      subtitle: '被模型或手动软删除的照片会暂留在这里，支持随时恢复或彻底清除。',
    },
  }

  const current = meta[status]
  return (
    <div className="flex flex-col items-center justify-center py-28 px-4 text-center">
      <div className="w-12 h-12 rounded-2xl border border-album-border bg-album-surface flex items-center justify-center mb-4">
        {current.icon}
      </div>
      <p className="text-sm font-medium text-album-text">{current.title}</p>
      <p className="text-xs text-album-muted mt-1.5 max-w-sm leading-relaxed">{current.subtitle}</p>
    </div>
  )
}
