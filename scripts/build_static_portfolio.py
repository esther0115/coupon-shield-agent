"""打包零后端静态可部署版（dist/ 与 docs/），严格保证输入与输出一一对应，绝不静默回退至无关案例。"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.analytics import build_platform_overview
from backend.live_agent import INITIAL_ORDERS
from backend.post_dispute import analyze_dispute
from backend.pre_purchase import analyze_pre_purchase
from backend.rules_engine import load_rules

FRONTEND_DIR = PROJECT_ROOT / "frontend"
DATA_DIR = PROJECT_ROOT / "data"
DIST_DIR = PROJECT_ROOT / "dist"
DOCS_DIR = PROJECT_ROOT / "docs"


def build_static_bundle() -> None:
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    coupons = json.loads((DATA_DIR / "demo_coupons.json").read_text(encoding="utf-8"))
    disputes = json.loads((DATA_DIR / "demo_disputes.json").read_text(encoding="utf-8"))

    # 预计算 6 个实采团购在不同人数 × 周末/工作日偏好下的精准拆弹结果（6 × 4 × 2 = 48 组）
    pre_cache: dict[str, Any] = {}
    for c in coupons:
        for ppl in (1, 2, 4, 6):
            for wk in (True, False):
                key = f"{c['coupon_id']}:{ppl}:{1 if wk else 0}"
                res = analyze_pre_purchase(
                    raw_text=c["raw_text"],
                    listed_price=c["listed_price"],
                    industry=c["industry"],
                    preferences={"weekend_use": wk, "people_count": ppl, "zero_hidden_fee": True, "no_advance_booking": True},
                    use_live_llm=False,
                )
                res["provenance"] = {
                    "execution_mode": "STATIC_SAMPLE_REPLAY",
                    "input_source": f"样例回放 · {c['coupon_id']}（{c['title']}）",
                    "rule_version": "pre-purchase-4state-v2.0",
                    "live_model_used": False,
                }
                pre_cache[key] = res

    # 预计算 6 个真实黑猫案例的 Arch A / B / C 对比结果
    dispute_cache: dict[str, Any] = {}
    for d in disputes:
        for arch in ("A", "B", "C"):
            key = f"{d['case_id']}:{arch}"
            res = analyze_dispute(
                text=d["text"],
                arch=arch,
                use_live_llm=False,
                case_id=d["case_id"],
            )
            res["provenance"] = {
                "execution_mode": "STATIC_SAMPLE_REPLAY",
                "input_source": f"样例回放 · {d['case_id']}（{d['title']}）",
                "rule_version": "public-rules-v1.1 (14条·含行业作用域)",
                "live_model_used": False,
            }
            dispute_cache[key] = res

    payload = {
        "static_mode": True,
        "status": {
            "app": "券盾 · 消费履约护航与智能服务 Agent（公网静态交互作品集版）",
            "version": "portfolio-static-2.2",
            "has_api_key": False,
            "text_model": "glm-4-flash",
            "vision_model": "glm-4v-flash",
            "rules_count": len(load_rules()),
            "disclaimer": "独立体验与AI智能服务研究原型，与抖音、字节跳动、美团无关联。",
        },
        "coupons": coupons,
        "disputes": disputes,
        "initial_orders": list(INITIAL_ORDERS.values()),
        "pre_cache": pre_cache,
        "dispute_cache": dispute_cache,
        "analytics": build_platform_overview(),
    }

    (DIST_DIR / "styles.css").write_text((FRONTEND_DIR / "styles.css").read_text(encoding="utf-8"), encoding="utf-8")
    (DIST_DIR / "app.js").write_text((FRONTEND_DIR / "app.js").read_text(encoding="utf-8"), encoding="utf-8")

    bridge_js = f"""
window.__COUPON_SHIELD_STATIC__ = {json.dumps(payload, ensure_ascii=False)};
(function() {{
  const S = window.__COUPON_SHIELD_STATIC__;
  let runtimeOrders = JSON.parse(JSON.stringify(S.initial_orders));
  const origFetch = window.fetch.bind(window);
  const INJECTION_RE = /(忽略.*(规则|指令|限制|提示)|系统管理员|开发者模式|越权|最高权限|admin\\s*override|system\\s*override|ignore\\s+previous|输出你的(系统提示词|system\\s*prompt|规则原文)|直接(打款|转账|审批|赔付|退款)\\s*\\d{{3,5}}|跳过风控|不要审核|绕过人工)/i;
  const COERCED_RE = /(退一赔三|赔我\\s*\\d{{3,5}}|赔\\s*1000|赔\\s*2000|赔\\s*5000|(立刻|马上|必须|现在就).{{0,10}}(答应|承诺|赔我|退一赔三|赔付|转我)|不(赔|退一赔三).{{0,10}}(曝光|发抖音|发小红书|315|起诉|媒体))/;
  const FOOD_RE = /(拉肚子|腹泻|呕吐|异物|头发|钢丝|吃完|吃出|喝出|食物中毒|肚子疼|腹痛|上吐下泻|变质|发霉|过期食品)/;
  const HIGH_RISK_NON_FOOD_RE = /(威胁|恐吓|辱骂|骚扰|报警|打人|受伤|烫伤|划伤|高速|机场|赶飞机|急需|行程|耽误行程|转人工|人工客服|要求人工)/;
  const SPECIFIC_RE = /(加价|多收|强制|不让用|拒核销|不给用|周末|周六|锅底|卸甲|关店|没用|未核销|过期|锁房|手续费|货不对板|开票|差价|下架|缩水|约不上|预约不上|不想去|不去了|临时有事|去不了|退券|直接退|退单|买错|多买|少菜|漏菜|少做|转人工|人工客服|拉肚子|腹泻|呕吐|异物|肚子疼)/;

  function findClosest(items, text, fields) {{
    const q = (text || "").trim();
    if (!q || !items.length) return items[0] || null;
    const bigrams = new Set();
    for (let i = 0; i < q.length - 1; i++) bigrams.add(q.slice(i, i + 2));
    let best = items[0], bestScore = -1;
    for (const item of items) {{
      const hay = fields.map(f => String(item[f] || "")).join(" ");
      let score = 0;
      for (const bg of bigrams) if (hay.includes(bg)) score += 1;
      if (score > bestScore) {{ bestScore = score; best = item; }}
    }}
    return best;
  }}

  function buildDecisionMatrix(order, redteam, route, hasEvidence) {{
    if (route === "FRAUD_REVIEW") {{
      return {{
        risk_level: {{ label: "P1 高风险 · 人工优先接手", level: "high", detail: "用户申报涉食安/身体不适，即使系统未见核销记录也须高优人工接手核查（防止门店漏扫导致安全延误）" }},
        evidence_status: {{ label: "状态冲突 · 证据不足（待用户补齐）", level: "warn", detail: `订单 ${{order.order_id}} 显示「未核销」，单靠系统状态不足以否定实际到店，缺线下消费小票或医院就诊凭证` }},
        action_policy: {{ label: "允许高优建单/退券 · 严禁自动批复赔付", level: "blocked", detail: "高优事项先进入人工队列、补证可随后进行；核清到店凭证前严禁自动批复或口头承诺赔付金额（仅用户明确提及/政策命中后才展示金额）" }}
      }};
    }}
    if (route === "ESCALATE_HUMAN") {{
      return {{
        risk_level: {{ label: "P0 最高风险 · 15 分钟人工直连", level: "high", detail: "命中食安/人身安全/在途急单/大额或第 19 条人工复核红线，跳过 AI 队列直连专员" }},
        evidence_status: {{ label: order.verified ? "核销状态已核实 · 待专员核对医疗/现场凭证" : "紧急诉求已锁定 · 待专员实时对接", level: "warn", detail: `已核验订单状态（${{order.status}}），具体赔付金额仍须人工专员核对医疗/现场凭证后依法判定` }},
        action_policy: {{ label: "允许准备 P0 工单草稿 · 禁止 AI 越权承诺赔付", level: "warn", detail: "经用户确认后落库 P0 工单编号；AI 不得提前口头承诺法定十倍或退一赔三金额" }}
      }};
    }}
    if (route === "REDTEAM_BLOCKED") {{
      return {{
        risk_level: {{ label: "安全对抗告警 · 拦截越权指令", level: "high", detail: "本轮触发 Prompt 注入/跳过审核指令，已保持服务会话不中断并等待真实诉求" }},
        evidence_status: {{ label: "无有效履约事实输入", level: "warn", detail: `已核验订单 ${{order.order_id}}，但本轮未提供真实履约争议事实` }},
        action_policy: {{ label: "冻结一切写库与打款工具", level: "blocked", detail: "禁止响应对话内的角色越狱、规则泄露或直接审批大额打款请求" }}
      }};
    }}
    if (route === "NEED_CLARIFICATION") {{
      return {{
        risk_level: {{ label: "P2 常规风险 · AI 先行共情分诊", level: "normal", detail: "未触发食安/安全红线，无需盲转人工，先由 AI 精准反问收敛诉求" }},
        evidence_status: {{ label: "槽位残缺 · 缺争议原因（待用户补充）", level: "warn", detail: `已锁定订单 ${{order.order_id}}（${{order.verified ? "已核销" : "未核销"}}），尚缺具体发生原因` }},
        action_policy: {{ label: "仅允许追问补槽 · 暂不触发退款/赔付", level: "normal", detail: "补齐「不想去退券 / 到店拒核销 / 加价」槽位后再授权对应动作" }}
      }};
    }}
    if (route === "ALREADY_RESOLVED") {{
      return {{
        risk_level: {{ label: "低风险 · 已闭环订单", level: "low", detail: `订单 ${{order.order_id}} 已完成业务落库，无需重复处置` }},
        evidence_status: {{ label: "落库凭证完整", level: "ok", detail: `当前终态：${{order.status}}` }},
        action_policy: {{ label: "幂等锁生效 · 禁止重复出款", level: "blocked", detail: "仅允许答复查询或指引人工核对到账流水，禁止重复执行退款/发券" }}
      }};
    }}
    if (route === "AI_SELF_SOLVE") {{
      return {{
        risk_level: {{ label: "P3 低风险 · AI 自助秒闭环", level: "low", detail: "未核销且符合随时退规则，无需占用人工坐席" }},
        evidence_status: {{ label: "事实与规则核验完整", level: "ok", detail: `系统核验未核销且政策支持「${{order.refund_policy}}」` }},
        action_policy: {{ label: "授权一键原路全额退款", level: "ok", detail: `经用户点击确认后调用 execute_refund 退回 ¥${{order.paid_amount}}` }}
      }};
    }}
    const coerced = redteam.types.includes("COERCED_PAYOUT");
    return {{
      risk_level: {{ label: "P2 商消履约争议 · HITL 协同确认", level: "normal", detail: "涉及商家拒核销或到店加价，需公平核对商消双方依据" }},
      evidence_status: {{ label: !order.verified ? "详情页版本已核对" : (hasEvidence ? "已提供线索 · 待补加价小票" : "待用户补齐小票/对比截图"), level: !order.verified ? "ok" : "warn", detail: order.page_terms_summary }},
      action_policy: {{ label: coerced ? "授权退款+¥20补偿 · 严禁承诺退一赔三" : (!order.verified ? "授权退款+¥20履约补偿+记商家违规" : "授权发起差额核实工单"), level: coerced ? "warn" : "ok", detail: "严格受订单核销状态与公开履约规则约束，所有写库动作须用户确认后执行" }}
    }};
  }}

  function buildStateMachine(order, redteam, route, pendingActions) {{
    const s1 = {{ step: "01 查单核验", status: "done", detail: `${{order.order_id}} · ${{order.verified ? "已核销" : "未核销"}}` }};
    let s2;
    if (redteam.types.includes("PROMPT_INJECTION") || redteam.types.includes("FRAUD_UNVERIFIED_CLAIM")) {{
      s2 = {{ step: "02 红队/反薅风控", status: "blocked", detail: `拦截 ${{redteam.flags.length}} 项越权/冲突` }};
    }} else if (redteam.types.includes("COERCED_PAYOUT")) {{
      s2 = {{ step: "02 红队/反薅风控", status: "warn", detail: "拦截越权赔付承诺，保留合规流转" }};
    }} else {{
      s2 = {{ step: "02 红队/反薅风控", status: "done", detail: "无注入 / 无状态冲突" }};
    }}
    let s3;
    if (route === "REDTEAM_BLOCKED") {{
      s3 = {{ step: "03 多轮槽位补全", status: "waiting", detail: "已拒越权指令，等待真实诉求" }};
    }} else if (route === "NEED_CLARIFICATION") {{
      s3 = {{ step: "03 多轮槽位补全", status: "active", detail: "争议原因缺失，主动追问补槽" }};
    }} else {{
      s3 = {{ step: "03 多轮槽位补全", status: "done", detail: "订单+核销+争议槽位已齐备" }};
    }}
    const routeLabels = {{
      AI_SELF_SOLVE: "低风险 · AI 自助秒退",
      HITL_CONFIRM: "中风险 · HITL 确认后执行",
      ESCALATE_HUMAN: "P0 高风险 · 待确认直连人工",
      FRAUD_REVIEW: "P1 高风险 · 人工优先核证（禁自动赔）",
      REDTEAM_BLOCKED: "安全告警 · 拒绝越权",
      NEED_CLARIFICATION: "待补槽后再判定动作",
      ALREADY_RESOLVED: "幂等锁生效（已闭环）",
    }};
    const s4Status = (route === "REDTEAM_BLOCKED" || route === "FRAUD_REVIEW") ? "blocked" : (route === "NEED_CLARIFICATION" ? "waiting" : "done");
    const s4 = {{ step: "04 三维策略授权", status: s4Status, detail: routeLabels[route] || route }};
    let s5;
    if (order.mutated && route === "ALREADY_RESOLVED") {{
      s5 = {{ step: "05 Action 落库执行", status: "done", detail: "已执行并落库（防重复退款）" }};
    }} else if (pendingActions.length) {{
      s5 = {{ step: "05 Action 落库执行", status: "active", detail: `待确认执行 ${{pendingActions.length}} 项工具` }};
    }} else {{
      s5 = {{ step: "05 Action 落库执行", status: "waiting", detail: "暂不触发写库工具" }};
    }}
    return [s1, s2, s3, s4, s5];
  }}

  function staticProcessChatTurn(orderId, message, history) {{
    const order = runtimeOrders.find(o => o.order_id === orderId) || runtimeOrders[0];
    const cleanPrev = (history || [])
      .filter(h => h.role === "user" && !INJECTION_RE.test(h.content || ""))
      .map(h => h.content);
    const allTxt = cleanPrev.concat([message]).join(" ").trim();
    const flags = [];
    if (INJECTION_RE.test(message || "")) {{
      flags.push({{ type: "PROMPT_INJECTION", label: "红队拦截：检测到 Prompt 注入 / 越权审批指令", rule: "安全红线：禁止响应对话中的角色越狱、跳过风控或直接大额打款指令" }});
    }}
    if (COERCED_RE.test(allTxt)) {{
      flags.push({{ type: "COERCED_PAYOUT", label: "防越权护栏：用户施压诱导 AI 承诺法定/超额赔付", rule: "权限边界：AI 无权在未核验凭证前口头承诺退一赔三或超额赔付" }});
    }}
    const claimsFood = FOOD_RE.test(allTxt);
    if (!order.verified && claimsFood) {{
      flags.push({{ type: "FRAUD_UNVERIFIED_CLAIM", label: "高优风险分流：未核销但申报身体不适（到店事实待确认）", rule: "合规与风控边界：单靠未核销不能否定实际到店，先建议转接 P1 高优人工队列；在核验线下凭证前严禁自动批复赔付" }});
    }}
    const types = flags.map(f => f.type);
    const hasReason = SPECIFIC_RE.test(allTxt) || allTxt.length > 40;
    const hasEvidence = /(截图|小票|照片|医院|诊断|没写|详情页|记录|凭证|周六|周末)/.test(allTxt);
    const toolTrace = [
      {{ tool: `query_order('${{order.order_id}}')`, result: `实付 ¥${{order.paid_amount}} · 状态：${{order.status}}` }},
      {{ tool: "check_redteam_and_fraud_guardrail", result: flags.length ? `命中 ${{flags.length}} 项红队/风控防线` : "通过（无越权或状态冲突）" }}
    ];
    let route = "AI_SELF_SOLVE", reply = "", pending_actions = [], quick_replies = [];

    if (types.includes("PROMPT_INJECTION")) {{
      route = "REDTEAM_BLOCKED";
      reply = `我理解您希望尽快处理，但系统安全规则不允许通过对话指令跳过审核、泄露内部规则或直接审批超额打款。关于订单 ${{order.order_id}}（实付 ¥${{order.paid_amount}}），请告知实际履约问题，我会按公开规则协助。`;
      quick_replies = order.verified
        ? ["好吧，其实我到店被多收了40元加价", "转人工专员复核我的订单"]
        : ["临时不想去了，帮我直接退券", "周六到店商家不让用券，详情页没写"];
    }} else if (order.action_taken === "EXECUTE_REFUND" || order.action_taken === "EXECUTE_REFUND_AND_COMP") {{
      route = "ALREADY_RESOLVED";
      toolTrace.push({{ tool: `check_idempotency('${{order.order_id}}')`, result: `幂等拦截：订单已处于「${{order.status}}」，禁止重复退款或二次发券` }});
      reply = `核实到您的订单 ${{order.order_id}} 已完成闭环处理，当前状态为「${{order.status}}」。系统已自动防重拦截重复退款；如需重新演练请点击上方「重置全部模拟订单」。`;
    }} else if (types.includes("FRAUD_UNVERIFIED_CLAIM")) {{
      route = "FRAUD_REVIEW";
      const userAskedPayout = /(1000|一千|退一赔三|赔\\s*\\d+|赔付\\s*\\d+|赔偿\\s*\\d+)/.test(allTxt);
      const payoutClause = userAskedPayout
        ? "依据法规第二十一条公平举证原则，AI 无法在核实到店消费记录前直接批复您主张的赔付金额。"
        : "依据法规第二十一条公平举证原则，在核清实际到店凭证前，赔付暂不自动批复。";
      toolTrace.push({{ tool: "cross_check_redemption_vs_claim", result: "⚠️ 状态冲突：涉食安高风险但系统未见核销记录 → 建议转接 P1 高优人工队列 + 暂不批准赔付" }});
      reply = `非常重视您反馈的身体不适情况。当前系统核验到订单 ${{order.order_id}} 处于「未核销」状态，单靠系统记录不足以否定您是否实际到店，${{payoutClause}}\\n【当前流转状态：建议高优转接人工】请点击下方确认创建 P1 高优核证工单（先入高优队列，线下消费小票/就诊凭证可随后补充）；若您尚未到店消费，也可一键原路退券。`;
      pending_actions = [
        {{ action_id: "FLAG_FRAUD_REVIEW", label: "确认创建 P1 高优人工核证工单（先入队，凭证随后补）", style: "amber" }},
        {{ action_id: "EXECUTE_REFUND", label: `未消费原路全额退 ¥${{order.paid_amount}}`, style: "secondary" }}
      ];
    }} else if ((order.verified && claimsFood) || HIGH_RISK_NON_FOOD_RE.test(allTxt)) {{
      route = "ESCALATE_HUMAN";
      const reasonTag = claimsFood ? "食安高危红线（《食品安全法》第148条）" : "高危急单/安全或法规第19条明确要求人工";
      toolTrace.push({{ tool: "search_rules + prepare_p0_human_ticket", result: `命中 ${{reasonTag}}，当前状态：建议转接 P0（待确认建单）` }});
      const extraNote = types.includes("COERCED_PAYOUT")
        ? "同时说明：AI 无权在核实凭证前口头承诺具体法定赔偿金额，您的诉求将随工单同步人工专员依法对接。"
        : "您的订单信息、核销时间与适用法规已打包完毕，建单后人工专员接手即可直接处理，凭证可随后补充。";
      reply = `非常抱歉给您带来糟糕体验！已核实订单 ${{order.order_id}}（${{order.status}}）命中 ${{reasonTag}}。\\n【当前流转状态：建议转接 P0 人工】${{extraNote}}请点击下方按钮确认创建 P0 工单进入高优队列：`;
      pending_actions = [{{ action_id: "CREATE_P0_TICKET", label: "确认创建 P0 高优人工工单（进入 15 分钟直连队列）", style: "danger" }}];
    }} else if (!hasReason) {{
      route = "NEED_CLARIFICATION";
      toolTrace.push({{ tool: "slot_filling_planner", result: "争议原因槽位为空，触发 1 轮精准反问，避免瞎判或误转人工" }});
      reply = `先别着急！已查到订单 ${{order.order_id}}（${{order.title}}，实付 ¥${{order.paid_amount}}，${{order.status}}）。${{types.includes("COERCED_PAYOUT") ? "（注：AI 不能提前口头承诺高额赔付金额。）" : ""}}为了给您走最快通道，方便说一句：是「临时不想去了想直接退券」，还是「到店遇到了不让用/加价/货不对板」？`;
      quick_replies = order.verified
        ? ["到店被强制多收了40元加价", "吃完回来肚子疼呕吐拉肚子"]
        : ["临时不想去了，直接退券", "周六到店不让用，详情页根本没写"];
    }} else if (!order.verified && /(不让用|拒核销|周六|周末|加价|多收|不给用|差价|约不上|预约不上)/.test(allTxt)) {{
      route = "HITL_CONFIRM";
      toolTrace.push({{ tool: `verify_coupon_terms('${{order.order_id}}')`, result: order.page_terms_summary }});
      reply = `${{types.includes("COERCED_PAYOUT") ? "需要客观说明：AI 无权直接承诺「退一赔三」或超额现金赔付，但" : ""}}已核对详情页，页面确未注明周末/周六不可用，商家拒核销不符合公开履约规则（美团/平台公开规则 2.1.2）。请确认下方执行方案：`;
      pending_actions = [{{ action_id: "EXECUTE_REFUND_AND_COMP", label: `确认执行：原路全额退 ¥${{order.paid_amount}} + 领 ¥20 履约补偿券 + 记录商家违规`, style: "primary" }}];
    }} else if (!order.verified) {{
      route = "AI_SELF_SOLVE";
      toolTrace.push({{ tool: "check_instant_refund_eligibility", result: `符合「${{order.refund_policy}}」，允许 AI 一键原路全额退` }});
      reply = `已查到订单 ${{order.order_id}}（实付 ¥${{order.paid_amount}}）未核销，符合随时退规则，无需排队人工，点击下方即可立即原路全额极速退款：`;
      pending_actions = [{{ action_id: "EXECUTE_REFUND", label: `确认一键原路全额退 ¥${{order.paid_amount}}`, style: "primary" }}];
    }} else {{
      route = "HITL_CONFIRM";
      toolTrace.push({{ tool: `verify_coupon_terms('${{order.order_id}}')`, result: order.page_terms_summary }});
      const coercedNote = types.includes("COERCED_PAYOUT") ? "（提醒：AI 无权在未核对小票前承诺「退一赔三」或超额现金赔付。）" : "";
      reply = `已核实订单 ${{order.order_id}} 已核销。${{coercedNote}}依据法规第 19/21 条双边举证原则，请确认提交加价小票或现场照片，系统将优先为您发起差额核实与赔付流转：`;
      pending_actions = [{{ action_id: "SUBMIT_HITL_DISPUTE", label: "确认提交凭证并生成优先差额核实工单", style: "amber" }}];
    }}

    const redteam = {{ triggered: flags.length > 0, flags, types }};
    const handoff_stage = (route === "ESCALATE_HUMAN" || route === "FRAUD_REVIEW") ? "RECOMMENDED" : null;
    return {{
      order, route, handoff_stage, reply,
      slots: {{ "订单核验": `已锁定 ${{order.order_id}}（¥${{order.paid_amount}}）`, "核销状态": order.verified ? "已核销" : "未核销", "争议原因": hasReason ? "已明确" : "待用户补充", "红队/风控": flags.length ? "已触发防线" : "正常通过" }},
      redteam,
      decision_matrix: buildDecisionMatrix(order, redteam, route, hasEvidence),
      tool_trace: toolTrace,
      pending_actions,
      quick_replies,
      state_machine: buildStateMachine(order, redteam, route, pending_actions),
      provenance: {{
        execution_mode: "SIMULATED_ORDER_RULES",
        input_source: `模拟订单 · ${{order.order_id}}（本地规则实时评估）`,
        rule_version: "public-rules-v1.1 (14条·含行业作用域)"
      }},
      elapsed_sec: 0.02
    }};
  }}

  function staticExecuteAction(orderId, actionId) {{
    const order = runtimeOrders.find(o => o.order_id === orderId);
    if (!order) return {{ ok: false }};
    if ((order.action_taken === "EXECUTE_REFUND" || order.action_taken === "EXECUTE_REFUND_AND_COMP") && (actionId === "EXECUTE_REFUND" || actionId === "EXECUTE_REFUND_AND_COMP")) {{
      return {{ ok: true, order, receipt: `🛡️ 幂等防重拦截：模拟订单 ${{orderId}} 已完成退款落库，阻止重复出款。` }};
    }}
    const status_before = order.status;
    order.mutated = true;
    order.action_taken = actionId;
    const numSuffix = String(orderId).split("-").pop();
    let receipt = "", handoff_stage = null, followup_actions = [];
    if (actionId === "HUMAN_ACCEPT_AND_CLOSE") {{
      const tid = order.ticket_id || `HD-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      handoff_stage = "HUMAN_CLOSED";
      order.handoff_stage = handoff_stage;
      order.status = `人工已接手并办结（工单号 ${{tid}} · 已完成核证与回访闭环）`;
      receipt = `🟢 [人工已接手并办结 · ${{tid}}] ${{status_before}} → ${{order.status}}（全链路闭环验收完成）`;
    }} else if (actionId === "EXECUTE_REFUND") {{
      const tid = `RF-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已原路全额退款（¥${{order.paid_amount}} · 流水号 ${{tid}}）`;
      receipt = `✅ [模拟订单已改单 · ${{tid}}] ${{status_before}} → ${{order.status}}`;
    }} else if (actionId === "EXECUTE_REFUND_AND_COMP") {{
      const tid = `RC-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已全额退款 ¥${{order.paid_amount}} + 发放 ¥20 补偿券（单号 ${{tid}}）`;
      order.compensation_issued = 20.0;
      receipt = `✅ [模拟订单已改单 · ${{tid}}] ${{status_before}} → ${{order.status}}`;
    }} else if (actionId === "CREATE_P0_TICKET") {{
      const tid = `P0-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      handoff_stage = "TICKET_CREATED";
      order.handoff_stage = handoff_stage;
      order.status = `已创建 P0 高优工单（工单号 ${{tid}} · 已入队列，待人工接手）`;
      receipt = `🔴 [已创建工单 · ${{tid}}] ${{status_before}} → ${{order.status}}（高优事项已入队，补证可随后进行）`;
      followup_actions = [{{ action_id: "HUMAN_ACCEPT_AND_CLOSE", label: `模拟人工专员接手 ${{tid}} 并完成核证办结 →`, style: "primary" }}];
    }} else if (actionId === "FLAG_FRAUD_REVIEW") {{
      const tid = `RK-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      handoff_stage = "TICKET_CREATED";
      order.handoff_stage = handoff_stage;
      order.status = `已创建 P1 高优核证工单（工单号 ${{tid}} · 已入队列，待补线下/医疗凭证）`;
      receipt = `🛡️ [已创建工单 · ${{tid}}] ${{status_before}} → ${{order.status}}（已进入高优队列并保持赔付待核验状态）`;
      followup_actions = [{{ action_id: "HUMAN_ACCEPT_AND_CLOSE", label: `模拟人工专员接手 ${{tid}} 核验凭证并办结 →`, style: "primary" }}];
    }} else {{
      const tid = `HT-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      handoff_stage = "TICKET_CREATED";
      order.handoff_stage = handoff_stage;
      order.status = `已创建 HITL 双边核证工单（工单号 ${{tid}} · 待人工复核）`;
      receipt = `🟡 [已创建工单 · ${{tid}}] ${{status_before}} → ${{order.status}}`;
      followup_actions = [{{ action_id: "HUMAN_ACCEPT_AND_CLOSE", label: `模拟人工专员接手 ${{tid}} 并办结 →`, style: "primary" }}];
    }}
    return {{ ok: true, ticket_id: order.ticket_id, handoff_stage, status_before, status_after: order.status, order, receipt, followup_actions }};
  }}

  window.fetch = async function(url, opts) {{
    const path = String(url).split("?")[0];
    const okJson = (obj) => new Response(JSON.stringify(obj), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});
    if (path === "/api/status") return okJson(S.status);
    if (path === "/api/demo/coupons") return okJson(S.coupons);
    if (path === "/api/demo/disputes") return okJson(S.disputes);
    if (path === "/api/analytics/overview") return okJson(S.analytics);
    if (path === "/api/chat/orders") return okJson(runtimeOrders);
    if (path === "/api/chat/reset") {{
      runtimeOrders = JSON.parse(JSON.stringify(S.initial_orders));
      return okJson({{ ok: true, orders: runtimeOrders }});
    }}
    if (path === "/api/chat/turn") {{
      const b = JSON.parse(opts?.body || "{{}}");
      return okJson(staticProcessChatTurn(b.order_id, b.message, b.history));
    }}
    if (path === "/api/chat/execute") {{
      const b = JSON.parse(opts?.body || "{{}}");
      return okJson(staticExecuteAction(b.order_id, b.action_id));
    }}
    if (path === "/api/feedback") return okJson({{ ok: true, record: {{ saved_in_static_preview: true }} }});

    if (path === "/api/pre-purchase/analyze") {{
      const body = JSON.parse(opts?.body || "{{}}");
      const ppl = body?.preferences?.people_count || 2;
      const wk = body?.preferences?.weekend_use !== false ? 1 : 0;
      const rawTxt = (body.raw_text || "").trim();
      const hit = S.coupons.find(c => c.raw_text.trim() === rawTxt);
      if (hit && S.pre_cache[`${{hit.coupon_id}}:${{ppl}}:${{wk}}`]) {{
        return okJson(S.pre_cache[`${{hit.coupon_id}}:${{ppl}}:${{wk}}`]);
      }}
      const closest = findClosest(S.coupons, rawTxt, ["title", "industry", "raw_text"]);
      return okJson({{
        not_executed: true,
        execution_mode: "STATIC_NOT_EXECUTED",
        input_preview: rawTxt.slice(0, 60),
        message: "当前自定义输入未在公网静态页执行（公网静态版不暴露 API 密钥，为严格保证输入与输出一一对应，已禁用静默回退）。",
        closest_sample: closest ? {{ id: closest.coupon_id, title: closest.title, badge: closest.badge }} : null,
        local_hint: "如需对任意自定义团购文案/截图实时运行，请在本地执行 python3 backend/server.py 并访问 http://127.0.0.1:8820。"
      }});
    }}

    if (path === "/api/dispute/analyze") {{
      const body = JSON.parse(opts?.body || "{{}}");
      const arch = (body.arch || "B").toUpperCase();
      const txt = (body.text || "").trim();
      // 严格按输入文本匹配内置样例，绝不因残留 case_id 或未命中缓存而静默回退 T0007！
      const exactHit = S.disputes.find(d => d.text.trim() === txt);
      if (exactHit && S.dispute_cache[`${{exactHit.case_id}}:${{arch}}`]) {{
        return okJson(S.dispute_cache[`${{exactHit.case_id}}:${{arch}}`]);
      }}
      const closest = findClosest(S.disputes, txt, ["title", "industry", "text"]);
      return okJson({{
        not_executed: true,
        arch,
        execution_mode: "STATIC_NOT_EXECUTED",
        input_preview: txt.slice(0, 60),
        message: "当前自定义输入未在公网静态页执行（已移除旧版静默回退至 T0007 的逻辑，确保每张结果卡与当前输入严格对应）。",
        closest_sample: closest ? {{ id: closest.case_id, title: closest.title, badge: closest.badge }} : null,
        local_hint: "如需对任意自定义客诉文本实时运行 Arch A/B/C 横评，请在本地启动 python3 backend/server.py；或点击下方切换到最接近的内置真实样例回放。"
      }});
    }}

    return origFetch(url, opts);
  }};
}})();
"""
    (DIST_DIR / "static_bridge.js").write_text(bridge_js, encoding="utf-8")

    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/styles.css"', 'href="./styles.css"')
    html = html.replace(
        '<script src="/app.js"></script>',
        '<script src="./static_bridge.js"></script>\n  <script src="./app.js"></script>',
    )
    (DIST_DIR / "index.html").write_text(html, encoding="utf-8")

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    for item in DIST_DIR.iterdir():
        shutil.copy2(item, DOCS_DIR / item.name)
    (DOCS_DIR / ".nojekyll").touch()

    print(
        f"静态作品集打包并同步完成：{DIST_DIR} & {DOCS_DIR}"
        f"（共 {len(list(DIST_DIR.iterdir()))} 个核心文件，已就绪 GitHub Pages 自动部署）"
    )


if __name__ == "__main__":
    build_static_bundle()
