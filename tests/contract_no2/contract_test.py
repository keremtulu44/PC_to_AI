#!/usr/bin/env python3
"""Köprü sözleşme testleri (stdlib-only).

Amaç: No 1'in üreteceği PC MCP sunucusu + Cloudflare köprüsünün asgari
sözleşmesini (sağlık, auth reddi, yapılandırılmış hata) Linux'tan sınamak.

Kullanım:
    AGENT_PC_URL=https://example.com BRIDGE_TOKEN=... \\
        python tests/contract_test.py

Çıkış kodları:
    0  tüm zorunlu kontroller geçti
    1  en az bir zorunlu kontrol başarısız
    2  ulaşılamadı / env eksik (SKIP — "geçti" sayılmaz)

Windows'a özgü kontroller (PowerShell kalıcılığı, screenshot, DPI) bu
betikte YOKTUR; docs/REVIEW-CHECKLIST.md §6'daki kayıt biçimiyle ayrıca,
hedef PC üzerinde koşulmalıdır.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def http(method, url, body=None, token=None, timeout=10, headers=None):
    """Kısa HTTP yardımcısı; (status, parsed_json_or_text) döner."""
    data = None
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode(errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def run_checks(base: str, token: str, timeout: int = 10):
    """Zorunlu kontrolleri koşturur; (sonuçlar, çıkış_kodu) döner."""
    results = []  # (ad, durum, detay)  durum: PASS/FAIL/WARN
    base = base.rstrip("/")

    # 1) Sağlık: /healthz veya /health (No 1 Task #4 başlığı /health diyor;
    # hangi yolun kanonik olduğunu sunucu belgelemeli — harness ikisini de dener)
    health_ok = False
    health_detail = ""
    last_exc = None
    for _path in ("/healthz", "/health"):
        try:
            _st, _body = http("GET", f"{base}{_path}", timeout=timeout)
        except Exception as e:
            last_exc = e
            continue
        health_detail = f"{_path} status={_st} body={str(_body)[:160]}"
        if _st == 200 and isinstance(_body, dict) and _body.get("ok") is True:
            health_ok = True
            health_detail = f"200 via {_path}: {_body}"
            break
    if health_ok:
        results.append(("health", "PASS", health_detail))
    elif not health_detail and last_exc is not None:  # ağ yoksa SKIP, asla PASS değil
        return [("health", "SKIP", f"ulaşılamadı: {last_exc}")], 2
    else:
        results.append(("health", "FAIL", health_detail))

    # 2) Yetkisiz /call reddedilmeli
    status, body = http("POST", f"{base}/call", {"tool": "ping", "args": {}},
                        token=None, timeout=timeout)
    if status in (401, 403):
        results.append(("unauth_call_rejected", "PASS", f"status={status}"))
    else:
        results.append(("unauth_call_rejected", "FAIL",
                        f"status={status} (401/403 beklenirdi) body={str(body)[:200]}"))

    # 3) Yetkili bilinmeyen araç → yapılandırılmış hata (5xx değil)
    status, body = http("POST", f"{base}/call",
                        {"tool": "__contract_unknown__", "args": {}},
                        token=token, timeout=timeout)
    structured = isinstance(body, dict) and (body.get("ok") is False or "error" in body)
    if status < 500 and structured:
        results.append(("unknown_tool_structured_error", "PASS", f"status={status}"))
    else:
        results.append(("unknown_tool_structured_error", "FAIL",
                        f"status={status} body={str(body)[:200]}"))

    # 4) ping aracı (bilgilendirici; araç adı sunucuya göre değişebilir)
    status, body = http("POST", f"{base}/call", {"tool": "ping", "args": {}},
                        token=token, timeout=timeout)
    if status == 200 and isinstance(body, dict) and body.get("ok") is True:
        results.append(("ping_tool", "PASS", f"{body}"))
    else:
        results.append(("ping_tool", "WARN",
                        f"ping yok/başarısız (status={status}); sunucu araç adını "
                        f"belgelemelidir, zorunlu koşul değil"))

    # 5) /mcp initialize sondası (bilgilendirici; eksikse WARN, zorunlu koşul değil —
    # No 1 Task #4'te /mcp'yi netleştirince PASS beklenir)
    _mcp_body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                            "clientInfo": {"name": "contract-test", "version": "1.0"}}}
    try:
        status, body = http("POST", f"{base}/mcp", _mcp_body, token=token,
                            timeout=timeout,
                            headers={"Accept": "application/json, text/event-stream"})
    except Exception as e:
        status, body = 0, str(e)
    _payload = body
    if isinstance(body, str):  # SSE akışında data: satırını ayrıştır
        for _line in body.splitlines():
            if _line.startswith("data:"):
                try:
                    _payload = json.loads(_line[5:].strip())
                    break
                except json.JSONDecodeError:
                    pass
    if status == 200 and isinstance(_payload, dict) and isinstance(_payload.get("result"), dict):
        results.append(("mcp_initialize_probe", "PASS",
                        f"status={status} result_keys={sorted(_payload['result'].keys())}"))
    else:
        results.append(("mcp_initialize_probe", "WARN",
                        f"status={status} body={str(body)[:160]} ( /mcp yoksa Task #4 bekliyor; zorunlu değil)"))

    code = 1 if any(s == "FAIL" for _, s, _ in results) else 0
    return results, code


def main(argv=None) -> int:
    base = os.environ.get("AGENT_PC_URL", "").strip()
    token = os.environ.get("BRIDGE_TOKEN", "").strip()
    if not base or not token:
        print("SKIP: AGENT_PC_URL ve BRIDGE_TOKEN env'leri gerekli "
              "(değerler yalnızca env'den okunur, koda yazılmaz).")
        return 2
    results, code = run_checks(base, token)
    for name, status, detail in results:
        print(f"{status:4} {name}: {detail}")
    print(f"contract_test exit={code} ({'geçti' if code == 0 else 'başarısız/ulaşılamadı'})")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
