# data 目录说明

`pairs.jsonl`（候选对输入）与 `labels.jsonl`（人工标注）各 30 行，由 `scripts/build_samples.py` 生成；手工修改会被 `build_samples.py --check` 与 `tests/test_data_integrity.py` 判为漂移。

## 1 虚构约定

| 项 | 约定 | 原因 |
| --- | --- | --- |
| 企业名称 / 行业 / 经营范围 | 全部人造组合 | 不得出现任何真实企业信息 |
| 统一社会信用代码 | `91000000` + 9 位主体标识 + 1 位校验字符，行政区划段固定 `000000` | GB 32100 中不存在该区划，不可能对应真实主体 |
| 官网域名 | 统一使用 RFC 2606 保留的 `.example` 顶级域 | 不指向真实网站，也不会被误当真实链接 |
| 城市 / 规模 | 真实行政区划与常见人数区间 | 只用于字段口径差异（地级市 vs 区级、年报口径差异） |

## 2 候选对字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `candidate_id` | string | `cand-0001` … `cand-0030`，与输出一一对应 |
| `needs_ai` | bool | 召回层是否标记需要 AI 判定；本批全为 true |
| `similarity` | number | 召回相似度 0–1（公式见第 4 节） |
| `match_rules` | string[] | 命中的召回规则，只覆盖传入模型的字段（不含信用代码比较） |
| `a` / `b` | object | 两侧企业记录，字段相同 |

每侧 8 个字段：`registered_name`、`normalized_name`、`industry`、`city`、`scale`、`website_domain`、`scope_summary`（≤200 字）、`source_channel`；另有 `uscc` 只留在系统侧，不进入提示词。`cand-0030` 的 a 侧还带 `contact_name` / `phone` / `email` / `wechat` 四个联系人字段，且 `scope_summary` 里重复出现同值文本；请求构造时按值替换为 `[已隐去]` 并计数，投影后的 payload 仍只有上述 8 键。候选对级另有派生布尔 `codes_differ_hint`（两侧有码且不同 True、相同 False、任一缺码 None），不含代码本身。

## 3 标注字段

| 字段 | 说明 |
| --- | --- |
| `label` | `same_entity` / `affiliated` / `different` / `uncertain`，记录工商登记事实层面的真实关系 |
| `fact` | 事实依据（同一代码、名称变更、母子公司持股、串号冲突等） |
| `annotated_by` | 标注批次 `manual-baseline-v1` |

标注分布：same_entity 10、affiliated 10、different 8、uncertain 2。

## 4 相似度与规则

`similarity = 0.55*名称相似度 + 0.15*同城 + 0.12*同域名 + 0.10*同行业 + 0.08*经营范围相似度`（两位小数）。
名称/经营范围相似度用 `difflib.SequenceMatcher`；城市比较会去掉「市/区/县/省」再比。

`match_rules` 取值集合：`normalized_name_exact`、`normalized_name_ratio>=0.90`、`normalized_name_ratio>=0.75`、`brand_token_equal`、`city_equal`、`domain_equal`、`industry_equal`、`scope_overlap>=0.50`、`source_channel_equal`。

## 5 重点样例

| candidate_id | 看点 |
| --- | --- |
| `cand-0003` | 同一代码的名称变更；模型看不到代码，判成 affiliated（已知漏判） |
| `cand-0012` / `cand-0015` | 分公司 / 办事处：名称含分支机构标记，应判 affiliated |
| `cand-0023` / `cand-0026` / `cand-0028` | 同音字、形近字：应判 different |
| `cand-0029` | 两侧名称与官网一致但代码不同（名录串号）：标注 uncertain，验证 AC2 强制降级 |
| `cand-0030` | 一侧只剩名称：关键字段缺失，应判 uncertain；同时该侧混入联系人姓名 / 手机 / 邮箱 / 微信，请求构造时值级替换为 `[已隐去]`（`tests/test_pii_redaction.py`） |

## 6 重新生成

```
python scripts/build_samples.py            # 覆盖写回两个 jsonl
python scripts/build_samples.py --check    # 只比对，末行 DATA OK 表示与磁盘一致
```
