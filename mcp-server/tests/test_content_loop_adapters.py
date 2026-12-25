"""M1 add-video-content-loop（卡 1.3）：平台评论/指标归一化适配器。"""

import json
from pathlib import Path

import pytest

from mcp_server.content_loop import adapters
from mcp_server.content_loop.adapters import (
    ADAPTERS,
    AdapterError,
    available_platforms,
    normalize_comments,
    normalize_metrics,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# ─── 注册表 ─────────────────────────────────────────────────────────────────


def test_registry_has_two_platforms():
    assert set(ADAPTERS) >= {"xiaohongshu", "douyin"}
    avail = available_platforms()
    assert "xiaohongshu" in avail and "douyin" in avail
    assert avail == sorted(avail)


# ─── 小红书评论 ──────────────────────────────────────────────────────────────


def test_xiaohongshu_comments_fixture():
    raw = _load("comments_xiaohongshu.json")
    rows = normalize_comments("xiaohongshu", raw)
    assert len(rows) == 5   # 2 一级 + 3 二级

    first = rows[0]
    assert first["platform_comment_id"] == "xhs-c-1001"
    assert first["parent_id"] is None
    assert first["author"] == "小鹿不迷路"
    assert first["text"] == "求链接，油头能用吗"
    assert first["created_at"] == "2026-12-25T14:00:00+08:00"
    assert first["like_count"] == 12

    sub = rows[1]
    assert sub["platform_comment_id"] == "xhs-c-1001-r1"
    assert sub["parent_id"] == "xhs-c-1001"
    assert sub["author"] == "测评作者"
    assert sub["text"] == "第二款适合油头～"

    parents = {r["platform_comment_id"]: r for r in rows}
    for r in rows:
        if r["parent_id"] is not None:
            assert r["parent_id"] in parents
            assert parents[r["parent_id"]]["parent_id"] is None
        assert {"platform_comment_id", "parent_id", "author", "text", "created_at"} <= set(r)


def test_xiaohongshu_accepts_top_level_comments_and_data_note_variants():
    raw = {"comments": [{"id": "c1", "content": "hi", "user_info": {"nickname": "n"}}]}
    rows = normalize_comments("xiaohongshu", raw)
    assert rows == [{
        "platform_comment_id": "c1", "parent_id": None, "author": "n",
        "text": "hi", "created_at": None, "like_count": None,
    }]


# ─── 抖音评论 ────────────────────────────────────────────────────────────────


def test_douyin_comments_fixture():
    raw = _load("comments_douyin.json")
    rows = normalize_comments("douyin", raw)
    assert len(rows) == 4   # 2 一级 + 2 二级
    assert rows[0]["platform_comment_id"] == "dy-2001"
    assert rows[0]["parent_id"] is None
    assert rows[0]["author"] == "木子"
    assert rows[0]["text"] == "求链接清单"
    assert rows[1]["parent_id"] == "dy-2001"
    assert rows[1]["text"] == "清单放到主页啦"
    assert rows[3]["parent_id"] == "dy-2002"


# ─── canonical 直通 ─────────────────────────────────────────────────────────


def test_canonical_list_passthrough():
    canonical = [
        {"platform_comment_id": "c-1", "parent_id": None, "author": "a",
         "text": "t1", "created_at": "2026-12-25T01:00:00+00:00", "like_count": None},
        {"platform_comment_id": "c-2", "parent_id": "c-1", "author": "b",
         "text": "t2", "created_at": "2026-12-25T01:05:00+00:00", "like_count": 3},
    ]
    for platform in ("xiaohongshu", "douyin"):
        assert normalize_comments(platform, canonical) == canonical
        assert normalize_comments(platform, {"comments": canonical}) == canonical


# ─── 坏 payload ─────────────────────────────────────────────────────────────


def test_empty_raw_raises_with_field_name():
    for platform in ("xiaohongshu", "douyin"):
        with pytest.raises(AdapterError) as excinfo:
            normalize_comments(platform, {})
        err = excinfo.value
        assert "comments" in str(err) or "data" in str(err)
        assert "comments" in err.missing


def test_missing_id_raises():
    raw = {"data": {"comments": [{"content": "no id", "user_info": {"nickname": "x"}}]}}
    with pytest.raises(AdapterError) as excinfo:
        normalize_comments("xiaohongshu", raw)
    err = excinfo.value
    assert "id" in err.missing
    assert "第 0 条" in str(err)

    dy = {"comments": [{"text": "no cid", "user": {"nickname": "x"}}]}
    with pytest.raises(AdapterError) as excinfo2:
        normalize_comments("douyin", dy)
    assert "cid" in excinfo2.value.missing


def test_missing_text_raises():
    raw = {"comments": [{"cid": "d1", "user": {"nickname": "x"}}]}
    with pytest.raises(AdapterError) as excinfo:
        normalize_comments("douyin", raw)
    assert "text" in excinfo.value.missing and "text" in str(excinfo.value)


def test_bad_sub_comment_aborts_whole_batch():
    raw = {"data": {"comments": [{
        "id": "c1", "content": "ok",
        "sub_comments": [{"content": "缺 id 的回复"}],
    }]}}
    with pytest.raises(AdapterError) as excinfo:
        normalize_comments("xiaohongshu", raw)
    assert "id" in excinfo.value.missing


def test_invalid_json_string_raises():
    with pytest.raises(AdapterError) as excinfo:
        normalize_comments("xiaohongshu", "{not json")
    assert "invalid_raw_json" in str(excinfo.value)


# ─── 指标归一化 ──────────────────────────────────────────────────────────────


def test_xiaohongshu_metrics_fixture():
    m = normalize_metrics("xiaohongshu", _load("metrics_xiaohongshu.json"))
    assert m == {"views": 12800, "likes": 860, "comments": 74, "collects": 530, "shares": 96}


def test_xiaohongshu_metrics_data_note_shape():
    raw = {"data": {"note": {"view_count": 10, "liked_count": 2, "comment_count": 1,
                             "collected_count": 3, "share_count": 4}}}
    assert normalize_metrics("xiaohongshu", raw) == {
        "views": 10, "likes": 2, "comments": 1, "collects": 3, "shares": 4}


def test_douyin_metrics_fixture():
    m = normalize_metrics("douyin", _load("metrics_douyin.json"))
    assert m == {"views": 8300, "likes": 410, "comments": 25, "collects": 66, "shares": 40}


def test_metrics_canonical_passthrough_registered_and_unregistered():
    canonical = {"views": 100, "likes": 10, "comments": 2, "collects": 3, "shares": 1}
    for platform in ("xiaohongshu", "douyin", "kuaishou", "weibo"):
        assert normalize_metrics(platform, canonical) == canonical


def test_unregistered_platform_non_canonical_raises():
    with pytest.raises(AdapterError) as excinfo:
        normalize_metrics("kuaishou", {"play": 1})
    assert "views" in excinfo.value.missing


def test_metrics_missing_field_names_the_field():
    raw = {"data": {"view_count": 100, "comment_count": 1, "collected_count": 0,
                    "share_count": 0}}   # 缺 liked_count → likes
    with pytest.raises(AdapterError) as excinfo:
        normalize_metrics("xiaohongshu", raw)
    err = excinfo.value
    assert "likes" in err.missing and "likes" in str(err)


def test_metrics_non_numeric_and_bool_rejected():
    bad = {"views": "100", "likes": 1, "comments": 1, "collects": 1, "shares": 1}
    with pytest.raises(AdapterError) as excinfo:
        normalize_metrics("xiaohongshu", bad)
    assert "views" in excinfo.value.missing

    bool_bad = {"views": True, "likes": 1, "comments": 1, "collects": 1, "shares": 1}
    with pytest.raises(AdapterError):
        normalize_metrics("xiaohongshu", bool_bad)

    neg = {"views": -1, "likes": 1, "comments": 1, "collects": 1, "shares": 1}
    with pytest.raises(AdapterError):
        normalize_metrics("xiaohongshu", neg)