---
status: current
verified: 8b0ec60
---

# 009 · 在线 Markdown 渲染、手册预览与知识库范围筛选 — 技术方案（Design）

## 1. 后端同源 Vendor 白名单路由（`app/api/service_routes.py`）
- 在 `app.mount("/assets", StaticFiles(...))` 之前注册固定白名单路由 `/assets/vendor/{filename}`：
  - 仅允许 `{"marked.min.js", "purify.min.js"}`，其余直接抛出 `404`。
  - 从 `app/static/vendor/` 返回 `FileResponse(..., media_type="text/javascript", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})`。

## 2. 前端安全 Markdown 渲染模块（`app/static/service/markdown.js`）
- 导出 `sanitizeMarkdownHtml(raw, markedLib, purifyLib)` 与 `renderMarkdown(element, raw)`：
  - `markedLib.parse(text, { gfm: true, breaks: true })` 生成 HTML；
  - `purifyLib.sanitize(html, { USE_PROFILES: { html: true }, FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select", "iframe", "object", "embed"], FORBID_ATTR: ["style"] })` 严格清洗；
  - 渲染写入 DOM 后为 `a[href]` 统一设置 `target="_blank"` 与 `rel="noopener noreferrer"`；
  - 若 `marked` 或 `DOMPurify` 未加载，降级为 `element.textContent = text`。

## 3. 问答 `scope`、引用分离与手册预览（`index.html` / `study.js` / `handbook.js` / `workspace.js` / `workspace.css`）
- `index.html`（静态版本升至 `?v=0.7`）：引入同源 `/assets/vendor/marked.min.js` 与 `/assets/vendor/purify.min.js`；问答区新增 `#kb-scope` 与 `#citation-status`；手册区新增 `#preview-batch` 与 `#handbook-preview-box`。
- `study.js`：`selectBase` 根据 `base.sources` 填充 `#kb-scope`；`ask` 读取当前 `#kb-scope` 值（非空时传 `scope`），流式显示纯文本、`done` 后调 `renderMarkdown`；`citations` 事件写入 `#citation-status`，不再混入 `#sources` 列表；`history` 展开正文走 `renderMarkdown`。
- `handbook.js`：新增 `previewBatch(batchId, guard)`（带独立 `AbortController` 与序号守卫）拉取 `/batches/${batchId}/download` 并用 `renderMarkdown` 渲染进 `#handbook-preview`；`resetBatch()`、切任务与关闭按钮均中止在途预览并清空内容。

## 4. 演示路径（`README.md`）
- 在「服务版快速预览与门禁验证」补充 90 秒体验路线与 `/health/ready` + `inspect-jobs` 自检步骤。
