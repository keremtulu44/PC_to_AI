"""Runtime context handed to every tool handler: config, sandbox, ps manager, platform info."""
from __future__ import annotations

import json
import os
import platform
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__, SERVER_NAME
from .config import HostConfig
from .ps_session import PsManager


@dataclass
class PlatformInfo:
    os_name: str
    is_windows: bool
    release: str
    version: str
    machine: str
    hostname: str
    python: str
    user: str


def detect_platform() -> PlatformInfo:
    return PlatformInfo(
        os_name=os.name,
        is_windows=(os.name == "nt"),
        release=platform.release(),
        version=platform.version(),
        machine=platform.machine(),
        hostname=platform.node(),
        python=platform.python_version(),
        user=os.environ.get("USERNAME") or os.environ.get("USER") or "",
    )


class AppContext:
    def __init__(self, cfg: HostConfig):
        self.cfg = cfg
        self.sandbox: Path = cfg.sandbox_path()
        self.platform = detect_platform()
        self.started_at = time.time()
        self.ps = PsManager(cfg.ps, self.sandbox)
        self._desktop = None
        self._desktop_error: str | None = None
        self.requests = 0
        self.tool_calls = 0
        self.last_request_at: float | None = None
        self._desk_cache: tuple[float, dict] | None = None
        self._audit_lock = threading.Lock()
        self._audit_path = self._resolve_audit_path()
        self._audit_warned = False

    # ---- lazy desktop backend -------------------------------------------
    def desktop_backend(self):
        """Return the desktop backend object or raise a ToolError explaining why not."""
        if self._desktop is None and self._desktop_error is None:
            from .desktop import create_backend
            try:
                self._desktop = create_backend(self)
            except Exception as exc:  # pragma: no cover - platform dependent
                self._desktop_error = f"{type(exc).__name__}: {exc}"
        if self._desktop_error and self._desktop is None:
            from .errors import ToolError
            raise ToolError("desktop_unavailable", f"Masaüstü arka ucu kullanılamıyor: {self._desktop_error}",
                            "Windows'ta pywin32 + Pillow kurulu olmalı (pip install -r requirements.txt).")
        return self._desktop

    def _resolve_audit_path(self) -> Path | None:
        raw = (self.cfg.audit_log or "").strip()
        if raw.lower() in ("off", "none", "0", "false"):
            return None
        p = Path(raw).expanduser() if raw else (self.sandbox.parent / "logs" / "audit.jsonl")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            return None

    def audit(self, tool: str, args: dict, *, ok: bool, duration_ms: int, error: str | None = None,
              source: str = "http") -> None:
        """Append one JSONL audit record: tool, time, outcome and a short redacted argument summary.
        The token, bearer headers and long/base64 payloads are never written; string arguments are
        passed through safety.redact() so a token pasted into a script never lands in the log."""
        path = self._audit_path
        if path is None:
            return
        try:
            summary = {}
            for k, v in list((args or {}).items())[:12]:
                if k in ("base64", "token", "password", "headers", "authorization"):
                    summary[k] = f"<{type(v).__name__} {len(str(v))} chars>"
                elif isinstance(v, str):
                    from .safety import redact as _redact
                    summary[k] = _redact(v)[:160]
                elif isinstance(v, (int, float, bool)) or v is None:
                    summary[k] = v
                else:
                    summary[k] = f"<{type(v).__name__}>"
            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()), "ms": int(time.time() * 1000),
                   "tool": tool, "ok": bool(ok), "duration_ms": int(duration_ms), "source": source,
                   "args": summary}
            if error:
                from .safety import redact
                rec["error"] = redact(str(error))[:300]
            line = json.dumps(rec, ensure_ascii=False, default=str)
            with self._audit_lock:
                # basit boyut sınırı: 20 MB'ı aşınca .1'e devret
                if path.exists() and path.stat().st_size > self.cfg.audit_max_mb * 1024 * 1024:
                    rotated = path.with_suffix(path.suffix + ".1")
                    try:
                        if rotated.exists():
                            rotated.unlink()
                        path.rename(rotated)
                    except OSError:
                        pass
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:
            if not self._audit_warned:
                self._audit_warned = True
                try:
                    import logging
                    logging.getLogger("agent_host").warning("denetim kaydı yazılamadı: %s", path)
                except Exception:
                    pass

    def desktop_status(self, max_age_s: float = 1.0) -> dict:
        """Cheap, cached answer to 'is the interactive desktop usable right now?'."""
        now = time.time()
        if self._desk_cache and now - self._desk_cache[0] < max_age_s:
            return self._desk_cache[1]
        try:
            b = self.desktop_backend()
            fn = getattr(b, "input_desktop", None)
            status = fn() if callable(fn) else {"available": True, "locked": False, "reason": None}
        except Exception as exc:
            status = {"available": False, "locked": None, "reason": f"{type(exc).__name__}: {exc}"}
        self._desk_cache = (now, status)
        return status

    def info(self) -> dict:
        return {
            "server": SERVER_NAME,
            "version": __version__,
            "platform": self.platform.__dict__,
            "sandbox": str(self.sandbox),
            "config": self.cfg.redacted(),
            "uptime_s": round(time.time() - self.started_at, 1),
            "requests": self.requests,
            "tool_calls": self.tool_calls,
            "ps_sessions": self.ps.list(),
            "desktop_backend": type(self._desktop).__name__ if self._desktop else None,
            "desktop_error": self._desktop_error,
            "desktop_status": self.desktop_status(),
            "audit_log": str(self._audit_path) if self._audit_path else None,
        }

    def shutdown(self) -> None:
        self.ps.close_all()
        try:
            if self._desktop is not None and hasattr(self._desktop, "close"):
                self._desktop.close()
        except Exception:
            pass
