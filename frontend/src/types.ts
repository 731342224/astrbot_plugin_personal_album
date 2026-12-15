export type PhotoStatus = 'saved' | 'buffered' | 'ignored' | 'deleted'

export type EmbeddingStatus = 'none' | 'pending' | 'ready' | 'failed'

export interface PhotoScores {
  keyword_score: number
  vector_score: number | null
  coarse_score: number
  rerank_score: number | null
  final_score: number
}

export interface PhotoItem {
  id: number
  photo_id: string
  session_id: string
  user_id: string
  status: PhotoStatus
  slot_num: number | null
  sha256: string
  file_path: string | null
  thumb_path: string | null
  width: number
  height: number
  file_size: number
  description: string
  context: string
  tags: string
  source: 'auto' | 'manual' | string
  embedding_model: string
  embedding_status: EmbeddingStatus
  created_at: string
  saved_at: string | null
  expires_at: string | null
  deleted_at?: string | null
  delete_reason?: string
  scores?: PhotoScores
}

export interface SessionStat {
  session_id: string
  saved_count: number
  buffered_count: number
  ignored_count: number
  last_active_at: string
}

export interface ReindexState {
  running: boolean
  total: number
  processed: number
  succeeded: number
  failed: number
  started_at: string | null
  finished_at: string | null
  last_error: string
}

export interface AlbumStats {
  counts: {
    saved: number
    buffered: number
    ignored: number
    deleted: number
  }
  embedding: {
    ready: number
    pending: number
    failed: number
    total_saved: number
    coverage_pct: number
    current_model?: string
    mismatched?: number
  }
  sessions: SessionStat[]
  top_tags: Array<{ tag: string; count: number }>
  disk: {
    total_mb: number
    photos_mb: number
    temp_mb: number
    thumbs_mb: number
  }
  config: {
    private_chat_only: boolean
    temp_ttl_minutes: number
    ignored_retention_days: number
    max_image_mb?: number
    enable_embedding: boolean
    rerank_enabled: boolean
    rerank_provider_id: string
  }
  reindex: ReindexState
}

export interface PhotoListResponse {
  items: PhotoItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
}

export interface SearchDebugResponse {
  items: PhotoItem[]
  query: string
  embedding_used: boolean
  rerank_used: boolean
  degraded_reason: string
  filtered_out_count?: number
  coarse_ms: number
  rerank_ms: number
  total_ms: number
}

export interface BridgeContext {
  theme?: 'light' | 'dark'
  locale?: string
  sessionId?: string
  pluginName?: string
  [key: string]: unknown
}
