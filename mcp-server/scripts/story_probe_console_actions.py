#!/usr/bin/env python3
"""故事探针：add-video-console-actions 的 3 条场景（控制台本地管理动作面）。

  acc-cvl-console-actions-1   令牌门 + 审片动作：无/错令牌 403；坏 JSON/缺字段 400；POST review 打回
                              → produced + issues 落库；通过 → reviewed + reviewer=operator；未知 id 404；
                              再通过 → invalid_status；页面注入会话令牌且含动作按钮文案
  acc-cvl-console-actions-2   回复审批/记录：注入 transport 后 POST reply/approve → sent、platform_reply_id
                              落 reply_log 审计、线程 replied；POST reply/record ignored → 线程 ignored；
                              非法 outcome → ok=false；未知线程 404
  acc-cvl-console-actions-3   平台健康动作：连续失败 3 次 paused → POST platforms/reset 恢复 healthy 并记
                              last_reset_by；注入探针 driver → POST platforms/probe 成功写 last_probe_result；
                              未知平台 404

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_console_actions.py <scenario-id | all>
"""

import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-console-actions-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, platform_health, reply  # noqa: E402
from mcp_server.db import database  # noqa: E402

SCENARIOS = (
    "acc-cvl-console-actions-1",
    "acc-cvl-console-actions-2",
    "acc-cvl-console-actions-3",
)
TOKEN = "probe-console-token"
XHS_URL = "https://example.invalid/p/1"


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=400):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _fresh(tmp):
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    downloads = tmp / "downloads"
    downloads.mkdir()
    cookies = tmp / "cookies"
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_DOWNLOADS_DIR"] = str(downloads)
    os.environ["VAAS_COOKIE_DIR"] = str(cookies)
    os.environ.pop("VAAS_PLATFORM_ADAPTERS", None)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    reply.set_transport(None)
    platform_health.set_probe_driver(None)

    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-pro", "pro-slug", "探针待审成片", "produced",
             "2026-12-28T02:00:00+00:00", "2026-12-29T06:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-pub", "pub-slug", "探针已发内容", "published",
             "2026-12-28T01:00:00+00:00", "2026-12-29T05:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
            ("a-1", "pub-slug", "video", "published"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status, published_at, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("a-1", "xiaohongshu", XHS_URL, "uploaded",
             "2026-12-29T12:00:00+00:00", "2026-12-29T12:00:00+00:00"),
        )
        for tid, cid, text, status in (
            ("t-1", "c1", "怎么买", "pending_review"),
            ("t-2", "c2", "广告", "escalated"),
        ):
            conn.execute(
                "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
                " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (tid, "i-pub", "xiaohongshu", cid, "u1", text, "intent", "pos",
                 "2026-12-29T13:00:00+00:00", "2026-12-29T13:00:00+00:00", status),
            )
        conn.execute(
            "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by,"
            " sent_at) VALUES (?,?,?,?,?,?)",
            ("t-1", "out", "私信聊", "engager", None, None),
        )
        conn.commit()
    finally:
        conn.close()
    return {"tmp": tmp, "db": db, "downloads": downloads, "cookies": cookies}


class _Server:
    def __init__(self, env, token=TOKEN):
        self.srv = console_server.create_console_server(
            db_path=env["db"], downloads_root=env["downloads"], port=0, token=token
        )
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)
        return False

    def request(self, method, path, payload=None, token=TOKEN, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        headers = {}
        body = None
        if raw is not None:
            body = raw
            headers["Content-Type"] = "application/json"
        elif payload is not None:
            body = json.dumps(payload)
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["X-VAAS-Console-Token"] = token
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        conn.close()
        try:
            parsed = json.loads(data) if data else None
        except Exception:  # noqa: BLE001
            parsed = data.decode("utf-8", errors="replace")
        return status, parsed

    def get_json(self, path):
        return self.request("GET", path, token=None)

    def post(self, path, payload, token=TOKEN):
        return self.request("POST", path, payload=payload, token=token)


def _item_status(db, item_id):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(
            "SELECT status, review FROM content_items WHERE id = ?", (item_id,)
        ).fetchone()
    finally:
        conn.close()


def probe_1(tmp):
    """acc-cvl-console-actions-1：令牌门、错误码与审片动作。"""
    env = _fresh(tmp)
    with _Server(env) as cli:
        status, data = cli.request("POST", "/api/content/review",
                                   {"item": "i-pro", "passed": True}, token=None)
        check(status == 403 and data == {"error": "forbidden"}, f"缺令牌应 403：{status} {_short(data)}")
        status, data = cli.request("POST", "/api/content/review",
                                   {"item": "i-pro", "passed": True}, token="wrong")
        check(status == 403 and data == {"error": "forbidden"}, f"错令牌应 403：{status} {_short(data)}")
        status, data = cli.request("POST", "/api/content/review", raw="{bad")
        check(status == 400 and data == {"error": "invalid_body"}, f"坏 JSON 应 400：{status} {_short(data)}")
        status, data = cli.post("/api/content/review", {"item": "i-pro"})
        check(status == 400 and data == {"error": "invalid_body"}, f"缺 passed 应 400：{status} {_short(data)}")
        status, data = cli.post("/api/content/board", {})
        check(status == 405 and data == {"error": "method_not_allowed"},
              f"读路由 POST 应 405：{status} {_short(data)}")
        status, data = cli.request("GET", "/api/content/review", token=None)
        check(status == 405 and data == {"error": "method_not_allowed"},
              f"写路由 GET 应 405：{status} {_short(data)}")

        # 打回：状态不变、issues 落库
        status, data = cli.post("/api/content/review", {
            "item": "i-pro", "passed": False, "issues": ["字幕错字"], "reviewer": "operator",
        })
        check(status == 200 and data.get("ok") is True and data.get("status") == "produced",
              f"打回应 ok 且保持 produced：{status} {_short(data)}")
        row = _item_status(env["db"], "i-pro")
        review = json.loads(row[1])
        check(row[0] == "produced" and review["passed"] is False and review["issues"] == ["字幕错字"],
              f"打回结论未落库：{row}")

        # 通过：推进 reviewed，reviewer=operator
        status, data = cli.post("/api/content/review", {
            "item": "pro-slug", "passed": True, "reviewer": "operator",
            "checks": {"copyright": True, "captions": True, "claims": True,
                       "platform_policy": True},
        })
        check(status == 200 and data.get("ok") is True and data.get("status") == "reviewed",
              f"通过应推 reviewed：{status} {_short(data)}")
        row = _item_status(env["db"], "i-pro")
        review = json.loads(row[1])
        check(row[0] == "reviewed" and review["reviewer"] == "operator" and review["passed"] is True,
              f"通过结论未落库：{row}")
        status, view = cli.get_json("/api/content/item/i-pro")
        check(status == 200 and view["item"]["status"] == "reviewed"
              and view["review"]["reviewer"] == "operator",
              f"详情应反映审片结果：{_short(view)}")

        status, data = cli.post("/api/content/review", {"item": "nope", "passed": True})
        check(status == 404 and data.get("error") == "not_found",
              f"未知 id 应 404：{status} {_short(data)}")
        status, data = cli.post("/api/content/review", {"item": "i-pro", "passed": True})
        check(status == 200 and data.get("ok") is False and data.get("error") == "invalid_status",
              f"重复通过应 invalid_status：{status} {_short(data)}")

        # 页面注入令牌（占位符不再出现），含动作按钮文案
        status, html = cli.get_json("/")
        check(status == 200 and f'content="{TOKEN}"' in html,
              f"页面应注入会话令牌：{status}")
        check("__VAAS_CONSOLE_TOKEN__" not in html, "页面不应残留令牌占位符")
        for needle in ("通过审片", "打回", "批准发送", "干跑探针", "解除熔断"):
            check(needle in html, f"页面缺动作文案：{needle}")


def probe_2(tmp):
    """acc-cvl-console-actions-2：回复批准发送与记录处置。"""
    env = _fresh(tmp)
    calls = []

    def fake_transport(platform, post_url, platform_comment_id, text, *, timeout=30):
        calls.append((platform, post_url, platform_comment_id, text))
        return {"platform_reply_id": "r-900", "via": "fake"}

    reply.set_transport(fake_transport)
    try:
        with _Server(env) as cli:
            status, data = cli.post("/api/content/reply/approve", {
                "thread_id": "t-1", "approved_by": "operator",
            })
            check(status == 200 and data.get("ok") is True and data.get("sent") is True,
                  f"批准发送应成功：{status} {_short(data)}")
            check(data.get("thread_status") == "replied" and data.get("platform_reply_id") == "r-900",
                  f"回执字段不对：{_short(data)}")
            check(calls == [("xiaohongshu", XHS_URL, "c1", "私信聊")],
                  f"transport 入参不对：{calls}")
            conn = sqlite3.connect(str(env["db"]))
            try:
                row = conn.execute(
                    "SELECT status FROM comment_threads WHERE id = ?", ("t-1",)
                ).fetchone()
                msg = conn.execute(
                    "SELECT sent_at, approved_by FROM comment_messages"
                    " WHERE thread_id = ? AND direction = 'out'", ("t-1",)
                ).fetchone()
                logs = conn.execute(
                    "SELECT COUNT(*) FROM reply_log WHERE thread_id = ? AND action = 'sent'",
                    ("t-1",),
                ).fetchone()[0]
            finally:
                conn.close()
            check(row[0] == "replied" and msg[0] is not None and msg[1] == "operator",
                  f"发送结果未落库：{row} {msg}")
            check(logs == 1, f"应写 sent 审计：{logs}")

            status, data = cli.post("/api/content/reply/record", {
                "thread_id": "t-2", "outcome": "ignored", "note": "广告不处理",
            })
            check(status == 200 and data.get("ok") is True and data.get("status") == "ignored",
                  f"记录 ignored 应成功：{status} {_short(data)}")
            conn = sqlite3.connect(str(env["db"]))
            try:
                st = conn.execute(
                    "SELECT status FROM comment_threads WHERE id = ?", ("t-2",)
                ).fetchone()[0]
            finally:
                conn.close()
            check(st == "ignored", f"线程状态应为 ignored：{st}")

            status, data = cli.post("/api/content/reply/record", {
                "thread_id": "t-1", "outcome": "bogus",
            })
            check(status == 200 and data.get("ok") is False and data.get("error") == "invalid_outcome",
                  f"非法 outcome 应 ok=false：{status} {_short(data)}")
            status, data = cli.post("/api/content/reply/approve", {"thread_id": "nope"})
            check(status == 404 and data.get("error") == "not_found",
                  f"未知线程应 404：{status} {_short(data)}")
            status, data = cli.request("POST", "/api/content/reply/approve",
                                       {"thread_id": "t-1"}, token=None)
            check(status == 403 and data == {"error": "forbidden"},
                  f"回复写路由缺令牌应 403：{status} {_short(data)}")
    finally:
        reply.set_transport(None)


def probe_3(tmp):
    """acc-cvl-console-actions-3：平台复位与干跑探针动作。"""
    env = _fresh(tmp)
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "api_changed", "boom")
    check(platform_health.get_state("xiaohongshu")["status"] == "paused", "前置应已 paused")
    try:
        with _Server(env) as cli:
            status, data = cli.post("/api/content/platforms/reset", {
                "platform": "xiaohongshu", "by": "operator",
            })
            check(status == 200 and data.get("ok") is True and data.get("status") == "healthy"
                  and data.get("consecutive_failures") == 0
                  and data.get("last_reset_by") == "operator",
                  f"reset 应恢复 healthy：{status} {_short(data)}")
            status, data = cli.post("/api/content/platforms/reset", {"platform": "weibo"})
            check(status == 404 and data.get("error") == "unknown_platform",
                  f"未知平台 reset 应 404：{status} {_short(data)}")

            account_dir = env["cookies"] / "xiaohongshu_uploader"
            account_dir.mkdir(parents=True, exist_ok=True)
            (account_dir / "account.json").write_text(json.dumps({
                "cookies": [{"name": "web_session", "value": "probe-v1",
                             "domain": ".xiaohongshu.com", "path": "/",
                             "expires": 4102444800}],
            }), encoding="utf-8")

            probe_calls = []

            def fake_probe(platform, url, *, cookies, timeout, profile):
                probe_calls.append((platform, url))
                return {"comments_seen": 2, "steps": {
                    "cookie": "ok", "comment_api": "ok", "comment_node": "ok",
                    "reply_button": "ok", "reply_input": "ok",
                }}

            platform_health.set_probe_driver(fake_probe)
            status, data = cli.post("/api/content/platforms/probe", {
                "platform": "xiaohongshu", "url": XHS_URL,
            })
            check(status == 200 and data.get("ok") is True,
                  f"探针应成功：{status} {_short(data)}")
            check(data.get("platform") == "xiaohongshu"
                  and data["probe"]["steps"]["reply_input"] == "ok"
                  and data["probe"]["comments_seen"] == 2,
                  f"探针返回不对：{_short(data)}")
            check(probe_calls == [("xiaohongshu", XHS_URL)], f"探针 driver 入参不对：{probe_calls}")
            st = platform_health.get_state("xiaohongshu")
            check(st["status"] == "healthy" and st["last_probe_result"]["ok"] is True,
                  f"探针结果应落库：{_short(st)}")

            status, data = cli.post("/api/content/platforms/probe", {"platform": "weibo"})
            check(status == 404 and data.get("error") == "unknown_platform",
                  f"未知平台 probe 应 404：{status} {_short(data)}")
    finally:
        platform_health.set_probe_driver(None)


_PROBES = {
    "acc-cvl-console-actions-1": probe_1,
    "acc-cvl-console-actions-2": probe_2,
    "acc-cvl-console-actions-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_console_actions.py <acc-cvl-console-actions-* | all>", file=sys.stderr)
        return 2
    arg = argv[1]
    if arg == "all":
        targets = list(SCENARIOS)
    elif arg in SCENARIOS:
        targets = [arg]
    else:
        print(f"未知场景: {arg}", file=sys.stderr)
        return 2

    ok = True
    for sid in targets:
        try:
            with tempfile.TemporaryDirectory(prefix=f"probe-{sid}-") as tmp:
                _PROBES[sid](tmp)
            print(f"PROBE OK {sid}")
        except ProbeFail as exc:
            ok = False
            print(f"PROBE FAIL {sid}: {exc}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"PROBE FAIL {sid}: {type(exc).__name__}: {exc}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))