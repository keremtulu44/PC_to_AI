#!/usr/bin/env python3
"""Fake PowerShell used by the test-suite on non-Windows hosts.

It implements exactly the line protocol of agent_host/ps_session.ps1 so that
PsSession can be exercised end to end (framing, base64, concurrency, timeouts,
persistent variables) without a real PowerShell installation.

Supported pseudo-scripts:
    echo <text>            -> prints text
    set <name> <value>     -> stores variable in the session
    get <name>             -> prints variable value
    fail <message>         -> raises an error (ok=0)
    slow <seconds> <text>  -> sleeps then prints
    exit                   -> process exits
    anything else          -> prints "fake-ps: <script>"
"""
import base64
import sys
import time

VARS: dict[str, str] = {}


def w(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def out(call_id: str, text: str) -> None:
    w("PCHOST|OUT|" + call_id + "|" + base64.b64encode(text.encode("utf-8")).decode("ascii"))


def err(call_id: str, text: str) -> None:
    w("PCHOST|ERR|" + call_id + "|" + base64.b64encode(text.encode("utf-8")).decode("ascii"))


def main() -> int:
    if "--version" in sys.argv:
        print("FakePowerShell 1.0")
        return 0
    w("PCHOST|READY|" + str(1))
    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line.startswith("PCHOST|CMD|"):
            continue
        parts = line.split("|")
        if len(parts) < 4:
            continue
        call_id, b64 = parts[2], parts[3]
        ok = 1
        try:
            script = base64.b64decode(b64).decode("utf-8")
        except Exception as exc:
            out(call_id, f"decode error: {exc}")
            w(f"PCHOST|DONE|{call_id}|0|")
            continue
        try:
            stripped = script.strip()
            if stripped == "exit":
                out(call_id, "bye")
                w(f"PCHOST|DONE|{call_id}|1|0")
                break
            if stripped.startswith("echo "):
                out(call_id, stripped[5:])
            elif stripped.startswith("set "):
                _, name, value = stripped.split(" ", 2)
                VARS[name] = value
                out(call_id, f"{name}={value}")
            elif stripped.startswith("get "):
                name = stripped[4:].strip()
                out(call_id, VARS.get(name, ""))
            elif stripped.startswith("slow "):
                rest = stripped[5:].split(" ", 1)
                secs = float(rest[0])
                time.sleep(secs)
                out(call_id, rest[1] if len(rest) > 1 else "done")
            elif stripped.startswith("fail "):
                raise RuntimeError(stripped[5:])
            elif stripped.startswith("stderr "):
                sys.stderr.write(stripped[7:] + "\n")
                sys.stderr.flush()
            elif stripped == "ping":
                out(call_id, "pong")
                w("pong-raw")
            else:
                out(call_id, "fake-ps: " + stripped)
        except Exception as exc:
            ok = 0
            err(call_id, f"ERROR: {exc}")
        w(f"PCHOST|DONE|{call_id}|{ok}|0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
