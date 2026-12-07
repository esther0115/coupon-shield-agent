"""精选 24 份含完整购买须知的真实团购，打印核心规则段落以核对精确金标准。"""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CAT_PATH = PROJECT_ROOT / "data" / "real_coupons_catalog.json"

TARGET_IDS = [
    # 餐饮（8份：5含限制/费用 + 3透明）
    "RC-04", "RC-07", "RC-08", "RC-19", "RC-20", "RC-21", "RC-24", "RC-41",
    # 丽人（6份：4含加价/限制 + 2透明）
    "RC-11", "RC-12", "RC-28", "RC-46", "RC-48", "RC-49",
    # 酒旅/洗浴过夜（5份：3含加价/过夜费 + 2透明）
    "RC-14", "RC-30", "RC-31", "RC-33", "RC-50",
    # 休闲娱乐（5份：3含限制 + 2透明）
    "RC-15", "RC-16", "RC-35", "RC-52", "RC-53",
]


def main() -> None:
    cat = {c["coupon_id"]: c for c in json.loads(CAT_PATH.read_text(encoding="utf-8"))}
    for cid in TARGET_IDS:
        c = cat[cid]
        txt = c["full_ocr_text"]
        # 截取购买须知/规则部分（或后 450 字）
        idx = max(txt.find("购买须知"), txt.find("使用规则"), txt.find("除外日期"), txt.find("额外费用"), 0)
        snippet = txt[idx : idx + 360].replace("\n", " | ")
        print(f"=== {cid} [{c['industry']}] ¥{c['listed_price']} | {c['title']} ({c['platform']}) ===")
        print("  初筛:", c["detected_clauses"], "clean=", c["is_clean_candidate"])
        print("  规则段:", snippet)


if __name__ == "__main__":
    main()
