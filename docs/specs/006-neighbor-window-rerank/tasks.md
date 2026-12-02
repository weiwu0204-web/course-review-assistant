---
status: current
verified: 651a9a6
---

# 006 实施任务与 TDD 追踪

拆分原则：共享核心检索改动紧凑（`app/services/retriever.py` 与 `app/services/qa.py` 合计 `+140 / -14` 行，净增 `126` 行），配合可公开复现的四臂消融评测脚本（`scripts/eval_retrieval_rerank.py`），全程按“前置方案会诊 → 红灯测试 → 最小转绿 → 异构代码盲审闭环”推进。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-1, AC-2 | `app/services/retriever.py` | `test_search_context_preserves_prefix_rescues_continuation_and_blocks_freeriders` | `3b116b2`: 缺少 `is_continuation_slide`；`41aa7ad`: 括号 `（接上页）` 漏匹配、入围候选排序偏差 | `455a3ea`, `7520e85`, `651a9a6` | `[x]` |
| T2 | AC-3, AC-4 | `app/services/retriever.py`, `app/services/qa.py` | `test_search_context_breaks_single_file_monopoly_respects_scope_and_keeps_verifier_pure` | `3b116b2`: 缺少 `BM25Index.search_context` | `455a3ea`, `651a9a6` | `[x]` |
| T3 | AC-5 | `scripts/eval_retrieval_rerank.py` | `test_eval_retrieval_rerank_reports_four_arm_ablation_without_rank1_regression` | `3b116b2`: 缺少评测模块；`41aa7ad`: 零分续页混入共享二元词、缺少末席独立题断言 | `455a3ea`, `7520e85`, `651a9a6` | `[x]` |

## 验证收尾清单
- [x] 全部 AC 及异构盲审发现项均已回填红绿提交证据（`3b116b2` → `455a3ea`；盲审加固 `41aa7ad` → `7520e85` / `651a9a6`）
- [x] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`（332 通过、11 跳过）、`node tests/test_coverage_ui.js` 全部通过
- [x] 运行 `python -m scripts.eval_retrieval_rerank` 更新 [评测说明](../../../eval/README.md)
- [x] 完成 Codex 异构代码盲审、[review.md](review.md) 与 [验收记录](../../runbooks/service-verification.md) 更新
