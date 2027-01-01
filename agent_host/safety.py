"""Safety helpers: sandbox path handling, secret redaction, argument coercion."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .errors import permission_denied, invalid_arguments


def canonical(p: Path) -> Path:
    """Fully resolved path: symlinks, junctions and 8.3 names are expanded so that the
    sandbox check cannot be bypassed with a link (junction/symlink) pointing outside."""
    try:
        return Path(os.path.realpath(str(p)))
    except OSError:  # pragma: no cover
        return Path(os.path.abspath(str(p)))


def resolve_path(raw: str | None, sandbox: Path, allow_outside: bool = True, *, must_exist: bool = False,
                 default_name: str | None = None) -> Path:
    """Resolve a user supplied path.

    - absolute paths are taken as-is (Windows or POSIX)
    - relative paths are resolved against the sandbox directory
    - when allow_outside is False, anything outside the sandbox is rejected
    """
    if raw is None or str(raw).strip() == "":
        if default_name is None:
            raise invalid_arguments("path boş olamaz.")
        raw = default_name
    raw = os.path.expandvars(os.path.expanduser(str(raw).strip().strip('"')))
    p = Path(raw)
    if not p.is_absolute():
        p = sandbox / p
    p = canonical(p)
    if not allow_outside:
        try:
            p.relative_to(canonical(sandbox))
        except ValueError:
            raise permission_denied(
                f"Yol sandbox dışında: {p}",
                f"İzin verilen dizin: {sandbox}. config.files.allow_outside_sandbox=true ile gevşetilebilir.",
                path=str(p), sandbox=str(sandbox),
            )
    if must_exist and not p.exists():
        from .errors import not_found
        raise not_found(f"Bulunamadı: {p}", "Önce file_list veya ps_send ile yolu doğrula.", path=str(p))
    return p


def unique_path(p: Path) -> Path:
    """Return a non-existing path by appending -1, -2 ... before the suffix."""
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    parent = p.parent
    for i in range(1, 10_000):
        cand = parent / f"{stem}-{i}{suffix}"
        if not cand.exists():
            return cand
    return parent / f"{stem}-{int(time.time())}{suffix}"


_SECRET_PATTERNS = [
    # generic bearer tokens
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"),
    # api keys / tokens in env style assignments
    re.compile(r"(?i)\b(token|api[_-]?key|secret|password|passwd|pwd)\b(\s*[:=]\s*)(['\"]?)[^\s'\"]{6,}\3"),
]


def redact(text: str, extra_secrets: list[str] | None = None) -> str:
    """Best-effort secret redaction for text that leaves the machine (logs, zip checks)."""
    if not text:
        return text
    out = text
    for secret in (extra_secrets or []):
        if secret and len(secret) >= 6:
            out = out.replace(secret, "***REDACTED***")
    out = _SECRET_PATTERNS[0].sub(r"\1***REDACTED***", out)
    out = _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)}{m.group(2)}***REDACTED***", out)
    return out


def contains_secret(text: str, secrets: list[str]) -> bool:
    return any(s and len(s) >= 6 and s in text for s in secrets)


# ---- argument coercion ------------------------------------------------------

def as_int(value, name: str, *, lo: int | None = None, hi: int | None = None, default: int | None = None) -> int:
    if value is None or value == "":
        if default is not None:
            return default
        raise invalid_arguments(f"'{name}' zorunlu bir tam sayı.")
    if isinstance(value, bool):
        raise invalid_arguments(f"'{name}' tam sayı olmalı, bool değil.")
    try:
        iv = int(float(value)) if isinstance(value, str) and "." in value else int(value)
    except (TypeError, ValueError):
        raise invalid_arguments(f"'{name}' tam sayı olmalı, alınan: {value!r}")
    if lo is not None and iv < lo:
        raise invalid_arguments(f"'{name}' en az {lo} olmalı, alınan: {iv}")
    if hi is not None and iv > hi:
        raise invalid_arguments(f"'{name}' en fazla {hi} olmalı, alınan: {iv}")
    return iv


def as_float(value, name: str, *, lo: float | None = None, hi: float | None = None,
             default: float | None = None) -> float:
    if value is None or value == "":
        if default is not None:
            return float(default)
        raise invalid_arguments(f"'{name}' zorunlu bir sayı.")
    try:
        fv = float(value)
    except (TypeError, ValueError):
        raise invalid_arguments(f"'{name}' sayı olmalı, alınan: {value!r}")
    if fv != fv:  # NaN
        raise invalid_arguments(f"'{name}' NaN olamaz.")
    if lo is not None and fv < lo:
        raise invalid_arguments(f"'{name}' en az {lo} olmalı, alınan: {fv}")
    if hi is not None and fv > hi:
        raise invalid_arguments(f"'{name}' en fazla {hi} olmalı, alınan: {fv}")
    return fv


def as_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on", "evet", "acik", "açık")


def as_str(value, name: str, *, allow_empty: bool = False, max_len: int = 200_000) -> str:
    if value is None:
        if allow_empty:
            return ""
        raise invalid_arguments(f"'{name}' zorunlu bir metin.")
    if not isinstance(value, str):
        value = str(value)
    if len(value) > max_len:
        raise invalid_arguments(f"'{name}' çok uzun ({len(value)} > {max_len}).")
    if not allow_empty and value.strip() == "":
        raise invalid_arguments(f"'{name}' boş olamaz.")
    return value
