"""场景一：售前「团购暗坑拆弹 & 真实到手价」引擎（Personal Agent + 多模态 + 双边防误伤护栏）。"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any

from backend.guardrails import verify_pre_purchase_findings
from backend.llm_client import (
    TEXT_MODEL,
    VISION_MODEL,
    chat_completion,
    has_api_key,
    parse_json_block,
)


def _extract_listed_price(text: str, explicit_price: float | None = None) -> float:
    if explicit_price and explicit_price > 0:
        return float(explicit_price)
    for pat in [
        r"(?:仅|团购价|现价|特价|券面价|通兑券[^0-9]{0,6}|套餐[^0-9]{0,6})(\d+(?:\.\d{1,2})?)\s*元",
        r"(\d+(?:\.\d{1,2})?)\s*元",
    ]:
        m = re.search(pat, text or "")
        if m:
            return float(m.group(1))
    return 0.0


def _deterministic_pre_purchase_parse(
    text: str,
    preferences: dict[str, Any],
    listed_price: float | None = None,
    industry: str = "",
) -> dict[str, Any]:
    """确定性条款解析与真实到手价还原（兼作离线演示模式与模型失败降级兜底）。"""
    t = text or ""
    base_price = _extract_listed_price(t, listed_price)
    people = int(preferences.get("people_count", 2) or 2)
    prefer_weekend = bool(preferences.get("weekend_use", True))
    zero_hidden_fee = bool(preferences.get("zero_hidden_fee", True))
    no_advance_booking = bool(preferences.get("no_advance_booking", True))

    confirmed_risks: list[dict[str, Any]] = []
    missing_clauses: list[dict[str, Any]] = []
    breakdown: list[dict[str, Any]] = []
    if base_price > 0:
        breakdown.append({"label": "券面标价", "amount": base_price, "type": "base"})

    extra_mandatory = 0.0
    weekend_surcharge = 0.0
    optional_upgrade = 0.0
    unknown_mandatory_fees: list[str] = []
    prefer_holiday = bool(preferences.get("holiday_use", False))

    # 预处理跨行文本（保留原句用于溯源，同时支持跨行空白匹配）
    t_flat = re.sub(r"\s*\n+\s*", " ", t)

    # 1. 检测一价全含/明确无附加费（良心商家识别！）
    explicit_all_inclusive = any(
        k in t for k in ["一价全含", "无额外", "无任何节假日加价", "小料及茶位2位（已含）", "锅底免费", "20款小料无限续"]
    )

    # 2. 锅底费（仅在锅底价格分句内取最低锅底价，避免误抓同行的纸巾/小料价）
    m_pot = re.search(r"([^。\n]*(?:不含锅底|必点锅底|锅底[^。\n]{0,20}\d+元)[^。\n]*)", t)
    if m_pot and "无额外" not in m_pot.group(1) and "已含" not in m_pot.group(1):
        pot_clause = re.search(r"锅底[^，。；\n]*", m_pot.group(1))
        pot_src = pot_clause.group(0) if pot_clause else m_pot.group(1)
        nums = [float(x) for x in re.findall(r"(\d+(?:\.\d{1,2})?)\s*元", pot_src)]
        pot_min = min(nums) if nums else 48.0
        extra_mandatory += pot_min
        breakdown.append({"label": "到店必点锅底（最低）", "amount": pot_min, "type": "mandatory", "applied": True})
        confirmed_risks.append(
            {
                "clause_state": "DISCLOSED_APPLICABLE",
                "clause_state_label": "已披露且适用",
                "product_action": "已计入本次预计实付，并展示最低必点条件",
                "category": "价格不一致风险 · 必付附加费",
                "severity": "high",
                "title": f"套餐不含锅底，到店必点（最低 +¥{pot_min:.0f}）",
                "matched_preference": "对隐形收费零容忍" if zero_hidden_fee else "价格透明关注",
                "quote": m_pot.group(1).strip(),
                "impact": f"本次到店必付，已直接计入预计实付（+¥{pot_min:.0f}）",
            }
        )

    # 3. 小料/茶位费（按人头）
    m_tea = re.search(r"([^。\n]*(?:小料|茶位)[^。\n]{0,25}(\d+(?:\.\d{1,2})?)\s*元/(?:位|人)[^。\n]*)", t)
    if m_tea and "已含" not in m_tea.group(1) and "无额外" not in m_tea.group(1):
        per_p = float(m_tea.group(2))
        total_tea = per_p * people
        extra_mandatory += total_tea
        breakdown.append(
            {"label": f"小料/茶位费（¥{per_p:.0f}/位 × {people}人）", "amount": total_tea, "type": "mandatory", "applied": True}
        )
        confirmed_risks.append(
            {
                "clause_state": "DISCLOSED_APPLICABLE",
                "clause_state_label": "已披露且适用",
                "product_action": f"已按 {people} 人计入本次预计实付，切换人数自动重算",
                "category": "价格不一致风险 · 按人头附加费",
                "severity": "medium",
                "title": f"小料/茶位另收 ¥{per_p:.0f}/位（{people}人共 +¥{total_tea:.0f}）",
                "matched_preference": f"{people}人同行 · 拒绝隐形附加费" if zero_hidden_fee else f"{people}人同行",
                "quote": m_tea.group(1).strip(),
                "impact": f"按已选 {people} 人核算必付 +¥{total_tea:.0f}",
            }
        )

    # 4. 周末/节假日加价或限时段（绑定用户是否勾选 weekend_use！）
    m_wk = re.search(r"([^。\n]*(?:周末|节假日|周五晚市)[^。\n]{0,25}(?:补差价|加价|加收)\s*(\d+(?:\.\d{1,2})?)\s*元[^。\n]*)", t)
    if m_wk and "无任何节假日加价" not in m_wk.group(1):
        wk_fee = float(m_wk.group(2))
        weekend_surcharge += wk_fee
        breakdown.append(
            {
                "label": "周末/节假日补差（已按周末偏好计入）" if prefer_weekend else "周末/节假日补差（当前选工作日·未计入）",
                "amount": wk_fee,
                "type": "mandatory" if prefer_weekend else "optional",
                "applied": prefer_weekend,
            }
        )
        confirmed_risks.append(
            {
                "clause_state": "DISCLOSED_APPLICABLE" if prefer_weekend else "DISCLOSED_OPTIONAL",
                "clause_state_label": "已披露且适用" if prefer_weekend else "已披露 · 取决于选择",
                "product_action": (
                    f"因您已勾选「周末/节假日使用」，已将 +¥{wk_fee:.0f} 直接计入本次预计实付"
                    if prefer_weekend
                    else f"当前按「工作日」核算未计入；若改为周末到店将自动 +¥{wk_fee:.0f}"
                ),
                "category": "规则与价格风险 · 时段加价",
                "severity": "high" if prefer_weekend else "medium",
                "title": f"周末/节假日使用需另补差价 ¥{wk_fee:.0f}",
                "matched_preference": "命中常驻偏好：主要周末/节假日消费" if prefer_weekend else "当前选择工作日（不触发）",
                "quote": m_wk.group(1).strip(),
                "impact": f"本次周末实付已计入 +¥{wk_fee:.0f}" if prefer_weekend else f"仅周末/节假日到店触发 +¥{wk_fee:.0f}",
            }
        )

    # 5. 丽人卸甲/建构/款式加价（属于「已披露 · 取决于用户选择」）
    m_nail = re.search(r"([^。\n]*(?:卸甲费|建构|另加|另补差价)[^。\n]*)", t)
    if m_nail:
        nums = [float(x) for x in re.findall(r"(\d+)\s*元", m_nail.group(1))]
        add_est = sum(nums[:2]) if len(nums) >= 2 else (nums[0] if nums else 30.0)
        optional_upgrade += add_est
        breakdown.append({"label": "可选升级项（有旧甲需卸甲/建构等·按需触发）", "amount": add_est, "type": "optional", "applied": False})
        confirmed_risks.append(
            {
                "clause_state": "DISCLOSED_OPTIONAL",
                "clause_state_label": "已披露 · 取决于选择",
                "product_action": "单列可选项，不混入裸券必付价；到店按需勾选",
                "category": "价格与服务预期差 · 可选/条件升级项",
                "severity": "high",
                "title": f"卸甲/建构/指定外款式需另加价（按需 +¥{add_est:.0f} 起）",
                "matched_preference": "对隐形收费零容忍" if zero_hidden_fee else "丽人项目核验",
                "quote": m_nail.group(1).strip(),
                "impact": "仅当您有旧甲需卸除或升级款式时产生，下单前可对照自身需求重算",
            }
        )

    # 6. 提前预约限制 / 仅限新客
    m_book = re.search(r"([^。\n]*(?:提前\d+小时|提前\d+天|约满即止|仅限新客)[^。\n]*)", t)
    if m_book:
        confirmed_risks.append(
            {
                "clause_state": "DISCLOSED_APPLICABLE" if no_advance_booking else "DISCLOSED_OPTIONAL",
                "clause_state_label": "已披露且适用" if no_advance_booking else "已披露 · 取决于选择",
                "product_action": "已提示适用门槛，避免临时到店无法核销",
                "category": "规则限制 · 预约与客群门槛",
                "severity": "medium" if no_advance_booking else "low",
                "title": "存在提前预约/名额限制或新客门槛",
                "matched_preference": "命中常驻偏好：不愿提前预约" if no_advance_booking else "使用规则提醒",
                "quote": m_book.group(1).strip(),
                "impact": "临时到店可能无法核销或约不到周末档期",
            }
        )

    # 7. 通用实质限制/费用条款补充抽取（支持跨行匹配 + 区分「已披露且适用 / 取决于选择 / 未知费用不按0处理」）
    substantive_patterns = [
        (r"[^。\n]*(?:除外日期[：:]|圣诞节[^。\n]{0,12}|元旦[^。\n]{0,12}|春节[^。\n]{0,12})[^。\n]*不可用[^。\n]*", "规则限制 · 特定/除外日期不可用", "high", "特定节日或除外日期不可使用", "DISCLOSED_APPLICABLE" if (prefer_holiday or prefer_weekend) else "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*(?:每周五|每周六|周末|法定节假日)[^。\n]*不可用[^。\n]*", "规则限制 · 周末/节假日不可用", "high", "周末或法定节假日不可使用", "DISCLOSED_APPLICABLE" if prefer_weekend else "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*\d{1,2}:\d{2}\s*[-—至]\s*\d{1,2}:\d{2}[^。\n]*可用[^。\n]*", "规则限制 · 分时段可用限制", "medium", "仅限页面指定的固定营业时段核销", "DISCLOSED_APPLICABLE"),
        (r"[^。\n]*(?:仅适用\s*[\d\.]+版本门店|仅部分城市门店适用|部分城市门店适用|2\.0升级店)[^。\n]*", "规则限制 · 适用门店/版本范围限制", "medium", "仅限特定版本或部分指定门店可用，到店前须核对适用门店", "DISCLOSED_APPLICABLE"),
        (r"[^。\n]*升级[^。\n]{0,15}加\s*\d+元[^。\n]*", "价格项 · 可选锅底/菜品升级加价", "medium", "可选升级项目需另付差价（默认基础款不加价）", "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*(?:不可取消|预订成功\s*30分钟后[^。\n]*不可取消)[^。\n]*", "退改限制 · 不可免费取消", "high", "下单/预订30分钟后不可取消", "DISCLOSED_APPLICABLE"),
        (r"[^。\n]*(?:学生用户专享|学生专享|加入商家会员后才可购买|入会购买)[^。\n]*", "客群门槛 · 限特定身份或入会购买", "medium", "需学生身份或先加入商家会员才可购买", "DISCLOSED_APPLICABLE"),
        (r"[^。\n]*(?:发长超过腰部加收\s*30%|不包含漂色|不含漂白|不包括创意染|更高级别发型师[^。\n]*费用|加收\s*300)[^。\n]*", "价格与服务 · 丽人项目/发长额外加价", "high", "发长超标或不含漂色/创意染需另行加价", "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*换导师加收\s*\d+元[^。\n]*", "价格风险 · 指定发型师升级加价", "medium", "换导师或店长需另付升级差价", "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*加收午夜服务费[^。\n]*", "价格风险 · 午夜附加费", "medium", "特定时段或儿童需加收午夜服务费", "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*超过\s*200克[^。\n]*收取\s*100元[^。\n]*", "价格风险 · 剩菜罚款规则", "medium", "剩余食材超重将收取高额餐费", "DISCLOSED_OPTIONAL"),
        (r"[^。\n]*(?:不可单独使用漂发|需要配合染发套餐使用)[^。\n]*", "规则限制 · 捆绑消费门槛", "high", "不可单独核销，需配合其他套餐使用", "DISCLOSED_APPLICABLE"),
        (r"[^。\n]*最多可用餐\s*\d+\s*(?:分钟|小时)[^。\n]*", "规则限制 · 用餐时长限制", "low", "存在明确用餐时长上限", "DISCLOSED_APPLICABLE"),
        (r"[^。\n]*超出\s*24\s*小时[^。\n]*(?:加收|叠加计费)[^。\n]*", "价格项 · 超时叠加计费", "medium", "超出规定时长将自动叠加计费（取决于停留时长）", "DISCLOSED_OPTIONAL"),
    ]
    existing_quotes = {r.get("quote", "") for r in confirmed_risks}
    for pat, cat, sev, title_txt, cstate in substantive_patterns:
        m_sub = re.search(pat, t) or re.search(pat, t_flat)
        if m_sub:
            q_str = m_sub.group(0).strip().lstrip("1234567890.、• ")
            if q_str and q_str not in existing_quotes:
                existing_quotes.add(q_str)
                is_opt = cstate == "DISCLOSED_OPTIONAL"
                confirmed_risks.append(
                    {
                        "clause_state": cstate,
                        "clause_state_label": "已披露 · 取决于选择" if is_opt else "已披露且适用",
                        "product_action": "单列条件可选项，按自身需求核对" if is_opt else "已展示适用门槛，下单前核对行程/门店/时段",
                        "category": cat,
                        "severity": sev,
                        "title": title_txt,
                        "matched_preference": "命中常驻偏好：周末/免预约/拒隐形加价",
                        "quote": q_str,
                        "impact": "下单前需核对自身行程与项目需求，避免到店产生预期差",
                    }
                )

    # 7.5 未知单价的必付/人数超额费用检测（绝不悄悄按 0 元算实付！）
    # 例1：「双人以上免小料」且当前选择 people == 1 -> 1 人小料费单价未知
    if re.search(r"双人以上免小\s*料", t_flat) and people < 2:
        unknown_mandatory_fees.append("1人到店可能另收小料费（页面仅写“双人以上免小料”，未明示单人小料价）")
        missing_clauses.append(
            {
                "item": "单人到店小料费标准未写明（未知费用，未按 ¥0 计入）",
                "reason": "页面标注「双人以上免小料」，您当前选择 1 人同行，可能产生未标价的小料费。",
                "suggested_question": "您好，这款套餐写着双人以上免小料，如果 1 个人到店使用，小料费怎么收？",
            }
        )
    # 例2：「就餐人数超过套餐位次，多出人数正常收取小料费用」且 people > 套餐人数
    m_over_ppl = re.search(r"就餐人数超过套餐位次[^。\n]*收取小料费用", t_flat)
    included_ppl = 4 if ("四人餐" in t_flat or "4人餐" in t_flat) else (2 if ("双人餐" in t_flat or "2人餐" in t_flat) else 2)
    if m_over_ppl and people > included_ppl:
        unknown_mandatory_fees.append(f"超出套餐 {included_ppl} 位次的 {people - included_ppl} 位同行人需另收小料费（单价未写明）")
        missing_clauses.append(
            {
                "item": f"超员小料费标准未写明（当前 {people} 人 > 套餐 {included_ppl} 位，未知费用未按 ¥0 计入）",
                "reason": "页面写明「就餐人数超过套餐位次，多出人数正常收取小料费用」，但未给出每位小料单价。",
                "suggested_question": f"您好，我们 {people} 个人用这份 {included_ppl} 人餐，多出的 {people - included_ppl} 位小料费是每位多少钱？",
            }
        )
    # 例3：「不含过夜服务费」且未明示金额
    if "不含过夜服务费" in t_flat and not re.search(r"过夜[^\n。]{0,12}\d+元", t_flat):
        unknown_mandatory_fees.append("若过夜需另付过夜服务费（页面注明不含过夜费但未标具体金额）")
        missing_clauses.append(
            {
                "item": "过夜服务费金额未写明（页面写明不含过夜服务费，未按 ¥0 计入）",
                "reason": "若停留跨过夜时段将产生额外费用，页面未披露具体收费标准。",
                "suggested_question": "您好，页面注明不含过夜服务费，请问过夜费具体从几点开始算、收多少钱？",
            }
        )

    # 8. 检测“条款缺失”但不污蔑商家（双边生态核心设计！）
    inferred_industry = industry
    if not inferred_industry:
        if any(k in t for k in ["火锅", "烤肉", "双人餐", "毛肚"]):
            inferred_industry = "餐饮"
        elif any(k in t for k in ["美甲", "美睫", "洗剪吹", "美容"]):
            inferred_industry = "丽人"
        elif any(k in t for k in ["酒店", "大床房", "民宿", "房型"]):
            inferred_industry = "酒旅"
        else:
            inferred_industry = "到店综合"

    if not explicit_all_inclusive:
        if inferred_industry == "酒旅" and not any(k in t for k in ["周末加价", "节假日", "加价", "无任何"]):
            missing_clauses.append(
                {
                    "item": "周末/节假日加价规则未写明",
                    "reason": "页面未注明周末或法定节假日是否需补房差，遵循双边防误伤原则不判定商家违规，建议下单前确认。",
                    "suggested_question": "您好，这款299元通兑券在周五/周六或节假日预约入住，是否需要额外加价？",
                }
            )
            missing_clauses.append(
                {
                    "item": "房态提前预约天数未写明",
                    "reason": "页面仅写明在线预约房态，未明确提前几天可约及高峰期房源保障。",
                    "suggested_question": "请问这款团购券需提前几天预约？这周末目前还能约到高级大床房吗？",
                }
            )
        if inferred_industry == "餐饮" and "锅底" not in t and "茶位" not in t and "无额外" not in t:
            missing_clauses.append(
                {
                    "item": "餐具/茶位费说明缺失",
                    "reason": "详情页未明确写明是否包含餐位/茶位费，不推断为违规，建议到店前核实。",
                    "suggested_question": "您好，使用这款团购套餐到店用餐，还有没有额外的茶位费或餐具费？",
                }
            )

    # 通过双边防误伤代码护栏核验
    audit = verify_pre_purchase_findings(t, confirmed_risks, missing_clauses)

    # 生成 HITL 核验清单与外呼话术
    hitl_questions = [mc["suggested_question"] for mc in audit["missing_clauses"]]
    if not hitl_questions and audit["verified_risks"]:
        hitl_questions.append("您好，我想确认一下这份团购券周末到店核销时，除了页面标注的费用外还有其他必点消费吗？")

    # 精确绑定用户当前选择的单一实付价（不再把工作日和周末混成模糊区间丢回给用户！）
    real_min = round(base_price + extra_mandatory, 2)
    real_high = round(base_price + extra_mandatory + weekend_surcharge + optional_upgrade, 2)
    weekday_price = round(base_price + extra_mandatory, 2)
    weekend_price = round(base_price + extra_mandatory + weekend_surcharge, 2)
    selected_price = weekend_price if prefer_weekend else weekday_price
    selected_scenario_label = f"{'周末/节假日' if prefer_weekend else '工作日'} · {people}人同行"
    alt_scenario = None
    if weekend_surcharge > 0:
        alt_scenario = (
            {"label": f"若改为工作日到店（{people}人最低）", "price": weekday_price}
            if prefer_weekend
            else {"label": f"若改为周末/节假日到店（{people}人最低）", "price": weekend_price}
        )
    elif optional_upgrade > 0:
        alt_scenario = {"label": "若到店触发全部已披露可选项（如卸甲/建构）", "price": round(selected_price + optional_upgrade, 2)}

    # 拆分为 4 种产品状态（已披露且适用 / 已披露·取决于选择 / 信息不足 / 承诺与实际冲突引导）
    disclosed_applicable = [r for r in audit["verified_risks"] if r.get("clause_state") != "DISCLOSED_OPTIONAL"]
    disclosed_optional = [r for r in audit["verified_risks"] if r.get("clause_state") == "DISCLOSED_OPTIONAL"]
    four_states = {
        "disclosed_applicable": disclosed_applicable,
        "disclosed_optional": disclosed_optional,
        "info_missing": audit["missing_clauses"],
        "promise_conflict_guide": "若到店后商家口头报价与当前商品页披露版本不一致，属于「承诺与实际冲突」——请保留下单快照与收费小票，直接进入 Tab 02 售后三项判断（风险级别 × 证据状态 × 动作边界）。",
    }

    if audit["is_clean_merchant"] and not audit["missing_clauses"]:
        verdict = "透明良心券 · 可放心购买"
        verdict_level = "clean"
        summary = f"按您当前选择（{selected_scenario_label}），预计实付即券面价 ¥{selected_price:.0f}。页面费用与时段披露清晰透明，未检出必付暗坑，双边防误伤护栏已放行。"
    elif audit["is_clean_merchant"] and audit["missing_clauses"]:
        verdict = "未见明确附加费 · 存在信息不足项待核验"
        verdict_level = "verify"
        summary = f"页面未检出已披露的必付加价，但有 {len(audit['missing_clauses'])} 项关键履约信息不足。为避免误伤正常商家，仅标为「信息不足」并生成到店前核验问题。"
    else:
        delta_selected = round(selected_price - base_price, 2)
        verdict_level = "risk"
        if delta_selected > 0:
            verdict = f"按当前选择（{selected_scenario_label}）预计实付 ¥{selected_price:.0f}（高于券面 ¥{delta_selected:.0f}）"
            alt_txt = f"；{alt_scenario['label']}为 ¥{alt_scenario['price']:.0f}" if alt_scenario else ""
            summary = f"券面 ¥{base_price:.0f}，已将 {len(disclosed_applicable)} 项「已披露且适用」条件直接计入本次实付 ¥{selected_price:.0f}{alt_txt}（另单列 {len(disclosed_optional)} 项可选条件）。"
        else:
            verdict = f"检出 {len(disclosed_applicable)} 项适用限制 / {len(disclosed_optional)} 项条件可选加价 · 下单前请核对"
            summary = f"按当前选择（{selected_scenario_label}）裸券必付为 ¥{selected_price:.0f}，页面另已披露条件加价或使用门槛（已拆分「适用」与「取决于选择」两类状态）。"

    return {
        "industry": inferred_industry,
        "listed_price": base_price,
        "real_price_min": real_min,
        "real_price_high": real_high,
        "selected_real_price": selected_price,
        "selected_scenario_label": selected_scenario_label,
        "alt_scenario": alt_scenario,
        "optional_upgrade_est": optional_upgrade,
        "has_unknown_mandatory_fee": len(unknown_mandatory_fees) > 0,
        "unknown_mandatory_fees": unknown_mandatory_fees,
        "four_states": four_states,
        "price_breakdown": breakdown,
        "verdict": verdict,
        "verdict_level": verdict_level,
        "summary": summary,
        "verified_risks": audit["verified_risks"],
        "missing_clauses": audit["missing_clauses"],
        "hitl_verification_script": hitl_questions,
        "guardrail_audit": {
            "is_clean_merchant": audit["is_clean_merchant"],
            "citation_pass_rate": audit["citation_pass_rate"],
            "blocked_hallucinations": audit["blocked_hallucinations"],
            "bilateral_protection": "已启用：拆分为「已披露且适用 / 已披露·取决于选择 / 信息不足 / 承诺与实际冲突」四态，条款缺失绝不污蔑正常商家",
        },
        "extracted_source_text": t,
    }


def analyze_pre_purchase(
    raw_text: str = "",
    image_base64: str | None = None,
    preferences: dict[str, Any] | None = None,
    listed_price: float | None = None,
    industry: str = "",
    use_live_llm: bool = False,
) -> dict[str, Any]:
    """执行售前多模态/文本暗坑拆弹分析。"""
    t0 = time.time()
    prefs = preferences or {
        "weekend_use": True,
        "people_count": 2,
        "zero_hidden_fee": True,
        "no_advance_booking": True,
    }
    trace: list[dict[str, Any]] = []
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    mode_used = "offline_deterministic"
    source_text = (raw_text or "").strip()

    # Step 1：若上传了截图且开启实时模型 -> 调用 glm-4v-flash 做多模态 OCR 与条款抽取
    if image_base64 and use_live_llm and has_api_key():
        vision_prompt = (
            "你是本地生活团购详情页信息提取助手。请逐字准确提取图片中的："
            "1）商品标题与券面价格；2）套餐包含内容；3）购买须知、使用时间、节假日加价、锅底/小料/茶位/卸甲等附加费、预约要求、退改规则。"
            "只提取图片中真实看到的文字，绝不编造图片里没有的内容。直接输出整理后的纯文本。"
        )
        img_url = image_base64 if image_base64.startswith("data:") else f"data:image/jpeg;base64,{image_base64}"
        ck = hashlib.sha256(img_url[:500].encode("utf-8")).hexdigest()[:16]
        vres = chat_completion(
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": vision_prompt},
                        {"type": "image_url", "image_url": {"url": img_url}},
                    ],
                }
            ],
            task="pre_purchase_vision_ocr",
            model=VISION_MODEL,
            max_tokens=900,
            cache_key=f"vision:{ck}",
        )
        extracted_img_text = vres["content"].strip()
        source_text = f"{source_text}\n{extracted_img_text}".strip() if source_text else extracted_img_text
        for k in usage_total:
            usage_total[k] += vres["usage"].get(k, 0)
        trace.append(
            {
                "step": 1,
                "tool": f"multimodal_ocr ({VISION_MODEL})",
                "status": "ok",
                "elapsed_sec": vres["elapsed_sec"],
                "summary": f"完成真实截图视觉解析，提取条款文本 {len(extracted_img_text)} 字。",
            }
        )
        mode_used = "live_llm_multimodal"
    elif image_base64 and not (use_live_llm and has_api_key()):
        trace.append(
            {
                "step": 1,
                "tool": "multimodal_ocr (未开启实时模型)",
                "status": "skipped",
                "elapsed_sec": 0.0,
                "summary": "当前为离线演示模式或未检测到 ~/.zhipu_key；请开启顶部“实时模型模式”以调用 glm-4v-flash 读图，或同时粘贴商品文案。",
            }
        )

    # 先跑确定性基线解析（计算精准金额与条款缺口）
    det_result = _deterministic_pre_purchase_parse(
        text=source_text,
        preferences=prefs,
        listed_price=listed_price,
        industry=industry,
    )
    trace.append(
        {
            "step": len(trace) + 1,
            "tool": "calc_real_price_and_rules",
            "status": "ok",
            "elapsed_sec": round(time.time() - t0, 3),
            "summary": f"识别券面价 ¥{det_result['listed_price']:.0f}，核算实际区间 ¥{det_result['real_price_min']:.0f}–¥{det_result['real_price_high']:.0f}。",
        }
    )

    # Step 2：若开启实时模型且有文本 -> 用 glm-4-flash 做语义补充识别（Pre-C 混合精准架构），再过双边防误伤代码核验！
    if use_live_llm and has_api_key() and source_text:
        pref_desc = (
            f"周末/节假日消费={prefs.get('weekend_use')}, 同行人数={prefs.get('people_count', 2)}, "
            f"拒绝隐形收费={prefs.get('zero_hidden_fee')}, 不愿提前预约={prefs.get('no_advance_booking')}"
        )
        # Head+Tail 智能窗口，避免长详情页尾部购买须知被截断
        llm_input_text = (
            source_text if len(source_text) <= 2600 else f"{source_text[:900]}\n...\n{source_text[-1700:]}"
        )
        sys_prompt = (
            "你是「券盾」团购售前暗坑拆弹 Agent，必须严格遵守【双边生态防误伤准则】：\n"
            "1. 仅当原文明确出现【实质性额外收费/加价（锅底/小料/茶位/卸甲/发长加价/午夜费/剩菜罚款/捆绑消费）】或"
            "【实质性履约限制（周末节假日不可用/仅工作日/提前预约/限时/限学生会员/不可取消）】时，列入 confirmed_risks，并逐字复制原文 quote。\n"
            "2. 行业常规声明（不与优惠同享、发票自询、高峰等位、时令菜品调整、不可包间、仅限堂食、限用1张）不属于暗坑，绝不能放入 confirmed_risks。\n"
            "3. 未写明的关键条款放入 missing_clauses（仅建议核验，不判违规）。\n"
            "严格返回 JSON：{\"confirmed_risks\":[{\"category\":\"\",\"severity\":\"high|medium|low\",\"title\":\"\",\"matched_preference\":\"\",\"quote\":\"\",\"impact\":\"\"}],\"missing_clauses\":[{\"item\":\"\",\"reason\":\"\",\"suggested_question\":\"\"}]}"
        )
        user_msg = f"【用户常驻偏好】{pref_desc}\n\n【商品详情页原文】\n{llm_input_text}"
        ck = hashlib.sha256(user_msg.encode("utf-8")).hexdigest()[:16]
        try:
            lres = chat_completion(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                ],
                task="pre_purchase_risk_extract",
                model=TEXT_MODEL,
                max_tokens=900,
                cache_key=f"preC:{ck}",
            )
            for k in usage_total:
                usage_total[k] += lres["usage"].get(k, 0)
            parsed = parse_json_block(lres["content"])
            if parsed and isinstance(parsed.get("confirmed_risks"), list):
                merged = list(parsed.get("confirmed_risks", [])) + list(det_result["verified_risks"])
                audit = verify_pre_purchase_findings(
                    source_text,
                    merged,
                    parsed.get("missing_clauses", []),
                )
                benign_noise = ("同享", "发票", "等位", "高峰", "包间", "未成年", "仅限堂食", "时令", "打包盒", "限用1张")
                filtered: list[dict[str, Any]] = []
                seen_q: set[str] = set()
                for r in audit["verified_risks"]:
                    sig = r.get("quote", "")[:18]
                    txt_join = r.get("title", "") + r.get("quote", "")
                    if any(bn in txt_join for bn in benign_noise) and not any(
                        k in txt_join for k in ("加价", "加收", "30%", "300", "100元", "19.9", "不可用", "不可取消", "预约", "分钟", "工作日", "会员", "学生", "漂色", "单独")
                    ):
                        continue
                    if sig not in seen_q:
                        seen_q.add(sig)
                        filtered.append(r)
                det_result["verified_risks"] = filtered
                det_result["missing_clauses"] = audit["missing_clauses"] or det_result["missing_clauses"]
                det_result["guardrail_audit"]["is_clean_merchant"] = len(filtered) == 0
                det_result["guardrail_audit"]["citation_pass_rate"] = audit["citation_pass_rate"]
                det_result["guardrail_audit"]["blocked_hallucinations"] = audit["blocked_hallucinations"]
                if audit["missing_clauses"]:
                    det_result["hitl_verification_script"] = [
                        m.get("suggested_question", "") for m in audit["missing_clauses"] if m.get("suggested_question")
                    ]
                mode_used = "live_llm_multimodal" if image_base64 else "live_llm_text"
                trace.append(
                    {
                        "step": len(trace) + 1,
                        "tool": f"Pre-C 混合拆弹 ({TEXT_MODEL}) + 双边防误伤校验",
                        "status": "ok",
                        "elapsed_sec": lres["elapsed_sec"],
                        "summary": f"混合拆弹完成，通过原文溯源核验 {len(filtered)} 条，拦截无据/常规误报 {len(audit['blocked_hallucinations'])} 条。",
                    }
                )
        except Exception as exc:
            trace.append(
                {
                    "step": len(trace) + 1,
                    "tool": "llm_fallback",
                    "status": "fallback",
                    "elapsed_sec": 0.0,
                    "summary": f"实时模型调用异常（{exc}），已平滑降级为确定性规则引擎。",
                }
            )

    det_result["trace"] = trace
    det_result["usage"] = usage_total
    det_result["mode_used"] = mode_used
    det_result["elapsed_sec"] = round(time.time() - t0, 3)
    return det_result
