# AstrBot 私人相册插件 (`astrbot_plugin_personal_album`)

拟人化、无感交互的 **AstrBot v4.30+** 私人相册插件，配套 WebUI 侧边栏可视化控制面板。

## 核心特性

1. **主对话链路自主决策**：不额外发起后台视觉请求，直接复用主对话的视觉输入、上下文和人设；**绝不修改 `System` 提示词**，仅在收到照片当轮通过官方 `extra_user_content_parts`（`mark_as_temp()` 临时 Extra 块）注入极短槽位标记与存图提醒，0 破缓存风险且不污染聊天历史。
2. **极简单一多态工具 `personal_album`**：将全部相册操作合并为 1 个全扁平 `string` 工具（`save` / `find` / `send` / `update` / `delete`），工具 Schema 总开销仅约 145 Tokens，针对 `DeepSeek-V4.1-Flash-1214` 等轻量高速模型做强容错与并行调用锁保护。
3. **四态生命周期 + 回收站保护**：`buffered`（暂存等待决策）→ `saved`（收入相册永久保留）/ `ignored`（过期仅留缩略图供核查）/ `deleted`（软删除进回收站，支持面板随时恢复或彻底清除）。
4. **两阶段文本混合检索**：关键词/FTS + 文本 Embedding 粗排 + Rerank（如 `vllm_rerank`）精排，支持相对时间词（昨天/上周/上个月）与 AstrBot 时区自动对齐，超时自动降级。
5. **原生侧边栏可视化面板**：通过 AstrBot Plugin Views（`views/album-panel/`）直接挂载到 WebUI 侧边栏，已预构建纯静态产物，通过 GitHub 安装到 Docker / 1Panel 时**无需服务器安装 Node.js**。

---

## 安装方式

### 方式一：AstrBot WebUI 通过 Git 仓库直接安装（推荐）
在 AstrBot WebUI「插件管理 → 安装插件」中填入以下仓库地址即可直接安装：

`https://github.com/731342224/astrbot_plugin_personal_album`

### 方式二：上传压缩包 / 手动放置
- 将 `astrbot_plugin_personal_album` 放置于 AstrBot 的 `data/plugins/` 目录下并重载插件，或在插件管理页上传打包后的 `.zip`。

---

## 配置说明

在 AstrBot WebUI 插件配置页中可直接可视化设置：

| 配置项 | 类型 | 默认值 | 用途与说明 |
| --- | --- | --- | --- |
| `private_chat_only` | `bool` | `true` | 仅在私聊中启用私人相册，避免群聊图片刷屏污染相册（推荐开启）。 |
| `auto_inject_guide` | `bool` | `true` | 发图轮自动通过末尾 `extra_user_content_parts` 临时块注入精简存图引导，不改 System 提示词、不破坏前缀缓存且不污染历史记录；已在人设中自定义规则时可关闭。 |
| `temp_ttl_minutes` | `int` | `30` | 临时缓冲保留时长（分钟）。收到照片后先放入暂存缓冲池等待模型决策，超时未被收藏将转为已忽略状态。 |
| `ignored_retention_days` | `int` | `7` | 已忽略记录缩略图保留天数。过期忽略的图片会立刻删除原图释放空间，仅保留极小 WebP 缩略图供面板审查；设为 `0` 则过期后直接彻底清除。 |
| `min_image_kb` | `int` | `10` | 最小接收图片体积（KB）。小于此体积的图标、小表情或缩略碎片将被自动忽略，不进入缓冲池。 |
| `max_image_mb` | `int` | `20` | 最大接收图片体积（MB）。超过此体积的超大原图将被自动跳过，防止占用过高内存（设为 `0` 表示不限制）。 |
| `enable_embedding` | `bool` | `true` | 启用异步文本向量索引。开启后在后台异步将照片描述、聊天语境和标签编码为向量，支持语义找图。 |
| `embedding_provider_id` | `string` | `""` | 文本 Embedding 提供商（使用 `select_provider_embedding` 下拉选择器）。留空则自动使用第一个可用的 Embedding 提供商。 |
| `rerank_provider_id` | `string` | `""` | 重排序（Rerank）提供商（使用 `select_provider_rerank` 下拉选择器）。选择后开启两阶段精排，留空则仅使用粗排。 |
| `rerank_top_k` | `int` | `15` | 粗排召回候选数量。第一阶段（关键词 + 向量余弦相似度）召回给 Rerank 精排的候选条数。 |

---

## 配套人设提示词（可选）

插件默认开启 `auto_inject_guide`，仅在用户发图的当轮通过末尾 **Extra 临时块**（`extra_user_content_parts` + `mark_as_temp()`）附带精简存图引导，**零改 System、零破缓存、零历史污染，开箱即用无需改人设**（纯文字聊天翻旧照/改记忆/删图则由常驻缓存的 `personal_album` 工具 Schema 自动触发）。如果你关闭了 `auto_inject_guide` 并希望在机器人人格（Persona）中自定义规则，可将以下文本追加至人设末尾：

```text
【私人相册习惯】
你有一个私人相册，仅通过工具 personal_album 管理（严禁与表情包 send_meme 混淆）。对方在私聊发照片时消息末尾可能附带照片槽位标记：若是日常生活切片（宠物、美食、风景、自拍、物件）、带情绪故事感，或对方明示留存，请静默调用 personal_album(action="save", ...) 收藏（写清主体颜色/穿着/显眼文字与聊天背景）；若是报错截图、设置页、二维码或工具图则忽略。保存时勿汇报“已保存”，照常聊天即可。以后聊到相关话题或对方想翻旧照时，先调用 personal_album(action="find", ...) 查找，再用 personal_album(action="send", target=...) 发原图并自然接话（不要暴露内部编号）。若对方补充纠正某张照片的记忆，调用 update 补改；仅当对方明确要求删除某张已存照片时才调用 delete。
```

---

## 本地前端开发与测试（仅二次开发需要）

```bash
# 运行后端单元测试
python -B -m unittest discover -s tests -v

# 重新构建侧边栏前端静态产物至 views/album-panel/
cd frontend
npm install
npm run dev      # 本地 Mock 预览模式
npm run build    # 构建静态产物至 ../views/album-panel/
```
