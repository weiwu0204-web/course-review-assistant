---
status: current
verified: 0beb185
---

# 008 · 课程工作台界面重组与按课程任务查询 — 需求澄清（Clarify）

## 1. 背景与痛点
1. **界面功能堆砌杂乱**：当前服务版工作台一屏平铺了「个人 API Key 表单」「课程管理」「课件上传与勾选」「复习手册表单与任务」「课件问答与历史」五大块，用户日常高频操作与低频配置（API Key）混杂，勾选课件与消费入口（生成手册/建库）空间割裂。
2. **跨课程任务截断 Bug（P1）**：[handbook.js](../../../app/static/service/handbook.js) 调用全账号 `GET /api/v1/batches?limit=100` 后在前端过滤 `course_id`。当用户在其他课程创建超过 100 条任务时，切回旧课程会导致任务列表显示为空，且下拉列表缺少任务状态摘要。
3. **缺少前后端状态反馈**：批次轮询在页面后台或切走视图时未暂停；限流 `429` 未向用户展示 `Retry-After` 等待秒数。

## 2. 已确认边界
- 保持纯原生 HTML / CSS / ES Module，不引入前端打包框架或新增第三方依赖。
- 顶栏瘦身，模型与个人 API Key 收进原生 `<dialog>` 弹窗（`byok_unconfigured` 时给温和引导条）。
- 课程工作台拆分为 **资料库 / 复习手册 / 课件问答** 三个聚焦视图，同课程内共享已选课件状态与快捷跳转条。
- 后端新增 `GET /api/v1/courses/{course}/batches`（按 `owner + course` 过滤并聚合批次状态），保留旧 `GET /api/v1/batches` 100% 兼容。

## 3. Non-goals（本期不做）
- 不在本期引入 Markdown 渲染、手册在线预览或知识库 `scope` 下拉筛选（留待 `009` 专项推进）。
- 不新增数据库表或迁移脚本；桌面版 `app.main` 与 `app/static/desktop/` 零改动。
