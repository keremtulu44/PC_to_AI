"""Structured errors used across tool handlers."""


class ToolError(Exception):
    """An error that is reported to the caller as a failed tool result.

    code      machine readable identifier (snake_case)
    message   human readable explanation (Turkish or English, short)
    hint      what the caller can do to fix it (optional)
    details   extra structured data (optional)
    """

    def __init__(self, code: str, message: str, hint: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict:
        d = {"error": self.code, "message": self.message}
        if self.hint:
            d["hint"] = self.hint
        if self.details:
            d["details"] = self.details
        return d

    def __str__(self) -> str:  # used in logs
        return f"{self.code}: {self.message}"


# --- convenient constructors -------------------------------------------------

def invalid_arguments(message: str, hint: str | None = None, **details) -> ToolError:
    return ToolError("invalid_arguments", message, hint, details)


def unsupported_platform(what: str, hint: str | None = None) -> ToolError:
    return ToolError(
        "unsupported_platform",
        f"'{what}' bu platformda desteklenmiyor.",
        hint or "Bu araç Windows gerektirir; sunucu Windows dışında sınırlı modda çalışıyor.",
    )


def not_found(message: str, hint: str | None = None, **details) -> ToolError:
    return ToolError("not_found", message, hint, details)


def permission_denied(message: str, hint: str | None = None, **details) -> ToolError:
    return ToolError("permission_denied", message, hint, details)


def timeout_error(message: str, hint: str | None = None, **details) -> ToolError:
    return ToolError("timeout", message, hint, details)


def conflict(message: str, hint: str | None = None, **details) -> ToolError:
    return ToolError("conflict", message, hint, details)
