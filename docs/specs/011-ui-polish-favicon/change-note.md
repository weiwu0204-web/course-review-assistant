---
status: current
verified: 1b55c50
---

# 011 · 服务版 UI 视觉升级（零渐变纸感墨绿）与原创 Favicon（Change Note）

- **变更级别**：`M`（仅新增同源 SVG/ICO Favicon、升级服务版静态页面视觉与拖拽上传交互；不改动后端业务 API、数据库结构或桌面版基线）。
- **核心改动**：
  1. 原创零渐变品牌图标：`app/static/service/favicon.svg` + 双图层（16px/32px）`app/static/service/favicon.ico`，并在 `service_routes.py` 注册 `GET /favicon.ico` 精确路由与 `.svg` MIME 映射，兼容严格 CSP（`img-src 'self'`）。
  2. 全站零渐变「纸感墨绿（Paper & Ink）」纯色视觉体系（`#F7F6F3` 暖纸底、`#FFFFFF` 纯白卡片、`#18181B` 炭墨、`#0F5C52` 深松绿主色），双栏欢迎页（纯暖灰纸底预览卡 + 右侧登录/注册表单）。
  3. 工作台细节升级：顶栏品牌图标与账号首字母头像、Segmented Tabs 分段胶囊（含左右方向键导航）、单文件拖拽虚线上传区（`#upload-dropzone`）、紧凑课件卡片、5 组纯色任务状态药丸及 Markdown 阅读行宽优化。
- **回滚方式**：纯静态资源与图标路由变更，可直接 Revert PR。
