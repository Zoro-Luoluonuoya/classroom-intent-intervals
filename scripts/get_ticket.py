#!/usr/bin/env python3
"""获取 ASR 握手用 ticket，向 stdout 打印一次性 ticket。

协议来源（已核实，非猜测）：
  - `seewo-ai-open-sdk` 的 `auth/AiOpenAuthApi.getTicket()`：
    POST {authHost}/api/v1/ticket/access，空 body；
    sign = md5("appId={appId}&appSecret={appSecret}&timestamp={ms}")（小写 16 进制）；
    请求头 x-open-sign / x-open-timestamp / x-open-appId / x-open-userId。
  - SWQA 接口页（api/14277/interface/76849）：
    返回体为 {code, subCode, body:{ticket, expireTime, expireAt, createTimestamp}, message, subMessage}；
    ticket 有效期 5 秒、用户级、每次重新生成、旧 ticket 不受影响；
    请求 timestamp 允许多大偏差——5 分钟内有效。

设计约束：
  - ticket 有效期 5 秒，不能缓存、不能写死在 .env 里当常量用；
  - 每次新建 WebSocket 连接前都要重新调用本脚本；
  - stdout 只输出 ticket 一行（便于被 SEEWO_TICKET_HELPER 直接消费），
    所有诊断信息走 stderr，凭据永不打印。

两种取票方式：
  native  —— 走开放平台官方鉴权（推荐，需要 app_id + app_secret + user_id）
  generic —— 走任意 HTTP 接口，URL/头/体/字段全部由配置描述（默认兼容老配置）

用法：
    python3 scripts/get_ticket.py              # 取 ticket，stdout 输出
    python3 scripts/get_ticket.py --check      # 只检查配置完整性，不发请求
    python3 scripts/get_ticket.py --show-request  # 打印将要发送的请求（脱敏）
    python3 scripts/get_ticket.py --mode native   # 强制用官方鉴权

配置读取项目根目录 .env；进程环境变量优先于 .env。
填了 SEEWO_TICKET_API_URL 走 generic，否则走 native。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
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

# 官方鉴权域名（2026-11-10 官方「请求和鉴权地址」表）：
#   内网测试环境、线上正式环境统一用 https://openapi.seewo.com
#   海外环境用 https://ai-open.r302.cc
AUTH_HOSTS = {
    "prod": "https://openapi.seewo.com",
    "test": "https://openapi.seewo.com",
    "overseas": "https://ai-open.r302.cc",
}
TICKET_PATH = "/api/v1/ticket/access"
SUCCESS_CODE = "200"
# 明显是占位符的 userId：不报错（握手不校验），但要提醒别带进正式跑批
PLACEHOLDER_USER_IDS = {"probe-uid", "test", "demo", "todo", "xxx", "uid", "0"}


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
            if value and value[:1] in "\"'":
                end = value.find(value[0], 1)
                if end != -1:
                    value = value[1:end]
            else:
                for marker in (" #", "\t#"):
                    if marker in value:
                        value = value.split(marker, 1)[0].rstrip()
                        break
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


def md5_hex(text: str) -> str:
    """小写 16 进制 MD5，与 SDK 的 md5Encode(..., uppercase=false) 一致。"""
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def resolve_mode(env: dict[str, str], forced: str | None = None) -> str:
    if forced and forced != "auto":
        return forced
    return "generic" if env.get("SEEWO_TICKET_API_URL", "").strip() else "native"


def resolve_ticket_url(env: dict[str, str]) -> str:
    """native 模式的目标地址：优先显式 AUTH_HOST，否则按环境标识取默认域名。"""
    host = env.get("SEEWO_AUTH_HOST", "").strip()
    if not host:
        key = env.get("SEEWO_ASR_ENV", "prod").strip().lower() or "prod"
        host = AUTH_HOSTS.get(key, AUTH_HOSTS["prod"])
    path = env.get("SEEWO_TICKET_API_PATH", "").strip() or TICKET_PATH
    return host.rstrip("/") + ("" if path.startswith("/") else "/") + path


def build_native_request(env: dict[str, str], timestamp: int | None = None) -> tuple[str, str, dict[str, str], bytes | None]:
    """按官方鉴权规则构造请求。timestamp 可注入，便于测试复算签名。"""
    ts = int(time.time() * 1000) if timestamp is None else int(timestamp)
    app_id = env.get("SEEWO_APP_ID", "").strip()
    app_secret = env.get("SEEWO_APP_SECRET", "").strip()
    user_id = env.get("SEEWO_USER_ID", "").strip()

    sign = md5_hex(f"appId={app_id}&appSecret={app_secret}&timestamp={ts}")
    headers = {
        "Content-Type": "application/json",
        "x-open-sign": sign,
        "x-open-timestamp": str(ts),
        "x-open-appId": app_id,
        "x-open-userId": user_id,
    }
    return resolve_ticket_url(env), "POST", headers, None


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


def check_config(env: dict[str, str], mode: str) -> list[str]:
    """返回缺失项说明；空列表代表可以发请求。"""
    problems = []
    for key in ("SEEWO_APP_ID", "SEEWO_USER_ID"):
        if not env.get(key, "").strip():
            problems.append(f"{key} 为空：这是开放平台发放的账号值，必须填，不能编造")
    user_id = env.get("SEEWO_USER_ID", "").strip()
    if user_id and user_id.lower() in PLACEHOLDER_USER_IDS:
        print(
            f"[提醒] SEEWO_USER_ID 仍是占位值 {user_id!r}：握手不校验它，能跑通；"
            "但用量归属和限流维度会挂在这个假值上，正式跑批前请换成真实希沃 UID",
            file=sys.stderr,
        )
    if mode == "native":
        if not env.get("SEEWO_APP_SECRET", "").strip():
            problems.append(
                "SEEWO_APP_SECRET 为空：官方鉴权的 sign = "
                "md5('appId=..&appSecret=..&timestamp=..')，没有 appSecret 算不出签名"
            )
    else:
        if not env.get("SEEWO_TICKET_API_URL", "").strip():
            problems.append("SEEWO_TICKET_API_URL 为空（generic 模式必需）")
    return problems


def mask_request(url: str, headers: dict[str, str], payload: bytes | None, env: dict[str, str]) -> str:
    """脱敏展示：密钥类 env 值 + 认证类 header 值一律替换为 ***。"""
    secrets = {
        env.get(key, "").strip()
        for key in ("SEEWO_APP_SECRET", "SEEWO_APP_KEY")
        if env.get(key, "").strip()
    }
    for key, value in headers.items():
        if value and any(tag in key.lower() for tag in ("secret", "token", "auth", "key", "sign")):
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


def http_json(url: str, method: str, headers: dict[str, str], payload: bytes | None, timeout: float) -> object:
    request = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        hint = ""
        if exc.code in (401, 403):
            hint = "（签名或凭据不对：检查 appId/appSecret 是否配对、时间戳是否为毫秒、系统时钟是否偏差过大）"
        raise TicketError(f"ticket 接口返回 HTTP {exc.code}{hint}：{detail}", EXIT_HTTP)
    except urllib.error.URLError as exc:
        raise TicketError(f"ticket 接口不可达：{exc.reason}", EXIT_HTTP)

    if status >= 300:
        raise TicketError(f"ticket 接口返回 HTTP {status}", EXIT_HTTP)

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise TicketError(f"ticket 接口返回的不是 JSON（前 200 字符）：{raw[:200]}", EXIT_PARSE)


def extract_ticket(payload_obj: object, env: dict[str, str], mode: str) -> str:
    if mode == "native":
        if not isinstance(payload_obj, dict):
            raise TicketError("native 模式响应不是 JSON 对象", EXIT_PARSE)
        code = str(payload_obj.get("code", "")).strip()
        if code != SUCCESS_CODE:
            detail = payload_obj.get("subMessage") or payload_obj.get("message") or ""
            sub = payload_obj.get("subCode") or ""
            raise TicketError(
                f"鉴权失败：code={code or '(缺失)'}"
                + (f", subCode={sub}" if sub else "")
                + (f", message={detail}" if detail else ""),
                EXIT_HTTP,
            )
        field = env.get("SEEWO_TICKET_RESPONSE_FIELD", "").strip() or "body.ticket"
        # 兼容旧配置：generic 时代默认值就是 "ticket"，直接拿去查官方返回体必然扑空
        if "." not in field:
            field = "body." + field
            print(f"[提示] native 模式的 ticket 位于 body 下，已按 {field} 取值", file=sys.stderr)
    else:
        field = env.get("SEEWO_TICKET_RESPONSE_FIELD", "ticket").strip() or "ticket"

    value = dig(payload_obj, field)
    ticket = str(value).strip()
    if not ticket:
        raise TicketError(f"响应字段 {field} 为空", EXIT_PARSE)
    if "\n" in ticket or " " in ticket:
        raise TicketError(f"响应字段 {field} 含空白字符，可能取错了字段：{ticket[:20]}...", EXIT_PARSE)
    return ticket


def fetch_ticket(env: dict[str, str], timeout: float, mode: str) -> str:
    if mode == "native":
        url, method, headers, payload = build_native_request(env)
    else:
        url, method, headers, payload = build_request(env)
    payload_obj = http_json(url, method, headers, payload, timeout)
    return extract_ticket(payload_obj, env, mode)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="获取 ASR 握手 ticket（stdout 只输出 ticket）")
    parser.add_argument("--check", action="store_true", help="只校验配置，不发请求")
    parser.add_argument("--show-request", action="store_true", help="打印将要发送的请求（脱敏）")
    parser.add_argument("--timeout", type=float, default=8.0, help="HTTP 超时秒数，默认 8")
    parser.add_argument(
        "--mode",
        choices=("auto", "native", "generic"),
        default="auto",
        help="auto（默认）：配了 SEEWO_TICKET_API_URL 走 generic，否则 native",
    )
    args = parser.parse_args(argv)

    env = load_env()
    mode = resolve_mode(env, args.mode)
    problems = check_config(env, mode)
    if problems:
        for item in problems:
            print(f"[配置缺失] {item}", file=sys.stderr)
        print("先补齐 .env 再重试；.env 模板见 .env.example", file=sys.stderr)
        return EXIT_CONFIG

    if args.check:
        target = resolve_ticket_url(env) if mode == "native" else env.get("SEEWO_TICKET_API_URL", "")
        print(f"[ok] 模式={mode}，目标={target}", file=sys.stderr)
        return 0

    if args.show_request:
        if mode == "native":
            url, method, headers, payload = build_native_request(env)
        else:
            url, method, headers, payload = build_request(env)
        print(f"mode: {mode}\nmethod: {method}\n{mask_request(url, headers, payload, env)}", file=sys.stderr)
        return 0

    try:
        ticket = fetch_ticket(env, args.timeout, mode)
    except TicketError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return exc.code

    sys.stdout.write(ticket + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
