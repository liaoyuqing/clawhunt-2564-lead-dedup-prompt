# lead_dedup 提示词 v1 · 模糊候选对的 AI 同主体判定

会员空间平台「招商 AI / 线索查重」环节的判定层交付：提示词 v1 + 输出 Schema + 30 对虚构企业样例与人工标注 + 值级脱敏 + 后置校验（原始记录判信用代码冲突、缺码封顶、删除护栏）+ 离线回归评测。

- 只对召回层标记 `needs_ai=true` 的候选对逐对调用，一对一次请求；
- 模型输入不含统一社会信用代码、联系人姓名、手机号、邮箱、微信号；
- 后置校验：两侧代码都存在且不同时，`same_entity` 强制降级为 `uncertain` 并留痕；
- 只产出建议（merge / link / keep / ask），不含任何删除或写库动作，复核级别 L1。

## 一键复现

环境：Python 3.11+；依赖只有一个 JSON Schema 校验库（`jsonschema`），`pyyaml` 仅用于校验 meta 与代码常量一致。全程离线，不联网、不需要 API Key。

```bash
pip install -r requirements.txt
python scripts/run_offline.py      # 编译 + 数据一致性 + Schema 回放 + 准确率 + 完整性 + 脱敏 + 记录上下文 + 适配器契约 + 70 个用例 + 可复现性
```

实测输出（本轮 `evidence/run-offline.log` 同源）：

```text
step 1/10 compileall          OK   25 个 .py 文件
step 2/10 data check          OK   DATA OK (30 pairs, 30 labels, affiliated=10, different=8, same_entity=10, uncertain=2)
step 3/10 schema replay       OK   SCHEMA REPLAY OK 30/30
step 4/10 accuracy eval       OK   29/30 = 96.67%
step 5/10 request completeness OK   4 个用例通过（30 对 x 两侧 8 字段 + 30 条请求字节）
step 6/10 pii redaction       OK   4 个用例通过（cand-0030 值级替换 + 30 条请求零命中）
step 7/10 postcheck records   OK   5 个用例通过（原始记录判冲突 + 缺码告警）
step 8/10 adapter contract    OK   4 个用例通过（temperature=0 / seed=0 / 无 _audit）
step 9/10 unit tests          OK   70 个用例通过
step 10/10 determinism         OK   2 runs identical (30 pairs, sha256 690a3afdd170)

OFFLINE OK (10/10 steps, 30 samples, schema 30/30, accuracy 29/30 = 96.67%, determinism 2 runs identical)
```

分步命令：

```bash
python scripts/lead_dedup.py validate      # 30 对 Schema 回放，末行 SCHEMA REPLAY OK (30/30)
python scripts/lead_dedup.py evaluate --generated-at 2026-12-12T00:00:00Z   # 钉住时间戳，运行记录可复现；真实网关用 --adapter http
python scripts/lead_dedup.py demo --candidate cand-0029   # 单对：请求 / 模拟响应 / 后置校验全链路
python scripts/build_samples.py --check    # 样例与标注是否与生成器一致
python scripts/determinism_check.py        # 两次独立运行逐字节比对，末行 DETERMINISM OK (..., sha256=...)
```

## 目录

| 路径 | 作用 |
| --- | --- |
| `prompt/lead_dedup_v1.md` | 提示词 v1：关系定义、六级判定顺序、证据与动作规则、硬约束；文件内的 SYSTEM / USER 两段就是运行时文本 |
| `prompt/meta.yaml` | 模型名、采样契约（temperature=0.0 / top_p=1.0 / seed=0 / response_format=json_object）、输入变量、排除项、护栏；与 `constants.py` 逐项一致（有测试比对） |
| `schema/lead_dedup.output.schema.json` | 输出结构：`pairs[]`，每项 5 个字段，evidence 最多 3 条 |
| `schema/example_output.json` | 两条合法输出示例（same_entity+merge、affiliated+link） |
| `data/pairs.jsonl` | 30 对虚构候选对（输入侧，含代码但代码不进提示词） |
| `data/labels.jsonl` | 30 条人工标注（label + 事实依据 + 标注批次） |
| `data/README.md` | 字段字典、虚构约定、相似度公式、标注口径 |
| `src/lead_dedup/request_builder.py` | 8 字段白名单投影、自由文本值级脱敏、采样参数、发送前 PII 拒发、`needs_ai` 过滤；a/b 两侧键集合恒为 8 |
| `src/lead_dedup/postcheck.py` | Schema 校验 + 从原始记录取码判信用代码冲突 + 缺码封顶 0.60 + 动作一致性 + 证据落地 + 删除护栏 |
| `src/lead_dedup/mock_model.py` | 离线模拟模型端点（进程内；可选回环 HTTP） |
| `src/lead_dedup/model_adapter.py` | 端点统一接口：`MockEndpoint` 与 OpenAI 兼容 `HttpEndpoint`；发送前校验采样契约、剥离内部字段 |
| `src/lead_dedup/evaluate.py` | 30 对回归评测、混淆矩阵、运行记录（`--generated-at` / `SOURCE_DATE_EPOCH` 可钉时间，`--adapter mock / http`） |
| `src/lead_dedup/privacy.py` | 手机号 / 邮箱 / 身份证号识别与联系人键识别、联系人敏感值收集 |
| `scripts/build_samples.py` | 30 对样例与标注的生成器（`--check` 比对） |
| `scripts/run_offline.py` | 一键离线自检，10 步全绿才 `OFFLINE OK` |
| `scripts/determinism_check.py` | 可复现性检查：两次评测 / 两次请求构建 / 两次 stdout 逐字节比对 |
| `tests/` | 12 个测试文件、70 个用例 |
| `docs/checks/ac-matrix.md` | AC1–AC4 与代码 / 证据 / 实测值对照 |
| `evidence/` | 本轮 12 份真实运行日志与准确率记录 |

## 采样契约、离线 mock 与真实模型

默认零外发：不联网、不需要 API Key。真实模型接入必须显式 `--adapter http`。

1. **采样固定**：`temperature=0.0`、`top_p=1.0`、`seed=0`、`response_format=json_object`。四个值既在请求顶层，也作为独立 `sampling` 块随传输；`sampling` 与内部审计 `_audit` 都不进 8 字段 payload。`model_adapter._transport_body` 在发出前逐项断言，被篡改即抛 `ValueError`。
2. `MockEndpoint.complete(request)` 是进程内端点，接口形状对齐 chat completions（`choices[0].message.content` 为 JSON 字符串）；它**只读请求体里渲染出来的 user 消息**，因此拿不到标注文件，也不读两侧信用代码——降级规则只能由后置校验触发，不会被 stub 提前规避。判定逻辑是确定性规则模拟（归一名、字号、分支机构标记、集团/控股字样、官网域名品牌段、经营范围重合度、字段完整度），同一输入永远同一输出。
3. `HttpEndpoint` 与 `MockEndpoint` 同接口：从 `OPENAI_BASE_URL`、`OPENAI_API_KEY`（可选 `OPENAI_TIMEOUT`）读私有化网关，POST `{base}/chat/completions`；`python scripts/lead_dedup.py evaluate --adapter http` 即走真实模型。两种端点之间只替换传输层，请求体字段与后置校验不变。
4. 需要真实 HTTP 形态但仍离线时：`python scripts/lead_dedup.py serve-mock --port 0` 启动只绑定回环地址的模拟端点并打印入口，`HttpEndpoint` 指向它即可；不对局域网或公网开放。
5. **96.67% 的口径**：这是离线 stub 契约层的回归基线，不是真实模型在真实工商数据上的准确率。真实模型必须用 `--adapter http` 在客户环境自测并重跑 `evaluate` 作为新基线；本仓库不替客户宣称模型效果。
6. **可复现承诺的边界**：逐字节复现只承诺在 `temperature=0.0` + 固定 `seed=0` 且端点实现确定性的前提下成立；真实网关若忽略 seed 或内部有非确定性调度，只能保证请求侧字节一致，响应侧需按客户网关能力另测。

## 30 对样例说明

| 维度 | 说明 |
| --- | --- |
| 规模 | 30 对，`cand-0001` … `cand-0030` |
| 标注分布 | same_entity 10、affiliated 10（含分公司/办事处/母子公司/兄弟公司）、different 8、uncertain 2 |
| 字段 | 每侧 8 个：登记名称、归一名、行业、城市、规模、官网域名、经营范围摘要（≤200 字）、来源渠道；候选对另有相似度、match_rules 与派生布尔 `codes_differ_hint`（不含代码本身） |
| 虚构约定 | 名称与业务全部人造；信用代码行政区划段固定 `000000`（GB 32100 中不存在该区划）；官网域名统一用保留域 `.example` |
| 相似度 | `0.55*归一名相似度 + 0.15*同城 + 0.12*同域名 + 0.10*同行业 + 0.08*经营范围重合度`，两位小数 |
| 标注口径 | label 记录工商登记事实层面的真实关系，不迁就模型能猜到的答案；每条附 `fact` 说明依据 |
| 陷阱样例 | `cand-0029`：两侧名称、官网完全一致但信用代码不同（名录串号），事实标签为 uncertain，用来验证 AC2 的强制降级 |
| 难例 | `cand-0003`：同一代码的名称变更（「建材贸易」→「建材」），模型只能看到名称差异，判成 affiliated（已知漏判，见下） |
| 脱敏样例 | `cand-0030`：a 侧记录带联系人姓名 / 手机号 / 邮箱 / 微信号，且 `scope_summary` 自由文本里重复出现；请求构造时按值替换为 `[已隐去]` 并计数，字段集合仍为 8 |

## 实测数字（本轮真实输出）

| 指标 | 值 | 证据 |
| --- | --- | --- |
| Schema 回放 | 30/30 通过 | `evidence/schema-replay.log` |
| relation 准确率（final，过完后置校验） | 29/30 = 96.67% | `evidence/accuracy.log`、`evidence/accuracy-run.json` |
| relation 准确率（raw，模型原始判定） | 28/30 = 93.33% | 同上 |
| 后置校验降级 | 1 条（`cand-0029`，same_entity → uncertain） | `evidence/accuracy-run.json` 的 `adjusted_candidates` |
| 值级脱敏 | 1 条（`cand-0030` 的 4 个联系人值在自由文本中被替换） | `evidence/accuracy.log` 的 `value-level redactions 1` |
| 请求含个人信息 | 0 条 | 同上 `pii hits in requests 0` |
| 删除记录 / 已执行动作 | 0 / 0 | 同上 `records deleted 0 / actions applied 0` |
| 单元测试 | 70 个用例（12 个测试文件） | `evidence/unittest.log` |
| 请求字段完整性 | 30 对 × 两侧 8 字段逐字段相等；30 条请求字节数与运行记录一致；同一对两次构建字节相同 | `tests/test_request_completeness.py`（4 例）、`evidence/request-completeness.log` |
| 可复现性（同一进程两次评测） | 运行记录 JSON 逐字节相同，`sha256 690a3afdd170…`（固定 `--generated-at 2026-12-12T00:00:00Z`） | `evidence/determinism.log` |
| 可复现性（两次 stdout） | `evaluate` 与 `demo --candidate cand-0029` 各自两次输出相同，采样四参数固定 | 同上 |
| 唯一漏判 | `cand-0003`（label=same_entity，pred=affiliated） | `evidence/accuracy.log` |

漏判原因：该对是同一代码的名称变更，模型看不到代码，只能依据名称差异；把「同字号不同名」保守判为 affiliated 反而不会误合并，因此按现状保留，并在正文与本文档里如实记录。

## AC 对照

| AC | 落点 | 证据 |
| --- | --- | --- |
| 1. 30 对回放全部通过 Schema 校验 | `postcheck.validate_output` + `jsonschema` Draft 2020-12 | `SCHEMA REPLAY OK (30/30)`；`tests/test_schema_replay.py` 9 个用例（含反向：非法 relation / 4 条证据 / 越界 confidence / 多余字段 / 越界 evidence.field） |
| 2. 代码不同却判 same_entity 时强制降级为 uncertain | `postcheck.validate_output(..., records=...)` 从**原始记录**取码；`_normalize_entry` 的 `uscc_conflict` 分支 | `tests/test_postcheck_ac2.py` 7 个用例（含缺码封顶、payload-only 告警）+ `tests/test_postcheck_records.py` 5 个用例；本轮 `cand-0029` 实测降级 1 条 |
| 3. 请求体不含手机号、邮箱、联系人姓名 | `request_builder.side_payload` 白名单 + 值级脱敏 + `privacy.find_pii` 发送前断言 | `tests/test_privacy.py` 4 个用例、`tests/test_pii_redaction.py` 4 个用例；`cand-0030` 值级替换 1 条，30 条请求 `pii hits 0`；未登记手机号混入仍抛 `PIILeakError` |
| 4. 30 对在测试模型端点上 relation 准确率 ≥80% | `evaluate.evaluate(..., adapter="mock")` + 离线 stub；`--generated-at` 钉时间 | `29/30 = 96.67%`，末行 `ACCURACY OK`；`tests/test_request_completeness.py` 逐条断言字段/字节；两次评测 JSON 相同 `sha256 690a3afd…` |

## 设计决策

1. **信用代码不进提示词**。需求列出的模型输入只有名称、归一名、行业、城市、域名、经营范围、来源、相似度与 match_rules。代码留在系统侧给后置校验用：模型不会因为看到代码而绕过名称证据，标识信息也不出内网。代价是名称变更这类仅凭代码可判的样例会漏判（见 `cand-0003`），这属于「宁可 ask/link 也不误合并」的取舍。
2. **证据必须可落地**。evidence 的 `field` 限定在输入字段枚举内，`a_value`/`b_value` 必须是输入字段的字面子串（字段为空时写「（缺失）」），否则判 `evidence_not_grounded`。这样评审能直接核对，模型也无法编造法人、许可证号、电话。
3. **动作与关系、置信度三向一致**。`merge` 只允许 `same_entity` 且 confidence ≥ 0.90；`link` 只允许 `affiliated` 且 ≥ 0.75；`different` 只能 `keep`；不一致即判缺陷。
4. **只产出建议**。管道没有任何写库或删除路径（`test_no_delete.py` 扫描源码中的破坏性 SQL 关键字，并断言 `records_deleted / applied_actions / db_writes` 恒为 0），merge/link 一律进 L1 人工复核队列。
5. **提示词文件即运行时文本**。`request_builder.load_prompt` 直接解析 `prompt/lead_dedup_v1.md` 的 SYSTEM 与 USER 两段，避免文档与线上提示词漂移；`tests/test_meta_consistency.py` 再比对 meta.yaml 与代码常量。

## 限制

- 本仓库交付判定层（提示词 / Schema / 校验 / 评测），不包含召回层与 CRM 落库；合并与关联请求由客户系统在 L1 确认后发起。
- 准确率是在自建离线 stub + 自撰虚构样例上的**契约层回归基线**，不等于真实模型在真实工商数据上的表现；换真实模型后用 `python scripts/lead_dedup.py evaluate --adapter http` 重跑作为新基线。
- 样例共 30 对，规模只够做回归门禁，不足以做统计显著的模型对比。
