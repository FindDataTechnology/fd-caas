"""视频内容控制台 HTTP 服务（M12 / add-video-content-console）。只读，stdlib。

路由（全 GET）：
  /                               单页 HTML（templates/console/index.html）
  /api/content/board              台账列表（content_board）
  /api/content/item/<id_or_slug>  单条详情（content_item_view）
  /api/content/weekly?anchor=     周复盘（M11 weekly_review）
  /api/content/cadence?day=       舰队日节奏 9 槽（M10 build_cadence_board）
  /api/content/inbox?limit=       闸口待办（M8 build_inbox）
  /api/content/platforms          平台健康读面（add-video-platform-adapters build_board）
  /media/<relpath>                downloads 根内静态托管（越界 403）

错误约定：未知路径 / 未知 id → 404 {"error":"not_found"}；非法 anchor → 400 {"error":"invalid_day"}；
非法 limit → 400 {"error":"invalid_limit"}；媒体越界 → 403 {"error":"forbidden"}；非 GET → 405
{"error":"method_not_allowed"}。
"""

import argparse
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..db import database
from . import cadence, console, inbox
from . import metrics as metrics_core
from . import platform_health as platform_health_core

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766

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
            elif code in ("invalid_limit", "invalid_day"):
                self._error(400, code)
            else:
                self._error(500, "internal_error")
        except Exception:  # noqa: BLE001 - 不泄堆栈
            self._error(500, "internal_error")

    def _route(self):
        parsed = urlsplit(self.path)
        path = parsed.path or "/"
        qs = parse_qs(parsed.query)

        if path == "/":
            if not TEMPLATE_PATH.is_file():
                return self._error(500, "template_missing")
            return self._send_bytes(
                200, TEMPLATE_PATH.read_bytes(), "text/html; charset=utf-8"
            )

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

        if path.startswith("/media/"):
            return self._serve_media(path[len("/media/"):])

        return self._error(404, "not_found")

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

    # ── 非 GET 一律 405 ──
    def _method_not_allowed(self):
        self._error(405, "method_not_allowed")

    do_POST = _method_not_allowed
    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed
    do_HEAD = _method_not_allowed


def create_console_server(db_path=None, downloads_root=None, host=DEFAULT_HOST,
                          port=DEFAULT_PORT):
    """创建只读控制台 HTTP 服务（ThreadingHTTPServer；port=0 由 OS 分配端口）。"""
    if db_path is not None:
        os.environ["VAAS_DB_PATH"] = str(db_path)
        database.DB_PATH = Path(db_path)
    if downloads_root is not None:
        os.environ["VAAS_DOWNLOADS_DIR"] = str(downloads_root)
    server = ThreadingHTTPServer((host, port), _ConsoleHandler)
    server.daemon_threads = True
    server.downloads_root = console._downloads_root()
    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m mcp_server.content_loop.console_server",
        description="视频内容控制台（只读本地窗口：台账列表 / 详情 / 成片播放 / 闸口待办 / 周复盘 / 日节奏）",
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