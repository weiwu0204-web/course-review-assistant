---
status: current
verified: 61ef260
---

# 005 代码审查记录（含 Codex 跨厂商异构盲审）

- **分支**：`feat/005-storage-reconcile-ops`
- **审查提交范围**：`8fa7cc1..61ef260`
- **异构盲审会话**：Codex Desktop Session `01a23174-246b-7412-9918-c7be797aa822`（模型 `gpt-6.2-sol`，推理强度 `max`，只读沙箱）

## 1. 验收标准核对

| AC 编号 | 对应测试 | 验证层级 | 是否满足 |
|---|---|---|---|
| AC-1 | `test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit` | 三表引用（含旧课件 `v1` 实际字节读取）+ 宽限期 `<= grace_seconds` 亚秒边界防误删 + 删除前二次复查断言 | ✅ |
| AC-2 | `test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit` | 默认 `dry_run` 零删除 + 文本输出含 `orphan_bytes` + CLI `--delete --limit 2 --json` 分批删除与 `--grace-seconds >= 60` 下限断言 | ✅ |
| AC-3 | `test_reconcile_rejects_uninitialized_db_and_ignores_unmanaged_prefixes` | 未初始化空库、残缺表与**零引用匹配异库**默认拦截删除（退出码 `1`）+ 禁用 `--allow` 参数缩写 + `backups/` 与大小写非法目录隔离 | ✅ |
| AC-4 | `test_local_and_paginated_s3_list_objects_consistently` | `LocalObjects` 非目录前缀（`materials/m`）、Windows `junction`/重解析点拦截与 `S3Objects` 截断/重复分页令牌异常拦截一致性断言 | ✅ |
| AC-5 | `test_inspect_jobs_reports_stalled_and_cli_exit_codes_without_leaking_content` | 一致性只读事务快照、字节级 `failed_errors` 白名单累加、参数错误返回 `1` 与 `--fail-on-stalled` 退出码 `2` 严格隔离、敏感课程/参数值零回显 | ✅ |

## 2. 架构与安全不变量核查
- [x] **无跨库事务时序与边界保护**：执行“先列举受管前缀对象、再查一致性数据库引用集”，`--delete` 强制 `grace_seconds >= 60`、取 `min(db.now(), wall_clock)` 并使用 `<= grace_seconds` 消除整数秒截断误差，且在 `objects.remove` 前二次复查候选键引用并在报告中同步扣减挽救项。
- [x] **误配空库/异库熔断**：`ensure_db_ready` 校验迁移标记与核心业务表存在；当 `delete=True` 发现孤儿但 `referenced == 0` 时默认拦截删除，防止连错已迁移的新空库或异环境库删空正常桶。
- [x] **本地路径防逃逸与大小写严格匹配**：基于 `os.lstat` 检测符号链接与 Windows NTFS 重解析点（`FILE_ATTRIBUTE_REPARSE_POINT`），从根目录按真实目录项逐层校验小写键名，POSIX 下使用 `O_NOFOLLOW` + `dir_fd` 相对句柄解除文件。
- [x] **无锁快照与连接池洁净**：`inspect_jobs` 在 MySQL 使用单事务级 `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ` + `START TRANSACTION READ ONLY`（不污染连接池会话级状态），在 SQLite 使用 `BEGIN DEFERRED`，零写锁争抢。
- [x] **模块单向依赖与零新依赖**：`maintenance.py` 位于 `app/infrastructure/`，`tests/test_architecture.py` 通过；**零新增第三方依赖**，桌面版零改动。
- [x] **被删除的代码**：逐行核查原 `object_store.py` 与 `scripts/service_admin.py` 被替换行，`migrate` 与 `create-user` 原有逻辑与校验语义 100% 保留。

## 3. Codex 异构盲审发现的问题与 TDD 闭环处置
1. **第一轮盲审抓出的真实缺陷（红灯复现提交 `6d03cb6` → 修复提交 `43b86f3`）**：
   - `LocalObjects.list_objects("materials/m")` 将非目录前缀当作子目录路径直接查找，导致返回空列表而与 `S3Objects` 行为不一致；
   - `LocalObjects` 未拦截目录符号链接 / Windows `junction`，且 `S3Objects` 在 `IsTruncated=True` 缺失令牌时静默返回部分列表；
   - 误连“已完成 `migrate` 但与当前桶零引用匹配”的异库时原熔断放行删除；
   - `inspect_jobs` 对 `error=NULL` 与 `error=""` 均映射为 `unknown` 时直接赋值覆盖而非累加，且未过滤潜在自由文本；
   - `argparse` 参数解析错误默认退出码 `2` 与 `--fail-on-stalled` 告警退出码撞码，且默认文本输出缺少 `orphan_bytes` 与滞留明细。
2. **第二轮复核抓出的收口细节（加固提交 `61ef260`）**：
   - 整数秒时间戳截断使 `current_now - modified_at == grace_seconds` 时实际经过时间可能仅 `59.1s`，已改为 `<= grace_seconds`；
   - Windows 大小写不敏感文件系统下直接打开前缀子目录可能折叠大写目录名（如 `Materials/`），已改为统一从根目录按真实目录项精确匹配剪枝；
   - 二次复查命中新引用时同步从 `orphans` 列表扣减，保持 `scanned == referenced + skipped_recent + orphan_candidates` 恒等；
   - CLI 解析器启用 `allow_abbrev=False` 禁止 `--allow` 缩写并不回显原始错误参数值；测试中固定 `Database.now` 消除跨秒边界抖动；MySQL 只读事务改用单事务级 `SET TRANSACTION` 避免污染连接池会话。

## 4. 规则沉淀（防再犯检查）
- [x] 已将跨厂商异构代码审查闭环固化至 `.agents/skills/ppt-review/SKILL.md` 与 `docs/workflow/development-process.md`。
- [x] 已将 SQLAlchemy Core 多行批量 `insert(table, rows)` 字典键一致性规范沉淀至 `docs/conventions/coding.md`。
