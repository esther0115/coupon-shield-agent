"""将 262 张真实团购截图的本地 OCR 文本按时间与首屏特征归组为独立团购商品，供构建 Eval Set 2。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OCR_PATH = PROJECT_ROOT / "data" / "real_coupons_ocr.jsonl"


def is_product_header(text: str) -> bool:
    """判断该张截图是否为一个新团购商品的首屏（包含立抢/立即抢购/已售/原价/团购价特征且不含纯底部须知）。"""
    t = text or ""
    # 搜索列表页直接跳过
    if ("综合排序" in t or "销量最高" in t or "距离最近" in t) and "购买须知" not in t and "立即抢购" not in t and "去抢购" not in t:
        return False
    # 抖音/美团商品首屏典型标志：含价格 + 套餐/已售/点评/券名，且处于首屏顶部
    lines = [x.strip() for x in t.splitlines() if x.strip()]
    head = "\n".join(lines[:12])
    has_price = bool(re.search(r"[¥￥]\s*\d+", head)) or bool(re.search(r"\b\d{2,4}\b", head))
    has_start_signal = any(k in head for k in ["已售", "半年售", "年售", "折", "团购详情", "人想吃", "热销", "回头客", "官方", "超值"])
    is_pure_rules = any(lines[0].startswith(k) for k in ["购买须知", "使用规则", "温馨提示", "适用门店", "有效期"]) if lines else False
    return has_price and has_start_signal and not is_pure_rules


def main() -> None:
    rows = [json.loads(l) for l in OCR_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"总截图数：{len(rows)}")
    for idx, r in enumerate(rows):
        t = r["text"].replace("\n", " | ")
        # 标记可能的新商品起点
        flag = "★" if is_product_header(r["text"]) else " "
        gap = r["mtime"] - rows[idx - 1]["mtime"] if idx > 0 else 0
        if flag == "★" or gap >= 12 or idx < 15:
            print(f"{idx+1:03d} {flag} (+{gap:2d}s) {r['file']} [{len(r['text']):4d}c]: {t[:105]}")


if __name__ == "__main__":
    main()
