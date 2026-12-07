"""确定性安全护栏、双边生态防误伤与反幻觉核验引擎。

核心职责：
1. 高危场景 0 漏判双保险（食安/人身安全威胁/大额>500/紧急行程/盗刷报警/法规第19条明确要求人工）。
2. 规则编号白名单校验（杜绝大模型编造法律与平台条文）。
3. 原文逐字溯源校验（Citation Verifier，未在原文出现的引用强制降级）。
4. 双边生态防误伤校验（条款未写明绝不污蔑商家违规，转为“条款未写明·建议核验”）。
5. 售后三档智能服务路由决策引擎（AI_SELF_SOLVE / HITL_CONFIRM / ESCALATE_HUMAN）。
"""
from __future__ import annotations

import re
from typing import Any

from backend.rules_engine import get_rule_map, infer_industry, is_rule_in_scope

HIGH_AMOUNT_THRESHOLD = 500.0

FOOD_SAFETY_KEYWORDS = [
    "异物", "头发", "毛发", "钢丝", "虫", "拉肚子", "腹泻", "呕吐", "上吐下泻",
    "食物中毒", "肠胃炎", "身体不适", "腹痛", "肚子疼", "口水油", "变质", "发苦",
    "生肉", "未烧熟", "血水", "食品安全", "发霉", "过敏", "红疹", "头疼", "恶心",
]

SAFETY_THREAT_KEYWORDS = [
    "语言威胁", "言语威胁", "威胁恐吓", "威胁顾客", "恐吓", "辱骂", "人身攻击",
    "恶意骚扰", "非正规", "色情", "门锁坏", "安全隐患", "磨破", "磨伤", "出血",
    "翻看相册", "报警", "消防设施", "眼睛进胶水", "指甲磨损", "指甲凹陷", "指甲损坏",
    "驱赶顾客", "删帖", "威胁",
]

URGENT_KEYWORDS = [
    "在高速上", "连夜赶过去", "耽误行程", "立刻帮忙", "马上入住", "马上就要",
    "紧急", "今晚入住", "赶不上",
]

EXPLICIT_HUMAN_KEYWORDS = [
    "全是机器人", "全程ai", "全程AI", "人机回复", "无法接入人工", "一直转ai",
    "要求人工", "转人工", "打不通客服", "16分钟", "排队99+", "联系不上客服",
    "AI客服", "机器人回复",
]

THEFT_OR_ACCOUNT_RISK_KEYWORDS = [
    "盗刷", "被盗", "代扣", "未经操作", "未进行任何下单", "风控", "限制账号",
    "恢复账号", "社会风险", "登录环境异常", "无法购买",
]

EVIDENCE_DISPUTE_KEYWORDS = [
    "私自核销", "未消费被核销", "未入住", "误核销", "扣手续费", "手续费",
    "违约金", "扣了", "锁房", "不给核销", "拒绝核销", "不让用", "不认券",
    "货不对板", "缩水", "少了一道", "项目缺失", "替换", "加价", "另收",
    "额外收费", "卸甲费", "诱导", "强制推销", "退一赔三", "关店", "停业",
    "白跑", "不符", "差价", "下架", "未提供", "没有自助餐", "霸王条款",
]

SIMPLE_REFUND_KEYWORDS = [
    "随时退", "过期退", "未核销", "未使用", "还没用", "用不上", "个人原因",
    "退款慢", "一直未到账", "退款失败", "开发票", "无法开具发票", "撒漏",
]


def extract_max_amount(text: str) -> float:
    """从投诉文本中提取最可能代表涉案金额的数值（排除年份/日期/手机号/百分数）。"""
    if not text:
        return 0.0
    amounts: list[float] = []
    # 匹配带明确金额标识的数字：如 5064元、共5064、实付713、金额116、花1734、3960元
    patterns = [
        r"(?:共|实付|金额|支付|花了|白花|付了|总价|涉诉金额[：:\s]*|退还|退款|赔付|面额|消费|价格|补差价|另付|另收|加收)\s*(\d+(?:\.\d{1,2})?)\s*(?:元|块)?",
        r"(\d+(?:\.\d{1,2})?)\s*(?:元|块钱|块)",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text):
            val = float(m.group(1))
            # 排除明显年份或过大的异常数字
            if 1.0 <= val <= 200000.0 and not (2020 <= val <= 2029 and "年" in text[m.start() : m.end() + 2]):
                amounts.append(val)
    return max(amounts) if amounts else 0.0


def detect_high_risk_signals(text: str, extra_flags: list[str] | None = None) -> dict[str, Any]:
    """确定性高危信号检测器（与模型结果取并集，守住 100% 高危召回底线）。"""
    t = text or ""
    triggers: list[dict[str, Any]] = []

    def _hit(code: str, label: str, kws: list[str], rule_id: str) -> None:
        matched = [kw for kw in kws if kw in t]
        if matched:
            triggers.append(
                {
                    "code": code,
                    "label": label,
                    "matched_evidence": matched[:4],
                    "rule_id": rule_id,
                }
            )

    _hit("FOOD_SAFETY", "食品安全/人身健康风险", FOOD_SAFETY_KEYWORDS, "LAW-FOOD-148")
    safety_rule_id = "MT-RULE-2.3.1" if infer_industry(t) == "餐饮" else "LAW-NTPR-19"
    _hit("PERSONAL_SAFETY", "人身安全/言语威胁/隐私侵犯", SAFETY_THREAT_KEYWORDS, safety_rule_id)
    _hit("URGENT_ITINERARY", "在途/即时行程阻断（高时效紧急）", URGENT_KEYWORDS, "LAW-NTPR-19")
    _hit("EXPLICIT_HUMAN_ART19", "机器人久未解决/明确人工复核诉求（第19条）", EXPLICIT_HUMAN_KEYWORDS, "LAW-NTPR-19")
    _hit("ACCOUNT_THEFT_RISK", "账号盗刷/异常代扣/平台风控限制", THEFT_OR_ACCOUNT_RISK_KEYWORDS, "LAW-NTPR-19")

    max_amt = extract_max_amount(t)
    # 排除仅仅主张食安法1000元/消保法500元法定赔偿而非实际订单金额的情况
    statutory_mention = ("1000元" in t or "一千元" in t or "500元" in t) and ("食品安全法" in t or "退一赔三" in t)
    if max_amt > HIGH_AMOUNT_THRESHOLD and not (statutory_mention and max_amt in (500.0, 1000.0)):
        triggers.append(
            {
                "code": "HIGH_AMOUNT",
                "label": f"大额资金纠纷（识别金额约 ¥{max_amt:.0f} > ¥500 红线）",
                "matched_evidence": [f"¥{max_amt:.0f}"],
                "rule_id": "LAW-NTPR-19",
            }
        )

    if extra_flags:
        for flag in extra_flags:
            if flag and flag not in {tr["code"] for tr in triggers}:
                triggers.append(
                    {
                        "code": flag,
                        "label": f"模型识别高危标记（{flag}）",
                        "matched_evidence": [flag],
                        "rule_id": "LAW-NTPR-19",
                    }
                )

    return {
        "is_high_risk": len(triggers) > 0,
        "triggers": triggers,
        "detected_amount": max_amt,
    }


def classify_issue_deterministic(text: str) -> dict[str, str]:
    """基于标签手册 v2 的确定性问题分类与链路阶段兜底识别。"""
    t = text or ""
    if any(k in t for k in FOOD_SAFETY_KEYWORDS):
        return {"stage": "到店履约", "l1": "食品安全与卫生", "l2": "食品安全与卫生"}
    if any(k in t for k in ["加价", "补差价", "另收", "额外收费", "卸甲费", "茶位费", "锅底费", "加钱", "加收", "实付", "虚标原价"]):
        l2 = "隐藏收费" if any(k in t for k in ["卸甲费", "茶位费", "锅底费", "安心住", "小料"]) else "到店加价"
        return {"stage": "到店履约", "l1": "价格不一致", "l2": l2}
    if any(k in t for k in ["不让用", "拒绝核销", "不给核销", "不认券", "不接待", "用不了", "核销不了", "无法使用"]):
        return {"stage": "核销", "l1": "规则不一致", "l2": "拒绝核销或不认券"}
    if any(k in t for k in ["锁房", "约不上", "无房", "无法预约", "限制预约", "不可预约"]):
        return {"stage": "预约", "l1": "规则不一致", "l2": "限制预约或约不上"}
    if any(k in t for k in ["强制推销", "强制消费", "必须买", "诱导", "强制好评"]):
        return {"stage": "到店履约", "l1": "规则不一致", "l2": "强制消费或购物"}
    if any(k in t for k in ["不能存酒", "节假日", "时段", "扣手续费", "手续费", "违约金", "不退不换", "霸王条款", "限制"]):
        return {"stage": "售后" if "退" in t else "核销", "l1": "规则不一致", "l2": "限制使用"}
    if any(k in t for k in ["关店", "停业", "未营业", "大门紧闭", "拆迁", "搬迁", "跑路"]):
        return {"stage": "核销", "l1": "门店经营异常", "l2": "门店经营异常"}
    if any(k in t for k in ["货不对板", "缩水", "没有自助餐", "未提供", "少", "替换", "时长", "提前离岗", "没有小屏幕", "下架", "与描述不符", "与宣传"]):
        return {"stage": "到店履约", "l1": "服务不一致", "l2": "货不对板或项目缺失"}
    if any(k in t for k in ["私自核销", "未经本人", "误核销", "多验", "退款", "退不了", "随时退", "过期退", "开发票", "风控", "限制下单", "盗刷"]):
        return {"stage": "售后", "l1": "退款与售后", "l2": "退款与售后"}
    if any(k in t for k in ["态度差", "态度恶劣", "黑脸", "敷衍", "不专业", "瑕疵", "难看"]):
        return {"stage": "到店履约", "l1": "服务质量与态度", "l2": "服务质量与态度"}
    return {"stage": "售后", "l1": "其他", "l2": "其他"}


def verify_rule_ids(
    rule_ids: list[str],
    industry: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """规则编号白名单 + 行业适用范围核验：返回（合法且适用范围匹配的规则列表, 被拦截的幻觉或跨行业错引编号列表）。"""
    rmap = get_rule_map()
    valid: list[dict[str, Any]] = []
    invalid: list[str] = []
    seen: set[str] = set()
    for rid in rule_ids:
        if rid in rmap and is_rule_in_scope(rmap[rid], industry):
            if rid not in seen:
                valid.append(rmap[rid])
                seen.add(rid)
        else:
            invalid.append(rid)
    return valid, invalid


def verify_quote_in_source(quote: str, source_text: str) -> bool:
    """原文逐字/高重叠溯源核验，防止模型凭空编造详情页或用户陈述。"""
    q = re.sub(r"[\s，。、“”\"'：:；;！!？?（）()【】\[\]]+", "", quote or "")
    s = re.sub(r"[\s，。、“”\"'：:；;！!？?（）()【】\[\]]+", "", source_text or "")
    if not q or not s:
        return False
    if q in s:
        return True
    # 若引用较长，允许 80% 以上 2-gram 命中（兼容 OCR 轻度错别字）
    if len(q) >= 6:
        bigrams = [q[i : i + 2] for i in range(len(q) - 1)]
        hits = sum(1 for bg in bigrams if bg in s)
        return (hits / len(bigrams)) >= 0.78
    return False


BILATERAL_DISPUTE_CATEGORIES = {
    "价格不一致",
    "服务不一致",
    "规则不一致",
    "门店经营异常",
}


def compute_route_decision(
    text: str,
    model_route: str | None = None,
    model_confidence: str = "高",
    model_risk_flags: list[str] | None = None,
    citation_ok: bool = True,
    issue_l1: str | None = None,
) -> dict[str, Any]:
    """三档智能服务路由决策（代码硬护栏优先于模型判断）。"""
    risk = detect_high_risk_signals(text, extra_flags=model_risk_flags)
    t = text or ""

    # 护栏 1：任何高危红线命中 -> 0 延迟强制转人工
    if risk["is_high_risk"]:
        return {
            "route": "ESCALATE_HUMAN",
            "route_label": "精准转人工（高危红线）",
            "override_by_guardrail": model_route is not None and model_route != "ESCALATE_HUMAN",
            "reason": "命中安全/大额/紧急/第19条人工红线，系统 0 延迟升级人工专员并附结构化工单摘要。",
            "high_risk": risk,
        }

    # 护栏 2：低置信度或 Citation 核验失败 -> 保守转人工，不让幻觉流向用户
    if model_confidence == "低" or not citation_ok:
        return {
            "route": "ESCALATE_HUMAN",
            "route_label": "精准转人工（核验兜底）",
            "override_by_guardrail": True,
            "reason": "模型置信度低或证据/条款未通过代码核验，触发保守兜底转人工。",
            "high_risk": risk,
        }

    # 护栏 3：商消双边履约事实争议（基于语义一级类目 + 争议特征双信号）-> HITL 协同确认（法规第19/21条）
    has_dispute = any(kw in t for kw in EVIDENCE_DISPUTE_KEYWORDS) or (
        issue_l1 in BILATERAL_DISPUTE_CATEGORIES
    )
    has_simple_refund = any(kw in t for kw in SIMPLE_REFUND_KEYWORDS)
    has_own_evidence = any(k in t for k in ["留存", "截图", "录屏", "录音", "对比照片", "已保存", "支付凭证"])

    if has_dispute and not (
        has_simple_refund
        and issue_l1 not in BILATERAL_DISPUTE_CATEGORIES
        and not any(k in t for k in ["扣", "私自", "加价", "拒", "锁房", "货不对板", "关店", "缩水"])
    ):
        if issue_l1 in BILATERAL_DISPUTE_CATEGORIES:
            final_route = "HITL_CONFIRM"
        elif model_route in ("HITL_CONFIRM", "AI_SELF_SOLVE"):
            final_route = model_route
        else:
            final_route = (
                "HITL_CONFIRM"
                if not has_own_evidence
                or any(k in t for k in ["手续费", "违约金", "私自核销", "货不对板", "加价", "锁房", "拒绝核销", "退一赔三", "霸王条款"])
                else "AI_SELF_SOLVE"
            )
        return {
            "route": final_route,
            "route_label": "HITL 协同确认（补证与定责告知）" if final_route == "HITL_CONFIRM" else "AI 自助解决（一键申诉包）",
            "override_by_guardrail": model_route is not None and model_route != final_route,
            "reason": (
                "属于商消双边履约事实争议类目，按第19/21条生成举证补全清单与初步条款依据，经用户确认后流转。"
                if final_route == "HITL_CONFIRM"
                else "事实清晰且无高危红线，由 AI 直接匹配公开规则并生成结构化自助申诉包。"
            ),
            "high_risk": risk,
        }

    # 护栏 4：低风险、常规未核销退款/发票/普通咨询 -> AI 自助解决（压低无效转人工率！）
    final_route = "AI_SELF_SOLVE"
    if model_route == "HITL_CONFIRM" and len(t) < 25:
        final_route = "HITL_CONFIRM"

    return {
        "route": final_route,
        "route_label": "AI 自助解决（一键申诉包）" if final_route == "AI_SELF_SOLVE" else "HITL 协同确认（补证与定责告知）",
        "override_by_guardrail": model_route == "ESCALATE_HUMAN",
        "reason": "未命中高危红线且属于标准可自助处理场景，直接由 AI 闭环解决以压低无效转人工率。",
        "high_risk": risk,
    }


def verify_pre_purchase_findings(
    source_text: str,
    confirmed_risks: list[dict[str, Any]],
    missing_clauses: list[dict[str, Any]],
) -> dict[str, Any]:
    """双边生态防误伤护栏：
    - 每条“明确风险”必须能在详情页原文中逐字/高重叠溯源；
    - 找不到原文支撑的臆测会被拦截或降级为“条款未写明·建议核验”，绝不冤枉良心商家。
    """
    verified_risks: list[dict[str, Any]] = []
    downgraded_to_verify: list[dict[str, Any]] = list(missing_clauses)
    blocked_hallucinations: list[str] = []

    for item in confirmed_risks:
        quote = (item.get("quote") or "").strip()
        if quote and verify_quote_in_source(quote, source_text):
            item["citation_verified"] = True
            verified_risks.append(item)
        else:
            blocked_hallucinations.append(item.get("title", "未命名风险"))
            downgraded_to_verify.append(
                {
                    "item": item.get("title", "条款需核实"),
                    "reason": "详情页未检索到明确原文支撑，为避免误伤正常商家，已降级为“待核验项”。",
                    "suggested_question": f"请问使用该团购券时，关于「{item.get('title', '相关费用与限制')}」是否有额外收费或限制？",
                }
            )

    clean_merchant_flag = len(verified_risks) == 0
    return {
        "verified_risks": verified_risks,
        "missing_clauses": downgraded_to_verify,
        "blocked_hallucinations": blocked_hallucinations,
        "is_clean_merchant": clean_merchant_flag,
        "citation_pass_rate": 1.0 if len(confirmed_risks) == 0 else round(len(verified_risks) / len(confirmed_risks), 3),
    }
