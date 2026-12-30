# 更新日志 (Changelog)

所有 `astrbot_plugin_personal_album` 的重要版本变更均记录在此文件中。

## [1.2.3] - 2026-12-27

### 优化与文档
- **AstrBot 版本兼容门槛**：`metadata.yaml` 新增 `astrbot_version: ">=4.30.4,<5"` 声明，避免低于 AstrBot v4.30.4 的环境因缺少模型选择器（`select_provider_embedding` / `select_provider_rerank`）或临时 Extra 块支持而运行时报错。
- **补全配置说明与安装指引**：`README.md` 对照 `_conf_schema.json` 补全全部 10 项配置说明（补充 `min_image_kb`、`max_image_mb`、`enable_embedding`、`rerank_top_k`，并统一标注类型与默认值），同步精简 Git 仓库安装方式表述。

## [1.2.2] - 2026-12-18

### 优化与修复
- **零破缓存与历史零污染**：完全停止修改 `req.system_prompt`，彻底消除 AstrBot Prompt Cache 监控雷达告警与前缀缓存失效问题。
- **迁移至末尾 Extra 临时块**：在收到照片的当轮，改为通过 AstrBot v4 官方 `req.extra_user_content_parts` 配合 `TextPart(...).mark_as_temp()` 注入槽位标记与精简存图提醒；仅当轮有效、不写入长期历史记录，纯文字聊天轮保持 0 注入（对不支持 `extra_user_content_parts` 的旧运行时自动回退至 `req.prompt`）。
- **工具 Schema 引导强化**：在常驻缓存的 `personal_album` 工具描述首行强化 `翻旧照先find再send`，确保不依赖 `System` 注入即可稳定触发找图发图。
- **配置与测试同步**：更新 `_conf_schema.json` 中 `auto_inject_guide` 说明，并补充纯文字轮 0 注入、`extra_user_content_parts` 临时标记及旧版回退路径的单元测试。

## [1.2.1] - 2026-12-15

### 新增功能
- 新增 `auto_inject_guide` 配置开关（默认开启），实现零手动配置人设即可开箱即用，并在 WebUI `/stats` 接口同步暴露该配置状态。

## [1.2.0] - 2026-12-15

### 架构升级
- **单一多态扁平工具 `personal_album`**：将原有多个相册工具合并为 1 个仅含 5 个全 `string` 扁平参数的工具（`action` 支持 `save` / `find` / `send` / `update` / `delete` 及 `overview` 别名），Schema 开销压降至约 145 Tokens，并针对 `DeepSeek-V4.1-Flash-1214` 等轻快模型增加槽位格式容错与异步锁保护。
- **软删除与回收站**：`delete` 动作改为软删除（状态置为 `deleted` 并记录删除原因），WebUI 控制面板新增「回收站」标签页，支持单张或批量恢复与彻底清除。

## [1.1.0] - 2026-12-14

### 优化与加固
- **时区对齐与相对时间检索**：支持读取 AstrBot 配置时区（默认 `Asia/Shanghai`），对齐照片展示时间及「今天 / 昨天 / 上周 / 上个月 / M 月」等相对时间检索窗口。
- **检索相关性阈值过滤**：新增相关性分数阈值拦截，避免 0 匹配度的无关照片被强行召回。
- **媒体安全与并发保护**：新增 `max_image_mb` 限制与高像素解压炸弹防护；支持递归提取引用回复（`Reply.chain`）中的图片；`mark_ignored` 增加状态条件防护防止并发覆盖已收藏记录。
- **面板体验增强**：支持控制面板手动上传入库、Embedding 模型变更提示与一键重建索引、以及一键立即清理过期暂存记录。

## [1.0.2] - 2026-12-13

### 修复与规范化
- 全部 Python 模块统一改为 `from astrbot.api import logger`（移除标准库 `logging`），通过 AstrBot 插件市场审查规范。
- 重命名工具参数以规避 `call_local_llm_tool` 保留关键字冲突。
- 补充插件图标（`logo.png`）与侧边栏面板图标（`views/album-panel/icon.png`），整理 `.gitignore`、`LICENSE` 等 Git 仓库标准结构。

## [1.0.1] - 2026-12-13

### 兼容修复
- 适配 AstrBot v4.30+ 原生模型选择器（`select_provider_embedding`、`select_provider_rerank`）。
- 修正 `@filter.llm_tool` docstring 参数类型标注，解决 AstrBot v4.30.4 安装校验报错。

## [1.0.0] - 2026-12-13

### 首次发布
- 被动图片暂存缓冲池与自动过期转忽略生命周期管理。
- 基于 SQLite（WAL 模式 + FTS5）的持久化存储与两阶段混合检索（关键词 + 文本 Embedding 粗排 + Rerank 精排）。
- 预构建 AstrBot 原生侧边栏可视化管理面板（`views/album-panel/`）。
