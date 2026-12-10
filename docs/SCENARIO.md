# 陶瓷藏品印款识别格操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `prepare-segment` | revision, created |
| 2 | `prepare-segment` | revision, created |
| 3 | `activate-segment` | step, changed |
| 4 | `decode-makers-mark` | HTTP 422 |
| 5 | `decode-makers-mark` | status, results |
| 6 | `trace-maker-mark-cost` | total |
| 7 | `issue-accession-attribution` | created, candidate |
| 8 | `inspect-handoff` | freshness |
| 9 | `apply-notice` | sequence |
| 10 | `resolve-handoff` | HTTP 409 |
| 11 | `apply-notice` | sequence |
| 12 | `decode-makers-mark` | status, results |
| 13 | `prepare-segment` | revision, created |
| 14 | `activate-segment` | step |
| 15 | `inspect-handoff` | freshness |
| 16 | `segment-diff` | updated |
| 17 | `restore-segment` | step, revision |
| 18 | `issue-accession-attribution` | created |
| 19 | `resolve-handoff` | changed |
| 20 | `handoff-totals` | current_step |
