"""HTTP 广播服务：直播显示页面、SSE 实时推送与旧版兼容接口。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .config import ConfigManager
from .state import AppState
from .themes import PRESETS, apply_preset, preset_public

MAX_BODY = 64 * 1024


class PulseHttpServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, server_address: tuple[str, int], state: AppState, config: ConfigManager, base_dir: Path):
        super().__init__(server_address, PulseRequestHandler)
        self.state = state
        self.cm = config
        self.base_dir = Path(base_dir)
        self.stop_event = threading.Event()

    def index_html(self) -> str:
        template = (self.base_dir / "web" / "index.html").read_text(encoding="utf-8")
        boot: dict[str, Any] = self.state.snapshot(display=self.cm.get_display())
        boot["presets"] = preset_public()
        boot_json = json.dumps(boot, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        return template.replace("__PULSECAST_BOOT_DATA__", boot_json)

    def state_payload(self, include_devices: bool = False) -> dict[str, Any]:
        payload = self.state.snapshot(display=self.cm.get_display(), include_devices=include_devices)
        payload["presets"] = preset_public()
        return payload

    def server_close(self) -> None:
        self.stop_event.set()
        super().server_close()


class PulseRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PulseCast/2.0"
    sys_version = ""

    # 抑制默认 stderr 访问日志（pythonw 下 stderr 可能不存在）
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return

    # ------------------------------------------------------------------ 基础响应
    def _headers(self, content_type: str, length: int | None, cors: bool = False, extra: dict[str, str] | None = None) -> None:
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cors:
            self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra or {}).items():
            self.send_header(k, v)

    def _send_bytes(self, status: int, body: bytes, content_type: str, cors: bool = False, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self._headers(content_type, len(body), cors, extra)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

    def _send_text(self, status: int, text: str, content_type: str = "text/plain; charset=utf-8", cors: bool = False) -> None:
        self._send_bytes(status, text.encode("utf-8"), content_type, cors)

    def _send_json(self, obj: Any, status: int = 200, cors: bool = False) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", cors)

    def _send_empty(self, status: int, cors: bool = False) -> None:
        self.send_response(status)
        if cors:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("Content-Length 无效")
        if length < 0 or length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("请求体不是有效的 JSON")
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    @property
    def app(self) -> PulseHttpServer:
        return self.server  # type: ignore[return-value]

    # ------------------------------------------------------------------ 路由
    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send_empty(204, cors=True)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        path = unquote(parts.path) or "/"
        query = parse_qs(parts.query)
        srv = self.app
        try:
            if path in ("/", "/index.html", "/editor", "/studio", "/editor/"):
                try:
                    html = srv.index_html()
                except OSError as exc:
                    self._send_text(500, f"显示页面文件缺失或无法读取：{exc}")
                    return
                self._send_bytes(200, html.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/favicon.ico":
                self._send_empty(204)
                return
            if path == "/heartrate":
                snap = srv.state.snapshot()
                value = snap["bpm"] if snap["live"] and snap["bpm"] is not None else 0
                self._send_text(200, str(value), cors=True)
                return
            if path == "/api/health":
                snap = srv.state.snapshot()
                self._send_json({
                    "ok": True,
                    "service": "PulseCast",
                    "bpm": snap["bpm"] if snap["live"] else None,
                    "live": snap["live"],
                }, cors=True)
                return
            if path == "/api/state":
                include_devices = query.get("devices", ["0"])[0] in ("1", "true", "yes")
                self._send_json(srv.state_payload(include_devices=include_devices))
                return
            if path == "/api/display":
                self._send_json({"display": srv.cm.get_display(), "presets": preset_public()})
                return
            if path == "/api/presets":
                self._send_json({"presets": preset_public()})
                return
            if path == "/api/events":
                self._serve_events()
                return
            self._send_json({"error": "not_found", "path": path}, status=404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:  # noqa: BLE001
            try:
                self._send_json({"error": "internal_error", "message": str(exc)}, status=500)
            except Exception:
                pass

    def do_POST(self) -> None:  # noqa: N802
        self._handle_write()

    def do_PUT(self) -> None:  # noqa: N802
        self._handle_write()

    def _handle_write(self) -> None:
        parts = urlsplit(self.path)
        path = unquote(parts.path) or "/"
        srv = self.app
        try:
            body = self._read_json()
            if path == "/api/display":
                if len(body) > 64:
                    raise ValueError("配置字段过多")
                display = srv.cm.update_display(body)
                srv.state.notify()
                self._send_json({"ok": True, "display": display})
                return
            if path == "/api/display/preset":
                preset_id = str(body.get("preset") or "")
                if preset_id not in PRESETS:
                    raise ValueError("未知的主题预设")
                display = srv.cm.update_display(apply_preset(srv.cm.get_display(), preset_id))
                srv.state.notify()
                self._send_json({"ok": True, "display": display})
                return
            if path == "/api/display/reset":
                display = srv.cm.reset_display()
                srv.state.notify()
                self._send_json({"ok": True, "display": display})
                return
            self._send_json({"error": "not_found", "path": path}, status=404)
        except ValueError as exc:
            self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:  # noqa: BLE001
            try:
                self._send_json({"error": "internal_error", "message": str(exc)}, status=500)
            except Exception:
                pass

    # ------------------------------------------------------------------ SSE
    def _serve_events(self) -> None:
        srv = self.app
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        last_version = -1
        try:
            while not srv.stop_event.is_set():
                version = srv.state.wait_for_change(last_version, timeout=12.0)
                if srv.stop_event.is_set():
                    break
                if version != last_version:
                    last_version = version
                    payload = srv.state_payload(include_devices=False)
                    chunk = "event: state\ndata: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n\n"
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
                else:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
            pass
        finally:
            self.close_connection = True


class FeedServer(ThreadingHTTPServer):
    """旧版 TXT.TO.HRCounter 的兼容替代：在 2548 返回 {"bpm": 当前心率}。"""

    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, server_address: tuple[str, int], state: AppState):
        super().__init__(server_address, FeedRequestHandler)
        self.state = state


class FeedRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PulseCastFeed/2.0"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return

    @property
    def feed(self) -> FeedServer:
        return self.server  # type: ignore[return-value]

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path or "/"
        try:
            snap = self.feed.state.snapshot()
            bpm = snap["bpm"] if snap["live"] and snap["bpm"] is not None else 0
            if path in ("/", "/heartrate", "/api/hr"):
                body = json.dumps({"bpm": bpm}, separators=(", ", ": ")).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
            elif path in ("/heartrate.txt", "/bpm"):
                body = str(bpm).encode("ascii")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
            else:
                body = b'{"error":"not_found"}'
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
