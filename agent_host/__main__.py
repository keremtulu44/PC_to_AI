"""Application object + CLI entry point for pc-agent host.

Usage:
    python -m agent_host                       # reads config.json / env
    python -m agent_host --config config.json --port 8765 --token ...
    python -m agent_host --check               # self check, does not serve
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
import time
from pathlib import Path

from . import SERVER_NAME, __version__
from .config import load_config
from .context import AppContext
from .safety import redact
from .server import make_server
from .tools import build_registry

log = logging.getLogger("agent_host")


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ctx = AppContext(cfg)
        self.registry = build_registry(self.ctx)


def _setup_logging(cfg) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if cfg.log_file:
        p = Path(cfg.log_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(p, encoding="utf-8"))
    logging.basicConfig(
        level=getattr(logging, str(cfg.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def self_check(cfg) -> int:
    """Quick diagnostics used by install.ps1 / doctor.ps1. Returns process exit code."""
    from .ps_session import find_shell
    ok = True
    print(f"{SERVER_NAME} v{__version__} öz-kontrol")
    print(f"  Config: host={cfg.host} port={cfg.port} auth={'kapalı' if cfg.allow_unauthenticated else 'açık'} "
          f"sandbox={cfg.sandbox_path()}")
    print(f"  Token: {'ayarlı (' + str(len(cfg.token)) + ' karakter)' if cfg.token else 'YOK'}")
    try:
        from PIL import Image  # noqa: F401
        print("  Pillow: kurulu")
    except Exception as exc:
        ok = False
        print(f"  Pillow: HATA {exc}")
    try:
        exe, flavor = find_shell(cfg.ps.shell)
        print(f"  PowerShell: {exe} ({flavor})")
    except Exception as exc:
        ok = False
        print(f"  PowerShell: HATA {exc}")
    # PowerShell round trip
    try:
        from .ps_session import PsManager
        mgr = PsManager(cfg.ps, cfg.sandbox_path())
        sess = mgr.get("check")
        res = sess.send("$env:COMPUTERNAME + '|' + $PSVersionTable.PSVersion.ToString()", timeout_s=25)
        if res["completed"] and res["ok"]:
            print(f"  PowerShell tur: OK -> {res['output'].strip()[:120]}")
        else:
            ok = False
            print(f"  PowerShell tur: HATA -> {redact(res.get('output', ''))[:300]}")
        mgr.close_all()
    except Exception as exc:
        ok = False
        print(f"  PowerShell tur: HATA {exc}")
    # desktop backend
    try:
        app_ctx = AppContext(cfg)
        b = app_ctx.desktop_backend()
        print(f"  Masaüstü arka ucu: {type(b).__name__}")
        shots = b.screens()
        print(f"  Ekranlar: {json.dumps(shots, ensure_ascii=False)[:300]}")
        shot = b.screenshot()
        print(f"  Ekran görüntüsü: {shot.width}x{shot.height}, {len(shot.png)} bayt")
        app_ctx.shutdown()
    except Exception as exc:
        print(f"  Masaüstü arka ucu: HATA {exc}")
        if cfg.desktop.fail_on_mock:
            ok = False
    print("SONUÇ:", "HAZIR" if ok else "SORUN VAR")
    return 0 if ok else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, description="PC agent host: MCP + REST köprüsü")
    parser.add_argument("--config", help="config.json yolu (varsayılan: ./config.json ya da AGENT_CONFIG)")
    parser.add_argument("--host", help="Dinlenecek adres (varsayılan 127.0.0.1)")
    parser.add_argument("--port", type=int, help="Dinlenecek port (varsayılan 8765)")
    parser.add_argument("--token", help="Bearer token (AGENT_TOKEN)")
    parser.add_argument("--sandbox", help="Sandbox dizini")
    parser.add_argument("--check", action="store_true", help="Yalnızca öz-kontrol yap ve çık")
    parser.add_argument("--version", action="store_true", help="Sürümü yazdır")
    parser.add_argument("--print-config", action="store_true", help="Etkin yapılandırmayı (token gizli) yazdır")
    args = parser.parse_args(argv)

    if args.version:
        print(f"{SERVER_NAME} {__version__}")
        return 0

    explicit: dict = {}
    for key in ("host", "port", "token"):
        val = getattr(args, key)
        if val:
            explicit[key] = val
    if args.sandbox:
        explicit["files"] = {"sandbox_dir": args.sandbox}

    if args.check:
        # in check mode an empty token is fine (server is not started)
        try:
            cfg = load_config(args.config, explicit)
        except SystemExit:
            from .config import HostConfig
            cfg = HostConfig()
            if explicit:
                for k, v in explicit.items():
                    if k == "files":
                        cfg.files.sandbox_dir = v.get("sandbox_dir", "")
                    else:
                        setattr(cfg, k, v)
            _ = cfg.sandbox_path()
        _setup_logging(cfg)
        return self_check(cfg)

    cfg = load_config(args.config, explicit)
    _setup_logging(cfg)
    if args.print_config:
        print(json.dumps(cfg.redacted(), ensure_ascii=False, indent=2))
        return 0

    app = App(cfg)
    server = make_server(app)
    log.info("%s v%s başlıyor: http://%s:%s (auth=%s, sandbox=%s)",
             SERVER_NAME, __version__, cfg.host, cfg.port,
             "kapalı" if cfg.allow_unauthenticated else "bearer", cfg.sandbox_path())
    log.info("Araçlar (%d): %s", len(app.registry.names()), ", ".join(sorted(app.registry.names())))

    stop = threading.Event()

    def _signal(signum, _frame):
        log.info("Sinyal %s: kapanılıyor...", signum)
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _signal)
        except Exception:
            pass

    t = threading.Thread(target=server.serve_forever, name="http", daemon=True)
    t.start()
    try:
        while not stop.wait(0.5):
            pass
    finally:
        try:
            server.server_close()
        finally:
            app.ctx.shutdown()
    log.info("Kapandı.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
