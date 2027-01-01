"""System / diagnostics tools: host_info, ping, sleep."""
from __future__ import annotations

import os
import platform
import shutil
import time

from .. import __version__, SERVER_NAME
from ..errors import invalid_arguments
from ..safety import as_float
from .registry import ToolDef

PING_DESC = "Sunucunun ayakta olduğunu ve gecikmeyi doğrular; köprü/tünel testi için ilk çağrılacak araç."
HOST_INFO_DESC = ("Bu makinenin kimliği: işletim sistemi, kullanıcı, masaüstü oturumu, ekran(lar), PowerShell sürümü, "
                  "sandbox dizini ve araç grupları. AjanPC'yi tanımak için ilk bunu çağır.")
SLEEP_DESC = "Belirtilen süre bekler (kısa gecikmeler ve yoklamalar için; saniye cinsinden, en fazla 600)."


def register(reg, ctx):
    def ping(args, _ctx):
        return {
            "pong": True,
            "server": SERVER_NAME,
            "version": __version__,
            "time_ms": int(time.time() * 1000),
            "uptime_s": round(time.time() - ctx.started_at, 1),
        }

    def host_info(args, _ctx):
        info = ctx.info()
        info["tools"] = sorted(reg.names())
        info["tool_groups"] = reg.groups()
        # disk space on sandbox drive
        try:
            usage = shutil.disk_usage(str(ctx.sandbox))
            info["disk"] = {"total_gb": round(usage.total / 1e9, 1), "free_gb": round(usage.free / 1e9, 1)}
        except Exception:
            pass
        if ctx.platform.is_windows:
            try:
                import ctypes
                info["screen_scaling_aware"] = True
                try:
                    ctypes.windll.shcore.SetProcessDpiAwareness(2)
                except Exception:
                    pass
                info["screens"] = ctx.desktop_backend().screens()
            except Exception as exc:
                info["screens_error"] = str(exc)
        return info

    def sleep(args, _ctx):
        seconds = as_float(args.get("seconds"), "seconds", lo=0, hi=600)
        time.sleep(seconds)
        return {"slept_s": seconds}

    reg.register(ToolDef("ping", PING_DESC, {
        "type": "object", "properties": {},
    }, ping, group="system", annotations={"readOnlyHint": True, "idempotentHint": True}))

    reg.register(ToolDef("host_info", HOST_INFO_DESC, {
        "type": "object", "properties": {},
    }, host_info, group="system", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("sleep", SLEEP_DESC, {
        "type": "object",
        "properties": {"seconds": {"type": "number", "minimum": 0, "maximum": 600, "description": "Bekleme süresi (saniye)"}},
        "required": ["seconds"],
    }, sleep, group="system"))
