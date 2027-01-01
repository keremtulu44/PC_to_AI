#!/usr/bin/env python3
"""Test amaçlı sahte köprü (mock) — GERÇEK PC sunucusu DEĞİLDİR.

contract_test.py'nin kendisini sınamak için vardır: /healthz, Bearer
reddini ve yapılandırılmış hata biçimini taklit eder. Windows/PowerShell/
screenshot davranışını temsil etmez; bu dosyayı üretim kodu sanmayın.

Yalnızca 127.0.0.1'de dinler. Token env'den gelir (varsayılan: yerel test).
"""
from __future__ import annotations

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_handler(expected_token: str):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            got = self.headers.get("Authorization", "")
            if not got.startswith("Bearer "):
                return False
            return hmac.compare_digest(got[7:], expected_token)

        def do_GET(self):  # /healthz veya /health
            if self.path in ("/healthz", "/health"):
                self._send(200, {"ok": True, "service": "mock-bridge", "mode": "mock"})
            else:
                self._send(404, {"ok": False, "error": "not_found"})

        def do_POST(self):  # /call ve /mcp (mock)
            if self.path not in ("/call", "/mcp"):
                self._send(404, {"ok": False, "error": "not_found"})
                return
            if not self._authorized():
                self._send(401, {"ok": False, "error": "unauthorized"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                req = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self._send(400, {"ok": False, "error": "bad_json"})
                return
            if self.path == "/mcp":
                method = req.get("method", "")
                rid = req.get("id")
                if method == "initialize":
                    pv = ((req.get("params") or {}).get("protocolVersion")
                          or "2025-03-26")
                    self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {
                        "protocolVersion": pv,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-bridge", "version": "0-mock"}}})
                elif method == "tools/list":
                    self._send(200, {"jsonrpc": "2.0", "id": rid,
                                     "result": {"tools": []}})
                else:
                    self._send(200, {"jsonrpc": "2.0", "id": rid, "error": {
                        "code": -32601, "message": f"unknown_method:{method}"}})
                return
            tool = req.get("tool", "")
            if tool == "ping":
                self._send(200, {"ok": True, "result": {"pong": True, "mode": "mock"}})
            else:
                self._send(200, {"ok": False, "error": f"unknown_tool:{tool}"})

        def log_message(self, fmt, *args):  # test gürültüsünü kapat
            pass

    return Handler


def make_server(host="127.0.0.1", port=0, token=None):
    token = token if token is not None else os.environ.get("BRIDGE_TOKEN", "mock-local-token")
    return ThreadingHTTPServer((host, port), make_handler(token))


if __name__ == "__main__":
    port = int(os.environ.get("MOCK_PORT", "18080"))
    server = make_server(port=port)
    print(f"mock-bridge 127.0.0.1:{port} (mode=mock)")
    server.serve_forever()
