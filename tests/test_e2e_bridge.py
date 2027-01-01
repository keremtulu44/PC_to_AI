"""Full MCP session through the Cloudflare Worker bridge against a live agent_host.

Required env:
    E2E_HOST    http://127.0.0.1:8765   (agent_host)
    E2E_BRIDGE  http://127.0.0.1:8788   (wrangler dev)
    E2E_TOKEN   shared bearer token

Skipped when the endpoints are not running (so `pytest tests/` stays green in CI
without wrangler). In the delivery this file is executed with the bridge up; the
results are recorded in docs/TEST-RECORD.md.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request

import pytest

HOST = os.environ.get("E2E_HOST", "http://127.0.0.1:8765")
BRIDGE = os.environ.get("E2E_BRIDGE", "http://127.0.0.1:8788")
TOKEN = os.environ.get("E2E_TOKEN", "")


def _alive(url: str) -> bool:
    try:
        urllib.request.urlopen(url + "/health", timeout=4)
        return True
    except urllib.error.HTTPError:
        return True  # 401 means the service is up
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not TOKEN or not _alive(HOST) or not _alive(BRIDGE),
    reason="E2E köprüsü koşmuyor (E2E_HOST / E2E_BRIDGE / E2E_TOKEN ayarlanmalı)",
)


def call(base: str, method: str, path: str, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
         "Accept": "application/json, text/event-stream"}
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, json.loads(raw.decode() or "{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode() or "{}"), dict(e.headers)
        except Exception:
            return e.code, {"raw": raw[:200].decode("utf-8", "replace")}, dict(e.headers)


@pytest.mark.parametrize("base", [HOST, BRIDGE])
def test_initialize_and_tools_call(base):
    """Same MCP session must work directly on the host and through the Worker."""
    sid = os.urandom(8).hex()
    status, init, headers = call(base, "POST", "/mcp", {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "e2e", "version": "1.0"}},
    }, {"Mcp-Session-Id": sid})
    assert status == 200, init
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert init["result"]["serverInfo"]["name"] == "pc-agent-host"
    # the bridge must pass the session header through untouched
    assert headers.get("Mcp-Session-Id") == sid

    status, note, _ = call(base, "POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"},
                           {"Mcp-Session-Id": sid})
    assert status == 202

    status, listed, _ = call(base, "POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                             {"Mcp-Session-Id": sid})
    names = {t["name"] for t in listed["result"]["tools"]}
    assert {"ps_send", "ps_read", "screenshot", "screenshot_region", "pixel_get", "mouse_click",
            "type_text", "fill_regions", "file_download", "window_list"} <= names


def test_persistent_powershell_through_bridge():
    """Text in / text out across calls, state preserved, through the Worker."""
    s1, r1, _ = call(BRIDGE, "POST", "/call", {"tool": "ps_send", "arguments": {"script": "set sayac 41"}})
    assert s1 == 200 and r1["ok"], r1
    s2, r2, _ = call(BRIDGE, "POST", "/call", {"tool": "ps_send", "arguments": {"script": "get sayac"}})
    assert s2 == 200 and r2["result"]["output"] == "41"
    assert r2["result"]["session"] == "default" and isinstance(r2["result"]["pid"], int)


def test_screenshot_through_bridge_returns_image():
    s, r, _ = call(BRIDGE, "POST", "/mcp", {
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "screenshot_region", "arguments": {"x": 0, "y": 0, "width": 320, "height": 200}},
    })
    assert s == 200 and r["result"]["isError"] is False
    imgs = [c for c in r["result"]["content"] if c["type"] == "image"]
    assert imgs and imgs[0]["mimeType"] == "image/png"
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(base64.b64decode(imgs[0]["data"])))
    assert im.size == (320, 200)


def test_fill_regions_and_file_roundtrip_through_bridge():
    s, r, _ = call(BRIDGE, "POST", "/call", {
        "tool": "fill_regions",
        "arguments": {"regions": [{"x": 10, "y": 10, "width": 100, "height": 24, "text": "No 1"},
                                  {"x": 10, "y": 60, "width": 100, "height": 24, "text": "bölge 2", "submit": True}]},
    })
    assert s == 200 and r["result"]["filled"] == 2, r
    s, r, _ = call(BRIDGE, "POST", "/call", {"tool": "file_write",
                                             "arguments": {"path": "e2e/not.txt", "text": "köprüden yazıldı"}})
    assert s == 200 and r["result"]["bytes"] > 0
    s, r, _ = call(BRIDGE, "POST", "/call", {"tool": "file_read", "arguments": {"path": "e2e/not.txt"}})
    assert s == 200 and r["result"]["text"] == "köprüden yazıldı"


def test_bridge_rejects_wrong_token_and_foreign_paths():
    s, _, _ = call(BRIDGE, "POST", "/call", {"tool": "ping"})
    assert s == 200
    req = urllib.request.Request(BRIDGE + "/call", data=b'{"tool":"ping"}', method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer yanlis"})
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req, timeout=15)
    assert ei.value.code == 401
    # the office room API must never be reachable through the bridge
    req = urllib.request.Request(BRIDGE + "/api/state", headers={"Authorization": f"Bearer {TOKEN}"})
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req, timeout=15)
    assert ei.value.code == 404


def test_bridge_marks_responses_and_reports_upstream_latency():
    s, r, headers = call(BRIDGE, "POST", "/call", {"tool": "ping"})
    assert s == 200 and r["result"]["pong"] is True
    assert headers.get("x-bridge-ms") is not None
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered.get("x-content-type-options") == "nosniff"
    assert lowered.get("cache-control") == "no-store"
