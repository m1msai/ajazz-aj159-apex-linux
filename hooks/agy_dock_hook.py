#!/usr/bin/env python3
"""Antigravity lifecycle hook -> AJAZZ AJ159 APEX dock status sync."""

from __future__ import annotations

import json
import sys
import urllib.request

ENDPOINT = "http://127.0.0.1:15900/api/dock/agy-event"
LIMIT_KEYWORDS = (
    "quota",
    "rate limit",
    "ratelimit",
    "429",
    "exhausted",
    "limit exceeded",
    "credit",
)


def _has_limit_error(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in LIMIT_KEYWORDS)


def _post_event(state: str, subtitle: str) -> None:
    data = json.dumps({"state": state, "subtitle": subtitle}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        ENDPOINT,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=0.4).read()
    except Exception:
        pass


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        print("{}")
        return 0

    event = str(payload.get("hookEventName", ""))
    if event == "PreInvocation":
        if int(payload.get("invocationNum", 0) or 0) == 0:
            _post_event("restore", "")
    elif event == "PreToolUse":
        tool = (payload.get("toolCall") or {}).get("name", "")
        if tool == "ask_question":
            _post_event("action", "Нужен ответ")
    elif event == "PostToolUse":
        err = str(payload.get("error", "") or "")
        if err and _has_limit_error(err):
            _post_event("limit", "Лимит / 429")
    elif event == "Stop":
        reason = str(payload.get("terminationReason", "") or "")
        err = str(payload.get("error", "") or "")
        if reason in ("MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS", "MAX_TOKEN_BUDGET_EXCEEDED") or _has_limit_error(err):
            _post_event("limit", "Лимит / квота")
        elif reason == "ERROR" or err:
            _post_event("error", (err[:18] if err else "Сбой агента"))
        elif reason == "NO_TOOL_CALL":
            _post_event("done", "Задача завершена")

    print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
