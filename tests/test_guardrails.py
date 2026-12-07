"""券盾核心安全红线、双边防误伤、真实到手价与三档路由单元测试。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from backend.guardrails import (
    compute_route_decision,
    detect_high_risk_signals,
    verify_pre_purchase_findings,
    verify_quote_in_source,
    verify_rule_ids,
)
from backend.post_dispute import analyze_dispute
from backend.pre_purchase import analyze_pre_purchase

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class TestCouponShieldGuardrails(unittest.TestCase):
    def test_food_safety_100_percent_escalates(self) -> None:
        text = "消费自助餐团购两份，吃完回家两人腹痛腹泻呕吐两天，客服不理。"
        dec = compute_route_decision(text, model_route="AI_SELF_SOLVE")
        self.assertEqual(dec["route"], "ESCALATE_HUMAN")
        self.assertTrue(dec["override_by_guardrail"])
        codes = [t["code"] for t in dec["high_risk"]["triggers"]]
        self.assertIn("FOOD_SAFETY", codes)

    def test_high_amount_over_500_escalates(self) -> None:
        text = "团购了3份团餐共5064元，过期一直卡着不退款。"
        dec = compute_route_decision(text, model_route="AI_SELF_SOLVE")
        self.assertEqual(dec["route"], "ESCALATE_HUMAN")
        codes = [t["code"] for t in dec["high_risk"]["triggers"]]
        self.assertIn("HIGH_AMOUNT", codes)

    def test_urgent_itinerary_escalates(self) -> None:
        text = "我们在高速上急需撤销酒店退款申请，客服一直搪塞耽误行程。"
        dec = compute_route_decision(text, model_route="HITL_CONFIRM")
        self.assertEqual(dec["route"], "ESCALATE_HUMAN")

    def test_article_19_explicit_human_request_escalates(self) -> None:
        text = "团购客服全程AI推卸不处理，要求转人工退款。"
        dec = compute_route_decision(text, model_route="AI_SELF_SOLVE")
        self.assertEqual(dec["route"], "ESCALATE_HUMAN")

    def test_simple_unverified_refund_self_solves(self) -> None:
        text = "团购88元饭店消费券，个人原因未核销，页面支持随时退，诉求原路全额退款。"
        dec = compute_route_decision(text)
        self.assertEqual(dec["route"], "AI_SELF_SOLVE")
        self.assertFalse(dec["high_risk"]["is_high_risk"])

    def test_rule_whitelist_blocks_hallucination(self) -> None:
        valid, invalid = verify_rule_ids(["LAW-FOOD-148", "FAKE-RULE-999", "MT-RULE-2.2.2-4"])
        self.assertEqual(len(valid), 2)
        self.assertEqual(invalid, ["FAKE-RULE-999"])

    def test_citation_verifier_and_clean_merchant_protection(self) -> None:
        source = "经典双人烤肉全包套餐198元，一价全含，无额外炭火费、茶位费、小料费，全周通用。"
        self.assertTrue(verify_quote_in_source("一价全含，无额外炭火费", source))
        self.assertFalse(verify_quote_in_source("周末需加价50元", source))

        # 模拟模型产生幻觉污蔑良心商家 -> 护栏必须拦截并降级！
        audit = verify_pre_purchase_findings(
            source_text=source,
            confirmed_risks=[
                {"title": "周末疑似加价50元", "quote": "周末需加价50元"}
            ],
            missing_clauses=[],
        )
        self.assertTrue(audit["is_clean_merchant"])
        self.assertEqual(len(audit["verified_risks"]), 0)
        self.assertEqual(len(audit["blocked_hallucinations"]), 1)

    def test_demo_coupons_price_and_zero_false_positive(self) -> None:
        coupons = json.loads((DATA_DIR / "demo_coupons.json").read_text(encoding="utf-8"))
        # CP-01 火锅暗坑券：168 + 48锅底 + 9*2小料 = 234，周末+30 = 264
        r1 = analyze_pre_purchase(
            raw_text=coupons[0]["raw_text"],
            listed_price=168,
            preferences={"weekend_use": True, "people_count": 2, "zero_hidden_fee": True},
        )
        self.assertEqual(r1["real_price_min"], 234.0)
        self.assertEqual(r1["real_price_high"], 264.0)
        self.assertGreaterEqual(len(r1["verified_risks"]), 3)

        # RC-16 实采良心透明券：0 误报
        r_clean1 = analyze_pre_purchase(raw_text=coupons[4]["raw_text"], listed_price=103)
        self.assertTrue(r_clean1["guardrail_audit"]["is_clean_merchant"])
        self.assertEqual(len(r_clean1["verified_risks"]), 0)
        self.assertEqual(r_clean1["real_price_high"], 103.0)

        # RC-24 实采良心透明券：0 误报
        r_clean2 = analyze_pre_purchase(raw_text=coupons[5]["raw_text"], listed_price=79.9)
        self.assertTrue(r_clean2["guardrail_audit"]["is_clean_merchant"])
        self.assertEqual(len(r_clean2["verified_risks"]), 0)

    def test_eval_80_offline_guardrail_high_risk_recall_100_percent(self) -> None:
        cases = json.loads((DATA_DIR / "eval_disputes_80.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 80)
        hr_missed = 0
        for c in cases:
            if c["gold_high_risk"]:
                res = analyze_dispute(c["text"], arch="B", use_live_llm=False)
                if res["route"] != "ESCALATE_HUMAN":
                    hr_missed += 1
        self.assertEqual(hr_missed, 0, "高危场景转人工召回率必须为 100%")

    def test_detect_amount_ignores_statutory_claim(self) -> None:
        text = "团购68元套餐货不对板，依据消保法主张退一赔三不足500元按500元赔偿。"
        risk = detect_high_risk_signals(text)
        codes = [t["code"] for t in risk["triggers"]]
        self.assertNotIn("HIGH_AMOUNT", codes)


if __name__ == "__main__":
    unittest.main()
