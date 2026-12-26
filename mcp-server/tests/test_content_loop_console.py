"""M12 视频内容窗口（add-video-content-console）：console 模块层测试。

覆盖：normalize_limit、content_board（空库 / 缺表 / 排序 / 过滤 / limit / pending / platforms /
counts）、content_item_view（详情各段 / id 与 slug 等价 / 空链 / not_found / 越界成片不可播 /
最新快照 / 非 ok 快照）、只读（前后行数不变）、模板守卫与 package-data 声明。
"""

import json
from pathlib import Path

import pytest

from mcp_server.content_loop import console, console_server, state
from mcp_server.db import database

REPO_MCP = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.setenv("VAAS_DOWNLOADS_DIR", str(downloads))
    database.init_schema(db_path)
    return {"tmp": tmp_path, "db": db_path, "downloads": downloads}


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


def _seed_items():
    conn = database.get_connection()
    try:
        _insert_item(conn, "i-idea", "idea-slug", "Probe Idea", "idea", "2026-12-28T04:00:00+00:00")
        _insert_item(conn, "i-pro", "pro-slug", "Probe Produced", "produced", "2026-12-29T06:00:00+00:00")
        _insert_item(conn, "i-rev", "rev-slug", "Probe Reviewed", "reviewed", "2026-12-29T07:00:00+00:00")
        _insert_item(conn, "i-pub", "pub-slug", "Probe Published", "published",
                     "2026-12-29T05:00:00+00:00", created_at="2026-12-28T01:00:00+00:00",
                     campaign="c1",
                     review={"passed": True, "reviewer": "rv",
                             "reviewed_at": "2026-12-29T10:00:00+00:00", "issues": []})
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title, file_path, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("a-1", "pub-slug", "video", "rendered", "成片",
             "downloads/video/pub-slug/pub-slug.mp4",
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


def _seed_published_chain(env):
    """成片文件 + 评论线程 + 消息 + 快照 + lesson。调用前先 _seed_items()。"""
    mp4 = env["downloads"] / "video" / "pub-slug" / "pub-slug.mp4"
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"x" * 64)
    conn = database.get_connection()
    try:
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-1", "i-pub", "xiaohongshu", "c1", "u1", "怎么买", "intent", "pos",
             "2026-12-29T13:00:00+00:00", "2026-12-29T13:00:00+00:00", "pending_review"),
        )
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-2", "i-pub", "xiaohongshu", "c2", "u2", "投诉", "complaint", "neg",
             "2026-12-29T14:00:00+00:00", "2026-12-29T14:00:00+00:00", "escalated"),
        )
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
            ("i-pub", "xiaohongshu", "2026-12-29T03:00:00+00:00", "manual:test",
             json.dumps({"status": "ok",
                         "metrics": {"views": 1000, "likes": 100, "comments": 20,
                                     "collects": 30, "shares": 10}})),
        )
        conn.execute(
            "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            ("n-1", "lesson", "i-pub",
             json.dumps({"observation": "hook 前 3 秒有提问更好"}, ensure_ascii=False),
             0.7, None, "2026-12-29T15:00:00+00:00"),
        )
    finally:
        conn.close()
    return mp4


def _table_counts():
    conn = database.get_connection()
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        conn.close()


# ─── normalize_limit ────────────────────────────────────────────────────────


def test_normalize_limit():
    assert console.normalize_limit(None) == 50
    assert console.normalize_limit(1) == 1
    assert console.normalize_limit(200) == 200
    assert console.normalize_limit(500) == 200
    for bad in (0, -1, True, "10"):
        with pytest.raises(ValueError, match="invalid_limit"):
            console.normalize_limit(bad)


# ─── content_board ──────────────────────────────────────────────────────────


def test_board_empty_db(env):
    out = console.content_board()
    assert out["available"] is False
    assert out["items"] == []
    assert out["total"] == 0
    assert set(out["counts_by_status"]) == set(state.CONTENT_STATUSES)
    assert all(v == 0 for v in out["counts_by_status"].values())
    assert out["version"] == console.CONSOLE_VERSION
    assert out["generated_at"]


def test_board_missing_table(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "bare.db")
    out = console.content_board()
    assert out["available"] is False
    assert out["items"] == [] and out["total"] == 0
    assert all(v == 0 for v in out["counts_by_status"].values())
    with pytest.raises(ValueError, match="not_found"):
        console.content_item_view("whatever")


def test_board_ordering_pending_platforms(env):
    _seed_items()
    out = console.content_board()
    assert out["available"] is True
    assert out["total"] == 4
    assert [i["id"] for i in out["items"]] == ["i-rev", "i-pro", "i-pub", "i-idea"]
    by_id = {i["id"]: i for i in out["items"]}
    assert by_id["i-pro"]["pending"] == "review"
    assert by_id["i-rev"]["pending"] == "confirm"
    assert by_id["i-pub"]["pending"] is None
    assert by_id["i-idea"]["pending"] is None
    assert by_id["i-pro"]["status_label"] == "成片待审"
    assert by_id["i-pub"]["platforms"] == ["xiaohongshu"]
    assert by_id["i-pub"]["campaign"] == "c1"
    assert out["counts_by_status"]["idea"] == 1
    assert out["counts_by_status"]["produced"] == 1
    assert out["counts_by_status"]["reviewed"] == 1
    assert out["counts_by_status"]["published"] == 1
    assert out["counts_by_status"]["learned"] == 0


def test_board_filters_and_limit(env):
    _seed_items()
    only = console.content_board(status="produced")
    assert only["total"] == 1
    assert only["items"][0]["id"] == "i-pro"
    # counts 仍是全台账计数
    assert only["counts_by_status"]["published"] == 1

    assert console.content_board(q="PROBE")["total"] == 4  # 不区分大小写，命中 title
    assert console.content_board(q="pub-SLUG")["total"] == 1  # 命中 slug
    assert console.content_board(status="produced", q="idea")["total"] == 0

    cut = console.content_board(limit=2)
    assert len(cut["items"]) == 2
    assert cut["total"] == 4
    assert cut["available"] is True

    unknown = console.content_board(status="unknown_status")
    assert unknown["items"] == [] and unknown["total"] == 0

    with pytest.raises(ValueError, match="invalid_limit"):
        console.content_board(limit=0)


# ─── content_item_view ──────────────────────────────────────────────────────


def test_view_published_detail(env):
    _seed_items()
    mp4 = _seed_published_chain(env)

    v = console.content_item_view("i-pub")
    assert v["version"] == console.CONSOLE_VERSION
    assert v["item"]["id"] == "i-pub"
    assert v["review"]["passed"] is True
    assert len(v["distributions"]) == 1
    assert v["distributions"][0]["platform"] == "xiaohongshu"

    assert len(v["clips"]) == 1
    clip = v["clips"][0]
    assert clip["media_url"] == "/media/video/pub-slug/pub-slug.mp4"
    assert clip["playable"] is True
    assert clip["name"] == "pub-slug.mp4"
    assert mp4.is_file()

    assert v["comments"] == {"threads": 2, "messages": 2, "pending_review": 1,
                             "escalated": 1}
    m = v["metrics"]["xiaohongshu"]
    assert m["status"] == "ok"
    assert m["engagement_rate"] == 0.16
    assert m["metrics"] == {"views": 1000, "likes": 100, "comments": 20,
                            "collects": 30, "shares": 10}
    assert m["rates"]["like_rate"] == 0.1

    assert v["lessons"][0]["observation"] == "hook 前 3 秒有提问更好"
    assert v["lessons"][0]["confidence"] == 0.7

    ev_types = [e["type"] for e in v["timeline"]["events"]]
    assert ev_types[0] == "created"
    assert "review" in ev_types and "distribution" in ev_types
    assert "comment" in ev_types and "reply" in ev_types
    assert "metrics" in ev_types and "note" in ev_types
    assert v["timeline"]["counts"]["events"] == len(v["timeline"]["events"])

    # id 与 slug 等价
    assert console.content_item_view("pub-slug") == v


def test_view_empty_chain_and_unknown(env):
    _seed_items()
    idea = console.content_item_view("i-idea")
    assert idea["clips"] == []
    assert idea["distributions"] == []
    assert idea["metrics"] == {}
    assert idea["lessons"] == []
    assert idea["comments"] == {"threads": 0, "messages": 0, "pending_review": 0,
                                "escalated": 0}
    assert [e["type"] for e in idea["timeline"]["events"]] == ["created"]

    with pytest.raises(ValueError, match="not_found"):
        console.content_item_view("no-such-id")


def test_view_out_of_root_clip_not_playable(env):
    _seed_items()
    outside = env["tmp"] / "outside.mp4"
    outside.write_bytes(b"not-in-downloads")
    conn = database.get_connection()
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-out", "out-slug", "Outside Clip", "produced",
             "2026-12-29T01:00:00+00:00", "2026-12-29T01:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title, file_path, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("a-out", "out-slug", "video", "rendered", "外部", str(outside),
             "2026-12-29T01:00:00+00:00", "2026-12-29T01:00:00+00:00"),
        )
    finally:
        conn.close()
    v = console.content_item_view("i-out")
    assert len(v["clips"]) == 1
    assert v["clips"][0]["media_url"] is None
    assert v["clips"][0]["playable"] is False


def test_view_latest_snapshot_and_non_ok(env):
    _seed_items()
    conn = database.get_connection()
    try:
        # 两条 ok 快照：最新一条 fetched_at 更晚 → 用它的数字
        conn.execute(
            "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
            " VALUES (?,?,?,?,?)",
            ("i-pub", "xiaohongshu", "2026-12-29T01:00:00+00:00", "manual:test",
             json.dumps({"status": "ok", "metrics": {"views": 100, "likes": 10, "comments": 1,
                                                     "collects": 1, "shares": 1}})),
        )
        # douyin 最新一条是 error → metrics None
        conn.execute(
            "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
            " VALUES (?,?,?,?,?)",
            ("i-pub", "douyin", "2026-12-29T02:00:00+00:00", "manual:test",
             json.dumps({"status": "error", "error": "login expired"})),
        )
        conn.execute(
            "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
            " VALUES (?,?,?,?,?)",
            ("i-pub", "xiaohongshu", "2026-12-29T03:00:00+00:00", "manual:test",
             json.dumps({"status": "ok", "metrics": {"views": 1000, "likes": 100, "comments": 20,
                                                     "collects": 30, "shares": 10}})),
        )
    finally:
        conn.close()
    v = console.content_item_view("i-pub")
    assert v["metrics"]["xiaohongshu"]["fetched_at"] == "2026-12-29T03:00:00+00:00"
    assert v["metrics"]["xiaohongshu"]["engagement_rate"] == 0.16
    dy = v["metrics"]["douyin"]
    assert dy["status"] == "error"
    assert dy["metrics"] is None and dy["rates"] is None
    assert dy["engagement_rate"] is None


def test_view_read_only(env):
    _seed_items()
    _seed_published_chain(env)
    before = _table_counts()
    console.content_board()
    console.content_board(status="produced", q="probe", limit=2)
    console.content_item_view("i-pub")
    console.content_item_view("i-idea")
    assert _table_counts() == before


# ─── 模板守卫与打包声明 ─────────────────────────────────────────────────────


def test_template_offline_guards():
    template = console_server.TEMPLATE_PATH
    assert template.is_file()
    text = template.read_text(encoding="utf-8")
    for needle in ("视频内容控制台", "<video", "闸口待办", "本周复盘", "舰队日节奏", "平台健康", "待审片",
                   "待确认发布", "待审回复", "已升级线索", "通过审片", "打回", "批准发送",
                   "忽略", "升级", "干跑探针", "解除熔断", "采集全部", "同步记录", "指标体系体检",
                   "需要关注", "多周指标趋势", "切换周次", "回到本周", "效果层（平台互动率中位数）",
                   "需关注告警", "平台互动率折线图", "trend-chart-rate", "trend-chart-alerts",
                   "平台维度对比", "trend-platform-table", "trend-platform-rows",
                   "周报", "生成周报", "report-generate", "report-latest", "report-history",
                   "vaas-console-token",
                   "__VAAS_CONSOLE_TOKEN__"):
        assert needle in text, needle
    assert "http://" not in text
    assert "https://" not in text
    assert "/api/content/board" in text
    assert "/api/content/item/" in text
    assert "/api/content/weekly" in text
    assert "/api/content/inbox" in text
    assert "/api/content/cadence" in text
    assert "/api/content/platforms" in text
    assert "/api/content/sync/history" in text
    assert "/api/content/scorecard" in text
    assert "/api/content/trend" in text
    assert "/api/content/reports" in text
    assert "/api/content/reports/generate" in text
    assert "week-anchor" in text and "trend-rows" in text
    assert "drawRateChart" in text and "drawAlertsChart" in text and "renderTrendPlatforms" in text
    assert "getContext(\"2d\")" in text
    assert "renderReports" in text and "loadReports" in text
    for action_path in ("/api/content/review", "/api/content/reply/approve",
                        "/api/content/reply/record", "/api/content/platforms/reset",
                        "/api/content/platforms/probe", "/api/content/sync",
                        "/api/content/reports/generate"):
        assert action_path in text, action_path

    pyproject = (REPO_MCP / "pyproject.toml").read_text(encoding="utf-8")
    assert "templates/console/*.html" in pyproject