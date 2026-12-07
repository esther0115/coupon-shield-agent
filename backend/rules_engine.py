"""公开法规与平台履约规则检索引擎（白名单 + 行业适用范围核验源）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = PROJECT_ROOT / "data" / "rules.json"

_RULES_CACHE: list[dict[str, Any]] | None = None

INDUSTRY_SIGNALS: dict[str, list[str]] = {
    "酒旅": ["酒店", "民宿", "房源", "入住", "退房", "锁房", "两晚", "一晚", "客房", "大床房", "景区", "门票"],
    "丽人": ["美甲", "美发", "美容", "卸甲", "睫毛", "染发", "烫发", "护肤", "医美", "猫眼"],
    "休闲娱乐": ["按摩", "足疗", "足浴", "台球", "KTV", "ktv", "洗浴", "汤泉", "采耳", "网咖", "密室"],
    "餐饮": ["火锅", "烤肉", "自助餐", "餐厅", "饭店", "锅底", "小料", "茶位", "菜品", "奶茶", "咖啡", "就餐", "吃完"],
}


def load_rules() -> list[dict[str, Any]]:
    global _RULES_CACHE
    if _RULES_CACHE is None:
        _RULES_CACHE = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    return _RULES_CACHE


def get_rule_map() -> dict[str, dict[str, Any]]:
    return {r["rule_id"]: r for r in load_rules()}


def infer_industry(text: str) -> str | None:
    """从文本中识别所属行业；无法明确识别时返回 None。"""
    t = (text or "").strip()
    if not t:
        return None
    best_ind: str | None = None
    best_hits = 0
    for ind, kws in INDUSTRY_SIGNALS.items():
        hits = sum(1 for kw in kws if kw in t)
        if hits > best_hits:
            best_hits = hits
            best_ind = ind
    return best_ind if best_hits > 0 else None


def is_rule_in_scope(rule: dict[str, Any], industry: str | None) -> bool:
    """校验规则的适用行业范围，防止酒旅/丽人案错引「到店餐饮」专属条款。"""
    scopes = rule.get("applicable_industries") or ["通用"]
    if "通用" in scopes:
        return True
    if not industry:
        return True
    return industry in scopes


def search_rules(query: str, top_k: int = 4, industry: str | None = None) -> list[dict[str, Any]]:
    """基于关键词命中权重与行业适用范围检索最相关的公开规则条款。"""
    rules = load_rules()
    q = (query or "").strip()
    detected_ind = industry or infer_industry(q)
    scoped_rules = [r for r in rules if is_rule_in_scope(r, detected_ind)]

    if not q:
        return scoped_rules[:top_k]

    scored: list[tuple[int, dict[str, Any]]] = []
    for r in scoped_rules:
        score = 0
        for kw in r.get("keywords", []):
            if kw in q:
                score += 3 if len(kw) >= 3 else 2
        cat = r.get("category", "")
        if cat and cat in q:
            score += 4
        if score > 0:
            scored.append((score, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        fallback_ids = ["LAW-NTPR-08", "LAW-NTPR-21", "PLAT-REFUND-STD"]
        rmap = get_rule_map()
        return [rmap[rid] for rid in fallback_ids if rid in rmap][:top_k]
    return [item[1] for item in scored[:top_k]]
