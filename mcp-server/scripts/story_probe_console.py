#!/usr/bin/env python3
"""故事探针：caas-video-loop v11 us-cvl-content-console（acc-cvl-console-1..5）。

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_console.py <acc-cvl-console-1..5 | all>

每个场景一个临时目录（临时 sqlite + 临时 downloads），import mcp_server 之前设
VAAS_DB_PATH / VAAS_DOWNLOADS_DIR。HTTP 场景起真服务（port=0，后台线程 + http.client 原样发路径）。
单场景通过打印 `PROBE OK <id>` 退出 0；失败打印 `PROBE FAIL <id>: <原因>` 退出 1；未知参数退出 2。
"""

import http.client
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_TMP_BASE = tempfile.mkdtemp(prefix="probe-console-")
os.environ.setdefault("VAAS_DB_PATH", str(Path(_TMP_BASE) / "base.db"))
os.environ.setdefault("VAAS_DOWNLOADS_DIR", str(Path(_TMP_BASE) / "downloads"))

from mcp_server.content_loop import console, console_server, inbox, state  # noqa: E402
from mcp_server.db import database  # noqa: E402

MP4_BYTES = b"\x00\x00\x00\x20ftypisom" + b"p" * 64
SECRET_BYTES = b"PROBE-SECRET-DO-NOT-LEAK"

SCENARIOS = (
    "acc-cvl-console-1",
    "acc-cvl-console-2",
    "acc-cvl-console-3",
    "acc-cvl-console-4",
    "acc-cvl-console-5",
)


class ProbeFail(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _fresh(tmp):
    tmp = Path(tmp)
    dl = tmp / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    db = tmp / "vaas.db"
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_DOWNLOADS_DIR"] = str(dl)
    database.init_schema(db)
    return db, dl


def _insert_item(conn, item_id, slug, title, status, updated_at, created_at=None,
                 campaign=None, review=None):
    conn.execute(
        "INSERT INTO content_items (id, slug, title, campaign, status, review, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (
            item_id,
            slug,
            title,
            campaign,
            status,
            json.dumps(review, ensure_ascii=False) if review is not None else None,
            created_at or updated_at,
            updated_at,
        ),
    )


def _seed_published(tmp, slug="pub-slug", item_id="i-pub", with_messages=True):
    """成片 + assets + distribution + 2 评论线程 + 消息 + ok 快照 + lesson；返回 (db, dl, mp4)。"""
    db, dl = _fresh(tmp)
    mp4 = dl / "video" / slug / f"{slug}.mp4"
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(MP4_BYTES)

    conn = database.get_connection()
    try:
        _insert_item(
            conn, item_id, slug, "Probe Published", "published",
            "2026-12-29T05:00:00+00:00", created_at="2026-12-28T01:00:00+00:00",
            campaign="c1",
            review={"passed": True, "reviewer": "rv",
                    "reviewed_at": "2026-12-29T10:00:00+00:00", "issues": []},
        )
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title, file_path, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("a-1", slug, "video", "rendered", "成片", str(mp4),
             "2026-12-29T04:00:00+00:00", "2026-12-29T04:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status, published_at, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("a-1", "xiaohongshu", "https://example.invalid/p/1", "uploaded",
             "2026-12-29T12:00:00+00:00", "2026-12-29T12:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-1", item_id, "xiaohongshu", "c1", "u1", "怎么买", "intent", "pos",
             "2026-12-29T13:00:00+00:00", "2026-12-29T13:00:00+00:00", "pending_review"),
        )
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-2", item_id, "xiaohongshu", "c2", "u2", "投诉", "complaint", "neg",
             "2026-12-29T14:00:00+00:00", "2026-12-29T14:00:00+00:00", "escalated"),
        )
        if with_messages:
            conn.execute(
                "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by, sent_at)"
                " VALUES (?,?,?,?,?,?)",
                ("t-1", "out", "私信聊", "engager", None, None),
            )
            conn.execute(
                "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by, sent_at)"
                " VALUES (?,?,?,?,?,?)",
                ("t-1", "in", "原评论", None, None, "2026-12-29T13:00:00+00:00"),
            )
        conn.execute(
            "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
            " VALUES (?,?,?,?,?)",
            (item_id, "xiaohongshu", "2026-12-29T03:00:00+00:00", "manual:test",
             json.dumps({"status": "ok",
                         "metrics": {"views": 1000, "likes": 100, "comments": 20,
                                     "collects": 30, "shares": 10}})),
        )
        conn.execute(
            "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            ("n-1", "lesson", item_id,
             json.dumps({"observation": "hook 前 3 秒有提问更好"}, ensure_ascii=False),
             0.7, None, "2026-12-29T15:00:00+00:00"),
        )
    finally:
        conn.close()
    return db, dl, mp4


def _table_counts(db_path):
    conn = database.get_connection(db_path)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        conn.close()


class _Running:
    """后台线程里跑 console_server（port=0）。"""

    def __init__(self, db_path, downloads_root):
        self.server = console_server.create_console_server(
            db_path=db_path, downloads_root=downloads_root, port=0
        )
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
        return False

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, headers, body


# ─── 场景 ───────────────────────────────────────────────────────────────────


def probe_1(tmp):
    """acc-cvl-console-1：content_board 空库/缺表/排序/过滤/limit/pending/platforms/counts。"""
    from pathlib import Path

    tmp = Path(tmp)

    # a) 空库
    db, _ = _fresh(tmp / "empty")
    out = console.content_board()
    check(out["items"] == [] and out["total"] == 0 and out["available"] is False,
          f"空库应 available False / total 0: {out}")
    check(set(out["counts_by_status"]) == set(state.CONTENT_STATUSES),
          "counts_by_status 应覆盖 CONTENT_STATUSES 全部状态")
    check(all(v == 0 for v in out["counts_by_status"].values()),
          f"空库 counts 应全 0: {out['counts_by_status']}")

    # b) 缺表库（裸 sqlite，不 init_schema）
    bare = tmp / "bare" / "bare.db"
    bare.parent.mkdir(parents=True, exist_ok=True)
    database.DB_PATH = bare
    out_bare = console.content_board()
    check(out_bare["items"] == [] and out_bare["total"] == 0 and out_bare["available"] is False,
          "缺表库应 available False 且不抛错")
    check(all(v == 0 for v in out_bare["counts_by_status"].values()),
          "缺表库 counts 应全 0")

    # c) 3 条：idea / produced / published（published 带 assets 成片 + distribution）
    db, dl = _fresh(tmp / "three")
    mp4 = dl / "video" / "pub-slug" / "pub-slug.mp4"
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(MP4_BYTES)
    conn = database.get_connection()
    try:
        _insert_item(conn, "i-idea", "idea-slug", "Probe Idea", "idea",
                     "2026-12-28T04:00:00+00:00")
        _insert_item(conn, "i-pro", "pro-slug", "Probe Produced", "produced",
                     "2026-12-29T06:00:00+00:00")
        _insert_item(conn, "i-pub", "pub-slug", "Probe Published", "published",
                     "2026-12-29T05:00:00+00:00", created_at="2026-12-28T01:00:00+00:00")
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title, file_path, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("a-1", "pub-slug", "video", "rendered", "成片", str(mp4),
             "2026-12-29T04:00:00+00:00", "2026-12-29T04:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status, published_at, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("a-1", "xiaohongshu", "https://example.invalid/p/1", "uploaded",
             "2026-12-29T12:00:00+00:00", "2026-12-29T12:00:00+00:00"),
        )
    finally:
        conn.close()

    board = console.content_board()
    expected_keys = {"id", "slug", "title", "status", "status_label", "campaign",
                     "platforms", "pending", "updated_at"}
    check({"items", "total", "counts_by_status", "available"} <= set(board), "board 缺键")
    check(board["total"] == 3 and board["available"] is True, f"total 应 3: {board['total']}")
    check([i["id"] for i in board["items"]] == ["i-pro", "i-pub", "i-idea"],
          f"应按 updated_at 降序: {[i['id'] for i in board['items']]}")
    for row in board["items"]:
        check(expected_keys <= set(row), f"item 行缺键: {row}")
    by_id = {i["id"]: i for i in board["items"]}
    check(by_id["i-pro"]["pending"] == "review", "produced 行 pending 应为 review")
    check(by_id["i-pub"]["pending"] is None and by_id["i-idea"]["pending"] is None,
          "published / idea 行 pending 应为 null")
    check(by_id["i-pub"]["platforms"] == ["xiaohongshu"],
          f"published 行 platforms 应 ['xiaohongshu']: {by_id['i-pub']['platforms']}")
    check(by_id["i-pro"]["status_label"] == "成片待审", "produced 行 status_label 应为 成片待审")
    cnt = board["counts_by_status"]
    check(cnt["idea"] == 1 and cnt["produced"] == 1 and cnt["published"] == 1
          and cnt["learned"] == 0, f"counts_by_status 不符: {cnt}")

    only = console.content_board(status="produced")
    check(only["total"] == 1 and [i["id"] for i in only["items"]] == ["i-pro"],
          f"status 过滤应只剩 produced 且 total==1: {only}")
    q1 = console.content_board(q="PROBE")
    check(q1["total"] == 3, f"q 子串匹配应命中 3 条: {q1['total']}")
    q2 = console.content_board(q="PUB-SLUG")
    check(q2["total"] == 1 and q2["items"][0]["id"] == "i-pub",
          "q 应不区分大小写命中 slug")
    cut = console.content_board(limit=2)
    check(len(cut["items"]) == 2 and cut["total"] == 3,
          f"limit=2 应 len==2 且 total==3: {len(cut['items'])}/{cut['total']}")
    check(only["counts_by_status"]["produced"] == 1
          and only["counts_by_status"]["published"] == 1,
          "counts_by_status 应为全台账计数（不受过滤影响）")
    unk = console.content_board(status="unknown_status")
    check(unk["items"] == [] and unk["total"] == 0, "未知 status 应返回空列表不报错")

    # d) reviewed 行 pending == confirm
    conn = database.get_connection()
    try:
        _insert_item(conn, "i-rev", "rev-slug", "Probe Reviewed", "reviewed",
                     "2026-12-29T07:00:00+00:00")
    finally:
        conn.close()
    board2 = console.content_board()
    check({i["id"]: i["pending"] for i in board2["items"]}["i-rev"] == "confirm",
          "reviewed 行 pending 应为 confirm")


def probe_2(tmp):
    """acc-cvl-console-2：content_item_view 详情 / 空链 / not_found。"""
    from pathlib import Path

    db, dl, mp4 = _seed_published(Path(tmp) / "pub", slug="pub-slug", item_id="i-pub")
    conn = database.get_connection()
    try:
        _insert_item(conn, "i-idea", "idea-slug", "Probe Idea", "idea",
                     "2026-12-28T04:00:00+00:00")
    finally:
        conn.close()

    v = console.content_item_view("i-pub")
    check({"item", "review", "distributions", "clips", "comments", "metrics",
           "lessons", "timeline"} <= set(v), f"详情缺键: {sorted(v)}")
    check(v["review"] and v["review"]["passed"] is True, "review.passed 应为 True")
    check(len(v["distributions"]) == 1, "distributions 应 1 条")
    check(len(v["clips"]) == 1, "clips 应 1 条")
    clip = v["clips"][0]
    check(clip["media_url"] == "/media/video/pub-slug/pub-slug.mp4",
          f"media_url 不符: {clip['media_url']}")
    check(clip["playable"] is True, "成片应可播放")
    check(v["comments"]["threads"] == 2, f"comments.threads 应 2: {v['comments']}")
    m = v["metrics"]["xiaohongshu"]
    check(m["status"] == "ok", "metrics.xiaohongshu.status 应为 ok")
    check(m["engagement_rate"] == 0.16,
          f"engagement_rate 应 0.16: {m['engagement_rate']}")
    check(m["metrics"]["views"] == 1000, "views 应 1000")
    check(v["lessons"] and v["lessons"][0]["observation"] and
          v["lessons"][0]["confidence"] is not None, "lessons 应有 observation/confidence")
    events = v["timeline"]["events"]
    check(events and events[0]["type"] == "created",
          f"timeline 首事件应为 created: {events[:1]}")
    check(v["timeline"]["counts"]["events"] == len(events), "timeline.counts.events 不符")

    by_slug = console.content_item_view("pub-slug")
    check(by_slug == v, "按 id 与按 slug 应返回同一条")

    idea = console.content_item_view("i-idea")
    check(idea["clips"] == [] and idea["distributions"] == [] and idea["metrics"] == {}
          and idea["lessons"] == [], "空链各段应为空")
    check(idea["comments"]["threads"] == 0, "空链 comments.threads 应 0")
    check([e["type"] for e in idea["timeline"]["events"]] == ["created"],
          "空链 timeline 应只有 1 条 created")

    try:
        console.content_item_view("no-such-id")
    except ValueError as exc:
        check(str(exc) == "not_found", f"未知 id 应 ValueError('not_found'): {exc}")
    else:
        raise ProbeFail("未知 id 应抛 ValueError('not_found')")


def probe_3(tmp):
    """acc-cvl-console-3：HTTP 服务 / 页面 / 四个 JSON 读面 / 404 / 只读。"""
    from pathlib import Path

    db, dl, _mp4 = _seed_published(Path(tmp) / "srv", slug="pub-slug", item_id="i-pub")
    conn = database.get_connection()
    try:
        _insert_item(conn, "i-pro", "pro-slug", "Probe Produced", "produced",
                     "2026-12-29T06:00:00+00:00")
        _insert_item(conn, "i-rev", "rev-slug", "Probe Reviewed", "reviewed",
                     "2026-12-29T07:00:00+00:00")
    finally:
        conn.close()

    before = _table_counts(db)
    with _Running(db, dl) as srv:
        check(srv.port != 0, "port=0 应被 OS 分配非 0 端口")

        st, hdrs, body = srv.get("/")
        check(st == 200 and "text/html" in hdrs.get("content-type", ""),
              f"/ 应 200 text/html: {st} {hdrs.get('content-type')}")
        text = body.decode("utf-8")
        check("视频内容控制台" in text and "<video" in text,
              "/ 页面应含「视频内容控制台」与 <video")
        check("http://" not in text and "https://" not in text,
              "/ 页面不应含 http(s):// 外链")

        st, _, body = srv.get("/api/content/board")
        check(st == 200, f"board 应 200: {st}")
        data = json.loads(body)
        mod = console.content_board()
        check(data["items"] == mod["items"] and data["total"] == mod["total"]
              and data["counts_by_status"] == mod["counts_by_status"],
              "board 端点应与 content_board() 一致")

        st, _, body = srv.get("/api/content/item/i-pub")
        check(st == 200, f"item 应 200: {st}")
        check(json.loads(body) == console.content_item_view("i-pub"),
              "item 端点应与 content_item_view() 一致")

        st, _, body = srv.get("/api/content/weekly?anchor=2026-12-30")
        check(st == 200, f"weekly 应 200: {st}")
        wk = json.loads(body)
        check(wk["week_start"] == "2026-12-28" and len(wk["output"]["slots"]) == 9,
              "weekly 应 week_start=2026-12-28 且 9 槽")
        check(wk["effect"]["platforms"]["xiaohongshu"]["engagement_rate_median"] == 0.16,
              "weekly 平台中位数应 0.16")

        st, _, body = srv.get("/api/content/inbox")
        check(st == 200, f"inbox 应 200: {st}")
        ib = json.loads(body)
        check(ib["counts"] == {"review": 1, "confirm": 1, "reply": 1, "escalated": 1},
              f"inbox counts 不符: {ib['counts']}")

        st, _, body = srv.get("/api/content/item/nope")
        check(st == 404 and json.loads(body) == {"error": "not_found"},
              f"未知 id 应 404 not_found: {st} {body[:120]}")
        st, _, body = srv.get("/nope")
        check(st == 404 and json.loads(body) == {"error": "not_found"},
              f"未知路径应 404 not_found: {st} {body[:120]}")

    check(_table_counts(db) == before, "服务全部请求应只读（前后各表行数不变）")


def probe_4(tmp):
    """acc-cvl-console-4：/media 200 字节与 Content-Type/Content-Length、.. 与 %2e%2e 越界 403、缺失 404。"""
    from pathlib import Path

    base = Path(tmp) / "media"
    db, dl, mp4 = _seed_published(base, slug="pub-slug", item_id="i-pub")
    secret = base / "secret.txt"
    secret.write_bytes(SECRET_BYTES)

    view = console.content_item_view("i-pub")
    media_url = view["clips"][0]["media_url"]
    check(media_url == "/media/video/pub-slug/pub-slug.mp4",
          f"media_url 不符: {media_url}")

    with _Running(db, dl) as srv:
        st, hdrs, body = srv.get(media_url)
        check(st == 200, f"合法成片应 200: {st}")
        check(hdrs.get("content-type") == "video/mp4",
              f"Content-Type 应 video/mp4: {hdrs.get('content-type')}")
        check(hdrs.get("content-length") == str(len(MP4_BYTES)),
              f"Content-Length 应 {len(MP4_BYTES)}: {hdrs.get('content-length')}")
        check(body == MP4_BYTES, "响应 body 应与文件字节逐字节相等")

        for bad in ("/media/video/../secret.txt", "/media/video/%2e%2e/secret.txt"):
            st, _, body = srv.get(bad)
            check(st == 403, f"{bad} 应 403: {st}")
            check(json.loads(body) == {"error": "forbidden"}, f"{bad} body 应 forbidden")
            check(SECRET_BYTES not in body, f"{bad} 响应不应含 secret 内容")

        st, _, body = srv.get("/media/video/nope/nope.mp4")
        check(st == 404 and json.loads(body) == {"error": "not_found"},
              f"缺失文件应 404 not_found: {st}")


def probe_5(tmp):
    """acc-cvl-console-5：inbox / weekly 口径对齐 + 只读。"""
    from pathlib import Path

    db, dl, _mp4 = _seed_published(Path(tmp) / "week", slug="pub-slug", item_id="i-pub")
    conn = database.get_connection()
    try:
        _insert_item(conn, "i-pro", "pro-slug", "Probe Produced", "produced",
                     "2026-12-29T06:00:00+00:00")
        _insert_item(conn, "i-rev", "rev-slug", "Probe Reviewed", "reviewed",
                     "2026-12-29T07:00:00+00:00")
    finally:
        conn.close()

    before = _table_counts(db)
    with _Running(db, dl) as srv:
        st, _, body = srv.get("/api/content/inbox")
        check(st == 200, f"inbox 应 200: {st}")
        ib = json.loads(body)
        mod = inbox.build_inbox()
        check(ib["counts"] == {"review": 1, "confirm": 1, "reply": 1, "escalated": 1},
              f"inbox counts 不符: {ib['counts']}")
        check(ib["counts"] == mod["counts"], "inbox counts 应与 build_inbox() 同口径")
        for key in ("review", "confirm", "reply", "escalated"):
            check(len(ib[key]) == mod["counts"][key], f"{key} 组条数应与 counts 一致")

        st, _, body = srv.get("/api/content/weekly?anchor=2026-12-30")
        check(st == 200, f"weekly 应 200: {st}")
        wk = json.loads(body)
        check(wk["week_start"] == "2026-12-28" and wk["week_end"] == "2027-01-03",
              f"周窗口不符: {wk['week_start']}..{wk['week_end']}")
        pf = wk["effect"]["platforms"]["xiaohongshu"]
        check(pf["engagement_rate_median"] == 0.16,
              f"平台互动率中位数应 0.16: {pf}")
        platform_evs = [e for e in wk["evaluations"]
                        if e["metric"] == "engagement_rate"
                        and e["scope"] == "platform:xiaohongshu"]
        check(platform_evs and platform_evs[0]["state"] == "no_baseline",
              f"evaluations 里 engagement_rate 应 no_baseline: {platform_evs}")
        slots = wk["output"]["slots"]
        check(len(slots) == 9, f"output.slots 应 9 条: {len(slots)}")
        by_key = {s["key"]: s for s in slots}
        check(by_key["metrics_collected"]["status"] == "ok"
              and by_key["metrics_collected"]["value"] == 1,
              f"metrics_collected 应 ok/1: {by_key['metrics_collected']}")
        check(by_key["leads_found"]["status"] == "no_data",
              f"leads_found 应 no_data（无 reply_log 表）: {by_key['leads_found']}")
        check(all(s["status"] in ("ok", "no_data") for s in slots),
              "slots status 只能是 ok / no_data")

        st, _, body = srv.get("/api/content/weekly?anchor=bad-day")
        check(st == 400 and json.loads(body) == {"error": "invalid_day"},
              f"非法 anchor 应 400 invalid_day: {st} {body[:120]}")

    check(_table_counts(db) == before, "请求前后各表行数应不变（只读）")


_PROBES = {
    "acc-cvl-console-1": probe_1,
    "acc-cvl-console-2": probe_2,
    "acc-cvl-console-3": probe_3,
    "acc-cvl-console-4": probe_4,
    "acc-cvl-console-5": probe_5,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_console.py <acc-cvl-console-1..5 | all>", file=sys.stderr)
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
    raise SystemExit(main(sys.argv))