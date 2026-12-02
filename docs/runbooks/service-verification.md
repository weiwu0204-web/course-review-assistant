---
status: current
verified: 651a9a6
---

# 服务版验收记录

## 006 知识库检索同课件相邻页窗口重排与消融评测

2026-12-02，分支 `feat/006-neighbor-window-rerank`（实现与异构审查加固提交 `455a3ea` → `651a9a6`）。

| 验证 | 环境 | 观察 |
| --- | --- | --- |
| 全量回归与门禁 | Python 3.13、`ruff`、Node | `ruff check .`、`check_docs`、模块单向依赖断言与前端覆盖率检查全部通过；Python 全量 **332 通过、11 跳过**。 |
| 前缀锁定邻页重排与核验解耦 | `BM25Index` + `qa.answer_stream` + `CitationVerifier` + 假流式客户端 | 前 `k-1` 名原位锁死（`demo` 首位与 `Hit@1` 零退化）；弱词面细节后页与零分显式续页（含 `（接上页）`、`（续表）`）准确召回；无关新章节零分/微弱正分邻页与非续页标题被拒绝；`scope=""` 与指定 `scope` 过滤兼容；存量序列化 `kb.json` 免重建直接生效；`CitationVerifier` 对指向相邻页的伪造引用仍判 `weak`。 |
| 四臂消融对比（零成本可复现） | `python -m scripts.eval_retrieval_rerank`（9 份合成专业课课件 / 70 页 / 32 题） | `Baseline` → `Full Rerank`：`Anchor Recall@5` 由 **76.6% → 92.2%（+15.6pp）**，全题必要证据全中率 `Full-Evidence@5` 由 **53.1% → 84.4%（+31.3pp）**，获益 **+10 / 退化 0**（含 2 道唯一金页位于第 5 席的独立题零退化），`Hit@1 = 81.2%` 与 `MRR@5 = 0.887` 零损失，延迟 **p50 0.09 ms / p95 0.12 ms**；对照臂 `Naive Bidirectional` 复现了 `Hit@1` 跌至 `71.9%` 及 4 道独立题退化的负优化现象。 |
| 双点跨厂商异构协同 | OpenAI Codex（`gpt-6.2-sol`，`max`） | 同会话（Session `01a2356d-2f70-7b71-9258-b2a1fb749b8f`）完成前置数学反例会诊与两轮代码盲审，所有 `P1/P2` 细节均通过 TDD 红绿提交闭环清零。 |
| 零迁移回滚兼容 | 无数据库或缓存格式变更 | 存量 MySQL 记录、对象存储 `knowledge/*` 与 Redis 热点缓存 100% 兼容，可直接 Revert 代码无损回滚。 |

跨空白装饰隔页（`p+2`）与反向前置页（`p-1`）召回不属本次单席位规则范围（已在基准集 `boundary_honest` 组如实记录）。

## 005 对象存储孤儿宽限期对账与卡死任务巡检

2026-12-01，分支 `feat/005-storage-reconcile-ops`（实现与异构审查加固提交 `0ba5198` → `61ef260`）。

| 验证 | 环境 | 观察 |
| --- | --- | --- |
| 全量回归与门禁 | Python 3.13、`ruff`、Node | `ruff check .`、`check_docs`、模块边界断言与前端覆盖率检查全部通过；Python 全量 **329 通过、11 跳过**。 |
| 宽限期孤儿对账与安全护栏 | SQLite + `LocalObjects` + 分页假 S3 客户端 | 历史课件 `v1` 实际字节、最新课件 `v2`、知识库与已完成章节结果均被保护；`<= grace_seconds` 亚秒边界在途对象记入 `skipped_recent` 零误删；未初始化空库与**零匹配引用异库**触发 `MaintenanceError` 熔断（退出码 `1`）；Windows `junction` 别名与非法大小写目录被拦截；`S3Objects` 校验 `ContinuationToken` 跨页合并并拦截残缺/循环分页。 |
| 队列卡死巡检与本地预览实测 | SQLite 合成滞留数据 + 本地 `.service-data` 预览库 | `inspect-jobs` 在单事务只读快照内输出状态分布、白名单错误码汇总、过期 `running` 与超时 `queued` 明细且不含课程/课件或参数明文，参数错误固定返回 `1`、`--fail-on-stalled` 在异常时返回 `2`；本地预览环境实跑 `reconcile-objects`（`scanned=2 referenced=2 orphans=0`）与 `inspect-jobs`（`stalled=False`）正常。 |
| 跨厂商异构代码盲审 | OpenAI Codex（`gpt-6.2-sol`，`max`） | 完成两轮独立盲审与复核（Session `01a23174-246b-7412-9918-c7be797aa822`），抓出的非目录前缀匹配、零引用异库保护、错误码覆盖少计、退出码隔离与亚秒边界等缺陷均已通过 TDD 红绿提交闭环清零。 |
| 零迁移回滚兼容 | 无表结构变更 | 仅扩展基础设施层与 `scripts/service_admin.py`，切回 `004` 代码版本无需任何数据回退操作。 |

百万级对象桶的增量清单扫描与外部定时告警通道对接不属本次范围。

## 004 多账号独立加密托管 API Key（BYOK）

2026-12-01，分支 `feat/004-byok-credentials`（实现提交 `921c9a2`）。

| 验证 | 环境 | 观察 |
| --- | --- | --- |
| 全量回归与门禁 | Python 3.13、`ruff`、Node | `ruff check .`、`check_docs`、`workspace.js` 语法检查与前端覆盖率断言全部通过；Python 全量 **324 通过、11 跳过**。 |
| 密文存储与防移植攻击 | SQLite + `CredentialBox`（AES-256-GCM） | 数据库存储值以 `v1:` 开头且不含明文片段；查询接口只返回服务商与末 4 位掩码；将 Alice 密文直接写入 Bob 记录后访问 `/ask` 触发 AAD 校验失败返回 `503`。 |
| 异构调用与清除即止损 | `TestClient` + `JobQueue` + `Worker` + 模型替身 | `demo` 模式下配 Key 账号走其服务商配置与补漏单价，未配账号走零成本演示；`byok` 模式下未配账号被 `422` 拦截，排队中途 `DELETE` 清除 Key 后剩余章节立即停止调用并记 `missing_api_key`。 |
| 增量迁移兼容 | `migrations/v0003.py` | 保留 `schema_revisions=1` 与迁移号 `2`，追加迁移号 `3` 与 `account_credentials` 表，兼容旧镜像回滚读取。 |

在线校验第三方服务商真实余额与主密钥多版本轮换不属本次范围。

## 003 Redis 热点缓存与滑动窗口限流

2026-11-30，分支 `feat/003-redis-cache-ratelimit`（实现提交 `8e74014`）。

| 验证 | 环境 | 观察 |
| --- | --- | --- |
| 全量回归与门禁 | Python 3.13、`ruff 0.17.6`、Node | `ruff check .`、`check_docs`、前端断言均通过；Python 全量 **322 通过、9 跳过**（启用真实 Redis 时）。 |
| 热点缓存与归属隔离 | 双 `TestClient` 实例共享 `MemoryCacheBackend`（可拨快时钟） | 首次提问读取对象存储 1 次，实例 2 在 TTL 内提问读取 0 次；未登录仍返回 `401`，跨账号仍返回 `404`；发布新版课件建库后新旧缓存互不串读，TTL 到期自动回源。 |
| 真实 Redis Lua 限流与 TTL | 本机隔离容器 `redis:7-alpine`（`PPT_TEST_REDIS_URL`） | `SET ex=1` 到期自动淘汰；Lua `ZSET` 滑动窗口在配额耗尽时原子拒绝并返回精确 `Retry-After` 秒数，窗口滑过后恢复放行。 |
| 故障分级降级与兼容 | `BrokenCacheBackend` 故障注入 + `docker compose config -q` | 缓存异常时问答自动回源对象存储返回 `200`；限流异常时 `demo` 模式放行（Fail-open）、`model` 模式返回 `503`（Fail-closed）；无数据库表变更，可直接切回 `preview-0.1.1` 镜像。 |

多容器 Compose 联合压测与单用户跨日累计 Token 账单限额不属本次范围（归入后续规格）。

## 002 浏览器工作台

2026-11-26，服务版标签 `service/preview-0.1.1`。使用独立 Docker Compose 项目、两个合成账号和无模型调用的演示模式。

| 验证 | 观察 |
| --- | --- |
| 回归 | Python 全量 318 通过、8 跳过。包含隔离 MySQL 实例上的并发测试。桌面覆盖率检查和浏览器脚本语法检查均通过。 |
| 浏览器验收 | Chrome 中登录并新建课程，上传课件和往年试题样本，生成并下载手册。发布新版课件后，新旧知识库各自回答并显示相应来源。切换账号后看不到前一账号的课程。脚本见 [service_browser_check.py](../../scripts/service_browser_check.py)。 |
| 升级与回滚 | 保留原 MySQL 和对象存储数据卷。从 `preview-0.1.1` 切回 `preview-0.1.0`，旧手册仍可下载，其他账号访问返回 404。切回 `preview-0.1.1` 后，两个知识库版本的源清单和两条问答历史与切换前逐项一致。两次切换到 API 就绪分别用时 7.8 秒和 7.9 秒，均为本机数据。 |

真实模型的生成及问答质量、大文件负载和公网部署还需验收。

## 001 服务基础

2026-11-26，使用独立工作树、合成课件和无模型调用的生成模式。

| 验证 | 环境 | 观察 |
| --- | --- | --- |
| 桌面基线 | 原目录 Python 与既有本机课件 | 311 通过，1 跳过；前端覆盖率检查通过。基线 `3ac947a`。 |
| 服务版及桌面回归 | 独立 Python 环境，服务用 SQLite 或隔离的 MySQL 8.0.45 | 314 通过，8 跳过；不复制私人课件，依赖这些课件的真实课程用例按条件跳过。包含真实 MySQL 并发领取、过期恢复、并发发布冲突测试。前端覆盖率检查通过。 |
| 对象存储 | 独立 SeaweedFS 4.55 测试实例 | 签名写入、读取与删除通过；再次写入同键被拒绝。 |
| 从提交到下载 | 两个独立 Uvicorn 进程、MySQL 8.0.45、SeaweedFS 4.55、独立 worker | A 提交，B 读取旧版本快照，另一账号无法查看或下载。任务领取后强制停止第一个进程，租约过期后新 worker 接手。新产物仍使用旧版课件。 |
| Compose | 本机 Linux 容器、独立 Compose 项目与数据卷 | 测试镜像构建成功，迁移、API、worker、MySQL 与对象存储启动，从 API 提交到下载已验证。镜像加速器拒绝请求时改用同一官方 Python 镜像的 ECR 分发地址。 |
| 回滚演练 | 同一个 Compose 项目、同一份数据库和对象数据卷 | 用错误启动命令模拟候选 API 无法就绪，再恢复已验证镜像配置。本次从执行恢复到健康约 8.4 秒；原任务仍可下载，新任务可完成，跨账号仍被拒绝。这个时间只代表本机演练。 |

要复跑跨进程演练，准备**只用于测试的空 MySQL 数据库和私有对象桶**，配置 `PPT_SERVICE_DATABASE_URL` 与存储变量，执行 `python -m scripts.service_admin migrate`，然后在 PowerShell 中执行：

```powershell
$env:PPT_SERVICE_SMOKE_CONFIRM = 'isolated'
python -m scripts.service_smoke
```

脚本会留下一次演练的合成用户、课件和结果。它需要一个没有其他待执行任务的测试环境；不会调用付费模型。真实课件的生成质量、多人问答和公网部署均不属于这次验收。
