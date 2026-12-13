# AstrBot 私人相册插件 (`astrbot_plugin_personal_album`)

拟人化、无感交互的 **AstrBot v4.30+** 私人相册插件，配套 WebUI 侧边栏可视化控制面板。

## 核心特性

1. **主对话链路自主决策**：不额外发起后台视觉请求，直接复用主对话的视觉输入、上下文和人设；仅在用户消息末尾注入极短槽位标记（如 `[新收到照片槽位:#3]`），保护 DeepSeek 等模型的前缀缓存（Prefix Cache）。
2. **极简静态 3 工具集**：仅暴露 `save_photo`、`find_photos`、`send_photo` 三个全扁平工具，使用短 ID（`p_12`）与缺省友好参数，针对 Flash 类轻量模型防幻觉优化。
3. **三态生命周期**：`buffered`（暂存等待决策）→ `saved`（收入相册永久保留）或 `ignored`（删除原图、保留极小缩略图若干天以供审查）。
4. **两阶段文本混合检索**：关键词/FTS + 文本 Embedding 粗排 + Rerank（如 `vllm_rerank`）精排，超时自动降级。
5. **原生侧边栏可视化面板**：通过 AstrBot Plugin Views（`views/album-panel/`）直接挂载到 WebUI 侧边栏，已预构建纯静态产物，通过 GitHub 安装到 Docker / 1Panel 时**无需服务器安装 Node.js**。

---

## 安装方式

### 方式一：AstrBot WebUI 通过 Git 仓库直接安装（推荐）
1. 将本目录推送至你的 GitHub 仓库（如 `https://github.com/<你的用户名>/astrbot_plugin_personal_album`）。
2. 在 AstrBot WebUI「插件管理 → 安装插件」中填入仓库地址即可直接安装。

### 方式二：上传压缩包 / 手动放置
- 将 `astrbot_plugin_personal_album` 放置于 AstrBot 的 `data/plugins/` 目录下并重载插件，或在插件管理页上传打包后的 `.zip`。

---

## 配置说明

在 AstrBot WebUI 插件配置页中可直接可视化设置：

- **仅在私聊中启用私人相册**（`private_chat_only`，默认开启）
- **临时缓冲保留时长（分钟）**（`temp_ttl_minutes`，默认 `30`）
- **已忽略记录缩略图保留天数**（`ignored_retention_days`，默认 `7`，设为 `0` 直接清除）
- **文本 Embedding 提供商**（`embedding_provider_id`，内置下拉选择器直接点选，留空自动使用首个可用 Embedding）
- **重排序（Rerank）提供商**（`rerank_provider_id`，内置下拉选择器直接点选以开启两阶段精排）

---

## 配套人设提示词

建议将以下静态规则追加到机器人人格（Persona）末尾：

```text
【私人相册习惯】
你有一个私人相册。对方在私聊发照片时消息末尾可能附带照片槽位标记：若照片是日常生活切片（宠物、美食、风景、自拍、物件）、带情绪故事感，或对方流露分享意图，请静默调用 save_photo 收藏；若是报错截图、设置页、二维码或工具类图片则忽略。保存时勿汇报“已保存”，照常聊天即可。以后聊到相关话题或对方想翻旧照时，先用 find_photos 查找再用 send_photo 发原图，并自然接话。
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
