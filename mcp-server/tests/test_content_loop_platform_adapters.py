"""add-video-platform-adapters：适配器 profile 加载与回退（platform_adapters）测试。"""

import json

import pytest

from mcp_server.content_loop import fetchers, platform_adapters, reply_send

REQUIRED = (
    "account_file",
    "comment_api",
    "metrics_api",
    "reply_api",
    "comment_item_selectors",
    "reply_button_selectors",
    "input_selectors",
    "send_button_selectors",
)


def _write_profile(tmp_path, data):
    p = tmp_path / "adapters.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def test_default_profile_loads_from_repo(monkeypatch):
    monkeypatch.delenv("VAAS_PLATFORM_ADAPTERS", raising=False)
    loaded = platform_adapters.load_config()
    assert loaded["ok"] is True
    assert loaded["error"] is None
    assert loaded["version"] >= 1
    assert loaded["source"] == str(platform_adapters.DEFAULT_PATH)
    assert platform_adapters.DEFAULT_PATH.is_file()
    cfg = loaded["config"]
    assert tuple(cfg["platforms"].keys()) == ("xiaohongshu", "douyin")
    assert cfg["circuit"]["failure_threshold"] == 3
    for name, prof in cfg["platforms"].items():
        for key in REQUIRED:
            assert key in prof, (name, key)
        assert isinstance(prof["comment_api"], tuple) and prof["comment_api"]
        assert prof["account_file"].endswith("account.json")
    # fetchers / reply_send 从同一份 profile 派生
    assert fetchers.FETCH_PLATFORMS == platform_adapters.platforms()
    assert fetchers.ACCOUNT_FILES == platform_adapters.account_files()
    assert reply_send.SUPPORTED_PLATFORMS == ("xiaohongshu", "douyin")
    assert reply_send.PLATFORM_PROFILES["xiaohongshu"]["reply_api"] == ("comment/post",)


def test_env_override_flows_to_fetchers_and_reply_send(tmp_path, monkeypatch):
    data = json.loads(platform_adapters.DEFAULT_PATH.read_text(encoding="utf-8"))
    data["version"] = 7
    data["circuit"]["failure_threshold"] = 2
    data["platforms"]["xiaohongshu"]["comment_api"] = ["comment/newapi"]
    data["platforms"]["xiaohongshu"]["reply_button_texts"] = ["回评"]
    p = _write_profile(tmp_path, data)
    monkeypatch.setenv("VAAS_PLATFORM_ADAPTERS", str(p))

    loaded = platform_adapters.load_config()
    assert loaded["ok"] is True and loaded["version"] == 7
    assert loaded["source"] == str(p)
    assert platform_adapters.circuit_threshold() == 2
    assert platform_adapters.get_profile("xiaohongshu")["comment_api"] == ("comment/newapi",)
    assert platform_adapters.summary()["version"] == 7
    # 抓取匹配串按 profile 走
    assert fetchers._api_matches("xiaohongshu", "comments") == ("comment/newapi",)
    assert fetchers._api_matches("xiaohongshu", "metrics") == ("/feed",)
    # 回复选择器按 profile 走（profile_for 在覆盖时每次重读）
    assert reply_send.profile_for("xiaohongshu")["reply_button_texts"] == ("回评",)


def test_missing_file_falls_back_to_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_ADAPTERS", str(tmp_path / "nope.json"))
    loaded = platform_adapters.load_config()
    assert loaded["ok"] is False
    assert "profile 读取失败" in loaded["error"]
    assert loaded["version"] == 0
    assert set(loaded["config"]["platforms"]) == {"xiaohongshu", "douyin"}
    assert platform_adapters.get_profile("xiaohongshu")["comment_api"] == ("comment/page",)
    assert platform_adapters.circuit_threshold() == 3


def test_bad_json_falls_back_to_defaults(tmp_path, monkeypatch):
    p = tmp_path / "bad.json"
    p.write_text("{not-json", encoding="utf-8")
    monkeypatch.setenv("VAAS_PLATFORM_ADAPTERS", str(p))
    loaded = platform_adapters.load_config()
    assert loaded["ok"] is False
    assert "不是合法 JSON" in loaded["error"]
    assert set(loaded["config"]["platforms"]) == {"xiaohongshu", "douyin"}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("platforms"),
        lambda d: d["platforms"]["xiaohongshu"].pop("comment_api"),
        lambda d: d["platforms"]["xiaohongshu"].__setitem__("comment_api", []),
        lambda d: d["platforms"]["douyin"].__setitem__("input_selectors", ""),
        lambda d: d["circuit"].__setitem__("failure_threshold", 0),
        lambda d: d.__setitem__("version", "x"),
    ],
)
def test_invalid_profile_fields_fall_back(tmp_path, monkeypatch, mutate):
    data = json.loads(platform_adapters.DEFAULT_PATH.read_text(encoding="utf-8"))
    mutate(data)
    p = _write_profile(tmp_path, data)
    monkeypatch.setenv("VAAS_PLATFORM_ADAPTERS", str(p))
    loaded = platform_adapters.load_config()
    assert loaded["ok"] is False and loaded["error"]
    # 回退后仍是可用的内置默认
    assert platform_adapters.get_profile("xiaohongshu")["comment_api"] == ("comment/page",)
    assert platform_adapters.circuit_threshold() == 3


def test_unknown_platform_profile_empty():
    assert platform_adapters.get_profile("kuaishou") == {}