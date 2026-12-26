"""视频内容控制台 HTTP 服务（M12 / add-video-content-console；add-video-console-actions 加本地管理动作）。

读路由（GET，只读）：
  /                               单页 HTML（templates/console/index.html，注入本次会话令牌）
  /api/content/board              台账列表（content_board）
  /api/content/item/<id_or_slug>  单条详情（content_item_view）
  /api/content/weekly?anchor=     周复盘（M11 weekly_review）
  /api/content/scorecard?anchor=  指标体检（24 指标四层 scorecard + 基线判定）
  /api/content/ontology          指标本体（知验台发布版本：定义/公式/来源/边界 + 发布 digest）
  /api/content/trend?weeks=&anchor=  多周指标趋势（1..12 周，默认 4；时间升序；含 series 平台维度对比）
  /api/content/reports?limit=     已生成周报读面（weekly_reports；limit 1..100，默认 10，新→旧）
  /api/content/cadence?day=       舰队日节奏 9 槽（M10 build_cadence_board）
  /api/content/inbox?limit=       闸口待办（M8 build_inbox）
  /api/content/platforms          平台健康读面（add-video-platform-adapters build_board）
  /media/<relpath>                downloads 根内静态托管（越界 403）

写路由（POST，必须带 X-VAAS-Console-Token，与 server.console_token 一致）：
  /api/content/review             审片结论（review_submit；passed=true 推 reviewed）
  /api/content/reply/approve      批准并发送回复（engagement_reply；走回复闸静音/限流/真实 transport）
  /api/content/reply/record       记录线程处置（engagement_record：replied / ignored / escalated）
  /api/content/platforms/reset    解除平台熔断（platform_health_reset）
  /api/content/platforms/probe    平台干跑探针（platform_health(probe=True)；不输入不发送）
  /api/content/sync               批量采集已发布内容的评论与指标（content_sync；可带 item/platform/limit/comments/metrics）
  /api/content/reports/generate   生成并落库周报（weekly_report.generate_weekly_report(trigger="console")；同周幂等）
  /api/content/sync/history       同步运行记录读面（sync_runs；limit 1..100，新→旧）

错误约定：未知路径 / 未知 id → 404 {"error":"not_found"}；非法 anchor → 400 {"error":"invalid_day"}；
非法 limit → 400 {"error":"invalid_limit"}；媒体越界 → 403 {"error":"forbidden"}；写路由缺/错令牌 →
403 {"error":"forbidden"}；写请求体非 JSON 对象或缺必填 → 400 {"error":"invalid_body"}；对已知读路由
发 POST 或对写路由发 GET → 405 {"error":"method_not_allowed"}。业务拒绝（核心函数返回 ok=false 且非
not_found/unknown_platform）走 200 + 原样 JSON（周报生成同周幂等返回 ok=true, not_due=true）。
"""

import argparse
import hmac
import html
import json
import mimetypes
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..db import database
from . import cadence, console, inbox
from . import metrics as metrics_core
from . import ontology as ontology_core
from . import platform_health as platform_health_core
from . import review as review_core
from . import sync as sync_core
from . import weekly_report as weekly_report_core

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766
TOKEN_HEADER = "X-VAAS-Console-Token"
TOKEN_PLACEHOLDER = "__VAAS_CONSOLE_TOKEN__"
MAX_BODY_BYTES = 64 * 1024

WRITE_ROUTES = (
    "/api/content/review",
    "/api/content/reply/approve",
    "/api/content/reply/record",
    "/api/content/platforms/reset",
    "/api/content/platforms/probe",
    "/api/content/sync",
    "/api/content/reports/generate",
)

_READ_EXACT = ("/api/content/board", "/api/content/weekly", "/api/content/cadence",
               "/api/content/inbox", "/api/content/platforms", "/api/content/sync/history",
               "/api/content/scorecard", "/api/content/trend", "/api/content/reports",
               "/api/content/ontology")

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "console" / "index.html"

MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
}


def _first(qs, name):
    vals = qs.get(name)
    if not vals:
        return None
    return vals[0]


def _int_param(qs, name):
    raw = _first(qs, name)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValueError("invalid_limit")


class _ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "VaasContentConsole/1"

    def log_message(self, fmt, *args):  # noqa: A003 - 静默，不刷 stderr
        return

    # ── 响应辅助 ──
    def _send_bytes(self, status, body, content_type, cache=True):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _error(self, status, code):
        self._send_json(status, {"error": code})

    # ── 路由 ──
    def do_GET(self):  # noqa: N802
        try:
            self._route()
        except ValueError as exc:
            code = str(exc)
            if code == "not_found":
                self._error(404, "not_found")
            elif code in ("invalid_limit", "invalid_day", "invalid_weeks"):
                self._error(400, code)
            else:
                self._error(500, "internal_error")
        except Exception:  # noqa: BLE001 - 不泄堆栈
            self._error(500, "internal_error")

    def _route(self):
        parsed = urlsplit(self.path)
        path = parsed.path or "/"
        qs = parse_qs(parsed.query)

        if path in WRITE_ROUTES:
            return self._error(405, "method_not_allowed")

        if path == "/":
            return self._serve_template()

        if path == "/api/content/board":
            status = _first(qs, "status") or None
            q = _first(qs, "q") or None
            limit = _int_param(qs, "limit")
            data = console.content_board(status, q, limit)
            return self._send_json(200, data)

        if path.startswith("/api/content/item/"):
            rest = path[len("/api/content/item/"):]
            if not rest or "/" in rest:
                return self._error(404, "not_found")
            try:
                data = console.content_item_view(unquote(rest))
            except ValueError as exc:
                if str(exc) == "not_found":
                    return self._error(404, "not_found")
                raise
            return self._send_json(200, data)

        if path == "/api/content/weekly":
            anchor = _first(qs, "anchor") or None
            try:
                data = metrics_core.weekly_review(anchor=anchor)
            except ValueError as exc:
                if str(exc) == "invalid_day":
                    return self._error(400, "invalid_day")
                raise
            return self._send_json(200, data)

        if path == "/api/content/ontology":
            return self._send_json(200, ontology_core.document())

        if path == "/api/content/scorecard":
            anchor = _first(qs, "anchor") or None
            try:
                data = metrics_core.build_scorecard(anchor=anchor)
            except ValueError as exc:
                if str(exc) == "invalid_day":
                    return self._error(400, "invalid_day")
                raise
            return self._send_json(200, data)

        if path == "/api/content/trend":
            anchor = _first(qs, "anchor") or None
            raw_weeks = _first(qs, "weeks")
            weeks = None
            if raw_weeks is not None and raw_weeks != "":
                try:
                    weeks = int(raw_weeks)
                except ValueError:
                    return self._error(400, "invalid_weeks")
            try:
                data = metrics_core.build_trend(
                    weeks=metrics_core.TREND_DEFAULT_WEEKS if weeks is None else weeks,
                    anchor=anchor,
                )
            except ValueError as exc:
                if str(exc) in ("invalid_day", "invalid_weeks"):
                    return self._error(400, str(exc))
                raise
            return self._send_json(200, data)

        if path == "/api/content/reports":
            limit = _int_param(qs, "limit")
            try:
                data = weekly_report_core.list_weekly_reports(
                    limit=weekly_report_core.REPORT_DEFAULT_LIMIT if limit is None else limit
                )
            except ValueError as exc:
                if str(exc) == "invalid_limit":
                    return self._error(400, "invalid_limit")
                raise
            return self._send_json(200, data)

        if path == "/api/content/cadence":
            day = _first(qs, "day") or None
            try:
                data = cadence.build_cadence_board(day=day)
            except ValueError as exc:
                if str(exc) == "invalid_day":
                    return self._error(400, "invalid_day")
                raise
            return self._send_json(200, data)

        if path == "/api/content/inbox":
            limit = _int_param(qs, "limit")
            try:
                data = inbox.build_inbox(20 if limit is None else limit)
            except ValueError as exc:
                if str(exc) == "invalid_limit":
                    return self._error(400, "invalid_limit")
                raise
            return self._send_json(200, data)

        if path == "/api/content/platforms":
            data = platform_health_core.build_board()
            return self._send_json(200, {"ok": True, **data})

        if path == "/api/content/sync/history":
            limit = _int_param(qs, "limit")
            try:
                data = sync_core.list_sync_runs(limit=20 if limit is None else limit)
            except ValueError as exc:
                if str(exc) == "invalid_limit":
                    return self._error(400, "invalid_limit")
                raise
            return self._send_json(200, data)

        if path.startswith("/media/"):
            return self._serve_media(path[len("/media/"):])

        return self._error(404, "not_found")

    def _serve_template(self):
        if not TEMPLATE_PATH.is_file():
            return self._error(500, "template_missing")
        text = TEMPLATE_PATH.read_text(encoding="utf-8")
        token = html.escape(str(getattr(self.server, "console_token", "") or ""), quote=True)
        text = text.replace(TOKEN_PLACEHOLDER, token)
        return self._send_bytes(200, text.encode("utf-8"), "text/html; charset=utf-8")

    def _serve_media(self, raw):
        rel = unquote(raw)
        if "\x00" in rel:
            return self._error(403, "forbidden")
        parts = rel.split("/")
        if any(seg == ".." for seg in parts):
            return self._error(403, "forbidden")
        root = self.server.downloads_root
        try:
            target = (root / rel).resolve()
        except OSError:
            return self._error(404, "not_found")
        if not target.is_relative_to(root):
            return self._error(403, "forbidden")
        if not target.is_file():
            return self._error(404, "not_found")
        body = target.read_bytes()
        ctype = (
            MEDIA_TYPES.get(target.suffix.lower())
            or mimetypes.guess_type(target.name)[0]
            or "application/octet-stream"
        )
        return self._send_bytes(200, body, ctype)

    # ── 写路由（POST + 本地会话令牌） ──
    def _is_read_route(self, path):
        return (
            path == "/"
            or path.startswith("/media/")
            or path in _READ_EXACT
            or path.startswith("/api/content/item/")
        )

    def _read_json_body(self):
        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len if raw_len not in (None, "") else 0)
        except ValueError:
            raise ValueError("invalid_body")
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("invalid_body")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise ValueError("invalid_body")
        if not isinstance(data, dict):
            raise ValueError("invalid_body")
        return data

    def _send_result(self, result):
        if isinstance(result, dict) and result.get("ok") is False and result.get("error") in (
            "not_found", "unknown_platform"
        ):
            return self._send_json(404, result)
        return self._send_json(200, result)

    def do_POST(self):  # noqa: N802
        try:
            self._route_post()
        except ValueError as exc:
            if str(exc) == "invalid_body":
                return self._error(400, "invalid_body")
            return self._error(500, "internal_error")
        except Exception:  # noqa: BLE001 - 不泄堆栈
            return self._error(500, "internal_error")

    def _route_post(self):
        parsed = urlsplit(self.path)
        path = parsed.path or "/"
        if path not in WRITE_ROUTES:
            if self._is_read_route(path):
                return self._error(405, "method_not_allowed")
            return self._error(404, "not_found")

        supplied = self.headers.get(TOKEN_HEADER) or ""
        expected = str(getattr(self.server, "console_token", "") or "")
        if not expected or not hmac.compare_digest(
            supplied.encode("utf-8"), expected.encode("utf-8")
        ):
            return self._error(403, "forbidden")

        body = self._read_json_body()

        if path == "/api/content/review":
            item = _require_str(body, "item")
            passed = body.get("passed")
            if not isinstance(passed, bool):
                raise ValueError("invalid_body")
            reviewer = _optional_str(body, "reviewer") or "operator"
            result = review_core.review_submit(
                item, passed, issues=body.get("issues"), checks=body.get("checks"),
                reviewer=reviewer, note=body.get("note"),
            )
            return self._send_result(result)

        from ..tools import content_loop as tools  # 延迟导入，避免工具面注册循环依赖

        if path == "/api/content/reply/approve":
            thread_id = _require_str(body, "thread_id")
            message_id = body.get("message_id")
            if message_id is not None and (
                isinstance(message_id, bool) or not isinstance(message_id, int)
            ):
                raise ValueError("invalid_body")
            approved_by = _optional_str(body, "approved_by") or "operator"
            result = tools.engagement_reply(
                thread_id, message_id=message_id, approved_by=approved_by,
                url=body.get("url"), now=body.get("now"),
            )
            return self._send_result(result)

        if path == "/api/content/reply/record":
            thread_id = _require_str(body, "thread_id")
            outcome = _require_str(body, "outcome")
            result = tools.engagement_record(thread_id, outcome, note=body.get("note"))
            return self._send_result(result)

        if path == "/api/content/reports/generate":
            anchor = _optional_str(body, "anchor")
            weeks = body.get("weeks", 4)
            if isinstance(weeks, bool) or not isinstance(weeks, int):
                raise ValueError("invalid_body")
            force = body.get("force", False)
            if not isinstance(force, bool):
                raise ValueError("invalid_body")
            try:
                result = weekly_report_core.generate_weekly_report(
                    anchor=anchor, weeks=weeks, trigger="console", force=force,
                )
            except ValueError as exc:
                code = str(exc)
                if code in ("invalid_day", "invalid_weeks"):
                    return self._error(400, code)
                raise
            return self._send_result(result)

        if path == "/api/content/platforms/reset":
            platform = _require_str(body, "platform")
            by = _optional_str(body, "by") or "operator"
            result = tools.platform_health_reset(platform, by=by)
            return self._send_result(result)

        if path == "/api/content/platforms/probe":
            platform = _require_str(body, "platform")
            url = body.get("url")
            if url is not None and not isinstance(url, str):
                raise ValueError("invalid_body")
            result = tools.platform_health(platform, probe=True, url=url)
            return self._send_result(result)

        # /api/content/sync
        item = _optional_str(body, "item")
        platform = _optional_str(body, "platform")
        limit = body.get("limit", 20)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0 or limit > 100:
            raise ValueError("invalid_body")
        comments = body.get("comments", True)
        metrics = body.get("metrics", True)
        if (
            not isinstance(comments, bool)
            or not isinstance(metrics, bool)
            or (not comments and not metrics)
        ):
            raise ValueError("invalid_body")
        try:
            result = sync_core.sync_published(
                content_item_id=item, platform=platform, limit=limit,
                comments=comments, metrics=metrics, trigger="console",
            )
        except sync_core.SyncError:
            raise ValueError("invalid_body")
        return self._send_result(result)

    # ── 其余非 GET/POST 一律 405 ──
    def _method_not_allowed(self):
        self._error(405, "method_not_allowed")

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed
    do_HEAD = _method_not_allowed


def _require_str(body, key):
    val = body.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError("invalid_body")
    return val.strip()


def _optional_str(body, key):
    val = body.get(key)
    if val is None:
        return None
    if not isinstance(val, str):
        raise ValueError("invalid_body")
    val = val.strip()
    return val or None


def create_console_server(db_path=None, downloads_root=None, host=DEFAULT_HOST,
                          port=DEFAULT_PORT, token=None):
    """创建本地视频内容控制台 HTTP 服务（port=0 由 OS 分配端口；token 缺省随机生成）。"""
    if db_path is not None:
        os.environ["VAAS_DB_PATH"] = str(db_path)
        database.DB_PATH = Path(db_path)
    if downloads_root is not None:
        os.environ["VAAS_DOWNLOADS_DIR"] = str(downloads_root)
    server = ThreadingHTTPServer((host, port), _ConsoleHandler)
    server.daemon_threads = True
    server.downloads_root = console._downloads_root()
    server.console_token = token if token else secrets.token_urlsafe(18)
    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m mcp_server.content_loop.console_server",
        description=("视频内容控制台（本地窗口：台账 / 详情 / 成片播放 / 闸口待办 / 周复盘 / 日节奏 / 平台健康；"
                     "管理动作：审片、回复批准/记录、平台复位/干跑探针、采集全部，页面内注入本地会话令牌）"),
    )
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", default=None, help="VAAS sqlite 路径（默认 VAAS_DB_PATH / data/vaas.db）")
    parser.add_argument("--downloads", default=None, help="downloads 根目录（默认 <repo>/downloads）")
    args = parser.parse_args(argv)
    server = create_console_server(
        db_path=args.db, downloads_root=args.downloads, host=args.host, port=args.port
    )
    host, port = server.server_address[0], server.server_address[1]
    print(f"视频内容控制台: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())