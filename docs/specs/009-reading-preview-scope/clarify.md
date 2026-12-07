---
status: current
verified: 8b0ec60
---

# 009 · 在线 Markdown 渲染、手册预览与知识库范围筛选 — 需求澄清（Clarify）

## 1. 背景与痛点
1. 仓库已内置 `app/static/vendor/marked.min.js` 与 `purify.min.js`，但服务版问答回答与历史记录仍以纯文本展示，标题、列表、公式与代码块均显示原始 Markdown 符号。
2. 复习手册生成完成后只能点击下载，无法在网页中直接在线预览并与章节术语遗漏诊断对照阅读。
3. 后端 `POST /api/v1/knowledge-bases/{kb_id}/ask` 已支持 `scope`（限定单份课件）且 `006` 检索重排已针对 `scope` 做了专门保护，但服务版前端尚未暴露范围选择控件。
4. `README.md` 缺少一条面向面试官/体验者的 90 秒零成本快速体验与就绪自检路径。

## 2. 已确认边界
- 同源白名单暴露既有的 `marked.min.js` 与 `purify.min.js`，严格兼容现有 CSP `script-src 'self'`，不新增第三方依赖。
- 流式问答阶段保持纯文本避免重排闪烁，收到 `done` 后与历史记录、手册在线预览共用 `marked → DOMPurify` 安全渲染管线。
- 复习手册在线预览复用已鉴权的 `GET /api/v1/batches/{batch_id}/download`，与下载按钮保持相同可用条件（支持「已完成」与「部分完成」预览）。
- 知识库 `scope` 选项来自当前选中知识库快照的 `sources[].name`（与 `kb.files` 100% 对齐），默认「全部课件」。

## 3. Non-goals（本期不做）
- 不新增前端打包构建工具、不引入 LaTeX 数学公式渲染库或代码高亮第三方包。
- 不修改后端检索/问答/下载 API 契约，不触碰桌面版 `app.main` 与数据库迁移。
