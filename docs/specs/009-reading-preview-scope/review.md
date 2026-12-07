---
status: current
verified: 655fd61
---

# 009 · 在线 Markdown 渲染、手册预览与知识库范围筛选 — 异构代码审查与验证记录

## 1. TDD 与独立提交留痕
1. `c25d636` — `docs(009): add clarify, spec, design, and tasks for reading, preview, and scope`（纯规格文档先行）
2. `42e8c3d` — `test(009): AC-1..AC-5 red tests for vendor whitelist, markdown preview, scope, and README`（红灯确认）
3. `f5bc82d` — `feat(009): add safe Markdown rendering, handbook online preview, KB scope filter, and 90s demo guide`（最小实现转绿）
4. `0e2eb66` — `test(009): reproduce Codex review findings on DOM clobbering, scope reset, preview ready state, and CSP`（盲审红灯复现）
5. `655fd61` — `fix(009): address Codex review findings on DOM clobbering, media tags, scope reset, preview ready state, and fallback`（闭环修复转绿）

## 2. Codex 异构代码盲审（`gpt-6.2-sol` / `max`）结论与闭环
- **已核对契约**：白名单路由 `/assets/vendor/{filename:path}` 在 `/assets` 挂载前做精确文件名匹配；经典 `defer` 脚本先于模块入口；HTML profile 禁用 SVG/MathML；流式阶段纯文本、`done` 与历史共用安全渲染；命中页与引用核验摘要分离。
- **P0（阻断级）**：无。
- **P1（共 4 项，全部已修复）**：
  1. 重试时在途预览 `finally` 错误重新启用预览按钮 → 由 `handbook.js` 维护 `currentBatchReady` 并统一控制 `#preview-batch.disabled`，旧请求结束时仅在仍为当前请求且 `currentBatchReady` 为真时启用。
  2. Markdown 重复 `id` / `name` 触发 DOM Clobbering 干扰 `getElementById("sources")` → `PURIFY_CONFIG.FORBID_ATTR` 增加 `"id"`、`"name"`。
  3. 切换知识库沿用上一库同名课件 `scope` → 新增 `scopeBaseId`，切库重置为「全部课件」，同库刷新保留仍有效的值。
  4. 测试未能精确断言 CSP `script-src` 与清洗配置 → 改为解析 CSP 指令字典精确断言 `script-src == "'self'"`，并补充 Node 单元测试验证 `sanitizeMarkdownHtml` 清洗配置与异常降级。
- **P2（共 3 项，全部已修复）**：禁止外链媒体标签（`img/audio/video/source/picture`）与资源属性（`srcset/poster/background`）；`sanitizeMarkdownHtml` 增加 `try/catch` 异常降级并为 `#handbook-preview` 复用 `.answer` 保留换行；README 失败重试步骤补充链接至验收手册故障演练入口。

## 3. 全量门禁验证结果（`655fd61`）
- `node --input-type=module`（`markdown.js` 清洗配置与异常降级单测）：通过
- `ruff check .`：`All checks passed!`
- `python -m scripts.check_docs`：文档状态标签与相对链接检查全部通过
- `python -m pytest -q`：`346 passed, 11 skipped`（零警告）
- `node tests/test_coverage_ui.js`：全部通过
