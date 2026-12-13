import React, { useEffect, useRef } from 'react'
import { CheckSquare, Moon, Search, Sparkles, Sun, X } from 'lucide-react'
import { AlbumStats, PhotoStatus, ReindexState } from '../types'
import { StatusPopover } from './StatusPopover'

interface HeaderBarProps {
  activeStatus: PhotoStatus
  onStatusChange: (status: PhotoStatus) => void
  stats: AlbumStats | null
  searchQuery: string
  onSearchQueryChange: (q: string) => void
  searchMode: 'local' | 'semantic'
  onSearchModeChange: (mode: 'local' | 'semantic') => void
  onSubmitSemanticSearch: () => void
  selectedSession: string
  onSessionChange: (sessionId: string) => void
  selectedTag: string
  onClearTag: () => void
  selectionMode: boolean
  onToggleSelectionMode: () => void
  reindexState: ReindexState | null
  onStartReindex: (force?: boolean) => void
  isMockMode: boolean
  onToggleMockTheme: () => void
}

export const HeaderBar: React.FC<HeaderBarProps> = ({
  activeStatus,
  onStatusChange,
  stats,
  searchQuery,
  onSearchQueryChange,
  searchMode,
  onSearchModeChange,
  onSubmitSemanticSearch,
  selectedSession,
  onSessionChange,
  selectedTag,
  onClearTag,
  selectionMode,
  onToggleSelectionMode,
  reindexState,
  onStartReindex,
  isMockMode,
  onToggleMockTheme,
}) => {
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        inputRef.current?.focus()
        inputRef.current?.select()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const counts = stats?.counts ?? { saved: 0, buffered: 0, ignored: 0 }
  const tabs: Array<{ key: PhotoStatus; label: string; count: number }> = [
    { key: 'saved', label: '已收藏', count: counts.saved },
    { key: 'buffered', label: '刚收到·暂存', count: counts.buffered },
    { key: 'ignored', label: '已忽略', count: counts.ignored },
  ]

  const isDark =
    typeof document !== 'undefined' &&
    document.documentElement.getAttribute('data-theme') === 'dark'

  return (
    <header
      className="sticky top-0 z-30 border-b border-album-border backdrop-blur-md"
      style={{ backgroundColor: 'var(--album-glass)' }}
    >
      <div className="max-w-[1600px] mx-auto px-4 sm:px-6 py-2.5 flex flex-wrap items-center justify-between gap-3">
        {/* Left: Segmented Control */}
        <div className="inline-flex items-center p-0.5 rounded-xl bg-album-elevated border border-album-border">
          {tabs.map((tab) => {
            const active = activeStatus === tab.key
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => onStatusChange(tab.key)}
                className={`px-3 py-1.5 rounded-[10px] text-xs font-medium transition-all flex items-center gap-1.5 ${
                  active
                    ? 'bg-album-surface text-album-text shadow-sm'
                    : 'text-album-muted hover:text-album-text'
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={`tabular-nums px-1.5 py-0.2 rounded-full text-[11px] ${
                    active
                      ? tab.key === 'buffered' && tab.count > 0
                        ? 'bg-amber-500/15 text-amber-500'
                        : 'bg-album-elevated text-album-text'
                      : 'text-album-muted'
                  }`}
                >
                  {tab.count}
                </span>
              </button>
            )
          })}
        </div>

        {/* Center: Search & Semantic Retrieval Debugger */}
        <div className="flex-1 min-w-[240px] max-w-xl flex items-center gap-1.5">
          <div className="relative flex-1 flex items-center">
            <Search className="w-3.5 h-3.5 text-album-muted absolute left-3 pointer-events-none" />
            <input
              ref={inputRef}
              type="text"
              value={searchQuery}
              onChange={(e) => onSearchQueryChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && searchMode === 'semantic') {
                  onSubmitSemanticSearch()
                }
              }}
              placeholder={
                searchMode === 'semantic'
                  ? '输入自然语言测试找图（如：上次吃拉面那张）… Enter 执行'
                  : '筛选描述、语境、标签或 ID（⌘K）'
              }
              className="w-full h-8 pl-8 pr-20 rounded-lg border border-album-border bg-album-surface text-xs text-album-text placeholder:text-album-muted focus:outline-none focus:ring-2 focus:ring-album-accent/30"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => onSearchQueryChange('')}
                className="absolute right-14 p-1 text-album-muted hover:text-album-text"
                title="清空"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
            <kbd className="hidden sm:inline-block absolute right-2.5 px-1.5 py-0.5 text-[10px] font-mono text-album-muted bg-album-elevated border border-album-border rounded">
              ⌘K
            </kbd>
          </div>

          <button
            type="button"
            onClick={() =>
              onSearchModeChange(searchMode === 'local' ? 'semantic' : 'local')
            }
            className={`h-8 px-2.5 rounded-lg border text-xs font-medium flex items-center gap-1.5 whitespace-nowrap transition-colors ${
              searchMode === 'semantic'
                ? 'border-album-accent bg-album-accent/10 text-album-accent'
                : 'border-album-border bg-album-surface text-album-muted hover:text-album-text'
            }`}
            title="切换本地关键词筛选与 AI 语义+Rerank 检索调试台"
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>{searchMode === 'semantic' ? '语义调试' : '本地筛选'}</span>
          </button>

          {searchMode === 'semantic' && (
            <button
              type="button"
              onClick={onSubmitSemanticSearch}
              className="h-8 px-3 rounded-lg bg-album-accent text-album-onAccent text-xs font-medium hover:opacity-90 transition-opacity whitespace-nowrap"
            >
              测试检索
            </button>
          )}
        </div>

        {/* Right: Session Filter, Status Capsule, Multi-select */}
        <div className="flex items-center gap-2">
          {selectedTag && (
            <button
              type="button"
              onClick={onClearTag}
              className="h-8 px-2.5 rounded-lg bg-album-accent/10 text-album-accent text-xs font-medium flex items-center gap-1"
            >
              <span>#{selectedTag}</span>
              <X className="w-3 h-3" />
            </button>
          )}

          <select
            value={selectedSession}
            onChange={(e) => onSessionChange(e.target.value)}
            className="h-8 max-w-[170px] px-2.5 rounded-lg border border-album-border bg-album-surface text-xs text-album-text focus:outline-none focus:ring-2 focus:ring-album-accent/30"
            title="按会话筛选"
          >
            <option value="">全部会话</option>
            {(stats?.sessions ?? []).map((s) => (
              <option key={s.session_id} value={s.session_id}>
                {s.session_id} ({s.saved_count})
              </option>
            ))}
          </select>

          <StatusPopover
            stats={stats}
            reindexState={reindexState}
            onStartReindex={onStartReindex}
          />

          <button
            type="button"
            onClick={onToggleSelectionMode}
            className={`h-8 px-2.5 rounded-lg border text-xs font-medium flex items-center gap-1.5 transition-colors ${
              selectionMode
                ? 'border-album-accent bg-album-accent text-album-onAccent'
                : 'border-album-border bg-album-surface text-album-muted hover:text-album-text'
            }`}
            title="批量选择"
          >
            <CheckSquare className="w-3.5 h-3.5" />
            <span className="hidden md:inline">多选</span>
          </button>

          {isMockMode && (
            <button
              type="button"
              onClick={onToggleMockTheme}
              className="h-8 w-8 rounded-lg border border-album-border bg-album-surface flex items-center justify-center text-album-muted hover:text-album-text"
              title="切换预览深浅色主题"
            >
              {isDark ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            </button>
          )}
        </div>
      </div>
    </header>
  )
}
