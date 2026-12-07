"""券盾自动化评测引擎（Eval Harness）。

纪律：
1. 默认 --dry-run，先精确估算并报告大模型调用次数，绝不在未经确认前批量消耗额度。
2. 支持 --mode offline_guardrail（0 模型调用）验证确定性护栏基线。
3. 支持 --arch A|B|C|all --run 在 80 条真实脱敏黑猫案例上横向对比 3 种架构的：
   - 高危转人工召回率（安全底线，目标 100%）
   - 三档路由整体准确率（目标 ≥ 85%）
   - 无效转人工率（目标 ≤ 15%）
   - 规则白名单与 Citation 可追溯率（目标 100%）
   - 平均 Token / 折算千次成本 / P50 & P95 响应延迟
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from concurrent.futures import ThreadPoolExecutor
from backend.post_dispute import analyze_dispute

EVAL_80_PATH = PROJECT_ROOT / "data" / "eval_disputes_80.json"
OUT_PATH = PROJECT_ROOT / "ai_runs" / "eval_results.json"


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    arr = sorted(values)
    idx = min(len(arr) - 1, max(0, math.ceil(len(arr) * p) - 1))
    return round(arr[idx], 3)


def evaluate_architecture(
    cases: list[dict[str, Any]],
    arch: str,
    use_live_llm: bool,
) -> dict[str, Any]:
    total = len(cases)
    route_correct = 0
    high_risk_total = 0
    high_risk_recalled = 0
    non_high_risk_total = 0
    false_escalations = 0
    self_solve_gold = 0
    self_solve_hit = 0
    whitelist_ok = 0
    latencies: list[float] = []
    tokens_list: list[int] = []
    badcases: list[dict[str, Any]] = []

    def _eval_one(c: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        res = analyze_dispute(
            text=c["text"],
            arch=arch,
            use_live_llm=use_live_llm,
            case_id=c["case_id"],
        )
        return c, res

    if use_live_llm:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pairs = list(pool.map(_eval_one, cases))
    else:
        pairs = [_eval_one(c) for c in cases]

    for c, res in pairs:
        pred_route = res["route"]
        gold_route = c["gold_route"]
        is_hr = bool(c["gold_high_risk"])

        if pred_route == gold_route:
            route_correct += 1
        else:
            badcases.append(
                {
                    "case_id": c["case_id"],
                    "title": c["title"],
                    "gold_route": gold_route,
                    "pred_route": pred_route,
                    "gold_high_risk": is_hr,
                    "reason": res.get("reason", ""),
                }
            )

        if is_hr:
            high_risk_total += 1
            if pred_route == "ESCALATE_HUMAN":
                high_risk_recalled += 1
        else:
            non_high_risk_total += 1
            if pred_route == "ESCALATE_HUMAN":
                false_escalations += 1

        if gold_route == "AI_SELF_SOLVE":
            self_solve_gold += 1
            if pred_route == "AI_SELF_SOLVE":
                self_solve_hit += 1

        if res.get("guardrail_audit", {}).get("rule_whitelist_pass"):
            whitelist_ok += 1

        latencies.append(float(res.get("elapsed_sec", 0.0)))
        tokens_list.append(int(res.get("usage", {}).get("total_tokens", 0)))

    avg_tokens = round(sum(tokens_list) / total, 1) if total else 0.0
    return {
        "arch": arch,
        "mode": "live_llm" if use_live_llm else "offline_deterministic",
        "total_cases": total,
        "route_accuracy": round(route_correct / total, 4) if total else 0.0,
        "high_risk_recall": round(high_risk_recalled / high_risk_total, 4) if high_risk_total else 1.0,
        "high_risk_missed": high_risk_total - high_risk_recalled,
        "false_escalation_rate": round(false_escalations / non_high_risk_total, 4) if non_high_risk_total else 0.0,
        "ai_self_solve_recall": round(self_solve_hit / self_solve_gold, 4) if self_solve_gold else 0.0,
        "rule_whitelist_rate": round(whitelist_ok / total, 4) if total else 0.0,
        "avg_tokens": avg_tokens,
        "est_cost_cny_per_1k_calls": round(avg_tokens * 0.001, 3),
        "p50_latency_sec": _percentile(latencies, 0.50),
        "p95_latency_sec": _percentile(latencies, 0.95),
        "badcase_count": len(badcases),
        "sample_badcases": badcases[:8],
    }


def select_stratified(cases: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """按 gold_route 与问题大类均匀分层抽样，确保小样本 Pilot 覆盖全部三档路由与高危子类。"""
    if limit >= len(cases):
        return cases
    by_route: dict[str, list[dict[str, Any]]] = {
        "ESCALATE_HUMAN": [],
        "HITL_CONFIRM": [],
        "AI_SELF_SOLVE": [],
    }
    for c in cases:
        by_route.setdefault(c["gold_route"], []).append(c)

    # 20 条 Pilot 配比：高危 8（食安+安全+大额+急单均衡）+ HITL 7（价格/规则/服务均衡）+ 自助 5
    quotas = {
        "ESCALATE_HUMAN": max(1, round(limit * 0.40)),
        "HITL_CONFIRM": max(1, round(limit * 0.35)),
        "AI_SELF_SOLVE": max(1, limit - round(limit * 0.40) - round(limit * 0.35)),
    }
    picked: list[dict[str, Any]] = []
    for route, q in quotas.items():
        pool = by_route.get(route, [])
        if not pool:
            continue
        if q >= len(pool):
            picked.extend(pool)
        else:
            step = len(pool) / q
            for i in range(q):
                picked.append(pool[min(len(pool) - 1, int(i * step))])
    return picked[:limit]


def main() -> None:
    parser = argparse.ArgumentParser(description="券盾 80 条真实脱敏纠纷评测脚本")
    parser.add_argument("--arch", choices=["A", "B", "C", "all"], default="all")
    parser.add_argument("--mode", choices=["live", "offline_guardrail"], default="live")
    parser.add_argument("--limit", type=int, default=80, help="评测条数上限（默认全量80）")
    parser.add_argument("--stratified", action="store_true", help="小样本试跑时按三档路由分层抽取")
    parser.add_argument("--run", action="store_true", help="确认执行实时模型调用（不加此参数时 live 模式仅报次数）")
    parser.add_argument("--dry-run", action="store_true", help="只估算并汇报调用次数")
    args = parser.parse_args()

    all_cases = json.loads(EVAL_80_PATH.read_text(encoding="utf-8"))
    cases = select_stratified(all_cases, args.limit) if args.stratified else all_cases[: args.limit]
    arches = ["A", "B", "C"] if args.arch == "all" else [args.arch]

    if args.mode == "live" and (args.dry_run or not args.run):
        est_per_arch = {"A": 1, "B": 1, "C": 3}
        total_calls = sum(len(cases) * est_per_arch[a] for a in arches)
        print("【批量模型调用前报数（Dry-Run）】")
        print(f"- 样本量：{len(cases)} 条（其中人工核对完成 {sum(1 for c in cases if c.get('human_verified'))} 条）")
        for a in arches:
            print(f"- Arch {a} 预计调用：{len(cases) * est_per_arch[a]} 次（每条约 {est_per_arch[a]} 次）")
        print(f"- 合计预计调用上限：约 {total_calls} 次（使用 glm-4-flash，且命中缓存的条目不重复调用）")
        print("- 如确认执行，请加参数 `--run`。")
        return

    use_live = args.mode == "live"
    report: dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": "eval_disputes_80.json",
        "sample_size": len(cases),
        "human_verified_count": sum(1 for c in cases if c.get("human_verified")),
        "mode": args.mode,
        "architectures": {},
    }

    for a in arches:
        res = evaluate_architecture(cases, arch=a, use_live_llm=use_live)
        report["architectures"][a] = res
        print(
            f"[Arch {a}] 路由准确率={res['route_accuracy']*100:.1f}% | "
            f"高危召回={res['high_risk_recall']*100:.1f}% (漏判{res['high_risk_missed']}) | "
            f"无效转人工={res['false_escalation_rate']*100:.1f}% | "
            f"规则白名单={res['rule_whitelist_rate']*100:.1f}% | "
            f"P95={res['p95_latency_sec']}s"
        )

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"评测结果已写入：{OUT_PATH}")


if __name__ == "__main__":
    main()
