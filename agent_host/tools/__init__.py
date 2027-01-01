"""Tool groups for pc-agent host."""
from .registry import ToolRegistry, ToolResult, ImageBlock, ToolDef


def build_registry(ctx) -> ToolRegistry:
    reg = ToolRegistry()
    from . import system_tools, ps_tools, desktop_tools, files_tools
    system_tools.register(reg, ctx)
    ps_tools.register(reg, ctx)
    desktop_tools.register(reg, ctx)
    files_tools.register(reg, ctx)
    return reg


__all__ = ["ToolRegistry", "ToolResult", "ImageBlock", "ToolDef", "build_registry"]
