#!/usr/bin/env python3
"""获取 ASR 握手用 ticket，向 stdout 打印一次性 ticket。

设计约束（来自 ASR 文档）：
  - ticket 有效期 5 秒，不能缓存、不能写死在 .env 里当常量用；
  - 每次新建 WebSocket 连接前都要重新调用本脚本；
  - stdout 只输出 ticket 一行（便于被 SEEWO_TICKET_HELPER 直接消费），
    所有诊断信息走 stderr，凭据永不打印。

用法：
    python3 scripts/get_ticket.py              # 取 ticket，stdout 输出
    python3 scripts/get_ticket.py --check      # 只检查配置完整性，不发请求
    python3 scripts/get_ticket.py --show-request  # 打印将要发送的请求（脱敏）

配置读取项目根目录 .env；进程环境变量优先于 .env。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
MASK = "***"
PLACEHOLDERS = ("app_id", "user_id", "app_key", "app_secret")

EXIT_CONFIG = 2
EXIT_HTTP = 3
EXIT_PARSE = 4


class TicketError(Exception):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


def load_env(path: Path = ENV_PATH) -> dict[str, str]:
    """读 .env（不覆盖已存在的进程环境变量）。缺文件不报错，交给后续校验。"""
    env: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            env[key] = value
    for key in list(env) + [k for k in os.environ if k.startswith("SEEWO_")]:
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def render(template: str, env: dict[str, str]) -> str:
    """把 {app_id} 之类占位符替换为配置值。不用 str.format，避免和 JSON 花括号冲突。"""
    out = template
    for name in PLACEHOLDERS:
        out = out.replace("{" + name + "}", env.get("SEEWO_" + name.upper(), ""))
    return out


def dig(data: object, dotted: str) -> object:
    """按点号路径取值，支持列表下标：data.ticket / data.list.0.token。"""
    cur = data
    for part in dotted.split("."):
        if isinstance(cur, dict):
            if part not in cur:
                raise TicketError(
                    f"响应中找不到字段 {dotted}（缺 {part}）；实际顶层字段：{list(cur)}",
                    EXIT_PARSE,
                )
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                raise TicketError(f"响应中找不到字段 {dotted}（列表下标 {part} 无效）", EXIT_PARSE)
        else:
            raise TicketError(f"响应中找不到字段 {dotted}（{part} 之前已不是对象/数组）", EXIT_PARSE)
    return cur


def build_request(env: dict[str, str]) -> tuple[str, str, dict[str, str], bytes | None]:
    url = env.get("SEEWO_TICKET_API_URL", "").strip()
    method = (env.get("SEEWO_TICKET_API_METHOD", "POST").strip() or "POST").upper()
    headers_raw = env.get("SEEWO_TICKET_API_HEADERS", "").strip() or "{}"
    body_raw = env.get("SEEWO_TICKET_API_BODY", "").strip() or "{}"

    try:
        headers = json.loads(render(headers_raw, env))
    except json.JSONDecodeError as exc:
        raise TicketError(f"SEEWO_TICKET_API_HEADERS 不是合法 JSON：{exc}", EXIT_CONFIG)
    if not isinstance(headers, dict):
        raise TicketError("SEEWO_TICKET_API_HEADERS 必须是 JSON 对象", EXIT_CONFIG)
    headers = {str(k): str(v) for k, v in headers.items()}

    try:
        body_obj = json.loads(render(body_raw, env))
    except json.JSONDecodeError as exc:
        raise TicketError(f"SEEWO_TICKET_API_BODY 不是合法 JSON：{exc}", EXIT_CONFIG)

    if method == "GET":
        if isinstance(body_obj, dict) and body_obj:
            sep = "&" if "?" in url else "?"
            url = url + sep + urllib.parse.urlencode(body_obj)
        return url, method, headers, None

    payload = None if not body_obj else json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    headers.setdefault("Content-Type", "application/json")
    return url, method, headers, payload


def check_config(env: dict[str, str]) -> list[str]:
    """返回缺失项说明；空列表代表可以发请求。"""
    problems = []
    for key in ("SEEWO_APP_ID", "SEEWO_USER_ID"):
        if not env.get(key, "").strip():
            problems.append(f"{key} 为空：这是开放平台发放的账号值，必须填，不能编造")
    if not env.get("SEEWO_TICKET_API_URL", "").strip():
        problems.append(
            "SEEWO_TICKET_API_URL 为空：ticket 鉴权接口地址未确认，"
            "需从接口文档或开放平台 SDK 的 getTicket 方法里取"
        )
    return problems


def mask_request(url: str, headers: dict[str, str], payload: bytes | None, env: dict[str, str]) -> str:
    """脱敏展示：密钥类 env 值 + 认证类 header 值一律替换为 ***。"""
    secrets = {
        env.get(key, "").strip()
        for key in ("SEEWO_APP_SECRET", "SEEWO_APP_KEY")
        if env.get(key, "").strip()
    }
    for key, value in headers.items():
        if value and any(tag in key.lower() for tag in ("secret", "token", "auth", "key")):
            secrets.add(value)
    secrets.discard("")

    def scrub(text: str) -> str:
        for value in sorted(secrets, key=len, reverse=True):
            text = text.replace(value, MASK)
        return text

    shown_url = scrub(url.split("?")[0])
    shown_headers = json.dumps({k: scrub(v) for k, v in headers.items()}, ensure_ascii=False)
    body = ""
    if payload:
        body = "\nbody: " + scrub(payload.decode("utf-8", "replace"))
    return f"{shown_url}\nheaders: {shown_headers}{body}"


def fetch_ticket(env: dict[str, str], timeout: float) -> str:
    url, method, headers, payload = build_request(env)
    request = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise TicketError(f"ticket 接口返回 HTTP {exc.code}：{detail}", EXIT_HTTP)
    except urllib.error.URLError as exc:
        raise TicketError(f"ticket 接口不可达：{exc.reason}", EXIT_HTTP)

    if status >= 300:
        raise TicketError(f"ticket 接口返回 HTTP {status}", EXIT_HTTP)

    try:
        payload_obj = json.loads(raw)
    except json.JSONDecodeError:
        raise TicketError(f"ticket 接口返回的不是 JSON（前 200 字符）：{raw[:200]}", EXIT_PARSE)

    field = env.get("SEEWO_TICKET_RESPONSE_FIELD", "ticket").strip() or "ticket"
    value = dig(payload_obj, field)
    ticket = str(value).strip()
    if not ticket:
        raise TicketError(f"响应字段 {field} 为空", EXIT_PARSE)
    if "\n" in ticket or " " in ticket:
        raise TicketError(f"响应字段 {field} 含空白字符，可能取错了字段：{ticket[:20]}...", EXIT_PARSE)
    return ticket


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="获取 ASR 握手 ticket（stdout 只输出 ticket）")
    parser.add_argument("--check", action="store_true", help="只校验配置，不发请求")
    parser.add_argument("--show-request", action="store_true", help="打印将要发送的请求（脱敏）")
    parser.add_argument("--timeout", type=float, default=8.0, help="HTTP 超时秒数，默认 8")
    args = parser.parse_args(argv)

    env = load_env()
    problems = check_config(env)
    if problems:
        for item in problems:
            print(f"[配置缺失] {item}", file=sys.stderr)
        print("先补齐 .env 再重试；.env 模板见 .env.example", file=sys.stderr)
        return EXIT_CONFIG

    if args.check:
        print("[ok] 必填项齐全，可以发请求", file=sys.stderr)
        return 0

    if args.show_request:
        url, method, headers, payload = build_request(env)
        print(f"method: {method}\n{mask_request(url, headers, payload, env)}", file=sys.stderr)
        return 0

    try:
        ticket = fetch_ticket(env, args.timeout)
    except TicketError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return exc.code

    sys.stdout.write(ticket + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
