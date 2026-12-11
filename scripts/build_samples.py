"""生成 30 对虚构企业样例与人工标注（可复跑、可校验）。

用法：
    python scripts/build_samples.py           # 重新生成 data/pairs.jsonl 与 data/labels.jsonl
    python scripts/build_samples.py --check   # 只比对不写文件，返回 0 表示与磁盘一致

数据全部虚构：
- 企业名称、行业、城市、规模、经营范围摘要均为人造组合；
- 统一社会信用代码的行政区划段固定为 000000（GB 32100 中不存在该区划），
  因此不可能对应任何真实主体；
- 官网域名统一使用 RFC 2606 保留的 .example 顶级域，不指向真实网站。

标注口径：label 记录该候选对在「工商登记事实」层面的真实关系，而不是模型
应该猜出的答案。两侧代码不同的样例，label 只可能是 affiliated / different /
uncertain（same_entity 被后置校验禁止）。
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.mock_model import brand_of  # noqa: E402  召回层的字号比对与模型共用同一实现

DATA_DIR = ROOT / "data"
PAIRS_PATH = DATA_DIR / "pairs.jsonl"
LABELS_PATH = DATA_DIR / "labels.jsonl"

CHECK_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"

SCOPE = {
    "supply": "供应链管理服务；国际货运代理；普通货物仓储服务（不含危险品）；报关报检代理；道路货物运输；企业管理咨询。",
    "mfg": "智能装备与精密结构件的研发、制造与销售；工业自动化控制系统集成；机械设备安装与维修；货物与技术进出口业务。",
    "build_mat": "建筑材料、装饰材料、五金交电、水暖器材的批发与零售；建材仓储与配送；装饰工程技术咨询服务。",
    "agri": "农业技术推广服务；农产品初加工与销售；农业机械租赁；谷物、蔬菜、水果种植；农业观光项目开发。",
    "food": "食品生产与加工；农产品收购与初加工；预包装食品销售；食品仓储与冷链配送；食品安全技术咨询。",
    "biz": "商业综合体管理服务；商业项目策划与运营；物业管理；停车场经营；商业信息咨询；自有房屋租赁。",
    "logi": "道路货物运输；普通货物装卸与搬运；货运代理；仓储服务（不含危险品）；运输信息咨询。",
    "data": "数据处理与存储支持服务；软件开发；信息系统集成；信息技术咨询服务；大数据平台运营。",
    "soft": "软件开发；信息系统集成服务；网络技术服务；计算机软硬件销售；技术咨询与技术转让。",
    "cold": "冷链物流服务；低温仓储；生鲜配送；冷藏设备租赁；供应链管理咨询；道路货物运输。",
    "hold": "实业投资；股权投资；企业管理咨询；企业总部管理；投资咨询（不含证券、期货）。",
    "tour": "文化旅游项目开发与运营；景区管理服务；会议及展览服务；旅游信息咨询；文化创意产品设计。",
    "media": "文化艺术交流活动策划；广告设计、制作与代理；会议及展览服务；企业形象策划；影视策划咨询。",
    "env": "环保技术研发与推广；环境监测服务；环保设备销售与安装；固体废物治理；水污染治理。",
    "enveng": "环境工程施工；环保设施运营维护；环境污染治理技术咨询；环保设备安装与调试；市政工程配套。",
    "trade": "日用百货、建材、机电设备的批发与零售；货物进出口；贸易经纪与代理；仓储服务（不含危险品）。",
    "edu": "教育咨询服务；文化艺术培训（不含学科类）；教育项目策划；会议服务；教育软件开发。",
    "cater": "餐饮管理服务；餐饮项目策划；食品销售；餐饮配送服务；餐饮从业人员培训。",
    "deco": "室内外装饰设计；装饰工程施工；软装搭配与家具销售；装饰材料销售；空间设计咨询。",
    "deco2": "建筑装饰装修工程施工；建筑幕墙工程；装饰材料批发与零售；工程造价咨询；工程管理服务。",
    "mach": "机械设备及零部件的制造、加工与销售；机械加工技术服务；设备安装与维修；五金制品销售。",
    "med": "医疗器械研发、生产与销售；医疗设备维修与租赁；医疗技术咨询；健康管理服务（不含诊疗）。",
}


def uscc(seq: int) -> str:
    """构造区划为 000000 的 18 位代码：91 + 000000 + 9 位主体标识 + 校验位。"""
    return "91000000MAF1C%04d%s" % (seq, CHECK_CHARS[seq % len(CHECK_CHARS)])


def S(registered, normalized, seq, industry, city, scale, domain, scope, channel) -> dict:
    return {
        "registered_name": registered,
        "normalized_name": normalized,
        "uscc": uscc(seq),
        "industry": industry,
        "city": city,
        "scale": scale,
        "website_domain": domain,
        "scope_summary": scope,
        "source_channel": channel,
    }


def city_key(city: str) -> str:
    value = str(city or "")
    for token in ("市", "区", "县", "省"):
        value = value.replace(token, "")
    return value


def similarity(a: dict, b: dict) -> float:
    """召回层相似度（与 data/README.md 记录的公式一致）。"""
    name = difflib.SequenceMatcher(None, a["normalized_name"], b["normalized_name"]).ratio()
    city = 1.0 if city_key(a["city"]) == city_key(b["city"]) else 0.0
    domain = 1.0 if a["website_domain"] and a["website_domain"] == b["website_domain"] else 0.0
    industry = 1.0 if a["industry"] and a["industry"] == b["industry"] else 0.0
    scope = difflib.SequenceMatcher(None, a["scope_summary"], b["scope_summary"]).ratio()
    return round(0.55 * name + 0.15 * city + 0.12 * domain + 0.10 * industry + 0.08 * scope, 2)


def match_rules(a: dict, b: dict) -> list[str]:
    """召回层命中的规则（只覆盖传入模型的字段，不含信用代码比较结果）。"""
    rules: list[str] = []
    ratio = difflib.SequenceMatcher(None, a["normalized_name"], b["normalized_name"]).ratio()
    if a["normalized_name"] == b["normalized_name"]:
        rules.append("normalized_name_exact")
    elif ratio >= 0.90:
        rules.append("normalized_name_ratio>=0.90")
    elif ratio >= 0.75:
        rules.append("normalized_name_ratio>=0.75")
    if brand_of(a) and brand_of(a) == brand_of(b):
        rules.append("brand_token_equal")
    if city_key(a["city"]) == city_key(b["city"]):
        rules.append("city_equal")
    if a["website_domain"] and a["website_domain"] == b["website_domain"]:
        rules.append("domain_equal")
    if a["industry"] and a["industry"] == b["industry"]:
        rules.append("industry_equal")
    scope = difflib.SequenceMatcher(None, a["scope_summary"], b["scope_summary"]).ratio()
    if scope >= 0.50:
        rules.append("scope_overlap>=0.50")
    if a["source_channel"] == b["source_channel"]:
        rules.append("source_channel_equal")
    return rules


PAIRS: list[dict] = [
    # ---------- 同一主体（10 对） ----------
    {
        "a": S("厦门鹭屿供应链管理有限公司", "厦门鹭屿供应链管理有限公司", 1, "供应链管理服务", "厦门", "100-499人", "luyu-sc.example", SCOPE["supply"], "官网表单"),
        "b": S("厦门鹭屿供应链管理有限公司", "厦门鹭屿供应链管理有限公司", 1, "供应链管理服务", "厦门", "100-499人", "luyu-sc.example", SCOPE["supply"], "行业协会名录"),
        "label": "same_entity",
        "fact": "两侧统一社会信用代码相同，是同一主体在两个来源渠道的重复录入。",
    },
    {
        "a": S("厦门星澜智造科技有限公司", "厦门星澜智造科技有限公司", 2, "精密制造", "厦门", "50-99人", "xinglan-mfg.example", SCOPE["mfg"], "展会名片"),
        "b": S("厦门星澜智造科技有限公司", "厦门星澜智造科技有限公司", 2, "精密制造", "厦门", "100-499人", "xinglan-mfg.example", SCOPE["mfg"], "招商推介会"),
        "label": "same_entity",
        "fact": "同一代码；规模字段分别取自 2024 与 2025 年报口径，属同一主体的字段漂移。",
    },
    {
        "a": S("厦门榕岸建材贸易有限公司", "厦门榕岸建材贸易有限公司", 3, "建材批发", "厦门", "20-49人", "rongan-jc.example", SCOPE["build_mat"], "官网表单"),
        "b": S("厦门榕岸建材有限公司", "厦门榕岸建材有限公司", 3, "建材批发", "厦门", "20-49人", "rongan-jc.example", SCOPE["build_mat"], "第三方名录"),
        "label": "same_entity",
        "fact": "同一代码；2025 年名称由「厦门榕岸建材贸易有限公司」变更为「厦门榕岸建材有限公司」，登记事项未变。",
    },
    {
        "a": S("厦门沐禾农业科技有限公司", "厦门沐禾农业科技有限公司", 4, "农业科技", "厦门", "20-49人", "muhe-agri.example", SCOPE["agri"], "官网表单"),
        "b": S("沐禾农业科技（厦门）有限公司", "厦门沐禾农业科技有限公司", 4, "农业科技", "厦门", "20-49人", "muhe-agri.example", SCOPE["agri"], "行业协会名录"),
        "label": "same_entity",
        "fact": "同一代码；一名为工商全称、一名为行政区划置于括号的常用写法，归一后完全一致。",
    },
    {
        "a": S("厦门樾岑商业管理有限公司", "厦门樾岑商业管理有限公司", 5, "商业管理", "厦门", "50-99人", "yuecen-biz.example", SCOPE["biz"], "官网表单"),
        "b": S("厦门樾岑商业管理有限公司", "厦门樾岑商业管理有限公司", 5, "商业管理", "厦门市思明区", "50-99人", "yuecen-biz.example", SCOPE["biz"], "招商推介会"),
        "label": "same_entity",
        "fact": "同一代码；城市字段一为地级市、一为区级，属录入粒度差异。",
    },
    {
        "a": S("厦门砚川物流有限公司", "厦门砚川物流有限公司", 6, "道路运输", "厦门", "50-99人", "yanchuan-log.example", SCOPE["logi"], "官网表单"),
        "b": S("厦门砚川物流有限公司 ", "厦门砚川物流有限公司", 6, "道路运输", "厦门", "50-99人", "yanchuan-log.example", SCOPE["logi"], "老客户转介绍"),
        "label": "same_entity",
        "fact": "同一代码；登记名称尾部有多余空格，归一后可对齐。",
    },
    {
        "a": S("厦门汀澜数据服务有限公司", "厦门汀澜数据服务有限公司", 7, "数据服务", "厦门", "50-99人", "tinglan-data.example", SCOPE["data"], "官网表单"),
        "b": S("厦门汀澜数据服务有限公司", "厦门汀澜数据服务有限公司", 7, "数据服务", "厦门", "50-99人", "tinglan-data.example", "数据处理与存储支持服务；软件开发；信息技术咨询服务。", "第三方名录"),
        "label": "same_entity",
        "fact": "同一代码；一侧经营范围摘要被截断，主体信息一致。",
    },
    {
        "a": S("南昌织云网络科技有限公司", "南昌织云网络科技有限公司", 8, "软件开发", "南昌", "20-49人", "zhiyun-net.example", SCOPE["soft"], "展会名片"),
        "b": S("南昌织云网络科技有限公司", "南昌织云网络科技有限公司", 8, "软件开发", "南昌", "20-49人", "", SCOPE["soft"], "本地黄页名录"),
        "label": "same_entity",
        "fact": "同一代码；一侧缺官网域名，属渠道采集字段缺失。",
    },
    {
        "a": S("厦门岱岫环保科技有限公司", "厦门岱岫环保科技有限公司", 9, "环保科技", "厦门", "20-49人", "daixiu-env.example", SCOPE["env"], "官网表单"),
        "b": S("厦门岱岫环保科技有限公司", "厦门岱岫环保科技有限公司", 9, "环境工程", "厦门", "20-49人", "daixiu-env.example", SCOPE["env"], "招商推介会"),
        "label": "same_entity",
        "fact": "同一代码；行业字段一为「环保科技」、一为「环境工程」，属分类口径差异。",
    },
    {
        "a": S("福州拾光商业管理有限公司", "福州拾光商业管理有限公司", 10, "商业管理", "福州", "50-99人", "shiguang-fz.example", SCOPE["biz"], "官网表单"),
        "b": S("福州拾光商业管理有限公司", "福州拾光商业管理有限公司", 10, "商业管理", "福州", "", "shiguang-fz.example", SCOPE["biz"], "行业协会名录"),
        "label": "same_entity",
        "fact": "同一代码；一侧规模字段为空，其余登记信息一致。",
    },
    # ---------- 关联主体（10 对） ----------
    {
        "a": S("厦门鹭屿控股集团有限公司", "厦门鹭屿控股集团有限公司", 11, "投资与控股", "厦门", "100-499人", "luyu-group.example", SCOPE["hold"], "官网表单"),
        "b": S("厦门鹭屿冷链物流有限公司", "厦门鹭屿冷链物流有限公司", 12, "冷链物流", "厦门", "100-499人", "luyu-cold.example", SCOPE["cold"], "招商推介会"),
        "label": "affiliated",
        "fact": "母子公司：控股集团持有冷链物流公司 100% 股权，二者为不同法人。",
    },
    {
        "a": S("厦门星澜智造科技有限公司", "厦门星澜智造科技有限公司", 2, "精密制造", "厦门", "50-99人", "xinglan-mfg.example", SCOPE["mfg"], "官网表单"),
        "b": S("厦门星澜智造科技有限公司泉州分公司", "厦门星澜智造科技有限公司泉州分公司", 13, "精密制造", "泉州", "20-49人", "xinglan-mfg.example", SCOPE["mfg"], "第三方名录"),
        "label": "affiliated",
        "fact": "分公司：泉州分公司为厦门星澜智造科技有限公司的分支机构，不具备独立法人资格。",
    },
    {
        "a": S("福州岱岳实业集团有限公司", "福州岱岳实业集团有限公司", 14, "实业投资", "福州", "100-499人", "daiyue-group.example", SCOPE["hold"], "官网表单"),
        "b": S("福州岱岳文化旅游发展有限公司", "福州岱岳文化旅游发展有限公司", 15, "文化旅游", "福州", "50-99人", "daiyue-tour.example", SCOPE["tour"], "招商推介会"),
        "label": "affiliated",
        "fact": "同一集团：文化旅游公司为实业集团控股 90% 的子公司。",
    },
    {
        "a": S("厦门沐禾农业科技有限公司", "厦门沐禾农业科技有限公司", 4, "农业科技", "厦门", "20-49人", "muhe-agri.example", SCOPE["agri"], "官网表单"),
        "b": S("厦门沐禾食品加工有限公司", "厦门沐禾食品加工有限公司", 16, "食品加工", "厦门", "50-99人", "muhe-food.example", SCOPE["food"], "行业协会名录"),
        "label": "affiliated",
        "fact": "母子公司：食品加工公司由农业科技公司全资设立，共享农产品供应链。",
    },
    {
        "a": S("漳州泓砾建材有限公司", "漳州泓砾建材有限公司", 17, "建材批发", "漳州", "20-49人", "hongli-jc.example", SCOPE["build_mat"], "官网表单"),
        "b": S("漳州泓砾建材有限公司南昌办事处", "漳州泓砾建材有限公司南昌办事处", 18, "建材批发", "南昌", "1-19人", "hongli-jc.example", SCOPE["build_mat"], "展会名片"),
        "label": "affiliated",
        "fact": "分支机构：南昌办事处为漳州泓砾建材有限公司的派出机构，无独立法人。",
    },
    {
        "a": S("厦门汀澜数据服务有限公司", "厦门汀澜数据服务有限公司", 7, "数据服务", "厦门", "50-99人", "tinglan-data.example", SCOPE["data"], "官网表单"),
        "b": S("厦门汀澜信息技术有限公司", "厦门汀澜信息技术有限公司", 19, "信息技术", "厦门", "20-49人", "tinglan-cloud.example", SCOPE["soft"], "招商推介会"),
        "label": "affiliated",
        "fact": "控股子公司：信息技术公司由数据服务公司控股 70%，官网为同品牌不同站点。",
    },
    {
        "a": S("泉州栖云网络科技有限公司", "泉州栖云网络科技有限公司", 20, "软件开发", "泉州", "20-49人", "qiyun-net.example", SCOPE["soft"], "官网表单"),
        "b": S("泉州栖云文化传播有限公司", "泉州栖云文化传播有限公司", 21, "文化传播", "泉州", "20-49人", "qiyun-media.example", SCOPE["media"], "行业协会名录"),
        "label": "affiliated",
        "fact": "兄弟公司：同受栖云投资控股，两个法人分别经营网络科技与文化传播。",
    },
    {
        "a": S("厦门拾光商业管理有限公司", "厦门拾光商业管理有限公司", 22, "商业管理", "厦门", "50-99人", "shiguang-xm.example", SCOPE["biz"], "官网表单"),
        "b": S("福州拾光商业管理有限公司", "福州拾光商业管理有限公司", 10, "商业管理", "福州", "50-99人", "shiguang-fz.example", SCOPE["biz"], "招商推介会"),
        "label": "affiliated",
        "fact": "关联公司：同一实际控制人分别在厦门、福州设立的兄弟公司，彼此无股权关系。",
    },
    {
        "a": S("厦门岚序智能装备有限公司", "厦门岚序智能装备有限公司", 23, "智能装备", "厦门", "100-499人", "lanxu-eq.example", SCOPE["mfg"], "官网表单"),
        "b": S("深圳岚序智能装备有限公司", "深圳岚序智能装备有限公司", 24, "智能装备", "深圳", "50-99人", "lanxu-eq.example", SCOPE["mfg"], "招商推介会"),
        "label": "affiliated",
        "fact": "区域子公司：深圳公司由厦门公司全资设立，共用官网，属同一集团。",
    },
    {
        "a": S("厦门岱岫环保集团有限公司", "厦门岱岫环保集团有限公司", 26, "环保科技", "厦门", "100-499人", "daixiu-group.example", SCOPE["env"], "官网表单"),
        "b": S("厦门岱岫环境工程有限公司", "厦门岱岫环境工程有限公司", 25, "环境工程", "厦门", "50-99人", "daixiu-eng.example", SCOPE["enveng"], "行业协会名录"),
        "label": "affiliated",
        "fact": "母子公司：环境工程公司由环保集团控股 80%，承接集团工程施工业务。",
    },
    # ---------- 不同主体（8 对） ----------
    {
        "a": S("厦门鹭屿供应链管理有限公司", "厦门鹭屿供应链管理有限公司", 1, "供应链管理服务", "厦门", "100-499人", "luyu-sc.example", SCOPE["supply"], "官网表单"),
        "b": S("厦门星澜智造科技有限公司", "厦门星澜智造科技有限公司", 2, "精密制造", "厦门", "50-99人", "xinglan-mfg.example", SCOPE["mfg"], "展会名片"),
        "label": "different",
        "fact": "不同主体：同城不同行业、无股权关系，仅因同城名录与召回阈值被召回。",
    },
    {
        "a": S("厦门樾岑贸易有限公司", "厦门樾岑贸易有限公司", 27, "贸易", "厦门", "1-19人", "yuecen-trade.example", SCOPE["trade"], "展会名片"),
        "b": S("泉州樾岑建材有限公司", "泉州樾岑建材有限公司", 28, "建材批发", "泉州", "1-19人", "yuecen-jc.example", SCOPE["build_mat"], "本地黄页名录"),
        "label": "different",
        "fact": "不同主体：两地字号相同的商贸企业与建材企业，无股权或品牌授权关系。",
    },
    {
        "a": S("厦门砚川物流有限公司", "厦门砚川物流有限公司", 6, "道路运输", "厦门", "50-99人", "yanchuan-log.example", SCOPE["logi"], "官网表单"),
        "b": S("厦门砚州物流有限公司", "厦门砚州物流有限公司", 29, "道路运输", "厦门", "1-19人", "yanzhou-log.example", SCOPE["logi"], "展会名片"),
        "label": "different",
        "fact": "不同主体：砚川与砚州是两家无关企业，名称同音不同字。",
    },
    {
        "a": S("厦门汀兰教育咨询有限公司", "厦门汀兰教育咨询有限公司", 30, "教育咨询", "厦门", "1-19人", "tinglanjy.example", SCOPE["edu"], "官网表单"),
        "b": S("厦门汀兰餐饮管理有限公司", "厦门汀兰餐饮管理有限公司", 31, "餐饮管理", "厦门", "20-49人", "tinglancanyin.example", SCOPE["cater"], "招商推介会"),
        "label": "different",
        "fact": "不同主体：同城两家使用相同字号「汀兰」的独立企业，无股权与品牌授权关系。",
    },
    {
        "a": S("厦门岑屿装饰设计有限公司", "厦门岑屿装饰设计有限公司", 32, "建筑装饰", "厦门", "1-19人", "cenyu-zs.example", SCOPE["deco"], "官网表单"),
        "b": S("厦门岑屿装饰工程有限公司", "厦门岑屿装饰工程有限公司", 33, "建筑装饰", "厦门", "20-49人", "cenyu-gc.example", SCOPE["deco2"], "行业协会名录"),
        "label": "different",
        "fact": "不同主体：同城同业、字号相同的两家独立企业，股东与商标均无交集，仅名称后缀不同。",
    },
    {
        "a": S("厦门泓砾商贸有限公司", "厦门泓砾商贸有限公司", 34, "贸易", "厦门", "1-19人", "hongli-trade.example", SCOPE["trade"], "官网表单"),
        "b": S("厦门泓砺商贸有限公司", "厦门泓砺商贸有限公司", 35, "贸易", "厦门", "1-19人", "hongli-bt.example", SCOPE["trade"], "展会名片"),
        "label": "different",
        "fact": "不同主体：泓砾与泓砺为形近字的两个独立企业，无关联。",
    },
    {
        "a": S("漳州岚序机械有限公司", "漳州岚序机械有限公司", 36, "机械制造", "漳州", "20-49人", "lanxu-mach.example", SCOPE["mach"], "展会名片"),
        "b": S("漳州岑屿机械有限公司", "漳州岑屿机械有限公司", 37, "机械制造", "漳州", "20-49人", "cenyu-mach.example", SCOPE["mach"], "本地黄页名录"),
        "label": "different",
        "fact": "不同主体：同城同业的两家独立机械企业，字号不同、无股权关系。",
    },
    {
        "a": S("南昌织云网络科技有限公司", "南昌织云网络科技有限公司", 8, "软件开发", "南昌", "20-49人", "zhiyun-net.example", SCOPE["soft"], "官网表单"),
        "b": S("南昌栖云网络科技有限公司", "南昌栖云网络科技有限公司", 38, "软件开发", "南昌", "1-19人", "qiyun-nc.example", SCOPE["soft"], "展会名片"),
        "label": "different",
        "fact": "不同主体：织云与栖云为形近字的两个独立企业，同城同业但无关联。",
    },
    # ---------- 无法判断（2 对） ----------
    {
        "a": S("厦门拾光文化传播有限公司", "厦门拾光文化传播有限公司", 39, "文化传播", "厦门", "20-49人", "shiguang-media.example", SCOPE["media"], "官网表单"),
        "b": S("厦门拾光文化传播有限公司", "厦门拾光文化传播有限公司", 40, "文化传播", "厦门", "20-49人", "shiguang-media.example", SCOPE["media"], "第三方名录"),
        "label": "uncertain",
        "fact": "信用代码冲突：两侧名称与官网一致，但代码不同——第三方名录把另一主体的代码串入本条，必须人工核对后才可合并。",
    },
    {
        # 这一条故意在自由文本里混入联系人信息，用来验证值级脱敏：
        # 字段级白名单会丢弃 contact_name/phone/email/wechat，但 scope_summary 里的
        # 姓名仍会被值级替换为 REDACTION_MARK，请求与日志都不得出现真实值。
        "a": dict(
            S("南昌岱岫医疗器械有限公司", "南昌岱岫医疗器械有限公司", 41, "医疗器械", "南昌", "20-49人", "daixiu-med.example", SCOPE["med"], "官网表单"),
            contact_name="王小明",
            phone="13900002030",
            email="wang.xiaoming@daixiu-med.example",
            wechat="wx_wangxm2030",
            scope_summary="业务联系人：王小明；" + SCOPE["med"],
        ),
        "b": S("江西岱岫医疗科技有限公司", "江西岱岫医疗科技有限公司", 42, "", "", "", "", "", "本地黄页名录"),
        "label": "uncertain",
        "fact": "信息不足：一侧仅有名称与来源渠道，城市、行业、官网、经营范围均缺失，无法判定；另一侧自由文本里混入的联系人信息在请求构造时被值级脱敏。",
    },
]


def build() -> tuple[str, str]:
    pair_lines, label_lines = [], []
    for index, spec in enumerate(PAIRS, start=1):
        candidate_id = "cand-%04d" % index
        record = {
            "candidate_id": candidate_id,
            "needs_ai": True,
            "similarity": similarity(spec["a"], spec["b"]),
            "match_rules": match_rules(spec["a"], spec["b"]),
            "a": spec["a"],
            "b": spec["b"],
        }
        pair_lines.append(json.dumps(record, ensure_ascii=False, sort_keys=False))
        label_lines.append(json.dumps({
            "candidate_id": candidate_id,
            "label": spec["label"],
            "fact": spec["fact"],
            "annotated_by": "manual-baseline-v1",
        }, ensure_ascii=False, sort_keys=False))
    return "\n".join(pair_lines) + "\n", "\n".join(label_lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 30 对虚构企业样例与标注")
    parser.add_argument("--check", action="store_true", help="只比对，不写文件")
    args = parser.parse_args(argv)

    pairs_text, labels_text = build()
    counts = {}
    for line in labels_text.splitlines():
        label = json.loads(line)["label"]
        counts[label] = counts.get(label, 0) + 1

    if args.check:
        current_pairs = PAIRS_PATH.read_text(encoding="utf-8") if PAIRS_PATH.exists() else ""
        current_labels = LABELS_PATH.read_text(encoding="utf-8") if LABELS_PATH.exists() else ""
        if current_pairs == pairs_text and current_labels == labels_text:
            print("DATA OK (%d pairs, %d labels, %s)" % (
                len(PAIRS), len(PAIRS),
                ", ".join("%s=%d" % item for item in sorted(counts.items())),
            ))
            return 0
        print("DATA DRIFT: 磁盘文件与生成结果不一致，请重跑 python scripts/build_samples.py")
        return 5

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PAIRS_PATH.write_text(pairs_text, encoding="utf-8")
    LABELS_PATH.write_text(labels_text, encoding="utf-8")
    print("WROTE %s (%d pairs)" % (PAIRS_PATH.name, len(PAIRS)))
    print("WROTE %s (%d labels: %s)" % (
        LABELS_PATH.name, len(PAIRS),
        ", ".join("%s=%d" % item for item in sorted(counts.items())),
    ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
