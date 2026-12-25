#!/usr/bin/env python3
"""故事探针：add-video-reply-send 的 2 条场景（评论回复真实发送适配器）。

  acc-cvl-reply-send-1   默认 transport 走 reply_send：fixture cookie + 注入 fake driver →
                         engagement_reply 成功、线程 replied、reply_log 有 sent、driver 参数正确
  acc-cvl-reply-send-2   失败面：driver 报 comment_not_found → 结构化失败 + failed 审计 + 线程/草稿不动；
                         空 cookie 目录 → login_required 且 driver 零调用

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_reply_send.py <scenario-id | all>
"""

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-reply-send-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import reply, reply_send  # noqa: E402
from mcp_server.content_loop.reply_send import ReplySendError  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-reply-send-1", "acc-cvl-reply-send-2")

XHS_URL = "https://www.xiaohongshu.com/explore/probe-reply-send"

BASE_POLICY = {
    "always_review": True,
    "auto_ok_categories": [],
    "never_reply_categories": ["spam", "negative"],
    "lead_categories": ["consult", "intent"],
    "rate_limit": {"per_hour": 10},
    "quiet_hours": None,
}


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=400):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _write_cookies(cookie_dir, platform="xiaohongshu"):
    cookie_dir = Path(cookie_dir)
    d = cookie_dir / f"{platform}_uploader"
    d.mkdir(parents=True, exist_ok=True)
    (d / "account.json").write_text(
        json.dumps({"cookies": [{"name": "web_session", "value": "probe-v1",
                                 "domain": ".xiaohongshu.com", "path": "/"}]}),
        encoding="utf-8",
    )
    return cookie_dir


def _fresh(tmp, cookie_dir=None):
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    policy_file = tmp / "policy.json"
    policy_file.write_text(json.dumps(BASE_POLICY, ensure_ascii=False), encoding="utf-8")
    os.environ["VAAS_REPLY_POLICY"] = str(policy_file)
    os.environ["VAAS_COOKIE_DIR"] = str(cookie_dir if cookie_dir is not None else tmp / "empty-cookies")
    reply.set_transport(None)
    reply_send.set_driver(None)
    return db


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _add_post(db, item_id, url=XHS_URL):
    item = tools.content_item_get(item_id)
    slug = item["slug"]
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
                     (f"asset-{slug}", slug, "video", "published"))
        conn.execute("INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
                     (f"asset-{slug}", "xiaohongshu", url, "uploaded"))
        conn.commit()
    finally:
        conn.close()


def _seed_thread(item_id):
    out = tools.engagement_collect(item_id, "xiaohongshu", {"comments": [
        {"platform_comment_id": "c1", "text": "请问这个怎么报名？", "author": "甲"},
    ]})
    check(out.get("ok") is True, f"engagement_collect 应 ok，实际 {_short(out)}")
    threads = tools.engagement_list(content_item_id=item_id, limit=50)["threads"]
    thread = next(t for t in threads if t["platform_comment_id"] == "c1")
    tid = thread["id"]
    check(tools.engagement_classify(tid, "consult")["ok"] is True,
          f"engagement_classify(consult) 应 ok（{tid}）")
    return tid


def probe_reply_send_1(tmp):
    """acc-cvl-reply-send-1：默认 transport 走 reply_send 真实发送（fake driver 验参数与回写）。"""
    cookies = _write_cookies(Path(tmp) / "cookies")
    db = _fresh(tmp, cookie_dir=cookies)
    calls = []

    def fake_driver(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        calls.append({"platform": platform, "post_url": post_url,
                      "platform_comment_id": platform_comment_id, "text": text,
                      "cookies": cookies, "timeout": timeout})
        return {"platform_reply_id": "pr-probe-1"}

    reply_send.set_driver(fake_driver)
    try:
        item = tools.content_item_create(title="探针回复发送", slug="probe-reply-send")
        _add_post(db, item["id"])
        tid = _seed_thread(item["id"])
        draft = tools.engagement_draft(tid, "已经私信你啦")
        check(draft.get("ok") is True and draft.get("message_id"), f"草稿应 ok：{_short(draft)}")
        check(reply.get_transport() is reply._default_transport,
              "reply transport 应为默认 transport（未注入假 transport）")

        out = tools.engagement_reply(tid, message_id=draft["message_id"], approved_by="probe")
        check(out.get("ok") is True and out.get("sent") is True,
              f"默认 transport 应发送成功：{_short(out)}")
        check(out.get("platform_reply_id") == "pr-probe-1",
              f"应带 platform_reply_id=pr-probe-1：{_short(out)}")
        check(out.get("thread_status") == "replied", f"线程应 replied：{_short(out)}")
        check(len(calls) == 1, f"driver 应恰调 1 次，实际 {len(calls)}")
        c = calls[0]
        check(c["platform"] == "xiaohongshu" and c["post_url"] == XHS_URL
              and c["platform_comment_id"] == "c1" and c["text"] == "已经私信你啦",
              f"driver 参数不对：{_short(c)}")
        check(isinstance(c["cookies"], list) and len(c["cookies"]) == 1,
              f"driver 应收到 fixture cookies：{_short(c)}")

        msg = _rows(db, "SELECT sent_at, approved_by, result FROM comment_messages WHERE id=?",
                    (draft["message_id"],))[0]
        check(msg["sent_at"] is not None and msg["approved_by"] == "probe",
              f"草稿应回写 sent_at/approved_by：{_short(msg)}")
        check("pr-probe-1" in (msg["result"] or ""), f"草稿 result 应含 pr-probe-1：{_short(msg)}")
        thread = _rows(db, "SELECT status FROM comment_threads WHERE id=?", (tid,))[0]
        check(thread["status"] == "replied", f"线程应 replied：{_short(thread)}")
        rl = _rows(db, "SELECT * FROM reply_log ORDER BY id")
        check(any(r["action"] == "sent" for r in rl), f"reply_log 应有 sent：{_short(rl)}")
        check(not any("reply_transport_unavailable" in (r["detail"] or "") for r in rl),
              f"不应再出现 reply_transport_unavailable：{_short(rl)}")
    finally:
        reply_send.set_driver(None)
        reply.set_transport(None)


def probe_reply_send_2(tmp):
    """acc-cvl-reply-send-2：comment_not_found 结构化失败；空 cookie → login_required 且 driver 零调用。"""
    cookies = _write_cookies(Path(tmp) / "cookies")
    db = _fresh(tmp, cookie_dir=cookies)
    calls = []

    def not_found_driver(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        calls.append("not_found")
        raise ReplySendError("comment_not_found", "页面里找不到目标评论", {})

    reply_send.set_driver(not_found_driver)
    try:
        item = tools.content_item_create(title="探针回复发送失败面", slug="probe-reply-send-2")
        _add_post(db, item["id"])
        tid = _seed_thread(item["id"])
        draft = tools.engagement_draft(tid, "已经私信你啦")
        out = tools.engagement_reply(tid, message_id=draft["message_id"], approved_by="probe")
        check(out.get("ok") is False and out.get("error") == "comment_not_found",
              f"应返回 comment_not_found：{_short(out)}")
        msg = _rows(db, "SELECT sent_at FROM comment_messages WHERE id=?",
                    (draft["message_id"],))[0]
        check(msg["sent_at"] is None, f"失败时草稿 sent_at 应仍 NULL：{_short(msg)}")
        thread = _rows(db, "SELECT status FROM comment_threads WHERE id=?", (tid,))[0]
        check(thread["status"] == "pending_review",
              f"失败时线程应仍 pending_review：{_short(thread)}")
        failed = _rows(db, "SELECT * FROM reply_log WHERE action='failed'")
        check(failed and "comment_not_found" in failed[-1]["detail"],
              f"reply_log 应有 failed(comment_not_found)：{_short(failed)}")
        check(calls == ["not_found"], f"driver 应被调 1 次，实际 {calls}")

        # 空 cookie 目录：login_required 门先拦，driver 不再调用
        os.environ["VAAS_COOKIE_DIR"] = str(Path(tmp) / "empty-cookies")
        draft2 = tools.engagement_draft(tid, "再试一条")
        checks_before = len(calls)
        out2 = tools.engagement_reply(tid, message_id=draft2["message_id"], approved_by="probe")
        check(out2.get("ok") is False and out2.get("error") == "login_required",
              f"空 cookie 应 login_required：{_short(out2)}")
        check(out2.get("platform") == "xiaohongshu" and out2.get("account_file"),
              f"login_required 应带 platform/account_file：{_short(out2)}")
        check(len(calls) == checks_before, f"login_required 不应调 driver：{calls}")
        msg2 = _rows(db, "SELECT sent_at FROM comment_messages WHERE id=?",
                     (draft2["message_id"],))[0]
        check(msg2["sent_at"] is None, f"login_required 时草稿 sent_at 应 NULL：{_short(msg2)}")
        check(_rows(db, "SELECT * FROM reply_log WHERE action='login_required'"),
              "reply_log 应有 login_required 审计行")
    finally:
        reply_send.set_driver(None)
        reply.set_transport(None)


_PROBES = {
    "acc-cvl-reply-send-1": probe_reply_send_1,
    "acc-cvl-reply-send-2": probe_reply_send_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_reply_send.py <acc-cvl-reply-send-* | all>", file=sys.stderr)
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