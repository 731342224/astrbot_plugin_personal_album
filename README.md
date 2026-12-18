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
1. 将本目录推送至你的 GitHub 仓库（如 `https://github.com/731342224/astrbot_plugin_personal_album`）。
2. 在 AstrBot WebUI「插件管理 → 安装插件」中填入仓库地址即可直接安装。

### 方式二：上传压缩包 / 手动放置
- 将 `astrbot_plugin_personal_album` 放置于 AstrBot 的 `data/plugins/` 目录下并重载插件，或在插件管理页上传打包后的 `.zip`。

---

## 配置说明

在 AstrBot WebUI 插件配置页中可直接可视化设置：

- **仅在私聊中启用私人相册**（`private_chat_only`，默认开启）
- **发图轮自动注入存图引导（Extra 临时块）**（`auto_inject_guide`，默认开启，通过末尾 `extra_user_content_parts` 临时块生效，不改 System 提示词也不污染历史记录）
- **临时缓冲保留时长（分钟）**（`temp_ttl_minutes`，默认 `30`）
- **已忽略记录缩略图保留天数**（`ignored_retention_days`，默认 `7`，设为 `0` 直接清除）
- **文本 Embedding 提供商**（`embedding_provider_id`，内置下拉选择器直接点选，留空自动使用首个可用 Embedding）
- **重排序（Rerank）提供商**（`rerank_provider_id`，内置下拉选择器直接点选以开启两阶段精排）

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
