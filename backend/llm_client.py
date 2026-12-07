"""智谱 BigModel v4（glm-4-flash / glm-4v-flash）统一调用封装。

安全与成本纪律：
1. 密钥仅从环境变量 ZHIPU_API_KEY 或 ~/.zhipu_key 读取，绝不打印、绝不写入日志或前端。
2. 默认 do_sample=False（贪心解码），保证同一输入输出可复现。
3. 支持按 cache_key 本地落盘缓存，避免评测或演示重复消耗额度。
4. 每次真实网络请求记录耗时与 Token 用量到 ai_runs/call_log.jsonl，便于核算成本与 P95 延迟。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BIGMODEL_URL = os.environ.get(
    "LLM_API_URL", "https://open.bigmodel.cn/api/paas/v4/chat/completions"
)
TEXT_MODEL = os.environ.get("LLM_TEXT_MODEL", "glm-4-flash")
VISION_MODEL = os.environ.get("LLM_VISION_MODEL", "glm-4v-flash")
KEY_FILE = Path.home() / ".zhipu_key"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = PROJECT_ROOT / "ai_runs"
CACHE_DIR = RUNS_DIR / "cache"
CALL_LOG = RUNS_DIR / "call_log.jsonl"


def _get_api_key() -> str | None:
    key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if key:
        return key
    if KEY_FILE.exists():
        try:
            content = KEY_FILE.read_text(encoding="utf-8").strip()
            if content:
                return content
        except OSError:
            return None
    return None


def has_api_key() -> bool:
    return _get_api_key() is not None


def _cache_path(cache_key: str) -> Path:
    digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:24]
    return CACHE_DIR / f"{digest}.json"


def _log_call(
    task: str,
    model: str,
    elapsed_sec: float,
    usage: dict[str, Any],
    ok: bool,
    cached: bool,
    err: str = "",
) -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "task": task,
        "model": model,
        "elapsed_sec": round(elapsed_sec, 3),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "total_tokens": usage.get("total_tokens", 0),
        "cached": cached,
        "ok": ok,
        "error": err,
    }
    with CALL_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def chat_completion(
    messages: list[dict[str, Any]],
    task: str,
    model: str | None = None,
    max_tokens: int = 900,
    timeout: int = 60,
    tools: list[dict[str, Any]] | None = None,
    cache_key: str | None = None,
) -> dict[str, Any]:
    """执行一次对话补全，返回统一结构：{content, tool_calls, usage, elapsed_sec, model, cached}。"""
    target_model = model or TEXT_MODEL

    if cache_key:
        cpath = _cache_path(f"{target_model}:{cache_key}")
        if cpath.exists():
            data = json.loads(cpath.read_text(encoding="utf-8"))
            data["cached"] = True
            return data

    key = _get_api_key()
    if not key:
        raise RuntimeError(
            "未检测到智谱密钥（ZHIPU_API_KEY 或 ~/.zhipu_key），已自动保持离线演示模式。"
        )

    body: dict[str, Any] = {
        "model": target_model,
        "messages": messages,
        "do_sample": False,
        "max_tokens": max_tokens,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"

    req = urllib.request.Request(
        BIGMODEL_URL,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )

    t0 = time.time()
    ok = False
    usage: dict[str, Any] = {}
    err = ""
    max_attempts = 4
    try:
        raw = None
        for attempt in range(max_attempts):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < max_attempts - 1:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                err = f"HTTP {e.code}"
                raise RuntimeError(f"模型接口返回错误（HTTP {e.code}）") from e
            except Exception:
                if attempt < max_attempts - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise
        assert raw is not None
        choice = raw["choices"][0]["message"]
        usage = raw.get("usage", {})
        elapsed = round(time.time() - t0, 3)
        ok = True
        result = {
            "content": choice.get("content") or "",
            "tool_calls": choice.get("tool_calls") or [],
            "usage": {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            },
            "elapsed_sec": elapsed,
            "model": target_model,
            "cached": False,
        }
        if cache_key:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            _cache_path(f"{target_model}:{cache_key}").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return result
    except Exception as e:
        if not err:
            err = type(e).__name__
        raise
    finally:
        _log_call(
            task=task,
            model=target_model,
            elapsed_sec=time.time() - t0,
            usage=usage,
            ok=ok,
            cached=False,
            err=err,
        )


def parse_json_block(text: str) -> dict[str, Any] | None:
    """从模型回复中稳健提取首个 JSON 对象。"""
    if not text:
        return None
    cleaned = text.strip()
    if "```" in cleaned:
        parts = cleaned.split("```")
        for part in parts:
            cand = part.strip()
            if cand.startswith("json"):
                cand = cand[4:].strip()
            if cand.startswith("{") and cand.endswith("}"):
                try:
                    return json.loads(cand)
                except json.JSONDecodeError:
                    pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None
