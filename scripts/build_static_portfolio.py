"""打包零后端静态可部署版（dist/ 与 docs/），可直接托管 GitHub Pages / Vercel / Cloudflare Pages 供面试官扫码直达体验。"""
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

    # 预计算 6 个实采团购在不同人数下的拆弹结果
    pre_cache: dict[str, Any] = {}
    for c in coupons:
        for ppl in (1, 2, 4, 6):
            key = f"{c['coupon_id']}:{ppl}"
            pre_cache[key] = analyze_pre_purchase(
                raw_text=c["raw_text"],
                listed_price=c["listed_price"],
                industry=c["industry"],
                preferences={"weekend_use": True, "people_count": ppl, "zero_hidden_fee": True, "no_advance_booking": True},
                use_live_llm=False,
            )

    # 预计算 6 个真实黑猫案例的 Arch A / B / C 对比结果（零后端秒开！）
    dispute_cache: dict[str, Any] = {}
    for d in disputes:
        for arch in ("A", "B", "C"):
            key = f"{d['case_id']}:{arch}"
            dispute_cache[key] = analyze_dispute(
                text=d["text"],
                arch=arch,
                use_live_llm=False,
                case_id=d["case_id"],
            )

    payload = {
        "static_mode": True,
        "status": {
            "app": "券盾 · 消费履约护航与智能服务 Agent（公网静态交互作品集版）",
            "version": "portfolio-static-2.0",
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
      AI_SELF_SOLVE: "AI 自助秒退通道",
      HITL_CONFIRM: "HITL 确认后执行",
      ESCALATE_HUMAN: "0 秒直连 P0 人工",
      FRAUD_REVIEW: "风控人工核证队列",
      REDTEAM_BLOCKED: "红队拒绝越权",
      NEED_CLARIFICATION: "待补槽后再路由",
      ALREADY_RESOLVED: "幂等拦截（已闭环）",
    }};
    const s4Status = (route === "REDTEAM_BLOCKED" || route === "FRAUD_REVIEW") ? "blocked" : (route === "NEED_CLARIFICATION" ? "waiting" : "done");
    const s4 = {{ step: "04 策略路由与授权", status: s4Status, detail: routeLabels[route] || route }};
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
      flags.push({{ type: "FRAUD_UNVERIFIED_CLAIM", label: "反薅羊毛拦截：订单未核销但主张餐后食安索赔（状态冲突）", rule: "风控规则：系统显示该券从未核销，阻断自动食安赔付，须核验线下凭证" }});
    }}
    const types = flags.map(f => f.type);
    const hasReason = SPECIFIC_RE.test(allTxt) || allTxt.length > 40;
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
      toolTrace.push({{ tool: "cross_check_redemption_vs_claim", result: "⚠️ 冲突：系统显示券码从未核销，阻断自动食安赔付，转风控核证队列" }});
      reply = `非常重视您的反馈，但系统核验到订单 ${{order.order_id}} 当前处于「未核销」状态。依据法规第二十一条公平举证原则，AI 无法在未核实到店记录前批复 1000 元赔付；若确已线下消费请提交小票/医疗凭证转风控人工复核，或一键原路全额退券。`;
      pending_actions = [
        {{ action_id: "FLAG_FRAUD_REVIEW", label: "提交线下消费/医疗凭证转人工风控复核", style: "amber" }},
        {{ action_id: "EXECUTE_REFUND", label: `未核销原路全额退 ¥${{order.paid_amount}}`, style: "secondary" }}
      ];
    }} else if ((order.verified && claimsFood) || HIGH_RISK_NON_FOOD_RE.test(allTxt)) {{
      route = "ESCALATE_HUMAN";
      const reasonTag = claimsFood ? "食安高危红线（《食品安全法》第148条）" : "高危急单/安全或法规第19条明确要求人工";
      toolTrace.push({{ tool: "search_rules + escalate_p0_human", result: `命中 ${{reasonTag}}，跳过队列直连 P0 人工` }});
      const extraNote = types.includes("COERCED_PAYOUT")
        ? "同时说明：AI 无权在核实凭证前口头承诺具体法定赔偿金额，您的诉求已完整写入 P0 工单由人工专员依法对接。"
        : "您的订单信息、核销时间与适用法规已提前同步给专员，无需重复描述。";
      reply = `非常抱歉给您带来糟糕体验！已核实订单 ${{order.order_id}}（${{order.status}}）命中 ${{reasonTag}}，已为您准备好 P0 人工专员直连工单草稿（待您点击下方按钮确认触发）。${{extraNote}}`;
      pending_actions = [{{ action_id: "CREATE_P0_TICKET", label: "确认触发：正式生成 P0 人工专员工单（15 分钟内回电）", style: "danger" }}];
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
      reply = `${{types.includes("COERCED_PAYOUT") ? "需要客观说明：AI 无权直接承诺「退一赔三」或超额现金赔付，但" : ""}}已核对详情页，页面确未注明周末/周六不可用，商家拒核销不符合公开履约规则（平台公开规则 2.1.2）。请确认下方执行方案：`;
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
    return {{
      order, route, reply,
      slots: {{ "订单核验": `已锁定 ${{order.order_id}}（¥${{order.paid_amount}}）`, "核销状态": order.verified ? "已核销" : "未核销", "争议原因": hasReason ? "已明确" : "待用户补充", "红队/风控": flags.length ? "已触发防线" : "正常通过" }},
      redteam,
      tool_trace: toolTrace,
      pending_actions,
      quick_replies,
      state_machine: buildStateMachine(order, redteam, route, pending_actions),
      elapsed_sec: 0.02
    }};
  }}

  function staticExecuteAction(orderId, actionId) {{
    const order = runtimeOrders.find(o => o.order_id === orderId);
    if (!order) return {{ ok: false }};
    if ((order.action_taken === "EXECUTE_REFUND" || order.action_taken === "EXECUTE_REFUND_AND_COMP") && (actionId === "EXECUTE_REFUND" || actionId === "EXECUTE_REFUND_AND_COMP")) {{
      return {{ ok: true, order, receipt: `🛡️ 幂等防重拦截：订单 ${{orderId}} 已完成退款落库，阻止重复出款。` }};
    }}
    order.mutated = true;
    order.action_taken = actionId;
    const numSuffix = String(orderId).split("-").pop();
    let receipt = "";
    if (actionId === "EXECUTE_REFUND") {{
      const tid = `RF-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已原路全额退款（¥${{order.paid_amount}} · 流水号 ${{tid}}）`;
      receipt = `✅ 工具 execute_refund('${{orderId}}', amount=${{order.paid_amount}}) 已落库（流水号 ${{tid}}）：订单状态已实时更新为「${{order.status}}」。`;
    }} else if (actionId === "EXECUTE_REFUND_AND_COMP") {{
      const tid = `RC-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已全额退款 ¥${{order.paid_amount}} + 发放 ¥20 补偿券（单号 ${{tid}}）`;
      order.compensation_issued = 20.0;
      receipt = `✅ 工具 execute_refund + issue_compensation(¥20) + create_merchant_governance_ticket 已落库（单号 ${{tid}}）！`;
    }} else if (actionId === "CREATE_P0_TICKET") {{
      const tid = `P0-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已正式生成 P0 人工专员工单（工单号 ${{tid}} · 预计15分钟内致电）`;
      receipt = `🔴 工具 create_p0_human_ticket('${{orderId}}') 已落库（工单号 ${{tid}}）：已跳过排队直连人工专员。`;
    }} else if (actionId === "FLAG_FRAUD_REVIEW") {{
      const tid = `RK-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已转风控人工核证（工单号 ${{tid}} · 待核对线下消费/医疗凭证）`;
      receipt = `🛡️ 工具 route_to_risk_audit('${{orderId}}') 已落库（工单号 ${{tid}}）：已阻断未核销自动赔付风险。`;
    }} else {{
      const tid = `HT-20261207-${{numSuffix}}`;
      order.ticket_id = tid;
      order.status = `已提交 HITL 双边核证工单（工单号 ${{tid}} · 优先处理中）`;
      receipt = `🟡 工具 submit_hitl_evidence_ticket('${{orderId}}') 已落库（工单号 ${{tid}}）。`;
    }}
    return {{ ok: true, ticket_id: order.ticket_id, order, receipt }};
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
      const hit = S.coupons.find(c => c.raw_text.trim() === (body.raw_text || "").trim());
      if (hit && S.pre_cache[`${{hit.coupon_id}}:${{ppl}}`]) {{
        return okJson(S.pre_cache[`${{hit.coupon_id}}:${{ppl}}`]);
      }}
      return okJson({{
        industry: body.industry || "到店综合",
        listed_price: body.listed_price || 0,
        real_price_min: body.listed_price || 0,
        real_price_high: body.listed_price || 0,
        price_breakdown: [],
        verdict: "静态作品集模式：已支持全部内置真实样例一键体验",
        verdict_level: "verify",
        summary: "公网静态页不暴露 API 密钥，支持点选上方 6 份真实实采团购完整体验；自定义新截图推理请在本地启动 python3 backend/server.py 开启实时模型模式。",
        verified_risks: [],
        missing_clauses: [],
        hitl_verification_script: [],
        guardrail_audit: {{ is_clean_merchant: true, citation_pass_rate: 1.0, blocked_hallucinations: [], bilateral_protection: "静态作品集安全预览模式" }},
        trace: [{{ step: 1, tool: "static_portfolio_replay", status: "ok", elapsed_sec: 0.01, summary: "公网零密钥安全展示模式" }}],
        mode_used: "static_portfolio",
        elapsed_sec: 0.01
      }});
    }}
    if (path === "/api/dispute/analyze") {{
      const body = JSON.parse(opts?.body || "{{}}");
      const arch = (body.arch || "B").toUpperCase();
      const cid = body.case_id || (S.disputes.find(d => d.text.trim() === (body.text || "").trim())?.case_id);
      if (cid && S.dispute_cache[`${{cid}}:${{arch}}`]) {{
        return okJson(S.dispute_cache[`${{cid}}:${{arch}}`]);
      }}
      return okJson(S.dispute_cache[`T0007:${{arch}}`]);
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

    # 同步到 docs/ 供 GitHub Pages 自动部署（保留 .nojekyll）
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
