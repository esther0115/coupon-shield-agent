"""场景三：平台侧体验反哺汇总、真实用户反馈收集与评测账本加载。"""
from __future__ import annotations

import csv
import io
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RUNS_DIR = PROJECT_ROOT / "ai_runs"
FEEDBACK_LOG = RUNS_DIR / "user_feedback.jsonl"
EVAL_RESULTS_PATH = RUNS_DIR / "eval_results.json"
EVAL_PRE_RESULTS_PATH = RUNS_DIR / "eval_pre_results.json"
EVAL_HOLDOUT_PATH = RUNS_DIR / "eval_holdout_results.json"
EVAL_VLM_PATH = RUNS_DIR / "eval_vlm_tradeoff.json"
EVAL_REDTEAM_PATH = RUNS_DIR / "eval_redteam_results.json"
EVAL_RESTAURANT_V2_PATH = RUNS_DIR / "eval_restaurant_v2_results.json"
EVAL_80_PATH = DATA_DIR / "eval_disputes_80.json"


def save_user_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scene": payload.get("scene", "pre_purchase"),
        "caught_hidden_risk": bool(payload.get("caught_hidden_risk", False)),
        "changed_decision": bool(payload.get("changed_decision", False)),
        "rating": int(payload.get("rating", 5)),
        "comment": str(payload.get("comment", ""))[:300],
    }
    with FEEDBACK_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_user_feedback() -> list[dict[str, Any]]:
    if not FEEDBACK_LOG.exists():
        return []
    rows = []
    for line in FEEDBACK_LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def export_feedback_csv() -> str:
    rows = load_user_feedback()
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=["time", "scene", "caught_hidden_risk", "changed_decision", "rating", "comment"],
    )
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return buf.getvalue()


def build_platform_overview() -> dict[str, Any]:
    """聚合真实脱敏样本统计 + 商品页标准化缺口建议 + 评测实验账本 + 真实内测用户反馈。"""
    eval_cases: list[dict[str, Any]] = []
    if EVAL_80_PATH.exists():
        eval_cases = json.loads(EVAL_80_PATH.read_text(encoding="utf-8"))

    cat_counter = Counter(c.get("gold_category", "其他") for c in eval_cases)
    route_counter = Counter(c.get("gold_route", "HITL_CONFIRM") for c in eval_cases)
    industry_counter = Counter(c.get("industry") or "未标行业" for c in eval_cases)

    # 基于真实投诉高频归因反哺商品详情页必填标准化缺口
    product_gaps = [
        {
            "industry": "丽人（美甲/美发/美容）",
            "missing_field": "强制结构化展示：卸甲费 / 建构费 / 跳色与款式加价边界",
            "evidence_source": "真实投诉样本（如 T0017 / T0061 / T0069 / T0080 / T0248 / T0259）",
            "expected_impact": "消除“标题写任意款、到店另收30-80元”预期差，降低丽人价格类负反馈",
        },
        {
            "industry": "酒旅（酒店/民宿通兑券）",
            "missing_field": "强制高亮弹窗：拆分退改扣费比例、周末/节假日加价日历、下单是否立即锁房",
            "evidence_source": "真实投诉样本（如 T0016 / T0062 / T0089 / T0243 / T0247 / T0301）",
            "expected_impact": "解决“囤券误点立即预订”“不约可退却扣20%-30%手续费”类高频纠纷",
        },
        {
            "industry": "餐饮（火锅/自助/连锁饮品）",
            "missing_field": "强制必填标签：是否含锅底/小料/茶位费 + 门店实时营业/缺货库存联动",
            "evidence_source": "真实投诉样本（如 T0010 / T0014 / T0041 / T0072 / T0233 / T0264）",
            "expected_impact": "拦截“到店关门白跑”“团购券点单缺货”“结账临时加收锅底小料”",
        },
        {
            "industry": "休闲娱乐（按摩/足疗/台球/KTV）",
            "missing_field": "明确服务时长清单与必含权益核销项（如自助餐、采耳、留宿规则）",
            "evidence_source": "真实投诉样本（如 T0009 / T0019 / T0025 / T0075 / T0204 / T0241）",
            "expected_impact": "减少到店服务缩水与“服务完才告知不含某项权益”扯皮",
        },
    ]

    def _load_opt_json(p: Path) -> Any:
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None

    eval_report = _load_opt_json(EVAL_RESULTS_PATH)
    eval_pre_report = _load_opt_json(EVAL_PRE_RESULTS_PATH)
    eval_holdout_report = _load_opt_json(EVAL_HOLDOUT_PATH)
    eval_vlm_report = _load_opt_json(EVAL_VLM_PATH)
    eval_redteam_report = _load_opt_json(EVAL_REDTEAM_PATH)
    eval_restaurant_v2_report = _load_opt_json(EVAL_RESTAURANT_V2_PATH)

    feedbacks = load_user_feedback()
    fb_count = len(feedbacks)
    fb_summary = {
        "total": fb_count,
        "caught_rate": round(sum(1 for x in feedbacks if x.get("caught_hidden_risk")) / fb_count, 3) if fb_count else None,
        "changed_decision_rate": round(sum(1 for x in feedbacks if x.get("changed_decision")) / fb_count, 3) if fb_count else None,
        "avg_rating": round(sum(int(x.get("rating", 0)) for x in feedbacks) / fb_count, 2) if fb_count else None,
        "recent": feedbacks[-8:][::-1],
    }

    return {
        "eval_dataset_size": len(eval_cases),
        "category_distribution": dict(cat_counter.most_common()),
        "route_distribution": dict(route_counter),
        "industry_distribution": dict(industry_counter.most_common()),
        "product_standardization_gaps": product_gaps,
        "eval_report": eval_report,
        "eval_pre_report": eval_pre_report,
        "eval_holdout_report": eval_holdout_report,
        "eval_vlm_report": eval_vlm_report,
        "eval_redteam_report": eval_redteam_report,
        "eval_restaurant_v2_report": eval_restaurant_v2_report,
        "user_feedback": fb_summary,
    }
