---
status: current
verified: 651a9a6
---

# 项目路线图（Roadmap）

## 已完成里程碑

- [x] **桌面版核心基线（`baseline/desktop-0.11.0`）**：PPT/PDF 三层零成本优先提取、图片三层过滤、整课批量生成、真实语料标定的术语覆盖率可见化、基于 MCP 工具的限额自动补漏、纯 Python BM25 流式问答与引用核验、耗时与成本观测统计。
- [x] **001 服务基础架构（`service/preview-0.1.0`）**：独立服务入口、账号会话与 owner 归属隔离、课件/试题不可变版本与提交快照固定、MySQL 租约队列与独立 worker、SeaweedFS 私有对象存储与 Docker Compose 回滚演练。
- [x] **002 版本化学习工作台（`service/preview-0.1.1`）**：固定课件版本的私有知识库、SSE 流式引用问答与跨账号历史隔离、章节生成覆盖率诊断、仅追加兼容迁移与无损升降级演练、服务版静态工作台。
- [x] **AI 工程化 Harness 体系**：S/M/L 分级 SDD+TDD 流程、6 个生命周期 Skills 与文档模板、模块单向依赖架构测试、`ruff` 静态检查、文档健康门禁与跨厂商异构代码盲审闭环。
- [x] **003 Redis 热点缓存与滑动窗口限流**：不可变知识库分块 TTL 缓存、Lua ZSET 滑动窗口限流（`429 + Retry-After`）及 `demo` Fail-open / `model` Fail-closed 分级降级。
- [x] **004 多账号 BYOK 密钥托管**：绑定 `owner_id` 的 AES-256-GCM 个人 API Key 密文托管、脱敏设置栏与排队中途清除即止损。
- [x] **005 存储孤儿宽限期对账与卡死任务巡检**：闭环 [ADR 0003](decisions/0003-object-store-without-cross-store-tx.md) 残余风险，支持双后端分页列举、宽限期防在途误删、空库/异库熔断、默认 Dry-run 清理与只读卡死队列巡检 CLI。
- [x] **006 知识库邻页窗口重排与四臂消融评测**：闭环 [ADR 0004](decisions/0004-bm25-rebuilt-per-library.md) 同课件跨页拆解与单课件霸榜短板，保持 `Hit@1` 与引用核验零退化，在 32 题多场景基准上将 `Anchor Recall@5` 从 `76.6%` 提升至 `92.2%`（`Full-Evidence@5` 从 `53.1%` 升至 `84.4%`）。
- [x] **007 账号自助注册与持久化会话闭环**：新增三档注册模式（`closed`/`invite`/`open`）、先限流后哈希与 Fail-closed 保护、`HttpOnly` Cookie 刷新无感恢复（100% 兼容 Bearer）、Origin CSRF 校验及 `422` 敏感字段脱敏。
- [x] **008 课程工作台界面重组与按课程任务查询**：新增无 N+1 的 `GET /api/v1/courses/{course}/batches` 聚合查询解决跨课程 100 条截断 Bug，将工作台重组为「资料库 / 复习手册 / 课件问答」三视图 + 原生 `<dialog>` 模型设置弹窗 + 共享选材条 + 轮询/SSE/429 生命周期加固。
- [x] **009 在线 Markdown 渲染、手册预览与知识库范围筛选**：同源白名单挂载 `marked + DOMPurify`（防 XSS 与 DOM Clobbering），实现问答/历史与复习手册在线预览、知识库 `scope` 课件筛选、命中页与引用核验分离展示，以及 README 90 秒体验路线。

---

## 下一阶段候选（按需推进）

1. **真实模型配额护栏与异步建库扩展**
   - 增加单账号并发批次数与日预算阈值控制，按需将超大课件知识库构建接入后台作业队列。

---

## 中远期演进

- **损坏文字层 / 扫描版 PDF 整页渲染管线**：落地 [CV-INTEGRATION.md](CV-INTEGRATION.md) 中的整页渲染 + 视觉模型方案，处理无有效文字层的课件。
- **公网部署加固**：反向代理请求体与传输超时限制、HTTPS 会话策略、持久化备份与审计日志策略。
