"""公开法规与平台履约规则检索引擎（白名单核验源）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = PROJECT_ROOT / "data" / "rules.json"

_RULES_CACHE: list[dict[str, Any]] | None = None


def load_rules() -> list[dict[str, Any]]:
    global _RULES_CACHE
    if _RULES_CACHE is None:
        _RULES_CACHE = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    return _RULES_CACHE


def get_rule_map() -> dict[str, dict[str, Any]]:
    return {r["rule_id"]: r for r in load_rules()}


def search_rules(query: str, top_k: int = 4) -> list[dict[str, Any]]:
    """基于关键词命中权重检索最相关的公开规则条款。"""
    rules = load_rules()
    q = (query or "").strip()
    if not q:
        return rules[:top_k]

    scored: list[tuple[int, dict[str, Any]]] = []
    for r in rules:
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
        # 兜底返回平台通用透明与举证规范
        fallback_ids = ["LAW-NTPR-08", "LAW-NTPR-21", "PLAT-REFUND-STD"]
        rmap = get_rule_map()
        return [rmap[rid] for rid in fallback_ids if rid in rmap][:top_k]
    return [item[1] for item in scored[:top_k]]
