---
status: current
verified: 8b0ec60
---

# 009 · 在线 Markdown 渲染、手册预览与知识库范围筛选 — 规格说明（Spec）

## 1. 变更分级与影响范围
- **分级**：**M（中改）** — 新增服务版静态白名单 vendor 路由、前端安全 Markdown 渲染、手册在线预览、知识库 `scope` 筛选与 README 演示路径；不改动数据库与桌面版。

## 2. 验收标准（AC）

- **AC-1（同源 Vendor 白名单挂载与严格 CSP 兼容）**：
  - `GET /assets/vendor/marked.min.js` 与 `GET /assets/vendor/purify.min.js` 返回 `200`、`text/javascript`、`Cache-Control: no-store`、`X-Content-Type-Options: nosniff`。
  - 其他 `/assets/vendor/*` 未在白名单内的路径返回 `404`（禁止目录遍历）。
  - 首页 `/` CSP 保持 `script-src 'self'` 不放宽。

- **AC-2（问答与历史记录安全 Markdown 渲染）**：
  - 问答流式输出阶段展示纯文本，收到 `done` 后走 `marked → DOMPurify` 清洗渲染；历史记录展开项复用同一渲染函数。
  - XSS 攻击载荷（如 `<script>`、`<img onerror=...>`、`javascript:` 链接、`<iframe`）必须被清洗掉，不得残留在输出 HTML 中。

- **AC-3（复习手册在线预览）**：
  - 复习手册操作栏提供「在线预览」按钮 `#preview-batch`，启用条件与下载按钮一致（非进行中且至少 1 节 `done`，支持部分完成预览）。
  - 点击后复用已鉴权的 `/batches/{id}/download` 拉取 Markdown 并在 `#handbook-preview-box` 中安全渲染；切任务、切课程或退出时自动关闭并清空预览，且防止迟到响应串台。

- **AC-4（知识库 `scope` 课件范围筛选与引用分栏）**：
  - 课件问答区提供 `#kb-scope` 下拉选择（默认「全部课件」`""`，其余选项来自选中知识库快照 `sources[].name`），提交 `/ask` 时按选定 `scope` 传递。
  - 检索命中页列表 `#sources` 与引用核验摘要 `#citation-status` 分离展示。

- **AC-5（README 90 秒演示与就绪自检路径）**：
  - `README.md` 提供清晰的 90 秒服务版体验路线，包含 `/health/ready` 与 `inspect-jobs` 就绪自检、合成演示模式说明及核心闭环（上传→生成/失败重试→在线预览→限定 scope 提问与引用核验）。
