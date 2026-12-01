---
status: current
verified: 61ef260
---

# 005 规格说明：对象存储孤儿文件宽限期对账清理与卡死任务巡检

## 1. 背景与目标
- **现状问题**：服务版所有写路径遵循“先落盘对象存储、再开启短事务写入数据库引用”（[ADR 0003](../../decisions/0003-object-store-without-cross-store-tx.md)）。当上传或 Worker 提交阶段遭遇极端崩溃或网络中断时，可能残留未被引用的孤儿对象；同时后台租约队列缺少命令行级的卡死与积压健康诊断。
- **本次目标**：在运维入口 `python -m scripts.service_admin` 提供带宽限期、空库熔断、单次限额与默认 Dry-run 保护的孤儿对象对账清理子命令 `reconcile-objects`，以及零写锁争抢的队列卡死巡检子命令 `inspect-jobs`。
- **非目标（Non-goals）**：不删除任何历史已发布版本对象，不修改既有表结构，不暴露 HTTP 管理接口，不影响桌面版行为。

## 2. 可观察验收标准（Acceptance Criteria）

- **AC-1（三表全量引用核对与宽限期防在途误删）**：
  - 凡对象键存在于 `material_revisions.object_key`、`jobs.result_key`（非空）或 `knowledge_bases.object_key` 任一表中，无论对象何时写入，对账结果均归入 `referenced`，**永不判定为孤儿或删除**。
  - 未被上述三表引用、但最后修改时间距当前基准时钟不足 `--grace-seconds`（默认 `3600` 秒）的对象，归入 `skipped_recent`，即使启用 `--delete` 也**绝不删除**，保护正在上传或待提交事务的在途对象。
- **AC-2（默认 Dry-run 演练、显式 `--delete` 清理与 `--limit` 截断保护）**：
  - 执行 `reconcile-objects` 默认处于 `dry_run` 模式：准确报告扫描对象数、已引用数、宽限期内跳过数、孤儿候选数与总字节数，底层存储中所有文件保持原样（`deleted=0`）。
  - 显式传入 `--delete` 时，强制要求 `--grace-seconds >= 60`（默认 `3600` 秒，远大于单次请求超时上限），采用 `min(db.now(), 本地时钟)` 保守下界并在删除前对候选键做二次数据库引用复查，仅删除仍未被引用的过期受管对象，且单次最多删除 `--limit`（默认 `200`）个对象；超出上限时标记 `truncated=true`，剩余孤儿留待下一轮清理。（注：无锁在线清理以“写对象至提交事务间隔 + 时钟偏差 < `grace_seconds`”为运行前提。）
- **AC-3（未初始化/零匹配异库熔断保护与受管前缀白名单）**：
  - 若目标数据库尚未完成初始化、迁移版本不完整或缺少核心业务表，`reconcile-objects` 与 `inspect-jobs` 在触碰对象存储前立即拒绝执行并以退出码 `1` 报错退出；若启用 `--delete` 时发现待删孤儿但当前数据库与存储桶无任何匹配引用（`referenced == 0`，常见于误连刚迁移的新空库或异环境库），默认拒绝删除并返回退出码 `1`（仅在显式传入 `--allow-unreferenced-store` 时放行首次残留清理）。
  - 对账仅扫描受管前缀 `materials/`、`results/`、`knowledge/` 下的合法内部对象键，本地存储显式拒绝路径分量中的符号链接与 Windows 目录联接（junction）；桶或目录中其他非受管前缀（如 `backups/`）下的文件不被统计也不被删除。
- **AC-4（本地目录与 S3/SeaweedFS 分页列举一致性）**：
  - `LocalObjects` 与 `S3Objects` 均支持按前缀列举对象键、字节大小与秒级修改时间戳；当 S3 兼容存储返回分页响应（`IsTruncated=True` + `NextContinuationToken`）时，自动翻页拉取完整列表，不遗漏跨页孤儿对象。
- **AC-5（只读卡死任务巡检与 `--fail-on-stalled` 告警退出码）**：
  - 执行 `inspect-jobs` 在只读连接下输出：① 各状态（`queued/running/done/failed/cancelled`）计数；② `failed` 任务的 `error` 错误码聚合分布；③ 租约已过期仍处于 `running` 的卡死任务（`lease_until <= now`）及超时秒数；④ 所属批次创建时间距今已达 `--queued-stale-seconds`（默认 `600` 秒）仍处于 `queued` 的滞留任务。
  - 输出结果与 JSON 结构仅含任务/批次标识、序号、尝试次数、时间戳与错误码，不包含任何课件名称、正文或密钥信息。
  - 默认退出码为 `0`；传入 `--fail-on-stalled` 且存在过期 `running` 或超阈值滞留 `queued` 任务时，进程退出码为 `2`（队列健康时仍为 `0`）。

## 3. 相邻流程一致性核对
- **单节重试与取消（`retry` / `cancel`）**：批次中已完成章节的 `jobs.result_key` 在其他失败章节重试或整批取消时仍保留在 `jobs` 表中以供部分或全册下载，对账通过扫描全部非空 `jobs.result_key` 确保已完成章节产物永不被删。
- **历史课件版本与旧知识库**：发布新版课件（`v2`）只新增 `material_revisions` 行而不覆盖旧行，旧版课件 `v1` 与旧知识库的 `object_key` 始终存在于数据库表中，100% 受保护。
- **Redis 知识库缓存（`003`）**：由于已引用的 `knowledge/{kb_id}` 永不被清理，Redis 中的不可变分块缓存与底层对象存储保持完全一致。

## 4. 兼容性约束
- **零数据库迁移**：复用既有 `v0001` 与 `v0002` 表结构，无需执行额外 `migrate`，支持随时无损回滚至 `004` 代码版本。
- **桌面版基线**：不触碰 `app/services/**` 与桌面版入口路由。
