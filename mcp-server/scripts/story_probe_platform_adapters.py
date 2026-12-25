#!/usr/bin/env python3
"""故事探针：add-video-platform-adapters 的 3 条场景（平台适配器外置 + 健康读面 + 熔断 + 干跑探针）。

  acc-cvl-platform-1   适配器 profile 外置与读面：仓库 JSON 可加载（两平台 + 必填键）→ platform_health()
                       返回 adapter 元信息 + 两平台条目（cookie / circuit / hint）；VAAS_PLATFORM_ADAPTERS
                       指向改过 version 的文件 → 读回新 version 且抓取匹配串跟着变；坏 JSON → ok=false 回退默认
  acc-cvl-platform-2   连续失败熔断：同平台失败 3 次（阈值）→ status=paused；engagement_fetch 返回
                       platform_paused 且 transport 零调用；reply_send 抛 platform_paused 且 driver 零调用；
                       platform_health_reset 后恢复 healthy 并能正常抓取
  acc-cvl-platform-3   干跑探针：无 cookie → login_required 并计失败；假 probe driver 成功 → steps 全 ok、
                       连续失败清零、last_probe_result 记录；dom_changed / api_changed / probe_failed 分类
                       并计数；连续失败达阈值 paused 后 probe 成功解除熔断

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_platform_adapters.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-platform-adapters-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import fetchers, platform_adapters, platform_health, reply_send  # noqa: E402
from mcp_server.content_loop.platform_health import ProbeError  # noqa: E402
from mcp_server.content_loop.reply_send import ReplySendError  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-platform-1", "acc-cvl-platform-2", "acc-cvl-platform-3")

XHS_URL = "https://www.xiaohongshu.com/explore/probe-platform-adapters"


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
                                 "domain": ".xiaohongshu.com", "path": "/",
                                 "expires": 4102444800}]}),
        encoding="utf-8",
    )
    return cookie_dir


def _fresh(tmp, cookie_dir=None):
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_COOKIE_DIR"] = str(cookie_dir if cookie_dir is not None else tmp / "empty-cookies")
    os.environ["VAAS_PLATFORM_FETCH"] = "1"
    os.environ.pop("VAAS_PLATFORM_ADAPTERS", None)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    fetchers.set_transport(None)
    reply_send.set_driver(None)
    platform_health.set_probe_driver(None)
    return db


def _add_post(db, item_id, platform="xiaohongshu", url=XHS_URL):
    item = tools.content_item_get(item_id)
    slug = item["slug"]
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
                     (f"asset-{slug}", slug, "video", "published"))
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            (f"asset-{slug}", platform, url, "uploaded"),
        )
        conn.commit()
    finally:
        conn.close()


def _ok_probe_driver(calls):
    def drv(platform, url, *, cookies, timeout, profile):
        calls.append((platform, url))
        return {
            "comments_seen": 2,
            "steps": {"cookie": "ok", "comment_api": "ok", "comment_node": "ok",
                      "reply_button": "ok", "reply_input": "ok"},
        }
    return drv


def probe_platform_1(tmp):
    """acc-cvl-platform-1：profile 外置与健康读面；改 JSON 即生效；坏配置回退默认。"""
    _fresh(tmp)
    loaded = platform_adapters.load_config()
    check(loaded["ok"] is True and loaded["version"] >= 1, f"默认 profile 应可加载：{_short(loaded)}")
    check(tuple(loaded["config"]["platforms"].keys()) == ("xiaohongshu", "douyin"),
          f"默认平台应 xiaohongshu/douyin：{_short(loaded['config']['platforms'].keys())}")
    check(loaded["source"].endswith("scripts/policy/platform-adapters.json"),
          f"source 应指向仓内 profile：{loaded['source']}")
    for name, prof in loaded["config"]["platforms"].items():
        check(prof["account_file"].endswith("account.json") and prof["comment_api"]
              and prof["reply_api"] and prof["input_selectors"],
              f"{name} profile 缺字段：{_short(prof)}")

    board = tools.platform_health()
    check(board.get("ok") is True and board["adapter"]["ok"] is True,
          f"platform_health() 应 ok：{_short(board)}")
    check(board["adapter"]["version"] == loaded["version"], f"adapter 版本不一致：{_short(board['adapter'])}")
    check([p["platform"] for p in board["platforms"]] == ["xiaohongshu", "douyin"],
          f"平台列表不对：{_short(board['platforms'])}")
    check(board["counts"]["total"] == 2 and board["counts"]["attention"] == 2,
          f"无 cookie 应两平台都需关注：{_short(board['counts'])}")
    for entry in board["platforms"]:
        check(entry["cookie"]["ok"] is False and entry["needs_attention"] is True,
              f"无 cookie 应 needs_attention：{_short(entry)}")
        check("fd-vaas-login" in (entry["hint"] or ""),
              f"hint 应指向 fd-vaas-login：{_short(entry['hint'])}")
        check(entry["circuit"]["failure_threshold"] == 3 and entry["circuit"]["consecutive_failures"] == 0,
              f"默认熔断阈值应为 3：{_short(entry['circuit'])}")

    # 覆盖 profile：改 version 与 xiaohongshu.comment_api，不改代码即可生效
    data = json.loads(platform_adapters.DEFAULT_PATH.read_text(encoding="utf-8"))
    data["version"] = 99
    data["platforms"]["xiaohongshu"]["comment_api"] = ["comment/probeapi"]
    override = Path(tmp) / "override-adapters.json"
    override.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.environ["VAAS_PLATFORM_ADAPTERS"] = str(override)
    try:
        loaded2 = platform_adapters.load_config()
        check(loaded2["ok"] is True and loaded2["version"] == 99,
              f"覆盖 profile 应读回 version=99：{_short(loaded2)}")
        check(platform_adapters.get_profile("xiaohongshu")["comment_api"] == ("comment/probeapi",),
              "覆盖 profile 的 comment_api 应生效")
        check(fetchers._api_matches("xiaohongshu", "comments") == ("comment/probeapi",),
              "fetchers 抓取匹配串应跟着 profile 变")
        one = tools.platform_health("xiaohongshu")
        check(one.get("ok") is True and one["adapter"]["version"] == 99
              and one["platform"]["adapter"]["comment_api"] == ["comment/probeapi"],
              f"platform_health(platform) 应反映覆盖版本：{_short(one)}")

        # 坏 JSON：回退内置默认并报 ok=false + error
        bad = Path(tmp) / "bad-adapters.json"
        bad.write_text("{not-json", encoding="utf-8")
        os.environ["VAAS_PLATFORM_ADAPTERS"] = str(bad)
        loaded3 = platform_adapters.load_config()
        check(loaded3["ok"] is False and loaded3["error"], f"坏 profile 应报错：{_short(loaded3)}")
        check(set(loaded3["config"]["platforms"]) == {"xiaohongshu", "douyin"},
              f"坏 profile 应回退内置默认：{_short(loaded3)}")
        check(platform_adapters.get_profile("xiaohongshu")["comment_api"] == ("comment/page",),
              "坏 profile 回退后 comment_api 应为内置默认")
    finally:
        os.environ.pop("VAAS_PLATFORM_ADAPTERS", None)


def probe_platform_2(tmp):
    """acc-cvl-platform-2：连续失败 3 次熔断；抓取/回复不触网；reset 后恢复。"""
    cookies = _write_cookies(Path(tmp) / "cookies")
    db = _fresh(tmp, cookie_dir=cookies)
    item = tools.content_item_create(title="探针平台熔断", slug="probe-platform-circuit")
    _add_post(db, item["id"])

    healthy = tools.platform_health("xiaohongshu")
    check(healthy["platform"]["needs_attention"] is False
          and healthy["platform"]["status"] == "healthy",
          f"有 cookie 应 healthy：{_short(healthy['platform'])}")

    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("模拟接口改版")

    fetchers.set_transport(boom)
    outs = []
    for _ in range(3):
        outs.append(tools.engagement_fetch(item["id"], "xiaohongshu"))
    check(all(o.get("ok") is False and o.get("error") == "fetch_failed" for o in outs),
          f"前 3 次应 fetch_failed：{_short(outs)}")
    check(len(calls) == 3, f"前 3 次 transport 应各调 1 次，实际 {len(calls)}")

    after = tools.platform_health("xiaohongshu")["platform"]
    check(after["status"] == "paused" and after["circuit"]["consecutive_failures"] == 3,
          f"3 次失败后应 paused：{_short(after)}")
    check(after["needs_attention"] is True and after["hint"],
          f"paused 应 needs_attention 带 hint：{_short(after)}")
    check("fetch_failed" in (after["last_error"] or ""), f"last_error 应记 fetch_failed：{_short(after)}")

    # 熔断后抓取不触网
    paused_out = tools.engagement_fetch(item["id"], "xiaohongshu")
    check(paused_out.get("ok") is False and paused_out.get("error") == "platform_paused",
          f"熔断后应 platform_paused：{_short(paused_out)}")
    check(paused_out.get("platform") == "xiaohongshu" and paused_out.get("hint"),
          f"platform_paused 应带 platform/hint：{_short(paused_out)}")
    check(len(calls) == 3, f"熔断后 transport 不应再被调，实际 {len(calls)}")

    # 熔断后回复发送不启浏览器 / 不调 driver
    driver_calls = []
    reply_send.set_driver(lambda *a, **k: driver_calls.append(1) or {"sent": True})
    try:
        try:
            reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "你好")
            raise ProbeFail("熔断后 send_reply 应抛 platform_paused")
        except ReplySendError as exc:
            check(exc.code == "platform_paused", f"应 platform_paused，实际 {exc.code}")
        check(driver_calls == [], f"熔断后 driver 不应被调：{driver_calls}")
    finally:
        reply_send.set_driver(None)

    # reset 后恢复
    reset = tools.platform_health_reset("xiaohongshu", by="probe")
    check(reset.get("ok") is True and reset["status"] == "healthy"
          and reset["consecutive_failures"] == 0 and reset["last_reset_by"] == "probe",
          f"reset 应恢复 healthy：{_short(reset)}")
    check(tools.platform_health("xiaohongshu")["platform"]["status"] == "healthy",
          "reset 后读面应 healthy")

    fetchers.set_transport(lambda *a, **k: {"data": {"comments": [{"id": "c1", "content": "hi"}]}})
    ok_out = tools.engagement_fetch(item["id"], "xiaohongshu")
    check(ok_out.get("ok") is True, f"reset 后应可再抓取：{_short(ok_out)}")
    final = tools.platform_health("xiaohongshu")["platform"]
    check(final["status"] == "healthy" and final["circuit"]["consecutive_failures"] == 0,
          f"成功后应清零：{_short(final)}")
    check(final["needs_attention"] is False and final["last_success_at"],
          f"成功后不应再需关注：{_short(final)}")


def probe_platform_3(tmp):
    """acc-cvl-platform-3：干跑探针分类（login_required / dom_changed / api_changed / probe_failed + 成功解除熔断）。"""
    db = _fresh(tmp)
    platform_health.set_probe_driver(None)

    # 1) 无 cookie → login_required 且计失败
    no_cookie = tools.platform_health("xiaohongshu", probe=True, url=XHS_URL)
    check(no_cookie.get("ok") is False and no_cookie.get("error") == "login_required",
          f"无 cookie 应 login_required：{_short(no_cookie)}")
    check("fd-vaas-login" in (no_cookie.get("hint") or ""),
          f"login_required hint 应指向登录门户：{_short(no_cookie)}")
    st = platform_health.get_state("xiaohongshu")
    check(st["consecutive_failures"] == 1 and st["last_error"] == "login_required",
          f"无 cookie 探针应计 1 次失败：{_short(st)}")

    # 2) 有 cookie + 假 probe driver 成功 → steps 全 ok、清零、last_probe 记录
    cookies = _write_cookies(Path(tmp) / "cookies")
    os.environ["VAAS_COOKIE_DIR"] = str(cookies)
    calls = []
    platform_health.set_probe_driver(_ok_probe_driver(calls))
    try:
        ok = tools.platform_health("xiaohongshu", probe=True, url=XHS_URL)
        check(ok.get("ok") is True and ok.get("probe", {}).get("comments_seen") == 2,
              f"probe 成功应 ok：{_short(ok)}")
        steps = ok["probe"]["steps"]
        check(all(steps.get(k) == "ok" for k in
                  ("cookie", "comment_api", "comment_node", "reply_button", "reply_input")),
              f"steps 应全 ok：{_short(steps)}")
        check(calls == [("xiaohongshu", XHS_URL)], f"probe driver 参数不对：{calls}")
        st = platform_health.get_state("xiaohongshu")
        check(st["status"] == "healthy" and st["consecutive_failures"] == 0,
              f"probe 成功应清零：{_short(st)}")
        check(st["last_probe_at"] and st["last_probe_result"]["ok"] is True,
              f"应写 last_probe_at/result：{_short(st)}")

        # 3) 分类失败：dom_changed / api_changed / probe_failed 各计一次 → paused
        def make_fail(code):
            def drv(platform, url, *, cookies, timeout, profile):
                raise ProbeError(code, f"模拟 {code}", {"comment_api": "ok"})
            return drv

        for code in ("dom_changed", "api_changed", "probe_failed"):
            platform_health.set_probe_driver(make_fail(code))
            out = tools.platform_health("xiaohongshu", probe=True, url=XHS_URL)
            check(out.get("ok") is False and out.get("error") == code,
                  f"应分类为 {code}：{_short(out)}")
            check("platform-adapters.json" in (out.get("hint") or ""),
                  f"{code} hint 应指向 profile：{_short(out.get('hint'))}")
            st = platform_health.get_state("xiaohongshu")
            check(st["last_probe_result"]["error"] == code and st["last_error"] == code,
                  f"last_probe_result/last_error 应记 {code}：{_short(st)}")
        st = platform_health.get_state("xiaohongshu")
        check(st["status"] == "paused" and st["consecutive_failures"] == 3,
              f"3 次探针失败应 paused：{_short(st)}")
        board = tools.platform_health("xiaohongshu")["platform"]
        check(board["status"] == "paused" and "circuit_paused" in board["reasons"],
              f"读面应显示熔断：{_short(board)}")

        # 4) 探针成功解除熔断
        calls2 = []
        platform_health.set_probe_driver(_ok_probe_driver(calls2))
        recovered = tools.platform_health("xiaohongshu", probe=True, url=XHS_URL)
        check(recovered.get("ok") is True, f"paused 后 probe 成功应解除熔断：{_short(recovered)}")
        st = platform_health.get_state("xiaohongshu")
        check(st["status"] == "healthy" and st["consecutive_failures"] == 0,
              f"probe 成功应恢复 healthy：{_short(st)}")
        check(calls2 == [("xiaohongshu", XHS_URL)], f"恢复探针 driver 参数不对：{calls2}")
    finally:
        platform_health.set_probe_driver(None)
        fetchers.set_transport(None)
        reply_send.set_driver(None)


_PROBES = {
    "acc-cvl-platform-1": probe_platform_1,
    "acc-cvl-platform-2": probe_platform_2,
    "acc-cvl-platform-3": probe_platform_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_platform_adapters.py <acc-cvl-platform-* | all>", file=sys.stderr)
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