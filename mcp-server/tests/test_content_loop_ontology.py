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