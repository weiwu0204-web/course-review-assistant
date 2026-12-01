---
status: current
verified: 0ba5198
---

# 005 技术方案：对象存储孤儿文件宽限期对账清理与卡死任务巡检

## 1. 模块改动边界
- **新增模块**：
  - `app/infrastructure/maintenance.py`：封装 `MaintenanceError`、`reconcile_objects` 与 `inspect_jobs` 纯基础设施运维服务。仅依赖 `app.infrastructure.database`、`app.infrastructure.object_store` 及 `migrations.v0001`、`migrations.v0002`，严格遵守 `tests/test_architecture.py` 单向依赖边界。
- **修改模块**：
  - `app/infrastructure/object_store.py`：新增不可变值对象 `StoredObject(key, size, modified_at)`，在 `Objects` 协议、`LocalObjects` 与 `S3Objects` 中实现 `list_objects(prefix="")`。
  - `scripts/service_admin.py`：抽出可直调返回退出码的 `run(argv=None) -> int` 入口，新增 `reconcile-objects` 与 `inspect-jobs` 两个子命令（均支持人类可读摘要与 `--json` 结构化输出）。
- **不触碰模块**：`migrations/`、`app/services/**`、`app/api/**`、`app/courses/**`、`app/study/**`、`app/worker/**` 及第三方依赖清单。

## 2. 双重防竞态对账设计（Happens-Before 顺序 + 宽限期）
1. **空库熔断前置检查**：在访问对象存储前先调用 `_ensure_db_ready(db)`（捕获底层 `SQLAlchemyError` 防止空库缺表抛未处理异常），确认 `schema_revisions=1` 且增量迁移已就绪；未就绪立即抛出 `MaintenanceError`。
2. **先列举对象快照，后读取数据库引用集**：
   - 第一步：仅遍历受管前缀 `("materials/", "results/", "knowledge/")` 调用 `objects.list_objects(prefix)` 获取候选对象快照。
   - 第二步：开启数据库短只读连接获取统一基准时钟 `now = db.now(conn)`，并合并查询 `material_revisions.object_key`、`jobs.result_key`（非空）、`knowledge_bases.object_key` 构成内存集合 `referenced`。
   - **时序安全性证明**：凡在第一步列举结束前已完成“先写对象、后提交数据库”闭环的记录，第二步查库必定可见；凡在列举时尚处于“刚写完对象、尚未提交数据库”的在途请求，其对象 `modified_at` 距 `now` 极近，必定命中 `now - modified_at < grace_seconds` 被归入 `skipped_recent` 跳过（含时钟轻微快移使 `now < modified_at` 的情形）。
3. **限额与删除执行**：按 `key` 字典序稳定排序孤儿候选列表，截取前 `limit` 项；仅当 `delete=True` 时逐个调用 `objects.remove(key)`（在数据库事务外执行对象 IO）。

## 3. 只读卡死任务巡检与 CLI 契约
- **查询逻辑（`inspect_jobs`）**：在单个短只读连接内读取 `db.now(conn)` 并执行四组轻量聚合/过滤查询（不加 `FOR UPDATE` 锁）：
  1. `jobs.status` 分组计数（补齐 `queued/running/done/failed/cancelled` 默认 `0` 键）；
  2. `status == 'failed'` 按 `error` 分组计数；
  3. **过期未接管运行任务（`expired_running`）**：`status == 'running' AND lease_until IS NOT NULL AND lease_until <= now`，计算 `overdue_seconds = now - lease_until`；
  4. **超时滞留排队任务（`stale_queued`）**：关联 `batches` 表筛选 `jobs.status == 'queued' AND batches.created_at <= now - queued_stale_seconds`，计算 `queued_seconds = now - batches.created_at`。
- **CLI 子命令与退出码**：
  - `python -m scripts.service_admin reconcile-objects [--grace-seconds 3600] [--limit 200] [--delete] [--json]` → 成功返回 `0`，数据库未就绪或参数非法返回 `1`。
  - `python -m scripts.service_admin inspect-jobs [--queued-stale-seconds 600] [--limit 50] [--fail-on-stalled] [--json]` → 正常返回 `0`；开启 `--fail-on-stalled` 且 `stalled=True` 时返回 `2`；数据库未就绪返回 `1`。

## 4. 回滚与异常安全
- **零迁移无损回滚**：不改动任何数据库表或对象键格式；回滚代码后，既有 API、Worker 与 `migrate / create-user` 命令 100% 原样运行。
- **失败清理与容错**：`LocalObjects` 与 `S3Objects` 底层 `remove` 均为幂等删除（目标已不存在时不报错），即使清理中途中断，下次重跑对账仍可安全收敛。

## 5. 测试策略与关联决策
- 在 `tests/service/test_maintenance.py` 中使用 SQLite、`LocalObjects` 与假 S3 分页客户端覆盖 `AC-1..AC-5`（三表引用保护、宽限期边界、Dry-run vs `--delete`、`--limit` 截断、未初始化空库熔断、非受管前缀隔离、S3 `ContinuationToken` 多页列举、过期租约/滞留排队诊断及 CLI `--json` / 退出码）。
- **关联 ADR**：[ADR 0003](../../decisions/0003-object-store-without-cross-store-tx.md)、[ADR 0008：宽限期孤儿对象对账与无锁只读作业巡检](../../decisions/0008-orphan-reconcile-grace-and-readonly-patrol.md)。
