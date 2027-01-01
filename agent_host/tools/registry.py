"""Tool registry shared by the MCP endpoint and the REST /call endpoint."""
from __future__ import annotations

import json
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from ..errors import ToolError


@dataclass
class ImageBlock:
    data_b64: str
    mime: str = "image/png"
    caption: str | None = None


@dataclass
class ToolResult:
    """Explicit tool result with custom content blocks (text and/or images)."""
    data: Any = None                       # JSON-serialisable structured payload
    text: str | None = None                # optional human summary prepended
    images: list[ImageBlock] = field(default_factory=list)
    is_error: bool = False


@dataclass
class ToolDef:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict, Any], Any]    # (args, ctx) -> dict | ToolResult
    group: str = "general"
    annotations: dict = field(default_factory=dict)  # e.g. {"readOnlyHint": True}

    def descriptor(self) -> dict:
        d = {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema or {"type": "object", "properties": {}},
        }
        if self.annotations:
            d["annotations"] = self.annotations
        return d


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDef] = {}
        self.stats: dict[str, dict] = {}

    def register(self, tool: ToolDef) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDef | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def descriptors(self) -> list[dict]:
        return [t.descriptor() for t in self._tools.values()]

    def groups(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for t in self._tools.values():
            out.setdefault(t.group, []).append(t.name)
        return out

    def call(self, name: str, arguments: dict | None, ctx) -> tuple[ToolResult, int]:
        """Run a tool. Returns (ToolResult, duration_ms). Never raises for tool level
        errors: they are converted into is_error results with a structured body."""
        tool = self._tools.get(name)
        t0 = time.time()
        if tool is None:
            res = ToolResult(data={"error": "unknown_tool", "message": f"Bilinmeyen araç: {name}",
                                   "hint": f"Geçerli araçlar: {', '.join(sorted(self._tools)[:40])}..."},
                             is_error=True)
            return res, int((time.time() - t0) * 1000)
        args = arguments if isinstance(arguments, dict) else {}
        try:
            raw = tool.handler(args, ctx)
            if isinstance(raw, ToolResult):
                res = raw
            else:
                res = ToolResult(data=raw)
        except ToolError as te:
            res = ToolResult(data=te.to_dict(), is_error=True)
        except TypeError as exc:
            res = ToolResult(data={"error": "invalid_arguments", "message": str(exc)}, is_error=True)
        except Exception as exc:  # unexpected -> include short trace for debugging
            tb = traceback.format_exc(limit=4)
            res = ToolResult(data={"error": "tool_exception", "message": f"{type(exc).__name__}: {exc}",
                                   "trace": tb[-1500:]}, is_error=True)
        dur = int((time.time() - t0) * 1000)
        st = self.stats.setdefault(name, {"calls": 0, "errors": 0, "total_ms": 0, "last_ms": 0})
        st["calls"] += 1
        st["total_ms"] += dur
        st["last_ms"] = dur
        if res.is_error:
            st["errors"] += 1
        return res, dur

    # ---- MCP content conversion ----------------------------------------
    def to_mcp_content(self, res: ToolResult, *, embed_images: bool = True, max_inline_bytes: int = 3_500_000) -> list[dict]:
        blocks: list[dict] = []
        if res.text:
            blocks.append({"type": "text", "text": res.text})
        if res.data is not None:
            payload = res.data if isinstance(res.data, str) else json.dumps(res.data, ensure_ascii=False, default=_json_default)
            blocks.append({"type": "text", "text": payload})
        for img in res.images:
            if embed_images and len(img.data_b64) * 3 // 4 <= max_inline_bytes:
                blocks.append({"type": "image", "data": img.data_b64, "mimeType": img.mime})
                if img.caption:
                    blocks.append({"type": "text", "text": img.caption})
            else:
                blocks.append({"type": "text", "text": (img.caption or "Görsel çok büyük") +
                               " — dosya yolu üzerinden alın (screenshot/screenshot_region path parametresi)."})
        if not blocks:
            blocks.append({"type": "text", "text": "{}"})
        return blocks


def _json_default(o):
    if isinstance(o, (bytes, bytearray)):
        return f"<{len(o)} bytes>"
    if hasattr(o, "model_dump"):
        return o.model_dump()
    return str(o)
