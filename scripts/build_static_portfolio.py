"""打包零后端静态可部署版（dist/），可直接上传 GitHub Pages / Vercel / Cloudflare Pages 供面试官扫码直达体验。"""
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
from backend.post_dispute import analyze_dispute
from backend.pre_purchase import analyze_pre_purchase
from backend.rules_engine import load_rules

FRONTEND_DIR = PROJECT_ROOT / "frontend"
DATA_DIR = PROJECT_ROOT / "data"
DIST_DIR = PROJECT_ROOT / "dist"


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
            "version": "portfolio-static-1.0",
            "has_api_key": False,
            "text_model": "glm-4-flash",
            "vision_model": "glm-4v-flash",
            "rules_count": len(load_rules()),
            "disclaimer": "独立体验与AI智能服务研究原型，与抖音、字节跳动、美团无关联。",
        },
        "coupons": coupons,
        "disputes": disputes,
        "pre_cache": pre_cache,
        "dispute_cache": dispute_cache,
        "analytics": build_platform_overview(),
    }

    # 写入静态数据与前端拦截桥接脚本
    (DIST_DIR / "styles.css").write_text((FRONTEND_DIR / "styles.css").read_text(encoding="utf-8"), encoding="utf-8")
    (DIST_DIR / "app.js").write_text((FRONTEND_DIR / "app.js").read_text(encoding="utf-8"), encoding="utf-8")

    bridge_js = f"""
window.__COUPON_SHIELD_STATIC__ = {json.dumps(payload, ensure_ascii=False)};
(function() {{
  const S = window.__COUPON_SHIELD_STATIC__;
  const origFetch = window.fetch.bind(window);
  window.fetch = async function(url, opts) {{
    const path = String(url).split("?")[0];
    const okJson = (obj) => new Response(JSON.stringify(obj), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});
    if (path === "/api/status") return okJson(S.status);
    if (path === "/api/demo/coupons") return okJson(S.coupons);
    if (path === "/api/demo/disputes") return okJson(S.disputes);
    if (path === "/api/analytics/overview") return okJson(S.analytics);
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
    # 相对路径适配 GitHub Pages 子路径部署，并在 app.js 前注入 static_bridge.js
    html = html.replace('href="/styles.css"', 'href="./styles.css"')
    html = html.replace(
        '<script src="/app.js"></script>',
        '<script src="./static_bridge.js"></script>\n  <script src="./app.js"></script>',
    )
    (DIST_DIR / "index.html").write_text(html, encoding="utf-8")
    print(f"静态作品集打包完成：{DIST_DIR}（共 {len(list(DIST_DIR.iterdir()))} 个文件，可直接拖拽部署到 Vercel / Cloudflare Pages / GitHub Pages）")


if __name__ == "__main__":
    build_static_bundle()
