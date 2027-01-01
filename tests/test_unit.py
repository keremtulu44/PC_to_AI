"""Unit tests that run anywhere (no PowerShell, no real desktop required)."""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_host.config import HostConfig, load_config  # noqa: E402
from agent_host.errors import ToolError  # noqa: E402
from agent_host.safety import (as_bool, as_float, as_int, as_str, redact, resolve_path,  # noqa: E402
                               unique_path)


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
def test_config_defaults_and_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_TOKEN", "x" * 40)
    monkeypatch.setenv("AGENT_SANDBOX", str(tmp_path / "sb"))
    cfg = load_config()
    assert cfg.port == 8765 and cfg.host == "127.0.0.1"
    assert cfg.token == "x" * 40
    sb = cfg.sandbox_path()
    assert sb.is_dir() and sb == (tmp_path / "sb").resolve()
    assert cfg.redacted()["token"] == "***"


def test_config_requires_token(monkeypatch):
    monkeypatch.delenv("AGENT_TOKEN", raising=False)
    monkeypatch.delenv("AGENT_ALLOW_UNAUTHENTICATED", raising=False)
    with pytest.raises(SystemExit):
        load_config()


def test_config_explicit_overrides_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_TOKEN", "a" * 32)
    monkeypatch.setenv("AGENT_PORT", "9999")
    cfg = load_config(explicit={"port": 7000, "token": "b" * 32, "files": {"sandbox_dir": str(tmp_path)}})
    assert cfg.port == 7000 and cfg.token == "b" * 32
    assert cfg.sandbox_path() == tmp_path.resolve()


# --------------------------------------------------------------------------- #
# safety helpers
# --------------------------------------------------------------------------- #
def test_resolve_path_relative_and_absolute(tmp_path):
    sb = tmp_path / "sandbox"
    sb.mkdir()
    p = resolve_path("sub/dir/file.txt", sb)
    assert p == (sb / "sub/dir/file.txt").resolve()
    absolute = tmp_path / "other.txt"
    assert resolve_path(str(absolute), sb) == absolute.resolve()
    assert resolve_path(None, sb, default_name="x.bin") == (sb / "x.bin").resolve()
    with pytest.raises(ToolError):
        resolve_path(None, sb)
    with pytest.raises(ToolError):
        resolve_path("missing.txt", sb, must_exist=True)


def test_resolve_path_jail(tmp_path):
    sb = tmp_path / "sb"; sb.mkdir()
    outside = tmp_path / "secret.txt"; outside.write_text("x")
    with pytest.raises(ToolError) as ei:
        resolve_path(str(outside), sb, allow_outside=False)
    assert ei.value.code == "permission_denied"
    # relative path with .. that escapes is also rejected
    with pytest.raises(ToolError):
        resolve_path("../secret.txt", sb, allow_outside=False)


def test_redact_secrets():
    secret = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6"  # örnek, gerçek token değil
    txt = f"Authorization: Bearer {secret} and password=Hunter2!xyz"
    out = redact(txt, [secret])
    assert secret not in out
    assert "Hunter2!xyz" not in out
    assert "Bearer ***REDACTED***" in out


def test_argument_coercion():
    assert as_int("12", "n") == 12
    assert as_int(None, "n", default=5) == 5
    with pytest.raises(ToolError):
        as_int("abc", "n")
    with pytest.raises(ToolError):
        as_int(5, "n", lo=6)
    with pytest.raises(ToolError):
        as_int(True, "n")
    assert as_float("1.5", "f") == 1.5
    with pytest.raises(ToolError):
        as_float("nan", "f")
    assert as_bool("evet") is True and as_bool("0") is False
    with pytest.raises(ToolError):
        as_str("   ", "s")
    assert as_str("   ", "s", allow_empty=True) == "   "


def test_unique_path(tmp_path):
    f = tmp_path / "a.txt"
    assert unique_path(f) == f
    f.write_text("1")
    assert unique_path(f).name == "a-1.txt"


# --------------------------------------------------------------------------- #
# registry + tools (headless backend)
# --------------------------------------------------------------------------- #
@pytest.fixture()
def app_ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_TOKEN", "t" * 32)
    monkeypatch.setenv("AGENT_SANDBOX", str(tmp_path / "sandbox"))
    monkeypatch.setenv("AGENT_MOCK_DESKTOP", "1")
    cfg = load_config(explicit={"allow_unauthenticated": True})
    from agent_host.context import AppContext
    ctx = AppContext(cfg)
    yield ctx
    ctx.shutdown()


@pytest.fixture()
def registry(app_ctx):
    from agent_host.tools import build_registry
    return build_registry(app_ctx)


def test_registry_exposes_expected_tool_groups(registry):
    groups = registry.groups()
    assert set(groups) >= {"system", "powershell", "desktop", "files"}
    names = set(registry.names())
    for required in ["ping", "host_info", "ps_send", "ps_read", "ps_interrupt", "ps_reset",
                     "screenshot", "screenshot_region", "pixel_get", "pixel_find", "pixel_avg",
                     "mouse_click", "mouse_move", "mouse_scroll", "mouse_drag", "mouse_position",
                     "key_press", "key_combo", "type_text", "paste_text", "clipboard_get", "clipboard_set",
                     "window_list", "window_focus", "window_state", "window_resize",
                     "wait_pixel", "wait_stable", "wait_window", "fill_field", "fill_regions",
                     "file_read", "file_write", "file_list", "file_info", "file_download",
                     "file_mkdir", "file_copy", "file_move", "file_delete", "file_upload_to",
                     "sleep", "screen_list"]:
        assert required in names, required
    # every descriptor must be JSON serialisable and have an object schema
    for d in registry.descriptors():
        assert d["inputSchema"]["type"] == "object"
        json.dumps(d)


def test_unknown_tool_is_error(registry, app_ctx):
    res, _ = registry.call("no_such_tool", {}, app_ctx)
    assert res.is_error and res.data["error"] == "unknown_tool"


def test_ping_and_host_info(registry, app_ctx):
    res, _ = registry.call("ping", {}, app_ctx)
    assert not res.is_error and res.data["pong"] is True
    res, _ = registry.call("host_info", {}, app_ctx)
    assert not res.is_error
    assert res.data["server"] == "pc-agent-host"
    assert "desktop" in res.data["tool_groups"]
    assert res.data["platform"]["is_windows"] in (True, False)


def test_screenshot_mock_returns_png_image(registry, app_ctx):
    from PIL import Image
    res, _ = registry.call("screenshot", {}, app_ctx)
    assert not res.is_error
    assert res.data["width"] == 1920 and res.data["height"] == 1080
    assert len(res.images) == 1
    png = base64.b64decode(res.images[0].data_b64)
    im = Image.open(io.BytesIO(png))
    assert im.size == (1920, 1080)
    # MCP content conversion embeds the image
    blocks = registry.to_mcp_content(res)
    assert any(b["type"] == "image" for b in blocks)


def test_screenshot_region_and_pixel(registry, app_ctx):
    res, _ = registry.call("screenshot_region", {"x": 10, "y": 10, "width": 200, "height": 100}, app_ctx)
    assert not res.is_error and res.data["width"] == 200 and res.data["height"] == 100
    res, _ = registry.call("pixel_get", {"points": [{"x": 5, "y": 5}, {"x": 100, "y": 100}]}, app_ctx)
    assert not res.is_error and res.data["count"] == 2
    assert res.data["points"][0]["hex"].startswith("#")
    res, _ = registry.call("pixel_avg", {"x": 0, "y": 0, "width": 100, "height": 100}, app_ctx)
    assert not res.is_error and "avg_hex" in res.data


def test_pixel_find_locates_known_rectangle(app_ctx, tmp_path):
    # Draw a deterministic image on the mock desktop: patch the backend screenshot
    from agent_host.tools import build_registry
    from PIL import Image, ImageDraw
    reg = build_registry(app_ctx)
    backend = app_ctx.desktop_backend()
    buf = io.BytesIO()
    img = Image.new("RGB", (400, 300), (0, 0, 0))
    ImageDraw.Draw(img).rectangle([100, 100, 149, 149], fill=(255, 0, 0))
    img.save(buf, format="PNG")
    orig = backend.screenshot

    def fake_screenshot(bbox=None, _png=buf.getvalue()):
        from agent_host.desktop import Shot
        x0, y0, x1, y1 = bbox if bbox else (0, 0, 400, 300)
        im = Image.open(io.BytesIO(_png)).crop((x0, y0, x1, y1))
        b = io.BytesIO(); im.save(b, format="PNG")
        return Shot(b.getvalue(), im.width, im.height, (x0, y0, x1, y1))

    backend.screenshot = fake_screenshot
    res, _ = reg.call("pixel_find", {"color": "#FF0000", "tolerance": 5,
                                     "bbox": {"x": 0, "y": 0, "width": 400, "height": 300}}, app_ctx)
    assert not res.is_error
    assert res.data["matches"] == 50 * 50
    assert res.data["centroid"] == {"x": 124, "y": 124}
    bbox = res.data["bbox"]
    assert bbox == {"x": 100, "y": 100, "width": 50, "height": 50}
    # out-of-area colour -> no match with hint
    res, _ = reg.call("pixel_find", {"color": "0,0,255"}, app_ctx)
    assert res.data["matches"] == 0 and "hint" in res.data
    res, _ = reg.call("pixel_find", {"color": "notacolor"}, app_ctx)
    assert res.is_error and res.data["error"] == "invalid_arguments"


def test_mock_desktop_actions_recorded(registry, app_ctx):
    res, _ = registry.call("mouse_click", {"x": 10, "y": 20, "clicks": 2}, app_ctx)
    assert not res.is_error and res.data["clicked"] == {"x": 10, "y": 20}
    res, _ = registry.call("type_text", {"text": "merhaba"}, app_ctx)
    assert res.data["typed_chars"] == 7
    res, _ = registry.call("key_combo", {"keys": "ctrl+s"}, app_ctx)
    assert res.data["combo"] == "ctrl+s"
    res, _ = registry.call("window_list", {}, app_ctx)
    assert res.data["count"] == 1 and res.data["windows"][0]["title"] == "Mock Notepad"
    res, _ = registry.call("window_focus", {"title_contains": "notepad"}, app_ctx)
    assert res.data["focused"] is True
    evs = app_ctx.desktop_backend().events
    assert any(e["ev"] == "click" and e["clicks"] == 2 for e in evs)
    assert any(e["ev"] == "type" and e["text"] == "merhaba" for e in evs)


def test_mouse_click_validates_button(registry, app_ctx):
    res, _ = registry.call("mouse_click", {"x": 1, "y": 2, "button": "sideways"}, app_ctx)
    assert res.is_error and res.data["error"] == "invalid_arguments"


def test_fill_regions_calls_each_region(registry, app_ctx):
    regions = [
        {"x": 100, "y": 100, "width": 200, "height": 30, "text": "Ali Veli"},
        {"x": 100, "y": 200, "width": 200, "height": 30, "text": "Merhaba dünya", "submit": True},
    ]
    res, _ = registry.call("fill_regions", {"regions": regions}, app_ctx)
    assert not res.is_error
    assert res.data["filled"] == 2 and res.data["attempted"] == 2
    r0 = res.data["results"][0]
    assert r0["x"] == 200 and r0["y"] == 115  # center of the first region
    assert r0["submitted"] is False and res.data["results"][1]["submitted"] is True
    evs = app_ctx.desktop_backend().events
    clicks = [e for e in evs if e["ev"] == "click"]
    assert {"ev": "click", "x": 200, "y": 115, "button": "left", "clicks": 1} in clicks
    clips = [e for e in evs if e["ev"] == "clip"]
    assert any(c["text"] == "Ali Veli" for c in clips)


def test_fill_regions_validation(registry, app_ctx):
    res, _ = registry.call("fill_regions", {"regions": []}, app_ctx)
    assert res.is_error
    res, _ = registry.call("fill_regions", {"regions": [{"x": 1}]}, app_ctx)
    assert res.is_error and res.data["error"] == "invalid_arguments"


def test_fill_field_read_back(registry, app_ctx):
    # headless clipboard is non functional: read_back should surface the error but not crash
    res, _ = registry.call("fill_field", {"x": 5, "y": 5, "text": "abc", "read_back": True}, app_ctx)
    assert not res.is_error
    assert res.data["chars"] == 3 and res.data["submitted"] is False


def test_file_tools_roundtrip(registry, app_ctx, tmp_path):
    sb = app_ctx.sandbox
    res, _ = registry.call("file_write", {"path": "notlar/bilgi.txt", "text": "Merhaba İstanbul"}, app_ctx)
    assert not res.is_error and res.data["path"] == str((sb / "notlar/bilgi.txt").resolve())
    res, _ = registry.call("file_read", {"path": "notlar/bilgi.txt"}, app_ctx)
    assert res.data["text"] == "Merhaba İstanbul" and res.data["truncated"] is False
    res, _ = registry.call("file_list", {"path": "notlar"}, app_ctx)
    assert res.data["count"] == 1 and res.data["entries"][0]["name"] == "bilgi.txt"
    res, _ = registry.call("file_info", {"path": "notlar/bilgi.txt"}, app_ctx)
    assert res.data["exists"] and len(res.data["sha256"]) == 64
    # binary round trip through base64
    blob = bytes(range(256)) * 4
    res, _ = registry.call("file_write", {"path": "bin/data.exe", "base64": base64.b64encode(blob).decode()}, app_ctx)
    assert res.data["bytes"] == len(blob)
    res, _ = registry.call("file_read", {"path": "bin/data.exe", "mode": "base64"}, app_ctx)
    assert base64.b64decode(res.data["base64"]) == blob
    res, _ = registry.call("file_copy", {"src": "bin/data.exe", "dst": "bin/kopya.exe"}, app_ctx)
    assert Path(res.data["dst"]).exists()
    res, _ = registry.call("file_move", {"src": "bin/kopya.exe", "dst": "bin/tasinmis.exe"}, app_ctx)
    assert Path(res.data["dst"]).exists() and not Path(res.data["src"]).exists()
    res, _ = registry.call("file_delete", {"path": "bin/tasinmis.exe"}, app_ctx)
    assert res.data["deleted"]
    res, _ = registry.call("file_read", {"path": "yok.txt"}, app_ctx)
    assert res.is_error and res.data["error"] == "not_found"


def test_file_write_no_overwrite_makes_unique_name(registry, app_ctx):
    registry.call("file_write", {"path": "a.txt", "text": "1"}, app_ctx)
    res, _ = registry.call("file_write", {"path": "a.txt", "text": "2", "overwrite": False}, app_ctx)
    assert res.data["path"].endswith("a-1.txt")
    res, _ = registry.call("file_read", {"path": "a.txt"}, app_ctx)
    assert res.data["text"] == "1"


def test_file_read_head_mode_truncates(registry, app_ctx):
    registry.call("file_write", {"path": "big.txt", "text": "A" * 5000}, app_ctx)
    res, _ = registry.call("file_read", {"path": "big.txt", "mode": "head", "max_bytes": 100}, app_ctx)
    assert res.data["truncated"] is True and len(res.data["text"]) == 100
    assert "sha256" in res.data


def test_file_download_from_local_http(registry, app_ctx):
    """Spin a tiny HTTP server and download a binary file with an odd extension."""
    import http.server
    import threading

    payload = bytes(range(256)) * 16

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/missing":
                self.send_error(404, "nope"); return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    res, _ = registry.call("file_download", {"url": f"http://127.0.0.1:{port}/veri.xyz", "dest": "indirilen/veri.xyz"},
                           app_ctx)
    srv.shutdown()
    assert not res.is_error, res.data
    assert res.data["bytes"] == len(payload) and res.data["complete"] is True
    assert Path(res.data["path"]).read_bytes() == payload
    # 404 becomes a structured error
    srv2_res, _ = registry.call("file_download", {"url": "http://127.0.0.1:1/x.bin"}, app_ctx)
    assert srv2_res.is_error and srv2_res.data["error"] in ("network_error", "http_error")


def test_canvas_like_unicode_typing(registry, app_ctx):
    text = "Türkçe: ğüşıöç — Δοκιμή — 日本語 — emoji 🚀\nYeni satır"
    res, _ = registry.call("paste_text", {"text": text}, app_ctx)
    assert res.data["pasted_chars"] == len(text)
    ev = [e for e in app_ctx.desktop_backend().events if e["ev"] == "clip"]
    assert any(e["text"] == text for e in ev)
    combos = [e for e in app_ctx.desktop_backend().events if e["ev"] == "combo"]
    assert any(c["keys"] == "ctrl+v" for c in combos)


# --------------------------------------------------------------------------- #
# PowerShell session framing with the fake shell
# --------------------------------------------------------------------------- #
def test_ps_session_framing_and_persistence(tmp_path):
    from agent_host.ps_session import PsSession
    fake = Path(__file__).with_name("fake_shell.py")
    sess = PsSession("t1", str(fake), "fake", cwd=str(tmp_path), startup_timeout_s=10)
    try:
        sess.start()
        r = sess.send("echo merhaba dünya")
        assert r["completed"] and r["ok"] and r["output"] == "merhaba dünya"
        r = sess.send("set sayi 42")
        assert "sayi=42" in r["output"]
        r = sess.send("get sayi")
        assert r["output"] == "42"  # variable survived between calls
        r = sess.send("fail boom")
        assert r["completed"] and not r["ok"]
        assert "ERROR: boom" in r["stderr"] and r["output"] == ""   # stderr is separated from stdout
        # timed out call stays alive and output can be collected later
        r = sess.send("slow 0.8 gecikmeli", timeout_s=0.2)
        assert r.get("timed_out") is True and r["completed"] is False
        call_id = r["call_id"]
        got = sess.read(call_id, wait_s=3)
        assert got["completed"] and "gecikmeli" in got["output"]
        # raw stdout from the script is attributed to the running call
        r = sess.send("ping")
        assert "pong-raw" in r["output"]
        # soft interrupt
        r = sess.send("slow 2 iptal-edilecek", wait=False)
        cid = r["call_id"]
        ir = sess.interrupt(cid)
        assert ir["cancelled"] is True
        # hard interrupt restarts the session and clears variables
        hr = sess.interrupt(hard=True)
        assert hr["restarted"] and sess.alive
        r = sess.send("get sayi")
        assert r["output"] == ""
    finally:
        sess.close()


def test_ps_manager_reuses_session_and_reports_info(tmp_path):
    from agent_host.ps_session import PsManager
    from agent_host.config import PsConfig
    fake = Path(__file__).with_name("fake_shell.py")
    mgr = PsManager(PsConfig(shell=str(fake), default_timeout_s=10), tmp_path)
    try:
        s1 = mgr.get("default")
        s2 = mgr.get("default")
        assert s1 is s2 and s1.alive
        s1.send("set kedi miyav")
        assert mgr.get("default").send("get kedi")["output"] == "miyav"
        other = mgr.get("ikinci")
        assert other is not s1 and other.send("get kedi")["output"] == ""
        infos = mgr.list()
        assert {i["session"] for i in infos} == {"default", "ikinci"}
        assert infos[0]["total_calls"] >= 2
    finally:
        mgr.close_all()


def test_ps_tools_report_missing_session(registry, app_ctx):
    # argument validation happens before any shell lookup
    res, _ = registry.call("ps_send", {"script": ""}, app_ctx)
    assert res.is_error and res.data["error"] == "invalid_arguments"
    res, _ = registry.call("ps_send", {}, app_ctx)
    assert res.is_error and res.data["error"] == "invalid_arguments"
    # on a host without PowerShell the error must be explicit and actionable
    res, _ = registry.call("ps_read", {"session": "yok-boyle"}, app_ctx)
    assert res.is_error and res.data["error"] in ("session_not_found", "powershell_not_found")


def test_ps_tools_work_through_fake_shell(app_ctx, tmp_path):
    """Full tool layer against the fake PowerShell: ps_send/ps_read/ps_reset."""
    from agent_host.tools import build_registry
    app_ctx.cfg.ps.shell = str(Path(__file__).with_name("fake_shell.py"))
    app_ctx.cfg.ps.startup_timeout_s = 10
    app_ctx.ps = type(app_ctx.ps)(app_ctx.cfg.ps, app_ctx.sandbox)
    reg = build_registry(app_ctx)
    res, _ = reg.call("ps_send", {"script": "set ad No 1"}, app_ctx)
    assert not res.is_error, res.data
    assert "ad=No 1" in res.data["output"] and res.data["ok"] is True
    res, _ = reg.call("ps_send", {"script": "get ad", "session": "default"}, app_ctx)
    assert res.data["output"] == "No 1"
    res, _ = reg.call("ps_read", {"session": "default"}, app_ctx)
    assert res.data["found"] is True and res.data["output"] == "No 1"
    assert res.data["stderr"] == ""
    res, _ = reg.call("ps_read", {"session": "default"}, app_ctx)
    assert res.data["output"] == ""  # buffer was cleared
    res, _ = reg.call("ps_reset", {"session": "default"}, app_ctx)
    assert res.data["restarted"] and res.data["alive"]
    res, _ = reg.call("ps_send", {"script": "get ad"}, app_ctx)
    assert res.data["output"] == ""
    res, _ = reg.call("ps_sessions", {}, app_ctx)
    assert res.data["sessions"][0]["session"] == "default"


# --------------------------------------------------------------------------- #
# hardening tests (No 2 kabul matrisi: 6.7, 7.1, 7.3, 4.1)
# --------------------------------------------------------------------------- #
def test_sandbox_jail_is_default_and_blocks_absolute_escape(app_ctx, tmp_path):
    from agent_host.tools import build_registry
    reg = build_registry(app_ctx)
    assert app_ctx.cfg.files.allow_outside_sandbox is False
    outside = tmp_path / "gizli.txt"
    outside.write_text("sifre")
    res, _ = reg.call("file_read", {"path": str(outside)}, app_ctx)
    assert res.is_error and res.data["error"] == "permission_denied"
    res, _ = reg.call("file_write", {"path": "../kacak.txt", "text": "x"}, app_ctx)
    assert res.is_error and res.data["error"] == "permission_denied"
    # inside relative path still works
    res, _ = reg.call("file_write", {"path": "alt/dizin/iyi.txt", "text": "ok"}, app_ctx)
    assert not res.is_error


def test_sandbox_jail_blocks_symlink_escape(app_ctx):
    from agent_host.tools import build_registry
    reg = build_registry(app_ctx)
    target = app_ctx.sandbox.parent / "disarida.txt"
    target.write_text("gizli")
    link = app_ctx.sandbox / "link.txt"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink desteklenmiyor")
    res, _ = reg.call("file_read", {"path": "link.txt"}, app_ctx)
    assert res.is_error and res.data["error"] == "permission_denied"


def test_file_download_blocked_scheme_and_redirect(app_ctx):
    import http.server
    import threading
    from agent_host.tools import build_registry
    reg = build_registry(app_ctx)
    res, _ = reg.call("file_download", {"url": "file:///etc/passwd"}, app_ctx)
    assert res.is_error and res.data["error"] == "invalid_arguments"

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/redir":
                self.send_response(302)
                self.send_header("Location", "ftp://example.com/x.bin")
                self.end_headers()
                return
            self.send_response(302)
            self.send_header("Location", "/final.bin")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        res, _ = reg.call("file_download", {"url": f"http://127.0.0.1:{port}/redir"}, app_ctx)
        assert res.is_error, res.data  # ftp redirect rejected
    finally:
        srv.shutdown()


def test_host_allowed_list_is_enforced(app_ctx):
    from agent_host.tools import build_registry
    app_ctx.cfg.files.allow_url_hosts = ["ornek.com"]
    reg = build_registry(app_ctx)
    res, _ = reg.call("file_download", {"url": "http://127.0.0.1:9/x.bin"}, app_ctx)
    assert res.is_error and res.data["error"] == "permission_denied"


def test_desktop_locked_returns_honest_error(app_ctx, monkeypatch):
    from agent_host.tools import build_registry
    reg = build_registry(app_ctx)
    backend = app_ctx.desktop_backend()
    monkeypatch.setattr(backend, "input_desktop",
                        lambda: {"available": False, "locked": True, "reason": "Winlogon masaüstü"})
    app_ctx._desk_cache = None
    for tool, args in [("screenshot", {}), ("mouse_click", {"x": 1, "y": 2}), ("type_text", {"text": "a"}),
                       ("fill_field", {"x": 1, "y": 2, "text": "a"})]:
        res, _ = reg.call(tool, args, app_ctx)
        assert res.is_error, tool
        assert res.data["error"] == "desktop_locked", (tool, res.data)
        assert "kilitli" in res.data["message"].lower() or "Kullanılamıyor" in res.data["message"]
    # read-only window listing still works while locked
    res, _ = reg.call("window_list", {}, app_ctx)
    assert not res.is_error


# --------------------------------------------------------------------------- #
# regressions found in the self-review round (v1.0.2)
# --------------------------------------------------------------------------- #
def test_mouse_click_with_modifiers_uses_backend_interface(registry, app_ctx):
    res, _ = registry.call("mouse_click", {"x": 7, "y": 8, "modifiers": ["ctrl", "shift"]}, app_ctx)
    assert not res.is_error, res.data
    assert res.data["modifiers"] == ["ctrl", "shift"]
    evs = [e["ev"] for e in app_ctx.desktop_backend().events]
    assert evs.count("key_down") == 2 and evs.count("key_up") == 2
    assert "click" in evs


def test_mouse_click_rejects_unknown_modifier(registry, app_ctx):
    res, _ = registry.call("mouse_click", {"x": 1, "y": 1, "modifiers": ["hiper-tus"]}, app_ctx)
    assert res.is_error and res.data["error"] == "tool_exception"
    assert "Bilinmeyen tuş" in res.data["message"]


def test_mouse_drag_goes_through_backend(registry, app_ctx):
    res, _ = registry.call("mouse_drag", {"x1": 0, "y1": 0, "x2": 40, "y2": 60, "duration_s": 0.05}, app_ctx)
    assert not res.is_error, res.data
    drags = [e for e in app_ctx.desktop_backend().events if e["ev"] == "drag"]
    assert drags and drags[0]["to"] == [40, 60] and drags[0]["button"] == "left"
    res, _ = registry.call("mouse_drag", {"x1": 0, "y1": 0, "x2": 5, "y2": 5, "button": "sag"}, app_ctx)
    assert not res.is_error  # bilinmeyen düğme sol kabul edilir (WindowsBackend ile aynı davranış)


def test_ps_read_and_interrupt_unknown_session_use_session_not_found(registry, app_ctx):
    for tool in ("ps_read", "ps_interrupt"):
        res, _ = registry.call(tool, {"session": "hic-yok"}, app_ctx)
        assert res.is_error and res.data["error"] == "session_not_found", (tool, res.data)
        assert res.data["details"]["known"] == []


def test_audit_redacts_bearer_and_env_secrets_in_string_args(tmp_path):
    """Kontrol listesi §1: denetim kaydı komut metnini maskeli yazmalı (Bearer/env token)."""
    import json as _json
    from agent_host.config import load_config
    from agent_host.context import AppContext
    audit = tmp_path / "audit.jsonl"
    cfg = load_config(explicit={"allow_unauthenticated": True,
                                "files": {"sandbox_dir": str(tmp_path / "sb")},
                                "audit_log": str(audit)})
    ctx = AppContext(cfg)
    ctx.audit("ps_send", {"script": "curl -H 'Authorization: Bearer abcdef0123456789abcdef' x",
                          "password": "hunter2hunter2", "note": "token=supersecretvalue123"}, ok=True,
              duration_ms=3, source="call")
    line = audit.read_text(encoding="utf-8").strip().splitlines()[-1]
    rec = _json.loads(line)
    assert "abcdef0123456789abcdef" not in line
    assert "hunter2" not in line
    assert "supersecretvalue123" not in line
    assert "***REDACTED***" in rec["args"]["script"]
    assert rec["tool"] == "ps_send" and rec["ok"] is True


def test_short_token_warns_but_starts(tmp_path, monkeypatch, caplog):
    """Kısa token reddedilmez ama uyarı loglanır (denetim maskeleme deseni <12 kr yakalamaz)."""
    import logging as _logging
    monkeypatch.delenv("AGENT_TOKEN", raising=False)
    monkeypatch.delenv("AGENT_ALLOW_UNAUTHENTICATED", raising=False)
    with caplog.at_level(_logging.WARNING, logger="agent_host"):
        cfg = load_config(explicit={"token": "kisa-token", "files": {"sandbox_dir": str(tmp_path / "sb")}})
    assert cfg.token == "kisa-token"
    assert any("kısa" in r.message.lower() or "kisa" in r.message.lower() for r in caplog.records)


def test_long_token_does_not_warn(tmp_path, monkeypatch, caplog):
    import logging as _logging
    monkeypatch.delenv("AGENT_TOKEN", raising=False)
    with caplog.at_level(_logging.WARNING, logger="agent_host"):
        load_config(explicit={"token": "a" * 64, "files": {"sandbox_dir": str(tmp_path / "sb")}})
    assert not any("kısa" in r.message.lower() for r in caplog.records)


def test_default_body_limit_is_128_mb():
    from agent_host.config import HostConfig
    assert HostConfig().max_body_mb == 128
