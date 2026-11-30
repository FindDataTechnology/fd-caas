#!/usr/bin/env python3
"""内容链探针：客户能不能经网关生成并取回一份真内容。

链：M2M → 统一网关 MCP（initialize → tools/list → generate_voice）
    → 资产（asset id）→ 签名 download_url → 匿名取件 → 校真字节。

实测约束（2026-12-01，openspec: electrify-caas-content-chain）：
- hosted 面 24 工具、publish_* 不注册；生成类工具是商业计价，故探针只调
  最便宜的 `generate_voice`（¥0.00003/字符），硬上限 100 字符；
- 签名 URL 的凭据在 query 里——绝不打印完整 URL，只打印 host 与状态码；
- 证据取上游原生返回：asset id 与字节都来自上游响应，本脚本不拼常量。

四态退出码（与 chain-electrification 对齐）：
  0 ok              生成成功、资产可取、匿名取回真音频字节
  1 violation       链上真实断点（生成报错/无资产/取件失败/空字节/魔数不符）
  2 cannot-judge    鉴权失败、网络不可达、额度耗尽、参数问题
  3 not-electrified tools/list 里没有 generate_voice（工具面缺失）

用法：
  # 网关 + M2M（凭据从环境变量，或回落到集群 secret fd-prod/demo-readiness-m2m）
  VAAS_M2M_CLIENT_ID=... VAAS_M2M_CLIENT_SECRET=... python3 probe_content_chain.py
  # 直连节点（静态 bearer）
  VAAS_PROBE_BASE=http://100.64.0.17:30950 VAAS_PROBE_TOKEN=... python3 probe_content_chain.py
  # 判据自证（不联网）
  python3 probe_content_chain.py --self-test
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

LOGTO = os.environ.get("VAAS_LOGTO", "https://auth.finddatatech.cloud").rstrip("/")
GATEWAY = os.environ.get("VAAS_GATEWAY", "https://mcp.finddatatech.cloud").rstrip("/")
RESOURCE = os.environ.get("VAAS_M2M_RESOURCE", "https://mcp.finddatatech.cloud/api")
SCOPE = os.environ.get("VAAS_M2M_SCOPE", "gateway:access")
SERVER = os.environ.get("VAAS_SERVER", "vaas-wanxing")
DIRECT_BASE = os.environ.get("VAAS_PROBE_BASE", "").strip()
STATIC_TOKEN = os.environ.get("VAAS_PROBE_TOKEN", "").strip()
TIMEOUT = float(os.environ.get("VAAS_PROBE_TIMEOUT", "45") or 45)
CHAR_CAP = 100
TEXT = os.environ.get("VAAS_PROBE_TEXT", "内容链探针")
PROTOCOL_VERSION = "2025-06-18"

OK, VIOLATION, CANNOT_JUDGE, NOT_ELECTRIFIED = 0, 1, 2, 3

# 归因取值（稳定字符串，读者/告警按它分类；不要改成自由文本）
AUTH, UNREACHABLE, QUOTA, TOOLS, GENERATE, ASSET_FETCH, BYTES, USAGE, DONE = (
    "gateway-auth", "unreachable", "quota", "tools-list",
    "generate", "asset-fetch", "bytes", "usage", "ok")


def judge(f: dict) -> tuple[int, str, str]:
    """纯函数：facts -> (exit, attribution, detail)。self-test 直接喂它。"""
    if f.get("chars", 0) > CHAR_CAP:
        return CANNOT_JUDGE, USAGE, f"text {f['chars']} chars > cap {CHAR_CAP}"
    auth = f.get("auth")
    if auth in ("denied", "quota", "unreachable"):
        return CANNOT_JUDGE, {"denied": AUTH, "quota": QUOTA,
                              "unreachable": UNREACHABLE}[auth], f"token: {auth}"
    init = f.get("initialize")
    if init == "denied":
        return CANNOT_JUDGE, AUTH, "initialize denied"
    if init == "unreachable":
        return CANNOT_JUDGE, UNREACHABLE, "initialize unreachable"
    if init != "ok":
        return CANNOT_JUDGE, UNREACHABLE, f"initialize: {init}"
    tools = f.get("tools_list")
    if not tools:
        return CANNOT_JUDGE, TOOLS, "tools/list 为空或不可得"
    if "generate_voice" not in tools:
        return NOT_ELECTRIFIED, TOOLS, "tools/list 无 generate_voice"
    gen = f.get("generate")
    if gen == "quota":
        return CANNOT_JUDGE, QUOTA, "generate_voice: quota exhausted"
    if gen != "ok":
        return VIOLATION, GENERATE, f"generate_voice: {gen}"
    if not f.get("asset_id"):
        return VIOLATION, GENERATE, "generate_voice 未返回 asset id"
    if not f.get("has_url"):
        return VIOLATION, ASSET_FETCH, "无签名 download_url（资产面或 VAAS_PUBLIC_URL 缺失）"
    if f.get("fetch_status") != 200:
        return VIOLATION, ASSET_FETCH, f"取件 HTTP {f.get('fetch_status')}"
    if not f.get("bytes_len"):
        return VIOLATION, BYTES, "取件 0 字节"
    if not f.get("magic"):
        return VIOLATION, BYTES, "字节不是音频（魔数不符）"
    return OK, DONE, (f"chars={f['chars']} bytes={f['bytes_len']} kind={f['magic']}")


# ─── 传输层 ────────────────────────────────────────────────────────────────

def _req(url, *, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()
    except Exception as e:  # noqa: BLE001 - 归为不可达，不猜
        raise ConnectionError(f"{type(e).__name__}: {e}") from e


def _cluster_creds() -> dict:
    ns = os.environ.get("VAAS_SECRET_NAMESPACE", "fd-prod")
    name = os.environ.get("VAAS_SECRET_NAME", "demo-readiness-m2m")
    ctx = os.environ.get("FD_KUBE_CONTEXT", "cheap")
    try:
        done = subprocess.run(
            [os.environ.get("KUBECTL", "kubectl"), "--context", ctx, "-n", ns,
             "get", "secret", name, "-o", "json"],
            capture_output=True, text=True, timeout=20)
        if done.returncode != 0:
            return {}
        data = (json.loads(done.stdout) or {}).get("data") or {}
        return {k: base64.b64decode(v).decode("utf-8", "replace")
                for k, v in (("id", data.get("client_id")),
                             ("secret", data.get("client_secret"))) if v}
    except Exception:  # noqa: BLE001
        return {}


def get_token() -> tuple[str, str]:
    """返回 (token, fact)。fact ∈ ok/denied/quota/unreachable。"""
    if STATIC_TOKEN:
        return STATIC_TOKEN, "ok"
    creds = {"id": os.environ.get("VAAS_M2M_CLIENT_ID", ""),
             "secret": os.environ.get("VAAS_M2M_CLIENT_SECRET", "")}
    if not (creds["id"] and creds["secret"]):
        creds = _cluster_creds()
    if not (creds.get("id") and creds.get("secret")):
        return "", "denied"
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials", "client_id": creds["id"],
        "client_secret": creds["secret"], "resource": RESOURCE, "scope": SCOPE,
    }).encode()
    try:
        status, _, raw = _req(f"{LOGTO}/oidc/token", data=body, method="POST",
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
    except ConnectionError:
        return "", "unreachable"
    if status in (401, 403):
        return "", "denied"
    if status != 200:
        return "", "unreachable"
    tok = (json.loads(raw or b"{}") or {}).get("access_token")
    return (tok, "ok") if tok else ("", "denied")


def _endpoint() -> str:
    if DIRECT_BASE:
        base = DIRECT_BASE.rstrip("/")
        # VAAS_MCP_URL 已含 /mcp（如 http://100.64.0.17:30950/mcp）
        return base if base.endswith("/mcp") else base + "/mcp"
    return f"{GATEWAY}/{SERVER}/"


def _rpc(token: str, method: str, params=None, rid: int = 1, sid: str | None = None):
    body = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"}
    user = os.environ.get("VAAS_PROBE_USER", "").strip()
    if user:
        hdrs["X-Forwarded-User"] = user
    if sid:
        hdrs["Mcp-Session-Id"] = sid
        hdrs["MCP-Protocol-Version"] = PROTOCOL_VERSION
    status, rh, raw = _req(_endpoint(), data=json.dumps(body).encode(),
                           headers=hdrs, method="POST")
    new_sid = rh.get("Mcp-Session-Id") or rh.get("mcp-session-id") or sid
    return status, new_sid, _parse_rpc(raw, rid), raw


def _parse_rpc(raw: bytes, rid: int) -> dict:
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return {}
    msgs = [json.loads(text)] if text.startswith("{") else []
    if not msgs:
        for line in text.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data:
                    try:
                        msgs.append(json.loads(data))
                    except json.JSONDecodeError:
                        pass
    for m in msgs:
        if m.get("id") == rid and ("result" in m or "error" in m):
            return m
    return {}


def _payload(resp: dict) -> dict:
    """工具结果 → dict：优先 structuredContent，否则拼 content[].text 后解析。"""
    res = resp.get("result") or {}
    if isinstance(res.get("structuredContent"), dict):
        return res["structuredContent"]
    text = "".join((c.get("text") or "") for c in (res.get("content") or [])
                   if isinstance(c, dict))
    try:
        doc = json.loads(text)
        return doc if isinstance(doc, dict) else {"value": doc}
    except (json.JSONDecodeError, TypeError):
        return {}


def _find_key(obj, names):
    if isinstance(obj, dict):
        for n in names:
            if isinstance(obj.get(n), str) and obj[n]:
                return obj[n]
        for v in obj.values():
            got = _find_key(v, names)
            if got:
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = _find_key(v, names)
            if got:
                return got
    return None


def _error_text(resp: dict, raw: bytes) -> str:
    err = resp.get("error")
    if isinstance(err, dict):
        return f"{err.get('code')}: {err.get('message')}"
    res = resp.get("result") or {}
    if res.get("isError"):
        return "".join((c.get("text") or "") for c in (res.get("content") or [])
                       if isinstance(c, dict)) or "isError"
    return raw.decode("utf-8", "replace")[:200]


def _is_quota(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in ("quota", "balance", "insufficient", "额度", "余额", "402"))


def _magic(b: bytes):
    if b[:3] == b"ID3":
        return "mp3-id3"
    if len(b) > 1 and b[0] == 0xFF and (b[1] & 0xE0) == 0xE0:
        return "mp3-frame"
    if b[:4] == b"RIFF" and b[8:12] == b"WAVE":
        return "wav"
    return None


# ─── 主链 ──────────────────────────────────────────────────────────────────

def run() -> tuple[int, str, str]:
    facts: dict = {"chars": len(TEXT)}
    if facts["chars"] > CHAR_CAP:
        return judge(facts)

    def say(msg: str) -> None:
        print(f"[probe] {msg}", flush=True)

    token, facts["auth"] = get_token()
    if facts["auth"] != "ok":
        return judge(facts)
    say(f"endpoint={_endpoint()} auth=m2m")

    try:
        status, sid, resp, raw = _rpc(token, "initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "caas-content-chain-probe", "version": "1.0"}})
        ok = status == 200 and "result" in resp
        facts["initialize"] = "ok" if ok else (
            "denied" if status in (401, 403) else "error")
        if not ok:
            say(f"initialize HTTP {status}: {_error_text(resp, raw)}")
            return judge(facts)
        if sid:
            _rpc(token, "notifications/initialized", sid=sid)

        status, sid, resp, raw = _rpc(token, "tools/list", {}, rid=2, sid=sid)
        tools = [t.get("name", "") for t in ((resp.get("result") or {}).get("tools") or [])]
        facts["tools_list"] = tools if status == 200 else None
        if not tools:
            say(f"tools/list HTTP {status}: {_error_text(resp, raw)}")
            return judge(facts)

        day = time.strftime("%Y%m%d", time.gmtime())
        args = {"text": TEXT, "slug": f"chain-probe-{day}",
                "idempotency_key": f"caas-chain-probe-{day}"}
        status, sid, resp, raw = _rpc(token, "tools/call", {
            "name": "generate_voice", "arguments": args}, rid=3, sid=sid)
        if status != 200 or (resp.get("result") or {}).get("isError") or resp.get("error"):
            text = _error_text(resp, raw)
            facts["generate"] = "quota" if _is_quota(text) else "error"
            say(f"generate_voice HTTP {status}: {text}")
            return judge(facts)
        payload = _payload(resp)
        asset_id = _find_key(payload, ("asset_id", "id"))
        url = _find_key(payload, ("download_url",))
        facts["generate"] = "ok"
        facts["asset_id"] = asset_id
        say(f"generate_voice ok asset={asset_id or 'none'} chars={facts['chars']}")

        if asset_id and not url:
            status, sid, resp, raw = _rpc(token, "tools/call", {
                "name": "assets_get", "arguments": {"id": asset_id}}, rid=4, sid=sid)
            url = _find_key(_payload(resp), ("download_url",))
        facts["has_url"] = bool(url)
        if not url:
            say("assets_get 无 download_url")
            return judge(facts)

        host = urllib.parse.urlsplit(url).hostname or "unknown"
        try:
            fstatus, _, body = _req(url)
        except ConnectionError as e:
            say(f"取件不可达 host={host}: {e}")
            return judge({**facts, "fetch_status": None})
        magic = _magic(body) if fstatus == 200 else None
        say(f"fetch host={host} status={fstatus} bytes={len(body)} kind={magic or 'none'}")
        return judge({**facts, "fetch_status": fstatus,
                      "bytes_len": len(body), "magic": magic})
    except ConnectionError as e:
        say(f"transport: {e}")
        return CANNOT_JUDGE, UNREACHABLE, str(e)


# ─── 负例自证 ──────────────────────────────────────────────────────────────

BASE = {"chars": 5, "auth": "ok", "initialize": "ok",
        "tools_list": ["generate_voice", "assets_get"], "generate": "ok",
        "asset_id": "a1", "has_url": True, "fetch_status": 200,
        "bytes_len": 1024, "magic": "mp3-id3"}

ARMS = [
    ("all green", {}, (OK, DONE)),
    ("over char cap", {"chars": CHAR_CAP + 1}, (CANNOT_JUDGE, USAGE)),
    ("token denied", {"auth": "denied"}, (CANNOT_JUDGE, AUTH)),
    ("token quota", {"auth": "quota"}, (CANNOT_JUDGE, QUOTA)),
    ("token unreachable", {"auth": "unreachable"}, (CANNOT_JUDGE, UNREACHABLE)),
    ("initialize denied", {"initialize": "denied"}, (CANNOT_JUDGE, AUTH)),
    ("initialize unreachable", {"initialize": "unreachable"}, (CANNOT_JUDGE, UNREACHABLE)),
    ("tools list empty", {"tools_list": None}, (CANNOT_JUDGE, TOOLS)),
    ("no generate_voice", {"tools_list": ["assets_get"]}, (NOT_ELECTRIFIED, TOOLS)),
    ("generate error", {"generate": "error"}, (VIOLATION, GENERATE)),
    ("generate quota", {"generate": "quota"}, (CANNOT_JUDGE, QUOTA)),
    ("no asset id", {"asset_id": None}, (VIOLATION, GENERATE)),
    ("no download url", {"has_url": False}, (VIOLATION, ASSET_FETCH)),
    ("fetch 403", {"fetch_status": 403}, (VIOLATION, ASSET_FETCH)),
    ("zero bytes", {"bytes_len": 0}, (VIOLATION, BYTES)),
    ("bad magic", {"magic": None}, (VIOLATION, BYTES)),
]


def self_test() -> int:
    failures = []
    for name, over, want in ARMS:
        got = judge({**BASE, **over})
        ok = (got[0], got[1]) == want
        print(f"[{'ok' if ok else 'FAIL'}] {name}: exit {got[0]} {got[1]}")
        if not ok:
            failures.append((name, want, got))
    # 判据改动必须只红在对应臂：逐条把 judge 的关键分支改坏，确认对不上
    print(f"\n{len(ARMS) - len(failures)}/{len(ARMS)} arms ok")
    return 0 if not failures else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    code, attr, detail = run()
    print(f"[probe] verdict={attr} detail={detail}")
    sys.exit(code)
