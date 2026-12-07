"""券盾 MVP 零依赖 Web 服务（支持静态前端托管 + REST JSON API）。"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.analytics import (
    build_platform_overview,
    export_feedback_csv,
    save_user_feedback,
)
from backend.live_agent import execute_agent_action, list_orders, process_chat_turn, reset_orders
from backend.llm_client import TEXT_MODEL, VISION_MODEL, has_api_key
from backend.post_dispute import analyze_dispute
from backend.pre_purchase import analyze_pre_purchase
from backend.rules_engine import load_rules

FRONTEND_DIR = PROJECT_ROOT / "frontend"
DATA_DIR = PROJECT_ROOT / "data"


class CouponShieldHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, content: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/status":
            self._send_json(
                {
                    "app": "券盾 · 消费履约护航与智能服务 Agent",
                    "version": "mvp-0.1",
                    "has_api_key": has_api_key(),
                    "text_model": TEXT_MODEL,
                    "vision_model": VISION_MODEL,
                    "rules_count": len(load_rules()),
                    "disclaimer": "独立体验与AI智能服务研究原型，与抖音、字节跳动、美团无关联。",
                }
            )
            return

        if path == "/api/demo/coupons":
            data = json.loads((DATA_DIR / "demo_coupons.json").read_text(encoding="utf-8"))
            self._send_json(data)
            return

        if path == "/api/demo/disputes":
            data = json.loads((DATA_DIR / "demo_disputes.json").read_text(encoding="utf-8"))
            self._send_json(data)
            return

        if path == "/api/rules":
            self._send_json(load_rules())
            return

        if path == "/api/analytics/overview":
            self._send_json(build_platform_overview())
            return

        if path == "/api/chat/orders":
            self._send_json(list_orders())
            return

        if path == "/api/feedback/export.csv":
            csv_text = export_feedback_csv().encode("utf-8-sig")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="coupon_shield_user_feedback.csv"')
            self.send_header("Content-Length", str(len(csv_text)))
            self.end_headers()
            self.wfile.write(csv_text)
            return

        # 静态资源托管
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        file_path = (FRONTEND_DIR / rel).resolve()
        if not str(file_path).startswith(str(FRONTEND_DIR.resolve())) or not file_path.is_file():
            self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        content_type = f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith("text/") or mime in ("application/javascript", "application/json") else (mime or "application/octet-stream")
        self._send_bytes(file_path.read_bytes(), content_type)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json({"error": f"无效的 JSON 请求体：{exc}"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/pre-purchase/analyze":
            result = analyze_pre_purchase(
                raw_text=body.get("raw_text", ""),
                image_base64=body.get("image_base64"),
                preferences=body.get("preferences"),
                listed_price=body.get("listed_price"),
                industry=body.get("industry", ""),
                use_live_llm=bool(body.get("use_live_llm", False)),
            )
            self._send_json(result)
            return

        if path == "/api/dispute/analyze":
            result = analyze_dispute(
                text=body.get("text", ""),
                arch=body.get("arch", "B"),
                image_base64=body.get("image_base64"),
                use_live_llm=bool(body.get("use_live_llm", False)),
                case_id=body.get("case_id"),
            )
            self._send_json(result)
            return

        if path == "/api/feedback":
            saved = save_user_feedback(body)
            self._send_json({"ok": True, "record": saved})
            return

        if path == "/api/chat/turn":
            result = process_chat_turn(
                order_id=body.get("order_id", "ORD-1001"),
                message=body.get("message", ""),
                history=body.get("history") or [],
                use_live_llm=bool(body.get("use_live_llm", False)),
            )
            self._send_json(result)
            return

        if path == "/api/chat/execute":
            result = execute_agent_action(
                order_id=body.get("order_id", "ORD-1001"),
                action_id=body.get("action_id", "EXECUTE_REFUND"),
            )
            self._send_json(result)
            return

        if path == "/api/chat/reset":
            self._send_json({"ok": True, "orders": reset_orders()})
            return

        self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def run_server(host: str = "127.0.0.1", port: int = 8820) -> None:
    server = ReusableThreadingHTTPServer((host, port), CouponShieldHandler)
    print(f"券盾 MVP 服务已启动：http://{host}:{port} （密钥检测：{'已就绪' if has_api_key() else '离线演示模式'}）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    p = int(os.environ.get("PORT", "8820"))
    run_server(port=p)
