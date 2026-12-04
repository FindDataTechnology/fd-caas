"""车道台账陈旧度回归：`down` 会阻断上游探测，所以判定会自己变旧，而旧判定两个方向都错。

背景（2026-11-14 实况）：图像车道 11-11 判 `down` 之后，再没有任何东西去打上游
（车道闸先拒 ⇒ 请求到不了上游 ⇒ `last_verified` 不前进）。三天后这条 `down`
既可能仍然为真，也可能上游早就解封——**光看台账分不出来**。
所以台账必须自带「多久算旧」，且**判不出时不许当新鲜**。

判据不手抄：直接 import 真实模块，只替换 `load_lane_health`（数据来源），
`lane_health()` / `annotate()` 的真实分支全部跑到。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from mcp_server import lane_health as lh


def _with_ledger(monkeypatch, lanes: dict):
    monkeypatch.setattr(lh, "load_lane_health", lambda *a, **k: {"lanes": lanes})


def _iso(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


@pytest.fixture(autouse=True)
def _clear_ledger_cache():
    """load_lane_health 是 lru_cache：临时台账不能在测试间泄漏到别的用例。"""
    real = lh.load_lane_health  # 捕获未被打桩的 lru 包装（monkeypatch 恢复更晚）
    real.cache_clear()
    yield
    real.cache_clear()


def test_fresh_verdict_is_not_stale(monkeypatch):
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(1)}})
    view = lh.lane_health("image", "ciyuan")
    assert view["health"] == "down"
    assert view["stale"] is False
    assert view["age_days"] == 1


def test_old_verdict_is_stale(monkeypatch):
    """11-11 → 11-14 正是这个形态（3 天）。"""
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(3)}})
    assert lh.lane_health("image", "ciyuan")["stale"] is False

    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(9)}})
    view = lh.lane_health("image", "ciyuan")
    assert view["stale"] is True and view["age_days"] == 9


def test_per_entry_budget_overrides_default(monkeypatch):
    """小时级车道可以把自己的复验周期压短。"""
    _with_ledger(monkeypatch, {"image.ciyuan": {
        "health": "active", "last_verified": _iso(2), "stale_after_days": 1}})
    assert lh.lane_health("image", "ciyuan")["stale"] is True


def test_unparseable_date_is_unknown_not_fresh(monkeypatch):
    """判不出不许当绿：日期坏了要如实报 None。"""
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": "not-a-date"}})
    view = lh.lane_health("image", "ciyuan")
    assert view["stale"] is None and view["age_days"] is None


def test_missing_date_is_unknown_not_fresh(monkeypatch):
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "active"}})
    assert lh.lane_health("image", "ciyuan")["stale"] is None


def test_unknown_lane_stays_degraded_and_unknown(monkeypatch):
    _with_ledger(monkeypatch, {})
    view = lh.lane_health("image", "ghost")
    assert view["health"] == "degraded"
    assert view["stale"] is None


def test_annotate_carries_staleness_to_discovery_surface(monkeypatch):
    """发现面（registry_list_generators）要能看见 stale，否则等于没有。"""
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(30)}})
    entries = [{"name": "seedream-ciyuan", "provider": "ciyuan"}]
    lh.annotate(entries, "image")
    assert entries[0]["lane"]["health"] == "down"
    assert entries[0]["lane"]["stale"] is True
    assert entries[0]["lane"]["age_days"] == 30


def test_lane_down_predicate_unaffected(monkeypatch):
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(99)}})
    assert lh.lane_down("image", "ciyuan") is True
    assert lh.lane_down("image", "volcengine") is False  # unknown ≠ down


# ── fix-lane-health-stale-down-reverify ────────────────────────────────────
# stale down 不再在调上游前硬拒：先把这次真实调用当重验，结果写回台账。
# fresh down 仍然直接拒绝（避免每次请求烧探测）。

def _isolated_ledger(monkeypatch, tmp_path, lanes=None):
    import json
    path = tmp_path / "lane_health.json"
    path.write_text(json.dumps({"lanes": lanes or {}}), encoding="utf-8")
    monkeypatch.setattr(lh, "_HEALTH_PATH", path)
    monkeypatch.setattr(lh, "_OVERRIDES", {})
    lh.load_lane_health.cache_clear()
    return path


def test_lane_needs_reverify_splits_stale_from_fresh(monkeypatch):
    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(12)}})
    assert lh.lane_needs_reverify("image", "ciyuan") is True
    # 纯谓词语义不变：stale down 仍是 down（供发现面/上层分类）。
    assert lh.lane_down("image", "ciyuan") is True

    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(0)}})
    assert lh.lane_needs_reverify("image", "ciyuan") is False


def test_record_verification_recovers_stale_lane(monkeypatch, tmp_path):
    path = _isolated_ledger(monkeypatch, tmp_path, {
        "image.ciyuan": {"health": "down", "reason_class": "upstream_blocked",
                         "last_verified": _iso(59)}})
    view = lh.record_verification("image", "ciyuan", ok=True)
    assert view["health"] == "active" and view["stale"] is False
    on_disk = __import__("json").loads(path.read_text(encoding="utf-8"))
    assert on_disk["lanes"]["image.ciyuan"]["health"] == "active"
    assert on_disk["lanes"]["image.ciyuan"]["last_verified"] == date.today().isoformat()


def test_gate_allows_stale_down_to_reverify_and_refuses_fresh_down(monkeypatch, tmp_path):
    from mcp_server.generators import runtime as rt
    from mcp_server import credentials as creds
    from mcp_server.credentials import CredentialUnavailable

    monkeypatch.setenv("VAAS_HOSTED", "1")
    monkeypatch.setattr(rt, "current_owner", lambda: "service")
    monkeypatch.setattr(creds, "provider_peek", lambda kind: "ciyuan")
    monkeypatch.setattr(rt, "resolve", lambda kind, provider_hint="volcengine": {
        "source": "pool", "api_key": "k", "base_url": None, "model": None,
        "voice": None, "provider": "ciyuan", "path": "vaas/pool/x/image"})
    monkeypatch.setattr(rt, "subprocess_env", lambda resolved, kind: {})

    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(59)}})
    ctx = rt.prepare("image", {"prompt": "x"})          # 旧实现此处硬拒
    assert ctx["reverify_lane"] == ("image", "ciyuan")

    _with_ledger(monkeypatch, {"image.ciyuan": {"health": "down", "last_verified": _iso(0)}})
    with pytest.raises(CredentialUnavailable, match="lane_down"):
        rt.prepare("image", {"prompt": "x"})


def test_run_bridge_success_turns_stale_lane_active(monkeypatch, tmp_path):
    from mcp_server.generators import runtime as rt
    _isolated_ledger(monkeypatch, tmp_path, {
        "image.ciyuan": {"health": "down", "reason_class": "upstream_blocked",
                         "last_verified": _iso(59)}})
    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": "{}"})())
    rt.run_bridge(["python", "bridgy.py", "image"],
                  {"env": {}, "reverify_lane": ("image", "ciyuan")})
    assert lh.lane_health("image", "ciyuan")["health"] == "active"


def test_run_bridge_transient_failure_keeps_stale_verdict_for_next_probe(monkeypatch, tmp_path):
    """瞬时失败（5xx/超时）不是「仍然被封」的证据，不能刷成 fresh-down 锁 7 天。"""
    import subprocess
    from mcp_server.generators import runtime as rt
    from mcp_server import credentials as creds
    _isolated_ledger(monkeypatch, tmp_path, {
        "image.ciyuan": {"health": "down", "reason_class": "upstream_blocked",
                         "last_verified": _iso(59)}})

    def boom(*a, **k):
        raise subprocess.CalledProcessError(1, "bridgy.py", stderr="HTTP 502 upstream_error")
    monkeypatch.setattr(rt.subprocess, "run", boom)
    with pytest.raises(subprocess.CalledProcessError):
        rt.run_bridge(["python", "bridgy.py", "image"],
                      {"env": {}, "reverify_lane": ("image", "ciyuan")})

    view = lh.lane_health("image", "ciyuan")
    assert view["health"] == "down" and view["stale"] is True   # 旧判定原样保留
    assert view["age_days"] == 59

    # 下一轮仍会先重验，而不是直接硬拒。
    monkeypatch.setenv("VAAS_HOSTED", "1")
    monkeypatch.setattr(rt, "current_owner", lambda: "service")
    monkeypatch.setattr(creds, "provider_peek", lambda kind: "ciyuan")
    monkeypatch.setattr(rt, "resolve", lambda kind, provider_hint="volcengine": {
        "source": "pool", "api_key": "k", "base_url": None, "model": None,
        "voice": None, "provider": "ciyuan", "path": "vaas/pool/x/image"})
    monkeypatch.setattr(rt, "subprocess_env", lambda resolved, kind: {})
    assert rt.prepare("image", {"prompt": "x"})["reverify_lane"] == ("image", "ciyuan")


def test_run_bridge_deterministic_block_records_fresh_down(monkeypatch, tmp_path):
    """确定性 upstream_block（no eligible accounts）才写 fresh-down，后续直接拒。"""
    import subprocess
    from mcp_server.generators import runtime as rt
    from mcp_server import credentials as creds
    from mcp_server.credentials import CredentialUnavailable
    _isolated_ledger(monkeypatch, tmp_path, {
        "image.ciyuan": {"health": "down", "reason_class": "upstream_blocked",
                         "last_verified": _iso(59)}})

    def boom(*a, **k):
        raise subprocess.CalledProcessError(1, "bridgy.py", stderr="No eligible Seedance accounts")
    monkeypatch.setattr(rt.subprocess, "run", boom)
    with pytest.raises(subprocess.CalledProcessError):
        rt.run_bridge(["python", "bridgy.py", "image"],
                      {"env": {}, "reverify_lane": ("image", "ciyuan")})

    view = lh.lane_health("image", "ciyuan")
    assert view["health"] == "down" and view["stale"] is False
    assert "re-verification failed" in view["reason"]

    monkeypatch.setenv("VAAS_HOSTED", "1")
    monkeypatch.setattr(rt, "current_owner", lambda: "service")
    monkeypatch.setattr(creds, "provider_peek", lambda kind: "ciyuan")
    with pytest.raises(CredentialUnavailable, match="lane_down"):
        rt.prepare("image", {"prompt": "x"})
