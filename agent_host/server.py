"""HTTP server exposing the tool registry over MCP (Streamable HTTP) and a plain REST /call.

Endpoints
---------
POST /mcp            JSON-RPC 2.0 MCP endpoint (initialize, tools/list, tools/call, ping, ...)
GET  /mcp            405 — no standalone SSE stream is offered (works through Quick Tunnels too)
DELETE /mcp          200 — sessions are stateless; nothing to delete
POST /call           {"tool":"ps_send","arguments":{...}}  -> {"ok":true,"result":{...},"is_error":false}
GET  /tools          tool descriptors (name, description, inputSchema)
GET  /health         liveness + small diagnostics (no secrets)
GET  /               human readable landing page

Auth: `Authorization: Bearer <token>` or `X-Api-Key: <token>` on /mcp, /call, /tools.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import DEFAULT_PROTOCOL_VERSION, PROTOCOL_VERSIONS, SERVER_NAME, __version__
from .errors import ToolError

log = logging.getLogger("agent_host.server")

INSTRUCTIONS = (
    "pc-agent-host: Windows PC'yi MCP üzerinden yöneten köprü. Araç grupları: "
    "powershell (kalıcı PowerShell oturumları: ps_send/ps_read/ps_interrupt/ps_reset/ps_sessions), "
    "desktop (screenshot, screenshot_region, pixel_get, pixel_find, pixel_avg, mouse_*, key_*, type_text, paste_text, "
    "clipboard_*, window_*, wait_*, fill_field, fill_regions), "
    "files (file_read/write/list/info/mkdir/copy/move/delete, file_download, file_upload_to), "
    "system (ping, host_info, sleep). "
    "Önerilen akış: host_info → gerekirse window_focus → screenshot → pixel_find/okuma → mouse_click/fill_field → "
    "screenshot ile doğrula. Uzun PowerShell işlerinde timeout_s ver, çıktıyı ps_read ile topla. "
    "Tüm yollar verilmezse sandbox dizinine göre çözülür; metin tabanlı G/Ç esastır."
)


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class Handler(BaseHTTPRequestHandler):
    server_version = f"{SERVER_NAME}/{__version__}"
    protocol_version = "HTTP/1.1"

    # ---- plumbing -------------------------------------------------------
    @property
    def app(self):
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # route through logging (no stdout noise per request)
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str = "application/json; charset=utf-8",
              extra_headers: dict | None = None, close: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status: int, payload, extra_headers: dict | None = None, close: bool = False) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, extra_headers=extra_headers, close=close)

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > self.app.cfg.max_body_mb * 1024 * 1024:
            # Drain the incoming body first (bounded) so the client can read our 413
            # instead of hitting a connection reset mid-upload.
            drained = 0
            cap = 96 * 1024 * 1024
            while drained < min(length, cap):
                chunk = self.rfile.read(min(1024 * 512, min(length, cap) - drained))
                if not chunk:
                    break
                drained += len(chunk)
            raise JsonRpcError(-32099, f"İstek gövdesi çok büyük (> {self.app.cfg.max_body_mb} MB)")
        if length:
            return self.rfile.read(length)
        # chunked transfer (Cloudflare / proxies rarely use it for JSON, but be safe)
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            chunks = []
            while True:
                line = self.rfile.readline().strip()
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if size == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        return b""

    # ---- auth -----------------------------------------------------------
    def _authorized(self) -> bool:
        cfg = self.app.cfg
        if cfg.allow_unauthenticated:
            return True
        token = None
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        if not token:
            token = self.headers.get("X-Api-Key") or self.headers.get("X-Agent-Token")
        if not token:
            token = self.headers.get("Cf-Access-Jwt-Assertion") and None  # never trust this as the app token
        if not token:
            return False
        # constant time compare
        import hmac
        return hmac.compare_digest(token.encode("utf-8"), cfg.token.encode("utf-8"))

    def _require_auth(self) -> bool:
        if self._authorized():
            return True
        self._json(401, {"error": "unauthorized", "message": "Geçersiz veya eksik token.",
                         "hint": "Authorization: Bearer <AGENT_TOKEN> başlığı gönder."},
                   extra_headers={"WWW-Authenticate": 'Bearer realm="pc-agent-host"'})
        return False

    # ---- verbs ----------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Allow", "GET, POST, DELETE, OPTIONS, HEAD")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Mcp-Session-Id, "
                                                         "MCP-Protocol-Version, Mcp-Method, Mcp-Name, X-Api-Key")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        self.app.ctx.requests += 1
        self.app.ctx.last_request_at = time.time()
        if path in ("/", "/index.html"):
            return self._landing()
        if path in ("/health", "/healthz", "/api/health", "/api/healthz"):
            return self._json(200, self._health())
        if path in ("/tools", "/api/tools"):
            if not self._require_auth():
                return
            return self._json(200, {"tools": self.app.registry.descriptors(),
                                    "groups": self.app.registry.groups(),
                                    "count": len(self.app.registry.names())})
        if path == "/mcp":
            return self._json(405, {"error": "method_not_allowed",
                                    "message": "Bu sunucu tek yönlü SSE akışı sunmaz; MCP çağrılarını POST /mcp ile yap.",
                                    "hint": "Yanıtlar her istek için düz JSON olarak döner (Quick Tunnel uyumlu)."},
                              extra_headers={"Allow": "POST, DELETE, OPTIONS"})
        return self._json(404, {"error": "not_found", "path": path})

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path == "/mcp":
            if not self._require_auth():
                return
            return self._json(200, {"ok": True, "note": "Sunucu durumsuzdur; oturum sonlandırmak gerekmez."})
        return self._json(404, {"error": "not_found", "path": path})

    def do_POST(self):
        path = urlparse(self.path).path
        self.app.ctx.requests += 1
        self.app.ctx.last_request_at = time.time()
        if path == "/mcp":
            if not self._require_auth():
                return
            return self._handle_mcp()
        if path in ("/call", "/api/call"):
            if not self._require_auth():
                return
            return self._handle_call()
        return self._json(404, {"error": "not_found", "path": path})

    # ---- views ----------------------------------------------------------
    def _health(self) -> dict:
        cfg = self.app.cfg
        ctx = self.app.ctx
        return {
            "status": "ok",
            "server": SERVER_NAME,
            "version": __version__,
            "time": int(time.time() * 1000),
            "uptime_s": round(time.time() - ctx.started_at, 1),
            "platform": ctx.platform.os_name,
            "tools": len(self.app.registry.names()),
            "auth_required": not cfg.allow_unauthenticated,
            "ps_sessions": len(ctx.ps.list()),
            "desktop": (type(ctx._desktop).__name__ if ctx._desktop else ("windows" if ctx.platform.is_windows else None)),
            "desktop_status": ctx.desktop_status(max_age_s=2.0),
            "ok": True,
            "canonical_health_path": "/health",
        }

    def _landing(self) -> None:
        html = f"""<!doctype html><html lang="tr"><meta charset="utf-8"><title>{SERVER_NAME}</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;background:#0f1117;color:#e6e9f0;max-width:760px;margin:40px auto;padding:0 18px}}
code{{background:#1b2030;padding:2px 6px;border-radius:4px}}h1{{font-size:22px}}li{{margin:4px 0}}</style>
<h1>⬢ {SERVER_NAME} <small>v{__version__}</small></h1>
<p>Bu makine bir <b>MCP (Streamable HTTP)</b> sunucusudur; bulut ajanı bu adres üzerinden PowerShell, masaüstü ve dosya araçlarını çağırır.</p>
<ul>
<li><code>POST /mcp</code> — MCP JSON-RPC (initialize, tools/list, tools/call)</li>
<li><code>POST /call</code> — <code>{{"tool":"ps_send","arguments":{{"script":"Get-Date"}}}}</code></li>
<li><code>GET /tools</code> — araç şemaları (Bearer token gerekli)</li>
<li><code>GET /health</code> (takma ad: <code>/healthz</code>) — canlılık</li>
</ul>
<p>{len(self.app.registry.names())} araç yüklü: {', '.join(sorted(self.app.registry.names()))}</p>
<p>Kimlik doğrulama: <code>Authorization: Bearer &lt;AGENT_TOKEN&gt;</code></p>"""
        self._send(200, html.encode("utf-8"), content_type="text/html; charset=utf-8")

    # ---- REST /call -----------------------------------------------------
    def _handle_call(self) -> None:
        ctx = self.app.ctx
        try:
            raw = self._read_body()
            payload = json.loads(raw.decode("utf-8") or "{}")
        except JsonRpcError as err:
            return self._json(413, {"error": "payload_too_large", "message": err.message}, close=True)
        except Exception as exc:
            return self._json(400, {"error": "invalid_json", "message": str(exc)})
        if not isinstance(payload, dict):
            return self._json(400, {"error": "invalid_request", "message": "Gövde bir JSON nesnesi olmalı."})
        name = payload.get("tool") or payload.get("name") or payload.get("method")
        arguments = payload.get("arguments") or payload.get("args") or payload.get("params") or {}
        if not name:
            return self._json(400, {"error": "missing_tool", "message": "'tool' alanı zorunlu."})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except Exception:
                return self._json(400, {"error": "invalid_arguments", "message": "arguments JSON değil."})
        t0 = time.time()
        ctx.tool_calls += 1
        res, dur = self.app.registry.call(str(name), arguments, ctx)
        ctx.audit(str(name), arguments if isinstance(arguments, dict) else {}, ok=not res.is_error,
                  duration_ms=dur, error=(res.data.get("message") if res.is_error and isinstance(res.data, dict) else None),
                  source="call")
        self._json(200 if not res.is_error else 422, {
            "ok": not res.is_error,
            "tool": name,
            "is_error": res.is_error,
            "result": res.data,
            "text": res.text,
            "images": [{"mime": i.mime, "bytes_b64": len(i.data_b64), "caption": i.caption} for i in res.images] if res.images else None,
            "duration_ms": dur,
            "request_ms": int((time.time() - t0) * 1000),
        })

    # ---- MCP ------------------------------------------------------------
    def _handle_mcp(self) -> None:
        try:
            raw = self._read_body()
        except JsonRpcError as err:
            return self._json(413, self._rpc_err(None, err.code, err.message), close=True)
        if not raw:
            return self._json(400, self._rpc_err(None, -32700, "Boş gövde"))
        try:
            msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            return self._json(200, self._rpc_err(None, -32700, f"Parse error: {exc}"))

        session_id = self.headers.get("Mcp-Session-Id") or uuid.uuid4().hex
        headers = {"Mcp-Session-Id": session_id}

        if isinstance(msg, list):  # JSON-RPC batch
            responses = []
            for item in msg:
                r = self._handle_rpc(item)
                if r is not None:
                    responses.append(r)
            if not responses:
                return self._send(202, b"", extra_headers=headers)
            return self._json(200, responses, extra_headers=headers)

        if not isinstance(msg, dict):
            return self._json(200, self._rpc_err(None, -32600, "Invalid Request"), extra_headers=headers)

        rpc_response = self._handle_rpc(msg)
        if rpc_response is None:  # notification
            return self._send(202, b"", extra_headers=headers)
        return self._json(200, rpc_response, extra_headers=headers)

    @staticmethod
    def _rpc_err(id_, code: int, message: str, data=None) -> dict:
        err = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": id_, "error": err}

    def _handle_rpc(self, msg: dict) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            if "id" in msg:
                return self._rpc_err(msg.get("id"), -32600, "Invalid Request: jsonrpc 2.0 ve method gerekli")
            return None
        method = msg.get("method")
        rpc_id = msg.get("id")
        params = msg.get("params") or {}
        is_notification = "id" not in msg
        ctx = self.app.ctx
        try:
            if method == "initialize":
                client_ver = str(params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION)
                negotiated = client_ver if client_ver in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
                result = {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {}, "prompts": {}},
                    "serverInfo": {"name": SERVER_NAME, "title": "PC Agent Host", "version": __version__},
                    "instructions": INSTRUCTIONS,
                }
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": result}

            if method in ("notifications/initialized", "initialized", "notifications/cancelled"):
                return None

            if method == "ping":
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

            if method == "tools/list":
                return None if is_notification else {
                    "jsonrpc": "2.0", "id": rpc_id,
                    "result": {"tools": self.app.registry.descriptors()},
                }

            if method == "tools/call":
                name = params.get("name")
                if not name:
                    return self._rpc_err(rpc_id, -32602, "params.name zorunlu")
                arguments = params.get("arguments") or {}
                ctx.tool_calls += 1
                res, dur = self.app.registry.call(str(name), arguments, ctx)
                ctx.audit(str(name), arguments if isinstance(arguments, dict) else {}, ok=not res.is_error,
                          duration_ms=dur,
                          error=(res.data.get("message") if res.is_error and isinstance(res.data, dict) else None),
                          source="mcp")
                content = self.app.registry.to_mcp_content(res, embed_images=True,
                                                           max_inline_bytes=ctx.cfg.max_inline_image_bytes)
                result = {"content": content, "isError": bool(res.is_error)}
                if isinstance(res.data, dict):
                    result["structuredContent"] = res.data
                if is_notification:
                    return None
                return {"jsonrpc": "2.0", "id": rpc_id, "result": result}

            if method == "resources/list":
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": {"resources": []}}
            if method == "prompts/list":
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": {"prompts": []}}
            if method in ("resources/templates/list",):
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": {"resourceTemplates": []}}
            if method == "logging/setLevel":
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

            if method == "completion/complete":
                return None if is_notification else {"jsonrpc": "2.0", "id": rpc_id, "result": {"completion": {"values": []}}}

            return self._rpc_err(rpc_id, -32601, f"Method not found: {method}")
        except ToolError as te:
            return self._rpc_err(rpc_id, -32000, te.message, te.to_dict())
        except Exception as exc:
            log.exception("rpc error")
            return self._rpc_err(rpc_id, -32603, f"Internal error: {type(exc).__name__}: {exc}")


class AgentServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, app):
        self.app = app
        super().__init__(addr, Handler)


def make_server(app) -> AgentServer:
    """Create (but do not start) the HTTP server for the given application object."""
    return AgentServer((app.cfg.host, int(app.cfg.port)), app)
