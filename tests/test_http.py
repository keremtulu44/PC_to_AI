"""End-to-end HTTP tests: auth, /call, MCP JSON-RPC, error paths, 20 MiB-ish bodies."""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TOKEN = "test-token-" + "x" * 24


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from agent_host.__main__ import App
    from agent_host.config import load_config
    from agent_host.server import make_server

    sandbox = tmp_path_factory.mktemp("sandbox")
    os.environ["AGENT_MOCK_DESKTOP"] = "1"
    cfg = load_config(explicit={
        "host": "127.0.0.1", "port": 0, "token": TOKEN,
        "files": {"sandbox_dir": str(sandbox)},
        "ps": {"shell": str(Path(__file__).with_name("fake_shell.py")), "startup_timeout_s": 10},
    })
    app = App(cfg)
    srv = make_server(app)
    srv.app = app
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield {"port": port, "app": app, "srv": srv, "sandbox": sandbox}
    srv.shutdown()
    srv.server_close()
    app.ctx.shutdown()


def url(server, path):
    return f"http://127.0.0.1:{server['port']}{path}"


def http(method, server, path, body=None, headers=None, token=TOKEN, raw: bytes | None = None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    req = urllib.request.Request(url(server, path), data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = resp.read()
            try:
                parsed = json.loads(payload.decode() or "{}")
            except Exception:
                parsed = payload
            return resp.status, parsed, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            parsed = json.loads(payload.decode() or "{}")
        except Exception:
            parsed = payload
        return exc.code, parsed, dict(exc.headers)


# --------------------------------------------------------------------------- #
# health / landing / auth
# --------------------------------------------------------------------------- #
def test_health_is_open_and_has_no_secrets(server):
    status, body, _ = http("GET", server, "/health", token=None)
    assert status == 200 and body["status"] == "ok"
    assert body["auth_required"] is True
    assert body["tools"] >= 40
    assert TOKEN not in json.dumps(body)


def test_landing_page(server):
    status, body, headers = http("GET", server, "/", token=None)
    assert status == 200 and b"pc-agent-host" in body
    assert TOKEN.encode() not in body


@pytest.mark.parametrize("path", ["/mcp", "/call", "/tools"])
def test_auth_required(server, path):
    status, body, _ = http("POST" if path != "/tools" else "GET", server, path, {} if path != "/tools" else None, token=None)
    assert status == 401 and body["error"] == "unauthorized"


def test_wrong_token_rejected(server):
    status, body, _ = http("POST", server, "/call", {"tool": "ping", "arguments": {}}, token="wrong-token-123456")
    assert status == 401


def test_x_api_key_accepted(server):
    status, body, _ = http("POST", server, "/call", {"tool": "ping", "arguments": {}}, token=None,
                           headers={"X-Api-Key": TOKEN})
    assert status == 200 and body["ok"] is True


# --------------------------------------------------------------------------- #
# REST /call
# --------------------------------------------------------------------------- #
def test_call_ping(server):
    status, body, _ = http("POST", server, "/call", {"tool": "ping"})
    assert status == 200 and body["ok"] and body["result"]["pong"] is True
    assert "duration_ms" in body


def test_call_tool_error_returns_422_with_structured_body(server):
    status, body, _ = http("POST", server, "/call", {"tool": "file_read", "arguments": {"path": "yok-boyle-dosya"}})
    assert status == 422
    assert body["ok"] is False and body["is_error"] is True
    assert body["result"]["error"] == "not_found"


def test_call_unknown_tool(server):
    status, body, _ = http("POST", server, "/call", {"tool": "olmayan_arac"})
    assert status == 422 and body["result"]["error"] == "unknown_tool"


def test_call_invalid_json(server):
    status, body, _ = http("POST", server, "/call", raw=b"{not json", headers={"Content-Type": "application/json"})
    assert status == 400 and body["error"] == "invalid_json"


def test_call_missing_tool(server):
    status, body, _ = http("POST", server, "/call", {"arguments": {}})
    assert status == 400 and body["error"] == "missing_tool"


def test_call_arguments_as_json_string(server):
    status, body, _ = http("POST", server, "/call", {"tool": "ps_send", "arguments": json.dumps({"script": "echo selam"})})
    assert status == 200 and body["result"]["output"] == "selam"


def test_call_ps_persistence_over_http(server):
    http("POST", server, "/call", {"tool": "ps_send", "arguments": {"script": "set kalici deger-42"}})
    status, body, _ = http("POST", server, "/call", {"tool": "ps_send", "arguments": {"script": "get kalici"}})
    assert status == 200 and body["result"]["output"] == "deger-42"


def test_call_screenshot_returns_image_meta(server):
    status, body, _ = http("POST", server, "/call", {"tool": "screenshot"})
    assert status == 200 and body["result"]["width"] == 1920
    assert body["images"] and body["images"][0]["mime"] == "image/png"


def test_tools_endpoint_lists_schemas(server):
    status, body, _ = http("GET", server, "/tools")
    assert status == 200 and body["count"] >= 40
    names = {t["name"] for t in body["tools"]}
    assert {"ps_send", "screenshot", "fill_regions", "file_download"} <= names


# --------------------------------------------------------------------------- #
# MCP JSON-RPC
# --------------------------------------------------------------------------- #
def rpc(server, method, params=None, rpc_id=1, headers=None, token=TOKEN):
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if rpc_id is not None:
        body["id"] = rpc_id
    return http("POST", server, "/mcp", body, headers=headers, token=token)


def test_mcp_initialize_negotiates_version(server):
    status, body, headers = rpc(server, "initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "1.0"},
    })
    assert status == 200
    assert body["result"]["protocolVersion"] == "2025-06-18"
    assert body["result"]["serverInfo"]["name"] == "pc-agent-host"
    assert "tools" in body["result"]["capabilities"]
    assert "ps_send" in body["result"]["instructions"]
    assert headers.get("Mcp-Session-Id")


def test_mcp_initialize_accepts_newest_and_falls_back(server):
    _, body, _ = rpc(server, "initialize", {"protocolVersion": "2026-07-28"})
    assert body["result"]["protocolVersion"] == "2026-07-28"
    _, body, _ = rpc(server, "initialize", {"protocolVersion": "1999-01-01"})
    assert body["result"]["protocolVersion"] in ("2025-06-18", "2025-03-26", "2025-11-25", "2026-07-28")


def test_mcp_initialized_notification_returns_202(server):
    status, body, _ = rpc(server, "notifications/initialized", rpc_id=None)
    # 202 Accepted with an empty body (the helper decodes "" as {})
    assert status == 202 and body == {}


def test_mcp_tools_list(server):
    status, body, _ = rpc(server, "tools/list", {})
    assert status == 200
    tools = body["result"]["tools"]
    names = {t["name"] for t in tools}
    assert "ps_send" in names and "fill_regions" in names and "file_download" in names
    ps = next(t for t in tools if t["name"] == "ps_send")
    assert ps["inputSchema"]["required"] == ["script"]
    assert "PowerShell" in ps["description"]


def test_mcp_tools_call_text_result(server):
    status, body, _ = rpc(server, "tools/call", {"name": "ps_send", "arguments": {"script": "echo mcp-selam"}})
    assert status == 200
    result = body["result"]
    assert result["isError"] is False
    texts = [c["text"] for c in result["content"] if c["type"] == "text"]
    assert any("mcp-selam" in t for t in texts)
    assert result["structuredContent"]["output"] == "mcp-selam"


def test_mcp_tools_call_image_content(server):
    status, body, _ = rpc(server, "tools/call", {"name": "screenshot_region",
                                                 "arguments": {"x": 0, "y": 0, "width": 64, "height": 48}})
    assert status == 200
    content = body["result"]["content"]
    imgs = [c for c in content if c["type"] == "image"]
    assert len(imgs) == 1 and imgs[0]["mimeType"] == "image/png"
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(base64.b64decode(imgs[0]["data"])))
    assert im.size == (64, 48)


def test_mcp_tools_call_is_error_flag(server):
    status, body, _ = rpc(server, "tools/call", {"name": "ps_send", "arguments": {"script": ""}})
    assert status == 200
    assert body["result"]["isError"] is True
    assert body["result"]["structuredContent"]["error"] == "invalid_arguments"


def test_mcp_batch_request(server):
    status, body, _ = http("POST", server, "/mcp", [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ])
    assert status == 200 and isinstance(body, list) and len(body) == 2
    assert {r["id"] for r in body} == {1, 2}


def test_mcp_notification_only_batch_is_202(server):
    status, body, _ = http("POST", server, "/mcp", [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    ])
    assert status == 202


def test_mcp_unknown_method_returns_jsonrpc_error(server):
    status, body, _ = rpc(server, "bilinmeyen/metot", {})
    assert status == 200 and body["error"]["code"] == -32601


def test_mcp_parse_error(server):
    status, body, _ = http("POST", server, "/mcp", raw=b"<<<>>>", headers={"Content-Type": "application/json"})
    assert status == 200 and body["error"]["code"] == -32700


def test_mcp_invalid_request(server):
    status, body, _ = http("POST", server, "/mcp", {"id": 1, "method": "ping"})
    assert status == 200 and body["error"]["code"] == -32600


def test_mcp_tools_call_without_name(server):
    status, body, _ = rpc(server, "tools/call", {"arguments": {}})
    assert body["error"]["code"] == -32602


def test_mcp_get_is_405_no_sse(server):
    status, body, headers = http("GET", server, "/mcp")
    assert status == 405 and body["error"] == "method_not_allowed"
    assert "POST" in headers.get("Allow", "")


def test_mcp_delete_is_stateless_ok(server):
    status, body, _ = http("DELETE", server, "/mcp")
    assert status == 200 and body["ok"] is True


def test_mcp_session_header_echoed(server):
    sid = uuid.uuid4().hex
    status, body, headers = rpc(server, "tools/list", {}, headers={"Mcp-Session-Id": sid})
    assert headers.get("Mcp-Session-Id") == sid


def test_mcp_2026_style_headers_are_tolerated(server):
    """Newer revisions add MCP-Protocol-Version / Mcp-Method / Mcp-Name headers."""
    status, body, _ = rpc(server, "tools/call", {"name": "ping", "arguments": {}},
                          headers={"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call",
                                   "Mcp-Name": "ping"})
    assert status == 200 and body["result"]["isError"] is False


def test_unknown_path_404(server):
    status, body, _ = http("GET", server, "/nope")
    assert status == 404 and body["error"] == "not_found"


def test_options_preflight(server):
    status, _, headers = http("OPTIONS", server, "/mcp", token=None)
    assert status == 204
    assert "Authorization" in headers.get("Access-Control-Allow-Headers", "")


# --------------------------------------------------------------------------- #
# bigger payloads
# --------------------------------------------------------------------------- #
def test_large_file_roundtrip_base64(server):
    """~3 MB binary through file_write(base64) then file_read(base64): exercises big bodies."""
    blob = os.urandom(3 * 1024 * 1024)
    b64 = base64.b64encode(blob).decode()
    status, body, _ = http("POST", server, "/call", {"tool": "file_write",
                                                     "arguments": {"path": "big.bin", "base64": b64}})
    assert status == 200, body
    assert body["result"]["bytes"] == len(blob)
    status, body, _ = http("POST", server, "/call", {"tool": "file_read", "arguments": {"path": "big.bin", "mode": "base64"}})
    assert status == 200
    assert base64.b64decode(body["result"]["base64"]) == blob


def test_body_over_limit_is_rejected(server):
    cfg = server["app"].cfg
    old = cfg.max_body_mb
    cfg.max_body_mb = 1
    try:
        big = b'{"tool":"ping","pad":"' + b"A" * (2 * 1024 * 1024) + b'"}'
        status, body, _ = http("POST", server, "/call", raw=big)
        assert status == 413
    finally:
        cfg.max_body_mb = old


def test_deepcore_unhandled_route_does_not_crash_server(server):
    for _ in range(3):
        status, body, _ = http("POST", server, "/call", {"tool": "screenshot_region",
                                                         "arguments": {"x": "a", "y": 0, "width": 1, "height": 1}})
        assert status == 422
    status, body, _ = http("POST", server, "/call", {"tool": "ping"})
    assert status == 200  # still serving


# --------------------------------------------------------------------------- #
# audit log (No 2 inceleme listesi: "audit kaydı")
# --------------------------------------------------------------------------- #
def test_audit_log_records_calls_without_secrets(server):
    import json as _json
    import pathlib
    ctx = server["app"].ctx
    path = ctx._audit_path
    assert path is not None and path.exists()
    before = len(path.read_text(encoding="utf-8").splitlines())
    http("POST", server, "/call", {"tool": "file_write",
                                   "arguments": {"path": "audit.txt", "text": "denetim",
                                                 "base64": "QUJDREVGR0g=" * 50}})
    http("POST", server, "/mcp", {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                  "params": {"name": "ping", "arguments": {}}})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= before + 2
    last = [_json.loads(x) for x in lines[-2:]]
    assert all("tool" in r and "ts" in r and "duration_ms" in r for r in last)
    assert any(r["tool"] == "file_write" for r in last)
    assert any(r["tool"] == "ping" and r["source"] == "mcp" for r in last)
    blob = "\n".join(lines)
    assert TOKEN not in blob, "token denetim kaydına sızdı"
    fw = [r for r in last if r["tool"] == "file_write"][0]
    assert fw["args"]["base64"].startswith("<str"), "base64 gövdesi maskelenmeli"
    assert fw["args"]["text"] == "denetim"


def test_audit_rotation_keeps_file_bounded(server, monkeypatch):
    ctx = server["app"].ctx
    path = ctx._audit_path
    monkeypatch.setattr(ctx.cfg, "audit_max_mb", 0)  # her yazımda döndür
    http("POST", server, "/call", {"tool": "ping"})
    assert path.exists()
    rotated = path.with_suffix(path.suffix + ".1")
    assert rotated.exists(), "rotasyon dosyası oluşmadı"
