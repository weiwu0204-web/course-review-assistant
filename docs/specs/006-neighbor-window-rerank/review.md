---
status: current
verified: 651a9a6
---

# 006 代码审查记录（含 Codex 方案会诊 + 两轮代码盲审）

- **分支**：`feat/006-neighbor-window-rerank`
- **审查提交范围**：`7430a3f..651a9a6`（共享核心 `app/services/` `+140 / -14` 行，净增 `126` 行；零成本消融评测脚本 `scripts/eval_retrieval_rerank.py` `+409` 行；测试 `tests/test_neighbor_rerank.py` `+283` 行）
- **双点异构协同会话**：Codex Desktop Session `01a2356d-2f70-7b71-9258-b2a1fb749b8f`（模型 `gpt-6.2-sol`，推理强度 `max`，只读沙箱）

## 1. 验收标准核对

| AC 编号 | 对应测试 | 验证层级 | 是否满足 |
|---|---|---|---|
| AC-1 | `test_search_context_preserves_prefix_rescues_continuation_and_blocks_freeriders` | 前 `k-1` 名原位锁定（`Hit@1` 恒等）+ 正分细节后页与零分显式续页（含 `（接上页）`、满榜替换与空席追加）救援断言 | ✅ |
| AC-2 | `test_search_context_preserves_prefix_rescues_continuation_and_blocks_freeriders` | 普通后页 $U_i \le 2s_i$ 防白嫖上限、非续页标题（“连续分配”“自动生成 续表”“文档排版：续表”及超长行截断）拒绝与重复 `(file, page)` 黑名单断言 | ✅ |
| AC-3 | `test_search_context_breaks_single_file_monopoly_respects_scope_and_keeps_verifier_pure` | 全榜单一课件垄断下跨课件代表（$s_x/0.90$）破垄断、`0.2` 微弱正分噪音拒绝、显式续页守席保护及 `scope`（含 `scope=""`）严格兼容断言 | ✅ |
| AC-4 | `test_search_context_breaks_single_file_monopoly_respects_scope_and_keeps_verifier_pure` | `qa.answer_stream` 注入 `p+1` 原文、`demo=True` 首位引用、存量 `kb.json` 反序列化免重建及 `CitationVerifier` 对相邻页伪造引用继续判 `weak` 断言 | ✅ |
| AC-5 | `test_eval_retrieval_rerank_reports_four_arm_ablation_without_rank1_regression` | 32 题纯化基准（含 6 道严格零分续页、2 道唯一金页位于第 5 席的独立对照题）四臂消融对比、CLI 参数脱敏与外部 JSON 校验断言 | ✅ |

## 2. 架构与安全不变量核查
- [x] **双端共享纯函数边界**：`retriever.py` 与 `qa.py` 未引入任何数据库会话、用户 ID 或对象存储耦合，`tests/test_architecture.py` 通过，桌面版与服务版同步受益且存量知识库 JSON 与 Redis 缓存零重建。
- [x] **召回重排与单页核验解耦**：`BM25Index.search()` 保持原纯单页排序语义不变，`CitationVerifier._rank_of` 不受相邻页加分干扰，假引用拦截率零退化。
- [x] **零新增依赖与零付费调用**：纯 Python 标准库实现，`eval_retrieval_rerank.py` 全程本地亚毫秒执行（`p50 0.09 ms / p95 0.12 ms`）。
- [x] **被删除的代码**：逐行核查 `retriever.py` 与 `qa.py` 被重构的 14 行——`BM25Index.search` 仅将内联词频打分循环提炼为共享 `_raw_scores(query)`，排序、四位小数舍入与 `if scope:` 过滤语义 100% 等价保留。

## 3. 双智能体协同发现与 TDD 闭环记录
1. **编码前方案会诊（拦截算法方向性缺陷）**：
   - Codex 用算术反例证明初版“全榜双向线性平滑”存在次页翻转首位（`9.9` 反超 `10.0`）与零分新章节白嫖挤走末席真答案两大缺陷，并证明硬性 `max_per_file=3` 会在其他课件仅有 `0.1` 分噪音时误杀同课件真搭档；据此收敛出「保 `k-1` 争末席 + 普通后页 $\le 2s_i$ 封顶 + 全榜单一课件温和破垄断」定稿方案。
2. **编码后第一轮盲审与第二轮复核（红灯提交 `41aa7ad` → 修复提交 `7520e85`、`651a9a6`）**：
   - 修复括号续页正则漏匹配 `（接上页）`、移除过宽的空白/冒号尾缀分隔符并改用完整首行长度判断防止截断伪造行尾；
   - 修正两类候选同时通过各自守席门槛后统一按 `(util, raw, -idx)` 择优（而非按超额差值 `margin` 比较）；
   - 恢复 `if scope:` 空字符串兼容语义，确保桌面端未选单文件过滤传 `scope=""` 时与 `BM25Index.search` 一致；
   - 纯化公开评测基准（消除 `split_zero_cont` 续页残留二元词重叠，补齐 2 道唯一金页恰在第 5 名末席的单页防退化题），锁定 `@5` 深度并加固外部 JSON 题集校验与 CLI 参数脱敏。
   - 规模说明：核心业务代码（`app/services/`）净增仅 `126` 行；总提交行数含独立离线评测基准脚本 `scripts/eval_retrieval_rerank.py` 与单元测试，职责单一且便于复现实验。

## 4. 规则沉淀（防再犯检查）
- [x] 本次前置算法会诊成功在编码前消除了双向平滑的负优化返工，验证了仓库复杂算法任务启用“方案会诊 + 代码盲审”双点协同的有效性。
