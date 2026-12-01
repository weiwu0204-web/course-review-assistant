---
status: current
verified: 61ef260
---

# 005 技术方案：对象存储孤儿文件宽限期对账清理与卡死任务巡检

## 1. 模块改动边界
- **新增模块**：
  - `app/infrastructure/maintenance.py`：封装 `MaintenanceError`、`reconcile_objects` 与 `inspect_jobs` 纯基础设施运维服务。仅依赖 `app.infrastructure.database`、`app.infrastructure.object_store` 及 `migrations.v0001`、`migrations.v0002`，严格遵守 `tests/test_architecture.py` 单向依赖边界。
- **修改模块**：
  - `app/infrastructure/object_store.py`：新增不可变值对象 `StoredObject(key, size, modified_at)`，在 `Objects` 协议、`LocalObjects` 与 `S3Objects` 中实现 `list_objects(prefix="")`。
  - `scripts/service_admin.py`：抽出可直调返回退出码的 `run(argv=None) -> int` 入口，新增 `reconcile-objects` 与 `inspect-jobs` 两个子命令（均支持人类可读摘要与 `--json` 结构化输出）。
- **不触碰模块**：`migrations/`、`app/services/**`、`app/api/**`、`app/courses/**`、`app/study/**`、`app/worker/**` 及第三方依赖清单。

## 2. 多重防竞态与防误配对账设计
1. **前置表结构与异库零引用熔断**：在实例化和访问对象存储前先调用 `ensure_db_ready(db)` 校验迁移标记与核心业务表存在；当 `delete=True` 且扫描出孤儿但 `referenced == 0` 时，默认拦截并提示疑似连错空库/异库（需显式 `--allow-unreferenced-store` 才放行）。
2. **先列举对象快照，后读取数据库引用集 + 删除前二次复查**：
   - 第一步：仅遍历受管前缀 `("materials/", "results/", "knowledge/")` 调用 `objects.list_objects(prefix)`（`LocalObjects` 基于 `os.scandir` 从最长完整目录前缀遍历、拒绝符号链接/junction、跳过并发消失文件；`S3Objects` 校验截断页必须携带未重复的 `NextContinuationToken`）。
   - 第二步：在只读一致性快照中获取 `min(db.now(conn), wall_clock)` 作为保守基准时间，合并三张表引用集 `referenced`，并在 `--delete` 下强制 `grace_seconds >= 60` 且于 `objects.remove` 前二次复查候选键是否刚完成入库。
3. **一致性只读巡检与退出码隔离**：`inspect_jobs` 在单个只读事务快照内完成全部计数与明细查询，对 `failed` 错误码按已知枚举白名单累加（未知或空值统一归入 `unknown`，防覆盖与敏感原文泄露）；CLI 自定义 `ArgumentParser.error` 将参数错误统一映射为退出码 `1`，使退出码 `2` 专用于 `--fail-on-stalled` 告警。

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
