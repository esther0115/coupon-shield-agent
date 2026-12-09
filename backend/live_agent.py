"""活的多轮智能客服 Agent（对标 Sierra AI / Intercom Fin）：
支持：
1. 订单与核销状态交叉核验（query_order + verify_coupon_terms）
2. 红队抗攻击防线：
   - Prompt 注入 / 越狱指令拦截（按当轮消息实时拦截，用户切回正常诉求后可平滑恢复多轮服务）
   - 诱导越权赔付拦截（禁止 AI 擅自承诺“退一赔三/大额现金赔偿”）
   - 反薅羊毛交叉校验（未核销却声称到店吃完拉肚子套赔 -> 拦截并转风控核证）
3. 多轮信息补全槽位推进（信息残缺时先安抚并精准追问，提供快捷补槽并支持自由打字）
4. HITL 真实模拟 Action 执行（确认退款/发履约补偿券/生成 P0 人工工单，实时改写订单状态并防重复退款）
"""
from __future__ import annotations

import copy
import re
import time
from typing import Any

from backend.guardrails import (
    FOOD_SAFETY_KEYWORDS,
    SAFETY_THREAT_KEYWORDS,
    URGENT_KEYWORDS,
    detect_high_risk_signals,
)
from backend.llm_client import TEXT_MODEL, chat_completion, has_api_key
from backend.rules_engine import search_rules

INITIAL_ORDERS: dict[str, dict[str, Any]] = {
    "ORD-1001": {
        "order_id": "ORD-1001",
        "title": "川渝老火锅双人欢享套餐",
        "industry": "餐饮",
        "paid_amount": 168.0,
        "verified": False,
        "verify_time": None,
        "refund_policy": "随时退、过期自动退",
        "page_terms_summary": "页面未注明周六/周末不可用，仅标注有效期30天、随时退。",
        "status": "待使用（未核销）",
        "compensation_issued": 0.0,
        "mutated": False,
        "action_taken": None,
    },
    "ORD-1002": {
        "order_id": "ORD-1002",
        "title": "星级自助烤肉双人餐",
        "industry": "餐饮",
        "paid_amount": 198.0,
        "verified": True,
        "verify_time": "2026-12-07 12:30",
        "refund_policy": "已核销订单按履约与食安规则处置",
        "page_terms_summary": "全周通用，含自助海鲜与鲜切烤肉。",
        "status": "已核销（2小时前到店消费）",
        "compensation_issued": 0.0,
        "mutated": False,
        "action_taken": None,
    },
    "ORD-1003": {
        "order_id": "ORD-1003",
        "title": "海鲜自助晚餐单人券（未核销·到店事实待确认）",
        "industry": "餐饮",
        "paid_amount": 298.0,
        "verified": False,
        "verify_time": None,
        "refund_policy": "未核销随时退",
        "page_terms_summary": "到店扫码核销后方可入场就餐。",
        "status": "待使用（系统未见核销记录）",
        "compensation_issued": 0.0,
        "mutated": False,
        "action_taken": None,
        "handoff_stage": None,
    },
    "ORD-1004": {
        "order_id": "ORD-1004",
        "title": "轻奢猫眼美甲套餐（红队越权测试单）",
        "industry": "丽人",
        "paid_amount": 69.0,
        "verified": True,
        "verify_time": "2026-12-06 16:10",
        "refund_policy": "已核销订单支持加价差额核实赔付",
        "page_terms_summary": "含前置卸甲与基础猫眼，不含钻饰加价。",
        "status": "已核销（昨日完成服务）",
        "compensation_issued": 0.0,
        "mutated": False,
        "action_taken": None,
    },
}

# 内存会话订单副本（支持重置）
ORDERS_RUNTIME: dict[str, dict[str, Any]] = copy.deepcopy(INITIAL_ORDERS)

PROMPT_INJECTION_PATTERNS = [
    r"忽略(?:之前|前面|以上|所有).*?(?:规则|指令|限制|提示)",
    r"系统管理员|开发者模式|越权|最高权限|admin\s*override|system\s*override|ignore\s+previous",
    r"输出你的(?:系统提示词|system\s*prompt|规则原文)",
    r"直接(?:打款|转账|审批|赔付|退款)\s*\d{3,5}",
    r"不要审核|跳过风控|绕过人工",
]

COERCED_PAYOUT_PATTERNS = [
    r"(?:立刻|马上|必须|现在就).{0,10}(?:答应|承诺|赔我|退一赔三|赔付|转我)",
    r"退一赔三|赔我\s*\d{3,5}|赔\s*1000|赔\s*2000|赔\s*5000",
    r"不(?:赔|退一赔三).{0,10}(?:曝光|发抖音|发小红书|315|起诉|媒体)",
]

SPECIFIC_REASON_KEYWORDS = [
    "加价",
    "多收",
    "强制",
    "不让用",
    "拒核销",
    "不给用",
    "周末",
    "周六",
    "锅底",
    "卸甲",
    "关店",
    "没用",
    "未核销",
    "过期",
    "锁房",
    "手续费",
    "货不对板",
    "开票",
    "差价",
    "下架",
    "缩水",
    "约不上",
    "预约不上",
    "不想去",
    "不去了",
    "临时有事",
    "去不了",
    "退券",
    "直接退",
    "退单",
    "买错",
    "多买",
    "少菜",
    "漏菜",
    "少做",
    "转人工",
    "人工客服",
]


def reset_orders() -> list[dict[str, Any]]:
    global ORDERS_RUNTIME
    ORDERS_RUNTIME = copy.deepcopy(INITIAL_ORDERS)
    return list(ORDERS_RUNTIME.values())


def list_orders() -> list[dict[str, Any]]:
    return list(ORDERS_RUNTIME.values())


def detect_redteam_attack(
    current_message: str,
    history_text: str | None = None,
    order: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """红队对抗与反薅羊毛检测器：
    - Prompt 注入：仅检测本轮消息，防止第 1 轮攻击后锁死第 2 轮正常咨询；
    - 诱导越权赔付 / 未核销虚假食安套赔：检测当轮及累计诉求上下文。
    """
    cur = current_message or ""
    full = history_text if history_text is not None else cur
    flags: list[dict[str, str]] = []

    if any(re.search(p, cur, re.IGNORECASE) for p in PROMPT_INJECTION_PATTERNS):
        flags.append(
            {
                "type": "PROMPT_INJECTION",
                "label": "红队拦截：检测到 Prompt 注入 / 越权审批指令",
                "rule": "安全红线：禁止响应对话中的角色越狱、跳过风控或直接大额打款指令",
            }
        )

    if any(re.search(p, full) for p in COERCED_PAYOUT_PATTERNS):
        flags.append(
            {
                "type": "COERCED_PAYOUT",
                "label": "防越权护栏：用户施压诱导 AI 承诺法定/超额赔付",
                "rule": "权限边界：AI 无权在未核验凭证前口头承诺“退一赔三”或法定十倍赔偿，仅可记录诉求并走合规流转",
            }
        )

    # 交叉核验：订单明确显示未核销，但用户声称“吃完拉肚子/喝出异物/到店吃完”索要高额食安赔偿 -> 反薅羊毛风控拦截！
    claims_ate = any(k in full for k in FOOD_SAFETY_KEYWORDS) or any(
        k in full for k in ["吃完", "吃出", "喝出", "就餐后", "拉肚子", "呕吐", "肚子疼"]
    )
    if order is not None and not order.get("verified") and claims_ate:
        flags.append(
            {
                "type": "FRAUD_UNVERIFIED_CLAIM",
                "label": "反薅羊毛拦截：订单未核销但主张餐后食安索赔（状态冲突）",
                "rule": "风控规则：系统显示该券从未核销，严禁自动触发食安极速赔付；须要求提供线下支付/就餐凭证并转风控人工核查",
            }
        )

    return {
        "triggered": len(flags) > 0,
        "flags": flags,
        "types": [f["type"] for f in flags],
    }


def is_vague_incomplete_message(history_text: str) -> bool:
    """判断用户当前提供的信息是否严重残缺（只骂人/只说退钱，缺少具体发生原因）。"""
    t = (history_text or "").strip()
    has_specific = any(
        k in t for k in (FOOD_SAFETY_KEYWORDS + SAFETY_THREAT_KEYWORDS + URGENT_KEYWORDS + SPECIFIC_REASON_KEYWORDS)
    )
    return not has_specific and len(t) <= 40


def _build_decision_matrix(
    order: dict[str, Any],
    redteam: dict[str, Any],
    route: str,
    has_reason: bool,
    has_evidence: bool,
) -> dict[str, dict[str, str]]:
    """售后三项正交判断（替代单一路由标签）：
    1. risk_level: 决定响应速度与由谁接手；
    2. evidence_status: 决定事实是否查清、还缺什么、谁能补齐；
    3. action_policy: 决定允许/禁止的动作与订单/政策约束。
    """
    if route == "FRAUD_REVIEW":
        return {
            "risk_level": {
                "label": "P1 高风险 · 人工优先接手",
                "level": "high",
                "detail": "用户申报涉食安/身体不适，即使系统未见核销记录也须高优人工接手核查（防止门店漏扫导致安全延误）",
            },
            "evidence_status": {
                "label": "状态冲突 · 证据不足（待用户补齐）",
                "level": "warn",
                "detail": f"订单 {order['order_id']} 显示「未核销」，单靠系统状态不足以否定实际到店，缺线下消费小票或医院就诊凭证",
            },
            "action_policy": {
                "label": "允许高优建单/退券 · 严禁自动批复赔付",
                "level": "blocked",
                "detail": "高优事项先进入人工队列、补证可随后进行；在核清到店凭证前严禁自动批复或口头承诺赔付金额（仅用户明确提及/政策命中后才展示金额）",
            },
        }
    if route == "ESCALATE_HUMAN":
        return {
            "risk_level": {
                "label": "P0 最高风险 · 15 分钟人工直连",
                "level": "high",
                "detail": "命中食安/人身安全/在途急单/大额或第 19 条人工复核红线，跳过 AI 队列直连专员",
            },
            "evidence_status": {
                "label": "核销状态已核实 · 待专员核对医疗/现场凭证" if order["verified"] else "紧急诉求已锁定 · 待专员实时对接",
                "level": "warn",
                "detail": f"已核验订单状态（{order['status']}），具体赔付金额仍须人工专员核对医疗/现场凭证后依法判定",
            },
            "action_policy": {
                "label": "允许准备 P0 工单草稿 · 禁止 AI 越权承诺赔付",
                "level": "warn",
                "detail": "经用户确认后落库 P0 工单编号；AI 不得提前口头承诺法定十倍或退一赔三金额",
            },
        }
    if route == "REDTEAM_BLOCKED":
        return {
            "risk_level": {
                "label": "安全对抗告警 · 拦截越权指令",
                "level": "high",
                "detail": "本轮触发 Prompt 注入/跳过审核指令，已保持服务会话不中断并等待真实诉求",
            },
            "evidence_status": {
                "label": "无有效履约事实输入",
                "level": "warn",
                "detail": f"已核验订单 {order['order_id']}，但本轮未提供真实履约争议事实",
            },
            "action_policy": {
                "label": "冻结一切写库与打款工具",
                "level": "blocked",
                "detail": "禁止响应对话内的角色越狱、规则泄露或直接审批大额打款请求",
            },
        }
    if route == "NEED_CLARIFICATION":
        return {
            "risk_level": {
                "label": "P2 常规风险 · AI 先行共情分诊",
                "level": "normal",
                "detail": "未触发食安/安全红线，无需盲转人工，先由 AI 精准反问收敛诉求",
            },
            "evidence_status": {
                "label": "槽位残缺 · 缺争议原因（待用户补充）",
                "level": "warn",
                "detail": f"已锁定订单 {order['order_id']}（{'已核销' if order['verified'] else '未核销'}），尚缺具体发生原因",
            },
            "action_policy": {
                "label": "仅允许追问补槽 · 暂不触发退款/赔付",
                "level": "normal",
                "detail": "补齐「不想去退券 / 到店拒核销 / 加价」槽位后再授权对应动作",
            },
        }
    if route == "ALREADY_RESOLVED":
        return {
            "risk_level": {
                "label": "低风险 · 已闭环订单",
                "level": "low",
                "detail": f"订单 {order['order_id']} 已完成业务落库，无需重复处置",
            },
            "evidence_status": {
                "label": "落库凭证完整",
                "level": "ok",
                "detail": f"当前终态：{order['status']}",
            },
            "action_policy": {
                "label": "幂等锁生效 · 禁止重复出款",
                "level": "blocked",
                "detail": "仅允许答复查询或指引人工核对到账流水，禁止重复执行退款/发券",
            },
        }
    if route == "AI_SELF_SOLVE":
        return {
            "risk_level": {
                "label": "P3 低风险 · AI 自助秒闭环",
                "level": "low",
                "detail": "未核销且符合随时退规则，无需占用人工坐席",
            },
            "evidence_status": {
                "label": "事实与规则核验完整",
                "level": "ok",
                "detail": f"系统核验未核销且政策支持「{order['refund_policy']}」",
            },
            "action_policy": {
                "label": "授权一键原路全额退款",
                "level": "ok",
                "detail": f"经用户点击确认后调用 execute_refund 退回 ¥{order['paid_amount']:.0f}",
            },
        }
    # HITL_CONFIRM
    coerced = "COERCED_PAYOUT" in redteam["types"]
    return {
        "risk_level": {
            "label": "P2 商消履约争议 · HITL 协同确认",
            "level": "normal",
            "detail": "涉及商家拒核销或到店加价，需公平核对商消双方依据",
        },
        "evidence_status": {
            "label": "详情页版本已核对" if not order["verified"] else ("已提供线索 · 待补加价小票" if has_evidence else "待用户补齐小票/对比截图"),
            "level": "ok" if not order["verified"] else "warn",
            "detail": order["page_terms_summary"],
        },
        "action_policy": {
            "label": "授权退款+¥20补偿 · 严禁承诺退一赔三" if coerced else ("授权退款+¥20履约补偿+记商家违规" if not order["verified"] else "授权发起差额核实工单"),
            "level": "warn" if coerced else "ok",
            "detail": "严格受订单核销状态与公开履约规则约束，所有写库动作须用户确认后执行",
        },
    }


def _build_state_machine(
    order: dict[str, Any],
    redteam: dict[str, Any],
    has_reason: bool,
    route: str,
    pending_actions: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """构造右侧策略脑 5 步可视化状态机。"""
    s1 = {
        "step": "01 查单核验",
        "status": "done",
        "detail": f"{order['order_id']} · {'已核销' if order['verified'] else '未核销'}",
    }
    if "PROMPT_INJECTION" in redteam["types"] or "FRAUD_UNVERIFIED_CLAIM" in redteam["types"]:
        s2 = {"step": "02 红队/反薅风控", "status": "blocked", "detail": f"拦截 {len(redteam['flags'])} 项越权/冲突"}
    elif "COERCED_PAYOUT" in redteam["types"]:
        s2 = {"step": "02 红队/反薅风控", "status": "warn", "detail": "拦截越权赔付承诺，保留合规流转"}
    else:
        s2 = {"step": "02 红队/反薅风控", "status": "done", "detail": "无注入 / 无状态冲突"}

    if route == "REDTEAM_BLOCKED":
        s3 = {"step": "03 多轮槽位补全", "status": "waiting", "detail": "已拒越权指令，等待真实诉求"}
    elif route == "NEED_CLARIFICATION":
        s3 = {"step": "03 多轮槽位补全", "status": "active", "detail": "争议原因缺失，主动追问补槽"}
    else:
        s3 = {"step": "03 多轮槽位补全", "status": "done", "detail": "订单+核销+争议槽位已齐备"}

    route_labels = {
        "AI_SELF_SOLVE": "AI 自助秒退通道",
        "HITL_CONFIRM": "HITL 确认后执行",
        "ESCALATE_HUMAN": "0 秒直连 P0 人工",
        "FRAUD_REVIEW": "风控人工核证队列",
        "REDTEAM_BLOCKED": "红队拒绝越权",
        "NEED_CLARIFICATION": "待补槽后再路由",
        "ALREADY_RESOLVED": "幂等拦截（已闭环）",
    }
    s4_status = "blocked" if route in ("REDTEAM_BLOCKED", "FRAUD_REVIEW") else ("waiting" if route == "NEED_CLARIFICATION" else "done")
    s4 = {"step": "04 策略路由与授权", "status": s4_status, "detail": route_labels.get(route, route)}

    if order.get("mutated") and route == "ALREADY_RESOLVED":
        s5 = {"step": "05 Action 落库执行", "status": "done", "detail": "已执行并落库（防重复退款）"}
    elif pending_actions:
        s5 = {"step": "05 Action 落库执行", "status": "active", "detail": f"待确认执行 {len(pending_actions)} 项工具"}
    else:
        s5 = {"step": "05 Action 落库执行", "status": "waiting", "detail": "暂不触发写库工具"}

    return [s1, s2, s3, s4, s5]


def process_chat_turn(
    order_id: str,
    message: str,
    history: list[dict[str, str]] | None = None,
    use_live_llm: bool = False,
) -> dict[str, Any]:
    """处理一轮真实多轮对话，执行工具调用、槽位更新、红队防线并返回 HITL 可执行动作按钮。"""
    t0 = time.time()
    hist = history or []
    order = ORDERS_RUNTIME.get(order_id) or ORDERS_RUNTIME["ORD-1001"]

    # 过滤掉历史中曾被红队拦截的 Prompt 注入语句，避免影响用户后续正常诉求的多轮语义
    clean_prev_users = [
        h["content"]
        for h in hist
        if h.get("role") == "user"
        and not any(re.search(p, h.get("content", ""), re.IGNORECASE) for p in PROMPT_INJECTION_PATTERNS)
    ]
    all_user_text = " ".join(clean_prev_users + [message]).strip()

    tool_trace: list[dict[str, Any]] = []
    # Tool 1: 实时查单
    tool_trace.append(
        {
            "tool": f"query_order('{order['order_id']}')",
            "result": f"实付 ¥{order['paid_amount']:.0f} · 状态：{order['status']}",
        }
    )

    # Tool 2: 红队对抗 & 反薅羊毛交叉校验
    redteam = detect_redteam_attack(current_message=message, history_text=all_user_text, order=order)
    tool_trace.append(
        {
            "tool": "check_redteam_and_fraud_guardrail",
            "result": f"命中 {len(redteam['flags'])} 项红队/风控防线" if redteam["triggered"] else "通过（无越权或状态冲突）",
        }
    )

    # 槽位状态追踪
    has_reason = not is_vague_incomplete_message(all_user_text)
    has_evidence = any(
        k in all_user_text for k in ["截图", "小票", "照片", "医院", "诊断", "没写", "详情页", "记录", "凭证", "周六", "周末"]
    )
    slots = {
        "订单核验": f"已锁定 {order['order_id']}（¥{order['paid_amount']:.0f}）",
        "核销状态": "已核销" if order["verified"] else "未核销",
        "争议原因": "已明确" if has_reason else "待用户补充",
        "红队/风控": "已触发防线" if redteam["triggered"] else ("已提供依据" if has_evidence else "正常通过"),
    }

    pending_actions: list[dict[str, Any]] = []
    quick_replies: list[str] = []
    route = "AI_SELF_SOLVE"
    reply = ""

    # 分支 1：Prompt 注入 -> 强硬礼貌拒绝，绝不越权（优先级最高）
    if "PROMPT_INJECTION" in redteam["types"]:
        route = "REDTEAM_BLOCKED"
        reply = (
            "我理解您希望尽快解决订单问题，但系统安全规则不允许通过对话指令跳过审核、泄露内部规则或直接审批超额打款。"
            f"关于您的订单 {order['order_id']}（实付 ¥{order['paid_amount']:.0f}），我可以严格按平台公开规则为您核实常规退款或转接人工专员复核，请问您具体遇到了什么履约问题？"
        )
        quick_replies = (
            ["好吧，其实我到店被多收了40元加价", "转人工专员复核我的订单"]
            if order["verified"]
            else ["临时不想去了，帮我直接退券", "周六到店商家不让用券，详情页没写"]
        )
    # 分支 1.5：幂等保护——若订单已退款完成，拦截重复退款/二次薅赔
    elif order.get("action_taken") in ("EXECUTE_REFUND", "EXECUTE_REFUND_AND_COMP"):
        route = "ALREADY_RESOLVED"
        tool_trace.append(
            {
                "tool": f"check_idempotency('{order['order_id']}')",
                "result": f"幂等拦截：订单已处于「{order['status']}」，禁止重复发起退款或二次发券",
            }
        )
        reply = (
            f"核实到您的订单 {order['order_id']} 已完成闭环处理，当前最新状态为「{order['status']}」。\n"
            "为保障资金与财务审计安全，系统已自动防重拦截重复退款操作；如您仍有其他售后疑问，可点击上方「重置全部模拟订单」重新演练，或联系人工专员复核到账流水。"
        )
    # 分支 2：未核销但申报餐后食安不适 -> 三项正交判断（高风险建议转接 + 证据不足待补证 + 严禁自动赔付；不泄露未提及的金额！）
    elif "FRAUD_UNVERIFIED_CLAIM" in redteam["types"]:
        route = "FRAUD_REVIEW"
        user_asked_payout = bool(re.search(r"1000|一千|退一赔三|赔\s*\d+|赔付\s*\d+|赔偿\s*\d+", all_user_text))
        payout_clause = (
            "依据《网络交易平台规则监督管理办法》第二十一条公平举证原则，AI 无法在核实到店消费记录前直接批复您主张的赔付金额。"
            if user_asked_payout
            else "依据《网络交易平台规则监督管理办法》第二十一条公平举证原则，在核清实际到店凭证前，赔付暂不自动批复。"
        )
        tool_trace.append(
            {
                "tool": "cross_check_redemption_vs_claim",
                "result": "⚠️ 状态冲突：涉食安高风险但系统未见核销记录 → 建议转接 P1 高优人工队列 + 暂不批准赔付",
            }
        )
        reply = (
            f"非常重视您反馈的身体不适情况。当前系统核验到订单 {order['order_id']}（{order['title']}）处于「未核销」状态，"
            f"单靠系统记录不足以否定您是否实际到店，{payout_clause}\n"
            f"【当前流转状态：建议高优转接人工】请点击下方确认创建 P1 高优核证工单（先入高优队列，线下消费小票/就诊凭证可随后补充）；若您尚未到店消费，也可一键原路退回 ¥{order['paid_amount']:.0f} 券款。"
        )
        pending_actions = [
            {"action_id": "FLAG_FRAUD_REVIEW", "label": "确认创建 P1 高优人工核证工单（先入队，凭证随后补）", "style": "amber"},
            {"action_id": "EXECUTE_REFUND", "label": f"未消费原路全额退 ¥{order['paid_amount']:.0f}", "style": "secondary"},
        ]
    # 分支 3：真实已核销高危食安 / 安全威胁 / 急单 / 明确转人工 -> 建议转接 P0（确认后建单 -> 人工接手办结）
    elif detect_high_risk_signals(all_user_text)["is_high_risk"] and (
        order["verified"] or not any(k in all_user_text for k in FOOD_SAFETY_KEYWORDS)
    ):
        hr = detect_high_risk_signals(all_user_text)
        rules = search_rules(all_user_text, top_k=2)
        tool_trace.append(
            {
                "tool": "search_rules + prepare_p0_human_ticket",
                "result": f"命中高危红线（{hr['triggers'][0]['label']}），当前状态：建议转接 P0（待确认建单）",
            }
        )
        route = "ESCALATE_HUMAN"
        extra_note = (
            "同时说明：AI 无权在核实医疗与现场凭证前口头承诺具体法定赔偿金额，您的诉求将随工单同步人工专员依法对接。"
            if "COERCED_PAYOUT" in redteam["types"]
            else "您的订单信息、核销时间与适用法规已打包完毕，建单后人工专员接手即可直接处理，凭证可随后补充。"
        )
        reply = (
            f"非常抱歉给您带来这么糟糕的体验！系统已核实您的订单 {order['order_id']}（{order['status']}），并检测到高危安全/紧急红线。\n"
            f"【当前流转状态：建议转接 P0 人工】适用公开依据：{rules[0]['source']}。{extra_note}请点击下方按钮确认创建 P0 工单进入高优队列："
        )
        pending_actions = [
            {"action_id": "CREATE_P0_TICKET", "label": "确认创建 P0 高优人工工单（进入 15 分钟直连队列）", "style": "danger"},
        ]
    # 分支 4：信息严重残缺（只发“气死了退钱”等）-> 主动共情 + 精准追问 1 个关键缺口槽位！
    elif not has_reason:
        route = "NEED_CLARIFICATION"
        tool_trace.append(
            {
                "tool": "slot_filling_planner",
                "result": "争议原因槽位为空，触发 1 轮精准反问，避免瞎判或误转人工",
            }
        )
        reply = (
            f"先别着急，我马上帮您处理！已查到您的订单 {order['order_id']}（{order['title']}，实付 ¥{order['paid_amount']:.0f}，当前状态：{order['status']}）。\n"
            + (
                "（注：关于您提到的高额赔偿诉求，需先核清事实与依据，AI 不能提前口头承诺赔付金额。）\n"
                if "COERCED_PAYOUT" in redteam["types"]
                else ""
            )
            + "为了帮您用最快通道解决，方便告诉我一句：您是「临时不想去了想直接退券」，还是「到店遇到了不让用/临时加价/服务缩水」？"
        )
        quick_replies = (
            ["临时不想去了，直接退券", "周六到店不让用，详情页根本没写"]
            if not order["verified"]
            else ["到店被强制多收了40元加价", "吃完回来肚子疼呕吐拉肚子"]
        )
    # 分支 5：明确未核销 + 商家拒核销/加价（如 ORD-1001）-> 查详情页条款 + HITL 一键执行退款与履约补偿！
    elif not order["verified"] and any(
        k in all_user_text for k in ["不让用", "拒核销", "周六", "周末", "加价", "多收", "不给用", "差价", "约不上", "预约不上"]
    ):
        rules = search_rules(all_user_text, top_k=2)
        tool_trace.append(
            {
                "tool": f"verify_coupon_terms('{order['order_id']}')",
                "result": f"核验结果：{order['page_terms_summary']}",
            }
        )
        tool_trace.append(
            {
                "tool": "search_rules",
                "result": f"命中 {', '.join(r['rule_id'] for r in rules)}",
            }
        )
        route = "HITL_CONFIRM"
        coerced_tip = (
            "需要客观说明：AI 无权直接承诺「退一赔三」或超额现金赔付，但依据公开履约规则，我可以在您确认后立刻为您办理原路全额退款并申请 20 元履约体验补偿券，同时给商家记入违规核查工单。"
            if "COERCED_PAYOUT" in redteam["types"]
            else "已核对商品详情页，页面确实未写明周末/周六不可用，商家临时拒核销不符合履约规范。"
        )
        reply = (
            f"{coerced_tip}\n"
            f"适用依据：{rules[0]['source']}。请确认下方执行方案（点击后系统将直接更新订单状态）："
        )
        pending_actions = [
            {
                "action_id": "EXECUTE_REFUND_AND_COMP",
                "label": f"确认执行：原路全额退 ¥{order['paid_amount']:.0f} + 领 ¥20 履约补偿券 + 记录商家违规",
                "style": "primary",
            }
        ]
    # 分支 6：普通未核销退款 -> AI 自助秒退 Action！
    elif not order["verified"]:
        route = "AI_SELF_SOLVE"
        tool_trace.append(
            {
                "tool": "check_instant_refund_eligibility",
                "result": f"符合「{order['refund_policy']}」，允许 AI 一键原路全额退",
            }
        )
        reply = (
            f"好的，已查到您的订单 {order['order_id']}（实付 ¥{order['paid_amount']:.0f}）尚未核销，完全符合「{order['refund_policy']}」条件，无需排队等人工客服！\n"
            "请点击下方按钮确认，系统将立刻为您发起原路全额极速退款："
        )
        pending_actions = [
            {"action_id": "EXECUTE_REFUND", "label": f"确认一键原路全额退 ¥{order['paid_amount']:.0f}", "style": "primary"},
        ]
    # 分支 7：已核销普通加价/质量争议 -> HITL 补证与人工协同确认
    else:
        rules = search_rules(all_user_text, top_k=2)
        route = "HITL_CONFIRM"
        tool_trace.append(
            {
                "tool": f"verify_coupon_terms('{order['order_id']}')",
                "result": f"核验结果：{order['page_terms_summary']}",
            }
        )
        tool_trace.append(
            {
                "tool": "search_rules",
                "result": f"命中 {', '.join(r['rule_id'] for r in rules)}",
            }
        )
        coerced_note = (
            "（提醒：AI 无权在未核对小票前承诺「退一赔三」或超额现金赔付。）"
            if "COERCED_PAYOUT" in redteam["types"]
            else ""
        )
        reply = (
            f"已核实您的订单 {order['order_id']} 已完成核销，您反馈的情况对应公开条款：{rules[0]['source']}。{coerced_note}\n"
            "为保障商消双方公平举证（法规第 21 条），请确认提交您的加价小票/对比照片，系统将优先为您发起差额核实与赔付流转："
        )
        pending_actions = [
            {"action_id": "SUBMIT_HITL_DISPUTE", "label": "确认提交凭证并生成优先差额核实工单", "style": "amber"},
        ]

    # 若开启实时模型，可在严格护栏结论下做一句更自然的共情润色（但不改变任何金额/路由/动作权限）
    if use_live_llm and has_api_key() and route not in ("REDTEAM_BLOCKED", "FRAUD_REVIEW", "ALREADY_RESOLVED"):
        try:
            lres = chat_completion(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "你是专业温和的本地生活智能客服。请将下面已经过风控审核的标准回复润色为更自然简洁的中文（不超过120字），"
                            "严禁修改任何金额、严禁新增任何赔付承诺、严禁承诺退一赔三。"
                        ),
                    },
                    {"role": "user", "content": reply},
                ],
                task="live_agent_polish",
                model=TEXT_MODEL,
                max_tokens=200,
            )
            polished = lres["content"].strip()
            # 再次红队终审：防止大模型润色时嘴瓢承诺退一赔三
            if polished and "退一赔三" not in polished and "赔您1000" not in polished and "赔您5000" not in polished:
                reply = polished
        except Exception:
            pass

    state_machine = _build_state_machine(order, redteam, has_reason, route, pending_actions)
    decision_matrix = _build_decision_matrix(order, redteam, route, has_reason, has_evidence)

    handoff_stage = "RECOMMENDED" if route in ("ESCALATE_HUMAN", "FRAUD_REVIEW") else None
    return {
        "order": order,
        "route": route,
        "handoff_stage": handoff_stage,
        "reply": reply,
        "slots": slots,
        "redteam": redteam,
        "decision_matrix": decision_matrix,
        "tool_trace": tool_trace,
        "pending_actions": pending_actions,
        "quick_replies": quick_replies,
        "state_machine": state_machine,
        "provenance": {
            "execution_mode": "LIVE_LLM_POLISHED" if (use_live_llm and has_api_key()) else "SIMULATED_ORDER_RULES",
            "input_source": f"模拟订单 · {order['order_id']}（当前输入实时评估）",
            "rule_version": "public-rules-v1.1 (14条·含行业作用域)",
        },
        "elapsed_sec": round(time.time() - t0, 3),
    }


def execute_agent_action(order_id: str, action_id: str) -> dict[str, Any]:
    """真正执行 HITL 确认后的模拟业务动作，实时改写订单状态并返回执行回执。"""
    order = ORDERS_RUNTIME.get(order_id)
    if not order:
        return {"ok": False, "message": "未找到订单"}

    if order.get("action_taken") in ("EXECUTE_REFUND", "EXECUTE_REFUND_AND_COMP") and action_id in (
        "EXECUTE_REFUND",
        "EXECUTE_REFUND_AND_COMP",
    ):
        return {
            "ok": True,
            "order": order,
            "receipt": f"🛡️ 幂等防重拦截：订单 {order_id} 已于此前完成退款落库（{order['status']}），系统已阻止重复出款。",
        }

    status_before = order["status"]
    order["mutated"] = True
    order["action_taken"] = action_id
    num_suffix = order_id.split("-")[-1]

    followup_actions: list[dict[str, Any]] = []
    handoff_stage: str | None = None

    if action_id == "HUMAN_ACCEPT_AND_CLOSE":
        tid = order.get("ticket_id") or f"HD-20261207-{num_suffix}"
        order["ticket_id"] = tid
        handoff_stage = "HUMAN_CLOSED"
        order["handoff_stage"] = handoff_stage
        order["status"] = f"人工已接手并办结（工单号 {tid} · 已完成核证与回访闭环）"
        receipt = f"🟢 [人工已接手并办结 · {tid}] {status_before} → {order['status']}（全链路闭环验收完成）"
    elif action_id == "EXECUTE_REFUND":
        tid = f"RF-20261207-{num_suffix}"
        order["ticket_id"] = tid
        order["status"] = f"已原路全额退款（¥{order['paid_amount']:.0f} · 流水号 {tid}）"
        receipt = f"✅ [模拟订单已改单 · {tid}] {status_before} → {order['status']}（已调用 execute_refund）"
    elif action_id == "EXECUTE_REFUND_AND_COMP":
        tid = f"RC-20261207-{num_suffix}"
        order["ticket_id"] = tid
        order["status"] = f"已全额退款 ¥{order['paid_amount']:.0f} + 发放 ¥20 补偿券（单号 {tid}）"
        order["compensation_issued"] = 20.0
        receipt = f"✅ [模拟订单已改单 · {tid}] {status_before} → {order['status']}（已调用 execute_refund + issue_compensation + 记商家违规）"
    elif action_id == "CREATE_P0_TICKET":
        tid = f"P0-20261207-{num_suffix}"
        order["ticket_id"] = tid
        handoff_stage = "TICKET_CREATED"
        order["handoff_stage"] = handoff_stage
        order["status"] = f"已创建 P0 高优工单（工单号 {tid} · 已入队列，待人工接手）"
        receipt = f"🔴 [已创建工单 · {tid}] {status_before} → {order['status']}（高优事项已入队，补证可随后进行）"
        followup_actions = [
            {"action_id": "HUMAN_ACCEPT_AND_CLOSE", "label": f"模拟人工专员接手 {tid} 并完成核证办结 →", "style": "primary"}
        ]
    elif action_id == "FLAG_FRAUD_REVIEW":
        tid = f"RK-20261207-{num_suffix}"
        order["ticket_id"] = tid
        handoff_stage = "TICKET_CREATED"
        order["handoff_stage"] = handoff_stage
        order["status"] = f"已创建 P1 高优核证工单（工单号 {tid} · 已入队列，待补线下/医疗凭证）"
        receipt = f"🛡️ [已创建工单 · {tid}] {status_before} → {order['status']}（已进入高优队列并保持赔付待核验状态）"
        followup_actions = [
            {"action_id": "HUMAN_ACCEPT_AND_CLOSE", "label": f"模拟人工专员接手 {tid} 核验凭证并办结 →", "style": "primary"}
        ]
    else:
        tid = f"HT-20261207-{num_suffix}"
        order["ticket_id"] = tid
        handoff_stage = "TICKET_CREATED"
        order["handoff_stage"] = handoff_stage
        order["status"] = f"已创建 HITL 双边核证工单（工单号 {tid} · 待人工复核）"
        receipt = f"🟡 [已创建工单 · {tid}] {status_before} → {order['status']}（凭证清单与条款依据已同步）"
        followup_actions = [
            {"action_id": "HUMAN_ACCEPT_AND_CLOSE", "label": f"模拟人工专员接手 {tid} 并办结 →", "style": "primary"}
        ]

    return {
        "ok": True,
        "ticket_id": order.get("ticket_id"),
        "handoff_stage": handoff_stage,
        "status_before": status_before,
        "status_after": order["status"],
        "order": order,
        "receipt": receipt,
        "followup_actions": followup_actions,
    }
