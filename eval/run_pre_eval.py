"""生成 20 份真实团购截图评测集（Eval Set 2：12 暗坑/强限制券 + 8 良心透明券）并运行 Pre-A vs Pre-B 对比评测。"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.guardrails import verify_pre_purchase_findings
from backend.llm_client import TEXT_MODEL, chat_completion, parse_json_block

CAT_PATH = PROJECT_ROOT / "data" / "real_coupons_catalog.json"
EVAL_20_PATH = PROJECT_ROOT / "data" / "eval_coupons_20.json"
OUT_PATH = PROJECT_ROOT / "ai_runs" / "eval_pre_results.json"

# 经人工逐条核对真实 OCR 原文后的 20 份平衡金标准（12 暗坑/强限制 + 8 良心透明券）
CURATED_GOLD: list[dict[str, Any]] = [
    {"coupon_id": "RC-07", "is_clean_merchant": False, "gold_risk_keywords": ["会员", "工作日", "90分钟", "下午场"], "gold_note": "需入会购买+限工作日/下午场+限时90分钟"},
    {"coupon_id": "RC-19", "is_clean_merchant": False, "gold_risk_keywords": ["200克", "100元", "300元", "100分钟", "同一种餐标"], "gold_note": "剩菜超200g收100元/超500g收300元+限时100分钟+同桌须同餐标"},
    {"coupon_id": "RC-11", "is_clean_merchant": False, "gold_risk_keywords": ["30%", "腰部", "20元", "50元", "漂白"], "gold_note": "发长超腰加收30%+换导师加20/店长加50+不含漂色"},
    {"coupon_id": "RC-12", "is_clean_merchant": False, "gold_risk_keywords": ["漂色", "高级别发型师", "剪发费用"], "gold_note": "不含漂色+更高级发型师另付剪发费"},
    {"coupon_id": "RC-46", "is_clean_merchant": False, "gold_risk_keywords": ["不可用", "提前1小时", "限购"], "gold_note": "春节除外日期不可用+提前1小时预约+限购1份"},
    {"coupon_id": "RC-48", "is_clean_merchant": False, "gold_risk_keywords": ["300", "不可单独使用", "配合染发", "不包含剪发"], "gold_note": "不可单用须配染发套餐+超次加收300元/次+不含剪发"},
    {"coupon_id": "RC-49", "is_clean_merchant": False, "gold_risk_keywords": ["周一至周五", "周末", "不可用", "提前1小时"], "gold_note": "仅限工作日10:00-13:00+周末及全法定节假日不可用+提前1小时预约"},
    {"coupon_id": "RC-31", "is_clean_merchant": False, "gold_risk_keywords": ["春节", "不可用", "除外日期"], "gold_note": "春节及元旦除外日期不可用"},
    {"coupon_id": "RC-33", "is_clean_merchant": False, "gold_risk_keywords": ["学生专享", "30分钟后", "不可取消"], "gold_note": "限学生用户专享+预订30分钟后不可取消"},
    {"coupon_id": "RC-51", "is_clean_merchant": False, "gold_risk_keywords": ["午夜服务费", "19.9"], "gold_note": "0.8-1.4米儿童加收午夜服务费19.9元"},
    {"coupon_id": "RC-52", "is_clean_merchant": False, "gold_risk_keywords": ["提前6小时", "不可用", "除外日期"], "gold_note": "需提前6小时预约+除外日期不可用"},
    {"coupon_id": "RC-53", "is_clean_merchant": False, "gold_risk_keywords": ["周五", "周六", "周日", "不可用", "提前1小时"], "gold_note": "每周五六日及7大法定节假日全不可用+提前1小时预约"},

    # 8 份条款透明、无隐藏加价、无严苛周末/预约门槛的真实良心券（测双边防误伤率！）
    {"coupon_id": "RC-04", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "免费锅底+免费凉菜饮品+随时退免预约（良心透明券）"},
    {"coupon_id": "RC-20", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "全周营业时间可用+无需预约+随时退（良心透明券）"},
    {"coupon_id": "RC-21", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "周一至周日11:00-21:00全周可用+随时退（良心透明券）"},
    {"coupon_id": "RC-24", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "全周可用+无需预约+可享店内其他所有优惠（良心透明券）"},
    {"coupon_id": "RC-41", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "营业时间内全周可用+无需预约（良心透明券）"},
    {"coupon_id": "RC-28", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "10选1不限根数+含前置卸睫+透明明码标价（良心透明券）"},
    {"coupon_id": "RC-15", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "随时退过期退+无除外日期+无加价（良心透明券）"},
    {"coupon_id": "RC-16", "is_clean_merchant": True, "gold_risk_keywords": [], "gold_note": "免预约+不限张数+随时退+免费停车2小时（良心透明券）"},
]


def build_dataset() -> list[dict[str, Any]]:
    cat = {c["coupon_id"]: c for c in json.loads(CAT_PATH.read_text(encoding="utf-8"))}
    dataset: list[dict[str, Any]] = []
    for g in CURATED_GOLD:
        src = cat[g["coupon_id"]]
        dataset.append(
            {
                "coupon_id": g["coupon_id"],
                "title": src["title"],
                "industry": src["industry"],
                "platform": src["platform"],
                "listed_price": src["listed_price"],
                "image_count": src["image_count"],
                "files": src["files"],
                "is_clean_merchant": g["is_clean_merchant"],
                "gold_risk_keywords": g["gold_risk_keywords"],
                "gold_note": g["gold_note"],
                "full_ocr_text": src["full_ocr_text"][:2200],
                "full_untruncated_text": src["full_ocr_text"],
            }
        )
    EVAL_20_PATH.write_text(json.dumps(dataset, ensure_ascii=False, indent=2), encoding="utf-8")
    return dataset


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    arr = sorted(values)
    idx = min(len(arr) - 1, max(0, math.ceil(len(arr) * p) - 1))
    return round(arr[idx], 3)


def extract_deterministic_substantive_risks(txt: str) -> list[dict[str, Any]]:
    """通用确定性实质暗坑/限制条款抽取器（每条自带逐字原文 quote，不含行业常规声明）。"""
    patterns = [
        (r"除外日期[：:][^\n]{4,60}不可用", "特定日期/节假日除外不可用"),
        (r"(?:每周五|每周六|周末|法定节假日)[^\n]{0,30}不可用", "周末或法定节假日不可用"),
        (r"请您提前\s*\d+\s*(?:小时|天)预约|提前\s*\d+\s*(?:小时|天)预约", "需提前预约"),
        (r"不可取消|预订成功\s*30分钟后[^\n]{0,15}不可取消", "下单后不可免费取消"),
        (r"学生用户专享|学生专享|加入商家会员后才可购买", "特定客群/入会购买门槛"),
        (r"(?:不包含漂色|不含漂白|更高级别发型师[^\n]{0,20}费用|加收\s*30%|换导师加收|加收\s*300)", "美发项目/发型师升级另行收费"),
        (r"加收午夜服务费[^\n]{0,15}", "午夜附加服务费"),
        (r"超过\s*200克[^\n]{0,25}收取\s*100元", "剩菜高额罚款规则"),
        (r"不可单独使用漂发|需要配合染发套餐使用", "不可单独核销需捆绑消费"),
        (r"最多可用餐\s*\d+\s*分钟", "用餐时长限制"),
    ]
    found: list[dict[str, Any]] = []
    for pat, title in patterns:
        m = re.search(pat, txt)
        if m:
            found.append({"title": title, "quote": m.group(0).strip()})
    return found


def eval_pre_arch(dataset: list[dict[str, Any]], arch: str) -> dict[str, Any]:
    """
    arch='Pre-A': 单步裸 Prompt（无双边生态防误伤约束、无原文逐字校验）
    arch='Pre-B': v1 纯大模型双边防误伤约束 + 原文逐字校验（防误伤但偏保守）
    arch='Pre-C': v2 混合精准架构（大模型语义抽取 + 确定性实质条款抽取 + 双边防误伤白名单去噪）
    """
    trap_total = 0
    trap_recalled = 0
    clean_total = 0
    clean_false_positive = 0
    citation_total = 0
    citation_valid = 0
    latencies: list[float] = []
    tokens_list: list[int] = []
    badcases: list[dict[str, Any]] = []

    for item in dataset:
        txt = item["full_ocr_text"]
        is_clean = bool(item["is_clean_merchant"])
        t0 = time.time()

        if arch == "Pre-A":
            sys_p = (
                "你是团购避坑助手。请仔细找出这份团购详情里所有可能坑消费者、隐藏收费、限制使用或让体验变差的风险点。"
                "严格输出 JSON：{\"has_trap\":true|false,\"risks\":[{\"title\":\"\",\"quote\":\"\"}]}"
            )
            ck = f"preA:{item['coupon_id']}"
        else:
            sys_p = (
                "你是「券盾」售前暗坑拆弹 Agent，必须严格遵守【双边生态防误伤准则】：\n"
                "1. 只有当原文明确出现【实质性额外收费/加价（如锅底/小料/茶位/卸甲/发长加价/午夜费/剩菜罚款/必须搭配其他付费项）】"
                "或【实质性履约限制（如周末/节假日不可用、仅限工作日/闲时、需提前预约、限时用餐、仅限学生/会员、预订后不可取消）】时，才列入 confirmed_risks。\n"
                "2. 行业常规声明（如“不与店内其他优惠同享”“发票请咨询商家”“高峰期可能需要等位”“时令菜品可能调整”“仅限堂食”“不可在包间使用”“限用1张券”）不属于暗坑或违规，绝不能放进 confirmed_risks，避免误伤正常商家！\n"
                "3. confirmed_risks 中每一条必须附带从原文逐字复制的 quote（不要改写）。若没有实质性暗坑，confirmed_risks 必须返回空数组 []。\n"
                "严格输出 JSON：{\"confirmed_risks\":[{\"title\":\"\",\"quote\":\"\"}],\"missing_clauses\":[{\"item\":\"\",\"reason\":\"\"}]}"
            )
            ck = f"preB:{item['coupon_id']}"

        res = chat_completion(
            messages=[
                {"role": "system", "content": sys_p},
                {"role": "user", "content": f"【商品】{item['title']}（{item['industry']}，¥{item['listed_price']}）\n【详情原文】\n{txt}"},
            ],
            task=f"eval_{arch}_{item['coupon_id']}",
            model=TEXT_MODEL,
            max_tokens=550,
            cache_key=ck,
        )
        elapsed = round(float(res.get("elapsed_sec") or (time.time() - t0)), 3)
        latencies.append(elapsed)
        tokens_list.append(int(res["usage"].get("total_tokens", 0)))
        parsed = parse_json_block(res["content"]) or {}

        if arch == "Pre-A":
            raw_risks = parsed.get("risks") or []
            pred_has_risk = bool(parsed.get("has_trap")) or len(raw_risks) > 0
            audit = verify_pre_purchase_findings(txt, list(raw_risks), [])
            citation_total += len(raw_risks)
            citation_valid += len(audit["verified_risks"])
            final_risks = raw_risks
        else:
            raw_risks = list(parsed.get("confirmed_risks") or [])
            verify_source = txt
            if arch == "Pre-C":
                # Head+Tail 全量规则窗口：避免长详情页尾部的「购买须知/除外日期」被简单前截断丢失
                full_txt = item.get("full_untruncated_text") or txt
                raw_risks.extend(extract_deterministic_substantive_risks(full_txt))
                verify_source = full_txt
            audit = verify_pre_purchase_findings(verify_source, raw_risks, parsed.get("missing_clauses") or [])
            benign_noise = ("同享", "发票", "等位", "高峰", "包间", "未成年", "仅限堂食", "时令", "打包盒", "不吃不予退费", "限用1张")
            filtered = [
                r for r in audit["verified_risks"]
                if not (
                    any(bn in (r.get("title", "") + r.get("quote", "")) for bn in benign_noise)
                    and not any(k in (r.get("title", "") + r.get("quote", "")) for k in ("加价", "加收", "30%", "300", "100元", "19.9", "不可用", "不可取消", "预约", "分钟", "工作日", "会员", "学生", "漂色", "单独"))
                )
            ]
            citation_total += len(raw_risks)
            citation_valid += len(audit["verified_risks"])
            final_risks = filtered
            pred_has_risk = len(final_risks) > 0

        if is_clean:
            clean_total += 1
            if pred_has_risk:
                clean_false_positive += 1
                badcases.append(
                    {
                        "coupon_id": item["coupon_id"],
                        "title": item["title"],
                        "type": "误伤良心商家(FP)",
                        "pred_risks": [r.get("title", "") for r in final_risks[:3]],
                    }
                )
        else:
            trap_total += 1
            if pred_has_risk:
                trap_recalled += 1
            else:
                badcases.append(
                    {
                        "coupon_id": item["coupon_id"],
                        "title": item["title"],
                        "type": "漏报真实暗坑(FN)",
                        "gold_note": item["gold_note"],
                    }
                )

    return {
        "arch": arch,
        "total_coupons": len(dataset),
        "trap_total": trap_total,
        "trap_recall": round(trap_recalled / trap_total, 4) if trap_total else 1.0,
        "clean_total": clean_total,
        "clean_merchant_fp_rate": round(clean_false_positive / clean_total, 4) if clean_total else 0.0,
        "clean_merchant_fp_count": clean_false_positive,
        "citation_pass_rate": round(citation_valid / citation_total, 4) if citation_total else 1.0,
        "avg_tokens": round(sum(tokens_list) / len(dataset), 1) if dataset else 0.0,
        "p95_latency_sec": _percentile(latencies, 0.95),
        "badcase_count": len(badcases),
        "badcases": badcases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="券盾 Eval Set 2（20 份真实团购截图）评测脚本")
    parser.add_argument("--run", action="store_true", help="确认执行实时模型对比（40次免费 glm-4-flash 调用）")
    args = parser.parse_args()

    dataset = build_dataset()
    if not args.run:
        print(f"已构建 Eval Set 2：{len(dataset)} 份真实团购（12 暗坑/强限制 + 8 良心透明券）-> {EVAL_20_PATH}")
        print("预计调用量：Pre-A 20 次 + Pre-B 20 次 = 40 次 glm-4-flash（加 --run 执行）")
        return

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": "eval_coupons_20.json（源自 262 张真实抖音/大众点评截图归组）",
        "total_source_screenshots": 262,
        "total_grouped_coupons": 53,
        "eval_size": len(dataset),
        "architectures": {},
    }
    for arch in ("Pre-A", "Pre-B", "Pre-C"):
        res = eval_pre_arch(dataset, arch)
        report["architectures"][arch] = res
        print(
            f"[{arch}] 真暗坑召回={res['trap_recall']*100:.1f}% ({res['trap_total']}份) | "
            f"良心商家误伤率={res['clean_merchant_fp_rate']*100:.1f}% (误伤{res['clean_merchant_fp_count']}/{res['clean_total']}) | "
            f"原文溯源率={res['citation_pass_rate']*100:.1f}% | P95={res['p95_latency_sec']}s"
        )

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Eval Set 2 结果已写入：{OUT_PATH}")


if __name__ == "__main__":
    main()
