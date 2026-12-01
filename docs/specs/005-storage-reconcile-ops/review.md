---
status: current
verified: 0ba5198
---

# 005 代码审查记录

- **分支**：`feat/005-storage-reconcile-ops`
- **审查提交范围**：`8fa7cc1..0ba5198`（业务与运维脚本 `+325 / -17` 行，净增 `308` 行；新增服务版测试 `tests/service/test_maintenance.py` `+349` 行）

## 1. 验收标准核对

| AC 编号 | 对应测试 | 验证层级 | 是否满足 |
|---|---|---|---|
| AC-1 | `test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit` | SQLite 三表引用（含历史课件版本 `v1`、知识库与已完成章节）+ 宽限期内在途对象防误删断言 + 下载/加载回归 | ✅ |
| AC-2 | `test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit` | 默认 `dry_run` 零删除断言 + CLI `--delete --limit 2 --json` 分批删除与截断标记断言 | ✅ |
| AC-3 | `test_reconcile_rejects_uninitialized_db_and_ignores_unmanaged_prefixes` | 未初始化空库与半途迁移库 `MaintenanceError` 熔断（退出码 `1`、零误删）+ `backups/` 非受管前缀忽略断言 | ✅ |
| AC-4 | `test_local_and_paginated_s3_list_objects_consistently` | `LocalObjects` 文件树遍历与 `S3Objects` 多页 `ContinuationToken` / 时区时间戳归一化一致性断言 | ✅ |
| AC-5 | `test_inspect_jobs_reports_stalled_and_cli_exit_codes_without_leaking_content` | 状态计数、错误码分布、过期 `running` 与超时 `queued` 识别、`--fail-on-stalled` 退出码 `2/0` 及敏感课程/课件名零泄露断言 | ✅ |

## 2. 架构与安全不变量核查
- [x] **无跨库事务时序安全**：`reconcile_objects` 严格执行“先列举受管前缀对象快照，再开启数据库只读连接读取时钟与三表引用集合”，配合 `grace_seconds` 宽限期消除上传落盘与事务提交之间的竞态窗口。
- [x] **误配空库熔断与默认只读**：`_ensure_ready` 捕获 `SQLAlchemyError` 并校验 `db.ready()`，杜绝环境变量指错空库导致全桶误删；CLI 不传 `--delete` 时恒为 `dry_run`。
- [x] **短连接与零锁争抢**：数据库读取均在独立 `engine.connect()` 短只读连接中完成，对象删除在数据库连接关闭后执行；`inspect_jobs` 不加 `FOR UPDATE` 锁，不阻塞在线 Worker 领任务与续租。
- [x] **脱敏与最小权限**：运维能力仅挂载于 `scripts/service_admin.py`，未新增任何 HTTP 路由；`inspect_jobs` 不查询课程标题、文件名、问答记录或凭据表。
- [x] **模块单向依赖与零新依赖**：`maintenance.py` 位于 `app/infrastructure/`，仅导入同层 `database`、`object_store` 与 `migrations`，`tests/test_architecture.py` 通过；**零新增第三方依赖**，桌面版零改动。
- [x] **被删除的代码**：逐行核查全部 17 行删除——`object_store.py` 仅将内联正则提取为模块常量 `KEY_RE`（1 行）；`scripts/service_admin.py` 将原 `main()` 中的 `migrate` 与 `create-user` 分支无损迁入 `run(argv)` 以支持可测退出码（16 行），原有密码长度与重名校验完全保留。

## 3. 发现的问题与处置
- 转绿联调阶段发现 `test_maintenance.py` 构造多状态种子作业时，向 SQLAlchemy Core `conn.execute(insert(jobs), [...])` 传入了键集合不一致的字典列表（首条 `done` 字典省略了 `error` 与 `lease_until`），导致 SQLAlchemy 按首元素列集合编译批量 `INSERT` 语句而忽略后续字典的可选列。已在测试种子中补齐统一列键，并核查生产代码 `ReviewService.submit` 中的批量插入字典键完全一致，不受影响。

## 4. 规则沉淀（防再犯检查）
- 本次发现的测试种子构造细节是否已在历史中出现 ≥ 2 次？
  - [x] 否，属于首次遇到的测试夹具细节，已在审查记录留档，无需新增全局禁区规则。
