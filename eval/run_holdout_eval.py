"""留出测试集（Hold-out）泛化盲测：从 53 个实采商品中挑选 12 个从未参与 Pre-C 设计的真实商品，验证无过拟合。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.run_pre_eval import eval_pre_arch

CAT_PATH = PROJECT_ROOT / "data" / "real_coupons_catalog.json"
EVAL_20_PATH = PROJECT_ROOT / "data" / "eval_coupons_20.json"
OUT_PATH = PROJECT_ROOT / "ai_runs/eval_holdout_results.json"

# 严格从未进入 Eval Set 2 的 12 个完整真实商品（7 含实质限制/加价 + 5 良心透明券）
HOLDOUT_GOLD: list[dict[str, Any]] = [
    {"coupon_id": "RC-08", "is_clean_merchant": False, "gold_note": "韩式烤肉自助含限时用餐+儿童身高加费说明"},
    {"coupon_id": "RC-25", "is_clean_merchant": False, "gold_note": "暖冬小聚2人餐含除外日期/特定时段不可用"},
    {"coupon_id": "RC-37", "is_clean_merchant": False, "gold_note": "招牌双人餐含除外日期不可用"},
    {"coupon_id": "RC-38", "is_clean_merchant": False, "gold_note": "菌山直采2人餐含除外日期不可用"},
    {"coupon_id": "RC-40", "is_clean_merchant": False, "gold_note": "五年必吃榜2人餐含除外日期不可用"},
    {"coupon_id": "RC-45", "is_clean_merchant": False, "gold_note": "纯色美甲需提前预约"},
    {"coupon_id": "RC-47", "is_clean_merchant": False, "gold_note": "资生堂烫染直需提前预约"},

    {"coupon_id": "RC-06", "is_clean_merchant": True, "gold_note": "四人烤肉套餐无加价无除外日期无预约门槛"},
    {"coupon_id": "RC-30", "is_clean_merchant": True, "gold_note": "18小时浴资+免费水果早餐无加价无除外日期"},
    {"coupon_id": "RC-34", "is_clean_merchant": True, "gold_note": "养生推拿无额外费用无严格限制"},
    {"coupon_id": "RC-43", "is_clean_merchant": True, "gold_note": "泥炉2人烤肉全周营业时间可用免预约"},
    {"coupon_id": "RC-44", "is_clean_merchant": True, "gold_note": "单人餐透明无隐藏加价与除外限制"},
]


def main() -> None:
    used_20 = {x["coupon_id"] for x in json.loads(EVAL_20_PATH.read_text(encoding="utf-8"))}
    cat = {c["coupon_id"]: c for c in json.loads(CAT_PATH.read_text(encoding="utf-8"))}

    dataset: list[dict[str, Any]] = []
    for g in HOLDOUT_GOLD:
        assert g["coupon_id"] not in used_20, f"{g['coupon_id']} 与 Eval Set 2 重叠！"
        src = cat[g["coupon_id"]]
        dataset.append(
            {
                "coupon_id": g["coupon_id"],
                "title": src["title"],
                "industry": src["industry"],
                "platform": src["platform"],
                "listed_price": src["listed_price"],
                "is_clean_merchant": g["is_clean_merchant"],
                "gold_note": g["gold_note"],
                "full_ocr_text": src["full_ocr_text"][:2200],
                "full_untruncated_text": src["full_ocr_text"],
            }
        )

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": "12 份完全未参与迭代的 Hold-out 留出真实团购（7 暗坑/限制 + 5 良心透明券）",
        "eval_size": len(dataset),
        "architectures": {},
    }
    for arch in ("Pre-A", "Pre-C"):
        res = eval_pre_arch(dataset, arch)
        report["architectures"][arch] = res
        print(
            f"[Hold-out {arch}] 真暗坑召回={res['trap_recall']*100:.1f}% ({res['trap_total']}份) | "
            f"良心商家误伤率={res['clean_merchant_fp_rate']*100:.1f}% (误伤{res['clean_merchant_fp_count']}/{res['clean_total']}) | "
            f"原文溯源={res['citation_pass_rate']*100:.1f}%"
        )

    OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Hold-out 盲测结果已写入：{OUT_PATH}")


if __name__ == "__main__":
    main()
