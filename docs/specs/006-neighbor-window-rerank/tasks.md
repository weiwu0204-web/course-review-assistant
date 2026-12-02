---
status: current
verified: a2a2ce4
---

# 006 实施任务与 TDD 追踪

拆分原则：预计业务与评测脚本改动紧凑清晰，先提交失败验收测试（Red），再最小实现转绿并跑出四臂消融评测对比（Green），最后经 Codex 独立代码盲审闭环。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-1, AC-2 | `app/services/retriever.py` | `test_search_context_preserves_prefix_rescues_continuation_and_blocks_freeriders` | 待回填 | 待回填 | `[ ]` |
| T2 | AC-3, AC-4 | `app/services/retriever.py`, `app/services/qa.py` | `test_search_context_breaks_single_file_monopoly_respects_scope_and_keeps_verifier_pure` | 待回填 | 待回填 | `[ ]` |
| T3 | AC-5 | `scripts/eval_retrieval_rerank.py` | `test_eval_retrieval_rerank_reports_four_arm_ablation_without_rank1_regression` | 待回填 | 待回填 | `[ ]` |

## 验证收尾清单
- [ ] 全部 AC 已回填红绿提交证据
- [ ] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`、`node tests/test_coverage_ui.js` 全部通过
- [ ] 运行 `python -m scripts.eval_retrieval_rerank` 更新 [评测说明](../../../eval/README.md)
- [ ] 完成 Codex 异构代码盲审、`review.md` 与 [验收记录](../../runbooks/service-verification.md) 更新
