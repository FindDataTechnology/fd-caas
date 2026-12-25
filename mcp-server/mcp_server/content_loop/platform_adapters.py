"""第三方平台适配器 profile 加载（add-video-platform-adapters）。

唯一平台差异源：`scripts/policy/platform-adapters.json`（VAAS_PLATFORM_ADAPTERS 可覆盖）。

- `load_config()` 读文件并与内置默认合并：缺文件 / 坏 JSON / 缺平台或缺必填键 → 回退内置默认并返回
  `ok=false` + `error`（绝不抛异常，保证抓取 / 回复主路径不因 profile 损坏而中断）。
- `get_profile(platform)` / `platforms()` / `account_files()` / `circuit_threshold()` 供 fetchers、
  reply_send、platform_health 共用。
- 内置默认与仓库 JSON 同值；改平台差异只改 JSON，不改代码。
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

PROFILE_ENV = "VAAS_PLATFORM_ADAPTERS"
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = REPO_ROOT / "scripts" / "policy" / "platform-adapters.json"
DEFAULT_FAILURE_THRESHOLD = 3

REQUIRED_PLATFORM_KEYS = (
    "account_file",
    "comment_api",
    "metrics_api",
    "reply_api",
    "comment_item_selectors",
    "reply_button_selectors",
    "input_selectors",
    "send_button_selectors",
)

DEFAULT_CONFIG: dict = {
    "schema": 1,
    "version": 0,
    "updated_at": None,
    "circuit": {"failure_threshold": DEFAULT_FAILURE_THRESHOLD},
    "platforms": {
        "xiaohongshu": {
            "label": "小红书",
            "account_file": "xiaohongshu_uploader/account.json",
            "comment_api": ["comment/page"],
            "metrics_api": ["/feed"],
            "reply_api": ["comment/post"],
            "comment_item_selectors": [
                "div.comment-item",
                ".comment-item",
                "[class*='comment-item']",
            ],
            "reply_button_selectors": [".reply", "button.reply", "[class*='reply']"],
            "reply_button_texts": ["回复"],
            "input_selectors": [
                "textarea",
                "input[type='text']",
                "[contenteditable='true']",
                "[contenteditable='']",
            ],
            "send_button_selectors": ["button.send", "button.submit", "[class*='send']"],
            "send_button_texts": ["发送"],
            "last_verified_at": None,
        },
        "douyin": {
            "label": "抖音",
            "account_file": "douyin_uploader/account.json",
            "comment_api": ["comment/list"],
            "metrics_api": ["aweme/detail"],
            "reply_api": ["comment/publish"],
            "comment_item_selectors": [
                "[data-e2e='comment-item']",
                "[class*='comment-item']",
            ],
            "reply_button_selectors": ["[data-e2e='comment-reply']", ".reply"],
            "reply_button_texts": ["回复"],
            "input_selectors": [
                "[data-e2e='comment-input']",
                "textarea",
                "[contenteditable='true']",
                "[contenteditable='']",
                "input[type='text']",
            ],
            "send_button_selectors": [
                "[data-e2e='comment-send']",
                "button.send",
                "[class*='send']",
            ],
            "send_button_texts": ["发送"],
            "last_verified_at": None,
        },
    },
}


def default_profile_path() -> Path:
    override = os.environ.get(PROFILE_ENV)
    if override:
        return Path(override)
    return DEFAULT_PATH


def _as_tuple(value, key: str) -> tuple:
    """选择器 / 接口匹配列表统一成非空 tuple[str]。"""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{key} 必须是非空字符串列表")
    out = tuple(str(v) for v in value if str(v))
    if not out:
        raise ValueError(f"{key} 必须是非空字符串列表")
    return out


def _merge_platform(platform: str, src: dict, defaults: dict) -> dict:
    if not isinstance(src, dict):
        raise ValueError(f"platforms.{platform} 必须是对象")
    for key in REQUIRED_PLATFORM_KEYS:
        if key not in src:
            raise ValueError(f"platforms.{platform} 缺少 {key}")
    merged = copy.deepcopy(defaults)
    merged.update(src)
    for key in (
        "comment_api",
        "metrics_api",
        "reply_api",
        "comment_item_selectors",
        "reply_button_selectors",
        "reply_button_texts",
        "input_selectors",
        "send_button_selectors",
        "send_button_texts",
    ):
        if key in merged:
            merged[key] = _as_tuple(merged[key], f"platforms.{platform}.{key}")
    merged["account_file"] = str(merged["account_file"])
    merged.setdefault("label", platform)
    merged.setdefault("last_verified_at", None)
    return merged


def _normalized_defaults() -> dict:
    """内置默认经 _merge_platform 规范化（列表字段统一成 tuple），供回退路径使用。"""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["platforms"] = {
        name: _merge_platform(name, prof, prof) for name, prof in cfg["platforms"].items()
    }
    return cfg


def _fallback(source: str, error: str, version: int = 0) -> dict:
    cfg = _normalized_defaults()
    cfg["version"] = version
    return {"version": version, "source": source, "ok": False, "error": error, "config": cfg}


def load_config(path=None) -> dict:
    """读 profile 并合并默认。返回 {version, source, ok, error, config}（永不抛异常）。

    config = {schema, version, updated_at, circuit:{failure_threshold}, platforms:{...}}；
    platforms 的列表字段统一为 tuple。
    """
    p = Path(path) if path is not None else default_profile_path()
    source = str(p)
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        return _fallback(source, f"profile 读取失败：{exc}")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return _fallback(source, f"profile 不是合法 JSON：{exc}")
    if not isinstance(data, dict):
        return _fallback(source, "profile 顶层必须是对象")
    raw_platforms = data.get("platforms")
    if not isinstance(raw_platforms, dict) or not raw_platforms:
        return _fallback(source, "profile 缺少 platforms 对象")
    try:
        version = int(data.get("version") or 0)
    except (TypeError, ValueError):
        return _fallback(source, "version 必须是整数")
    defaults = DEFAULT_CONFIG["platforms"]
    platforms: dict = {}
    try:
        # 以默认平台为基线（缺某平台段仍保留该平台默认），再用文件内容覆盖
        for name, dflt in defaults.items():
            src = raw_platforms.get(name, dflt)
            platforms[name] = _merge_platform(name, src, dflt)
        for name, src in raw_platforms.items():
            if name not in platforms:
                base = {
                    "account_file": f"{name}_uploader/account.json",
                    "label": name,
                }
                platforms[name] = _merge_platform(name, src, base)
    except ValueError as exc:
        return _fallback(source, str(exc))
    circuit = data.get("circuit") if isinstance(data.get("circuit"), dict) else {}
    threshold = circuit.get("failure_threshold", DEFAULT_FAILURE_THRESHOLD)
    try:
        threshold = int(threshold)
        if threshold < 1:
            raise ValueError
    except (TypeError, ValueError):
        return _fallback(source, "circuit.failure_threshold 必须是正整数")
    cfg = {
        "schema": int(data.get("schema") or 1),
        "version": version,
        "updated_at": data.get("updated_at"),
        "note": data.get("note"),
        "circuit": {"failure_threshold": threshold},
        "platforms": platforms,
    }
    return {"version": version, "source": source, "ok": True, "error": None, "config": cfg}


def get_profile(platform: str, path=None) -> dict:
    """取单个平台 profile；未知平台返回 {}（不抛异常）。"""
    cfg = load_config(path)["config"]
    return cfg["platforms"].get(platform) or {}


def platforms(path=None) -> tuple:
    return tuple(load_config(path)["config"]["platforms"].keys())


def account_files(path=None) -> dict:
    prof = load_config(path)["config"]["platforms"]
    return {name: p["account_file"] for name, p in prof.items()}


def circuit_threshold(path=None) -> int:
    return int(load_config(path)["config"]["circuit"]["failure_threshold"])


def summary(path=None) -> dict:
    """读面用元信息：{version, source, ok, error, updated_at}。"""
    loaded = load_config(path)
    cfg = loaded["config"]
    return {
        "version": loaded["version"],
        "source": loaded["source"],
        "ok": loaded["ok"],
        "error": loaded["error"],
        "updated_at": cfg.get("updated_at"),
    }