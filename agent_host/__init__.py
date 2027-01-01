"""pc-agent host: MCP (Streamable HTTP) + REST bridge that lets a cloud AI agent
drive a Windows PC: persistent PowerShell sessions, screen/pixel inspection,
mouse & keyboard control, region filling, file transfer and system tools.
"""

__version__ = "1.0.4"
SERVER_NAME = "pc-agent-host"
PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

__all__ = ["__version__", "SERVER_NAME", "PROTOCOL_VERSIONS", "DEFAULT_PROTOCOL_VERSION"]
