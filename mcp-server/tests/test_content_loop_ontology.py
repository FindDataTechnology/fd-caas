"""Published ontology consumption (add-video-metrics-ontology).

The canonical metric definitions come from Zhiyantai's published
``video-metrics`` ontology snapshot.  These tests guard: snapshot validation,
dictionary derivation (no parallel local definitions), publication metadata in
scorecard/trend/weekly report, and the pull/sync path.
"""

from __future__ import annotations

import copy
import json
import sqlite3

import pytest

from mcp_server.content_loop import metrics, ontology, weekly_report
from mcp_server.db import database


def test_bundled_snapshot_is_published_video_metrics_ontology():
    doc = ontology.document()
    meta = doc["ontology"]
    assert meta["source"] == "zhiyantai"
    assert meta["domain"] == "video-metrics"
    assert meta["template_name"] == "data-ontology"
    assert meta["publication_version"] >= 1
    assert meta["template_version"] >= 1
    assert len(meta["digest"]) == 64
    assert len(meta["snapshot_sha256"]) == 64
    assert meta["metric_count"] == len(doc["metrics"]) == 24
    assert [layer["key"] for layer in doc["layers"]] == [
        "layer:output", "layer:quality", "layer:effect", "layer:loop",
    ]
    assert len(doc["relationships"]) == 37
    by_key = {m["key"]: m for m in doc["metrics"]}
    er = by_key["engagement_rate"]
    assert er["metric_id"] == "fd-caas.content.engagement_rate"
    assert er["ontology_ref"] == "fd-caas.content.engagement_rate@1"
    assert er["formula"] == "(likes + comments + collects + shares) / views"
    assert "views 缺失或 views<=0" in er["null_semantics"]
    assert er["trust_levels"] == ["fetch:<platform>", "manual:*"]
    assert "demo:*" in er["excluded_sources"]
    assert er["data_source_verified_at"] is None


def test_metric_dictionary_is_derived_from_ontology():
    d = metrics.metric_dictionary()
    meta = ontology.publication_meta()
    assert d["ontology"] == meta
    assert len(d["metrics"]) == 24
    for metric in d["metrics"]:
        assert metric["metric_id"].startswith("fd-caas.content.")
        assert metric["ontology_ref"] == metric["metric_id"] + "@1"
        assert metric["formula"]
        assert metric["null_semantics"]
    first = d
    first["ontology"]["digest"] = "tampered"
    first["metrics"][0]["name"] = "改坏"
    again = metrics.metric_dictionary()
    assert again["ontology"]["digest"] == meta["digest"]
    assert again["metrics"][0]["name"] != "改坏"


def _valid_payload():
    return ontology.load_snapshot()[0]


def test_validate_snapshot_rejects_corrupt_payloads():
    base = _valid_payload()
    bad_digest = copy.deepcopy(base)
    bad_digest["digest"] = "not-a-digest"
    with pytest.raises(ontology.OntologyError):
        ontology.validate_snapshot(bad_digest)

    bad_domain = copy.deepcopy(base)
    bad_domain["domain"] = "other-domain"
    with pytest.raises(ontology.OntologyError):
        ontology.validate_snapshot(bad_domain)

    missing_formula = copy.deepcopy(base)
    metric = next(e for e in missing_formula["entities"] if e.get("kind") == "metric")
    metric["attrs"].pop("formula")
    with pytest.raises(ontology.OntologyError):
        ontology.validate_snapshot(missing_formula)

    bad_layer = copy.deepcopy(base)
    metric = next(e for e in bad_layer["entities"] if e.get("kind") == "metric")
    metric["attrs"]["layer"] = "nonexistent"
    with pytest.raises(ontology.OntologyError):
        ontology.validate_snapshot(bad_layer)


def test_env_override_fails_closed_when_snapshot_missing(tmp_path, monkeypatch):
    monkeypatch.setenv(ontology.SNAPSHOT_ENV, str(tmp_path / "missing.json"))
    with pytest.raises(ontology.OntologyError):
        ontology.publication_meta()


def test_sync_snapshot_writes_validated_payload_atomically(tmp_path, monkeypatch):
    payload = _valid_payload()
    dest = tmp_path / "snapshot.json"
    dest.write_text('{"old": true}\n', encoding="utf-8")

    bad = copy.deepcopy(payload)
    bad["digest"] = "bad"
    monkeypatch.setattr(ontology, "pull_payload", lambda url, token, timeout=20.0: bad)
    with pytest.raises(ontology.OntologyError):
        ontology.sync_snapshot("https://example.invalid/ontology", "tok", dest)
    assert dest.read_text(encoding="utf-8") == '{"old": true}\n'  # unchanged

    monkeypatch.setattr(ontology, "pull_payload", lambda url, token, timeout=20.0: payload)
    out = ontology.sync_snapshot("https://example.invalid/ontology", "tok", dest)
    assert out["ok"] is True
    assert out["publication_version"] == payload["publication_version"]
    assert out["digest"] == payload["digest"]
    assert out["metrics"] == 24
    written = json.loads(dest.read_text(encoding="utf-8"))
    assert written["digest"] == payload["digest"]


def test_pull_payload_rejects_empty_url_or_token():
    with pytest.raises(ontology.OntologyError):
        ontology.pull_payload("", "tok")
    with pytest.raises(ontology.OntologyError):
        ontology.pull_payload("https://example.invalid/ontology", "")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.setenv("VAAS_DB_PATH", str(db_path))
    database.init_schema(db_path)
    return {"tmp": tmp_path, "db": db_path}


def test_scorecard_trend_weekly_report_carry_ontology_publication(env):
    meta = ontology.publication_meta()
    score = metrics.build_scorecard(anchor="2026-12-30")
    explain = metrics.build_trend(weeks=2, anchor="2026-12-30")
    report = weekly_report.build_weekly_report(anchor="2026-12-30", weeks=2)
    for obj in (score, explain, report):
        assert obj["ontology"] == meta
    assert "指标口径：知验台 `video-metrics`" in report["markdown"]
    assert f"发布 v{meta['publication_version']}" in report["markdown"]
    assert meta["digest"][:16] in report["markdown"]

    row = next(
        m for layer in score["layers"] if layer["key"] == "effect"
        for m in layer["metrics"] if m["key"] == "engagement_rate"
    )
    assert row["metric_id"] == "fd-caas.content.engagement_rate"
    assert row["ontology_ref"] == "fd-caas.content.engagement_rate@1"


def test_console_ontology_endpoint(env):
    from mcp_server.content_loop import console_server
    import http.client
    import threading

    srv = console_server.create_console_server(
        db_path=env["db"], downloads_root=env["tmp"], port=0, token="t",
    )
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        port = srv.server_address[1]

        def get(path):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            return resp.status, body

        status, body = get("/")
        assert status == 200
        html = body.decode("utf-8")
        assert 'id="ontology"' in html and "/api/content/ontology" in html
        assert "指标本体（知验台）" in html

        status, body = get("/api/content/ontology")
        assert status == 200
        data = json.loads(body)
        assert data["ok"] is True
        assert data["ontology"]["domain"] == "video-metrics"
        assert data["ontology"]["publication_version"] >= 1
        assert len(data["metrics"]) == 24
        er = next(m for m in data["metrics"] if m["key"] == "engagement_rate")
        assert er["formula"] == "(likes + comments + collects + shares) / views"
        assert er["ontology_ref"] == "fd-caas.content.engagement_rate@1"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)

def test_source_policy_derived_from_ontology():
    policy = ontology.source_policy()
    assert "fetch:<platform>" in policy["trusted_patterns"]
    assert "manual:*" in policy["trusted_patterns"]
    assert "demo:*" in policy["excluded_patterns"]
    assert "seed:*" in policy["excluded_patterns"]
    assert ontology.is_trusted_source("fetch:xiaohongshu", "xiaohongshu")
    assert ontology.is_trusted_source("manual:operator", "douyin")
    assert not ontology.is_trusted_source("fetch:xiaohongshu", "douyin")
    assert not ontology.is_trusted_source("fetch:weibo", "xiaohongshu")
    assert not ontology.is_trusted_source("demo:mock", "xiaohongshu")
    assert not ontology.is_trusted_source("seed:1", "douyin")
    assert not ontology.is_trusted_source("", "xiaohongshu")
    assert not ontology.is_trusted_source(None, "xiaohongshu")
    assert ontology.source_status("demo:mock", "xiaohongshu")["reason"] == "excluded_source"
    assert ontology.source_status("fetch:weibo", "xiaohongshu")["reason"] == "untrusted_source"
    assert ontology.source_status(None, "xiaohongshu")["reason"] == "missing_source"


def test_untrusted_snapshot_sources_are_excluded_from_all_read_surfaces(env):
    from mcp_server.content_loop import cadence, console, replay
    db = env["db"]

    def _exec(sql, params=()):
        conn = sqlite3.connect(str(db))
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _ok(views, likes, comments=0, collects=0, shares=0):
        return json.dumps({"status": "ok", "metrics": {
            "views": views, "likes": likes, "comments": comments,
            "collects": collects, "shares": shares,
        }})

    _exec(
        "INSERT INTO content_items (id, slug, title, status, source_evidence, review,"
        " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        ("i1", "i1", "t", "published", "{}", "{}",
         "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00"),
    )
    snaps = [
        ("i1", "xiaohongshu", "2026-12-29T10:00:00+08:00", "fetch:xiaohongshu",
         _ok(1000, 100, 20, 30, 10)),
        ("i1", "xiaohongshu", "2026-12-30T10:00:00+08:00", "demo:mock",
         _ok(1000, 500, 0, 0, 0)),
        ("i1", "xiaohongshu", "2026-12-29T11:00:00+08:00", "seed:1",
         json.dumps({"status": "error", "metrics": None})),
        ("i1", "xiaohongshu", "2026-12-30T11:00:00+08:00", "fetch:douyin",
         _ok(1000, 400, 0, 0, 0)),
        ("i1", "douyin", "2026-12-29T12:00:00+08:00", "demo:mock",
         _ok(1000, 300, 0, 0, 0)),
        ("i1", "xiaohongshu", "2026-12-28T10:00:00+08:00", "demo:mock",
         _ok(1000, 200, 0, 0, 0)),
    ]
    for row in snaps:
        _exec(
            "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
            " VALUES (?,?,?,?,?)",
            row,
        )

    weekly = metrics.weekly_review("2026-12-30")
    assert weekly["effect"]["snapshots"] == {"ok": 1, "error": 0}
    assert list(weekly["effect"]["platforms"]) == ["xiaohongshu"]
    p = weekly["effect"]["platforms"]["xiaohongshu"]
    assert p["items"] == 1
    assert p["engagement_rate_median"] == 0.16
    assert weekly["quality"]["snapshot_ok_rate"] == 1.0
    assert weekly["loop"]["snapshot_coverage"] == 1.0
    win = weekly["source_policy"]["window"]
    assert win["included_rows"] == 1
    assert win["excluded_rows"] == 5
    assert win["excluded_by_source"] == {
        "demo:mock": 3, "fetch:douyin": 1, "seed:1": 1,
    }
    assert win["excluded_reasons"] == {"excluded_source": 4, "untrusted_source": 1}
    assert weekly["source_policy"]["baseline"]["excluded_rows"] == 0

    score = metrics.build_scorecard("2026-12-30")
    assert score["source_policy"]["window"]["excluded_rows"] == 5
    effect_rows = {
        m["key"]: m for layer in score["layers"] if layer["key"] == "effect"
        for m in layer["metrics"]
    }
    assert effect_rows["engagement_rate"]["value"] == 0.16
    assert list(effect_rows["engagement_rate"]["platforms"]) == ["xiaohongshu"]
    assert effect_rows["views"]["platforms"]["xiaohongshu"]["value"] == 1000

    trend = metrics.build_trend(weeks=1, anchor="2026-12-30")
    assert trend["weeks"][0]["source_policy"]["excluded_rows"] == 5
    assert trend["source_policy"]["excluded_rows_total"] == 5
    assert trend["platforms"] == ["xiaohongshu"]

    report = weekly_report.build_weekly_report(anchor="2026-12-30", weeks=1)
    assert report["source_policy"]["excluded_rows_total"] == 5
    assert "已排除不可信快照 5 条" in report["markdown"]
    assert report["platforms"][0]["latest"] == 0.16

    view = console.content_item_view("i1")
    assert list(view["metrics"]) == ["xiaohongshu"]
    assert view["metrics"]["xiaohongshu"]["source"] == "fetch:xiaohongshu"
    assert view["metrics"]["xiaohongshu"]["engagement_rate"] == 0.16

    timeline = replay.build_timeline("i1")
    metrics_events = [e for e in timeline["events"] if e["type"] == "metrics"]
    assert len(metrics_events) == 1
    assert metrics_events[0]["source"] == "fetch:xiaohongshu"
    assert timeline["counts"]["metrics"] == 1

    board_29 = cadence.build_cadence_board(day="2026-12-29")
    slot = next(s for s in board_29["slots"] if s["key"] == "metrics_collected")
    assert slot["status"] == "ok" and slot["value"] == 1
    board_28 = cadence.build_cadence_board(day="2026-12-28")
    slot28 = next(s for s in board_28["slots"] if s["key"] == "metrics_collected")
    assert slot28["value"] == 0
