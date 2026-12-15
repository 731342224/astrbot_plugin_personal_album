import { AlbumStats, PhotoItem } from './types'

function svgDataUrl(bg1: string, bg2: string, emoji: string, title: string): string {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">
    <defs>
      <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stop-color="${bg1}"/>
        <stop offset="100%" stop-color="${bg2}"/>
      </linearGradient>
    </defs>
    <rect width="800" height="600" fill="url(#g)"/>
    <circle cx="400" cy="260" r="110" fill="rgba(255,255,255,0.16)"/>
    <text x="400" y="290" font-size="92" text-anchor="middle" font-family="sans-serif">${emoji}</text>
    <text x="400" y="430" font-size="24" fill="rgba(255,255,255,0.9)" text-anchor="middle" font-family="sans-serif">${title}</text>
  </svg>`
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

export const MOCK_IMAGES: Record<number, string> = {
  12: svgDataUrl('#f97316', '#ea580c', '🐈', '橘猫蜷在机械键盘上睡觉'),
  11: svgDataUrl('#0ea5e9', '#2563eb', '🍜', '豚骨拉面与溏心蛋'),
  10: svgDataUrl('#8b5cf6', '#ec4899', '🌆', '傍晚阳台的橘子海晚霞'),
  9: svgDataUrl('#10b981', '#059669', '🌿', '窗台新买的多肉盆栽'),
  8: svgDataUrl('#f59e0b', '#d97706', '☕', '周末手冲冰美式'),
  7: svgDataUrl('#475569', '#1e293b', '🧾', '终端报错截图（已忽略）'),
}

const now = Date.now()

export const MOCK_PHOTOS: PhotoItem[] = [
  {
    id: 12,
    photo_id: 'p_12',
    session_id: 'telegram:PrivateMessage:10086',
    user_id: '10086',
    status: 'saved',
    slot_num: 4,
    sha256: 'a1b2c3d4e5f678901234567890abcdef1234567890abcdef1234567890abcdef',
    file_path: 'photos/2026-12/20261212_140500_a1b2c3d4e5.jpg',
    thumb_path: 'thumbs/20261212_140500_a1b2c3d4e5.webp',
    width: 1440,
    height: 1080,
    file_size: 482304,
    description: '橘猫蜷在机械键盘上睡觉，爪子搭在空格键上',
    context: '周末在家加班吐槽猫主子不让写代码',
    tags: '猫,加班,桌面',
    source: 'auto',
    embedding_model: 'text-embedding-3-small',
    embedding_status: 'ready',
    created_at: '2026-12-12T06:05:00Z',
    saved_at: '2026-12-12T06:05:12Z',
    expires_at: null,
  },
  {
    id: 11,
    photo_id: 'p_11',
    session_id: 'telegram:PrivateMessage:10086',
    user_id: '10086',
    status: 'saved',
    slot_num: 3,
    sha256: 'b2c3d4e5f678901234567890abcdef1234567890abcdef1234567890abcdef01',
    file_path: 'photos/2026-12/20261210_192000_b2c3d4e5f6.jpg',
    thumb_path: 'thumbs/20261210_192000_b2c3d4e5f6.webp',
    width: 1280,
    height: 1706,
    file_size: 615420,
    description: '一碗浓汤豚骨拉面，配半颗流心溏心蛋和叉烧',
    context: '下班打卡公司楼下新开的日式拉面店',
    tags: '拉面,晚饭,探店',
    source: 'auto',
    embedding_model: 'text-embedding-3-small',
    embedding_status: 'ready',
    created_at: '2026-12-10T11:20:00Z',
    saved_at: '2026-12-10T11:20:08Z',
    expires_at: null,
  },
  {
    id: 10,
    photo_id: 'p_10',
    session_id: 'telegram:PrivateMessage:10086',
    user_id: '10086',
    status: 'saved',
    slot_num: 2,
    sha256: 'c3d4e5f678901234567890abcdef1234567890abcdef1234567890abcdef0102',
    file_path: 'photos/2026-11/20261124_174500_c3d4e5f678.jpg',
    thumb_path: 'thumbs/20261124_174500_c3d4e5f678.webp',
    width: 1920,
    height: 1440,
    file_size: 790120,
    description: '傍晚从阳台拍到的橘粉色晚霞与城市天际线',
    context: '散步回家刚好赶上今天超级好看的日落',
    tags: '晚霞,风景,阳台',
    source: 'manual',
    embedding_model: 'text-embedding-3-small',
    embedding_status: 'pending',
    created_at: '2026-11-24T09:45:00Z',
    saved_at: '2026-11-24T09:46:10Z',
    expires_at: null,
  },
  {
    id: 9,
    photo_id: 'p_9',
    session_id: 'aiocqhttp:PrivateMessage:204800',
    user_id: '204800',
    status: 'saved',
    slot_num: 1,
    sha256: 'd4e5f678901234567890abcdef1234567890abcdef1234567890abcdef010203',
    file_path: 'photos/2026-11/20261118_103000_d4e5f67890.jpg',
    thumb_path: 'thumbs/20261118_103000_d4e5f67890.webp',
    width: 1080,
    height: 1080,
    file_size: 320100,
    description: '窗台晒太阳的小盆栽多肉和白色陶瓷花盆',
    context: '花市淘到的第一盆桌面绿植',
    tags: '植物,桌面,日常',
    source: 'auto',
    embedding_model: '',
    embedding_status: 'failed',
    created_at: '2026-11-18T02:30:00Z',
    saved_at: '2026-11-18T02:30:15Z',
    expires_at: null,
  },
  {
    id: 8,
    photo_id: 'p_8',
    session_id: 'telegram:PrivateMessage:10086',
    user_id: '10086',
    status: 'buffered',
    slot_num: 5,
    sha256: 'e5f678901234567890abcdef1234567890abcdef1234567890abcdef01020304',
    file_path: 'temp/20261213_095000_e5f6789012.jpg',
    thumb_path: 'thumbs/20261213_095000_e5f6789012.webp',
    width: 1200,
    height: 1600,
    file_size: 284500,
    description: '',
    context: '',
    tags: '',
    source: 'auto',
    embedding_model: '',
    embedding_status: 'none',
    created_at: new Date(now - 6 * 60 * 1000).toISOString(),
    saved_at: null,
    expires_at: new Date(now + 24 * 60 * 1000).toISOString(),
  },
  {
    id: 7,
    photo_id: 'p_7',
    session_id: 'telegram:PrivateMessage:10086',
    user_id: '10086',
    status: 'ignored',
    slot_num: 1,
    sha256: 'f678901234567890abcdef1234567890abcdef1234567890abcdef0102030405',
    file_path: null,
    thumb_path: 'thumbs/20261211_151000_f678901234.webp',
    width: 1600,
    height: 900,
    file_size: 148000,
    description: '',
    context: '',
    tags: '',
    source: 'auto',
    embedding_model: '',
    embedding_status: 'none',
    created_at: new Date(now - 2 * 86400 * 1000).toISOString(),
    saved_at: null,
    expires_at: new Date(now + 5 * 86400 * 1000).toISOString(),
  },
]

export function buildMockStats(photos: PhotoItem[]): AlbumStats {
  const counts = { saved: 0, buffered: 0, ignored: 0, deleted: 0 }
  let ready = 0
  let pending = 0
  let failed = 0
  const sessMap = new Map<
    string,
    { saved: number; buffered: number; ignored: number; deleted: number; last: string }
  >()
  const tagMap = new Map<string, number>()

  for (const p of photos) {
    counts[p.status] += 1
    if (p.status === 'saved') {
      if (p.embedding_status === 'ready') ready += 1
      else if (p.embedding_status === 'failed') failed += 1
      else pending += 1
      for (const t of p.tags.split(',')) {
        const clean = t.trim()
        if (clean) tagMap.set(clean, (tagMap.get(clean) ?? 0) + 1)
      }
    }
    const prev = sessMap.get(p.session_id) ?? {
      saved: 0,
      buffered: 0,
      ignored: 0,
      deleted: 0,
      last: p.created_at,
    }
    prev[p.status] += 1
    if (p.created_at > prev.last) prev.last = p.created_at
    sessMap.set(p.session_id, prev)
  }

  return {
    counts,
    embedding: {
      ready,
      pending,
      failed,
      total_saved: counts.saved,
      coverage_pct: counts.saved > 0 ? Math.round((ready / counts.saved) * 1000) / 10 : 100,
      current_model: 'text-embedding-3-small',
      mismatched: 0,
    },
    sessions: Array.from(sessMap.entries()).map(([session_id, s]) => ({
      session_id,
      saved_count: s.saved,
      buffered_count: s.buffered,
      ignored_count: s.ignored,
      last_active_at: s.last,
    })),
    top_tags: Array.from(tagMap.entries())
      .map(([tag, count]) => ({ tag, count }))
      .sort((a, b) => b.count - a.count),
    disk: {
      total_mb: 12.4,
      photos_mb: 11.1,
      temp_mb: 0.7,
      thumbs_mb: 0.6,
    },
    config: {
      private_chat_only: true,
      temp_ttl_minutes: 30,
      ignored_retention_days: 7,
      max_image_mb: 20,
      enable_embedding: true,
      rerank_enabled: true,
      rerank_provider_id: 'vllm_rerank',
    },
    reindex: {
      running: false,
      total: 0,
      processed: 0,
      succeeded: 0,
      failed: 0,
      started_at: null,
      finished_at: null,
      last_error: '',
    },
  }
}
