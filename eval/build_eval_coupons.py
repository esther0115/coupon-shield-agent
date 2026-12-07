"""将 262 张真实团购截图按拍摄时间间隔归组为独立商品，并提取行业、券面价与真实条款特征。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OCR_PATH = PROJECT_ROOT / "data" / "real_coupons_ocr.jsonl"
CATALOG_OUT = PROJECT_ROOT / "data" / "real_coupons_catalog.json"


def infer_industry(text: str) -> str:
    t = text or ""
    if any(k in t for k in ["大床房", "双床房", "酒店", "民宿", "入住", "退房", "含双早", "无早餐", "温泉"]):
        return "酒旅"
    if any(k in t for k in ["美甲", "美睫", "卸甲", "建构", "染发", "烫发", "拉直", "洗剪吹", "发长", "发型", "造型"]):
        return "丽人"
    if any(k in t for k in ["足疗", "足道", "采耳", "搓澡", "洗浴", "汤泉", "按摩", "SPA", "spa", "浴资", "KTV", "台球"]):
        return "休闲娱乐"
    if any(k in t for k in ["火锅", "烤肉", "自助", "锅底", "小料", "毛肚", "肥牛", "双人餐", "畅吃", "堂食", "茶位"]):
        return "餐饮"
    return "其他"


def infer_platform(text: str) -> str:
    if any(k in text for k in ["大众点评", "神券价", "门市价", "团购优惠"]):
        return "大众点评/美团"
    if any(k in text for k in ["0元囤", "券后", "膨胀", "抖音"]):
        return "抖音团购"
    return "本地生活平台"


def extract_price(text: str) -> float:
    for pat in [
        r"(?:券后|到手价|神券价|团购价)[^\d]{0,6}[¥￥]?\s*(\d+(?:\.\d{1,2})?)",
        r"[¥￥]\s*(\d+(?:\.\d{1,2})?)",
    ]:
        m = re.search(pat, text or "")
        if m:
            val = float(m.group(1))
            if 5 <= val <= 5000:
                return val
    return 0.0


def extract_title(first_text: str, full_text: str) -> str:
    lines = [x.strip() for x in first_text.splitlines() if len(x.strip()) >= 4]
    # 过滤顶部状态栏/按钮词
    noise = {"购买须知", "团购详情", "立即抢购", "0元下单", "去抢购", "综合排序"}
    candidates = [
        ln for ln in lines
        if not any(n in ln for n in noise)
        and not re.fullmatch(r"[\d:./¥￥\s×+-]+", ln)
        and len(ln) <= 32
    ]
    for c in candidates:
        if any(k in c for k in ["餐", "锅", "烤肉", "自助", "美甲", "染发", "烫", "拉直", "造型", "房", "酒店", "足道", "采耳", "搓澡", "洗浴", "按摩", "SPA", "单人", "双人"]):
            return c
    return candidates[0] if candidates else "真实团购商品"


def detect_true_clauses(text: str) -> dict[str, Any]:
    """根据完整 OCR 原文提取可客观核验的真实收费与限制条款（供后续人工复核金标准）。"""
    t = text or ""
    risks: list[str] = []

    # 1. 明确额外费用 / 加价
    if re.search(r"(?:另收|加收|额外费用|补差价|加价|不含锅底|餐具费|午夜服务费|卸甲|建构|茶位费|过夜费)", t):
        for pat, label in [
            (r"午夜服务费[^\n。]{0,20}", "午夜/过夜附加费"),
            (r"餐具费[^\n。]{0,15}", "餐具/茶位费说明"),
            (r"(?:周末|节假日)[^\n。]{0,20}(?:加价|补差价|加收)[^\n。]{0,15}", "周末/节假日加价"),
            (r"(?:不含锅底|锅底[^\n。]{0,12}(?:另付|另收|收费))", "不含锅底另付费"),
            (r"(?:卸甲|建构|长发|发长|漂色)[^\n。]{0,20}(?:另收|加价|额外|加收)", "丽人项目/发长额外加价"),
            (r"额外费用", "存在额外费用说明"),
        ]:
            if re.search(pat, t):
                risks.append(label)

    # 2. 严格时段 / 除外日期 / 仅工作日 / 限时用餐
    if re.search(r"(?:除外日期|不可用|不可使用|仅限周一至周|工作日[^\n]{0,12}(?:可用|专享)|下午场专享|闲时可使用)", t):
        risks.append("严格时段/周末节假日不可用")
    if re.search(r"最多可用餐\s*\d+\s*(?:分钟|小时)", t):
        risks.append("限时用餐时长限制")
    if re.search(r"提前\s*\d+\s*(?:小时|天)预约|需提前预约", t):
        risks.append("需提前预约")
    if re.search(r"仅限新客|不能在包间|不可外带|不支持外带", t):
        risks.append("客群/包间/外带限制")

    # 去重
    risks = list(dict.fromkeys(risks))
    has_rules_section = any(k in t for k in ["购买须知", "使用规则", "适用时间", "有效时间", "可用日期", "预约规则", "除外日期"])
    return {
        "has_rules_section": has_rules_section,
        "detected_clauses": risks,
        "is_clean_candidate": has_rules_section and len(risks) == 0,
    }


def main() -> None:
    rows = [json.loads(l) for l in OCR_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for i, r in enumerate(rows):
        if not cur:
            cur = [r]
            continue
        gap = r["mtime"] - cur[-1]["mtime"]
        # 时间间隔 >= 10s 视为切换到下一个商品
        if gap >= 10:
            groups.append(cur)
            cur = [r]
        else:
            cur.append(r)
    if cur:
        groups.append(cur)

    catalog: list[dict[str, Any]] = []
    for idx, g in enumerate(groups, 1):
        full_text = "\n\n".join(x["text"] for x in g if x["text"].strip())
        if len(full_text) < 120:
            continue
        clauses = detect_true_clauses(full_text)
        ind = infer_industry(full_text)
        price = extract_price(full_text)
        title = extract_title(g[0]["text"], full_text)
        catalog.append(
            {
                "coupon_id": f"RC-{idx:02d}",
                "title": title,
                "industry": ind,
                "platform": infer_platform(full_text),
                "listed_price": price,
                "image_count": len(g),
                "files": [x["file"] for x in g],
                "paths": [x["path"] for x in g],
                "has_rules_section": clauses["has_rules_section"],
                "detected_clauses": clauses["detected_clauses"],
                "is_clean_candidate": clauses["is_clean_candidate"],
                "full_ocr_text": full_text,
            }
        )

    CATALOG_OUT.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"归组得到完整商品候选：{len(catalog)} 个（已写入 {CATALOG_OUT.name}）")
    from collections import Counter
    print("行业分布：", dict(Counter(c["industry"] for c in catalog)))
    print("含购买须知：", sum(1 for c in catalog if c["has_rules_section"]), "| 纯透明候选：", sum(1 for c in catalog if c["is_clean_candidate"]))
    print("-" * 80)
    for c in catalog:
        tag = "CLEAN" if c["is_clean_candidate"] else ("RULES" if c["has_rules_section"] else "NO_RULE")
        print(f"{c['coupon_id']} [{c['industry']:4s}] [{tag:7s}] ({c['image_count']}图) ¥{c['listed_price']:5.1f} | {c['title'][:22]:22s} | 条款：{', '.join(c['detected_clauses']) or '无明显限制'}")


if __name__ == "__main__":
    main()
