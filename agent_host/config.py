"""Configuration loading for pc-agent host.

Precedence: explicit dict > environment variables > config.json > defaults.
No hard dependency on the platform (works on Windows and Linux for tests).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path


@dataclass
class DesktopConfig:
    enabled: bool = True
    # When True and a tool needs coordinates, a 1:1 virtual screen match is assumed
    # unless the caller passes an explicit mapping. Kept for future scaling policy.
    fail_on_mock: bool = True


@dataclass
class PsConfig:
    shell: str | None = None           # explicit powershell.exe / pwsh path
    startup_timeout_s: float = 20.0
    default_timeout_s: float = 30.0
    max_timeout_s: float = 600.0
    cwd: str | None = None
    env: dict = field(default_factory=dict)
    no_profile: bool = True
    max_output_chars: int = 200_000      # per session buffer cap
    max_pending_calls: int = 8           # concurrent ps_* requests allowed


@dataclass
class FilesConfig:
    sandbox_dir: str = ""                # resolved at runtime if empty
    max_download_mb: int = 512
    max_read_mb: int = 32
    allow_outside_sandbox: bool = False  # varsayılan: dosya araçları sandbox'a hapsedilir (kök dışı yol reddedilir)
    download_timeout_s: float = 300.0
    allow_url_hosts: list | None = None  # None = any host


@dataclass
class HostConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    allow_unauthenticated: bool = False
    max_body_mb: int = 128               # base64 ~%33 şişirir; Cloudflare edge sınırı 100 MB (Worker MAX_BODY_MB)
    max_inline_image_bytes: int = 3_500_000  # larger screenshots go to a file path only
    log_level: str = "INFO"
    log_file: str | None = None
    audit_log: str = ""                 # JSONL denetim kaydı (boşsa <sandbox>/../logs/audit.jsonl)
    audit_max_mb: int = 20
    ps: PsConfig = field(default_factory=PsConfig)
    desktop: DesktopConfig = field(default_factory=DesktopConfig)
    files: FilesConfig = field(default_factory=FilesConfig)

    # ---- derived -------------------------------------------------------
    def sandbox_path(self) -> Path:
        raw = self.files.sandbox_dir or os.environ.get("AGENT_SANDBOX") or str(Path.home() / "pc-agent-sandbox")
        p = Path(raw).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        self.files.sandbox_dir = str(p.resolve())
        return Path(self.files.sandbox_dir).resolve()

    def redacted(self) -> dict:
        d = asdict(self)
        d["token"] = "***" if self.token else ""
        return d


def _from_mapping(cfg: HostConfig, data: dict) -> HostConfig:
    for key in ("host", "port", "token", "allow_unauthenticated", "max_body_mb",
                "max_inline_image_bytes", "log_level", "log_file", "audit_log", "audit_max_mb"):
        if key in data and data[key] is not None:
            current = getattr(cfg, key)
            if current is None:
                setattr(cfg, key, data[key])
            else:
                setattr(cfg, key, type(current)(data[key]) if not isinstance(current, bool) else bool(data[key]))
    if "ps" in data and isinstance(data["ps"], dict):
        for k, v in data["ps"].items():
            if hasattr(cfg.ps, k):
                setattr(cfg.ps, k, v)
    if "desktop" in data and isinstance(data["desktop"], dict):
        for k, v in data["desktop"].items():
            if hasattr(cfg.desktop, k):
                setattr(cfg.desktop, k, v)
    if "files" in data and isinstance(data["files"], dict):
        for k, v in data["files"].items():
            if hasattr(cfg.files, k):
                setattr(cfg.files, k, v)
    return cfg


def _env_overrides(cfg: HostConfig) -> HostConfig:
    env = os.environ
    if env.get("AGENT_HOST"):
        cfg.host = env["AGENT_HOST"]
    if env.get("AGENT_PORT"):
        cfg.port = int(env["AGENT_PORT"])
    if env.get("AGENT_TOKEN"):
        cfg.token = env["AGENT_TOKEN"]
    if env.get("AGENT_ALLOW_UNAUTHENTICATED"):
        cfg.allow_unauthenticated = env["AGENT_ALLOW_UNAUTHENTICATED"].lower() in ("1", "true", "yes")
    if env.get("AGENT_SANDBOX"):
        cfg.files.sandbox_dir = env["AGENT_SANDBOX"]
    if env.get("AGENT_PS_SHELL"):
        cfg.ps.shell = env["AGENT_PS_SHELL"]
    if env.get("AGENT_LOG_LEVEL"):
        cfg.log_level = env["AGENT_LOG_LEVEL"]
    if env.get("AGENT_LOG_FILE"):
        cfg.log_file = env["AGENT_LOG_FILE"]
    if env.get("AGENT_DESKTOP_ENABLED"):
        cfg.desktop.enabled = env["AGENT_DESKTOP_ENABLED"].lower() in ("1", "true", "yes")
    if env.get("AGENT_ALLOW_OUTSIDE_SANDBOX"):
        cfg.files.allow_outside_sandbox = env["AGENT_ALLOW_OUTSIDE_SANDBOX"].lower() in ("1", "true", "yes")
    return cfg


def load_config(config_path: str | None = None, explicit: dict | None = None) -> HostConfig:
    cfg = HostConfig()
    path = config_path or os.environ.get("AGENT_CONFIG")
    if path and Path(path).is_file():
        try:
            cfg = _from_mapping(cfg, json.loads(Path(path).read_text(encoding="utf-8-sig")))
        except Exception as exc:  # pragma: no cover - config errors are surfaced at startup
            raise SystemExit(f"config.json okunamadı: {path}: {exc}")
    cfg = _env_overrides(cfg)
    if explicit:
        cfg = _from_mapping(cfg, explicit)
    if not cfg.token and not cfg.allow_unauthenticated:
        raise SystemExit(
            "AGENT_TOKEN boş. Sunucuyu başlatmak için güçlü bir token ver (env AGENT_TOKEN veya config.json -> token) "
            "ya da yalnızca yerel test için AGENT_ALLOW_UNAUTHENTICATED=1 kullan."
        )
    if cfg.token and len(cfg.token) < 24 and not cfg.allow_unauthenticated:
        import logging as _logging
        _logging.getLogger("agent_host").warning(
            "AGENT_TOKEN kısa (%d karakter). En az 24 karakter (ideali 64 hex) önerilir; "
            "kısa token denetim kaydı maskelemesinde desenle yakalanmayabilir.", len(cfg.token))
    cfg.sandbox_path()
    return cfg
