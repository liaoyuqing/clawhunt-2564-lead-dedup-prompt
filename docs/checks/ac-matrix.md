# AC 对照（代码 · 测试 · 证据 · 实测值）

本文件的数字全部来自本轮真实运行；日志在 `evidence/`，命令可逐条复跑。

| AC | 需求要点 | 实现（文件#函数） | 断言 / 测试 | 本轮实测 |
| --- | --- | --- | --- | --- |
| AC1 | 30 对样例回放全部通过 Schema 校验 | `schema/lead_dedup.output.schema.json`（Draft 2020-12）+ `src/lead_dedup/postcheck.py#validate_output` | `tests/test_schema_replay.py`（9 例，含 5 个反向用例：非法 relation、4 条 evidence、越界 confidence、多余/缺失字段、evidence.field 不在输入枚举内） | `SCHEMA REPLAY OK (30/30)`，`evidence/schema-replay.log` |
| AC2 | 代码不同却判 same_entity 时，后置校验改判 uncertain（测试用例） | `src/lead_dedup/postcheck.py#validate_output(text, batch, schema=None, records=...)` 从**原始记录**取码；`#_normalize_entry` 的 `uscc_conflict` 分支（relation→uncertain、action→ask、confidence ≤ 0.50、`notices.uscc_conflict_downgraded`）；缺码时 relation 不改、confidence 封顶 0.60、写 `notices.uscc_unavailable` | `tests/test_postcheck_ac2.py`（7 例：冲突降级、校验层报出、同代码不降级、缺代码不降级、冲突不影响 affiliated、真实样例 cand-0029、payload-only 显式告警）；`tests/test_postcheck_records.py`（5 例：请求无码仍按原始记录降级、同码不降、缺码封顶 0.60 + ask、无记录告警、hint 与原始码一致） | 本轮 `cand-0029` 降级 1 条；`evidence/accuracy-run.json` 的 `adjusted_candidates`；`evidence/postcheck-records.log` |
| AC3 | 模型请求体不含手机号、邮箱与联系人姓名 | `src/lead_dedup/request_builder.py#side_payload`（8 字段白名单）+ `#_redact`（值级替换为 `[已隐去]` 并计数）+ `#build_request`（发送前 `find_pii` 与残余敏感值双检，命中抛 `PIILeakError`）+ `src/lead_dedup/privacy.py#collect_sensitive_values` | `tests/test_privacy.py`（4 例）；`tests/test_pii_redaction.py`（4 例：cand-0030 四个联系人值不在请求中、字段集合仍 8、30 条请求零命中且审计可解析、未登记手机号混入仍拒发） | `pii hits in requests 0`、`value-level redactions 1`；30 条请求均不含 `uscc` 字段与两侧代码值，`evidence/accuracy.log`、`evidence/pii-redaction.log` |
| AC4 | 30 对在测试模型端点上 relation 准确率 ≥ 80% | `src/lead_dedup/evaluate.py#evaluate`（`--generated-at`/`SOURCE_DATE_EPOCH` 钉时间，`--adapter mock / http`）+ `src/lead_dedup/mock_model.py#MockEndpoint`（离线、确定性）+ `src/lead_dedup/model_adapter.py#_transport_body`（采样契约校验） | `tests/test_evaluate_accuracy.py`（6 例）；`tests/test_request_completeness.py`（4 例：两侧字段集合与逐字段值、30 条请求字节数与运行记录一致、同对两次构建字节相同、user 消息携带投影 payload）；`tests/test_model_adapter.py`（4 例：传输体无 `_audit`/`sampling`、temp/top_p/seed 篡改即抛、端点工厂、评测记录 adapter 与采样） | `final 29/30 = 96.67%`，末行 `ACCURACY OK`，`evidence/accuracy.log`、`evidence/accuracy-run.json`；两次评测 JSON 逐字节相同 `sha256 690a3afd…`，`evidence/determinism.log` |
| 全局 | 任何情况下不删除记录，只产出建议 | `postcheck.py#validate_output` 的 `guarantees`（records_deleted / applied_actions / db_writes 恒 0）+ `#_destructive_paths` 删除语义扫描 | `tests/test_no_delete.py`（7 例：动作枚举无 delete、relation/action/多余键/理由文本的删除语义均被拒、零副作用、L1 复核队列、源码无破坏性 SQL） | `records deleted 0 | actions applied 0`，`evidence/accuracy.log` |
| 数据 | 30 对虚构样例 + 人工标注（10 对同主体、10 对关联） | `data/pairs.jsonl` + `data/labels.jsonl` + `scripts/build_samples.py` | `tests/test_data_integrity.py`（9 例：数量与 id 对齐、标注分布、虚构约定、经营范围 ≤200 字、除 cand-0030 外 29 条无个人信息、名称→代码一致（除刻意冲突的 cand-0029）、相似度与规则取值、标注字段、生成器可复现） | `DATA OK (30 pairs, 30 labels, affiliated=10, different=8, same_entity=10, uncertain=2)` |

## 复跑

```
python scripts/run_offline.py     # 10 步全绿 -> OFFLINE OK
```

逐步对应：

| step | 命令 | 期望末行 |
| --- | --- | --- |
| 1 | `python -m compileall -q src tests scripts` | 退出码 0，25 个 .py 文件 |
| 2 | `python scripts/build_samples.py --check` | `DATA OK (30 pairs, 30 labels, ...)` |
| 3 | `python scripts/lead_dedup.py validate` | `SCHEMA REPLAY OK (30/30)` |
| 4 | `python scripts/lead_dedup.py evaluate --generated-at 2026-12-12T00:00:00Z` | `ACCURACY OK` |
| 5 | `python -m unittest discover -s tests -p test_request_completeness.py` | `Ran 4 tests ... OK` |
| 6 | `python -m unittest discover -s tests -p test_pii_redaction.py` | `Ran 4 tests ... OK` |
| 7 | `python -m unittest discover -s tests -p test_postcheck_records.py` | `Ran 5 tests ... OK` |
| 8 | `python -m unittest discover -s tests -p test_model_adapter.py` | `Ran 4 tests ... OK` |
| 9 | `python -m unittest discover -s tests` | `Ran 70 tests ... OK` |
| 10 | `python scripts/determinism_check.py` | `DETERMINISM OK (2 runs identical, 30 pairs, sha256=690a3afd...)` |

## 已知漏判

| candidate_id | label | 模型输出 | 原因 |
| --- | --- | --- | --- |
| `cand-0003` | same_entity | affiliated | 同一代码的名称变更（「厦门榕岸建材贸易有限公司」→「厦门榕岸建材有限公司」）；代码不进提示词，模型只能依据名称差异，保守判为关联而不误合并 |
