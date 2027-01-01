"""Persistent PowerShell session manager (Windows primary, best-effort elsewhere).

Design
------
* One long-lived PowerShell process per session id. A tiny loop script
  (ps_session.ps1) reads tagged protocol lines on stdin, runs each script with
  Invoke-Expression in the session scope and writes tagged output lines to stdout.
  Everything the session already defines (variables, functions, modules, cwd) is
  therefore still there on the next call: text in, text out, continuous.
* Calls are identified with a call id so that output of concurrent / timed out
  calls can still be retrieved later with ps_read.
* A reader thread pumps stdout into a condition-guarded buffer.

Protocol (one line per record, UTF-8):
    >>> PCHOST|CMD|<callId>|<base64 script>
    <<< PCHOST|READY|<pid>
    <<< PCHOST|OUT|<callId>|<base64 stdout line>
    <<< PCHOST|ERR|<callId>|<base64 stderr line>
    <<< PCHOST|DONE|<callId>|<ok 0|1>|<exitcode>
    <<< <any other line>            -> attributed to the call currently running
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ToolError, timeout_error
from .safety import redact

SCRIPT_PATH = Path(__file__).with_name("ps_session.ps1")


# --------------------------------------------------------------------------- #
# shell discovery
# --------------------------------------------------------------------------- #
def find_shell(preferred: str | None = None) -> tuple[str, str]:
    """Return (executable, flavor) where flavor is 'powershell' or 'pwsh'."""
    candidates: list[str] = []
    if preferred:
        candidates.append(preferred)
    if os.name == "nt":
        candidates += ["powershell.exe", "pwsh.exe", "pwsh"]
    else:
        candidates += ["pwsh", "powershell"]
    for cand in candidates:
        exe = shutil.which(cand) or (cand if Path(cand).is_file() else None)
        if exe:
            name = Path(exe).name.lower()
            if name.endswith(".py"):
                return exe, "fake"          # test double (tests/fake_shell.py)
            flavor = "pwsh" if "pwsh" in name else "powershell"
            return exe, flavor
    # common absolute fallbacks (Windows)
    if os.name == "nt":
        for abs_cand in (
            r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
            r"C:\Program Files\PowerShell\7\pwsh.exe",
        ):
            if Path(abs_cand).exists():
                return abs_cand, ("pwsh" if "pwsh" in abs_cand else "powershell")
    raise ToolError(
        "powershell_not_found",
        "PowerShell bulunamadı (powershell.exe / pwsh).",
        "Windows'da Windows PowerShell 5.1 veya PowerShell 7 kurulu olmalı; PATH'i ya da config.ps.shell değerini kontrol et.",
    )


# --------------------------------------------------------------------------- #
# session
# --------------------------------------------------------------------------- #
@dataclass
class PendingCall:
    call_id: str
    started: float = field(default_factory=time.time)
    lines: list[str] = field(default_factory=list)
    err_lines: list[str] = field(default_factory=list)
    done: bool = False
    ok: bool | None = None
    exit_code: str = ""
    cancelled: bool = False
    truncated: bool = False


class PsSession:
    def __init__(self, session_id: str, shell_exe: str, flavor: str, *, cwd: str | None = None,
                 env: dict | None = None, no_profile: bool = True, max_output_chars: int = 200_000,
                 startup_timeout_s: float = 20.0):
        self.session_id = session_id
        self.shell_exe = shell_exe
        self.flavor = flavor
        self.cwd = cwd
        self.env_extra = {str(k): str(v) for k, v in (env or {}).items()}
        self.no_profile = no_profile
        self.max_output_chars = max_output_chars
        self.startup_timeout_s = startup_timeout_s

        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._calls: dict[str, PendingCall] = {}
        self._order: list[str] = []
        self._current: str | None = None
        self._ready = False
        self._pid: int | None = None
        self._reader: threading.Thread | None = None
        self._stderr_lines: list[str] = []
        self._closed = False
        self.started_at = time.time()
        self.total_calls = 0

    # ---- lifecycle ------------------------------------------------------
    def start(self) -> "PsSession":
        if self._proc and self._proc.poll() is None:
            return self
        if self.flavor == "fake":
            # test double: a Python script speaking the same line protocol
            args = [sys.executable, self.shell_exe]
        else:
            args = [self.shell_exe, "-NoLogo", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
            if self.no_profile:
                args.append("-NoProfile")
            args += ["-File", str(SCRIPT_PATH)]
        env = os.environ.copy()
        env.update(self.env_extra)
        env["PYTHONIOENCODING"] = "utf-8"
        creationflags = 0
        if os.name == "nt":
            creationflags = 0x08000000  # CREATE_NO_WINDOW
        self._proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.cwd or None, env=env, bufsize=0,
            creationflags=creationflags if os.name == "nt" else 0,
        )
        self._closed = False
        self._ready = False
        self._reader = threading.Thread(target=self._read_loop, name=f"ps-out-{self.session_id}", daemon=True)
        self._reader.start()
        threading.Thread(target=self._err_loop, name=f"ps-err-{self.session_id}", daemon=True).start()
        deadline = time.time() + self.startup_timeout_s
        with self._cond:
            while not self._ready and time.time() < deadline:
                self._cond.wait(timeout=0.25)
            if not self._ready:
                snapshot = "\n".join(self._stderr_lines[-10:])
                self._kill()
                raise ToolError(
                    "powershell_startup_failed",
                    "PowerShell oturumu zaman aşımına uğradı (READY satırı gelmedi).",
                    "ps.shell yolunu ve yürütme ilkesini kontrol et. stderr: " + redact(snapshot)[:800],
                )
        return self

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if not proc:
            return
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        with self._cond:
            self._cond.notify_all()

    def close(self) -> None:
        self._closed = True
        proc = self._proc
        if proc:
            try:
                if proc.stdin:
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                self._kill()
        self._proc = None

    def restart(self) -> "PsSession":
        with self._cond:
            for call in self._calls.values():
                if not call.done:
                    call.cancelled = True
                    call.lines.append("[pc-agent] oturum yeniden başlatıldı; bu çağrının çıktısı kesildi.")
                    call.done = True
            self._cond.notify_all()
        self.close()
        time.sleep(0.2)
        return self.start()

    @property
    def alive(self) -> bool:
        return bool(self._proc and self._proc.poll() is None)

    # ---- reader threads -------------------------------------------------
    def _read_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                self._handle_line(line)
        except Exception as exc:  # pragma: no cover
            self._stderr_lines.append(f"reader error: {exc}")
        finally:
            with self._cond:
                for call in self._calls.values():
                    if not call.done:
                        call.lines.append("[pc-agent] PowerShell oturumu sonlandı (çıkış kodu "
                                          + str(proc.poll()) + ").")
                        call.done = True
                        call.ok = False
                self._cond.notify_all()

    def _err_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        try:
            for raw in iter(proc.stderr.readline, b""):
                self._stderr_lines.append(raw.decode("utf-8", errors="replace").rstrip())
                if len(self._stderr_lines) > 200:
                    del self._stderr_lines[:100]
        except Exception:
            pass

    def _handle_line(self, line: str) -> None:
        with self._cond:
            if line.startswith("PCHOST|"):
                parts = line.split("|")
                tag = parts[1] if len(parts) > 1 else ""
                if tag == "READY":
                    self._ready = True
                    try:
                        self._pid = int(parts[2])
                    except Exception:
                        self._pid = None
                    self._cond.notify_all()
                    return
                if tag in ("OUT", "ERR"):
                    call_id = parts[2] if len(parts) > 2 else ""
                    payload = ""
                    if len(parts) > 3:
                        try:
                            payload = base64.b64decode(parts[3] + "==").decode("utf-8", errors="replace")
                        except Exception:
                            payload = parts[3]
                    call = self._calls.get(call_id) or self._calls.get(self._current or "")
                    if call:
                        if tag == "ERR":
                            call.err_lines.append(payload)
                            if sum(len(x) for x in call.err_lines) > 100_000:
                                del call.err_lines[: len(call.err_lines) // 2]
                        else:
                            self._append(call, payload)
                    self._cond.notify_all()
                    return
                if tag == "DONE":
                    call_id = parts[2] if len(parts) > 2 else ""
                    call = self._calls.get(call_id)
                    if call:
                        call.done = True
                        call.ok = (parts[3] == "1") if len(parts) > 3 else True
                        call.exit_code = parts[4] if len(parts) > 4 else ""
                    if self._current == call_id:
                        # PowerShell executes queued commands in FIFO order: attribute
                        # untagged output of the next command to the next pending call.
                        self._current = None
                        for cid in self._order:
                            c = self._calls.get(cid)
                            if c and not c.done:
                                self._current = cid
                                break
                    self._cond.notify_all()
                    return
            # untagged stdout (Write-Host, native programs, background jobs)
            call = self._calls.get(self._current or "")
            if call:
                self._append(call, line)
                self._cond.notify_all()

    def _append(self, call: PendingCall, text: str) -> None:
        call.lines.append(text)
        # enforce buffer cap by dropping oldest lines of this call
        if sum(len(x) for x in call.lines) > self.max_output_chars:
            while sum(len(x) for x in call.lines) > self.max_output_chars and len(call.lines) > 1:
                call.lines.pop(0)
                call.truncated = True

    # ---- commands -------------------------------------------------------
    def send(self, script: str, *, wait: bool = True, timeout_s: float = 30.0) -> dict:
        if not self.alive:
            self.start()
        call_id = uuid.uuid4().hex[:12]
        payload = base64.b64encode(script.encode("utf-8")).decode("ascii")
        proto = f"PCHOST|CMD|{call_id}|{payload}\n"
        with self._cond:
            call = PendingCall(call_id=call_id)
            self._calls[call_id] = call
            self._order.append(call_id)
            if self._current is None:
                self._current = call_id
            try:
                assert self._proc and self._proc.stdin
                self._proc.stdin.write(proto.encode("utf-8"))
                self._proc.stdin.flush()
            except Exception as exc:
                call.done = True
                call.ok = False
                call.lines.append(f"[pc-agent] komut gönderilemedi: {exc}")
                self._cond.notify_all()
            self.total_calls += 1
            # prune finished old calls (keep last 40)
            while len(self._order) > 40:
                old = self._order.pop(0)
                c = self._calls.get(old)
                if c and c.done and old != self._current:
                    self._calls.pop(old, None)
            if wait:
                deadline = time.time() + timeout_s
                while not call.done and time.time() < deadline:
                    self._cond.wait(timeout=0.25)
        out = "\n".join(call.lines)
        err = "\n".join(call.err_lines)
        result = {
            "session": self.session_id,
            "call_id": call_id,
            "completed": bool(call.done),
            "ok": True if call.ok is None else bool(call.ok),
            "exit_code": call.exit_code or None,
            "output": out,
            "stderr": err,
            "truncated": call.truncated,
            "duration_ms": int((time.time() - call.started) * 1000),
            "pid": self._pid,
            "alive": self.alive,
        }
        if wait and not call.done:
            result["timed_out"] = True
            result["hint"] = f"Komut hâlâ çalışıyor. Çıktıyı ps_read(call_id='{call_id}') ile topla veya ps_interrupt(call_id=...) uygula."
        return result

    def read(self, call_id: str | None = None, *, wait_s: float = 0.0, clear: bool = True) -> dict:  # noqa: D401
        with self._cond:
            cid = call_id or self._current
            if cid is None and self._order:
                cid = self._order[-1]
            call = self._calls.get(cid or "")
            if not call:
                return {"session": self.session_id, "call_id": cid, "found": False, "output": "", "completed": False}
            deadline = time.time() + wait_s
            while not call.done and time.time() < deadline:
                self._cond.wait(timeout=0.25)
            out = "\n".join(call.lines)
            err = "\n".join(call.err_lines)
            if clear:
                call.lines.clear()
                call.err_lines.clear()
            return {
                "session": self.session_id,
                "call_id": cid,
                "found": True,
                "completed": call.done,
                "ok": True if call.ok is None else bool(call.ok),
                "exit_code": call.exit_code or None,
                "output": out,
                "stderr": err,
                "truncated": call.truncated,
                "duration_ms": int((time.time() - call.started) * 1000),
            }

    def interrupt(self, call_id: str | None = None, *, hard: bool = False) -> dict:
        """Mark a running call as cancelled. PowerShell cannot receive Ctrl+C through a
        pipe, so a soft interrupt only stops collecting output for that call (the script
        runs to completion in the background); hard=True restarts the whole session."""
        if hard:
            self.restart()
            return {"session": self.session_id, "hard": True, "restarted": True, "alive": self.alive,
                    "hint": "Oturum yeniden başlatıldı; tüm değişkenler sıfırlandı."}
        with self._cond:
            cid = call_id or self._current
            call = self._calls.get(cid or "")
            if not call:
                return {"session": self.session_id, "hard": False, "cancelled": False,
                        "hint": "Bu kimlikte çalışan bir çağrı yok."}
            call.cancelled = True
            call.lines.append("[pc-agent] çağrı iptal işaretlendi; betik arka planda tamamlanabilir.")
            if self._current == cid:
                self._current = None
            self._cond.notify_all()
            return {"session": self.session_id, "hard": False, "cancelled": True, "call_id": cid,
                    "alive": self.alive,
                    "hint": "Yumuşak iptal: çıktı toplama durduruldu. Betiği gerçekten durdurmak için hard=true kullan."}

    def info(self) -> dict:
        return {
            "session": self.session_id,
            "alive": self.alive,
            "pid": self._pid,
            "shell": self.shell_exe,
            "flavor": self.flavor,
            "cwd": self.cwd,
            "started_at": self.started_at,
            "uptime_s": round(time.time() - self.started_at, 1),
            "total_calls": self.total_calls,
            "running_call": self._current,
            "pending_calls": sum(1 for c in self._calls.values() if not c.done),
            "stderr_tail": redact("\n".join(self._stderr_lines[-5:]))[:600],
        }


# --------------------------------------------------------------------------- #
# manager
# --------------------------------------------------------------------------- #
class PsManager:
    def __init__(self, cfg_ps, sandbox: Path):
        self.cfg = cfg_ps
        self.sandbox = sandbox
        self._sessions: dict[str, PsSession] = {}
        self._lock = threading.RLock()
        self._shell: tuple[str, str] | None = None

    def shell(self) -> tuple[str, str]:
        if self._shell is None:
            self._shell = find_shell(self.cfg.shell)
        return self._shell

    def get(self, session_id: str = "default", *, autostart: bool = True) -> PsSession:
        sid = (session_id or "default").strip()[:64] or "default"
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None or not sess.alive:
                exe, flavor = self.shell()
                sess = PsSession(
                    sid, exe, flavor, cwd=self.cfg.cwd or str(self.sandbox), env=self.cfg.env,
                    no_profile=bool(self.cfg.no_profile), max_output_chars=int(self.cfg.max_output_chars),
                    startup_timeout_s=float(self.cfg.startup_timeout_s),
                )
                self._sessions[sid] = sess
                if autostart:
                    sess.start()
            return sess

    def list(self) -> list[dict]:
        with self._lock:
            return [s.info() for s in self._sessions.values()]

    def close_all(self) -> None:
        with self._lock:
            for s in self._sessions.values():
                try:
                    s.close()
                except Exception:
                    pass
            self._sessions.clear()
