"""Persistent PowerShell tools: ps_send, ps_read, ps_interrupt, ps_reset, ps_sessions."""
from __future__ import annotations

from ..errors import invalid_arguments, ToolError
from ..safety import as_bool, as_float, as_str
from .registry import ToolDef

SESSION_PROP = {
    "type": "string",
    "description": "Oturum kimliği (varsayılan 'default'). Farklı oturumlar birbirinden bağımsız PowerShell süreçleridir.",
}

PS_SEND_DESC = (
    "Kalıcı PowerShell oturumunda betik çalıştırır ve çıktıyı METİN olarak döndürür. "
    "Oturum süreçleri arasında değişkenler, fonksiyonlar, modüller, takma adlar ve bulunduğun dizin korunur "
    "(cd C:\\Users yaptıktan sonraki çağrı orada başlar). Girdi metin, çıktı metindir; PSObject'ler otomatik "
    "olarak metne çevrilir. Uzun süren komutlarda timeout_s ver: süre dolarsa çağrı 'timed_out' döner "
    "ve iş arka planda sürer; çıktıyı ps_read ile toplarsın. Örnekler: "
    "\"Get-ChildItem C:\\ | Select-Object Name,Length\"; \"$x = Get-Date; $x.AddDays(1)\"; "
    "\"Start-Process notepad\"; \"(Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 | Out-String)\"."
)

PS_READ_DESC = (
    "ps_send ile başlatılmış bir çağrının biriken/tamamlanan çıktısını okur. call_id verilmezse en son/en güncel "
    "çağrı okunur. clear=true (varsayılan) okunan tamponu boşaltır; böylece aynı çıktıyı iki kez okumazsın."
)

PS_INTERRUPT_DESC = (
    "Çalışan bir PowerShell çağrısını durdurur. hard=false (varsayılan) yumuşak iptaldir: o çağrının çıktı "
    "toplaması durur, betik arka planda tamamlanabilir. hard=true tüm oturumu yeniden başlatır (değişkenler sıfırlanır)."
)

PS_RESET_DESC = "PowerShell oturumunu kapatıp temiz bir süreçle yeniden başlatır; takılı oturumları kurtarmak için."

PS_SESSIONS_DESC = "Açık PowerShell oturumlarının durumu: canlı mı, PID, çalışan çağrı, çağrı sayısı, son stderr."


def _require_session(ctx, session: str) -> None:
    """Unknown session ids must fail with session_not_found (and without touching the
    shell discovery path, which would report a misleading powershell_not_found)."""
    known = {s["session"] for s in ctx.ps.list()}
    if session in known:
        return
    raise ToolError("session_not_found", f"'{session}' oturumu yok.",
                    "Önce ps_send ile bir oturum başlat ya da ps_sessions çağır.",
                    {"session": session, "known": sorted(known)})


def register(reg, ctx):
    def ps_send(args, _ctx):
        script = as_str(args.get("script"), "script")
        session = as_str(args.get("session") or "default", "session", max_len=64)
        timeout_s = as_float(args.get("timeout_s"), "timeout_s", lo=0.5,
                             hi=float(ctx.cfg.ps.max_timeout_s), default=float(ctx.cfg.ps.default_timeout_s))
        wait = as_bool(args.get("wait"), True)
        sess = ctx.ps.get(session)
        result = sess.send(script, wait=wait, timeout_s=timeout_s)
        result["hint_ok"] = ("Çıktı metindir; nesne almak için Select-Object/Format-List/Out-String kullan. "
                             "Dizin kalıcıdır: cd ile değiştirdiğin yer sonraki çağrılarda korunur.")
        return result

    def ps_read(args, _ctx):
        session = as_str(args.get("session") or "default", "session", max_len=64)
        call_id = args.get("call_id")
        if call_id is not None:
            call_id = as_str(call_id, "call_id", max_len=64)
        wait_s = as_float(args.get("wait_s"), "wait_s", lo=0, hi=120, default=0)
        clear = as_bool(args.get("clear"), True)
        _require_session(ctx, session)
        return ctx.ps.get(session, autostart=False).read(call_id, wait_s=wait_s, clear=clear)

    def ps_interrupt(args, _ctx):
        session = as_str(args.get("session") or "default", "session", max_len=64)
        call_id = args.get("call_id")
        if call_id is not None:
            call_id = as_str(call_id, "call_id", max_len=64)
        hard = as_bool(args.get("hard"), False)
        _require_session(ctx, session)
        return ctx.ps.get(session, autostart=False).interrupt(call_id, hard=hard)

    def ps_reset(args, _ctx):
        session = as_str(args.get("session") or "default", "session", max_len=64)
        sess = ctx.ps.get(session)
        sess.restart()
        return {"session": session, "restarted": True, "alive": sess.alive, "pid": sess.info().get("pid")}

    def ps_sessions(args, _ctx):
        return {"sessions": ctx.ps.list(), "default_session": "default",
                "shell": ctx.cfg.ps.shell or "auto"}

    common = {"session": SESSION_PROP}
    reg.register(ToolDef("ps_send", PS_SEND_DESC, {
        "type": "object",
        "properties": {
            **common,
            "script": {"type": "string", "description": "Çalıştırılacak PowerShell betiği (tek satır veya çok satırlı)."},
            "timeout_s": {"type": "number", "minimum": 0.5, "maximum": float(ctx.cfg.ps.max_timeout_s),
                          "description": "Bu çağrı için bekleme sınırı (saniye). Süre dolarsa iş arka planda sürer."},
            "wait": {"type": "boolean", "description": "false ise komutu gönderip hemen döner; çıktıyı ps_read ile al."},
        },
        "required": ["script"],
    }, ps_send, group="powershell"))

    reg.register(ToolDef("ps_read", PS_READ_DESC, {
        "type": "object",
        "properties": {
            **common,
            "call_id": {"type": "string", "description": "ps_send/ps_read yanıtındaki call_id. Boşsa en son çağrı."},
            "wait_s": {"type": "number", "minimum": 0, "maximum": 120, "description": "Çağrı bitene kadar en fazla bu kadar bekle."},
            "clear": {"type": "boolean", "description": "Okunan tamponu boşalt (varsayılan true)."},
        },
    }, ps_read, group="powershell"))

    reg.register(ToolDef("ps_interrupt", PS_INTERRUPT_DESC, {
        "type": "object",
        "properties": {
            **common,
            "call_id": {"type": "string", "description": "Durdurulacak çağrı kimliği (boşsa çalışan çağrı)."},
            "hard": {"type": "boolean", "description": "true ise oturumu tamamen yeniden başlat."},
        },
    }, ps_interrupt, group="powershell"))

    reg.register(ToolDef("ps_reset", PS_RESET_DESC, {
        "type": "object", "properties": {**common},
    }, ps_reset, group="powershell"))

    reg.register(ToolDef("ps_sessions", PS_SESSIONS_DESC, {
        "type": "object", "properties": {},
    }, ps_sessions, group="powershell", annotations={"readOnlyHint": True}))
